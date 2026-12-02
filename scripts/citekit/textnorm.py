"""Normalization helpers shared by parsers, dedupe, verification and claim matching."""
from __future__ import annotations

import functools
import re
import unicodedata
from difflib import SequenceMatcher

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>{}，。；、）)\]]+", re.I)
ARXIV_RE = re.compile(r"(?:arxiv[:\s/]*|abs/)(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", re.I)
PREPRINT_DOI_PREFIXES = ("10.48550/", "10.1101/", "10.20944/", "10.31234/", "10.26434/", "10.21203/", "10.2139/ssrn")

FULL2HALF = {ord("，"): ",", ord("。"): ".", ord("："): ":", ord("；"): ";", ord("（"): "(", ord("）"): ")",
             ord("［"): "[", ord("］"): "]", ord("【"): "[", ord("】"): "]", ord("－"): "-", ord("—"): "-",
             ord("–"): "-", ord("　"): " ", ord("“"): '"', ord("”"): '"', ord("‘"): "'", ord("’"): "'",
             ord("、"): ","}

STOP_EN = set("""a an the of and or in on for to with by from at as is are was were be been being this that these those
it its into via using use used based study studies analysis new toward towards between among under over than which
their our we us can may also not no such more most other""".split())


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def to_halfwidth_punct(text: str) -> str:
    return (text or "").translate(FULL2HALF)


_TEX_MARKUP_RE = re.compile(r"\\(?:textit|textbf|emph|mathrm|mathit|textsc|textrm|texttt)\s*\{([^{}]*)\}")
_TEX_ACCENTS = [
    (re.compile(re.escape(cmd) + r"\s*\{?\\?([A-Za-z])\}?"), comb)
    for cmd, comb in {
        "\\'": "\u0301", "\\`": "\u0300", '\\"': "\u0308", "\\^": "\u0302", "\\~": "\u0303",
        "\\c": "\u0327", "\\v": "\u030c", "\\u": "\u0306", "\\=": "\u0304", "\\.": "\u0307", "\\H": "\u030b",
    }.items()
]
_TEX_SS_RE = re.compile(r"\\ss\b")
_TEX_MATH_RE = re.compile(r"\$([^$]*)\$")
_TEX_CMD_RE = re.compile(r"\\[a-zA-Z]+\s*")
_NON_TITLE_RE = re.compile(r"[^\w\u3400-\u9fff]+")
_NON_ALPHA_RE = re.compile(r"[^a-z]")


def strip_tex(text: str) -> str:
    """Remove common BibTeX/LaTeX markup from a field value."""
    t = text or ""
    if "\\" not in t and "{" not in t and "}" not in t and "$" not in t and "~" not in t:
        return " ".join(t.split())
    t = _TEX_MARKUP_RE.sub(r"\1", t)
    if "\\" in t:
        for pat, comb in _TEX_ACCENTS:
            t = pat.sub(lambda m, c=comb: unicodedata.normalize("NFC", m.group(1) + c), t)
        t = t.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_").replace("\\$", "$")
        t = _TEX_SS_RE.sub("ß", t)
    t = t.replace("~", " ")
    if "$" in t:
        t = _TEX_MATH_RE.sub(r"\1", t)
    t = t.replace("{", "").replace("}", "")
    if "\\" in t:
        t = _TEX_CMD_RE.sub("", t)
    return " ".join(t.split())


def norm_doi(value: str) -> str:
    if not value:
        return ""
    v = nfkc(value).strip()
    v = re.sub(r"^(?:https?://)?(?:dx\.)?doi\.org/", "", v, flags=re.I)
    v = re.sub(r"^doi\s*[:：]?\s*", "", v, flags=re.I)
    m = re.search(r"10\.\d{4,9}/[^\s\"<>{}，。；、]+", v)
    if not m:
        return ""
    d = m.group(0).rstrip(".,;]")
    while d.endswith(")") and d.count("(") < d.count(")"):
        d = d[:-1].rstrip(".,;")
    return d.lower()


def is_preprint_doi(doi: str) -> bool:
    d = (doi or "").lower()
    return any(d.startswith(p) for p in PREPRINT_DOI_PREFIXES)


def find_arxiv(*values: str) -> str:
    for v in values:
        if not v:
            continue
        m = ARXIV_RE.search(v)
        if m:
            return m.group(1).lower()
        m = re.search(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", v, re.I)
        if m:
            return m.group(1)
    return ""


@functools.lru_cache(maxsize=4096)
def norm_title(title: str) -> str:
    """Case, accent, punctuation and whitespace insensitive key."""
    t = strip_tex(nfkc(title)).lower()
    if not t.isascii():
        t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    t = _NON_TITLE_RE.sub("", t)
    return t.replace("_", "")


@functools.lru_cache(maxsize=8192)
def _title_sim_cached(na: str, nb: str) -> float:
    sm = SequenceMatcher(None, na, nb)
    # Strictly below 0.50 caller thresholds (e.g. doi_points_to_other_work < 0.5)
    if sm.real_quick_ratio() < 0.45 or sm.quick_ratio() < 0.45:
        return sm.quick_ratio()
    return sm.ratio()


def title_similarity(a: str, b: str) -> float:
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return _title_sim_cached(na, nb) if na <= nb else _title_sim_cached(nb, na)


def tokens(text: str) -> list:
    """English word tokens (light stemming) plus CJK character bigrams."""
    t = nfkc(text or "").lower()
    out = []
    for w in re.findall(r"[a-z][a-z0-9\-]+|\d+(?:\.\d+)?", t):
        if w in STOP_EN or len(w) < 2:
            continue
        for suf in ("ization", "isation", "ations", "ation", "ments", "ment", "ness", "ings", "ing", "ies", "es", "ed", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.append(w)
    for run in re.findall(r"[\u3400-\u9fff]+", t):
        if len(run) == 1:
            out.append(run)
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out


@functools.lru_cache(maxsize=4096)
def surname_key(name: str) -> str:
    n = strip_tex(nfkc(name)).strip()
    if not n:
        return ""
    if has_cjk(n):
        c = re.sub(r"\s+", "", n)
        return c[:1] + "|" + c
    sur = parse_name(n)["family"]
    if not sur.isascii():
        sur = "".join(c for c in unicodedata.normalize("NFD", sur) if unicodedata.category(c) != "Mn")
    return _NON_ALPHA_RE.sub("", sur.lower())


def _split_top_and(s: str) -> list:
    """Split BibTeX author list on top-level (brace-depth 0) ' and ', keeping braced corporate names intact."""
    parts, cur, depth, i, n = [], [], 0, 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "{":
            depth += 1
            cur.append(ch)
            i += 1
        elif ch == "}":
            depth = max(0, depth - 1)
            cur.append(ch)
            i += 1
        elif depth == 0 and s[i:i + 5].lower() == " and ":
            parts.append("".join(cur).strip())
            cur = []
            i += 5
        else:
            cur.append(ch)
            i += 1
    if cur:
        parts.append("".join(cur).strip())
    return [p for p in parts if p]


def split_authors(value: str) -> list:
    """Split an author field from BibTeX ('and'), RIS-like lists or Chinese lists."""
    if not value:
        return []
    raw = nfkc(value).strip()
    if "{" in raw and re.search(r"\s+and\s+", raw, re.I):
        raw_parts = _split_top_and(raw)
        out = []
        for p in raw_parts:
            p = p.strip()
            if p.startswith("{") and p.endswith("}") and p.count("{") == 1:
                out.append(p)
            else:
                out.append(strip_tex(p) if ("\\" in p or "{" in p) else p)
        return [x for x in out if x and x.lower() not in ("et al", "et al.", "等")]
    if raw.startswith("{") and raw.endswith("}") and raw.count("{") == 1:
        return [raw]
    v = strip_tex(raw) if "\\" in raw or "{" in raw else raw
    v = nfkc(v).strip()
    if re.search(r"\s+and\s+", v):
        parts = re.split(r"\s+and\s+", v)
    elif ";" in v:
        parts = v.split(";")
    elif has_cjk(v):
        parts = re.split(r"[,，、;；]\s*", v)
    elif v.count(",") >= 2 and not re.search(r",\s*[A-Z]\.?(?:\s|$|,)", v):
        parts = v.split(",")
    else:
        parts = re.split(r"(?<=\.),\s+|,\s+(?=[A-Z][a-z]+,)", v) if v.count(",") > 1 else [v]
    out, more = [], False
    for p in parts:
        p = p.strip().strip(",;")
        tail = re.search(r"\s*(?:等|et\s+al\.?)$", p)
        p = re.sub(r"\s*(?:等|et\s+al\.?)$", "", p).strip()
        if p and p.lower() not in ("others", "et al", "et al."):
            out.append(p)
        elif p:
            tail = True
        more = more or bool(tail)
    if more:
        out.append("others")
    return out


PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "del", "la", "le", "du", "dos", "ten", "ter"}


def _split_trailing_particles(given: str) -> tuple:
    """CSL name particles: 'Veen, P. H. van der' -> family 'van der Veen', given 'P. H.'."""
    toks = given.split()
    j = len(toks)
    while j > 0 and toks[j - 1].strip(".").lower() in PARTICLES:
        j -= 1
    return " ".join(toks[:j]), " ".join(toks[j:])


@functools.lru_cache(maxsize=4096)
def surname_core(name: str) -> str:
    """Surname without leading particles, for comparison ('van der Veen' == 'Veen')."""
    fam = (parse_name(name).get("family") or "").lower()
    toks = [t for t in re.split(r"[\s\-]+", fam) if t]
    while len(toks) > 1 and toks[0].strip(".") in PARTICLES:
        toks.pop(0)
    return toks[-1] if toks else ""


SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
_CORP_RE = re.compile(
    r"\b(?:organization|organisation|committee|ministry|agency|association|institute|commission|department|"
    r"administration|society|council|foundation|university|center|centre|group|consortium|board|bureau)\b", re.I)


def _is_all_upper_word(w: str) -> bool:
    letters = [c for c in w if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def parse_name(name: str) -> dict:
    """Return {'family':..., 'given':..., 'cjk': bool}."""
    n = nfkc(name).strip()
    if n.startswith("{") and n.endswith("}") and n.count("{") == 1:
        return {"family": n[1:-1].strip(), "given": "", "cjk": has_cjk(n)}
    if has_cjk(n):
        return {"family": re.sub(r"\s+", "", n), "given": "", "cjk": True}
    if "," in n:
        segs = [s.strip() for s in n.split(",")]
        if len(segs) >= 3 and segs[1].strip(".").lower() in SUFFIXES:
            fam, giv = segs[0], ", ".join(segs[2:])
        else:
            fam, giv = segs[0], ", ".join(segs[1:])
        giv_toks = giv.split()
        if giv_toks and giv_toks[-1].strip(".").lower() in SUFFIXES:
            giv_toks.pop()
        giv, tail = _split_trailing_particles(" ".join(giv_toks))
        return {"family": (tail + " " + fam).strip() if tail else fam.strip(), "given": giv.strip(), "cjk": False}
    parts = n.split()
    if len(parts) == 1:
        return {"family": parts[0], "given": "", "cjk": False}
    if len(parts) >= 2 and _CORP_RE.search(n):
        return {"family": n, "given": "", "cjk": False}
    # strip trailing generational suffix ('John Smith Jr.', 'William Gates III')
    if len(parts) >= 3 and parts[-1].strip(".").lower() in SUFFIXES:
        parts = parts[:-1]
    ini = r"(?:[A-Z]{1,3}\.?|[A-Z]\.?-[A-Za-z]\.?|(?:[A-Z]\.){1,3})"
    # Handle comma-less reversed names with trailing lowercase particles: 'Veen P H van der'
    t = len(parts)
    while t > 1 and parts[t - 1].islower() and parts[t - 1].strip(".") in PARTICLES:
        t -= 1
    if t < len(parts):
        rem, tail_p = parts[:t], parts[t:]
        k = len(rem)
        while k > 1 and re.fullmatch(ini, rem[k - 1]):
            k -= 1
        if k < len(rem):
            return {"family": " ".join(tail_p + rem[:k]), "given": " ".join(rem[k:]), "cjk": False}
    # If leading tokens are dotted initials ('J. K. LI', 'A. B. Smith'), keep normal Western order
    if not parts[0].endswith(".") and not re.fullmatch(r"[A-Z]\.(?:[A-Z]\.)*", parts[0]):
        k = len(parts)
        while k > 1 and re.fullmatch(ini, parts[k - 1]):
            k -= 1
        if k < len(parts) and (
            k == 1
            or all(_is_all_upper_word(p) or p.islower() for p in parts[:k])
            or all(p.strip(".").lower() in PARTICLES for p in parts[:k - 1])
        ):
            return {"family": " ".join(parts[:k]), "given": " ".join(parts[k:]), "cjk": False}
    if _is_all_upper_word(parts[0]) and len(parts[0]) > 1 and not all(_is_all_upper_word(p) for p in parts):
        i = 1
        while i < len(parts) and parts[i].lower() in PARTICLES:
            i += 1
        return {"family": " ".join(parts[:i]), "given": " ".join(parts[i:]), "cjk": False}
    if all(_is_all_upper_word(p) for p in parts) and not parts[0].endswith(".") and not re.fullmatch(r"[A-Z]\.(?:[A-Z]\.)*", parts[0]):
        if parts[0].lower() in PARTICLES:
            return {"family": " ".join(parts), "given": "", "cjk": False}
        return {"family": parts[0], "given": " ".join(parts[1:]), "cjk": False}
    i = len(parts) - 1
    while i > 0 and (parts[i - 1].lower() in PARTICLES or parts[i - 1].strip(".").lower() in PARTICLES):
        i -= 1
    return {"family": " ".join(parts[i:]), "given": " ".join(parts[:i]), "cjk": False}


_GIVEN_SYLLABLES_2 = {"AL", "AN", "BO", "DI", "ED", "FU", "GE", "GU", "HE", "HU", "JI", "JO", "KE", "LE", "LI",
                      "LU", "MA", "ME", "MI", "MO", "MU", "NA", "NI", "NO", "PU", "QI", "QU", "SU", "TA", "TE",
                      "TU", "TY", "WU", "XI", "XU", "YA", "YE", "YI", "YU", "ZE", "ZI"}


def initials(given: str, with_periods: bool = True, sep: str = " ") -> str:
    if not given:
        return ""
    norm = re.sub(r"\.(?!-)", " ", given.strip())
    bits = []
    for part in re.split(r"\s+", norm.strip()):
        if not part:
            continue
        hy = []
        subs = [re.sub(r"[^A-Za-zÀ-Þà-þ]", "", x) for x in part.split("-")]
        subs = [x for x in subs if x]
        if not subs:
            continue
        initials_only = all(len(x) <= 1 for x in subs) or all(
            x.isupper() and len(x) <= 3 and not re.search(r"[AEIOUY]", x) for x in subs
        )
        for sub in subs:
            is_multi_init = (
                sub.isupper() and len(subs) == 1 and len(part) <= 3 and 2 <= len(sub) <= 3
                and (not re.search(r"[AEIOUY]", sub) or (len(sub) == 2 and sub not in _GIVEN_SYLLABLES_2))
            )
            letters = sub if is_multi_init else sub[0]
            hy.append(sep.join(ch.upper() + ("." if with_periods else "") for ch in letters if ch.isalpha()))
        if initials_only and len(subs) > 1 and not with_periods:
            bits.append(sep.join(hy))
        else:
            bits.append("-".join(hy))
    return sep.join(b for b in bits if b)


def clean_pages(pages: str) -> str:
    p = to_halfwidth_punct(nfkc(pages or "")).strip()
    p = re.sub(r"\s*-{1,2}\s*", "-", p)
    m = re.fullmatch(r"(\d+)-(\d+)", p)
    if m:
        a, b = m.group(1), m.group(2)
        if len(b) < len(a):
            full = a[:len(a) - len(b)] + b
            if int(full) >= int(a):
                p = a + "-" + full
    return p


def isbn13(value: str) -> str:
    """Normalize ISBN-10 or ISBN-13 to ISBN-13 digits; '' when the check digit is wrong."""
    if not isbn_valid(value):
        return ""
    s = re.sub(r"[^0-9Xx]", "", value or "").upper()
    if len(s) == 13:
        return s
    body = "978" + s[:9]
    total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(body))
    return body + str((10 - total % 10) % 10)


def isbn_valid(value: str) -> bool:
    s = re.sub(r"[^0-9Xx]", "", value or "")
    if len(s) == 10 and s[:9].isdigit() and (s[9].isdigit() or s[9] in "Xx"):
        total = sum((10 - i) * (10 if c in "Xx" else int(c)) for i, c in enumerate(s))
        return total % 11 == 0
    if len(s) == 13 and s.isdigit():
        total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(s))
        return total % 10 == 0
    return False


def issn_valid(value: str) -> bool:
    s = re.sub(r"[^0-9Xx]", "", value or "")
    if len(s) != 8 or not s[:7].isdigit():
        return False
    total = sum((8 - i) * int(c) for i, c in enumerate(s[:7]))
    check = (11 - total % 11) % 11
    return (s[7] in "Xx" and check == 10) or (s[7].isdigit() and int(s[7]) == check)
