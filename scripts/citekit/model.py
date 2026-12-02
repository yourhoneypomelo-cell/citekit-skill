"""Canonical bibliographic entry model shared by every parser and writer.

An entry is a plain dict so it serializes to JSON without adapters. Canonical keys:

key, type, title, title_alt, authors[list], editors[list], year, month, date, container, volume,
issue, pages, article_number, doi, url, publisher, place, school, edition, isbn, issn, language,
abstract, keywords, note, accessed, number_id (patent/standard/report number), arxiv, pmid,
citation_number, raw, source{file,format,index,line}, extra{}, parse_confidence, parse_pattern.
"""
from __future__ import annotations

import copy
import re

from . import textnorm as tn

TYPES = ("article", "book", "chapter", "conference", "proceedings", "thesis", "report", "patent", "standard",
         "webpage", "preprint", "dataset", "software", "newspaper", "other")

FIELDS = ("key", "type", "title", "title_alt", "authors", "editors", "year", "month", "date", "container",
          "volume", "issue", "pages", "article_number", "doi", "url", "publisher", "place", "school", "edition",
          "isbn", "issn", "language", "abstract", "keywords", "note", "accessed", "number_id", "arxiv", "pmid",
          "citation_number")

REQUIRED = {
    "article": ("authors", "title", "container", "year"),
    "book": ("authors", "title", "publisher", "year"),
    "chapter": ("authors", "title", "container", "publisher", "year"),
    "conference": ("authors", "title", "container", "year"),
    "proceedings": ("title", "year"),
    "thesis": ("authors", "title", "school", "year"),
    "report": ("title", "year"),
    "patent": ("authors", "title", "number_id", "year"),
    "standard": ("title", "number_id"),
    "webpage": ("title", "url"),
    "preprint": ("authors", "title", "year"),
    "dataset": ("title", "year"),
    "software": ("title",),
    "newspaper": ("title", "container", "date"),
    "other": ("title",),
}

RECOMMENDED = {
    "article": ("volume", "pages", "doi"),
    "conference": ("pages", "doi"),
    "chapter": ("pages",),
    "book": ("place",),
}


def new_entry(**kw) -> dict:
    e = {"key": "", "type": "other", "title": "", "authors": [], "year": "", "extra": {}, "source": {}}
    e.update({k: v for k, v in kw.items() if v not in (None, "", [], {})})
    return e


def clean_entry(e: dict) -> dict:
    """Normalize field formats in place without changing meaning."""
    for k in ("title", "title_alt", "container", "publisher", "place", "school"):
        if e.get(k):
            v = tn.strip_tex(e[k]) if ("{" in e[k] or "\\" in e[k]) else e[k]
            e[k] = re.sub(r"\s+", " ", v).strip().rstrip(".").strip()
    if e.get("doi"):
        d = tn.norm_doi(e["doi"])
        if d:
            e["doi"] = d
        else:
            e.setdefault("extra", {})["doi_unparsed"] = e.pop("doi")
    for k in ("volume", "issue"):
        if e.get(k):
            v = tn.to_halfwidth_punct(tn.nfkc(str(e[k]))).strip()
            e[k] = v.lstrip("0") if re.fullmatch(r"0+\d+", v) else v
    if e.get("pages"):
        e["pages"] = tn.clean_pages(e["pages"])
    if e.get("year"):
        y = re.search(r"(1[5-9]\d\d|20\d\d)([a-z])?", tn.nfkc(str(e["year"])))
        if y:
            e["year"] = y.group(1)
            if y.group(2):
                e.setdefault("extra", {})["year_suffix"] = y.group(2)
    if not e.get("language"):
        text = (e.get("title") or "") + " ".join(e.get("authors") or [])
        e["language"] = "zh" if tn.has_cjk(text) else "en"
    if not e.get("arxiv"):
        a = tn.find_arxiv(e.get("url", ""), e.get("note", ""), e.get("container", ""), e.get("doi", ""),
                          str(e.get("extra", {}).get("eprint", "")))
        if a:
            e["arxiv"] = a
    if e.get("type") in ("article", "other") and (
            tn.is_preprint_doi(e.get("doi", "")) or re.search(r"\b(arxiv|biorxiv|medrxiv|chemrxiv|preprint)\b",
                                                                e.get("container", ""), re.I)
            or (e.get("arxiv") and not e.get("container"))):
        e["type"] = "preprint"
    names = [a.strip() for a in (e.get("authors") or []) if a and a.strip()]
    if names and names[-1].lower() in ("others", "et al", "et al.", "等"):
        names = names[:-1]
        e.setdefault("extra", {})["et_al"] = True
    out = []
    for a in names:
        if tn.has_cjk(a) and re.fullmatch(r"[㐀-鿿·]{1,3}\s*[,，]\s*[㐀-鿿·]{1,3}", a):
            a = re.sub(r"\s*[,，]\s*", "", a)
        out.append(a)
    e["authors"] = out
    return e


def et_al(e: dict) -> bool:
    return bool(e.get("extra", {}).get("et_al"))


def is_preprint(e: dict) -> bool:
    return e.get("type") == "preprint" or tn.is_preprint_doi(e.get("doi", ""))


def first_author_key(e: dict) -> str:
    a = e.get("authors") or []
    return tn.surname_key(a[0]) if a else ""


def missing_fields(e: dict) -> dict:
    t = e.get("type", "other")
    req = [f for f in REQUIRED.get(t, ("title",)) if not e.get(f)]
    rec = [f for f in RECOMMENDED.get(t, ()) if not e.get(f) and not (f == "pages" and e.get("article_number"))]
    return {"required": req, "recommended": rec}


def completeness(e: dict) -> int:
    return sum(1 for f in FIELDS if e.get(f))


def summary(e: dict, n: int = 80) -> str:
    a = e.get("authors") or []
    if not a:
        who = "(no author)"
    elif len(a) == 1:
        who = a[0] + ((" 等" if tn.has_cjk(a[0]) else " et al.") if et_al(e) else "")
    elif len(a) == 2 and not et_al(e):
        who = f"{a[0]}, {a[1]}" if tn.has_cjk(a[0] + a[1]) else f"{a[0]} & {a[1]}"
    else:
        who = a[0] + (" 等" if tn.has_cjk(a[0]) else " et al.")
    t = e.get("title") or "(no title)"
    if len(t) > n:
        t = t[: n - 1] + "…"
    return f"{who} ({e.get('year') or 'n.d.'}). {t}"


def unique_key(base: str, taken: set) -> str:
    base = re.sub(r"[^\w\-:.]", "", base) or "ref"
    k, i = base, 1
    while k in taken:
        i += 1
        k = f"{base}{chr(96 + i) if i <= 26 else i}"
    taken.add(k)
    return k


def make_key(e: dict, taken: set) -> str:
    a = e.get("authors") or []
    fam = ""
    if a:
        fam = tn.parse_name(a[0])["family"]
        fam = fam if tn.has_cjk(fam) else re.sub(r"[^A-Za-z]", "", fam).lower()
    words = [w for w in re.findall(r"[A-Za-z]+", e.get("title", "")) if w.lower() not in tn.STOP_EN]
    base = (fam or "anon") + (e.get("year") or "") + (words[0].lower() if words else "")
    return unique_key(base, taken)


def ensure_keys(entries: list) -> None:
    taken = set()
    for e in entries:
        k = e.get("key")
        if k and k not in taken:
            taken.add(k)
        else:
            if k:
                e.setdefault("extra", {})["original_key"] = k
            e["key"] = make_key(e, taken)


def copy_entry(e: dict) -> dict:
    return copy.deepcopy(e)
