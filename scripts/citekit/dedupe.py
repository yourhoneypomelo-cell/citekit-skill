"""Explainable deduplication of bibliographic entries.

Each pair gets a decision with named evidence. Merge rules, strongest first:
  M0 same ISBN-13 (books and chapters; normalized from ISBN-10)
  M1 same normalized DOI (not two different preprint versions of distinct works)
  M2 same arXiv/PMID identifier
  M3 preprint <-> published version: title similarity >= 0.90, same first-author surname, years within 2,
     one side is a preprint (arXiv/bioRxiv/... DOI, arXiv id, or 'preprint' container)
  M4 same normalized title (>= 0.97) + same first-author surname + same year (or one year missing),
     no conflicting DOI, volume or pages
  M5 bilingual pair: entry's title_alt (translated title) matches the other's title, same year,
     and the CJK author transliterates to the same surname (pinyin initial check), or a shared DOI
Never merge on: same author only, similar title with different year > 2, different non-preprint DOIs,
conference vs journal version with different titles (reported as 'related, kept separate').
Ambiguous pairs (similar title 0.85-0.97 without a rule above) are reported for human review.
"""
from __future__ import annotations

import os
import re

from . import model, pinyin_surnames
from . import textnorm as tn


def _year(e):
    try:
        return int(e.get("year") or 0)
    except ValueError:
        return 0


def _conflicts(a, b) -> list:
    out = []
    for f in ("volume", "issue", "pages", "year", "container"):
        va, vb = (a.get(f) or "").strip().lower(), (b.get(f) or "").strip().lower()
        if va and vb and va != vb:
            if f == "pages" and va.split("-")[0] == vb.split("-")[0]:
                continue
            if f == "container" and (tn.title_similarity(va, vb) > 0.8 or va.replace(".", "") in vb.replace(".", "")
                                     or vb.replace(".", "") in va.replace(".", "")):
                continue
            out.append({"field": f, "a": a.get(f), "b": b.get(f)})
    return out


def _given_initials(e: dict) -> str:
    a = (e.get("authors") or [""])[0]
    return tn.initials(tn.parse_name(a)["given"], with_periods=False).replace(" ", "")


def _surname_match(a, b) -> bool:
    ka, kb = model.first_author_key(a), model.first_author_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        # same surname: when both records give given names, their initials must agree (Li J vs Li K are different people)
        ia, ib = _given_initials(a), _given_initials(b)
        if ia and ib and not tn.has_cjk(ia + ib):
            return ia == ib
        return True
    ca, cb = "|" in ka, "|" in kb
    if ca != cb:
        return cross_script_surname(a if ca else b, b if ca else a)
    if not ca and not cb:
        # particles: 'van der Veen' and 'Veen' are one surname
        return tn.surname_core((a.get("authors") or [""])[0]) == tn.surname_core((b.get("authors") or [""])[0])
    return False


def cross_script_surname(zh: dict, en: dict) -> bool:
    """First author of a Chinese record and of an English record share the surname (pinyin table)."""
    za, ea = (zh.get("authors") or [""])[0], (en.get("authors") or [""])[0]
    if not za or not ea:
        return False
    lat = tn.surname_key(ea)
    p = tn.parse_name(ea)
    cands = {lat, tn.surname_key(p["given"].split()[-1]) if p["given"] else ""}
    return any(r in cands for r in pinyin_surnames.readings(re.sub(r"\s+", "", za)))


def same_fingerprint(a, b) -> bool:
    """Same year, volume, issue and first page: the bibliographic fingerprint of one printed article."""
    fa = (a.get("year"), (a.get("volume") or "").lstrip("0"), (a.get("issue") or "").lstrip("0"),
          tn.clean_pages(a.get("pages", "")).split("-")[0] or a.get("article_number", ""))
    fb = (b.get("year"), (b.get("volume") or "").lstrip("0"), (b.get("issue") or "").lstrip("0"),
          tn.clean_pages(b.get("pages", "")).split("-")[0] or b.get("article_number", ""))
    return all(fa[:2]) and all(fb[:2]) and bool(fa[3]) and fa == fb


_SERIES_PART_RE = re.compile(
    r"\b(?:study|part|paper|report|vol(?:ume)?|section|chapter|series|phase|no\.?|number)\s*([0-9]+|[ivx]+)\b"
    r"|(?:[:\-–—]\s*|,\s*)([ivx]{1,4})\s*$"
    r"|\(([0-9]+|[ivx]{1,4})\)"
    r"|第([一二三四五六七八九十\d]+)[部分篇卷章期]"
    r"|[（(]([一二三四五六七八九十上中下ⅠⅡⅢⅣⅤ]+)[）)]",
    re.I,
)
_PART_NORM = {
    "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10",
    "Ⅰ": "1", "Ⅱ": "2", "Ⅲ": "3", "Ⅳ": "4", "Ⅴ": "5",
    "一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
}


def _distinct_series_part(ta: str, tb: str) -> bool:
    """True when two titles carry explicit, different series/part numbers (Study 1 vs 11, Part I vs II, Phase I vs II, （一） vs （二）)."""
    def _extract(t):
        out = []
        for m in _SERIES_PART_RE.finditer(t or ""):
            tok = next((g for g in m.groups() if g), "").strip()
            low = tok.lower()
            out.append(_PART_NORM.get(tok, _PART_NORM.get(low, low)))
        return out
    pa, pb = _extract(ta), _extract(tb)
    return bool(pa and pb and pa != pb)


def compare(a: dict, b: dict) -> dict:
    """Return {'decision': merge|related|ambiguous|distinct, 'rule':..., 'evidence': [...], 'score': float}."""
    ev = []
    da, db = a.get("doi", ""), b.get("doi", "")
    sim = tn.title_similarity(a.get("title", ""), b.get("title", ""))
    alt = max(tn.title_similarity(a.get("title_alt", ""), b.get("title", "")),
              tn.title_similarity(a.get("title", ""), b.get("title_alt", "")),
              tn.title_similarity(a.get("title_alt", ""), b.get("title_alt", "")) if a.get("title_alt") and b.get("title_alt") else 0)
    same_author = _surname_match(a, b)
    ya, yb = _year(a), _year(b)
    pre_a, pre_b = model.is_preprint(a), model.is_preprint(b)
    ia, ib = tn.isbn13(a.get("isbn", "")), tn.isbn13(b.get("isbn", ""))
    if ia and ib and ia == ib and a.get("title") and b.get("title"):
        # Distinct chapters in the same edited book share an ISBN-13: never merge unless titles also match
        is_chap = a.get("type") == "chapter" or b.get("type") == "chapter"
        if (not is_chap and (sim >= 0.65 or alt >= 0.75)) or (is_chap and sim >= 0.85):
            return {"decision": "merge", "rule": "M0_same_isbn", "evidence": [f"same ISBN-13 {ia}"], "score": 1.0,
                    "conflicts": [c for c in _conflicts(a, b) if c["field"] in ("year",)]}
        if is_chap:
            return {"decision": "related", "rule": "R3_same_isbn_distinct_chapters",
                    "evidence": [f"same ISBN-13 {ia}", "distinct chapters from the same edited book kept separate"],
                    "score": 0.4, "conflicts": []}
    if da and db and da == db:
        ev.append(f"same DOI {da}")
        conf = _conflicts(a, b)
        return {"decision": "merge", "rule": "M1_same_doi", "evidence": ev, "score": 1.0, "conflicts": conf}
    for idf in ("arxiv", "pmid"):
        if a.get(idf) and b.get(idf) and a[idf] == b[idf]:
            return {"decision": "merge", "rule": f"M2_same_{idf}", "evidence": [f"same {idf} {a[idf]}"], "score": 1.0,
                    "conflicts": _conflicts(a, b)}
    distinct_part = _distinct_series_part(a.get("title", ""), b.get("title", ""))
    if (pre_a != pre_b) and sim >= 0.90 and same_author and not distinct_part and (not ya or not yb or abs(ya - yb) <= 2):
        ev = [f"title similarity {sim:.2f}", "same first-author surname",
              f"years {a.get('year') or '?'} / {b.get('year') or '?'}",
              f"{'first' if pre_a else 'second'} entry is a preprint"]
        return {"decision": "merge", "rule": "M3_preprint_published", "evidence": ev, "score": 0.95,
                "conflicts": [c for c in _conflicts(a, b) if c["field"] not in ("year", "container", "volume", "issue", "pages")]}
    if sim >= 0.97 and same_author and not distinct_part and (not ya or not yb or ya == yb):
        conf = _conflicts(a, b)
        doi_conflict = da and db and da != db
        hard = [c for c in conf if c["field"] in ("volume", "pages")]
        if not doi_conflict and not hard:
            ev = [f"title similarity {sim:.2f}", "same first-author surname", f"year {a.get('year') or b.get('year') or '?'}"]
            if da or db:
                ev.append("DOI present on one side only")
            return {"decision": "merge", "rule": "M4_title_author_year", "evidence": ev, "score": 0.9, "conflicts": conf}
        reason = "different DOIs" if doi_conflict else "conflicting " + "/".join(c["field"] for c in hard)
        return {"decision": "ambiguous", "rule": "A1_same_title_conflicting_ids",
                "evidence": [f"title similarity {sim:.2f}", "same first author", reason], "score": 0.6, "conflicts": conf}
    if alt >= 0.92 and (not ya or not yb or ya == yb):
        ev = [f"translated title matches ({alt:.2f})", f"year {a.get('year') or b.get('year') or '?'}"]
        if same_author or (tn.has_cjk(" ".join(a.get("authors") or [])) != tn.has_cjk(" ".join(b.get("authors") or []))):
            if len(a.get("authors") or []) and len(b.get("authors") or []) and \
                    len(a["authors"]) != len(b["authors"]) and abs(len(a["authors"]) - len(b["authors"])) > 1:
                return {"decision": "ambiguous", "rule": "A2_bilingual_author_count_differs", "evidence": ev, "score": 0.6,
                        "conflicts": _conflicts(a, b)}
            ev.append("author count consistent" if len(a.get("authors") or []) == len(b.get("authors") or []) else "author count within 1")
            return {"decision": "merge", "rule": "M5_bilingual_versions", "evidence": ev, "score": 0.85,
                    "conflicts": [c for c in _conflicts(a, b) if c["field"] not in ("container",)]}
    cjk_a, cjk_b = tn.has_cjk(a.get("title", "")), tn.has_cjk(b.get("title", ""))
    if cjk_a != cjk_b and same_fingerprint(a, b):
        zh, en = (a, b) if cjk_a else (b, a)
        if cross_script_surname(zh, en):
            na, nb = len(a.get("authors") or []), len(b.get("authors") or [])
            ev = [f"one Chinese and one English record with the same year {a.get('year')}, volume {a.get('volume')}, "
                  f"issue {a.get('issue') or '-'} and first page {tn.clean_pages(a.get('pages', '')).split('-')[0] or a.get('article_number')}",
                  f"first author {(zh.get('authors') or [''])[0]} = {(en.get('authors') or [''])[0]} (pinyin surname)",
                  f"author count {na} / {nb}"]
            if abs(na - nb) <= 1:
                return {"decision": "merge", "rule": "M6_bilingual_fingerprint", "evidence": ev, "score": 0.85,
                        "conflicts": [c for c in _conflicts(a, b) if c["field"] not in ("container",)]}
            return {"decision": "ambiguous", "rule": "A6_bilingual_fingerprint_author_count", "evidence": ev, "score": 0.6,
                    "conflicts": []}
        return {"decision": "ambiguous", "rule": "A7_bilingual_fingerprint_author_unconfirmed",
                "evidence": [f"same year/volume/issue/first page, but first-author surnames could not be matched: "
                             f"{(zh.get('authors') or ['?'])[0]} / {(en.get('authors') or ['?'])[0]}"], "score": 0.5, "conflicts": []}
    if pre_a != pre_b and sim >= 0.80 and same_author:
        return {"decision": "ambiguous", "rule": "A3_possible_preprint_version",
                "evidence": [f"title similarity {sim:.2f}", "same first author", "one side preprint"], "score": 0.55,
                "conflicts": _conflicts(a, b)}
    if sim >= 0.85 and same_author:
        ya_yb = f"years {a.get('year')}/{b.get('year')}"
        ctype = {a.get("type"), b.get("type")}
        if ctype == {"conference", "article"}:
            return {"decision": "related", "rule": "R1_conference_journal_versions",
                    "evidence": [f"title similarity {sim:.2f}", "same first author", "conference vs journal", ya_yb],
                    "score": 0.5, "conflicts": []}
        if distinct_part or (sim < 0.97 and ya and yb and abs(ya - yb) > 1):
            return {"decision": "distinct", "rule": "", "evidence": [], "score": sim}
        return {"decision": "ambiguous", "rule": "A4_similar_title_same_author",
                "evidence": [f"title similarity {sim:.2f}", "same first author", ya_yb], "score": 0.5, "conflicts": []}
    if sim >= 0.97 and not same_author:
        same_sur = model.first_author_key(a) and model.first_author_key(a) == model.first_author_key(b)
        rule = "A8_same_title_same_surname_other_initial" if same_sur else "A5_same_title_different_authors"
        detail = ("same surname but different given-name initials: probably different people" if same_sur
                  else "first authors differ")
        return {"decision": "ambiguous", "rule": rule,
                "evidence": [f"title similarity {sim:.2f}", detail], "score": 0.4, "conflicts": []}
    ctype = {a.get("type"), b.get("type")}
    if same_author and ctype == {"conference", "article"} and sim >= 0.6 and (not ya or not yb or abs(ya - yb) <= 3):
        na, nb = tn.norm_title(a.get("title", "")), tn.norm_title(b.get("title", ""))
        if na and nb and (na in nb or nb in na or sim >= 0.7):
            return {"decision": "related", "rule": "R1_conference_journal_versions",
                    "evidence": [f"title similarity {sim:.2f}", "same first author", "conference paper and journal article",
                                 f"years {a.get('year')}/{b.get('year')}"], "score": 0.45, "conflicts": []}
    if same_author and ya and ya == yb and not (da and db and da == db):
        return {"decision": "related", "rule": "R2_same_author_same_year_different_work",
                "evidence": [f"same first author {(a.get('authors') or [''])[0]} and year {ya}",
                             f"title similarity {sim:.2f}", "different titles or venues: kept apart"], "score": 0.3, "conflicts": []}
    return {"decision": "distinct", "rule": "", "evidence": [], "score": sim}


RULES = {
    "M0_same_isbn": "merge: same ISBN-13 (ISBN-10 normalized)",
    "M1_same_doi": "merge: same normalized DOI",
    "M2_same_arxiv": "merge: same arXiv identifier", "M2_same_pmid": "merge: same PMID",
    "M3_preprint_published": "merge: one record is a preprint, title similarity >= 0.90, same first-author surname, years within 2",
    "M4_title_author_year": "merge: title similarity >= 0.97, same first author, same year, no conflicting DOI/volume/pages",
    "M5_bilingual_versions": "merge: one record's translated title matches the other's title (>= 0.92), same year, author count within 1",
    "M6_bilingual_fingerprint": "merge: a Chinese and an English record with the same year, volume, issue and first page, first-author surname equal in pinyin",
    "A1_same_title_conflicting_ids": "review: same title and author but different DOI, volume or pages",
    "A2_bilingual_author_count_differs": "review: translated titles match but author counts differ by more than 1",
    "A3_possible_preprint_version": "review: one side preprint, title similarity 0.80-0.90",
    "A4_similar_title_same_author": "review: title similarity 0.85-0.97, same first author",
    "A5_same_title_different_authors": "review: same title, different first authors",
    "A6_bilingual_fingerprint_author_count": "review: bilingual fingerprint matches but author counts differ",
    "A7_bilingual_fingerprint_author_unconfirmed": "review: bilingual fingerprint matches but surnames could not be matched",
    "A8_same_title_same_surname_other_initial": "review: same title and surname but different given-name initials (likely different people)",
    "R1_conference_journal_versions": "kept apart, listed: conference paper and its journal version",
    "R2_same_author_same_year_different_work": "kept apart, listed: same first author and year, different work (same-name guard)",
    "R3_same_isbn_distinct_chapters": "kept apart, listed: distinct chapters sharing one edited-book ISBN-13",
}


def _choose_primary(group: list) -> dict:
    def rank(e):
        return (0 if model.is_preprint(e) else 1, 1 if e.get("doi") else 0, 1 if e.get("volume") else 0,
                model.completeness(e), -(e.get("source", {}).get("index") or 0))
    return max(group, key=rank)


def _is_abbrev(v) -> bool:
    v = str(v or "").strip()
    return bool(v) and (v.isupper() or bool(re.fullmatch(r"(?:[A-Z]{2,6}\.?\s*)+", v)))


def merge_group(group: list) -> tuple:
    """Merge entries; returns (merged_entry, field_log)."""
    primary = _choose_primary(group)
    merged = model.copy_entry(primary)
    log = []
    for e in group:
        if e is primary:
            continue
        for f in model.FIELDS:
            if f in ("key", "citation_number"):
                continue
            pv, ov = merged.get(f), e.get(f)
            if ov and not pv:
                merged[f] = model.copy_entry({"x": ov})["x"]
                log.append({"field": f, "action": "filled", "value": ov if not isinstance(ov, list) else "; ".join(ov),
                            "from": e.get("key")})
            elif ov and pv and f == "container" and _is_abbrev(pv) and not _is_abbrev(ov):
                # 'WATER RES' vs 'Water Research': keep the fuller journal name
                log.append({"field": "container", "action": "replaced_abbreviation", "value": pv, "from": e.get("key")})
                merged[f] = ov
            elif ov and pv and f in ("title",) and tn.has_cjk(str(ov)) != tn.has_cjk(str(pv)) and not merged.get("title_alt"):
                merged["title_alt"] = ov
                log.append({"field": "title_alt", "action": "kept_other_language_title", "value": ov, "from": e.get("key")})
    merged.setdefault("extra", {})["merged_from"] = [e.get("key") for e in group]
    pre = [e for e in group if model.is_preprint(e) and e is not primary]
    if pre:
        merged["extra"]["preprint_versions"] = [{"key": p.get("key"), "doi": p.get("doi"), "arxiv": p.get("arxiv"),
                                                 "year": p.get("year")} for p in pre]
    return merged, log


def dedupe(entries: list) -> dict:
    """Returns {'entries': [...], 'groups': [...], 'ambiguous': [...], 'related': [...], 'key_map': {old: new}}."""
    n = len(entries)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    decisions = {}
    ambiguous, related = [], []
    for i in range(n):
        for j in range(i + 1, n):
            d = compare(entries[i], entries[j])
            if d["decision"] == "merge":
                decisions[(i, j)] = d
                parent[find(j)] = find(i)
            elif d["decision"] == "ambiguous":
                ambiguous.append({"a": entries[i].get("key"), "b": entries[j].get("key"), "rule": d["rule"],
                                  "evidence": d["evidence"], "a_summary": model.summary(entries[i]),
                                  "b_summary": model.summary(entries[j]), "action": "kept separate; needs human check"})
            elif d["decision"] == "related":
                related.append({"a": entries[i].get("key"), "b": entries[j].get("key"), "rule": d["rule"],
                                "evidence": d["evidence"], "action": "kept separate"})
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    # keep the library's original record order (source file, then index) rather than graph-root order, so the
    # formatted list follows the library even after merges change the union-find roots
    def src_pos(i):
        src = entries[i].get("source") or {}
        f = src.get("file") or ""
        return (os.path.basename(f), src.get("index") or 0, i)

    out, report_groups, key_map = [], [], {}
    for root in sorted(groups, key=lambda r: src_pos(min(groups[r], key=src_pos))):
        idxs = groups[root]
        if len(idxs) == 1:
            e = entries[idxs[0]]
            out.append(e)
            key_map[e.get("key")] = e.get("key")
            continue
        members = [entries[i] for i in idxs]
        merged, log = merge_group(members)
        keep_key = _choose_primary(members).get("key")
        merged["key"] = keep_key
        nums = sorted({m.get("citation_number") for m in members if m.get("citation_number")}, key=lambda x: int(x) if str(x).isdigit() else 9999)
        if nums:
            merged["citation_number"] = nums[0]
            merged.setdefault("extra", {})["merged_numbers"] = nums
        pair_ev = []
        for a in idxs:
            for b in idxs:
                if (a, b) in decisions:
                    d = decisions[(a, b)]
                    pair_ev.append({"a": entries[a].get("key"), "b": entries[b].get("key"), "rule": d["rule"],
                                    "evidence": d["evidence"], "conflicts": d.get("conflicts", [])})
        for m in members:
            key_map[m.get("key")] = keep_key
        report_groups.append({"kept": keep_key, "merged": [m.get("key") for m in members if m.get("key") != keep_key],
                              "members": [{"key": m.get("key"), "summary": model.summary(m), "doi": m.get("doi", ""),
                                           "citation_number": m.get("citation_number", ""),
                                           "source": m.get("source", {})} for m in members],
                              "pairs": pair_ev, "field_log": log,
                              "old_numbers": nums})
        out.append(merged)
    # Remove any ambiguous/related pairs whose members ended up transitively merged into the same surviving entry
    ambiguous = [x for x in ambiguous if key_map.get(x["a"], x["a"]) != key_map.get(x["b"], x["b"])]
    related = [x for x in related if key_map.get(x["a"], x["a"]) != key_map.get(x["b"], x["b"])]
    for x in ambiguous + related:
        x["a"] = key_map.get(x["a"], x["a"])
        x["b"] = key_map.get(x["b"], x["b"])
    return {"entries": out, "groups": report_groups, "ambiguous": ambiguous, "related": related, "key_map": key_map}
