"""Source verification and claim-to-source evidence.

verify_entries(): for each entry, look up the DOI (doi.org content negotiation, then Crossref /works),
or search Crossref by bibliographic text when there is no DOI; compare the record with the entry field by
field. Without network every entry gets status 'not_checked_offline' and the reason, never 'verified'.

claim_evidence(): for each citation link, score lexical overlap between the citing sentence and the
cited entry's title/abstract/keywords and any local source text (PDF text, abstracts provided in the case).
The score is a screening signal for the agent, not a verdict: 'support' is decided by the agent after
reading the evidence, and the toolkit labels its own output as 'lexical_screen'.
"""
from __future__ import annotations

import json
import re
import socket
import time
import urllib.parse
import urllib.request
from collections import Counter

from . import __version__, model
from . import textnorm as tn

UA = f"citekit/{__version__} (reference-verification skill)"


def _get(url: str, accept: str = "application/json", timeout: float = 5.0, retries: int = 2):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < retries:
                wait = exc.headers.get("Retry-After", "") if exc.headers else ""
                time.sleep(min(float(wait) if wait.replace(".", "", 1).isdigit() else 1.5 * (attempt + 1), 6.0))
                continue
            raise


_NET = {}


def network_available(timeout: float = 2.0) -> bool:
    """One fast HTTPS request (honours HTTPS_PROXY); the answer is cached for the process."""
    if "ok" in _NET:
        return _NET["ok"]
    t0 = time.time()
    ok = False
    for probe in ("https://api.crossref.org/works?rows=0", "https://api.openalex.org/works?per-page=1"):
        try:
            req = urllib.request.Request(probe, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status == 200:
                    ok = True
                    break
        except Exception:
            continue
        if time.time() - t0 >= 4.0:
            break
    _NET["ok"], _NET["probe_seconds"] = ok, round(time.time() - t0, 2)
    return ok


def cache_key(e: dict) -> str:
    return "|".join([
        e.get("doi") or "",
        tn.norm_title(e.get("title", ""))[:80],
        str(e.get("year") or ""),
        model.first_author_key(e) or "",
        str(e.get("volume") or ""),
        str(e.get("issue") or ""),
        str(e.get("pages") or ""),
        str(e.get("arxiv") or ""),
        str(e.get("extra", {}).get("doi_unparsed") or ""),
    ])


def load_cache(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_cache(path: str, cache: dict) -> None:
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False)
        import os
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def _cr_to_entry(m: dict) -> dict:
    def names(lst):
        out = []
        for a in lst or []:
            if a.get("family"):
                out.append(f"{a['family']}, {a.get('given', '')}".strip(", "))
            elif a.get("name"):
                out.append(a["name"])
        return out

    year = ""
    for k in ("published-print", "published-online", "issued", "created"):
        dp = (m.get(k) or {}).get("date-parts") or [[]]
        if dp and dp[0] and dp[0][0]:
            year = str(dp[0][0])
            break
    typ = {"journal-article": "article", "proceedings-article": "conference", "book-chapter": "chapter",
           "book": "book", "monograph": "book", "posted-content": "preprint", "dissertation": "thesis",
           "report": "report", "standard": "standard", "dataset": "dataset"}.get(m.get("type", ""), "other")
    title = (m.get("title") or [""])[0] if isinstance(m.get("title"), list) else m.get("title", "")
    cont = m.get("container-title") or [""]
    cont = cont[0] if isinstance(cont, list) and cont else (cont if isinstance(cont, str) else "")
    e = model.new_entry(type=typ, title=re.sub(r"<[^>]+>", "", title or ""), authors=names(m.get("author")),
                        year=year, container=cont, volume=m.get("volume", ""), issue=m.get("issue", ""),
                        pages=m.get("page", ""), article_number=m.get("article-number", ""), doi=m.get("DOI", ""),
                        publisher=m.get("publisher", ""), url=m.get("URL", ""),
                        abstract=re.sub(r"<[^>]+>", " ", m.get("abstract", "") or ""))
    rel = m.get("relation") or {}
    if rel.get("is-preprint-of") or rel.get("has-preprint"):
        e["extra"]["relations"] = {k: [x.get("id") for x in v] for k, v in rel.items() if isinstance(v, list)}
    if m.get("update-to") or m.get("updated-by"):
        e["extra"]["updates"] = m.get("updated-by") or m.get("update-to")
    return model.clean_entry(e)


def _openalex_reconstruct_abstract(inv: dict) -> str:
    if not isinstance(inv, dict) or not inv:
        return ""
    pairs = []
    for word, positions in inv.items():
        if isinstance(positions, list):
            for pos in positions:
                if isinstance(pos, int):
                    pairs.append((pos, word))
    pairs.sort(key=lambda x: x[0])
    return " ".join(w for _, w in pairs)


def _openalex_to_entry(w: dict) -> dict:
    authors = []
    for a in (w.get("authorships") or [])[:50]:
        nm = ((a.get("author") or {}).get("display_name") or "").strip()
        if nm:
            authors.append(nm)
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    bib = w.get("biblio") or {}
    fp, lp = str(bib.get("first_page") or "").strip(), str(bib.get("last_page") or "").strip()
    pages = fp if (fp and (not lp or fp == lp)) else (f"{fp}-{lp}".strip("-") if (fp or lp) else "")
    doi = (w.get("doi") or "").replace("https://doi.org/", "").replace("http://doi.org/", "")
    typ_raw = (w.get("type") or "").lower()
    typ = {"article": "article", "journal-article": "article", "book": "book", "book-chapter": "chapter",
           "proceedings-article": "conference", "preprint": "preprint", "dissertation": "thesis"}.get(typ_raw, "article")
    e = model.new_entry(
        type=typ, title=w.get("display_name") or w.get("title") or "", authors=authors,
        year=str(w.get("publication_year") or ""), container=src.get("display_name") or "",
        volume=str(bib.get("volume") or ""), issue=str(bib.get("issue") or ""), pages=pages,
        doi=doi, publisher=src.get("host_organization_name") or "", url=w.get("doi") or w.get("id") or "",
        abstract=_openalex_reconstruct_abstract(w.get("abstract_inverted_index")),
    )
    if w.get("is_retracted"):
        e["extra"]["updates"] = [{"type": "retraction", "source": "openalex"}]
    return model.clean_entry(e)


def lookup_openalex_doi(doi: str, timeout: float = 8.0) -> tuple:
    url = "https://api.openalex.org/works/https://doi.org/" + urllib.parse.quote(doi, safe="/")
    try:
        _, body = _get(url, timeout=timeout)
        data = json.loads(body.decode("utf-8"))
        if data.get("id"):
            return _openalex_to_entry(data), "found_openalex", "OpenAlex DOI fallback"
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "doi_not_registered", "openalex returned 404"
        return None, "lookup_error", f"openalex HTTP {exc.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as exc:
        return None, "lookup_error", f"openalex: {exc}"
    return None, "doi_not_registered", "openalex empty"


def search_openalex(e: dict, timeout: float = 8.0) -> tuple:
    title = (e.get("title") or "").strip()
    if not title:
        return None, "no_query", ""
    url = "https://api.openalex.org/works?per-page=3&search=" + urllib.parse.quote(title[:260])
    try:
        _, body = _get(url, timeout=timeout)
        items = json.loads(body.decode("utf-8")).get("results") or []
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as exc:
        return None, "lookup_error", f"openalex search: {exc}"
    best_valid, best_valid_s = None, 0.0
    from . import dedupe as dd
    for it in items:
        r = _openalex_to_entry(it)
        s = tn.title_similarity(title, r.get("title", ""))
        fa, fb = model.first_author_key(e), model.first_author_key(r)
        ya, yb = str(e.get("year") or ""), str(r.get("year") or "")
        try:
            year_ok = bool(ya and yb) and abs(int(ya) - int(yb)) <= 1
        except ValueError:
            year_ok = False
        if bool(fa and fb):
            if ("|" in fa) != ("|" in fb):
                author_ok = dd.cross_script_surname(e if "|" in fa else r, r if "|" in fa else e)
            else:
                author_ok = fa == fb or tn.surname_core((e.get("authors") or [""])[0]) == tn.surname_core((r.get("authors") or [""])[0])
        else:
            author_ok = False
        if (author_ok or year_ok) and s > best_valid_s:
            best_valid, best_valid_s = r, s
    if best_valid is not None and best_valid_s >= 0.9:
        return best_valid, "found_by_openalex", f"OpenAlex title similarity {best_valid_s:.2f}, surname or year agrees"
    return None, "no_confident_match", "openalex no confident match"


def lookup_arxiv(arxiv_id: str, timeout: float = 8.0) -> tuple:
    found_id = tn.find_arxiv(str(arxiv_id or ""))
    aid = found_id or re.sub(r"^arxiv\s*[:：]?\s*", "", str(arxiv_id or "").strip(), flags=re.I)
    aid = re.sub(r"v\d+$", "", aid, flags=re.I)
    if not aid:
        return None, "no_query", ""
    import xml.etree.ElementTree as ET
    url = "https://export.arxiv.org/api/query?id_list=" + urllib.parse.quote(aid)
    try:
        _, body = _get(url, accept="application/atom+xml", timeout=timeout)
        root = ET.fromstring(body)
    except Exception as exc:
        return None, "lookup_error", f"arxiv: {exc}"
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    entry = root.find("a:entry", ns)
    if entry is None:
        return None, "no_confident_match", "arxiv no entry"
    title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
    if not title or title.lower() == "error":
        return None, "no_confident_match", "arxiv id not found"
    authors = [re.sub(r"\s+", " ", (a.text or "")).strip() for a in entry.findall("a:author/a:name", ns) if (a.text or "").strip()]
    pub = entry.findtext("a:published", "", ns) or ""
    year = pub[:4] if len(pub) >= 4 and pub[:4].isdigit() else ""
    summary = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
    doi = (entry.findtext("x:doi", "", ns) or "").strip()
    rec = model.new_entry(type="preprint", title=title, authors=authors, year=year, arxiv=aid.lower(),
                          doi=doi, url=f"https://arxiv.org/abs/{aid}", abstract=summary)
    return model.clean_entry(rec), "found_arxiv", "arXiv API"


def lookup_doi(doi: str, timeout: float = 8.0) -> tuple:
    """Return (record|None, status, detail). Tries Crossref, then doi.org, with OpenAlex fallback on errors."""
    cr_err = ""
    try:
        st, body = _get("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/"), timeout=timeout)
        data = json.loads(body.decode("utf-8"))
        return _cr_to_entry(data.get("message", {})), "found_crossref", ""
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            cr_err = f"crossref HTTP {exc.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as exc:
        cr_err = f"crossref: {exc}"
    if cr_err:
        oa_rec, oa_st, oa_det = lookup_openalex_doi(doi, timeout=timeout)
        if oa_rec is not None:
            return oa_rec, oa_st, oa_det
        return None, "lookup_error", cr_err
    try:
        st, body = _get("https://doi.org/" + urllib.parse.quote(doi, safe="/"),
                        accept="application/vnd.citationstyles.csl+json", timeout=timeout)
        data = json.loads(body.decode("utf-8"))
        from . import bibparse
        e = bibparse._json_record_to_entry(data, "doi.org", 1)
        return e, "found_doi_org", "registered outside Crossref (e.g. DataCite)"
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "doi_not_registered", "doi.org returned 404"
        oa_rec, oa_st, oa_det = lookup_openalex_doi(doi, timeout=timeout)
        if oa_rec is not None:
            return oa_rec, oa_st, oa_det
        return None, "lookup_error", f"doi.org HTTP {exc.code}"
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as exc:
        oa_rec, oa_st, oa_det = lookup_openalex_doi(doi, timeout=timeout)
        if oa_rec is not None:
            return oa_rec, oa_st, oa_det
        return None, "lookup_error", f"doi.org: {exc}"


def search_crossref(e: dict, timeout: float = 8.0) -> tuple:
    q = " ".join(filter(None, [e.get("title", ""), (e.get("authors") or [""])[0], e.get("year", ""), e.get("container", "")]))
    if not q.strip():
        return None, "no_query", ""
    url = "https://api.crossref.org/works?rows=3&query.bibliographic=" + urllib.parse.quote(q[:300])
    try:
        st, body = _get(url, timeout=timeout)
        items = json.loads(body.decode("utf-8")).get("message", {}).get("items", [])
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError, ValueError) as exc:
        oa_rec, oa_st, oa_det = search_openalex(e, timeout=timeout)
        if oa_rec is not None:
            return oa_rec, oa_st, oa_det
        return None, "lookup_error", f"crossref search: {exc}"
    best_valid, best_valid_s = None, 0.0
    best_any, best_any_s = None, 0.0
    from . import dedupe as dd
    for it in items:
        r = _cr_to_entry(it)
        s = tn.title_similarity(e.get("title", ""), r.get("title", ""))
        if s > best_any_s:
            best_any, best_any_s = r, s
        # second validation beyond the title (Crossref "search, then validate"): surname or year must agree
        fa, fb = model.first_author_key(e), model.first_author_key(r)
        ya, yb = str(e.get("year") or ""), str(r.get("year") or "")
        try:
            year_ok = bool(ya and yb) and abs(int(ya) - int(yb)) <= 1
        except ValueError:
            year_ok = False
        if bool(fa and fb):
            if ("|" in fa) != ("|" in fb):
                author_ok = dd.cross_script_surname(e if "|" in fa else r, r if "|" in fa else e)
            else:
                author_ok = fa == fb or tn.surname_core((e.get("authors") or [""])[0]) == tn.surname_core((r.get("authors") or [""])[0])
        else:
            author_ok = False
        if (author_ok or year_ok) and s > best_valid_s:
            best_valid, best_valid_s = r, s
    if best_valid is not None and best_valid_s >= 0.9:
        return best_valid, "found_by_search", f"title similarity {best_valid_s:.2f}, surname or year agrees"
    oa_rec, oa_st, oa_det = search_openalex(e, timeout=timeout)
    if oa_rec is not None:
        return oa_rec, oa_st, oa_det
    if best_any is not None and best_any_s >= 0.9:
        return best_any, "no_confident_match", f"title similarity {best_any_s:.2f} but surname and year both differ"
    return best_any, "no_confident_match", f"best title similarity {best_any_s:.2f}" if best_any else "no results"


def compare_record(e: dict, r: dict) -> list:
    diffs = []
    s = tn.title_similarity(e.get("title", ""), r.get("title", ""))
    s_alt = tn.title_similarity(e.get("title_alt", ""), r.get("title", "")) if e.get("title_alt") else 0
    if e.get("title") and r.get("title") and max(s, s_alt) < 0.9:
        diffs.append({"field": "title", "entry": e.get("title"), "record": r.get("title"), "similarity": round(s, 2)})
    for f in ("year", "volume", "issue"):
        a, b = str(e.get(f) or "").strip(), str(r.get(f) or "").strip()
        if a and b and a != b:
            diffs.append({"field": f, "entry": a, "record": b})
    pa, pb = tn.clean_pages(e.get("pages", "")), tn.clean_pages(r.get("pages", ""))
    if pa and pb and pa.split("-")[0] != pb.split("-")[0]:
        diffs.append({"field": "pages", "entry": pa, "record": pb})
    ca, cb = e.get("container", ""), r.get("container", "")
    if ca and cb and tn.title_similarity(ca, cb) < 0.6 and tn.norm_title(ca) not in tn.norm_title(cb) and tn.norm_title(cb) not in tn.norm_title(ca):
        diffs.append({"field": "container", "entry": ca, "record": cb, "note": "may be an abbreviation; check"})
    fa, fb = model.first_author_key(e), model.first_author_key(r)
    if fa and fb and fa != fb:
        if ("|" in fa) != ("|" in fb):
            from . import dedupe as dd
            zh, en = (e, r) if "|" in fa else (r, e)
            if not dd.cross_script_surname(zh, en):
                diffs.append({"field": "first_author", "entry": (e.get("authors") or [""])[0], "record": (r.get("authors") or [""])[0]})
        else:
            ca = tn.surname_core((e.get("authors") or [""])[0])
            cb = tn.surname_core((r.get("authors") or [""])[0])
            if not (ca and cb and ca == cb):
                diffs.append({"field": "first_author", "entry": (e.get("authors") or [""])[0], "record": (r.get("authors") or [""])[0]})
    if e.get("authors") and r.get("authors") and not model.et_al(e) and len(e["authors"]) < len(r["authors"]):
        if len(e["authors"]) not in (3,) and len(r["authors"]) - len(e["authors"]) >= 1:
            diffs.append({"field": "author_count", "entry": len(e["authors"]), "record": len(r["authors"])})
    return diffs


def verify_entries(entries: list, online: bool, budget_s: float = 45.0, per_request: float = 5.0,
                   workers: int = 6, cache_path: str = "") -> list:
    """Verify entries concurrently; output order follows input order. Results are cached in cache_path so a rerun
    reuses them; after three consecutive network errors the remaining entries are marked unreliable instead of retried."""
    cache = load_cache(cache_path) if cache_path else {}
    pre_cached = set(cache.keys())
    todo = [e for e in entries if cache_key(e) not in cache]
    state = {"errors": 0}
    if online and todo:
        from concurrent.futures import ThreadPoolExecutor
        t0 = time.time()

        def one(e):
            if state["errors"] >= 3:
                return {"key": e.get("key"), "citation_number": e.get("citation_number", ""), "doi": e.get("doi", ""),
                        "summary": model.summary(e), "status": "not_checked_network_unreliable",
                        "detail": "three consecutive lookups failed; skipped to save time"}
            remaining = budget_s - (time.time() - t0)
            if remaining <= 0:
                return {"key": e.get("key"), "citation_number": e.get("citation_number", ""), "doi": e.get("doi", ""),
                        "summary": model.summary(e), "status": "not_checked_budget",
                        "detail": "verification time budget used up"}
            row = _verify_serial([e], True, remaining, min(per_request, max(1.0, remaining)))[0]
            state["errors"] = state["errors"] + 1 if row["status"] == "lookup_error" else 0
            return row

        with ThreadPoolExecutor(max_workers=workers) as ex:
            fresh = list(ex.map(one, todo))
        for e, row in zip(todo, fresh):
            if row["status"] not in ("lookup_error", "not_checked_budget", "not_checked_network_unreliable"):
                cache[cache_key(e)] = row
        if cache_path:
            save_cache(cache_path, cache)
        fresh_map = {id(e): r for e, r in zip(todo, fresh)}
    else:
        fresh_map = {id(e): r for e, r in zip(todo, _verify_serial(todo, False, budget_s, per_request))}
    out = []
    for e in entries:
        ck = cache_key(e)
        if ck in pre_cached:
            row = dict(cache[ck])
            row.update({"key": e.get("key"), "citation_number": e.get("citation_number", ""), "from_cache": True})
            if row.get("abstract_from_record") and not e.get("abstract"):
                e["abstract_from_record"] = row["abstract_from_record"]
        elif id(e) in fresh_map:
            row = fresh_map[id(e)]
        elif ck in cache:
            row = dict(cache[ck])
            row.update({"key": e.get("key"), "citation_number": e.get("citation_number", "")})
        else:
            row = fresh_map[id(e)]
        out.append(row)
    return out


def _verify_serial(entries: list, online: bool, budget_s: float, per_request: float) -> list:
    out = []
    t0 = time.time()
    for e in entries:
        row = {"key": e.get("key"), "citation_number": e.get("citation_number", ""), "doi": e.get("doi", ""),
               "summary": model.summary(e)}
        if e.get("extra", {}).get("doi_unparsed"):
            row.update(status="invalid_doi", detail=f"unparseable DOI {e['extra']['doi_unparsed']}")
            out.append(row)
            continue
        if not online:
            row.update(status="not_checked_offline", detail="no network access; metadata compared only inside the case")
            out.append(row)
            continue
        if time.time() - t0 > budget_s:
            row.update(status="not_checked_budget", detail="verification time budget used up")
            out.append(row)
            continue
        if e.get("doi"):
            rec, st, det = lookup_doi(e["doi"], per_request)
            if rec is None and e["doi"].lower().startswith("10.48550/arxiv."):
                ax_rec, ax_st, ax_det = lookup_arxiv(e["doi"], per_request)
                if ax_rec is not None:
                    rec, st, det = ax_rec, ax_st, ax_det
            if rec is None and st == "doi_not_registered":
                srec, sst, sdet = search_crossref(e, per_request)
                row.update(status="doi_not_found", detail=det,
                           search=({"status": sst, "detail": sdet, "doi": srec.get("doi") if srec else "",
                                    "title": srec.get("title") if srec else ""}))
                out.append(row)
                continue
        elif e.get("arxiv"):
            rec, st, det = lookup_arxiv(e["arxiv"], per_request)
            if rec is None:
                rec, st, det = search_crossref(e, per_request)
            if st == "no_confident_match":
                row.update(status="not_found_by_search", detail=det,
                           candidate=({"doi": rec.get("doi"), "title": rec.get("title"), "year": rec.get("year")} if rec else None))
                out.append(row)
                continue
        else:
            rec, st, det = search_crossref(e, per_request)
            if st == "no_query":
                row.update(status="not_checked_insufficient_metadata", detail="entry lacks DOI, arXiv ID, and title for lookup")
                out.append(row)
                continue
            if st == "no_confident_match":
                row.update(status="not_found_by_search", detail=det,
                           candidate=({"doi": rec.get("doi"), "title": rec.get("title"), "year": rec.get("year")} if rec else None))
                out.append(row)
                continue
        if rec is None:
            row.update(status="not_checked_insufficient_metadata" if st == "no_query" else "lookup_error", detail=det)
            out.append(row)
            continue
        diffs = compare_record(e, rec)
        hard = [d for d in diffs if d["field"] in ("title", "first_author", "year")]
        row["record"] = {k: rec.get(k) for k in ("title", "authors", "year", "container", "volume", "issue", "pages",
                                                 "doi", "type", "publisher")}
        row["diffs"] = diffs
        row["source"] = st
        if rec.get("extra", {}).get("updates"):
            row["retraction_or_update"] = rec["extra"]["updates"]
        if not e.get("doi") and rec.get("doi"):
            row["doi_found"] = rec["doi"]
        if hard and any(d["field"] == "title" and d.get("similarity", 1) < 0.5 for d in hard):
            row["status"] = "doi_points_to_other_work" if e.get("doi") else "mismatch"
        elif hard:
            row["status"] = "metadata_mismatch"
        elif diffs:
            row["status"] = "verified_with_minor_differences"
        else:
            row["status"] = "verified"
        row["abstract_available"] = bool(rec.get("abstract"))
        if rec.get("abstract") and not e.get("abstract"):
            e["abstract_from_record"] = rec["abstract"][:3000]
            row["abstract_from_record"] = rec["abstract"][:3000]
        out.append(row)
    return out


# ---------------------------------------------------------------- claim evidence
def _overlap(a_tokens, b_tokens):
    if not a_tokens or not b_tokens:
        return 0.0, []
    ca, cb = Counter(a_tokens), Counter(b_tokens)
    common = [t for t in ca if t in cb]
    if not common:
        return 0.0, []
    score = len(common) / max(4, min(len(ca), 25))
    common.sort(key=lambda t: -len(t))
    return min(1.0, score), common[:8]


_SALIENT_SEC_RE = re.compile(
    r"\b(?:abstract|summary|results?|conclusions?|discussion|limitations?|findings?|key\s+points?)\b|"
    r"摘要|结论|结果|讨论|局限",
    re.I,
)
_POLARITY_SRC_RE = re.compile(
    r"\b(?:contrary\s+to|accelerat\w*\s+(?:chlorine[- ]induced\s+)?(?:\w+\s+){0,2}degrad\w*|worsen\w*|"
    r"reduc\w*\s+(?:\w+\s+){0,2}(?:resistance|stability|performance|efficiency|strength|lifetime|capacity)|"
    r"far\s+below|failed\s+to|did\s+not\s+(?:improve|increase|show|observe)|no\s+significant|"
    r"opposite|rather\s+than|instead\s+of|inferior|detrimental)\b|"
    r"相反|恶化|削弱|加速降解|未能|并未|远低于",
    re.I,
)
_POLARITY_CLAIM_RE = re.compile(
    r"\b(?:improv\w*|enhanc\w*|increas\w*|extend\w*|boost\w*|superior|higher|longer|eliminat\w*)\b|"
    r"提升|提高|增强|改善|延长|上升|显著提高|优于|完全无",
    re.I,
)
_SCOPE_SRC_RE = re.compile(
    r"\b(?:solely|exclusively|only\s+(?:under|in|at|for|tested|evaluated)|limited\s+to|not\s+(?:evaluated|tested|validated)|"
    r"did\s+not\s+(?:test|evaluate)|neutral\s+nacl|model\s+solution|neither\s+acidic|narrow\s+range)\b|"
    r"仅在|仅限|未评估|未测试|局限|模型溶液|实验室条件",
    re.I,
)
_SCOPE_CLAIM_RE = re.compile(
    r"\b(?:all\s+|universal\w*|broad\w*|extreme|long[- ]term|industrial|complete\w*|entirely|any\s+)\b|"
    r"各类|所有|全部|强酸|强碱|长期|完全|真实工业|普遍适用",
    re.I,
)
_SECONDARY_SRC_RE = re.compile(
    r"\b(?:originally\s+reported\s+by|first\s+reported\s+by|as\s+reported\s+by|cited\s+(?:in|by)|"
    r"previous(?:ly)?\s+reported\s+by|according\s+to\s+[A-Z][a-z]+\s+et\s+al\.)\b|"
    r"转引自|据[^，。]{1,20}报道",
    re.I,
)
_OTHER_AUTHOR_CITE_RE = re.compile(r"\b[A-Z][a-z]{2,}\s+et\s+al\.?\s*\((?:19|20)\d\d\)")
_METHOD_CLAIM_RE = re.compile(
    r"\b(?:clinical\s+trial|phase\s+(?:i|ii|iii|1|2|3)|human\s+(?:trial|patient|study)|in\s+vivo|randomized\s+clinical)\b|"
    r"临床试验|人体|三期|患者|体内实验",
    re.I,
)
_METHOD_SRC_RE = re.compile(
    r"\b(?:solely\s+via\s+an?\s+in\s+vitro|in\s+vitro\s+(?:static|assay|screen)|ex\s+vivo|"
    r"no\s+(?:animal|clinical|human)|without\s+(?:animal|clinical)|"
    r"rabbit\s+plasma|screening\s+only|simulation\s+only)\b|"
    r"体外|动物实验|无临床|未进行(?:动物|临床)|仅.*体外",
    re.I,
)

# General bilingual physical/scientific property taxonomy for quantity-referent alignment checks
_PROP_TAXONOMY = [
    ("thickness", re.compile(r"\b(?:thick(?:ness)?|layer\s+depth|film\s+depth)\b|厚度|层厚|膜厚", re.I)),
    ("morphology", re.compile(r"\b(?:morpholog\w*|roughness|turing\s+(?:feature|pattern|ridge)|topograph\w*|ridge[- ]and[- ]valley\s+size|feature\s+size)\b|形貌|粗糙度|脊谷形貌|微观形貌", re.I)),
    ("spacing", re.compile(r"\b(?:d[- ]?spacing|interlayer\s+spacing|layer\s+spacing|lattice\s+spacing)\b|层间距|晶面间距", re.I)),
    ("pore_size", re.compile(r"\b(?:pore\s+(?:size|diameter|width)|channel\s+(?:width|diameter)|particle\s+(?:size|diameter)|nanoparticle\s+diameter)\b|孔径|通道直径|粒径", re.I)),
    ("slip_length", re.compile(r"\b(?:slip\s+length)\b|滑移长度", re.I)),
    ("pressure", re.compile(r"\b(?:transmembrane\s+pressure|hydraulic\s+pressure|operating\s+pressure|\btmp\b|pressure\s+drop)\b|跨膜压差|压差|操作压力", re.I)),
    ("flux", re.compile(r"\b(?:flux|permeance|permeability|water\s+throughput)\b|通量|渗透率|渗透系数", re.I)),
    ("rejection", re.compile(r"\b(?:rejection|selectivity|retention\s+rate|removal\s+efficiency)\b|截留率|选择性|去除率", re.I)),
    ("modulus", re.compile(r"\b(?:modulus|tensile\s+strength|yield\s+strength|elongation|mechanical\s+strength)\b|拉伸模量|弹性模量|力学强度|抗拉强度", re.I)),
    ("energy", re.compile(r"\b(?:energy\s+consumption|specific\s+energy|power\s+consumption|energy\s+penalty)\b|能耗|单位能耗|功耗", re.I)),
    ("adsorption", re.compile(r"\b(?:adsorption|protein\s+fouling|biofilm\s+adhesion)\b|吸附量|吸附", re.I)),
    ("recovery", re.compile(r"\b(?:recovery|reuse|flux\s+recovery|permeate\s+recovery|water\s+intake)\b|回用|回收率|恢复率|新鲜水消耗", re.I)),
    ("isoelectric", re.compile(r"\b(?:isoelectric\s+point|zeta\s+potential|\biep\b|\bpH\b)\b|等电点|电位", re.I)),
    ("temperature", re.compile(r"\b(?:temperature|glass\s+transition|thermal)\b|温度|高温|玻璃化转变", re.I)),
    ("duration", re.compile(r"\b(?:exposure|duration|operation|lifetime|service\s+life|hours?|months?|years?)\b|暴露|连续运行|寿命|周期|小时|个月", re.I)),
]


def _local_prop_labels(window_text: str) -> list:
    """Detect scientific properties directly modified in the tight local phrase around a quantity."""
    hits = []
    for name, rx in _PROP_TAXONOMY:
        if rx.search(window_text or ""):
            hits.append(name)
    return hits


def check_quantity_referents(clause: str, passage: str, full_source: str, claim_q: list) -> list:
    """General quantity-referent check: when a numeric quantity matches between manuscript and source,
    compare the physical/scientific property immediately modified by that number on both sides."""
    if not claim_q or not (full_source or passage):
        return []
    src_text = full_source or passage
    out = []
    for q in claim_q:
        m_num = re.match(r"(\d+(?:\.\d+)?)", q)
        if not m_num:
            continue
        num = m_num.group(1)
        unit = q[len(num):]
        # Skip bare 4-digit years and plain integers without units
        if not unit or re.fullmatch(r"(?:19|20)\d\d", num):
            continue
        num_rx = re.compile(r"(?<![\d.])" + re.escape(num) + r"(?![\d.])")
        cm = num_rx.search(clause or "")
        if not cm:
            continue
        # Tight local window around the quantity in manuscript (prefer phrase immediately around the number)
        c_lo, c_hi = max(0, cm.start() - 18), min(len(clause), cm.end() + 22)
        c_win = clause[c_lo:c_hi]
        c_props = _local_prop_labels(c_win)
        if not c_props:
            c_lo2, c_hi2 = max(0, cm.start() - 36), min(len(clause), cm.end() + 30)
            c_win = clause[c_lo2:c_hi2]
            c_props = _local_prop_labels(c_win)
        if not c_props:
            continue
        # Prefer unit-aware matches in source text before bare-number fallback (avoids small-number collisions like "2 h" vs "2 MPa")
        u_norm = _norm_unit(unit)
        u_pat_map = {"%": r"[%％]", "°C": r"(?:°\s*C|℃|°\s*c|\bC\b)", "um": r"(?:μm|µm|um)", "h": r"(?:h\b|hours?\b|hr\b)"}
        u_pat = u_pat_map.get(u_norm, re.escape(unit))
        unit_rx = re.compile(r"(?<![\d.])" + re.escape(num) + r"\s*" + u_pat, re.I)
        s_matches = list(unit_rx.finditer(src_text)) or list(num_rx.finditer(src_text))
        if not s_matches:
            continue
        best_s_win, best_s_props, best_sm, any_overlap = "", [], None, False
        for sm in s_matches[:15]:
            # Prefer tight window (mostly preceding 32 chars + following 18 chars in English scientific prose)
            s_lo, s_hi = max(0, sm.start() - 34), min(len(src_text), sm.end() + 20)
            s_win = _clean_ws(src_text[s_lo:s_hi])
            s_props = _local_prop_labels(s_win)
            if not s_props:
                s_lo2, s_hi2 = max(0, sm.start() - 55), min(len(src_text), sm.end() + 35)
                s_win = _clean_ws(src_text[s_lo2:s_hi2])
                s_props = _local_prop_labels(s_win)
            if set(c_props) & set(s_props):
                any_overlap = True
                best_s_win, best_s_props, best_sm = s_win, s_props, sm
                break
            if s_props and not best_s_props:
                best_s_win, best_s_props, best_sm = s_win, s_props, sm
        if not best_s_props:
            continue
        # Only flag mismatch when BOTH sides identify explicit properties with zero overlap AND
        # the primary property directly modifying the number differs (e.g. morphology vs thickness)
        mismatch = not any_overlap and not (set(c_props) & set(best_s_props))
        # Special guard: if manuscript mentions a secondary context term (e.g., "聚酰胺活性层呈约 95 nm 的纳米脊谷形貌"),
        # check the immediate ±16-char modifier of the number on both sides to catch exact referent swaps!
        if best_sm is not None and (not mismatch and (len(c_props) > 1 or len(best_s_props) > 1)):
            c_tight = _local_prop_labels(clause[max(0, cm.start() - 10):min(len(clause), cm.end() + 18)])
            s_tight = _local_prop_labels(src_text[max(0, best_sm.start() - 28):min(len(src_text), best_sm.end() + 10)])
            if c_tight and s_tight and not (set(c_tight) & set(s_tight)):
                mismatch = True
                c_props, best_s_props = c_tight, s_tight
        out.append({
            "quantity": q,
            "claim_context": _clean_ws(c_win),
            "source_context": best_s_win,
            "claim_properties": c_props,
            "source_properties": best_s_props,
            "mismatch": mismatch,
        })
    return out


def _clean_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _split_source_units(text: str) -> list:
    """Split source text into clean sentence/paragraph units (handles both English spaces and unspaced CJK '。！？')."""
    units = []
    for para in re.split(r"\r?\n\s*\r?\n", text or ""):
        p = _clean_ws(para)
        if not p:
            continue
        sents = re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*", p)
        for s in sents:
            s = s.strip()
            if s:
                units.append(s)
    return units


def detect_semantic_risks(sentence: str, passage: str, source_text: str, entry: dict) -> list:
    """Deterministic semantic risk signals surfaced to the agent in claim_check.json and claim_review.txt."""
    risks = []
    full_src = (source_text or passage or "")[:12000]
    if not full_src.strip():
        return risks
    is_xling = tn.has_cjk(sentence) != tn.has_cjk(full_src[:2000])
    if is_xling:
        risks.append("cross_lingual")
    # Inspect the matched passage for same-language claims (avoids unrelated intro/discussion false positives),
    # and the fuller text (up to 4000 chars) for cross-lingual PDFs where lexical overlap is zero.
    src = full_src[:4000] if is_xling else (passage or full_src[:1500])
    cont = (entry.get("container") or "") + " " + (entry.get("title") or "")
    first_fam = tn.parse_name((entry.get("authors") or [""])[0])["family"].lower() if entry.get("authors") else ""
    other_cites = [m.group(0) for m in _OTHER_AUTHOR_CITE_RE.finditer(src)]
    has_other_author = any(first_fam and first_fam not in oc.lower() for oc in other_cites)
    if _SECONDARY_SRC_RE.search(src) or (re.search(r"\breview\b|综述", cont, re.I) and has_other_author):
        risks.append("secondary_citation_cue")
    if _POLARITY_SRC_RE.search(src) and (_POLARITY_CLAIM_RE.search(sentence) or re.search(r"\bfar\s+below\b|\brather\s+than\b|\binstead\s+of\b", src, re.I)):
        risks.append("polarity_or_negation_cue")
    if _SCOPE_SRC_RE.search(src) and _SCOPE_CLAIM_RE.search(sentence):
        risks.append("scope_caveat_cue")
    if _METHOD_CLAIM_RE.search(sentence) and _METHOD_SRC_RE.search(src):
        risks.append("method_or_clinical_mismatch")
    return risks


def best_passage(sentence: str, text: str, window: int = 3, max_chars: int = 650):
    """Return (score, passage, common_terms). Never returns empty passage when text is non-empty:
    scores lexical + language-independent numeric overlap first, and falls back to salient abstract/results/caveat passages."""
    if not (text or "").strip():
        return 0.0, "", []
    sents = _split_source_units(text)
    if not sents:
        return 0.0, _clean_ws(text)[:max_chars], []
    # Exclude bare 4-digit years so publication dates in PDF headers never hijack passage selection
    st = [t for t in tn.tokens(sentence) if not re.fullmatch(r"(?:19|20)\d\d", t)]
    claim_q = [q for q in claim_quantities(sentence, {}) if not re.fullmatch(r"(?:19|20)\d\d年?", q)]
    best = (0.0, "", [])
    best_combined = -1.0
    for i in range(len(sents)):
        chunk = " ".join(sents[i:i + window])
        s, common = _overlap(st, tn.tokens(chunk))
        q_hits = sum(1 for q in claim_q if _quantity_in(q, [], chunk)) if claim_q else 0
        comb = s + 0.35 * q_hits
        if comb > best_combined and (s > 0 or q_hits > 0):
            best_combined = comb
            best = (s, chunk[:max_chars], common)
    if best[1]:
        return best
    # Zero lexical & numeric overlap (e.g. cross-lingual CN claim -> EN PDF): extract highest-signal salient passage
    salient_best = (-1.0, "")
    for i in range(len(sents)):
        chunk = " ".join(sents[i:i + window])
        # Skip pure citation/header lines unless nothing else exists
        sc = 0.0
        if _SALIENT_SEC_RE.search(chunk):
            sc += 3.0
        if SPEC_NUM.search(chunk) and re.search(r"\d+(?:\.\d+)?\s*(?:%|°C|℃|nm|μm|pH|bar|MPa|h\b|years?|months?)", chunk, re.I):
            sc += 2.5
        if _POLARITY_SRC_RE.search(chunk):
            sc += 2.5
        if _SCOPE_SRC_RE.search(chunk):
            sc += 2.0
        if _SECONDARY_SRC_RE.search(chunk) or _OTHER_AUTHOR_CITE_RE.search(chunk):
            sc += 2.0
        if _METHOD_SRC_RE.search(chunk):
            sc += 2.0
        if len(chunk) >= 80:
            sc += 0.5
        if sc > salient_best[0]:
            salient_best = (sc, chunk[:max_chars])
    fallback = salient_best[1] if salient_best[1] else " ".join(sents)[:max_chars]
    return 0.0, fallback, []


def _clause_for_citation(c: dict, all_cites: list) -> tuple:
    """Return (clause_text, is_multi_cite_sentence). When one sentence contains multiple distinct citation markers,
    slice the local clause belonging to marker c so cross-clause numbers never falsely trigger does_not_support."""
    sent = c.get("sentence") or ""
    span = c.get("sentence_span")
    if not sent or not span or len(span) != 2:
        return sent, False
    s0, s1 = span
    blk = c.get("block")
    si = c.get("sentence_index")
    peers = sorted(
        [x for x in all_cites if not x.get("delete") and x.get("block") == blk and x.get("sentence_index") == si],
        key=lambda x: (x.get("start", 0), x.get("end", 0)),
    )
    if len(peers) <= 1:
        return sent, False
    idx = next((i for i, x in enumerate(peers) if x is c), -1)
    if idx < 0:
        return sent, False
    c_rel_s = max(0, c.get("start", s0) - s0)
    c_rel_e = min(len(sent), max(c_rel_s, c.get("end", s1) - s0))
    # Narrative citations (e.g. 'Smith (2020) reported 95%, whereas Lee (2021) reported 40%') precede their claim clause!
    if c.get("narrative"):
        # Start after previous clause separator before this marker (or 0 for first peer)
        prev_e = max(0, peers[idx - 1].get("end", s0) - s0) if idx > 0 else 0
        pre_slice = sent[prev_e:c_rel_s]
        sep_hits = list(re.finditer(r"[,;，；]|(?:\b(?:whereas|while|but|and)\b|而|但)", pre_slice, re.I))
        cl_start = prev_e + sep_hits[-1].end() if sep_hits else (c_rel_s if idx > 0 else 0)
        # End at next peer's clause start (or sentence end for last peer)
        if idx + 1 < len(peers):
            nxt_s = min(len(sent), max(c_rel_e, peers[idx + 1].get("start", s1) - s0))
            mid_slice = sent[c_rel_e:nxt_s]
            nxt_hits = list(re.finditer(r"[,;，；]|(?:\b(?:whereas|while|but)\b|而|但)", mid_slice, re.I))
            cl_end = c_rel_e + nxt_hits[-1].start() if nxt_hits else nxt_s
        else:
            cl_end = len(sent)
        clause = sent[cl_start:cl_end].strip()
        return (clause if len(clause) >= 4 else sent), True
    rel_start = max(0, (peers[idx - 1].get("end", s0) - s0)) if idx > 0 else 0
    rel_end = c_rel_e
    clause = sent[rel_start:rel_end].strip()
    if len(clause) < 6 and idx + 1 < len(peers):
        rel_end = min(len(sent), max(rel_start, peers[idx + 1].get("start", s1) - s0))
        clause = sent[rel_start:rel_end].strip()
    return (clause if len(clause) >= 6 else sent), True


def claim_evidence(cites: list, corpus, sources: dict, lang: str = "zh") -> list:
    """sources: {eid: {'text': str, 'origin': str}} of local full text or abstracts."""
    rows = []
    for c in cites:
        if c.get("delete"):
            continue
        clause, is_multi = _clause_for_citation(c, cites)
        for eid in c.get("eids", []):
            e = corpus.by_eid.get(eid)
            if not e:
                continue
            meta_text = " ".join(filter(None, [e.get("title", ""), e.get("title_alt", ""), e.get("keywords", ""),
                                               e.get("abstract", "") or e.get("abstract_from_record", "")]))
            sent = c.get("sentence", "")
            s_meta, common = _overlap(tn.tokens(clause), tn.tokens(meta_text))
            src = sources.get(eid) or {}
            s_src, passage, common_src = best_passage(clause, src.get("text", ""))
            evidence_level = "fulltext" if src.get("text") and src.get("origin") == "fulltext" else (
                "abstract" if (e.get("abstract") or e.get("abstract_from_record") or src.get("text")) else "title_only")
            score = max(s_meta, s_src)
            screen = "strong_overlap" if score >= 0.35 else "some_overlap" if score >= 0.15 else "little_overlap"
            body_text = (src.get("text", "") + " " + (e.get("abstract", "") or e.get("abstract_from_record", ""))).strip()
            clause_q = claim_quantities(clause, c)
            # In a multi-citation sentence, never bleed another clause's quantities onto an unquantified clause
            claim_q = clause_q if (clause_q or is_multi) else claim_quantities(sent, c)
            src_q = claim_quantities(body_text, {}, is_source=True)
            missing = [q for q in claim_q if not _quantity_in(q, src_q, body_text)]
            if not passage and body_text:
                _, passage, _ = best_passage(clause, body_text)
            risks = detect_semantic_risks(clause, passage, body_text, e) if body_text else []
            q_refs = check_quantity_referents(clause, passage, body_text, [q for q in claim_q if q not in missing]) if body_text else []
            if any(x.get("mismatch") for x in q_refs) and "quantity_referent_mismatch" not in risks:
                risks.append("quantity_referent_mismatch")
            auto, basis = pre_judge(clause, e, evidence_level, score, claim_q, missing, bool(body_text),
                                    lang=lang, source_text=body_text, semantic_risks=risks, quantity_referents=q_refs)
            rows.append({"citation": c.get("id"), "citation_raw": c.get("raw", ""), "block": c.get("block"),
                         "section": c.get("section", ""),
                         "sentence": sent[:400], "key": e.get("key"),
                         "number": e.get("citation_number") or "", "entry": model.summary(e, 120),
                         "entry_source": (e.get("source") or {}).get("file", ""),
                         "evidence_level": evidence_level, "lexical_score": round(score, 3), "screen": screen,
                         "shared_terms": (common_src if s_src >= s_meta else common)[:8],
                         "best_passage": passage, "passage_origin": src.get("origin", "") or ("abstract" if body_text else ""),
                         "source_file": src.get("file", ""), "semantic_risks": risks,
                         "quantity_referent_checks": q_refs,
                         "claim_quantities": claim_q, "claim_numbers_missing_in_source": missing if body_text else [],
                         "auto_judgment": auto, "auto_basis": basis,
                         "judgment": auto, "judgment_basis": basis, "judged_by": "toolkit_rule", "method": "lexical_screen"})
    return rows


SPEC_NUM = re.compile(r"(\d+(?:\.\d+)?)\s*(%|％|°C|℃|K\b|MPa|GPa|kPa|Pa\b|nm|μm|um|mm|cm|kg|mg|g\b|mol|eV|kJ|J\b|W\b|LMH|"
                      r"L\s*m⁻²\s*h⁻¹|L/\(m2·h\)|wt%|倍|万|亿|年|h\b|min\b|s\b|天)?")


def claim_quantities(text: str, cite: dict, is_source: bool = False) -> list:
    """Numbers that carry a claim (with unit when present). Citation markers, LaTeX/Pandoc keys, DOIs, URLs
    and (when is_source=True) bibliographic volume/article-ID headers are stripped."""
    t = text or ""
    # Strip LaTeX \cite/\Cite{...}, Pandoc [@...], Markdown [^1], and fullwidth 【12】 markers
    t = re.sub(r"\\(?:cite|citep|citet|citealp|citealt|parencite|textcite|autocite|footcite|supercite|citeauthor|citeyear|nocite|smartcite)\*?(?:\s*\[[^\]]*\]){0,2}\s*\{[^}]*\}", " ", t, flags=re.I)
    t = re.sub(r"\[[^\[\]]*?-?@[\w:.#$%&\-+?<>~/]+[^\[\]]*\]", " ", t)
    t = re.sub(r"\[\^[^\]]+\]|\[[\d,\-–\s?]+\]|<sup>.*?</sup>|[［【][\d,\-–\s?]+[］】]|[⁰¹²³⁴⁵⁶⁷⁸⁹˒⁻]+", " ", t)
    t = re.sub(r"[(（][^()（）]*?(?:19|20)\d\d[a-z]?[^()（）]{0,20}[)）]", " ", t)
    # Strip DOIs, URLs, ISBN/ISSN strings so 10.5555 / 2020.01 / 978-... never leak as scientific quantities
    t = re.sub(r"(?i)(?:doi[:\s]*)?10\.\d{4,9}/[^\s,;)}\]]+", " ", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"(?i)(?:ISBN|ISSN)[:\s]*[\d\-X]+", " ", t)
    if is_source:
        # Strip journal header metadata (e.g. 'Water Research 170(2) (2020) 115342', 'Vol. 170', 'pp. 44-52')
        t = re.sub(r"(?i)\b(?:vol\.?|volume|no\.?|issue|pp?\.?)\s*\d+(?:\s*[-–]\s*\d+)?", " ", t)
        t = re.sub(r"\b\d{1,4}\s*\(\d{1,3}\)\s*(?:\(\d{4}\))?\s*\d{3,8}\b", " ", t)
    out = []
    for m in SPEC_NUM.finditer(t):
        v, u = m.group(1), (m.group(2) or "").strip()
        if not u and (len(v) == 4 and v[:2] in ("19", "20")):
            if is_source:
                continue
            u = "year"
        if not u and "." not in v:
            iv = int(float(v))
            if iv < 10:
                continue
            if is_source and iv >= 10000:
                continue
        out.append(v + (u if u != "year" else "") if u != "year" else v)
    return list(dict.fromkeys(out))


def _quantity_in(q: str, src_q: list, text: str) -> bool:
    num = re.match(r"\d+(?:\.\d+)?", q).group(0)
    unit = q[len(num):]
    for s in src_q:
        sn = re.match(r"\d+(?:\.\d+)?", s).group(0)
        if abs(float(sn) - float(num)) < 1e-9 and (not unit or not s[len(sn):] or unit[:1] == s[len(sn):][:1]
                                                   or {unit, s[len(sn):]} <= {"%", "％"}):
            return True
    return bool(re.search(r"(?<![\d.])" + re.escape(num) + r"(?![\d.])", text))


def _norm_unit(u: str) -> str:
    u = (u or "").strip()
    if u in ("%", "％"):
        return "%"
    if u in ("℃", "°C", "°c"):
        return "°C"
    if u in ("μm", "µm", "um"):
        return "um"
    return u.lower()


def _same_unit(a: str, b: str) -> bool:
    ua = _norm_unit(a[len(re.match(r"\d+(?:\.\d+)?", a).group(0)):])
    ub = _norm_unit(b[len(re.match(r"\d+(?:\.\d+)?", b).group(0)):])
    return bool(ua) and ua == ub


def pre_judge(sentence, e, level, score, claim_q, missing, has_text, lang: str = "zh", source_text: str = "", semantic_risks: list = None, quantity_referents: list = None):
    """Conservative rule-based judgment; the agent may confirm or override it with a stated basis."""
    zh = lang == "zh"
    risks = [r for r in (semantic_risks or []) if r != "cross_lingual"]
    is_xling = "cross_lingual" in (semantic_risks or [])
    q_mismatches = [x for x in (quantity_referents or []) if x.get("mismatch")]
    if claim_q and has_text and missing:
        ev_text = (source_text or e.get('abstract') or e.get('abstract_from_record') or '')[:3000]
        ev_q = claim_quantities(ev_text, {}, is_source=True)
        reported = ', '.join(ev_q[:6]) or ('无' if zh else 'none')
        if level == "fulltext":
            if zh:
                tail = f"（全文/摘要报告的数值：{reported}）" if ev_q else "（已核对所提供的全文，未检出该数值）"
                return ("does_not_support", f"数值 {', '.join(missing)} 未出现在所引文献全文中{tail}")
            tail = f" (source quantities: {reported})" if ev_q else " (not found in the provided full text)"
            return ("does_not_support", f"quantities {', '.join(missing)} not found in cited full text{tail}")
        conflict = [q for q in missing if re.match(r"\d", q) and any(_same_unit(q, r) for r in ev_q)]
        if conflict:
            if zh:
                return ("does_not_support", f"数值 {', '.join(conflict)} 与所引文献摘要中同类数值不符（摘要报告：{reported}）；"
                                            f"若全文另有该数值请改判")
            return ("does_not_support", f"quantities {', '.join(conflict)} conflict with same-unit values in abstract "
                                        f"(abstract reports: {reported}); override if full text reports them")
        if zh:
            return ("partial", f"证据不足：数值 {', '.join(missing)} 未见于所引文献摘要（摘要报告的数值：{reported}），需核对全文")
        return ("partial", f"insufficient evidence: {', '.join(missing)} not in abstract (abstract reports: {reported}); check full text")
    if claim_q and has_text and not missing:
        if q_mismatches:
            qm = q_mismatches[0]
            cp = "/".join(qm.get("claim_properties") or [])
            sp = "/".join(qm.get("source_properties") or [])
            if zh:
                return ("partial", f"数值 {qm['quantity']} 见于原文，但所修饰的物理量/所指不同（稿件指向 {cp}，原文指向 {sp}），"
                                   f"建议保持作者原文并在人工确认项给出建议措辞")
            return ("partial", f"quantity {qm['quantity']} appears in source, but its modified referent differs "
                               f"(manuscript: {cp} vs source: {sp}); keep author prose and suggest revised wording for human check")
        if risks:
            rstr = ", ".join(risks)
            if zh:
                return ("partial", f"数值 {', '.join(claim_q)} 见于原文，但检出语义风险信号（{rstr}），请对照原文段落核判")
            return ("partial", f"quantities {', '.join(claim_q)} appear in source, but semantic risk flagged ({rstr}); verify passage")
        if score >= 0.15:
            if zh:
                return ("supports", f"数值 {', '.join(claim_q)} 与论断用词均见于所引文献{'全文' if level == 'fulltext' else '摘要'}")
            return ("supports", f"quantities {', '.join(claim_q)} and claim terms appear in cited {'full text' if level == 'fulltext' else 'abstract'}")
        return ("partial", f"数值 {', '.join(claim_q)} 见于所引文献，但主题词重合少，需核对语境" if zh else
                           f"quantities {', '.join(claim_q)} appear in source, but topic overlap is low; check context")
    if has_text and score < 0.12:
        if is_xling:
            rnote = f"（检出语义风险：{', '.join(risks)}）" if (zh and risks) else (f" (risks: {', '.join(risks)})" if risks else "")
            return ("cannot_judge", f"跨语种引文，已提取原文关键段落供语义核对{rnote}" if zh else
                                    f"cross-lingual citation; inspect extracted source passage for polarity/scope/attribution{rnote}")
        return ("cannot_judge", "论断与所引文献摘要几乎没有共同主题词，可能引用错位，需人工核对原文" if zh else
                                "minimal topic overlap between claim and abstract; possible mis-citation, check source")
    if has_text and score >= 0.35:
        if risks:
            rstr = ", ".join(risks)
            return ("partial", f"论断主题词见于原文，但检出语义风险（{rstr}），请核对极性/范围/出处" if zh else
                               f"topic terms overlap, but semantic risk flagged ({rstr}); verify polarity/scope/attribution")
        return ("supports", "论断的主要概念均见于所引文献摘要（未逐字核对）" if zh else
                            "main claim concepts appear in cited abstract (verify polarity/scope)")
    if has_text:
        return ("partial", "所引文献摘要与论断部分相关，具体结论需核对原文" if zh else
                           "cited abstract is partially related to claim; verify exact conclusion in source")
    if claim_q:
        return ("cannot_judge", f"论断含数值 {', '.join(claim_q)}，但只有题名、无摘要或全文，无法核对" if zh else
                                f"claim states {', '.join(claim_q)}, but only title is available (no abstract/full text)")
    if score < 0.1:
        return ("cannot_judge", "仅有题名，题名与论断无共同主题词，无法判断" if zh else
                                "title only with no shared terms; cannot judge")
    return ("cannot_judge", "仅有题名，题名与论断主题相关，但无摘要或全文证据" if zh else
                            "title only (topically related, but no abstract or full-text evidence)")
