"""Parse reference libraries: BibTeX/BibLaTeX, RIS, EndNote tagged (.enw), EndNote XML, CSL-JSON,
CNKI/NoteExpress/Refworks-style tagged text, and formatted reference lists (GB/T 7714, APA, Vancouver,
numbered lists). Every parser returns (entries, issues). Issues never raise: bad input is reported.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from . import model
from . import textnorm as tn

BIB_TYPE_MAP = {
    "article": "article", "book": "book", "inbook": "chapter", "incollection": "chapter",
    "inproceedings": "conference", "conference": "conference", "proceedings": "proceedings",
    "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis", "techreport": "report",
    "report": "report", "patent": "patent", "standard": "standard", "online": "webpage", "www": "webpage",
    "electronic": "webpage", "misc": "other", "unpublished": "other", "manual": "report", "booklet": "book",
    "dataset": "dataset", "software": "software", "preprint": "preprint", "periodical": "article",
    "newspaper": "newspaper", "collection": "book", "mvbook": "book",
}

TYPE_TO_BIB = {"article": "article", "book": "book", "chapter": "incollection", "conference": "inproceedings",
               "proceedings": "proceedings", "thesis": "phdthesis", "report": "techreport", "patent": "patent",
               "standard": "standard", "webpage": "online", "preprint": "misc", "dataset": "dataset",
               "software": "software", "newspaper": "article", "other": "misc"}


# ---------------------------------------------------------------- BibTeX
NEXT_ENTRY = re.compile(r"\n[ \t]*@[ \t]*[A-Za-z]+[ \t]*[{(][ \t]*[^,\s{}()]+[ \t]*,")


def _bib_value(text: str, i: int):
    """Read one BibTeX value starting at i (after '='). Returns (value, new_index, ok)."""
    n = len(text)
    parts = []
    while i < n:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        c = text[i]
        if c == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == "\n" and NEXT_ENTRY.match(text, j):
                    return "".join(p for p in parts if isinstance(p, str)) + text[i + 1:j], j, False
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            if depth:
                return "".join(parts) + text[i + 1:], n, False
            parts.append(text[i + 1:j - 1])
            i = j
        elif c == '"':
            j, depth = i + 1, 0
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                elif text[j] == '"' and depth == 0:
                    break
                j += 1
            if j >= n:
                return "".join(parts) + text[i + 1:], n, False
            parts.append(text[i + 1:j])
            i = j + 1
        else:
            m = re.match(r"[\w\-:.]+", text[i:])
            if not m:
                break
            parts.append("\x00" + m.group(0))
            i += m.end()
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i < n and text[i] == "#":
            i += 1
            continue
        break
    return parts, i, True


def parse_bibtex(text: str, fname: str = "") -> tuple:
    entries, issues, strings = [], [], {}
    months = {m: str(i + 1) for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
    pos = 0
    idx = 0
    while True:
        m = re.compile(r"@\s*([A-Za-z]+)\s*([{(])").search(text, pos)
        if not m:
            break
        etype = m.group(1).lower()
        line = text.count("\n", 0, m.start()) + 1
        i = m.end()
        closer = "}" if m.group(2) == "{" else ")"
        if etype == "comment":
            depth, j = 1, i
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            pos = j
            continue
        if etype == "preamble":
            pos = i
            continue
        fields = {}
        dup = []
        key = ""
        if etype != "string":
            km = re.match(r"\s*([^,\s{}()]*)\s*,", text[i:])
            if km:
                key = km.group(1)
                i += km.end()
            else:
                issues.append({"code": "bib_entry_without_key", "severity": "warning", "file": fname, "line": line,
                               "detail": "entry has no citation key; one is generated"})
        broken = False
        while i < len(text):
            fm = re.match(r"\s*([A-Za-z][\w\-:.]*)\s*=\s*", text[i:])
            if not fm:
                rest = re.match(r"\s*,?\s*", text[i:])
                i += rest.end()
                if i < len(text) and text[i] == closer:
                    i += 1
                break
            name = fm.group(1).lower()
            i += fm.end()
            parts, i, ok = _bib_value(text, i)
            if not ok:
                issues.append({"code": "bib_unbalanced_braces", "severity": "error", "file": fname, "line": line,
                               "key": key, "detail": f"field '{name}' has unbalanced braces or quotes; entry kept partially"})
                broken = True
            if isinstance(parts, str):
                val = parts
            else:
                val = ""
                for p in parts:
                    if p.startswith("\x00"):
                        w = p[1:]
                        val += strings.get(w.lower(), months.get(w.lower(), w))
                    else:
                        val += p
            if name in fields:
                dup.append(name)
            fields[name] = val
            sm = re.match(r"\s*,", text[i:])
            if sm:
                i += sm.end()
                continue
            em = re.match(r"\s*[})]", text[i:])
            if em:
                i += em.end()
            break
        pos = i if i > m.end() else m.end()
        if etype == "string":
            strings.update({k: v for k, v in fields.items()})
            continue
        if broken and not fields:
            continue
        if dup:
            issues.append({"code": "bib_duplicate_field", "severity": "warning", "file": fname, "line": line, "key": key,
                           "detail": f"field(s) {', '.join(sorted(set(dup)))} given twice in '{key}'; the last value was kept"})
        dup = []
        idx += 1
        entries.append(_bib_fields_to_entry(etype, key, fields, fname, idx, line))
    if not entries and "@" not in text:
        issues.append({"code": "bib_no_entries", "severity": "error", "file": fname, "detail": "no BibTeX entries found"})
    seen = {}
    for e in entries:
        k = e.get("key")
        if k and k in seen:
            issues.append({"code": "bib_duplicate_key", "severity": "error", "file": fname, "line": e["source"].get("line"),
                           "key": k, "detail": f"citation key '{k}' is used by two different entries "
                           f"(lines {seen[k]['source'].get('line')} and {e['source'].get('line')}): "
                           f"'{seen[k].get('title', '')[:50]}' / '{e.get('title', '')[:50]}'; \\cite{{{k}}} is ambiguous"})
        elif k:
            seen[k] = e
    return entries, issues


def _bib_fields_to_entry(etype: str, key: str, f: dict, fname: str, idx: int, line: int) -> dict:
    g = lambda *names: next((f[n] for n in names if f.get(n)), "")
    t = BIB_TYPE_MAP.get(etype, "other")
    if etype in ("phdthesis", "mastersthesis"):
        degree = "phd" if etype == "phdthesis" else "masters"
    else:
        degree = f.get("type", "")
    e = model.new_entry(
        key=key, type=t, title=g("title"), authors=tn.split_authors(g("author")), editors=tn.split_authors(g("editor")),
        year=g("year", "date"), month=g("month"), date=g("date"),
        container=g("journal", "journaltitle", "booktitle", "series", "howpublished") if t != "thesis" else "",
        volume=g("volume"), issue=g("number", "issue") if t not in ("report", "patent", "standard") else g("issue"),
        pages=g("pages"), article_number=g("eid", "articleno", "article-number"), doi=g("doi"), url=g("url"),
        publisher=g("publisher", "organization") if t != "thesis" else "", place=g("address", "location"),
        school=g("school", "institution") if t in ("thesis", "report") else "", edition=g("edition"),
        isbn=g("isbn"), issn=g("issn"), language=g("language", "langid"), abstract=g("abstract"),
        keywords=g("keywords"), note=g("note", "annote"), accessed=g("urldate"),
        number_id=g("number") if t in ("report", "patent", "standard") else g("patentnumber"),
        pmid=g("pmid"), citation_number=g("citation_number", "citationnumber"),
    )
    if t == "report" and not e.get("school"):
        e["publisher"] = g("institution", "publisher")
    if degree:
        e["extra"]["degree"] = degree
    known = {"title", "author", "editor", "year", "month", "date", "journal", "journaltitle", "booktitle", "series",
             "howpublished", "volume", "number", "issue", "pages", "eid", "articleno", "article-number", "doi",
             "url", "publisher", "organization", "address", "location", "school", "institution", "edition", "isbn",
             "issn", "language", "langid", "abstract", "keywords", "note", "annote", "urldate", "pmid",
             "citation_number", "citationnumber", "patentnumber", "type"}
    for k, v in f.items():
        if k not in known:
            e["extra"][k] = v
    if f.get("eprint"):
        e["extra"]["eprint"] = f["eprint"]
        if re.fullmatch(r"\s*(?:arxiv:)?(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?\s*", f["eprint"], re.I) and \
                (f.get("archiveprefix", "arxiv").lower() == "arxiv"):
            e["arxiv"] = re.sub(r"(?i)^\s*arxiv:|v\d+\s*$|\s", "", f["eprint"]).lower()
    for k in ("title", "title_alt", "translatedtitle", "titleaddon", "entitle", "title-en", "title_en", "origtitle"):
        if k != "title" and f.get(k):
            e["title_alt"] = tn.strip_tex(f[k])
    if "/ol]" in (e.get("note") or "").lower() or (e.get("url") and e.get("accessed")):
        e["extra"]["online"] = True
    e["source"] = {"file": fname, "format": "bibtex", "index": idx, "line": line, "bibtype": etype}
    e["raw_fields"] = dict(f)
    return model.clean_entry(e)


# ---------------------------------------------------------------- RIS / EndNote tagged / CNKI tagged
RIS_TYPE = {"JOUR": "article", "JFULL": "article", "MGZN": "article", "EJOUR": "article", "BOOK": "book",
            "EBOOK": "book", "CHAP": "chapter", "ECHAP": "chapter", "CONF": "conference", "CPAPER": "conference",
            "THES": "thesis", "RPRT": "report", "PAT": "patent", "STAND": "standard", "ELEC": "webpage",
            "WEB": "webpage", "DATA": "dataset", "COMP": "software", "NEWS": "newspaper", "GEN": "other",
            "UNPB": "preprint", "INPR": "article"}
TYPE_TO_RIS = {"article": "JOUR", "book": "BOOK", "chapter": "CHAP", "conference": "CPAPER", "proceedings": "CONF",
               "thesis": "THES", "report": "RPRT", "patent": "PAT", "standard": "STAND", "webpage": "ELEC",
               "preprint": "UNPB", "dataset": "DATA", "software": "COMP", "newspaper": "NEWS", "other": "GEN"}


def parse_ris(text: str, fname: str = "") -> tuple:
    entries, issues = [], []
    cur, line_no, start = None, 0, 0
    last_tag = None
    for raw in text.splitlines():
        line_no += 1
        m = re.match(r"^([A-Z][A-Z0-9])\s{1,2}-\s?(.*)$", raw)
        if not m:
            if cur is not None and last_tag and raw.strip():
                cur[last_tag][-1] += " " + raw.strip()
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            if cur is not None:
                issues.append({"code": "ris_missing_er", "severity": "warning", "file": fname, "line": start,
                               "detail": "record ended without ER; closed at next TY"})
                entries.append(_ris_to_entry(cur, fname, len(entries) + 1, start))
            cur, start = {"TY": [val]}, line_no
        elif tag == "ER":
            if cur is not None:
                entries.append(_ris_to_entry(cur, fname, len(entries) + 1, start))
            cur = None
        elif cur is not None:
            cur.setdefault(tag, []).append(val)
        last_tag = tag
    if cur is not None:
        issues.append({"code": "ris_missing_er", "severity": "warning", "file": fname, "line": start,
                       "detail": "last record has no ER"})
        entries.append(_ris_to_entry(cur, fname, len(entries) + 1, start))
    return entries, issues


def _ris_to_entry(r: dict, fname: str, idx: int, line: int) -> dict:
    g = lambda *tags: next((r[t][0] for t in tags if r.get(t)), "")
    t = RIS_TYPE.get(g("TY").upper(), "other")
    authors = (r.get("AU") or []) + (r.get("A1") or [])
    sp, ep = g("SP"), g("EP")
    pages = f"{sp}-{ep}" if sp and ep and ep != sp else sp
    year = g("PY", "Y1", "DA")
    sn_raw = g("SN")
    sn_digits = re.sub(r"[^0-9Xx]", "", sn_raw)
    is_isbn_sn = len(sn_digits) in (10, 13) or (t in ("book", "chapter") and len(sn_digits) != 8)
    e = model.new_entry(
        key=g("ID"), type=t, title=g("TI", "T1", "CT"), title_alt=g("TT"), authors=authors,
        editors=(r.get("ED") or []) + (r.get("A2") or [] if t in ("chapter", "book") else []),
        year=year, date=g("DA"), container=g("T2", "JO", "JF", "JA", "BT", "T3") if t != "thesis" else "",
        volume=g("VL"), issue=g("IS", "CP"), pages=pages, doi=g("DO"), url=g("UR", "L1", "L2"),
        publisher=g("PB") if t != "thesis" else "", place=g("CY", "PP"), school=g("PB") if t == "thesis" else "",
        edition=g("ET"), isbn=sn_raw if (sn_raw and is_isbn_sn) else "",
        issn=sn_raw if (sn_raw and not is_isbn_sn) else "", language=g("LA"), abstract=g("AB", "N2"),
        keywords="; ".join(r.get("KW") or []), note=g("N1"), accessed=g("Y2"),
        number_id=g("M1", "IS") if t in ("patent", "standard", "report") else "", citation_number=g("C1") if g("C1").isdigit() else "",
    )
    if not e.get("doi"):
        for v in (r.get("M3") or []) + (r.get("N1") or []) + (r.get("UR") or []):
            d = tn.norm_doi(v)
            if d:
                e["doi"] = d
                break
    e["source"] = {"file": fname, "format": "ris", "index": idx, "line": line, "ristype": g("TY")}
    e["raw_fields"] = {k: v for k, v in r.items()}
    return model.clean_entry(e)


ENW_TYPE = {"journal article": "article", "book": "book", "book section": "chapter", "edited book": "book",
            "conference proceedings": "conference", "conference paper": "conference", "thesis": "thesis",
            "report": "report", "patent": "patent", "standard": "standard", "web page": "webpage",
            "electronic article": "article", "dataset": "dataset", "computer program": "software",
            "newspaper article": "newspaper", "generic": "other", "journal": "article", "期刊": "article",
            "学位论文": "thesis", "会议论文": "conference", "专利": "patent", "标准": "standard", "图书": "book",
            "报纸": "newspaper", "报告": "report", "硕士论文": "thesis", "博士论文": "thesis"}


def parse_enw(text: str, fname: str = "") -> tuple:
    """EndNote tagged import format (%0 %A %T ...), also used by CNKI 'EndNote' export."""
    entries, issues = [], []
    blocks, cur, start = [], None, 0
    for no, raw in enumerate(text.splitlines(), 1):
        m = re.match(r"^%([0-9A-Z@!#$&()*+^>~\[\]|?])\s?(.*)$", raw)
        if not m:
            if not raw.strip():
                if cur:
                    blocks.append((cur, start))
                    cur = None
            elif cur:
                k = list(cur)[-1]
                cur[k][-1] += " " + raw.strip()
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "0" and cur:
            blocks.append((cur, start))
            cur = None
        if cur is None:
            cur, start = {}, no
        cur.setdefault(tag, []).append(val)
    if cur:
        blocks.append((cur, start))
    for i, (b, line) in enumerate(blocks, 1):
        g = lambda *tags: next((b[t][0] for t in tags if b.get(t)), "")
        typ = ENW_TYPE.get(g("0").strip().lower(), ENW_TYPE.get(g("0").strip(), "other"))
        authors = []
        for a in b.get("A", []):
            authors.extend(tn.split_authors(a) if (";" in a or ("，" in a)) else [a])
        sn_raw = g("@")
        sn_digits = re.sub(r"[^0-9Xx]", "", sn_raw)
        is_isbn_sn = len(sn_digits) in (10, 13) or (typ in ("book", "chapter") and len(sn_digits) != 8)
        e = model.new_entry(
            key=g("F"), type=typ, title=g("T"), title_alt=g("Q", "!"), authors=authors, editors=b.get("E", []), year=g("D"),
            container=g("J", "B") if typ != "thesis" else "", volume=g("V"), issue=g("N"), pages=g("P"),
            doi=g("R"), url=g("U"), publisher=g("I") if typ != "thesis" else "", place=g("C"),
            school=g("I", "9") if typ == "thesis" else "", edition=g("7"), isbn=sn_raw if (sn_raw and is_isbn_sn) else "",
            issn=sn_raw if (sn_raw and not is_isbn_sn) else "", language=g("G"), abstract=g("X"),
            keywords="; ".join(b.get("K", [])), note=g("Z"), number_id=g("M") if typ in ("patent", "standard", "report") else "",
        )
        if g("9") and typ == "thesis":
            e["extra"]["degree"] = g("9")
        e["source"] = {"file": fname, "format": "enw", "index": i, "line": line, "enwtype": g("0")}
        e["raw_fields"] = b
        entries.append(model.clean_entry(e))
    return entries, issues


CNKI_TAGS = {
    "srcdatabase": "db", "title": "title", "题名": "title", "author": "authors", "作者": "authors",
    "organ": "organ", "单位": "organ", "source": "container", "来源": "container", "文献来源": "container",
    "keyword": "keywords", "关键词": "keywords", "summary": "abstract", "摘要": "abstract",
    "pubtime": "date", "发表时间": "date", "year": "year", "年": "year", "period": "issue", "期": "issue",
    "roll": "volume", "卷": "volume", "pagecount": "pagecount", "page": "pages", "页码": "pages", "doi": "doi",
    "issn": "issn", "isbn": "isbn", "url": "url", "publisher": "publisher", "出版单位": "publisher",
    "degree": "degree", "学位授予单位": "school",
}


def parse_cnki_tagged(text: str, fname: str = "") -> tuple:
    """CNKI 'Refworks/知网研学' style: 'Title-题名: ...' or 'SrcDatabase-来源库: ...' blocks."""
    entries, issues = [], []
    blocks, cur, start = [], {}, 0
    for no, raw in enumerate(text.splitlines(), 1):
        m = re.match(r"^\s*([A-Za-z\-]*-?[一-鿿]{1,8}|[A-Za-z][A-Za-z\-]+)\s*[:：]\s*(.*)$", raw)
        if m and m.group(1):
            tag = m.group(1)
            name = tag.split("-")[-1] if "-" in tag else tag
            eng = tag.split("-")[0].lower() if "-" in tag else tag.lower()
            fld = CNKI_TAGS.get(eng) or CNKI_TAGS.get(name)
            if fld == "db" and cur:
                blocks.append((cur, start))
                cur = {}
            if not cur:
                start = no
            if fld:
                cur[fld] = m.group(2).strip()
        elif not raw.strip() and cur:
            blocks.append((cur, start))
            cur = {}
    if cur:
        blocks.append((cur, start))
    for i, (b, line) in enumerate(blocks, 1):
        if not b.get("title"):
            continue
        db = b.get("db", "")
        typ = "article"
        if re.search(r"硕士|博士|学位", db + b.get("degree", "")):
            typ = "thesis"
        elif "会议" in db:
            typ = "conference"
        elif "报纸" in db:
            typ = "newspaper"
        elif "专利" in db:
            typ = "patent"
        elif "标准" in db:
            typ = "standard"
        elif "图书" in db:
            typ = "book"
        e = model.new_entry(type=typ, title=b.get("title"), authors=tn.split_authors(b.get("authors", "")),
                            container=b.get("container", "") if typ != "thesis" else "",
                            school=b.get("school") or (b.get("container") if typ == "thesis" else ""),
                            year=b.get("year") or b.get("date", ""), date=b.get("date", ""), volume=b.get("volume", ""),
                            issue=b.get("issue", ""), pages=b.get("pages", ""), doi=b.get("doi", ""),
                            issn=b.get("issn", ""), isbn=b.get("isbn", ""), keywords=b.get("keywords", ""),
                            abstract=b.get("abstract", ""), url=b.get("url", ""), publisher=b.get("publisher", ""))
        if b.get("organ"):
            e["extra"]["organ"] = b["organ"]
        e["source"] = {"file": fname, "format": "cnki", "index": i, "line": line, "database": db}
        entries.append(model.clean_entry(e))
    return entries, issues


# ---------------------------------------------------------------- CSL-JSON / EndNote XML
CSL_TYPE = {"article-journal": "article", "article": "article", "book": "book", "chapter": "chapter",
            "paper-conference": "conference", "thesis": "thesis", "report": "report", "patent": "patent",
            "webpage": "webpage", "post-weblog": "webpage", "dataset": "dataset", "software": "software",
            "article-newspaper": "newspaper", "standard": "standard", "manuscript": "preprint",
            "posted-content": "preprint", "article-magazine": "article", "legislation": "other"}
TYPE_TO_CSL = {v: k for k, v in CSL_TYPE.items()}
TYPE_TO_CSL.update({"article": "article-journal", "preprint": "article", "other": "document"})


def _csl_name(n: dict) -> str:
    if n.get("literal"):
        return n["literal"]
    fam, giv = n.get("family", ""), n.get("given", "")
    if tn.has_cjk(fam + giv):
        return fam + giv
    return f"{fam}, {giv}".strip(", ")


_BIB_JSON_BIB_ONLY = {"author", "authors", "editor", "editors", "doi", "container-title", "journal", "booktitle",
                      "isbn", "issn", "issued", "year", "publisher", "volume", "page", "pages", "citation-key", "citation_key"}


def _is_bib_record(r) -> bool:
    if not isinstance(r, dict):
        return False
    low = {str(k).lower() for k in r.keys()}
    bib_hits = low & _BIB_JSON_BIB_ONLY
    if not bib_hits:
        return False
    return len(bib_hits) >= 2 or ("title" in low and len(bib_hits) >= 1) or "doi" in bib_hits


def _is_bib_list(items) -> bool:
    if not isinstance(items, list) or not items:
        return False
    dicts = [r for r in items if isinstance(r, dict)]
    if not dicts:
        return False
    hits = sum(1 for r in dicts if _is_bib_record(r))
    return hits > 0 and hits * 2 >= len(dicts)


def _looks_like_csl_json(data) -> bool:
    if isinstance(data, dict):
        for k in ("references", "items", "entries", "library", "bibliography", "refs", "data"):
            if _is_bib_list(data.get(k)):
                return True
        return _is_bib_record(data)
    if isinstance(data, list):
        return _is_bib_list(data)
    return False


def parse_csl_json(text: str, fname: str = "") -> tuple:
    issues = []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [{"code": "json_invalid", "severity": "error", "file": fname, "detail": str(exc)}]
    if isinstance(data, dict):
        found_list = None
        for k in ("references", "items", "entries", "library", "bibliography", "refs", "data"):
            if _is_bib_list(data.get(k)):
                found_list = data[k]
                break
        if found_list is None:
            for k in ("references", "items", "entries", "library", "bibliography", "refs", "data"):
                if isinstance(data.get(k), list) and not data.get(k):
                    found_list = []
                    break
        if found_list is not None:
            data = found_list
        else:
            if not _is_bib_record(data):
                return [], [{"code": "json_unrecognized", "severity": "error", "file": fname,
                             "detail": "JSON object has no bibliographic fields"}]
            data = [data]
    if not isinstance(data, list):
        return [], [{"code": "json_unrecognized", "severity": "error", "file": fname, "detail": "not a list of records"}]
    entries = []
    for i, r in enumerate(data, 1):
        if not isinstance(r, dict):
            continue
        entries.append(_json_record_to_entry(r, fname, i))
    return entries, issues


def _json_record_to_entry(r: dict, fname: str, i: int) -> dict:
    def date_year(v):
        if isinstance(v, dict):
            parts = v.get("date-parts") or [[]]
            if parts and parts[0]:
                return str(parts[0][0])
            return str(v.get("raw", "") or v.get("literal", ""))
        return str(v or "")

    authors = r.get("author") or r.get("authors") or []
    if isinstance(authors, str):
        authors = tn.split_authors(authors)
    else:
        authors = [_csl_name(a) if isinstance(a, dict) else str(a) for a in authors]
    t = r.get("type", "")
    typ = CSL_TYPE.get(t, t if t in model.TYPES else "other")
    title = r.get("title") or ""
    if isinstance(title, list):
        title = title[0] if title else ""
    container = r.get("container-title") or r.get("journal") or r.get("container") or r.get("booktitle") or ""
    if isinstance(container, list):
        container = container[0] if container else ""
    editors = r.get("editor") or r.get("editors") or []
    if isinstance(editors, str):
        editors = tn.split_authors(editors)
    else:
        editors = [_csl_name(a) if isinstance(a, dict) else str(a) for a in editors]
    issn_val = r.get("ISSN") or r.get("issn") or ""
    if isinstance(issn_val, list):
        issn_val = issn_val[0] if issn_val else ""
    e = model.new_entry(
        key=str(r.get("id") or r.get("key") or r.get("citation-key") or r.get("citation_key") or r.get("citekey") or ""), type=typ,
        title=title, title_alt=r.get("title_alt") or r.get("translated-title") or r.get("original-title") or "",
        authors=authors, editors=editors, year=str(r.get("year") or date_year(r.get("issued")) or ""),
        container=container, volume=str(r.get("volume") or ""), issue=str(r.get("issue") or r.get("number") or ""),
        pages=str(r.get("page") or r.get("pages") or ""), article_number=str(r.get("article-number") or ""),
        doi=r.get("DOI") or r.get("doi") or "", url=r.get("URL") or r.get("url") or "",
        publisher=r.get("publisher") or "", place=r.get("publisher-place") or "", isbn=r.get("ISBN") or r.get("isbn") or "",
        issn=str(issn_val or ""),
        language=r.get("language") or "", abstract=r.get("abstract") or "", note=r.get("note") or "",
        citation_number=str(r.get("citation-number") or r.get("citation_number") or r.get("number_in_text") or ""),
    )
    if typ == "thesis":
        e["school"] = r.get("publisher") or r.get("school") or ""
        e.pop("publisher", None)
    e["source"] = {"file": fname, "format": "json", "index": i}
    known = {"id", "key", "type", "title", "author", "authors", "issued", "year", "container-title", "journal",
             "volume", "issue", "page", "pages", "DOI", "doi", "URL", "url", "publisher", "ISBN", "ISSN"}
    for k, v in r.items():
        if k not in known and isinstance(v, (str, int, float)):
            e["extra"][k] = v
    return model.clean_entry(e)


def parse_endnote_xml(text: str, fname: str = "") -> tuple:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return [], [{"code": "xml_invalid", "severity": "error", "file": fname, "detail": str(exc)}]

    def tx(el):
        return "".join(el.itertext()).strip() if el is not None else ""

    entries = []
    for i, rec in enumerate(root.iter("record"), 1):
        rt = rec.find("ref-type")
        name = (rt.get("name", "") if rt is not None else "").lower()
        typ = ENW_TYPE.get(name, "other")
        authors = [tx(a) for a in rec.findall("./contributors/authors/author")]
        e = model.new_entry(
            type=typ, title=tx(rec.find("./titles/title")), authors=authors,
            container=tx(rec.find("./titles/secondary-title")) or tx(rec.find("./periodical/full-title")),
            year=tx(rec.find("./dates/year")), volume=tx(rec.find("volume")), issue=tx(rec.find("number")),
            pages=tx(rec.find("pages")), doi=tx(rec.find("electronic-resource-num")),
            url=tx(rec.find("./urls/related-urls/url")), publisher=tx(rec.find("publisher")),
            place=tx(rec.find("pub-location")), isbn=tx(rec.find("isbn")), abstract=tx(rec.find("abstract")),
            key=tx(rec.find("label")) or tx(rec.find("rec-number")),
        )
        e["source"] = {"file": fname, "format": "endnote-xml", "index": i}
        entries.append(model.clean_entry(e))
    return entries, []


# ---------------------------------------------------------------- formatted reference strings
GB_TYPE = {"J": "article", "M": "book", "C": "conference", "D": "thesis", "R": "report", "P": "patent",
           "S": "standard", "N": "newspaper", "EB": "webpage", "OL": "webpage", "DB": "dataset", "CP": "software",
           "A": "preprint", "PP": "preprint", "G": "book", "Z": "other", "DS": "dataset", "CM": "other", "Z/OL": "other"}

LIST_ITEM_RE = re.compile(r"^\s*(?:\[(\d{1,4})\]|\[\^(\d{1,4})\]:|［(\d{1,4})］|(\d{1,4})[.．、)]\s|(\d{1,4})\.(?=\S)|【(\d{1,4})】)\s*")


def split_reference_list(text: str) -> list:
    """Split a reference list block into (number|None, string, line) items."""
    items, cur, cur_no, cur_line = [], None, None, 0
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            if cur:
                items.append((cur_no, cur, cur_line))
                cur, cur_no = None, None
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        m = LIST_ITEM_RE.match(line)
        if m:
            if cur:
                items.append((cur_no, cur, cur_line))
            num = next(g for g in m.groups() if g)
            cur, cur_no, cur_line = line[m.end():].strip(), int(num), no
        elif cur is not None and not (
            re.match(r"^[A-Z一-鿿][^.．]{0,45}(?:[,，]\s*|(?:\s+[A-Z]{1,3})?[.．]\s*(?:\(?\s*(?:1[5-9]|20)\d\d[a-z]?\)?|n\.d\.))", line)
            or (re.search(r"(?:1[5-9]|20)\d\d|\[[A-Z]{1,2}(?:/[A-Z]{2})?\]", cur) and re.search(r"[.。)\d]$|https?://\S+$", cur))
        ):
            cur += (" " if not tn.has_cjk(cur[-1:]) else "") + line
        else:
            if cur:
                items.append((cur_no, cur, cur_line))
            cur, cur_no, cur_line = line, None, no
    if cur:
        items.append((cur_no, cur, cur_line))
    return items


def parse_reference_string(s: str) -> dict:
    """Best-effort structured parse of one formatted reference. Sets parse_confidence (0-1)."""
    raw = s.strip()
    t = tn.nfkc(raw)
    e = model.new_entry(raw=raw)
    d = tn.norm_doi(t)
    if d:
        e["doi"] = d
    um = re.search(r"https?://\S+", t)
    if um:
        e["url"] = um.group(0).rstrip(".,;")
    gb = re.search(r"\[(J|M|C|D|R|P|S|N|EB|OL|DB|CP|A|PP|G|Z|DS|CM)(?:/(OL|CD|MT|DK|EB|PP))?\]", t)
    is_apa = bool(re.search(r"\(\s*(1[5-9]\d\d|20\d\d)[a-z]?\s*\)\s*\.", t) or re.search(r"\(\s*n\.d\.\s*\)", t))
    if gb:
        if gb.group(2) == "OL":
            e.setdefault("extra", {})["online"] = True
        e = _parse_gbt(t, gb, e)
    elif is_apa:
        e = _parse_apa(t, e)
        if re.search(r"\b(?:arXiv|bioRxiv|medRxiv|SSRN|Research\s+Square)\b", t, re.I):
            e["type"] = "preprint"
            am = re.search(r"\b(?:arxiv\s*[:：]?\s*|arxiv\.org/abs/)(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", t, re.I)
            if am and not e.get("arxiv"):
                e["arxiv"] = am.group(1).lower()
    elif re.search(r"\b(?:arXiv|bioRxiv|medRxiv|SSRN|Research\s+Square)\b", t, re.I):
        # a bare arXiv/bioRxiv identifier is a preprint; the four digits before the dot are not a year
        t = re.sub(r"(?<![A-Za-z])arxiv\s*[:：]", "arXiv preprint arXiv:", t, flags=re.I)
        e = _parse_generic(t, e)
        e["type"] = "preprint"
    else:
        e = _parse_generic(t, e)
    e["raw"] = raw
    return model.clean_entry(e)


ETAL = "others"


def _authors_from_segment(seg: str) -> list:
    """Author list from a printed reference. A trailing 等 / et al. becomes a final 'others' item so formatters keep it."""
    seg = seg.strip().rstrip(".")
    if tn.has_cjk(seg):
        more = bool(re.search(r"[,，、\s]*等$", seg))
        names = [a.strip() for a in re.split(r"[,，、;；]\s*", re.sub(r"[,，、\s]*等$", "", seg)) if a.strip()]
        return names + ([ETAL] if more else [])
    more = bool(re.search(r",?\s*et\s+al\.?$", seg, re.I))
    seg = re.sub(r",?\s*et\s+al\.?$", "", seg, flags=re.I)
    return _latin_authors(seg) + ([ETAL] if more else [])


def _latin_authors(seg: str) -> list:
    seg = re.sub(r"\s*&\s*|\s+and\s+", ", ", seg)
    toks = [x.strip() for x in seg.split(",") if x.strip()]
    out, i = [], 0
    while i < len(toks):
        cur = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        is_initials = bool(re.fullmatch(r"(?:[A-Z]\.\s*-?\s*){1,4}|[A-Z]{1,3}|(?:[A-Z][a-z]?\.\s*){1,3}", nxt))
        cur_has_initials = bool(re.search(r"\s(?:[A-Z]{1,3}|(?:[A-Z]\.\s?)+)$", cur))
        if nxt and is_initials and not cur_has_initials and not re.fullmatch(r"(?:[A-Z]\.?\s*){1,4}", cur):
            out.append(f"{cur}, {toks[i + 1]}")
            i += 2
        else:
            out.append(cur)
            i += 1
    return out


def _parse_gbt(t: str, gb, e: dict) -> dict:
    code = gb.group(1)
    e["type"] = GB_TYPE.get(code, "other")
    head, tail = t[: gb.start()], t[gb.end():]
    m = re.match(r"^(.*?)[.．]\s*(.+)$", head.strip())
    if m and not re.match(r"^\s*$", m.group(1)):
        e["authors"] = _authors_from_segment(m.group(1))
        e["title"] = m.group(2).strip()
    else:
        e["title"] = head.strip()
    # GB/T 7714 著者-出版年制 places YEAR[a-z]? immediately after authors: '王明. 2021. 题名[J]. 刊名, 10: 1-5.'
    ay_t = re.match(r"^((?:1[5-9]|20)\d\d)([a-z])?[.．]\s*(.+)$", e.get("title", ""))
    if ay_t:
        e["year"] = ay_t.group(1)
        if ay_t.group(2):
            e.setdefault("extra", {})["year_suffix"] = ay_t.group(2)
        e["title"] = ay_t.group(3).strip()
    if code in ("P", "R"):
        nid_m = re.search(r"\s*[:：]\s*([A-Za-z0-9.\-_/]{4,30})\s*$", e.get("title", ""))
        if nid_m:
            e["number_id"] = nid_m.group(1).strip()
            e["title"] = e["title"][:nid_m.start()].strip()
    tail = re.sub(r"(?:DOI|doi)\s*[:：]\s*\S+", "", tail)
    dm = re.search(r"\(\s*((?:19|20)\d\d-\d{2}-\d{2})\s*\)", t) or re.search(r"(?<!\[)((?:19|20)\d\d-\d{2}-\d{2})(?!\])", tail)
    if dm:
        e["date"] = dm.group(1)
    ac = re.search(r"\[\s*((?:19|20)\d\d-\d{2}-\d{2})\s*\]", t)
    if ac:
        e["accessed"] = ac.group(1)
    tail = re.sub(r"https?://\S+", "", tail).strip(" .")
    tail = re.sub(r"\[\d{4}-\d{2}-\d{2}\]", "", tail).strip(" .")
    if code == "J":
        jm = re.match(r"^[.．]?\s*([^,，]+?)\s*[,，]\s*((?:1[5-9]|20)\d\d)\s*(?:[,，]\s*([^(（:：]*))?\s*(?:[(（]\s*([^)）]+)\s*[)）])?\s*(?:[:：]\s*([\w\-–—~ ]+))?", tail)
        if jm:
            e["container"], e["year"] = jm.group(1).strip(), jm.group(2)
            if jm.group(3):
                e["volume"] = jm.group(3).strip()
            if jm.group(4):
                e["issue"] = jm.group(4).strip()
            if jm.group(5):
                e["pages"] = jm.group(5).strip()
            e["parse_confidence"] = 0.9
        elif e.get("year"):
            jm2 = re.match(r"^[.．]?\s*([^,，:：(（]+)(?:\s*[,，]\s*([^(（:：]*))?(?:\s*[(（]\s*([^)）]+)\s*[)）])?(?:\s*[:：]\s*([\w\-–—~ ]+))?", tail)
            if jm2:
                e["container"] = jm2.group(1).strip()
                if jm2.group(2):
                    e["volume"] = jm2.group(2).strip()
                if jm2.group(3):
                    e["issue"] = jm2.group(3).strip()
                if jm2.group(4):
                    e["pages"] = jm2.group(4).strip()
                e["parse_confidence"] = 0.9
            else:
                e["parse_confidence"] = 0.5
        else:
            e["parse_confidence"] = 0.5
    elif code in ("M", "A", "G", "C") and tail.lstrip(" .．").startswith("//"):
        # GB/T 7714-2015 8.2 析出文献: 析出责任者. 析出题名[M]//专著责任者. 专著题名. 出版地: 出版者, 年: 页码.
        e["type"] = "chapter" if code != "C" else "conference"
        rest = tail.lstrip(" .．")[2:].strip()
        pg = re.search(r"[:：]\s*([\w]+(?:\s*[\-–—~]\s*[\w]+)?)\s*\.?\s*$", rest)
        if pg:
            e["pages"] = pg.group(1)
            rest = rest[:pg.start()]
        pm = re.search(r"(?:^|[.．]\s*)(?:([^.．:：]+?)\s*[:：]\s*)?([^.．:：,，]+?)\s*[,，]\s*((?:1[5-9]|20)\d\d)[a-z]?\s*$", rest)
        if pm:
            e["place"], e["publisher"], e["year"] = (pm.group(1) or "").strip(), pm.group(2).strip(), pm.group(3)
            rest = rest[:pm.start()].strip(" .．")
        else:
            ym = re.search(r"((?:1[5-9]|20)\d\d)", rest)
            if ym:
                e["year"] = ym.group(1)
        segs = [x.strip() for x in re.split(r"(?<=[^A-Z\s])[.．]\s+", rest) if x.strip()]
        if len(segs) >= 2 and (re.search(r"\b[A-Z]{2,}\b|,\s*等|et al", segs[0]) or (tn.has_cjk(segs[0]) and len(segs[0]) < 30
                                                                                   and "," in segs[0] or "，" in segs[0] or "等" in segs[0])):
            eds = _authors_from_segment(segs[0])
            if eds and eds[-1] == ETAL:
                eds = eds[:-1]
            e["editors"] = eds
            e["container"] = ". ".join(segs[1:])
        else:
            e["container"] = ". ".join(segs)
        e["parse_confidence"] = 0.85 if e.get("container") and e.get("year") else 0.5
        e["parse_pattern"] = "gbt7714"
        return e
    elif code in ("M", "R", "D", "C", "A", "G", "S", "P"):
        ym = re.search(r"((?:1[5-9]|20)\d\d)", tail)
        if ym:
            e["year"] = ym.group(1)
        pm = re.match(r"^[.．]?\s*(?://\s*)?(?:([^:：,，]+?)\s*[:：]\s*)?([^,，]+?)\s*[,，]\s*(?:1[5-9]|20)\d\d", tail)
        if not pm and e.get("year") and not ym:
            pm = re.match(r"^[.．]?\s*(?://\s*)?(?:([^:：,，.．]+?)\s*[:：]\s*)?([^,，:：.．]+?)(?:\s*[:：]\s*[\w\-–—~]+)?\s*[.．]?\s*$", tail)
        if code == "C" and "//" in tail:
            cm = re.match(r"^[.．]?\s*//\s*(.+?)[.．]\s*(.*)$", tail)
            if cm:
                e["container"] = cm.group(1).strip()
                rest = cm.group(2)
                pm = re.match(r"^(?:([^:：,，]+?)\s*[:：]\s*)?([^,，]+?)\s*[,，]", rest)
                if pm:
                    e["place"], e["publisher"] = (pm.group(1) or "").strip(), pm.group(2).strip()
        elif pm:
            if code == "D":
                e["place"], e["school"] = (pm.group(1) or "").strip(), pm.group(2).strip()
            elif code == "S":
                e["number_id"] = e.get("title", "").split(" ")[0] if re.match(r"^[A-Z]{1,4}/?T?\s?\d", e.get("title", "")) else ""
                e["place"], e["publisher"] = (pm.group(1) or "").strip(), pm.group(2).strip()
            elif code == "P":
                if not e.get("number_id"):
                    e["number_id"] = pm.group(2).strip()
            else:
                e["place"], e["publisher"] = (pm.group(1) or "").strip(), pm.group(2).strip()
        if code == "S":
            std = r"((?:GB|ISO|IEC|GB/T|GB/Z|HG/T|HG|JB/T|JB|YY/T|YY|ASTM|DIN|EN|NB/T|DL/T|SH/T|QB/T|HJ)[/\sA-Z]*[\d.\-—–:]+\d)"
            t0 = e.get("title", "")
            if not e.get("authors") and re.match(std, head.strip()):
                t0 = head.strip()
            sm = re.match(r"^" + std + r"\s*[,，.．:：]?\s*(.*)$", t0)
            em = re.search(r"\s*[:：]\s*" + std + r"\s*$", t0)
            if sm:
                e["number_id"], e["title"] = sm.group(1).strip(), sm.group(2).strip() or t0
            elif em:
                e["number_id"], e["title"] = em.group(1).strip(), t0[:em.start()].strip()
            if e.get("authors") and re.match(std, e["authors"][0]):
                e["authors"] = []
        pg = re.search(r"[:：]\s*(\d+[\-–—]\d+|\d+)\s*$", tail)
        if pg:
            e["pages"] = pg.group(1)
        e["parse_confidence"] = 0.8 if e.get("year") else 0.5
    else:
        ym = re.search(r"((?:1[5-9]|20)\d\d)", tail)
        if ym:
            e["year"] = ym.group(1)
        pm_pre = re.search(r"\b(arXiv|bioRxiv|medRxiv|chemRxiv|SSRN|Research\s+Square|preprint)\b", tail, re.I)
        if pm_pre:
            e["type"] = "preprint"
            e["container"] = pm_pre.group(1)
            am = tn.find_arxiv(tail, t)
            if am:
                e["arxiv"] = am
        e["parse_confidence"] = 0.6
    e["parse_pattern"] = "gbt7714"
    return e


def _parse_apa(t: str, e: dict) -> dict:
    m = re.match(r"^(.*?)\s*\(\s*((?:1[5-9]|20)\d\d)([a-z])?[^)]*\)\s*\.\s*(.*)$", t) or \
        re.match(r"^(.*?)\s*\(\s*(n\.d\.)()\s*\)\s*\.\s*(.*)$", t)
    if not m:
        return _parse_generic(t, e)
    e["authors"] = _authors_from_segment(m.group(1))
    e["year"] = "" if m.group(2) == "n.d." else m.group(2)
    if m.group(3):
        e.setdefault("extra", {})["year_suffix"] = m.group(3)
    rest = m.group(4)
    rest = re.sub(r"https?://\S+", "", rest).strip()
    tm = re.match(r"^(.+?[.?!])\s+(.*)$", rest)
    if tm:
        e["title"], after = tm.group(1).rstrip(".").strip(), tm.group(2)
        jm = re.match(r"^([^,]+?),\s*(\d+)\s*(?:\(([^)]+)\))?\s*,\s*([\w\-–]+)", after)
        if jm:
            e.update(type="article", container=jm.group(1).strip(), volume=jm.group(2), issue=jm.group(3) or "",
                     pages=jm.group(4))
            e["parse_confidence"] = 0.9
        elif re.match(r"^In\s", after):
            e["type"] = "chapter"
            cm = re.match(r"^In\s+(?:.*?\(Eds?\.\),\s*)?(.+?)\s*\(pp\.\s*([\d\-–]+)\)\.\s*(.*)$", after)
            if cm:
                e["container"], e["pages"], e["publisher"] = cm.group(1), cm.group(2), cm.group(3).strip(" .")
            e["parse_confidence"] = 0.7
        else:
            e["type"] = "book" if after and not re.search(r"\d", after[:20]) else "other"
            e["publisher"] = after.strip(" .")
            e["parse_confidence"] = 0.6
    else:
        e["title"] = rest.strip(" .")
        e["parse_confidence"] = 0.4
    e["parse_pattern"] = "apa"
    return e


def _parse_generic(t: str, e: dict) -> dict:
    """Vancouver / IEEE / Nature-like: Authors. Title. Journal Year;Vol(Issue):Pages."""
    s = re.sub(r"(?:DOI|doi)\s*[:：]?\s*10\.\S+", "", t)
    s = re.sub(r"https?://\S+", "", s).strip()
    qm = re.search(r"[\"“](.+?)[,，]?[\"”]", s)
    vm_auth = re.match(r"^((?:[A-Z][\w'’\-]+(?:\s[A-Z][\w'’\-]+)*\s[A-Z]{1,3}(?:,\s*|\.\s*$|\s*,?\s*et\s+al\.?)?)+?)\.\s+(.+?[.?!])\s+(.+)$", s)
    if not qm and vm_auth:
        e["authors"] = _authors_from_segment(vm_auth.group(1))
        e["title"] = vm_auth.group(2).rstrip(".").strip()
        rest = vm_auth.group(3)
    elif qm:
        e["authors"] = _authors_from_segment(s[: qm.start()].strip(" ,."))
        e["title"] = qm.group(1).strip()
        rest = s[qm.end():].strip(" ,.")
    else:
        parts = [p.strip() for p in re.split(r"(?<=[^A-Z\s])\.\s+(?=[A-Z一-鿿0-9])", s) if p.strip()]
        if len(parts) >= 3:
            e["authors"] = _authors_from_segment(parts[0])
            e["title"] = parts[1]
            rest = ". ".join(parts[2:])
        elif len(parts) == 2:
            e["title"], rest = parts[0], parts[1]
        else:
            e["title"], rest = s, ""
    ym = re.search(r"\b((?:1[5-9]|20)\d\d)\b", rest) or re.search(r"\b((?:1[5-9]|20)\d\d)\b", s)
    if ym:
        e["year"] = ym.group(1)
    am = re.search(r"\b(?:arxiv\s*[:：]?\s*|arxiv\.org/abs/)(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", t, re.I)
    if am:
        e["arxiv"] = am.group(1).lower()
        e["type"] = "preprint"
        ym2 = re.search(r"(?:^|[,，;；]\s*)((?:1[5-9]|20)\d\d)\s*[.。]?\s*$", t)
        arxiv_prefix = am.group(1).split(".")[0]
        if ym2:
            e["year"] = ym2.group(1)
        elif e.get("year") == arxiv_prefix:
            e["year"] = ""
    vm = re.search(r"(\d+)\s*\(([^)]+)\)\s*[:：,]\s*([\w\-–]+)", rest) or re.search(r";\s*(\d+)()\s*[:：]\s*([\w\-–]+)", rest)
    if vm:
        e["volume"], e["issue"], e["pages"] = vm.group(1), vm.group(2), vm.group(3)
    else:
        vm = re.search(r"\b(?:vol\.?|v\.)\s*(\d+)", rest, re.I)
        if vm:
            e["volume"] = vm.group(1)
        pm = re.search(r"\bpp?\.\s*([\d\-–]+)", rest)
        if pm:
            e["pages"] = pm.group(1)
    cm = re.match(r"^([A-Za-z一-鿿][^0-9;:(]{1,120}?)[\s,.;]+(?:(?:1[5-9]|20)\d\d|vol|\d)", rest, re.I)
    if cm:
        e["container"] = cm.group(1).strip(" ,.")
    e["type"] = "article" if e.get("container") and (e.get("volume") or e.get("pages")) else e.get("type", "other")
    e["parse_confidence"] = 0.7 if (e.get("authors") and e.get("title") and e.get("year")) else 0.4
    e["parse_pattern"] = "generic"
    return e


def parse_reference_list(text: str, fname: str = "") -> tuple:
    entries, issues = [], []
    # LaTeX thebibliography text may reach here: strip the environment wrapper so each bibitem parses
    text = re.sub(r"\\renewcommand\{\\refname\}\{\}", "\n", text)
    text = re.sub(r"\\begin\{thebibliography\}\{[^}]*\}", "\n", text)
    text = re.sub(r"\\end\{thebibliography\}", "\n", text)
    items = re.findall(r"\\bibitem(?:\[[^\]]*\])?(?:\{\{([^}]+)\}\}|\{([^}]+)\})\s*(.*?)(?=\\bibitem|\Z)", text, re.S)
    for n, (k1, k2, body) in enumerate(items, 1):
        key = (k1 or k2 or "ref%d" % n).strip()
        body = re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", lambda m: m.group(1), body)
        e = parse_reference_string(re.sub(r"\s+", " ", body).strip())
        e["citation_number"] = str(n)
        e["key"] = key
        e["source"] = {"file": fname, "format": "bibitem", "index": n}
        entries.append(e)
    if items:
        return entries, issues
    for i, (num, s, line) in enumerate(split_reference_list(text), 1):
        if len(s) < 8:
            continue
        e = parse_reference_string(s)
        if num is not None:
            e["citation_number"] = str(num)
            e["key"] = f"ref{num}"
        e["source"] = {"file": fname, "format": "reflist", "index": i, "line": line}
        if e.get("parse_confidence", 0) < 0.6:
            issues.append({"code": "reflist_low_confidence", "severity": "warning", "file": fname, "line": line,
                           "detail": f"reference parsed with low confidence: {s[:80]}"})
        entries.append(e)
    return entries, issues


# ---------------------------------------------------------------- dispatch
def sniff(text: str, fname: str = "") -> str:
    head = text.lstrip("﻿ \t\r\n")[:4000]
    low = fname.lower()
    if re.search(r"@\s*(article|book|inproceedings|incollection|misc|phdthesis|mastersthesis|techreport|online|string|"
                 r"inbook|conference|proceedings|unpublished|thesis|report|patent|standard|dataset|software|preprint)\s*[{(]",
                 head, re.I):
        return "bibtex"
    if re.search(r"^TY\s{1,2}-", head, re.M):
        return "ris"
    if re.search(r"^%0\s", head, re.M) or (re.search(r"^%[AT]\s", head, re.M) and re.search(r"^%[DJ]\s", head, re.M)):
        return "enw"
    if head.startswith("<") and ("<record" in head or "<xml" in head or "<records" in head):
        return "endnote-xml"
    if head[:1] in "[{":
        try:
            obj = json.loads(text)
            if _looks_like_csl_json(obj):
                return "json"
        except json.JSONDecodeError:
            pass
    if re.search(r"^\s*(SrcDatabase-来源库|Title-题名|Author-作者)\s*[:：]", head, re.M):
        return "cnki"
    if re.search(r"^\s*\{?Reference\s+Type\}?\s*[:：]", head, re.M | re.I) and re.search(r"^\s*\{?(?:Title|Author)\}?\s*[:：]", head, re.M | re.I):
        return "labeled"
    if low.endswith((".bib", ".bibtex")):
        return "bibtex"
    if low.endswith(".ris"):
        return "ris"
    if low.endswith(".enw"):
        return "enw"
    if re.search(r"^RT\s+\w", head, re.M) and re.search(r"^(A1|T1|JF|YR)\s", head, re.M):
        return "refworks"
    if low.endswith((".csv", ".tsv")) and looks_like_bib_csv(text, fname):
        return "csv"
    return "reflist"


_CSV_COL_MAP = {
    "title": "title", "article title": "title", "document title": "title", "题名": "title", "标题": "title", "文献名": "title",
    "author": "authors", "authors": "authors", "creator": "authors", "creators": "authors", "作者": "authors",
    "year": "year", "publication year": "year", "pub year": "year", "date": "year", "年份": "year", "出版年": "year", "年": "year", "发表时间": "year",
    "journal": "container", "publication title": "container", "source title": "container", "source": "container",
    "container": "container", "container-title": "container", "venue": "container", "booktitle": "container",
    "期刊": "container", "来源": "container", "文献来源": "container", "刊名": "container", "出版物": "container",
    "volume": "volume", "vol": "volume", "卷": "volume",
    "issue": "issue", "number": "issue", "no": "issue", "期": "issue",
    "pages": "pages", "page": "pages", "页码": "pages", "起止页码": "pages",
    "page start": "_sp", "start page": "_sp", "page end": "_ep", "end page": "_ep",
    "art. no.": "article_number", "article number": "article_number",
    "doi": "doi", "url": "url", "link": "url", "网址": "url",
    "isbn": "isbn", "issn": "issn", "publisher": "publisher", "出版社": "publisher", "出版者": "publisher",
    "place": "place", "出版地": "place", "school": "school", "institution": "school", "学位授予单位": "school",
    "abstract": "abstract", "abstract note": "abstract", "摘要": "abstract",
    "keywords": "keywords", "manual tags": "keywords", "automatic tags": "keywords", "关键词": "keywords",
    "item type": "type", "type": "type", "document type": "type", "文献类型": "type",
    "key": "key", "citation key": "key", "citekey": "key", "id": "key", "编号": "citation_number",
    "arxiv": "arxiv", "pmid": "pmid",
}


def looks_like_bib_table_headers(headers: list) -> bool:
    mapped = {_CSV_COL_MAP.get(re.sub(r"\s+", " ", str(h or "").strip().lstrip("\ufeff").lower()), "") for h in headers}
    mapped.discard("")
    return "title" in mapped and (
        bool(mapped & {"authors", "doi"})
        or len(mapped & {"year", "container", "volume", "pages", "_sp", "abstract", "isbn", "issn", "publisher"}) >= 2
    )


def _guess_csv_delim(first_line: str, fname: str = "") -> str:
    nt, nc, ns = first_line.count("\t"), first_line.count(","), first_line.count(";")
    if fname.lower().endswith(".tsv") or (nt >= 1 and nt >= max(nc, ns)):
        return "\t"
    if ns >= 1 and ns > nc:
        return ";"
    return ","


def looks_like_bib_csv(text: str, fname: str = "") -> bool:
    import csv as _csv, io as _io
    lines = text.lstrip("\ufeff").splitlines()[:5]
    if not lines or not lines[0].strip():
        return False
    delim = _guess_csv_delim(lines[0], fname)
    try:
        row = next(_csv.reader(_io.StringIO("\n".join(lines)), delimiter=delim), [])
    except Exception:
        return False
    return len(row) >= 2 and looks_like_bib_table_headers(row)


def _strip_excel_float(val: str) -> str:
    return re.sub(r"^(\d+)\.0+$", r"\1", val.strip())


def _rows_to_entries(rows: list, fname: str, fmt: str) -> tuple:
    entries, issues = [], []
    if not rows or not looks_like_bib_table_headers(rows[0]):
        return entries, issues
    headers = [_CSV_COL_MAP.get(re.sub(r"\s+", " ", str(h or "").strip().lstrip("\ufeff").lower()), "") for h in rows[0]]
    tmap = {"journalarticle": "article", "journal article": "article", "article": "article", "book": "book",
            "booksection": "chapter", "book section": "chapter", "conferencepaper": "conference",
            "conference paper": "conference", "thesis": "thesis", "dissertation": "thesis",
            "report": "report", "preprint": "preprint", "webpage": "webpage", "patent": "patent",
            "standard": "standard", "期刊": "article", "硕博": "thesis", "学位论文": "thesis", "会议": "conference"}
    int_like = {"citation_number", "volume", "issue", "pmid", "pages", "_sp", "_ep", "article_number"}
    for idx, row in enumerate(rows[1:], 2):
        if not any(str(c or "").strip() for c in row):
            continue
        rec = {}
        for ci, field in enumerate(headers):
            if field and ci < len(row):
                val = str(row[ci] or "").strip()
                if val and field in int_like:
                    val = _strip_excel_float(val)
                if val and not rec.get(field):
                    rec[field] = val
        if not rec.get("title") and not rec.get("doi"):
            continue
        if not rec.get("pages") and rec.get("_sp"):
            sp, ep = rec["_sp"], rec.get("_ep", "")
            rec["pages"] = f"{sp}-{ep}" if (ep and ep != sp) else sp
        e = model.new_entry(raw="")
        raw_auth = rec.get("authors", "")
        if raw_auth:
            e["authors"] = tn.split_authors(raw_auth)
        ym = re.search(r"((?:1[5-9]|20)\d\d)", rec.get("year", ""))
        e["year"] = ym.group(1) if ym else ""
        e["type"] = tmap.get(rec.get("type", "").lower().replace("_", " "), "article")
        for f in ("title", "container", "volume", "issue", "pages", "article_number", "doi", "url", "isbn", "issn",
                  "publisher", "place", "school", "abstract", "keywords", "key", "citation_number", "arxiv", "pmid"):
            if rec.get(f):
                e[f] = rec[f]
        if e.get("title"):
            e["language"] = "zh" if tn.has_cjk(e["title"]) else "en"
        e["source"] = {"file": fname, "format": fmt, "index": idx - 1, "line": idx}
        e["parse_confidence"] = 0.9
        entries.append(model.clean_entry(e))
    return entries, issues


def parse_csv(text: str, fname: str = "") -> tuple:
    import csv as _csv, io as _io
    clean = text.lstrip("\ufeff")
    first_line = clean.splitlines()[0] if clean.splitlines() else ""
    delim = _guess_csv_delim(first_line, fname)
    rows = list(_csv.reader(_io.StringIO(clean), delimiter=delim))
    return _rows_to_entries(rows, fname, "csv")


def _xlsx_si_text(si, ns: str) -> str:
    """Extract display text from an OOXML <si> element while ignoring CJK <rPh> phonetic runs."""
    t_direct = si.find(f"{ns}t")
    if t_direct is not None:
        return t_direct.text or ""
    parts = []
    for r in si.findall(f"{ns}r"):
        t = r.find(f"{ns}t")
        if t is not None and t.text:
            parts.append(t.text)
    return "".join(parts)


def _xlsx_read_rows(path: str, max_rows: int = 5000) -> list:
    import zipfile as _zf, xml.etree.ElementTree as _ET
    NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    def col_idx(ref: str) -> int:
        letters = re.match(r"([A-Za-z]+)", ref or "")
        if not letters:
            return -1
        n = 0
        for ch in letters.group(1).upper():
            n = n * 26 + (ord(ch) - ord("A") + 1)
        return n - 1
    def _parse_sheet(root, shared) -> list:
        rows = []
        for r_el in root.iter(f"{NS}row"):
            row = []
            for c_el in r_el.findall(f"{NS}c"):
                ci = col_idx(c_el.get("r", ""))
                if ci < 0:
                    ci = len(row)
                while len(row) <= ci:
                    row.append("")
                ctype = c_el.get("t", "")
                if ctype == "s":
                    v = c_el.find(f"{NS}v")
                    val = shared[int(v.text)] if (v is not None and v.text and v.text.isdigit() and int(v.text) < len(shared)) else ""
                elif ctype == "inlineStr":
                    is_el = c_el.find(f"{NS}is")
                    val = _xlsx_si_text(is_el, NS) if is_el is not None else "".join(t.text or "" for t in c_el.iter(f"{NS}t"))
                else:
                    v = c_el.find(f"{NS}v")
                    val = (v.text or "") if v is not None else ""
                row[ci] = val
            if any(str(c).strip() for c in row):
                rows.append(row)
                if len(rows) >= max_rows:
                    break
        return rows
    try:
        with _zf.ZipFile(path) as z:
            shared = []
            if "xl/sharedStrings.xml" in z.namelist():
                sr = _ET.fromstring(z.read("xl/sharedStrings.xml"))
                for si in sr.findall(f"{NS}si"):
                    shared.append(_xlsx_si_text(si, NS))
            sheets = sorted(
                (n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                key=lambda n: int(re.search(r"sheet(\d+)\.xml$", n).group(1)),
            )
            if not sheets:
                return []
            fallback_rows = []
            for sh in sheets:
                rows = _parse_sheet(_ET.fromstring(z.read(sh)), shared)
                if rows and looks_like_bib_table_headers(rows[0]):
                    return rows
                if not fallback_rows and rows:
                    fallback_rows = rows
            return fallback_rows
    except Exception:
        return []


def peek_xlsx_headers(path: str) -> bool:
    rows = _xlsx_read_rows(path, max_rows=2)
    return bool(rows) and looks_like_bib_table_headers(rows[0])


def parse_xlsx(path: str) -> tuple:
    rows = _xlsx_read_rows(path)
    return _rows_to_entries(rows, path, "xlsx")


def parse_refworks(text: str, fname: str = "") -> tuple:
    """RefWorks tagged export: 'RT Journal Article' / 'A1 family, given' / 'T1 title' / 'JF journal' /
    'YR year' / 'VO volume' / 'IS issue' / 'SP start' / 'OP end' blocks separated by blank lines."""
    entries, issues = [], []
    blocks, cur = [], {}
    for no, raw in enumerate(text.splitlines(), 1):
        m = re.match(r"^([A-Z][A-Z0-9])\s(.*)$", raw)
        if not raw.strip():
            if cur:
                blocks.append(cur)
                cur = {}
            continue
        if m:
            if m.group(1) == "RT" and cur.get("RT"):
                blocks.append(cur)
                cur = {}
            cur.setdefault(m.group(1), []).append(m.group(2).strip())
        elif cur and cur:
            k = list(cur)[-1]
            cur[k][-1] += " " + raw.strip()
    if cur:
        blocks.append(cur)
    for b in blocks:
        # CNKI-style RefWorks exports put multiple authors in one A1 line (CJK or semicolon-separated);
        # keep English "Family, Given" intact.
        fixed = []
        for a in b.get("A1", []):
            if tn.has_cjk(a) or any(sep in a for sep in (";", "；", "，")):
                fixed.extend([x.strip() for x in re.split(r"[,，;；]\s*", a) if x.strip()])
            elif a.strip():
                fixed.append(a.strip())
        if fixed:
            b["A1"] = fixed
    tmap = {"journal article": "article", "book": "book", "book section": "chapter", "conference proceedings": "conference",
            "thesis": "thesis", "report": "report", "web page": "webpage", "dissertation": "thesis"}
    for i, b in enumerate(blocks, 1):
        if not b.get("T1") and not b.get("TI"):
            continue
        g = lambda *tags: next((b[t][0] for t in tags if b.get(t)), "")
        authors = []
        for a in b.get("A1", []) + b.get("AU", []):
            a = a.strip()
            if "," in a:
                fam, giv = [x.strip() for x in a.split(",", 1)]
                authors.append(f"{fam}, {giv}" if giv else fam)
            else:
                authors.append(a)
        e = model.new_entry(raw="")
        e.update(type=tmap.get(g("RT").lower(), "article"), authors=authors, title=g("T1", "TI"), year=g("YR", "FD"),
                 container=g("JF", "JO", "T2", "JA"), volume=g("VO"), issue=g("IS"),
                 pages=("-".join([g("SP"), g("OP")]).strip("-") if g("SP") else ""), publisher=g("PB"),
                 place=g("PP"), url=g("UL"), doi=g("DO"), abstract=g("AB"), isbn=g("SN"), language="zh" if tn.has_cjk(g("T1", "TI")) else "en")
        e["source"] = {"file": fname, "format": "refworks", "index": i}
        e["parse_confidence"] = 0.9
        entries.append(model.clean_entry(e))
    return entries, issues


def parse_labeled_export(text: str, fname: str = "") -> tuple:
    """Parse NoteExpress / EndNote 'Show All Fields' labeled text ('Reference Type: ...' or '{Reference Type}: ...')."""
    entries, issues = [], []
    blocks, cur = [], {}
    key_map = {
        "reference type": "type", "author": "authors", "authors": "authors", "title": "title",
        "journal": "container", "secondary title": "container", "book title": "container",
        "year": "year", "volume": "volume", "issue": "issue", "number": "issue",
        "pages": "pages", "doi": "doi", "url": "url", "publisher": "publisher",
        "place published": "place", "city": "place", "isbn": "isbn", "issn": "issn",
        "abstract": "abstract", "keywords": "keywords", "label": "key", "accession number": "pmid",
    }
    tmap = {
        "journal article": "article", "book": "book", "book section": "chapter", "conference paper": "conference",
        "conference proceedings": "conference", "thesis": "thesis", "dissertation": "thesis",
        "report": "report", "web page": "webpage", "patent": "patent", "standard": "standard", "preprint": "preprint",
    }
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if cur:
                blocks.append(cur)
                cur = {}
            continue
        m = re.match(r"^\{?([A-Za-z][A-Za-z0-9 _/\-]{1,30})\}?\s*[:：]\s*(.*)$", line)
        if m:
            k = key_map.get(re.sub(r"\s+", " ", m.group(1).strip().lower()))
            v = m.group(2).strip()
            if k == "type" and cur.get("title"):
                blocks.append(cur)
                cur = {}
            if k and v:
                cur.setdefault(k, []).append(v)
        elif cur:
            last_k = list(cur)[-1]
            cur[last_k][-1] += " " + line
    if cur:
        blocks.append(cur)
    for i, b in enumerate(blocks, 1):
        if not b.get("title") and not b.get("doi"):
            continue
        g = lambda k: " ".join(b.get(k) or []).strip()
        authors = []
        for raw_a in b.get("authors") or []:
            authors.extend(tn.split_authors(raw_a))
        e = model.new_entry(raw="")
        e.update(
            type=tmap.get(g("type").lower(), "article"),
            authors=authors,
            title=g("title"),
            year=(re.search(r"((?:1[5-9]|20)\d\d)", g("year")).group(1) if re.search(r"((?:1[5-9]|20)\d\d)", g("year")) else ""),
            container=g("container"),
            volume=g("volume"),
            issue=g("issue"),
            pages=g("pages"),
            doi=g("doi"),
            url=g("url"),
            publisher=g("publisher"),
            place=g("place"),
            isbn=g("isbn"),
            issn=g("issn"),
            abstract=g("abstract"),
            keywords="; ".join(b.get("keywords") or []),
            key=g("key"),
            language="zh" if tn.has_cjk(g("title")) else "en",
        )
        e["source"] = {"file": fname, "format": "labeled", "index": i}
        e["parse_confidence"] = 0.9
        entries.append(model.clean_entry(e))
    return entries, issues


def parse_library_text(text: str, fname: str = "", fmt: str = "") -> tuple:
    fmt = fmt or sniff(text, fname)
    fn = {"bibtex": parse_bibtex, "ris": parse_ris, "enw": parse_enw, "json": parse_csl_json,
          "endnote-xml": parse_endnote_xml, "cnki": parse_cnki_tagged, "reflist": parse_reference_list,
          "refworks": parse_refworks, "csv": parse_csv, "labeled": parse_labeled_export}[fmt]
    entries, issues = fn(text, fname)
    for e in entries:
        e.setdefault("source", {})["format"] = e.get("source", {}).get("format", fmt)
    return entries, issues, fmt


def parse_library_file(path: str, fmt: str = "") -> tuple:
    """Parse any supported library file (including binary .xlsx spreadsheets and all text formats)."""
    if path.lower().endswith(".xlsx"):
        entries, issues = parse_xlsx(path)
        for e in entries:
            e.setdefault("source", {})["format"] = "xlsx"
        return entries, issues, "xlsx"
    from . import manuscript as _M
    with open(path, "rb") as fh:
        text = _M.decode(fh.read())
    return parse_library_text(text, path, fmt=fmt)
