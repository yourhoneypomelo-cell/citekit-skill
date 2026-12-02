"""Reference formatters (GB/T 7714-2015 numeric and author-year, APA 7, Vancouver, IEEE) and library writers
(BibTeX, RIS, CSL-JSON, EndNote tagged). Formatters never invent a missing field: they leave it out and
report it through model.missing_fields.
"""
from __future__ import annotations

import json
import re

from . import bibparse
from . import model
from . import textnorm as tn

GB_CODE = {"article": "J", "book": "M", "chapter": "M", "conference": "C", "proceedings": "C", "thesis": "D",
           "report": "R", "patent": "P", "standard": "S", "webpage": "EB/OL", "preprint": "PP", "dataset": "DS",
           "software": "CP", "newspaper": "N", "other": "Z"}

STYLE_ALIASES = {
    "gbt7714": "gbt7714-numeric", "gb/t7714": "gbt7714-numeric", "gb7714": "gbt7714-numeric",
    "gbt7714-2015": "gbt7714-numeric", "gb/t 7714-2015": "gbt7714-numeric", "gbt": "gbt7714-numeric",
    "顺序编码制": "gbt7714-numeric", "gbt7714-authoryear": "gbt7714-authoryear", "著者-出版年制": "gbt7714-authoryear",
    "apa": "apa7", "apa7": "apa7", "apa 7": "apa7", "apa-7": "apa7", "apa 7th": "apa7", "vancouver": "vancouver",
    "ieee": "ieee", "nature": "nature", "nature style": "nature", "acs": "acs", "acs style": "acs",
    "numeric": "gbt7714-numeric",
    "gbt7714-2025": "gbt7714-2025-numeric", "gb/t 7714-2025": "gbt7714-2025-numeric",
    "gbt7714-2025-numeric": "gbt7714-2025-numeric", "gbt7714-2025-authoryear": "gbt7714-2025-authoryear",
}


NATIVE_STYLES = {
    "gbt7714-numeric", "gbt7714-authoryear",
    "gbt7714-2025-numeric", "gbt7714-2025-authoryear",
    "apa7", "vancouver", "ieee", "nature", "acs",
}
_NON_NATIVE_STYLE_NAMES = {"science", "rsc", "chicago", "mla", "harvard", "cell", "lancet", "springer", "elsevier"}


def is_native_style(name: str) -> bool:
    """True only when the requested style name is natively formatted by one of the 9 built-in styles."""
    n = (name or "").strip().lower().replace("—", "-").replace("–", "-")
    if not n or n in _NON_NATIVE_STYLE_NAMES:
        return False
    if n in STYLE_ALIASES:
        return True
    if any(tok in n for tok in ("7714", "国标", "gb/t", "顺序编码", "著者")):
        return True
    return bool(re.search(r"\b(?:apa7?|vancouver|icmje|ieee|nature|acs)\b", n))


def resolve_style(name: str) -> str:
    n = (name or "").strip().lower().replace("—", "-").replace("–", "-")
    if n in STYLE_ALIASES:
        return STYLE_ALIASES[n]
    if "7714" in n or "国标" in n or "gb/t" in n:
        v25 = "2025" in n
        ay = "著者" in n or "author" in n
        if v25:
            return "gbt7714-2025-authoryear" if ay else "gbt7714-2025-numeric"
        return "gbt7714-authoryear" if ay else "gbt7714-numeric"
    if re.search(r"\bapa7?\b", n):
        return "apa7"
    if re.search(r"\bnature\b", n):
        return "nature"
    if re.search(r"\bacs\b", n):
        return "acs"
    if re.search(r"\b(?:vancouver|icmje)\b", n):
        return "vancouver"
    if re.search(r"\bieee\b", n):
        return "ieee"
    return "gbt7714-numeric"


# ---------------------------------------------------------------- names
def _gb_name(a: str) -> str:
    p = tn.parse_name(a)
    if p["cjk"]:
        return p["family"]
    fam = p["family"].upper()
    ini = tn.initials(p["given"], with_periods=False, sep=" ")
    return f"{fam} {ini}".strip()


def gb_authors(names: list, more: bool = False) -> str:
    """GB/T 7714-2015 8.1.1: list up to three authors, then ', 等' (Chinese) or ', et al' (other languages)."""
    if not names:
        return ""
    cjk = any(tn.has_cjk(n) for n in names[:1])
    shown = [_gb_name(n) for n in names[:3]]
    s = ", ".join(shown)
    if len(names) > 3 or more:
        s += ", 等" if cjk else ", et al"
    return s


PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "del", "la", "le", "du", "dos", "ten", "ter"}


def mixed_case_family(fam: str) -> str:
    """'VON LILIENFELD' -> 'von Lilienfeld', 'WONG-FOY' -> 'Wong-Foy', "O'NEIL" -> "O'Neil"; mixed case is kept."""
    if fam != fam.upper() or not re.search(r"[A-Z]", fam):
        return fam
    words = fam.split()
    out = []
    for i, w in enumerate(words):
        if w.lower() in PARTICLES and i < len(words) - 1:
            out.append(w.lower())
            continue
        parts = re.split(r"([\-'’])", w.lower())
        out.append("".join(p[:1].upper() + p[1:] if p not in "-'’" else p for p in parts))
    return " ".join(out)


def _apa_name(a: str) -> str:
    p = tn.parse_name(a)
    if p["cjk"]:
        return p["family"]
    ini = tn.initials(p["given"], with_periods=True, sep=" ")
    return f"{mixed_case_family(p['family'])}, {ini}".strip().rstrip(",")


def apa_authors(names: list, more: bool = False) -> str:
    if not names:
        return ""
    ns = [_apa_name(n) for n in names]
    if more:
        return ", ".join(ns) + ", et al."
    if len(ns) == 1:
        return ns[0]
    if len(ns) <= 20:
        return ", ".join(ns[:-1]) + ", & " + ns[-1]
    return ", ".join(ns[:19]) + ", . . . " + ns[-1]


def _van_name(a: str) -> str:
    p = tn.parse_name(a)
    if p["cjk"]:
        return p["family"]
    return f"{mixed_case_family(p['family'])} {tn.initials(p['given'], with_periods=False, sep='')}".strip()


def van_authors(names: list, limit: int = 6, more: bool = False) -> str:
    if not names:
        return ""
    ns = [_van_name(n) for n in names]
    if len(ns) > limit or more:
        return ", ".join(ns[:limit]) + ", et al"
    return ", ".join(ns)


def ieee_authors(names: list, more: bool = False) -> str:
    out = []
    for n in names:
        p = tn.parse_name(n)
        out.append(p["family"] if p["cjk"] else f"{tn.initials(p['given'])} {mixed_case_family(p['family'])}".strip())
    if len(out) > 6 or more:
        return out[0] + " et al."
    if len(out) <= 2:
        return " and ".join(out)
    return ", ".join(out[:-1]) + ", and " + out[-1]


def author_year_label(e: dict, lang_hint: str = "") -> str:
    a = e.get("authors") or []
    y = (e.get("year") or "n.d.") + e.get("extra", {}).get("year_suffix", "")
    if not a:
        return f"{e.get('title', '')[:20]}, {y}"
    fams = [tn.parse_name(x)["family"] for x in a]
    cjk = tn.has_cjk(fams[0])
    if not cjk:
        fams = [mixed_case_family(f) for f in fams]
    if len(fams) == 1 and not model.et_al(e):
        who = fams[0]
    elif len(fams) == 2 and not model.et_al(e):
        who = f"{fams[0]}和{fams[1]}" if cjk else f"{fams[0]} & {fams[1]}"
    else:
        who = f"{fams[0]}等" if cjk else f"{fams[0]} et al."
    return f"{who}, {y}"


# ---------------------------------------------------------------- formatters
def _end(s: str) -> str:
    s = s.strip()
    return s if s.endswith((".", "。", "?", "!")) else s + "."


def _pages(e):
    return e.get("pages") or e.get("article_number") or ""


def format_gbt(e: dict, authoryear: bool = False, v2025: bool = False) -> str:
    t = e.get("type", "other")
    code = GB_CODE.get(t, "Z")
    if e.get("url") and t not in ("webpage",) and code != "EB/OL" and (
        e.get("extra", {}).get("online") or t in ("dataset", "software")
    ):
        code += "/OL"
    au = gb_authors(e.get("authors") or [], model.et_al(e))
    title = e.get("title", "")
    yr = (e.get("year") or "") + (e.get("extra", {}).get("year_suffix", "") if authoryear else "")
    parts = []
    if authoryear:
        head = (au + ". " if au else "") + (yr + ". " if yr else "")
        body = f"{title}[{code}]"
    else:
        head = au + ". " if au else ""
        body = f"{title}[{code}]"
    if t == "article":
        tail = e.get("container", "")
        if not authoryear and yr:
            tail += f", {yr}"
        if e.get("volume"):
            tail += f", {e['volume']}"
        if e.get("issue"):
            tail += f"({e['issue']})"
        if _pages(e):
            tail += f": {_pages(e)}"
        parts.append(body + ". " + tail)
    elif t in ("book", "report", "proceedings", "standard", "thesis"):
        pub = e.get("school") if t == "thesis" else e.get("publisher", "")
        loc = e.get("place", "")
        pp = (f"{loc}: {pub}" if loc and pub else pub or loc)
        ed = e.get("edition", "")
        seg = body
        if t in ("standard", "report") and e.get("number_id") and e["number_id"] not in title:
            seg = f"{title}: {e['number_id']}[{code}]"
        if ed and ed not in ("1", "1st"):
            seg += f". {ed}{'版' if tn.has_cjk(title) else ' ed'}"
        tail = pp
        if not authoryear and yr:
            tail = f"{tail}, {yr}" if tail else yr
        if _pages(e) and t != "book":
            tail += f": {_pages(e)}"
        parts.append(seg + (". " + tail if tail else ""))
    elif t in ("chapter", "conference"):
        eds = e.get("editors") or []
        cont = e.get("container", "")
        inner = (gb_authors(eds) + ". " if eds else "") + cont
        pub = e.get("publisher", "")
        loc = e.get("place", "")
        pp = (f"{loc}: {pub}" if loc and pub else pub or loc)
        tail = pp
        if not authoryear and yr:
            tail = f"{tail}, {yr}" if tail else yr
        if _pages(e):
            tail += f": {_pages(e)}"
        parts.append(f"{body}//{inner}" + (". " + tail if tail else ""))
    elif t == "patent":
        nid = e.get("number_id", "")
        seg = f"{title}: {nid}[{code}]" if nid and nid not in title else body
        d = e.get("date") or yr
        parts.append(seg + (f". {d}" if d and not authoryear else ""))
    elif t == "newspaper":
        d = e.get("date") or yr
        tail = e.get("container", "") + (f", {d}" if d else "") + (f"({e['issue']})" if e.get("issue") else "")
        parts.append(body + ". " + tail)
    elif t == "preprint":
        cont = e.get("container") or ("arXiv" if e.get("arxiv") else "")
        tail = cont + (f": {e['arxiv']}" if e.get("arxiv") and e["arxiv"] not in cont else "")
        if not authoryear and yr:
            tail = f"{tail}, {yr}" if tail else yr
        online = bool(e.get("url") or e.get("arxiv") or e.get("extra", {}).get("online"))
        if v2025:
            pcode = "PP/OL" if online else "PP"
        else:
            pcode = "EB/OL" if online else "A"
        code = pcode
        parts.append(f"{title}[{pcode}]" + (". " + tail if tail else ""))
    elif t == "webpage":
        pub = e.get("publisher") or e.get("container", "")
        d = e.get("date") or ""
        acc = e.get("accessed", "")
        seg = f"{title}[EB/OL]"
        if pub:
            seg += f". {pub}"
        when = f"({d})" if d else (yr if yr and not authoryear else "")
        if when:
            seg += (", " if pub else ". ") + when
        parts.append(seg + (f"[{acc}]" if acc else ""))
    else:
        tail = e.get("container") or e.get("publisher", "")
        if not authoryear and yr:
            tail = f"{tail}, {yr}" if tail else yr
        parts.append(body + (". " + tail if tail else ""))
    s = head + parts[0]
    if code.endswith("/OL") and t != "webpage" and e.get("accessed") and f"[{e['accessed']}]" not in s:
        s = s.rstrip(".") + f"[{e['accessed']}]"
    s = _end(s)
    if e.get("url") and (code.endswith("/OL") or t in ("webpage", "preprint", "dataset", "software")):
        s += f" {e['url']}."
    if e.get("doi"):
        s += f" DOI:{e['doi']}."
    return s


_PROPER_NOUNS = {
    "china", "chinese", "english", "europe", "european", "america", "american", "asia", "asian", "japan", "japanese",
    "korea", "korean", "india", "indian", "germany", "german", "france", "french", "pacific", "atlantic", "arctic",
    "antarctic", "gaussian", "bayesian", "bayes", "markov", "fourier", "poisson", "euler", "raman", "boltzmann",
    "langmuir", "freundlich", "monte", "carlo", "boolean", "euclidean", "shannon", "newton", "newtonian", "maxwell",
    "laplace", "hilbert", "pearson", "spearman", "wilcoxon", "hessian", "jacobian", "lagrangian", "hamiltonian",
    "navier", "stokes", "reynolds", "darcy", "fick", "fickian", "arrhenius", "faraday", "nernst", "planck", "helmholtz",
    "gibbs", "donnan", "bragg", "auger", "xps", "sem", "tem", "afm", "ftir", "nmr", "python", "java", "linux",
    "windows", "docker", "latex", "bibtex", "zotero", "endnote", "beijing", "shanghai", "london", "paris", "tokyo",
}


def _sentence_case(title: str) -> str:
    if tn.has_cjk(title) or not title:
        return title
    words = title.split(" ")
    out = []
    for i, w in enumerate(words):
        if i == 0 or (out and out[-1].endswith((":", "?", "!", "—", "–"))):
            out.append(w[:1].upper() + w[1:])
        elif re.search(r"[A-Z].*[A-Z]|\d|[A-Z][a-z]*[A-Z]", w) or (w[:1].isupper() and len(w) <= 4 and w.isupper()):
            out.append(w)
        elif re.sub(r"[^A-Za-z]", "", w).lower() in _PROPER_NOUNS:
            out.append(w)
        else:
            out.append(w.lower() if w[:1].isupper() and not w[1:2].isupper() and _is_common_word(w) else w)
    return " ".join(out)


def _is_common_word(w: str) -> bool:
    core = re.sub(r"[^A-Za-z]", "", w)
    return core.isalpha() and core[:1].isupper() and core[1:].islower()


def format_apa(e: dict) -> str:
    t = e.get("type", "other")
    au = apa_authors(e.get("authors") or [], model.et_al(e))
    yr = (e.get("year") or "n.d.") + e.get("extra", {}).get("year_suffix", "")
    title = _sentence_case(e.get("title", ""))
    head = ((au if au.endswith(".") else au + ".") + " " if au else "") + f"({yr}). "
    if not au:
        head = f"{title}. ({yr}). "
    if t == "article":
        s = head + (f"{title}. " if au else "") + e.get("container", "")
        if e.get("volume"):
            s += f", {e['volume']}"
        if e.get("issue"):
            s += f"({e['issue']})"
        if _pages(e):
            s += f", {_pages(e)}"
        s = _end(s)
    elif t in ("book", "report"):
        s = head + (f"{title}" if au else "")
        if e.get("edition") and e["edition"] not in ("1", "1st"):
            s += f" ({e['edition']} ed.)"
        if t == "report" and e.get("number_id"):
            s += f" ({e['number_id']})"
        s = _end(s)
        pub = e.get("publisher") or e.get("school", "")
        if pub:
            s += f" {_end(pub)}"
    elif t in ("chapter", "conference"):
        eds = e.get("editors") or []
        s = head + (f"{title}. " if au else "")
        if eds:
            en = [f"{tn.initials(tn.parse_name(x)['given'])} {mixed_case_family(tn.parse_name(x)['family'])}".strip() for x in eds]
            s += "In " + (" & ".join(en) if len(en) <= 2 else ", ".join(en[:-1]) + ", & " + en[-1]) + \
                 (" (Eds.), " if len(en) > 1 else " (Ed.), ")
        elif e.get("container"):
            s += "In "
        s += e.get("container", "")
        if _pages(e):
            s += f" (pp. {_pages(e)})"
        s = _end(s)
        if e.get("publisher"):
            s += f" {_end(e['publisher'])}"
    elif t == "thesis":
        deg = e.get("extra", {}).get("degree", "")
        kind = "Doctoral dissertation" if re.search(r"phd|doctor|博士", deg, re.I) else (
            "Master's thesis" if deg else "Thesis")
        s = head + (f"{title} " if au else "") + f"[{kind}, {e.get('school', '')}]".replace(", ]", "]")
        s = _end(s)
    elif t == "preprint":
        cont = e.get("container") or ("arXiv" if e.get("arxiv") else "Preprint")
        s = head + (f"{title}. " if au else "") + cont
        s = _end(s)
    else:
        s = head + (f"{title}" if au else "")
        s = _end(s)
        if e.get("container") or e.get("publisher"):
            s += f" {_end(e.get('container') or e.get('publisher'))}"
    if e.get("doi"):
        s += f" https://doi.org/{e['doi']}"
    elif e.get("url"):
        s += f" {e['url']}"
    elif e.get("arxiv"):
        s += f" https://arxiv.org/abs/{e['arxiv']}"
    return s


def format_vancouver(e: dict) -> str:
    t = e.get("type", "other")
    au = van_authors(e.get("authors") or [], more=model.et_al(e))
    s = (au + ". " if au else "") + _end(e.get("title", ""))
    if t == "article":
        s += f" {e.get('container', '')}. {e.get('year', '')}"
        if e.get("volume"):
            s += f";{e['volume']}"
        if e.get("issue"):
            s += f"({e['issue']})"
        if _pages(e):
            s += f":{_pages(e)}"
        s += "."
    else:
        pub = e.get("publisher") or e.get("school") or e.get("container", "")
        loc = e.get("place", "")
        s += " " + (f"{loc}: " if loc else "") + (f"{pub}; " if pub else "") + f"{e.get('year', '')}."
    if e.get("doi"):
        s += f" doi:{e['doi']}"
    return s


IEEE_WORD_ABBREV = {
    "Journal": "J.", "Transactions": "Trans.", "Proceedings": "Proc.", "Communications": "Commun.",
    "Letters": "Lett.", "Magazine": "Mag.", "Reviews": "Rev.", "Selected": "Sel.", "Areas": "Areas",
    "Applied": "Appl.", "Advanced": "Adv.", "Materials": "Mater.", "Energy": "Energy", "Power": "Power",
    "Systems": "Syst.", "Networks": "Netw.", "Information": "Inf.", "Theory": "Theory", "Technology": "Technol.",
    "Engineering": "Eng.", "Science": "Sci.", "Physics": "Phys.", "Chemistry": "Chem.", "Optics": "Opt.",
    "Electronics": "Electron.", "Devices": "Devices", "Signal": "Signal", "Processing": "Process.",
    "Vehicular": "Veh.", "Conference": "Conf.", "International": "Int.", "Computing": "Comput.",
    "Internet": "Internet", "Things": "Things", "Wireless": "Wireless",
}


def abbrev_ieee_venue(name: str) -> str:
    """IEEE-style venue abbreviations: 'IEEE Transactions on Communications' -> 'IEEE Trans. Commun.'."""
    name = (name or "").strip()
    if not name or tn.has_cjk(name):
        return name
    words = name.replace("&", " and ").split()
    out = []
    for i, w in enumerate(words):
        bare = re.sub(r"[^A-Za-z]", "", w)
        if bare in ("on", "of", "and", "for", "the", "in"):
            if out and i < len(words) - 1:
                continue
            out.append(w)
            continue
        out.append(IEEE_WORD_ABBREV.get(bare, w))
    s2 = " ".join(out)
    s2 = re.sub(r"\bSci\.\s+Adv\.", "Sci. Adv.", s2)
    return re.sub(r"\s+", " ", s2).strip()


def format_ieee(e: dict) -> str:
    au = ieee_authors(e.get("authors") or [], model.et_al(e))
    title = (e.get("title") or "").strip()
    is_book = e.get("type") == "book"
    if is_book:
        t_part = f"{title}, " if not title.endswith(("?", "!")) else f"{title} "
    else:
        t_part = f"“{title}” " if title.endswith(("?", "!")) else f"“{title},” "
    s = (au + ", " if au else "") + t_part
    pg = _pages(e).replace("--", "–").replace("-", "–")
    pg_lbl = "pp." if "–" in pg else "p."
    if e.get("type") == "article":
        s += f"{abbrev_ieee_venue(e.get('container', ''))}"
        if e.get("volume"):
            s += f", vol. {e['volume']}"
        if e.get("issue"):
            s += f", no. {e['issue']}"
        if pg:
            s += f", {pg_lbl} {pg}"
        s += f", {e.get('year', '')}."
    else:
        venue = e.get("container") or e.get("publisher", "")
        s += f"{abbrev_ieee_venue(venue)}"
        if e.get("place"):
            s += f", {e['place']}"
        if pg:
            s += f", {pg_lbl} {pg}"
        s += f", {e.get('year', '')}."
    if e.get("doi"):
        s += f" doi: {e['doi']}."
    return s


def nature_authors(names: list, more: bool = False) -> str:
    """Nature house style: Surname, I. & Surname2, I. (up to 5 authors); Surname, I. et al. when >5."""
    if not names:
        return ""
    ns = [_apa_name(n) for n in names]
    if len(ns) > 5 or more:
        return ns[0] + " et al."
    if len(ns) == 1:
        return ns[0]
    return ", ".join(ns[:-1]) + " & " + ns[-1]


def format_nature(e: dict) -> str:
    """Nature journal style: Surname, I. et al. Title. Journal vol, pages (Year)."""
    t = e.get("type", "other")
    au = nature_authors(e.get("authors") or [], model.et_al(e))
    title = (e.get("title") or "").strip()
    yr = str(e.get("year") or "").strip()
    au_part = (_end(au) + " ") if au else ""
    title_part = (_end(title) + " ") if title else ""
    head = au_part + title_part
    if t == "article":
        venue = (e.get("container") or "").strip()
        vol = str(e.get("volume") or "").strip()
        pg = _pages(e).replace("--", "–").replace("-", "–")
        body = venue
        if vol:
            body = f"{body} {vol}" if body else vol
        if pg:
            body = f"{body}, {pg}" if body else pg
        tail = (f"{body} ({yr})." if body else f"({yr}).") if yr else (_end(body) if body else "")
        return (head + tail).strip()
    if t in ("chapter", "conference"):
        cont = (e.get("container") or "").strip()
        pub = (e.get("publisher") or "").strip()
        pg = _pages(e).replace("--", "–").replace("-", "–")
        segs = []
        if cont:
            segs.append(f"in {cont}")
        if pg:
            segs.append(pg)
        if pub:
            segs.append(pub)
        body = ", ".join(segs)
        tail = (f"{body} ({yr})." if body else f"({yr}).") if yr else (_end(body) if body else "")
        return (head + tail).strip()
    pub = (e.get("publisher") or e.get("school") or e.get("container") or "").strip()
    if t == "preprint":
        aid = e.get("arxiv") or ""
        pub = pub or (f"Preprint at arXiv:{aid}" if aid else "Preprint")
    body = pub
    if yr:
        return (head + (f"{body} ({yr})." if body else f"({yr}).")).strip()
    return _end((head + body).strip()) if (head or body) else ""


def acs_authors(names: list, more: bool = False) -> str:
    """ACS style: Surname, I.; Surname2, I. (et al. if >10)."""
    if not names:
        return ""
    ns = [_apa_name(n) for n in names]
    if len(ns) > 10 or more:
        return "; ".join(ns[:10]) + "; et al."
    return "; ".join(ns)


def format_acs(e: dict) -> str:
    """ACS journal style: Author1; Author2. Title. Journal Year, vol (issue), pages. DOI: ..."""
    t = e.get("type", "other")
    au = acs_authors(e.get("authors") or [], model.et_al(e))
    title = (e.get("title") or "").strip()
    yr = str(e.get("year") or "").strip()
    head = ((_end(au) + " ") if au else "") + ((_end(title) + " ") if title else "")
    if t == "article":
        s = head + (e.get("container") or "").strip()
        if yr:
            s += f" {yr}"
        if e.get("volume"):
            s += f", {e['volume']}"
        if e.get("issue"):
            s += f" ({e['issue']})"
        if _pages(e):
            s += f", {_pages(e)}"
        s = _end(s)
    elif t in ("chapter", "conference"):
        cont = (e.get("container") or "").strip()
        pub = (e.get("publisher") or "").strip()
        loc = (e.get("place") or "").strip()
        pg = _pages(e)
        segs = []
        if cont:
            segs.append(f"In {cont}")
        if pub or loc:
            segs.append(f"{pub}: {loc}" if (pub and loc) else (pub or loc))
        if yr:
            segs.append(yr)
        if pg:
            segs.append(f"pp {pg}")
        s = _end(head + "; ".join(segs)) if segs else head.strip()
    else:
        pub = (e.get("publisher") or e.get("school") or e.get("container") or "").strip()
        loc = (e.get("place") or "").strip()
        parts = [x for x in (pub, loc, yr) if x]
        s = _end(head + ", ".join(parts)) if parts else head.strip()
    if e.get("doi"):
        s += f" DOI: {e['doi']}."
    return s.strip()


def format_entry(e: dict, style: str) -> str:
    st = resolve_style(style)
    if st == "gbt7714-numeric":
        return format_gbt(e, authoryear=False, v2025=False)
    if st == "gbt7714-authoryear":
        return format_gbt(e, authoryear=True, v2025=False)
    if st == "gbt7714-2025-numeric":
        return format_gbt(e, authoryear=False, v2025=True)
    if st == "gbt7714-2025-authoryear":
        return format_gbt(e, authoryear=True, v2025=True)
    if st == "apa7":
        return format_apa(e)
    if st == "ieee":
        return format_ieee(e)
    if st == "nature":
        return format_nature(e)
    if st == "acs":
        return format_acs(e)
    return format_vancouver(e)


def _sort_name_key(raw: str) -> str:
    fam = tn.parse_name(raw)["family"]
    if tn.has_cjk(fam):
        # Chinese references sort by the pinyin reading of the surname (GB/T 7714-2015 9.2), not by code point
        from . import pinyin_surnames
        r = pinyin_surnames.readings(re.sub(r"\s+", "", fam))
        if r:
            return r[0].lower() + "~" + fam
        return "zzzz" + fam
    return fam.lower()


def _sort_family(e: dict) -> str:
    a = e.get("authors") or []
    if not a:
        return (e.get("title") or "").lower()
    return _sort_name_key(a[0])


def apa_sort_key(e: dict):
    aus = e.get("authors") or []
    first = _sort_family(e)
    first_given = tn.parse_name(aus[0])["given"].lower()[:1] if aus else ""
    multi_rank = 0 if (len(aus) <= 1 and not model.et_al(e)) else 1
    rest = tuple(_sort_name_key(a) for a in aus[1:])
    return (first, first_given, multi_rank, rest, e.get("year") or "9999", e.get("title", "").lower())


def assign_year_suffixes(entries: list) -> list:
    """APA/GB author-year: same in-text author label + year gets a, b, c by title."""
    groups = {}
    for e in entries:
        aus = e.get("authors") or []
        if len(aus) >= 3 or (aus and model.et_al(e)):
            ak = (tn.surname_key(aus[0]), "et_al")
        else:
            ak = tuple(tn.surname_key(a) for a in aus)
        k = (ak, e.get("year"))
        groups.setdefault(k, []).append(e)
    changed = []
    for k, items in groups.items():
        if len(items) > 1 and k[1]:
            for i, e in enumerate(sorted(items, key=apa_sort_key)):
                suf = chr(97 + i)
                if e.get("extra", {}).get("year_suffix") != suf:
                    e.setdefault("extra", {})["year_suffix"] = suf
                    changed.append({"key": e.get("key"), "eid": e.get("eid"), "suffix": suf})
        else:
            for e in items:
                if e.get("extra", {}).get("year_suffix"):
                    e["extra"].pop("year_suffix", None)
                    changed.append({"key": e.get("key"), "eid": e.get("eid"), "suffix": ""})
    return changed


# ---------------------------------------------------------------- writers
def _bib_escape(v: str) -> str:
    v = str(v)
    v = re.sub(r"(?<!\\)([&%#_$])", r"\\\1", v)
    return v


def to_bibtex(entries: list) -> str:
    out = []
    for e in entries:
        t = bibparse.TYPE_TO_BIB.get(e.get("type", "other"), "misc")
        if e.get("type") == "thesis" and re.search(r"master|硕士", e.get("extra", {}).get("degree", ""), re.I):
            t = "mastersthesis"
        f = []

        def add(name, val):
            if val:
                f.append(f"  {name} = {{{_bib_escape(val) if name not in ('url', 'doi') else val}}}")

        aus = list(e.get("authors") or [])
        if aus and model.et_al(e) and aus[-1].lower() != "others":
            aus.append("others")
        add("author", " and ".join(aus))
        add("editor", " and ".join(e.get("editors") or []))
        add("title", e.get("title"))
        if e.get("type") in ("chapter", "conference"):
            add("booktitle", e.get("container"))
        elif e.get("type") in ("article", "newspaper", "preprint"):
            add("journal", e.get("container"))
        elif e.get("container"):
            add("howpublished", e.get("container"))
        add("year", e.get("year"))
        add("volume", e.get("volume"))
        add("number", e.get("issue") if e.get("type") not in ("report", "patent", "standard") else e.get("number_id"))
        add("pages", (e.get("pages") or "").replace("-", "--") if re.fullmatch(r"\w+-\w+", e.get("pages") or "") else e.get("pages"))
        add("eid", e.get("article_number"))
        add("publisher", e.get("publisher"))
        add("school" if e.get("type") == "thesis" else "institution" if e.get("type") == "report" else "school", e.get("school"))
        add("address", e.get("place"))
        add("edition", e.get("edition"))
        add("isbn", e.get("isbn"))
        add("issn", e.get("issn"))
        add("doi", e.get("doi"))
        add("url", e.get("url"))
        add("eprint", e.get("arxiv"))
        add("language", e.get("language"))
        add("note", e.get("note"))
        add("urldate", e.get("accessed"))
        add("citation_number", e.get("citation_number"))
        add("title_alt", e.get("title_alt"))
        add("keywords", e.get("keywords"))
        add("abstract", e.get("abstract"))
        out.append(f"@{t}{{{e.get('key') or 'ref'},\n" + ",\n".join(f) + "\n}")
    return "\n\n".join(out) + "\n"


def to_ris(entries: list) -> str:
    out = []
    for e in entries:
        lines = [f"TY  - {bibparse.TYPE_TO_RIS.get(e.get('type', 'other'), 'GEN')}"]

        def add(tag, val):
            if val:
                lines.append(f"{tag}  - {val}")

        add("ID", e.get("key"))
        for a in e.get("authors") or []:
            add("AU", a)
        for a in e.get("editors") or []:
            add("ED", a)
        add("TI", e.get("title"))
        add("TT", e.get("title_alt"))
        add("T2", e.get("container"))
        add("PY", e.get("year"))
        add("DA", e.get("date"))
        add("VL", e.get("volume"))
        add("IS", e.get("issue"))
        pg = e.get("pages") or ""
        if "-" in pg:
            sp, ep = pg.split("-", 1)
            add("SP", sp)
            add("EP", ep)
        else:
            add("SP", pg or e.get("article_number"))
        add("PB", e.get("publisher") or e.get("school"))
        add("CY", e.get("place"))
        add("SN", e.get("isbn") or e.get("issn"))
        add("DO", e.get("doi"))
        add("UR", e.get("url"))
        add("LA", e.get("language"))
        add("M1", e.get("number_id"))
        add("N1", e.get("note"))
        add("C1", e.get("citation_number"))
        for kw in [x.strip() for x in re.split(r"[;；,，]", e.get("keywords") or "") if x.strip()]:
            add("KW", kw)
        add("AB", e.get("abstract"))
        lines.append("ER  - ")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def to_csl_json(entries: list) -> str:
    items = []
    for e in entries:
        def names(lst):
            res = []
            for n in lst or []:
                p = tn.parse_name(n)
                res.append({"literal": p["family"]} if p["cjk"] else {"family": p["family"], "given": p["given"]})
            return res

        it = {"id": e.get("key"), "type": bibparse.TYPE_TO_CSL.get(e.get("type", "other"), "document"),
              "title": e.get("title"), "author": names(e.get("authors")), "editor": names(e.get("editors")),
              "container-title": e.get("container"), "volume": e.get("volume"), "issue": e.get("issue"),
              "page": e.get("pages"), "article-number": e.get("article_number"), "DOI": e.get("doi"),
              "URL": e.get("url"), "publisher": e.get("publisher") or e.get("school"),
              "publisher-place": e.get("place"), "ISBN": e.get("isbn"), "ISSN": e.get("issn"),
              "language": e.get("language"), "citation-number": e.get("citation_number"), "note": e.get("note"),
              "abstract": e.get("abstract"), "keyword": e.get("keywords")}
        if e.get("year") and str(e["year"]).isdigit():
            it["issued"] = {"date-parts": [[int(e["year"])]]}
        items.append({k: v for k, v in it.items() if v not in (None, "", [], {})})
    return json.dumps(items, ensure_ascii=False, indent=2) + "\n"


def to_enw(entries: list) -> str:
    rev = {"article": "Journal Article", "book": "Book", "chapter": "Book Section", "conference": "Conference Proceedings",
           "thesis": "Thesis", "report": "Report", "patent": "Patent", "standard": "Standard", "webpage": "Web Page",
           "dataset": "Dataset", "software": "Computer Program", "newspaper": "Newspaper Article",
           "preprint": "Electronic Article", "proceedings": "Conference Proceedings", "other": "Generic"}
    out = []
    for e in entries:
        lines = [f"%0 {rev.get(e.get('type', 'other'), 'Generic')}"]
        for a in e.get("authors") or []:
            lines.append(f"%A {a}")
        for tag, k in (("T", "title"), ("J", "container"), ("D", "year"), ("V", "volume"), ("N", "issue"),
                       ("P", "pages"), ("I", "publisher"), ("C", "place"), ("R", "doi"), ("U", "url"),
                       ("@", "isbn"), ("G", "language"), ("F", "key"), ("K", "keywords"), ("X", "abstract")):
            if e.get(k):
                lines.append(f"%{tag} {e[k]}")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


WRITERS = {"bibtex": to_bibtex, "bib": to_bibtex, "ris": to_ris, "json": to_csl_json, "csl-json": to_csl_json,
           "enw": to_enw, "endnote": to_enw}
