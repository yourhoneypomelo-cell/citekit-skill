"""Linking, audit, plan-driven edits, first-appearance renumbering and reference-list rendering.

Vocabulary
  entry       canonical bibliographic record (model.py) with an internal id 'eid'
  occurrence  one citation marker in the manuscript, resolved to a list of eids
  system      numeric | authoryear | latex | pandoc | footnote | none
"""
from __future__ import annotations

import re

from . import bibparse, dedupe as dd, manuscript as M, model, styles
from . import textnorm as tn

CLAIM_CUES_EN = re.compile(
    r"\b(?:has|have)\s+been\s+(?:shown|reported|demonstrated|proposed|widely|extensively)|\bstudies\b|\bprevious(?:ly)?\b|"
    r"\breported\b|\bit is (?:well )?known\b|\bwidely (?:used|adopted|applied|accepted)\b|\bcommonly\b|\brecent(?:ly)?\b|"
    r"\bliterature\b|\bresearchers\b|\bprior work\b|\baccording to\b|\bestimated\b|\bsurvey\b|\bmeta-analys|"
    r"\bstate[- ]of[- ]the[- ]art\b|\bhas attracted\b|\bincreasing(?:ly)? attention\b|\bbenchmark", re.I)
CLAIM_CUES_ZH = re.compile(r"研究表明|研究发现|已有研究|有研究|据报道|文献|学者|已被证明|被广泛|广泛应用|普遍认为|近年来|目前|"
                           r"报道|统计|据估计|据统计|前人|此前|已有|相关研究|大量研究|证实|综述|"
                           r"可以|能够|可[以能]?[降低提高增强改善抑制减少促进]|有望|有效|显著|明显|必需|必要|关键|主要因素|决定了?|依赖于|取决于")
OWN_RESULT = re.compile(r"\b(?:we|our|this (?:study|work|paper)|here(?:in)?|in this work)\b|本文|本研究|我们|笔者|本工作|本课题|本实验", re.I)
QUANT = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|°C|℃|K\b|MPa|GPa|kPa|nm|μm|um|mm|cm|kg|mg|g/|mol|eV|kJ|J/|W\b|wt|倍|万|亿)")


# ---------------------------------------------------------------- corpus
class Corpus:
    def __init__(self, entries: list, origin: str):
        self.entries = entries
        self.origin = origin
        for i, e in enumerate(entries, 1):
            e["eid"] = e.get("eid") or f"E{i:03d}"
        self.by_eid = {e["eid"]: e for e in entries}

    def by_key(self):
        return {e.get("key"): e for e in self.entries if e.get("key")}

    def by_number(self):
        out = {}
        for e in self.entries:
            n = str(e.get("citation_number") or "")
            if n.isdigit():
                out.setdefault(int(n), e)
            for mn in e.get("extra", {}).get("merged_numbers") or []:
                ms = str(mn)
                if ms.isdigit():
                    out.setdefault(int(ms), e)
        return out


def match_entry(target: dict, pool: list, used: set = None) -> tuple:
    """Find the pool entry that is the same work as target. Returns (entry|None, reason, score)."""
    used = used or set()
    d = target.get("doi")
    if d:
        for e in pool:
            if e.get("doi") == d and e["eid"] not in used:
                return e, "same DOI", 1.0
    best, best_s, best_r = None, 0.0, ""
    for e in pool:
        if e["eid"] in used:
            continue
        s = tn.title_similarity(target.get("title", ""), e.get("title", ""))
        s_alt = max(tn.title_similarity(target.get("title", ""), e.get("title_alt", "")),
                    tn.title_similarity(target.get("title_alt", ""), e.get("title", "")))
        s = max(s, s_alt)
        same_a = model.first_author_key(target) and model.first_author_key(target) == model.first_author_key(e)
        same_y = target.get("year") and target.get("year") == e.get("year")
        score = s + (0.05 if same_a else 0) + (0.03 if same_y else 0)
        if score > best_s:
            best, best_s = e, score
            best_r = f"title similarity {s:.2f}" + (", same first author" if same_a else "") + (", same year" if same_y else "")
    if best is not None and (best_s >= 0.92 or (best_s >= 0.75 and model.first_author_key(target) == model.first_author_key(best))):
        return best, best_r, round(min(best_s, 1.0), 3)
    raw = target.get("raw", "")
    if raw:
        for e in pool:
            if e["eid"] in used or not e.get("title"):
                continue
            if tn.norm_title(e["title"]) and tn.norm_title(e["title"]) in tn.norm_title(raw):
                return e, "library title found in reference string", 0.9
    return None, "", round(best_s, 3)


def diff_metadata(printed: dict, record: dict) -> list:
    out = []
    for f in ("title", "year", "volume", "issue", "pages", "container", "doi"):
        a, b = (printed.get(f) or "").strip(), (record.get(f) or "").strip()
        if not a or not b:
            continue
        if f == "title" and (tn.title_similarity(a, b) >= 0.95 or tn.has_cjk(a) != tn.has_cjk(b)):
            continue
        if f == "container" and (tn.title_similarity(a, b) >= 0.8 or tn.norm_title(a) in tn.norm_title(b)
                                 or tn.norm_title(b) in tn.norm_title(a) or tn.has_cjk(a) != tn.has_cjk(b)):
            continue
        if f == "pages" and tn.clean_pages(a).split("-")[0] == tn.clean_pages(b).split("-")[0]:
            continue
        if a.lower() != b.lower():
            out.append({"field": f, "printed": a, "library": b})
    fa, fb = model.first_author_key(printed), model.first_author_key(record)
    if fa and fb and fa != fb:
        cjk_diff = tn.has_cjk((printed.get("authors") or [""])[0]) != tn.has_cjk((record.get("authors") or [""])[0])
        if cjk_diff:
            from . import dedupe as _dd
            zh_e, en_e = (printed, record) if tn.has_cjk((printed.get("authors") or [""])[0]) else (record, printed)
            if not _dd.cross_script_surname(zh_e, en_e):
                out.append({"field": "first_author", "printed": (printed.get("authors") or [""])[0],
                            "library": (record.get("authors") or [""])[0]})
        elif not ((" |" in fa) != (" |" in fb)) and not (("|" in fa) != ("|" in fb)):
            out.append({"field": "first_author", "printed": (printed.get("authors") or [""])[0],
                        "library": (record.get("authors") or [""])[0]})
    return out


def build_corpus(ms: M.Manuscript, library: list, issues: list) -> tuple:
    """Return (corpus, list_info). The embedded list is what the manuscript prints; the library enriches it."""
    list_entries = []
    info = {"embedded_list": False, "list_label": "[{n}] ", "list_matches": [], "library_only": []}
    if ms.ref_range and ms.fmt != "tex":
        txt = ms.ref_list_text()
        list_entries, li_issues = bibparse.parse_reference_list(txt, "manuscript:reference_list")[:2]
        issues.extend(li_issues)
        info["embedded_list"] = bool(list_entries)
        first = next((b.text for b in ms.blocks[ms.ref_range[0]:ms.ref_range[1] + 1] if b.kind == "reference" and b.text.strip()), "")
        lm = re.match(r"^\s*([-*+]\s+)?(\[\^\d+\]:|\[\d+\]|［\d+］|\d+[.．、)]|【\d+】)(\s*)", first)
        if lm:
            lab = lm.group(2)
            info["list_label"] = (lm.group(1) or "") + re.sub(r"\d+", "{n}", lab) + (lm.group(3) or " ")
    elif ms.fmt == "tex":
        items = ms.bibitems()
        for i, (k, t) in enumerate(items, 1):
            e = bibparse.parse_reference_string(re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", r"\1", t))
            e["key"], e["citation_number"] = k, str(i)
            e["source"] = {"file": "manuscript:thebibliography", "format": "bibitem", "index": i}
            e["raw"] = t
            list_entries.append(e)
        info["embedded_list"] = bool(items)
        info["list_label"] = ("\\bibitem{" + "{key}" + "} ") if items else "[{n}] "
    elif not ms.ref_range and ms.fmt in ("md", "txt"):
        fn_blocks = []
        for b in ms.blocks:
            if b.kind == "footnote":
                m_fn = re.match(r"^\s*\[\^([^\]]+)\]:\s*(.+)$", b.text.strip(), re.S)
                if m_fn:
                    fn_blocks.append((b, m_fn.group(1).strip(), re.sub(r"\s+", " ", m_fn.group(2)).strip()))
        if fn_blocks:
            parsed_fn = []
            for idx, (b, fk, body_s) in enumerate(fn_blocks, 1):
                e = bibparse.parse_reference_string(body_s)
                if fk.isdigit():
                    e["citation_number"] = fk
                    e["key"] = f"ref{fk}"
                else:
                    e["citation_number"] = str(idx)
                    e["key"] = fk
                e["source"] = {"file": "manuscript:footnotes", "format": "md_footnote", "index": idx}
                e["raw"] = body_s
                parsed_fn.append((b, e))
            if any(e.get("year") or e.get("doi") or e.get("parse_confidence", 0) >= 0.6 for _, e in parsed_fn) or (library and parsed_fn):
                list_entries = [e for _, e in parsed_fn]
                ms.footnote_def_blocks = [b.index for b, _ in parsed_fn]
                info["embedded_list"] = True
                info["footnote_defs"] = True
                info["list_label"] = "[^{n}]: "
    lib = [model.copy_entry(e) for e in library]
    model.ensure_keys(lib)
    for i, e in enumerate(lib, 1):
        e["eid"] = f"L{i:03d}"
    if list_entries:
        used = set()
        merged = []
        for i, le in enumerate(list_entries, 1):
            le["eid"] = f"E{i:03d}"
            m, why, score = match_entry(le, lib, used)
            if m:
                used.add(m["eid"])
                rec = model.copy_entry(m)
                rec.pop("uncited_library_record", None)
                rec["eid"], rec["citation_number"] = le["eid"], le.get("citation_number")
                filled = []
                for f in ("place", "publisher", "pages", "volume", "issue", "doi", "container", "school", "edition", "url",
                          "accessed", "number_id", "editors"):
                    if le.get(f) and not rec.get(f):
                        rec[f] = le[f]
                        filled.append(f)
                if le.get("extra", {}).get("online"):
                    rec.setdefault("extra", {})["online"] = True
                if model.et_al(le) and len(rec.get("authors") or []) <= len(le.get("authors") or []):
                    rec.setdefault("extra", {})["et_al"] = True
                if le.get("extra", {}).get("year_suffix") and not rec.get("extra", {}).get("year_suffix"):
                    rec.setdefault("extra", {})["year_suffix"] = le["extra"]["year_suffix"]
                if filled:
                    rec.setdefault("extra", {})["filled_from_printed_list"] = filled
                rec["printed"] = {k: le.get(k) for k in ("raw", "title", "authors", "year", "container", "volume",
                                                          "issue", "pages", "doi")}
                rec["printed_key"] = le.get("key")
                rec["library_key"] = m.get("key") or m["eid"]
                rec["key"] = m.get("key") or le.get("key")
                rec["metadata_diff"] = diff_metadata(le, m)
                info["list_matches"].append({"list_number": le.get("citation_number"), "library_key": m.get("key"),
                                             "reason": why, "score": score, "diff": rec["metadata_diff"]})
                merged.append(rec)
            else:
                le["library_key"] = None
                info["list_matches"].append({"list_number": le.get("citation_number"), "library_key": None,
                                             "reason": "no library record matched", "score": score})
                merged.append(le)
        extra = [e for e in lib if e["eid"] not in used]
        for j, e in enumerate(extra, len(merged) + 1):
            e["eid"] = f"E{j:03d}"
            e["citation_number"] = ""
            e["uncited_library_record"] = True
            info["library_only"].append(e.get("key"))
            merged.append(e)
        corpus = Corpus(merged, "embedded_list+library" if lib else "embedded_list")
    else:
        for i, e in enumerate(lib, 1):
            e["eid"] = f"E{i:03d}"
        corpus = Corpus(lib, "library")
    model.ensure_keys(corpus.entries)
    return corpus, info


def _author_match(item_author: str, e: dict, strict: bool = False) -> bool:
    names = e.get("authors") or []
    if not names:
        return False
    has_etal = bool(re.search(r"(?:et\s+al\.?|等人?)\s*$", item_author, re.I))
    a = re.sub(r"\s*(?:et\s+al\.?|等人?)\s*$", "", item_author, flags=re.I).strip()
    parts = [p.strip() for p in re.split(r"\s*(?:&|and|和|与|、)\s*", a) if p.strip()]
    if not parts:
        return False
    first = parts[0]
    fam = tn.parse_name(names[0])["family"]
    if tn.has_cjk(first):
        first_ok = fam.startswith(first) or first.startswith(fam) or (tn.has_cjk(fam) and fam[:1] == first[:1] and len(first) == 1)
    else:
        first_ok = tn.surname_key(first) == tn.surname_key(fam) or tn.surname_key(first) == tn.surname_key(names[0])
    if not first_ok:
        return False
    if not strict:
        return True
    if has_etal:
        return len(names) >= 3 or model.et_al(e)
    if len(parts) >= 2:
        if len(names) < 2:
            return False
        sec = parts[1]
        fam2 = tn.parse_name(names[1])["family"]
        if tn.has_cjk(sec):
            return fam2.startswith(sec) or sec.startswith(fam2)
        return tn.surname_key(sec) == tn.surname_key(fam2) or tn.surname_key(sec) == tn.surname_key(names[1])
    return len(names) == 1 and not model.et_al(e)


def link(ms: M.Manuscript, corpus: Corpus, cites: list) -> dict:
    """Resolve each citation to eids. Returns stats and sets c['eids'], c['unresolved']."""
    by_num = corpus.by_number()
    by_key = corpus.by_key()
    alt_keys = {}
    for e in corpus.entries:
        for k in (e.get("printed_key"), e.get("library_key"), e.get("extra", {}).get("original_key"),
                  *(e.get("extra", {}).get("merged_from") or [])):
            if k:
                alt_keys.setdefault(k, e)
    numbered_by_order = False
    if not by_num and any(c["style"] == "numeric" or (c["style"] == "footnote_ref" and any(k.isdigit() for k in c.get("keys", []))) for c in cites):
        by_num = {i: e for i, e in enumerate(corpus.entries, 1)}
        numbered_by_order = True
    systems = {}
    for c in cites:
        c["eids"], c["unresolved"] = [], []
        st = c["style"]
        systems[st] = systems.get(st, 0) + 1
        if st == "numeric":
            for n in c["numbers"]:
                e = by_num.get(n)
                (c["eids"].append(e["eid"]) if e else c["unresolved"].append(str(n)))
        elif st in ("latex", "pandoc"):
            for k in c["keys"]:
                e = by_key.get(k) or alt_keys.get(k)
                (c["eids"].append(e["eid"]) if e else c["unresolved"].append(k))
        elif st == "footnote_ref":
            for k in c["keys"]:
                e = (by_num.get(int(k)) if k.isdigit() else None) or by_key.get(k) or by_key.get(f"ref{k}") or alt_keys.get(k)
                (c["eids"].append(e["eid"]) if e else c["unresolved"].append(k))
        elif st == "authoryear":
            for it in c["items"]:
                y = it["year"]
                ym = re.match(r"(\d{4})([a-z]?)", y)
                suf = ym.group(2) if ym else ""
                strict_cands, loose_cands = [], []
                for e in corpus.entries:
                    if not ym:
                        if y == "n.d." and not e.get("year") and _author_match(it["author"], e, strict=False):
                            loose_cands.append(e)
                            if _author_match(it["author"], e, strict=True):
                                strict_cands.append(e)
                        continue
                    if e.get("year") == ym.group(1) and _author_match(it["author"], e, strict=False):
                        loose_cands.append(e)
                        if _author_match(it["author"], e, strict=True):
                            strict_cands.append(e)
                cands = strict_cands if strict_cands else loose_cands
                if suf:
                    suf_exact = [e for e in cands if e.get("extra", {}).get("year_suffix") == suf]
                    if suf_exact:
                        cands = suf_exact
                printed = [e for e in cands if not e.get("uncited_library_record")]
                if printed and len(printed) < len(cands) and not (
                    suf and all(e.get("extra", {}).get("year_suffix") and e.get("extra", {}).get("year_suffix") != suf for e in printed)
                ):
                    cands = printed
                if len(cands) == 1:
                    e0 = cands[0]
                    e0_suf = e0.get("extra", {}).get("year_suffix", "")
                    if suf and e0_suf and e0_suf != suf:
                        c["unresolved"].append(f"{it['author']} {y}")
                    else:
                        c["eids"].append(e0["eid"])
                elif len(cands) > 1:
                    pick = [e for e in cands if e.get("extra", {}).get("year_suffix") == suf] if suf else []
                    if suf and not pick and not any(e.get("extra", {}).get("year_suffix") for e in cands):
                        ordered = sorted(cands, key=lambda e: e.get("title", "").lower())
                        idx = ord(suf) - 97
                        if 0 <= idx < len(ordered):
                            pick = [ordered[idx]]
                            c.setdefault("suffix_inferred", []).append(
                                {"label": f"{it['author']} {y}", "key": ordered[idx].get("key"),
                                 "basis": "APA rule: suffixes follow title order among same-author same-year works"})
                    if len(pick) == 1:
                        c["eids"].append(pick[0]["eid"])
                    else:
                        c["unresolved"].append(f"{it['author']} {y} (ambiguous: {len(cands)} entries)")
                        c.setdefault("ambiguous_candidates", []).append([e["eid"] for e in cands])
                else:
                    c["unresolved"].append(f"{it['author']} {y}")
    has_fn_defs = bool(getattr(ms, "footnote_def_blocks", None)) or bool(
        ms.ref_range and re.search(r"^\s*\[\^[^\]]+\]:", ms.ref_list_text(), re.M)
    )
    fn_cnt = systems.get("footnote_ref", 0)
    other_systems = {s: n for s, n in systems.items() if s != "footnote_ref"}
    other_cnt = sum(other_systems.values())
    if has_fn_defs and fn_cnt > 0 and (other_cnt == 0 or fn_cnt >= other_cnt):
        main_system = "footnote"
    elif other_systems:
        main = max(other_systems, key=lambda s: other_systems[s])
        main_system = main if main in ("latex", "pandoc", "numeric", "authoryear") else "none"
    else:
        main_system = "footnote" if fn_cnt else "none"
    if main_system != "footnote" and fn_cnt:
        # Explanatory Markdown [^note] / [^1] in a numeric/author-year manuscript are not bibliographic citations
        kept_cites = []
        removed_fn = 0
        for c in cites:
            if c["style"] == "footnote_ref" and (not has_fn_defs or not c.get("eids")):
                removed_fn += 1
                continue
            kept_cites.append(c)
        if removed_fn:
            cites[:] = kept_cites
            for ci, c in enumerate(cites, 1):
                c["id"] = f"C{ci:03d}"
            rem = systems.get("footnote_ref", 0) - removed_fn
            if rem > 0:
                systems["footnote_ref"] = rem
            else:
                systems.pop("footnote_ref", None)
    return {"systems": systems, "main_system": main_system, "numbered_by_order": numbered_by_order}


# ---------------------------------------------------------------- audit
COMPARE_CUE = re.compile(r"与(?:文献|已有|以往|此前|前人|其他)[^，。]{0,12}(?:相比|比较|对比|一致|不同)|(?:compared|in contrast|consistent) (?:with|to) "
                         r"(?:previous|prior|earlier|reported|the literature|other)|than (?:previously )?reported|高于文献|低于文献|优于文献", re.I)


def needs_citation(sentence: str) -> dict:
    s = sentence.strip()
    if len(s) < 12 or s.endswith(("?", "？")):
        return {}
    reasons = []
    if COMPARE_CUE.search(s):
        return {"reasons": ["comparison with literature"]}
    if CLAIM_CUES_EN.search(s) or CLAIM_CUES_ZH.search(s):
        reasons.append("literature cue")
    if QUANT.search(s):
        reasons.append("quantitative claim")
    if OWN_RESULT.search(s):
        return {"own_result": True, "reasons": reasons} if reasons else {}
    return {"reasons": reasons} if reasons else {}


def _appear_key(ms: M.Manuscript, c: dict) -> tuple:
    b = ms.blocks[c["block"]] if 0 <= c["block"] < len(ms.blocks) else None
    ap = b.meta.get("anchor_pos") if b else None
    if ap is not None:
        return (ap[0], ap[1], c["block"], c["start"])
    return (c["block"], c["start"], c["block"], c["start"])


def audit(ms: M.Manuscript, corpus: Corpus, cites: list, linkinfo: dict, phase: str = "before", sources: dict = None) -> dict:
    findings = []

    def add(code, severity, detail, **kw):
        findings.append({"code": code, "severity": severity, "detail": detail, **kw})

    ordered_cites = sorted(cites, key=lambda c: _appear_key(ms, c))
    cited_order, seen = [], set()
    for c in ordered_cites:
        for eid in c.get("eids", []):
            if eid not in seen:
                seen.add(eid)
                cited_order.append(eid)
        if c.get("unresolved"):
            add("dangling_citation", "error", f"citation {c['raw']} has no matching entry: {', '.join(c['unresolved'])}",
                citation=c["id"], block=c["block"], sentence=c.get("sentence", "")[:160])
        if len(c.get("eids", [])) != len(set(c.get("eids", []))):
            add("duplicate_within_marker", "warning", f"{c['raw']} cites the same entry twice", citation=c["id"])
        if c["style"] == "numeric" and len(c.get("numbers", [])) >= 6:
            add("bulk_citation", "warning", f"{c['raw']} bundles {len(c['numbers'])} references; check each supports the claim",
                citation=c["id"])
        if c.get("at_paragraph_end") and c["style"] in ("numeric", "authoryear", "latex", "pandoc"):
            blk_cites = [x for x in cites if x["block"] == c["block"]]
            if len(blk_cites) == 1 and c.get("paragraph_sentences", 0) >= 3:
                add("paragraph_end_only", "warning",
                    "only citation of a multi-sentence paragraph sits at its end; check which sentence it supports",
                    citation=c["id"], block=c["block"])
        if OWN_RESULT.search(c.get("sentence", "")) and not CLAIM_CUES_EN.search(c.get("sentence", "")) and \
                not CLAIM_CUES_ZH.search(c.get("sentence", "")) and not re.search(r"\b(?:following|using|as in|similar to|consistent with|agree|compar)|参照|采用|按照|根据|一致|相比|类似", c.get("sentence", ""), re.I):
            add("citation_on_own_result", "info", "citation attached to a sentence that states this work's own result",
                citation=c["id"], sentence=c.get("sentence", "")[:160])
        if c["kind"] == "caption":
            add("citation_in_caption", "info", f"{c['raw']} appears in a figure/table caption", citation=c["id"])
    if linkinfo["main_system"] == "footnote":
        fn_keys = [k for c in cites if c["style"] == "footnote_ref" for k in c.get("keys", []) if k.isdigit()]
        if fn_keys:
            fn_seen = []
            for k in fn_keys:
                n = int(k)
                if n not in fn_seen:
                    fn_seen.append(n)
            expected = list(range(1, len(fn_seen) + 1))
            if fn_seen != expected:
                first_bad = next((i for i, (a, b) in enumerate(zip(fn_seen, expected)) if a != b), None)
                add("not_first_appearance_order", "error",
                    f"footnote numbers do not follow first appearance; first mismatch at position {first_bad + 1 if first_bad is not None else '?'} "
                    f"(saw {fn_seen[first_bad] if first_bad is not None else '?'})", sequence=fn_seen[:60])
    if linkinfo["main_system"] == "numeric":
        numbers_seen = []
        for c in ordered_cites:
            if c["style"] == "numeric":
                for n in c["numbers"]:
                    if n not in numbers_seen:
                        numbers_seen.append(n)
        expected = list(range(1, len(numbers_seen) + 1))
        if numbers_seen and numbers_seen != expected:
            first_bad = next((i for i, (a, b) in enumerate(zip(numbers_seen, expected)) if a != b), None)
            add("not_first_appearance_order", "error",
                f"numbers do not follow first appearance; first mismatch at position {first_bad + 1 if first_bad is not None else '?'} "
                f"(saw {numbers_seen[first_bad] if first_bad is not None else '?'})", sequence=numbers_seen[:60])
        list_nums = sorted(int(e["citation_number"]) for e in corpus.entries if str(e.get("citation_number") or "").isdigit())
        if list_nums:
            gaps = sorted(set(range(1, max(list_nums) + 1)) - set(list_nums))
            dups = sorted({n for n in list_nums if list_nums.count(n) > 1})
            if gaps:
                add("list_number_gap", "error", f"reference list skips numbers {gaps[:20]}")
            if dups:
                add("list_number_duplicate", "error", f"reference list repeats numbers {dups[:20]}")
        variants = {}
        for c in cites:
            if c["style"] == "numeric" and c.get("variant") != "textual":
                variants[c["variant"]] = variants.get(c["variant"], 0) + 1
        if len(variants) > 1:
            add("mixed_marker_styles", "warning", f"numeric markers use several forms: {variants}")
    other = [s for s in linkinfo["systems"] if s in ("numeric", "authoryear") and s != linkinfo["main_system"]]
    if linkinfo["main_system"] in ("numeric", "authoryear") and other:
        add("mixed_citation_systems", "warning", f"manuscript mixes {linkinfo['main_system']} with {other}")
    for e in corpus.entries:
        if e["eid"] not in seen:
            add("uncited_entry", "warning" if not e.get("uncited_library_record") else "info",
                f"entry not cited in text: {model.summary(e)}", key=e.get("key"), eid=e["eid"],
                library_only=bool(e.get("uncited_library_record")))
        mf = model.missing_fields(e)
        if mf["required"]:
            add("missing_required_fields", "warning", f"{e.get('key')}: missing {', '.join(mf['required'])}",
                key=e.get("key"), fields=mf["required"])
        if mf["recommended"]:
            add("missing_recommended_fields", "info", f"{e.get('key')}: missing {', '.join(mf['recommended'])}",
                key=e.get("key"), fields=mf["recommended"])
        if e.get("extra", {}).get("doi_unparsed"):
            add("invalid_doi", "error", f"{e.get('key')}: DOI not parseable: {e['extra']['doi_unparsed']}", key=e.get("key"))
        if e.get("isbn") and not tn.isbn_valid(e["isbn"]):
            add("invalid_isbn", "warning", f"{e.get('key')}: ISBN checksum fails: {e['isbn']}", key=e.get("key"))
        if e.get("issn") and not tn.issn_valid(e["issn"]):
            add("invalid_issn", "warning", f"{e.get('key')}: ISSN checksum fails: {e['issn']}", key=e.get("key"))
        y = e.get("year")
        if y and str(y).isdigit() and (int(y) > 2027 or int(y) < 1600):
            add("implausible_year", "warning", f"{e.get('key')}: year {y}", key=e.get("key"))
        for d in e.get("metadata_diff") or []:
            if d["field"] == "first_author" and tn.surname_key(d["printed"]) == tn.surname_key(d["library"]):
                continue
            add("printed_vs_library_mismatch", "warning",
                f"[{e.get('citation_number')}] {model.summary(e, 60)}: {d['field']} printed '{d['printed']}' "
                f"vs library '{d['library']}'", key=e.get("key"), field=d["field"], printed=d["printed"], library=d["library"])
        if e.get("citation_number") and not e.get("library_key") and corpus.origin == "embedded_list+library":
            add("not_in_library", "warning",
                f"[{e.get('citation_number')}] {model.summary(e, 70)}: no matching record in the reference library; "
                f"authenticity unverified" + (f" (DOI {e['doi']})" if e.get("doi") else ""), key=e.get("key"))
        if e.get("parse_confidence") is not None and e.get("parse_confidence") < 0.6 and not e.get("library_key"):
            add("low_confidence_reference", "warning", f"reference parsed with low confidence: {e.get('raw', '')[:100]}",
                key=e.get("key"))
    dres = dd.dedupe([model.copy_entry(e) for e in corpus.entries])
    for g in dres["groups"]:
        add("duplicate_entries", "error" if phase == "before" else "error",
            f"same work listed {len(g['members'])} times: {', '.join(m['key'] for m in g['members'])} "
            f"({'; '.join(p['rule'] for p in g['pairs'])})", keys=[m["key"] for m in g["members"]])
    for a in dres["ambiguous"]:
        add("possible_duplicate", "warning", f"{a['a']} vs {a['b']}: {a['rule']} ({'; '.join(a['evidence'])})",
            keys=[a["a"], a["b"]])
    for b in ms.body_blocks():
        for m in re.finditer(
                r"\[[^\[\]]*\?\d+[^\[\]]*\]|［[^［］]*\?\d+[^［］]*］|<sup>[^<]*\?\d+[^<]*</sup>|"
                r"\^\[?[^^\s]*\?\d+[^^\s]*\]?\^|(?<![A-Za-z0-9])\?\d+|\?\?", b.text):
            add("dangling_citation", "error", f"unresolved marker {m.group(0)} left for human check", block=b.index)
    candidates = []
    cited_spans = {}
    for c in cites:
        cited_spans.setdefault((c["block"], c.get("sentence_index")), []).append(c["id"])
    for b in ms.body_blocks():
        if b.kind not in ("body", "caption", "table"):
            continue
        for si, (s, e) in enumerate(M.sentences(b.text)):
            nc = needs_citation(b.text[s:e])
            cited = (b.index, si) in cited_spans
            if cited and not nc:
                continue
            row = {"block": b.index, "sentence_index": si, "section": b.section,
                   "sentence": b.text[s:e].strip()[:300], "reasons": nc["reasons"] if nc else []}
            if cited:
                # a sentence with a source but a claim the cited works may not settle is also worth an agent look
                if not nc.get("own_result"):
                    row["already_cited"] = True
                    candidates.append(row)
                continue
            if nc and not nc.get("own_result"):
                cands = _maybe_candidates(b.text[s:e], corpus, sources=sources)
                if cands:
                    row["maybe_candidates"] = cands
                candidates.append(row)
    sev = {"error": 0, "warning": 0, "info": 0}
    for f in findings:
        sev[f["severity"]] += 1
    return {"phase": phase, "system": linkinfo["main_system"], "systems": linkinfo["systems"],
            "numbered_by_order_assumption": linkinfo.get("numbered_by_order", False),
            "counts": {"citations": len(cites), "citation_links": sum(len(c.get("eids", [])) for c in cites),
                       "entries": len(corpus.entries), "cited_entries": len(seen), **sev},
            "passed": sev["error"] == 0, "findings": findings, "uncited_claim_candidates": candidates}


def _maybe_candidates(sentence: str, corpus, sources: dict = None, limit: int = 3) -> list:
    """Library records whose title, abstract, fulltext PDF, or quantitative metrics overlap the sentence.
    Only a hint for the agent: never inserts anything by itself."""
    from . import verify as _ver
    toks = {t for t in tn.tokens(sentence) if len(t) > 3 and not re.fullmatch(r"(?:19|20)\d\d", t)} if not tn.has_cjk(sentence) else set()
    cjk = [w for w in re.findall(r"[一-鿿]{2,4}", sentence)]
    # Language-independent quantities (exclude bare 4-digit years to avoid matching pub dates)
    raw_q = _ver.claim_quantities(sentence, {})
    quants = [q for q in raw_q if not (re.fullmatch(r"(?:19|20)\d\d年?", q))]
    sources = sources or {}
    out = []
    for e in corpus.entries:
        title = (e.get("title") or "") + " " + (e.get("title_alt") or "") + " " + (e.get("keywords") or "")
        src_obj = sources.get(e.get("eid")) or {}
        body = ((src_obj.get("text") or "") + " " + (e.get("abstract") or "") + " " + (e.get("abstract_from_record") or "")).strip()
        # Strip references section of PDF when matching claim placement to avoid citing a secondary bibliography
        if body:
            body_clean = re.split(r"(?im)^\s*(?:#+\s*)?(?:\d+\.?\s*)?(?:references|bibliography|参考文献)\s*$", body[:40000], maxsplit=1)[0]
        else:
            body_clean = ""
        score = 0
        matched_q = []
        if toks:
            score += len(toks & set(tn.tokens(title))) * 2
            if body_clean:
                score += min(4, len(toks & set(tn.tokens(body_clean[:8000]))))
        if cjk:
            score += sum(2 for w in cjk if w in title)
            if body_clean:
                score += min(4, sum(1 for w in cjk if w in body_clean[:8000]))
        fam = tn.parse_name((e.get("authors") or [""])[0])["family"] if e.get("authors") else ""
        if fam and len(fam) >= 2 and fam.lower() in sentence.lower():
            score += 2
        if quants and body_clean:
            for q in quants:
                if _ver._quantity_in(q, [], body_clean):
                    matched_q.append(q)
                    score += 4
        if score >= 2:
            snippet = ""
            if body_clean:
                if matched_q:
                    for u in _ver._split_source_units(body_clean):
                        if any(_ver._quantity_in(q, [], u) for q in matched_q):
                            snippet = u[:180]
                            break
                if not snippet:
                    _, bp, _ = _ver.best_passage(sentence, body_clean, window=2, max_chars=180)
                    snippet = bp
            rec = {"key": e.get("key"), "title": (e.get("title") or "")[:80], "score": score}
            if matched_q:
                rec["matched_numbers"] = matched_q[:6]
            if snippet:
                rec["snippet"] = snippet
            out.append(rec)
    return sorted(out, key=lambda x: (-x["score"], str(x.get("key") or "")))[:limit]


def build_placement_guide(ms: M.Manuscript, corpus: Corpus, cites: list, sources: dict = None, audit_res: dict = None) -> tuple:
    """Build /app/work/placement_guide.txt: decomposes paragraph-end bundled citations and uncited claim candidates
    with fulltext/abstract/numeric candidate matches and OWN_RESULT warnings."""
    sources = sources or {}
    lines = [
        "# Claim-Level Placement & Bundle-Split Guide (hints only — verify before writing plan.json)",
        "# IMPORTANT: plan.json 'set_citation' REPLACES the marker's refs with ONLY the refs that STAY at that marker's sentence",
        "# (pass 'refs': [] to delete the bundled marker, or 'refs': [only_last_sentence_keys] — NEVER repeat all original bundled keys!),",
        "# then use 'insert' for earlier sentences. NEVER cite sentences marked OWN_RESULT unless task asks.",
        "",
    ]
    bundled_blocks = []
    seen_blk = set()
    for c in cites:
        if c.get("delete"):
            continue
        n_refs = len(c.get("eids") or [])
        if c.get("at_paragraph_end") and c.get("paragraph_sentences", 0) >= 2 and n_refs >= 3:
            blk_cites = [x for x in cites if x["block"] == c["block"] and not x.get("delete")]
            if len(blk_cites) == 1 and c["block"] not in seen_blk:
                seen_blk.add(c["block"])
                bundled_blocks.append((c, ms.blocks[c["block"]]))

    if bundled_blocks:
        lines.append("## BUNDLED PARAGRAPH-END CITATIONS (check sentence-by-sentence & split if needed)")
        for c, b in bundled_blocks:
            cited_keys = [corpus.by_eid[e].get("key") for e in c.get("eids", []) if e in corpus.by_eid]
            n_sents = max(0, len([1 for s0, e0 in M.sentences(b.text) if b.text[s0:e0].strip()]) - 1)
            lines.append(f"\n### Block {b.index} | Marker {c['id']} = {c['raw']} (sits at S{n_sents}) | Currently cites: {cited_keys}")
            lines.append(f"  # Split recipe: set_citation {{\"citation\": \"{c['id']}\", \"refs\": [<ONLY refs belonging to S{n_sents}, or [] to remove {c['id']}>]}} + insert for S0..S{max(0, n_sents - 1)}")
            for si, (s0, e0) in enumerate(M.sentences(b.text)):
                sent = b.text[s0:e0].strip()
                if not sent:
                    continue
                is_own = bool(OWN_RESULT.search(sent) and not COMPARE_CUE.search(sent))
                tag = " [OWN_RESULT — DO NOT CITE]" if is_own else ""
                lines.append(f"  S{si}{tag}: {sent[:200]}")
                if not is_own:
                    cands = _maybe_candidates(sent, corpus, sources=sources, limit=3)
                    for mc in cands:
                        qtxt = f" nums={mc['matched_numbers']}" if mc.get("matched_numbers") else ""
                        stxt = f" | {mc['snippet']}" if mc.get("snippet") else ""
                        lines.append(f"    -> candidate {mc['key']} (score={mc['score']}{qtxt}): {mc['title']}{stxt}")
        lines.append("")

    # Uncited claim candidates outside already-decomposed bundled paragraphs
    uncited_rows = []
    for r in (audit_res or {}).get("uncited_claim_candidates") or []:
        if r.get("already_cited") or r.get("block") in seen_blk:
            continue
        uncited_rows.append(r)
    if uncited_rows:
        lines.append("## UNCITED CLAIM CANDIDATES (verify whether each needs a citation from library)")
        for r in uncited_rows[:25]:
            lines.append(f"\n  Block {r['block']} S{r['sentence_index']} ({', '.join(r.get('reasons') or [])}): {r['sentence'][:200]}")
            cands = r.get("maybe_candidates") or _maybe_candidates(r.get("sentence", ""), corpus, sources=sources, limit=3)
            for mc in cands:
                qtxt = f" nums={mc['matched_numbers']}" if mc.get("matched_numbers") else ""
                stxt = f" | {mc['snippet']}" if mc.get("snippet") else ""
                lines.append(f"    -> candidate {mc['key']} (score={mc['score']}{qtxt}): {mc['title']}{stxt}")
        lines.append("")

    meta = {"bundled_paragraphs": len(bundled_blocks), "uncited_candidates": len(uncited_rows)}
    return ("\n".join(lines).strip() + "\n") if (bundled_blocks or uncited_rows) else "", meta


def rank_candidates(cands: list) -> list:
    """One row per sentence; quantitative and comparison claims first."""
    seen, out = set(), []
    for c in cands:
        k = re.sub(r"\s+", "", c.get("sentence", ""))[:120]
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    pri = lambda c: (0 if "comparison with literature" in c.get("reasons", []) else
                     1 if "quantitative claim" in c.get("reasons", []) else 2)
    return sorted(out, key=pri)


# ---------------------------------------------------------------- plan + rewrite
def _resolve_ref(ref, corpus: Corpus):
    if isinstance(ref, dict):
        ref = ref.get("key") or ref.get("doi") or ref.get("ref") or ref.get("number") or ref.get("title") or ""
    s = str(ref).strip()
    if s in corpus.by_eid:
        return corpus.by_eid[s]
    for e in corpus.entries:
        if s and (s == e.get("key") or s == e.get("printed_key") or s == e.get("library_key")
                  or s in (e.get("extra", {}).get("merged_from") or [])):
            return e
    low = s.lower()
    for e in corpus.entries:
        if s and low == str(e.get("key", "")).lower():
            return e
    d = tn.norm_doi(s)
    if d:
        for e in corpus.entries:
            if e.get("doi") == d:
                return e
    if s.lstrip("#[［").rstrip("]］").isdigit():
        n = int(s.lstrip("#[［").rstrip("]］"))
        for e in corpus.entries:
            if str(e.get("citation_number")) == str(n) or str(n) in [str(x) for x in (e.get("extra", {}).get("merged_numbers") or [])]:
                return e
        return None
    s_ay = s.strip("()（） ")
    m = re.match(r"^([^\d]+?)\s*[,，\s]*((?:1[5-9]|20)\d\d)([a-z]?)$", s_ay)
    if m:
        auth = m.group(1).strip(" ,，.()（）")
        if auth:
            cands = [e for e in corpus.entries if e.get("year") == m.group(2) and _author_match(auth, e)]
            if m.group(3):
                exact = [e for e in cands if e.get("extra", {}).get("year_suffix") == m.group(3)]
                cands = exact or [e for e in cands if e.get("extra", {}).get("year_suffix") in (m.group(3), None, "")] or cands
            if len(cands) == 1:
                return cands[0]
    if len(s) >= 8:
        ns = tn.norm_title(s)
        cands = [e for e in corpus.entries if ns and (ns in tn.norm_title(e.get("title", "")) or ns in tn.norm_title(e.get("title_alt", "")))]
        if len(cands) == 1:
            return cands[0]
    return None


def _suggest_keys(ref, corpus: Corpus, limit: int = 3) -> list:
    s = str(ref or "").strip().lower()
    if not corpus.entries:
        return []
    scored = []
    for e in corpus.entries:
        k = str(e.get("key") or "")
        blob = f"{k} {e.get('citation_number', '')} {(e.get('authors') or [''])[0]} {e.get('year', '')} {e.get('title', '')}".lower()
        sc = tn.title_similarity(s, k) if s else 0.0
        if s and s in blob:
            sc = max(sc, 0.9)
        scored.append((sc, k))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [k for _, k in scored[:limit] if k]


def _loose(t: str) -> tuple:
    """Map text to a punctuation/space/zero-width/markdown-insensitive form and keep exact original char indices (NFKC-safe)."""
    import unicodedata as _ud
    out, idx = [], []
    for i, orig_ch in enumerate(t or ""):
        norm = tn.to_halfwidth_punct(tn.nfkc(orig_ch))
        for ch in norm:
            if ch.isspace() or _ud.category(ch) == "Cf" or ch in ",.;:!?\"'()[]*_`，。；：！？、“”‘’（）":
                continue
            if ch in "—–−":
                ch = "-"
            out.append(ch.lower())
            idx.append(i)
    return "".join(out), idx


def _find_anchor(ms, anchor: str, block_hint=None):
    """Return (block, start, end, error). Exact match first, then punctuation-insensitive; ambiguity is an error."""
    anchor = (anchor or "").strip().rstrip("。.!！?？;；")
    if len(anchor) < 4:
        return None, -1, -1, "anchor too short (use 10-60 characters copied from the sentence)"
    pool = [b for b in ms.blocks if b.kind not in ("reference", "ref_heading", "code")
            and (block_hint is None or b.index == block_hint)]
    hits = [(b, m.start(), m.end()) for b in pool for m in re.finditer(re.escape(anchor), b.text)]
    if not hits:
        la, _ = _loose(anchor)
        for b in pool:
            lb, idx = _loose(b.text)
            k = lb.find(la) if la else -1
            while k >= 0:
                hits.append((b, idx[k], idx[k + len(la) - 1] + 1))
                k = lb.find(la, k + 1)
    if len(hits) > 1:
        blocks = sorted({h[0].index for h in hits})
        return None, -1, -1, f"anchor occurs {len(hits)} times (blocks {blocks}); use a longer anchor or add \"block\""
    if not hits:
        best, best_s = "", 0.0
        for b in pool:
            for s, e in M.sentences(b.text):
                sc = tn.title_similarity(anchor, b.text[s:e][:len(anchor) + 20])
                if sc > best_s:
                    best, best_s = f"block {b.index}: {b.text[s:e][:80]}", sc
        return None, -1, -1, "anchor text not found" + (f"; closest sentence: {best}" if best_s > 0.4 else "")
    b, s, e = hits[0]
    return b, s, e, ""


def _insert_position(text: str, pos_after: int, mode: str) -> int:
    """Return the index where a marker goes: at the clause end after pos_after, or before sentence punctuation."""
    spans = M.sentences(text)
    si = M.sentence_of(text, max(0, pos_after - 1), spans)
    s, e = spans[si] if spans else (0, len(text))
    if mode == "after_anchor":
        j = pos_after
        while j > s and text[j - 1] in ".!?。！？;；:：,，、":
            j -= 1
        while j > s and text[j - 1].isspace():
            j -= 1
        return j
    j = e
    while j > s and text[j - 1] in "\"”’)）":
        j -= 1
    while j > s and text[j - 1] in ".!?。！？;；:：,，":
        j -= 1
    while j > s and text[j - 1].isspace():
        j -= 1
    return j


HEAD_NUM = re.compile(r"^(\s*#{1,6}\s+|\s*\\(?:section|subsection|subsubsection)\*?\{)((?:\d+\.)*\d+)(\.?\s+)")
DOCX_HEAD_NUM = re.compile(r"^()((?:\d+\.)*\d+)(\.?\s+)")
_CHAP_HEAD_RE = re.compile(r"^(\s*(?:#{1,6}\s+|\\chapter\*?\{)?(?:第|Chapter\s+))(\d+)(章|\b)", re.I)


def renumber_headings(ms: M.Manuscript) -> list:
    """After a section move, give numbered headings consecutive numbers by level ('3 结果' before '2 实验' -> '2 结果', '3 实验',
    and '第3章' before '第2章' -> '第2章' with child '3.1' -> '2.1').
    Preserves top-level chapter prefixes when no numbered chapter heading precedes them."""
    changes, counters, inherited_levels = [], [], set()
    rx = DOCX_HEAD_NUM if ms.fmt == "docx" else HEAD_NUM
    for b in ms.blocks:
        if b.kind not in ("heading",):
            continue
        cm = _CHAP_HEAD_RE.match(b.text)
        if cm:
            if not counters:
                counters = [int(cm.group(2))]
            else:
                counters = [counters[0] + 1]
            inherited_levels = set()
            new = str(counters[0])
            if new != cm.group(2):
                changes.append({"before": b.text.split(chr(10))[0][:60], "old": cm.group(2), "new": new, "kind": "chapter"})
                s, e = cm.start(2), cm.end(2)
                b.text = b.text[:s] + new + b.text[e:]
                if ms.fmt == "docx" and ms.docx and 0 <= b.index < len(ms.docx.paragraphs):
                    from . import docx_io
                    docx_io._set_para_text_edits(ms.docx.paragraphs[b.index], [(s, e, new)])
            continue
        m = rx.match(b.text)
        if not m:
            # Non-Arabic chapter/part heading (e.g. '# 第二章 实验方法'): reset counters for next chapter
            if _heading_level(b) <= 1 or re.search(r"第[一二三四五六七八九十百]+章", b.text):
                counters, inherited_levels = [], set()
            continue
        old_parts = [int(x) for x in m.group(2).split(".")]
        depth = len(old_parts)
        # If an inherited chapter prefix changed (e.g. '1.2' -> '2.1' without a chapter heading), start the new chapter
        if depth >= 2 and 0 in inherited_levels and counters and old_parts[0] != counters[0]:
            counters = list(old_parts[:-1]) + [0]
            inherited_levels = set(range(depth - 1))
        while len(counters) < depth:
            idx = len(counters)
            if idx < depth - 1:
                counters.append(old_parts[idx])
                inherited_levels.add(idx)
            else:
                counters.append(0)
        if (depth - 1) in inherited_levels:
            inherited_levels.discard(depth - 1)
        counters[depth - 1] += 1
        counters = counters[:depth]
        inherited_levels = {i for i in inherited_levels if i < depth}
        new = ".".join(str(x) for x in counters)
        if new != m.group(2):
            changes.append({"before": b.text.split(chr(10))[0][:60], "old": m.group(2), "new": new})
            s, e = m.start(2), m.end(2)
            b.text = b.text[:s] + new + b.text[e:]
            if ms.fmt == "docx" and ms.docx and 0 <= b.index < len(ms.docx.paragraphs):
                from . import docx_io
                docx_io._set_para_text_edits(ms.docx.paragraphs[b.index], [(s, e, new)])
    return changes


_TEX_LEVEL = {"part": 0, "chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4, "paragraph": 5}


def _heading_level(b) -> int:
    """Compute structural heading depth for Markdown (#), LaTeX (\\section/\\subsection), DOCX, and numbered text."""
    if getattr(b, "level", 0) and b.level > 0:
        return b.level
    t = b.text.lstrip()
    hm = re.match(r"^(#+)", t)
    if hm:
        return len(hm.group(1))
    tm = re.match(r"^\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\{", t)
    if tm:
        return _TEX_LEVEL[tm.group(1)]
    nm = re.match(r"^((?:\d+\.)*\d+)\b", t)
    if nm:
        return nm.group(1).count(".") + 1
    return 1


def _heading_core(text: str) -> str:
    t = re.sub(r"^\s*#+\s*|^\s*\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?\{|\}\s*$", "", (text or "").strip())
    t = re.sub(r"^(?:\d+\.)*\d+\.?\s*", "", t.strip())
    return t.strip().lower()


def _match_heading_idx(ms: M.Manuscript, heading: str, allow_ref: bool = False):
    kinds = ("heading", "ref_heading") if allow_ref else ("heading",)
    needle = (heading or "").strip().lower()
    if not needle:
        return None
    n_core = _heading_core(needle)
    # Pass 1: exact heading or exact core-title match (avoids "讨论" colliding with "3 结果与讨论")
    for b in ms.blocks:
        if b.kind in kinds:
            bt = b.text.strip().lower()
            if bt == needle or (n_core and _heading_core(bt) == n_core):
                return b.index
    # Pass 2: substring match
    for b in ms.blocks:
        if b.kind in kinds and needle in b.text.strip().lower():
            return b.index
    ln, _ = _loose(needle.lstrip("# "))
    if ln:
        for b in ms.blocks:
            if b.kind in kinds and ln in _loose(b.text.lstrip("# "))[0]:
                return b.index
    return None


_TEX_TAIL_RE = re.compile(r"\\(?:begin\{thebibliography\}|bibliographystyle\b|bibliography\b|printbibliography\b|end\{document\})")


def _is_section_stop(ms: M.Manuscript, b, a_lvl: int) -> bool:
    if b.kind in ("ref_heading", "reference"):
        return True
    if b.kind == "footnote" and ms.fmt in ("md", "txt") and re.match(r"^\s*\[\^[^\]]+\]:", b.text):
        return True
    if b.kind == "heading" and _heading_level(b) <= a_lvl:
        return True
    if ms.fmt == "tex" and _TEX_TAIL_RE.search(b.text or ""):
        return True
    return False


def _refresh_fn_def_blocks(ms: M.Manuscript, had_fn: bool) -> None:
    if had_fn:
        ms.footnote_def_blocks = [
            b.index for b in ms.blocks
            if b.kind == "footnote" and re.match(r"^\s*\[\^[^\]]+\]:", b.text)
        ]


def delete_section(ms: M.Manuscript, heading: str) -> str:
    """Remove a whole section: its heading block plus every block until the next heading of the same or higher level.
    Citations inside go with it; the list is rebuilt afterwards, so removed numbers close up."""
    if ms.fmt == "docx":
        from . import docx_io
        return docx_io.delete_section_docx(ms, heading)
    a = _match_heading_idx(ms, heading, allow_ref=False)
    if a is None:
        heads = [b.text.strip()[:50] for b in ms.blocks if b.kind == "heading"][:10]
        return f"heading not found: {heading}; available headings: {heads}"
    had_fn = bool(getattr(ms, "footnote_def_blocks", None))
    a_lvl = _heading_level(ms.blocks[a])
    end = len(ms.blocks)
    for b in ms.blocks[a + 1:]:
        if _is_section_stop(ms, b, a_lvl):
            end = b.index
            break
    new = ms.blocks[:a] + ms.blocks[end:]
    text = ms.prefix + "".join(b.text + b.sep for b in new)
    fresh = M.load_text(text, ms.fmt, ms.path)
    ms.blocks, ms.ref_range, ms.tex_bib = fresh.blocks, fresh.ref_range, fresh.tex_bib
    _refresh_fn_def_blocks(ms, had_fn)
    return ""


def move_section(ms: M.Manuscript, heading: str, before: str) -> str:
    if ms.fmt == "docx":
        from . import docx_io
        return docx_io.move_section_docx(ms, heading, before)
    a = _match_heading_idx(ms, heading, allow_ref=False)
    z = _match_heading_idx(ms, before, allow_ref=True)
    if a is None or z is None:
        heads = [b.text.strip()[:50] for b in ms.blocks if b.kind in ("heading", "ref_heading")][:10]
        return f"heading not found: {heading if a is None else before}; available headings: {heads}"
    had_fn = bool(getattr(ms, "footnote_def_blocks", None))
    a_lvl = _heading_level(ms.blocks[a])
    end = len(ms.blocks)
    for b in ms.blocks[a + 1:]:
        if _is_section_stop(ms, b, a_lvl):
            end = b.index
            break
    chunk = ms.blocks[a:end]
    rest = ms.blocks[:a] + ms.blocks[end:]
    zi = next((i for i, b in enumerate(rest) if b.index == z), None)
    if zi is None:
        return f"target heading '{before}' is inside section '{heading}'"
    if not chunk[-1].sep:
        chunk[-1].sep = "\n\n"
    new = rest[:zi] + chunk + rest[zi:]
    if new[-1].sep == "" and new[-1] is not ms.blocks[-1]:
        new[-1].sep = "\n"
    text = ms.prefix + "".join(b.text + b.sep for b in new)
    fresh = M.load_text(text, ms.fmt, ms.path)
    ms.blocks, ms.ref_range, ms.tex_bib = fresh.blocks, fresh.ref_range, fresh.tex_bib
    _refresh_fn_def_blocks(ms, had_fn)
    return ""


def merge_section(ms: M.Manuscript, source: str, into: str) -> str:
    """Merge source section's content (dropping its heading) into the end of into section."""
    if ms.fmt == "docx":
        from . import docx_io
        return docx_io.merge_section_docx(ms, source, into)
    a = _match_heading_idx(ms, source, allow_ref=False)
    t = _match_heading_idx(ms, into, allow_ref=False)
    if a is None or t is None:
        heads = [b.text.strip()[:50] for b in ms.blocks if b.kind == "heading"][:10]
        return f"heading not found: {source if a is None else into}; available headings: {heads}"
    if a == t:
        return f"cannot merge section '{source}' into itself"
    had_fn = bool(getattr(ms, "footnote_def_blocks", None))
    a_lvl = _heading_level(ms.blocks[a])
    a_end = len(ms.blocks)
    for b in ms.blocks[a + 1:]:
        if _is_section_stop(ms, b, a_lvl):
            a_end = b.index
            break
    t_lvl = _heading_level(ms.blocks[t])
    t_end = len(ms.blocks)
    for b in ms.blocks[t + 1:]:
        if _is_section_stop(ms, b, t_lvl):
            t_end = b.index
            break
    if a <= t < a_end or t <= a < t_end:
        return f"cannot merge nested sections '{source}' and '{into}'"
    body_blocks = ms.blocks[a + 1:a_end]
    anchor_before = ms.blocks[t_end - 1]
    rest = ms.blocks[:a] + ms.blocks[a_end:]
    ins = next((i for i, b in enumerate(rest) if b is anchor_before), len(rest) - 1) + 1
    if body_blocks and not body_blocks[-1].sep:
        body_blocks[-1].sep = "\n\n"
    if ins > 0 and not rest[ins - 1].sep:
        rest[ins - 1].sep = "\n\n"
    new = rest[:ins] + body_blocks + rest[ins:]
    text = ms.prefix + "".join(b.text + b.sep for b in new)
    fresh = M.load_text(text, ms.fmt, ms.path)
    ms.blocks, ms.ref_range, ms.tex_bib = fresh.blocks, fresh.ref_range, fresh.tex_bib
    _refresh_fn_def_blocks(ms, had_fn)
    return ""


PLAN_KEYS = {"style", "insert", "remove", "replace", "set_citation", "replace_text", "merge", "move_section", "delete_section", "merge_section", "unify_system", "uncited", "keep_reference_wording",
             "marker", "system", "notes", "renumber_headings"}
PLAN_ALIASES = {"delete": "remove", "deletes": "remove", "removes": "remove", "inserts": "insert", "add": "insert",
                "replaces": "replace", "merges": "merge", "move": "move_section", "moves": "move_section",
                "move_sections": "move_section", "delete_sections": "delete_section", "remove_section": "delete_section",
                "merge_sections": "merge_section", "keep_wording": "keep_reference_wording", "note": "notes",
                "edit_citation": "set_citation", "split_citation": "set_citation", "update_citation": "set_citation",
                "set_citations": "set_citation", "text_replace": "replace_text", "replace_prose": "replace_text",
                "update_crossrefs": "replace_text", "replace_crossrefs": "replace_text"}


def normalize_plan(plan: dict, log: list) -> dict:
    """Accept common synonyms, reject unknown keys loudly, and coerce single items to lists."""
    if not isinstance(plan, dict):
        log.append({"op": "plan", "status": "failed", "detail": "plan.json must be a JSON object"})
        return {}
    out = {}
    for k, v in plan.items():
        key = PLAN_ALIASES.get(k, k)
        if key not in PLAN_KEYS:
            hint = " (use 'citation_toolkit.py judge' to record claim judgments)" if k == "judgments" else ""
            log.append({"op": "plan", "status": "failed",
                        "detail": f"unknown plan key '{k}' ignored{hint}; allowed: {sorted(PLAN_KEYS)}"})
            continue
        if key != k:
            log.append({"op": "plan", "status": "done", "detail": f"plan key '{k}' read as '{key}'"})
        if key in ("insert", "remove", "replace", "set_citation", "replace_text", "merge", "move_section", "delete_section", "merge_section") and isinstance(v, (dict, str, int)):
            v = [v]
        out[key] = (out.get(key) or []) + v if isinstance(v, list) and isinstance(out.get(key), list) else v
    return out


_PROSE_XREF_ZH = re.compile(r"(?P<pre>见第|如第|详见第|参见第|在第|由第|第|(?<![\d.]))(?P<num>\d+(?:\.\d+)*)(?![.\d])(?P<suf>节|小节|部分)")
_PROSE_XREF_EN = re.compile(r"(?P<pre>(?<![A-Za-z])(?:Section|Sec\.|Sect\.)\s+)(?P<num>\d+(?:\.\d+)*)(?!\.\d)(?!\d)(?P<suf>)", re.I)
_CHAP_XREF_ZH = re.compile(r"(?P<pre>见第|如第|详见第|参见第|在第|由第|第)(?P<num>\d+)(?![.\d])(?P<suf>章)")
_CHAP_XREF_EN = re.compile(r"(?P<pre>(?<![A-Za-z])(?:Chapter|Ch\.)\s+)(?P<num>\d+)(?!\.\d)(?!\d)(?P<suf>)", re.I)
_FIGTBL_XREF = re.compile(r"(?P<pre>(?:附?表|附?图|(?<![A-Za-z])(?:Table|Figure|Fig\.?))\s*)(?P<num>\d+)(?P<suf>[-–.]\d+)", re.I)


def find_stale_crossrefs(ms: M.Manuscript, heading_changes: list, merged_sections: list = None,
                         ignore_spans: list = None) -> list:
    """Detect prose cross-references (e.g. '见第3节', 'Section 3', and when chapters changed: '第2章', '表2-1', '图3-2')
    pointing at section/chapter numbers changed during section edits. Spans just updated by replace_text are skipped."""
    old_to_new = {}
    chap_old_to_new = {}
    for ch in heading_changes or []:
        o, n = str(ch.get("old") or "").strip(), str(ch.get("new") or "").strip()
        if o and n and o != n:
            if ch.get("kind") == "chapter":
                chap_old_to_new[o] = n
            else:
                old_to_new[o] = n
    for mg in merged_sections or []:
        ms_src = re.match(r"^\s*((?:\d+\.)*\d+)\b", str(mg.get("source") or "").strip())
        ms_dst = re.match(r"^\s*((?:\d+\.)*\d+)\b", str(mg.get("into") or "").strip())
        if ms_src and ms_dst and ms_src.group(1) != ms_dst.group(1):
            dst_final = old_to_new.get(ms_dst.group(1), ms_dst.group(1))
            old_to_new.setdefault(ms_src.group(1), dst_final)
    if not old_to_new and not chap_old_to_new:
        return []
    ign_by_blk = {}
    for bi, s0, e0 in (ignore_spans or []):
        ign_by_blk.setdefault(bi, []).append((s0, e0))
    out = []
    for b in ms.body_blocks():
        if b.kind in ("heading", "ref_heading", "reference", "code"):
            continue
        ign = ign_by_blk.get(b.index, ())
        rx_maps = [(_PROSE_XREF_ZH, old_to_new), (_PROSE_XREF_EN, old_to_new)]
        if chap_old_to_new:
            rx_maps += [(_CHAP_XREF_ZH, chap_old_to_new), (_CHAP_XREF_EN, chap_old_to_new), (_FIGTBL_XREF, chap_old_to_new)]
        for rx, tbl in rx_maps:
            if not tbl:
                continue
            for m in rx.finditer(b.text):
                if any(not (m.end() <= s0 or m.start() >= e0) for s0, e0 in ign):
                    continue
                num = m.group("num")
                if num in tbl and tbl[num] != num:
                    new_num = tbl[num]
                    out.append({
                        "block": b.index,
                        "match": m.group(0),
                        "old_num": num,
                        "suggested_new_num": new_num,
                        "suggested_new": m.group("pre") + new_num + m.group("suf"),
                        "context": b.text[max(0, m.start() - 18):m.end() + 18].strip(),
                    })
    return out


def apply_replace_text(ms: M.Manuscript, replacements: list, log: list) -> tuple:
    """Simultaneously apply exact prose text replacements (e.g. stale section cross-references '见第3节'->'见第2节'
    and '如第2节所述'->'如第3节所述' in one pass so swaps never collide). Returns (total_hits, new_spans)."""
    items = []
    for op in replacements or []:
        if not isinstance(op, dict):
            log.append({"op": "replace_text", "status": "failed", "detail": f"replace_text item must be an object with 'old' and 'new': {op!r}"})
            continue
        old = str(op.get("old") or "")
        new = str(op.get("new") or "")
        if not old or old == new:
            log.append({"op": "replace_text", "status": "failed", "detail": f"invalid replace_text pair: old={old!r} new={new!r}"})
            continue
        items.append({"old": old, "new": new, "block": op.get("block"), "reason": str(op.get("reason") or "")})
    if not items:
        return 0, []
    hits_per_item = [0] * len(items)
    total_hits = 0
    new_spans = []
    docx_mutated = False
    for b in ms.blocks:
        # Never mutate headings, reference list, or code blocks unless explicitly targeted by block index
        applicable = [
            (idx, it) for idx, it in enumerate(items)
            if (it["block"] == b.index) or (it["block"] is None and b.kind not in ("heading", "reference", "ref_heading", "code"))
        ]
        if not applicable:
            continue
        # Longest-first simultaneous regex prevents swap collisions (2->3 vs 3->2)
        applicable.sort(key=lambda pair: -len(pair[1]["old"]))
        mapping = {}
        for idx, it in applicable:
            mapping.setdefault(it["old"], (idx, it["new"]))
        rx = re.compile("|".join(re.escape(k) for k in mapping))
        edits = []
        delta = 0
        for m in rx.finditer(b.text):
            idx, repl = mapping[m.group(0)]
            edits.append((m.start(), m.end(), repl))
            ns = m.start() + delta
            new_spans.append((b.index, ns, ns + len(repl)))
            delta += len(repl) - (m.end() - m.start())
            hits_per_item[idx] += 1
            total_hits += 1
        if edits:
            b.text = M.apply_edits(b.text, edits)
            if ms.fmt == "docx" and ms.docx and 0 <= b.index < len(ms.docx.paragraphs):
                from . import docx_io
                docx_io._set_para_text_edits(ms.docx.paragraphs[b.index], edits)
                docx_mutated = True
    if docx_mutated:
        from . import docx_io
        docx_io.rebuild_blocks(ms)
    for idx, it in enumerate(items):
        n = hits_per_item[idx]
        log.append({
            "op": "replace_text",
            "status": "done" if n else "no_match",
            "old": it["old"],
            "new": it["new"],
            "occurrences": n,
            "reason": it["reason"],
        })
    return total_hits, new_spans


def apply_plan(ms, corpus: Corpus, cites: list, plan: dict, log: list) -> list:
    """Mutate occurrences per plan ops: remove / replace / insert. Returns new occurrence list."""
    occ = cites
    removed = set()
    for op in plan.get("remove", []):
        ref = op.get("ref") if isinstance(op, dict) else op
        e = _resolve_ref(ref, corpus)
        if not e:
            sugg = _suggest_keys(ref, corpus)
            log.append({"op": "remove", "status": "failed", "detail": f"reference not found: {op}; closest keys: {sugg}"})
            continue
        removed.add(e["eid"])
        log.append({"op": "remove", "status": "done", "key": e.get("key"), "reason": (op.get("reason") if isinstance(op, dict) else "")})
    for op in plan.get("replace", []):
        if not isinstance(op, dict):
            log.append({"op": "replace", "status": "failed", "detail": f"replace item must be an object with 'from' and 'to': {op!r}"})
            continue
        old, new = _resolve_ref(op.get("from"), corpus), _resolve_ref(op.get("to"), corpus)
        if not old or not new:
            sugg = _suggest_keys(op.get("from") if not old else op.get("to"), corpus)
            log.append({"op": "replace", "status": "failed", "detail": f"not found: {op}; closest keys: {sugg}"})
            continue
        n_sub = 0
        sc = op.get("sentence_contains") or ""
        sc_loose = _loose(sc)[0] if sc else ""
        for c in occ:
            if old["eid"] in c.get("eids", []):
                sent = c.get("sentence", "")
                if sc and sc not in sent and (not sc_loose or sc_loose not in _loose(sent)[0]):
                    continue
                c["eids"] = [new["eid"] if x == old["eid"] else x for x in c["eids"]]
                c["changed"] = True
                n_sub += 1
        log.append({"op": "replace", "status": "done" if n_sub else "no_match", "from": old.get("key"), "to": new.get("key"),
                    "occurrences": n_sub, "reason": op.get("reason", "")})
    if removed:
        for c in occ:
            if any(x in removed for x in c.get("eids", [])):
                c["eids"] = [x for x in c["eids"] if x not in removed]
                c["changed"] = True
                if not c["eids"] and not c.get("unresolved"):
                    c["delete"] = True
        corpus.entries = [e for e in corpus.entries if e["eid"] not in removed]
        corpus.by_eid = {e["eid"]: e for e in corpus.entries}
        # Re-resolve author-year citations whose ambiguity was eliminated by removing competing entries
        for c in occ:
            amb = c.get("ambiguous_candidates") or []
            if not amb or not c.get("unresolved"):
                continue
            new_amb = []
            resolved_any = False
            amb_idx = 0
            new_unres = []
            for u in c.get("unresolved", []):
                if "(ambiguous:" in str(u) and amb_idx < len(amb):
                    rem = [eid for eid in amb[amb_idx] if eid in corpus.by_eid]
                    amb_idx += 1
                    if len(rem) == 1:
                        if rem[0] not in c["eids"]:
                            c["eids"].append(rem[0])
                        resolved_any = True
                        continue
                    if rem:
                        new_amb.append(rem)
                new_unres.append(u)
            if resolved_any:
                c["unresolved"] = new_unres
                c["ambiguous_candidates"] = new_amb
                c["changed"] = True
    for op in plan.get("set_citation", []):
        if not isinstance(op, dict):
            log.append({"op": "set_citation", "status": "failed", "detail": f"set_citation item must be an object: {op!r}"})
            continue
        cid = str(op.get("citation") or op.get("id") or "").strip()
        blk_hint = op.get("block")
        sc = str(op.get("sentence_contains") or op.get("anchor") or "").strip()
        sc_loose = _loose(sc)[0] if sc else ""
        raw_hint = str(op.get("raw") or "").strip()
        targets = []
        for c in occ:
            if cid and str(c.get("id") or "").lower() == cid.lower():
                targets.append(c)
            elif not cid:
                if blk_hint is not None and c.get("block") != blk_hint:
                    continue
                if raw_hint and c.get("raw") != raw_hint:
                    continue
                if sc:
                    sent = c.get("sentence", "")
                    if sc not in sent and (not sc_loose or sc_loose not in _loose(sent)[0]):
                        continue
                if blk_hint is not None or raw_hint or sc:
                    targets.append(c)
        if not targets:
            avail = [f"{c.get('id')}({c.get('raw')})" for c in occ[:10]]
            log.append({"op": "set_citation", "status": "failed",
                        "detail": f"citation marker not found: {op}; available markers: {avail}"})
            continue
        raw_refs = op.get("refs") if "refs" in op else op.get("ref")
        if raw_refs is None or isinstance(raw_refs, bool) or not isinstance(raw_refs, (list, tuple, str, int)):
            log.append({"op": "set_citation", "status": "failed",
                        "detail": f"set_citation requires 'refs' as a list of keys/numbers (may be empty []): {op!r}"})
            continue
        if isinstance(raw_refs, (str, int)):
            raw_refs = [raw_refs]
        raw_refs = list(raw_refs)
        if any(isinstance(r, bool) or not isinstance(r, (str, int, dict)) for r in raw_refs):
            log.append({"op": "set_citation", "status": "failed",
                        "detail": f"set_citation contains invalid ref item: {raw_refs!r}"})
            continue
        ents = [_resolve_ref(r, corpus) for r in raw_refs]
        if any(x is None for x in ents):
            missing = [r for r, x in zip(raw_refs, ents) if x is None]
            sugg = _suggest_keys(missing[0] if missing else "", corpus)
            log.append({"op": "set_citation", "status": "failed",
                        "detail": f"reference not found: {missing}; closest keys: {sugg}"})
            continue
        ins_keys_in_plan = set()
        for iop in plan.get("insert", []) or []:
            if isinstance(iop, dict):
                irefs = iop.get("refs") if iop.get("refs") is not None else iop.get("ref")
                for ir in (irefs if isinstance(irefs, list) else ([irefs] if irefs is not None else [])):
                    ie = _resolve_ref(ir, corpus)
                    if ie and ie.get("key"):
                        ins_keys_in_plan.add(ie.get("key"))
        for c in targets:
            old_keys = [corpus.by_eid[x].get("key") for x in c.get("eids", []) if x in corpus.by_eid]
            new_keys = [e.get("key") for e in ents]
            if new_keys == old_keys and len(old_keys) >= 3 and (set(old_keys) & ins_keys_in_plan):
                log.append({
                    "op": "set_citation",
                    "status": "failed",
                    "citation": c.get("id"),
                    "block": c.get("block"),
                    "detail": (
                        f"set_citation on {c.get('id')} kept all {len(old_keys)} bundled refs {old_keys} unchanged while "
                        f"plan.insert also moves {sorted(set(old_keys) & ins_keys_in_plan)} — list ONLY the refs that STAY at {c.get('id')}"
                    ),
                })
                continue
            c["eids"] = [e["eid"] for e in ents]
            c["unresolved"] = []
            c["changed"] = True
            if not c["eids"]:
                c["delete"] = True
            else:
                c.pop("delete", None)
            log.append({"op": "set_citation", "status": "done", "citation": c.get("id"), "block": c.get("block"),
                        "before_refs": old_keys, "after_refs": new_keys, "reason": op.get("reason", "")})
    for op in plan.get("insert", []):
        if not isinstance(op, dict):
            log.append({"op": "insert", "status": "failed", "detail": f"insert item must be an object: {op!r}"})
            continue
        refs = op.get("refs") if op.get("refs") is not None else op.get("ref")
        if isinstance(refs, (str, int)):
            refs = [refs]
        refs = list(refs or [])
        ents = [_resolve_ref(r, corpus) for r in refs]
        if not refs or any(x is None for x in ents):
            missing = [r for r, x in zip(refs, ents) if x is None]
            sugg = _suggest_keys(missing[0] if missing else "", corpus)
            log.append({"op": "insert", "status": "failed", "anchor": op.get("anchor"),
                        "detail": f"reference not found: {missing or refs}; closest keys: {sugg}"})
            continue
        b, i, j, err = _find_anchor(ms, op.get("anchor", ""), op.get("block"))
        if b is None:
            hints = [bb.text.strip()[:40] for bb in ms.blocks
                     if bb.kind in ("body", "heading", "caption") and bb.text.strip()][:5]
            if hints:
                err = f"{err}; usable anchors, copied exactly from the manuscript: {hints}"
            log.append({"op": "insert", "status": "failed", "detail": err, "anchor": op.get("anchor")})
            continue
        mode = op.get("position", "sentence_end")
        pos = _insert_position(b.text, j, mode)
        # Replace an explicit citation placeholder ([?], [cite], [待引用], 【待补引】, <!-- cite -->) strictly inside THIS sentence
        _ph_re = re.compile(
            r"(?:\[(?:\?+|cite|citation|ref|待引用|待补引|待补充|需引用|引用)\]|\((?:cite|citation|ref)\)|"
            r"【(?:待引用|待补引|待补充|需引用|引用)】|<!--\s*cite\s*-->)",
            re.I,
        )
        sent_s, sent_e = 0, len(b.text)
        for s0, e0 in M.sentences(b.text):
            if s0 <= i < e0 or s0 < j <= e0:
                sent_s, sent_e = s0, e0
                break
        # Allow a trailing placeholder only when it sits immediately after sentence punctuation (whitespace only, no new prose)
        tail_m = re.match(r"\s*" + _ph_re.pattern, b.text[sent_e:], re.I)
        search_end = sent_e + tail_m.end() if tail_m else sent_e
        ph_matches = [
            pm for pm in _ph_re.finditer(b.text, sent_s, search_end)
            if not any(
                not c.get("delete") and c["block"] == b.index and not (c["end"] <= pm.start() or c["start"] >= pm.end())
                for c in occ
            )
        ]
        ph_hit = None
        if mode == "after_anchor":
            near_ph = [pm for pm in ph_matches if (i <= pm.start() and pm.end() <= j) or (0 <= pm.start() - j <= 12)]
            if near_ph:
                ph_hit = near_ph[0]
        elif len(ph_matches) == 1:
            ph_hit = ph_matches[0]
        elif ph_matches:
            after_j = [pm for pm in ph_matches if (i <= pm.start() and pm.end() <= j) or (0 <= pm.start() - j <= 25)]
            if after_j:
                ph_hit = after_j[0]
        if ph_hit is not None:
            occ.append({"id": f"N{len(occ) + 1:03d}", "block": b.index, "start": ph_hit.start(), "end": ph_hit.end(),
                        "raw": ph_hit.group(0), "style": "new", "kind": b.kind, "section": b.section,
                        "eids": [e["eid"] for e in ents], "unresolved": [], "inserted": True, "changed": True,
                        "sentence": b.text[max(0, ph_hit.start() - 160):ph_hit.end()]})
            log.append({"op": "insert", "status": "done", "mode": "replaced_placeholder",
                        "placeholder": ph_hit.group(0), "refs": [e.get("key") for e in ents],
                        "anchor": op.get("anchor"), "block": b.index, "position": ph_hit.start(),
                        "reason": op.get("reason", "")})
            continue
        near = [c for c in occ if not c.get("delete") and c["block"] == b.index and (
            c["start"] <= pos <= c["end"] or 0 <= c["start"] - pos <= 1
            or (c.get("inserted") and c["start"] == pos)
        )]
        if near:
            c = near[0]
            added = [e for e in ents if e["eid"] not in c["eids"]]
            c["eids"].extend(e["eid"] for e in added)
            c["changed"] = True
            c.pop("delete", None)
            log.append({"op": "insert", "status": "done" if added else "no_change",
                        "mode": "merged_into_existing_marker", "marker": c["raw"] or "(inserted earlier)",
                        "refs": [e.get("key") for e in ents], "anchor": op.get("anchor"), "block": b.index,
                        "detail": "" if added else "references already cited at this position", "reason": op.get("reason", "")})
            continue
        occ.append({"id": f"N{len(occ) + 1:03d}", "block": b.index, "start": pos, "end": pos, "raw": "", "style": "new",
                    "kind": b.kind, "section": b.section, "eids": [e["eid"] for e in ents], "unresolved": [],
                    "inserted": True, "changed": True, "sentence": b.text[max(0, pos - 160):pos]})
        log.append({"op": "insert", "status": "done", "mode": mode, "refs": [e.get("key") for e in ents],
                    "anchor": op.get("anchor"), "block": b.index, "position": pos, "reason": op.get("reason", "")})
    for c in occ:
        if c.get("eids"):
            seen_e = []
            for x in c["eids"]:
                if x not in seen_e:
                    seen_e.append(x)
            if seen_e != c["eids"]:
                c["eids"], c["changed"] = seen_e, True
    occ.sort(key=lambda c: (c["block"], c["start"], 0 if not c.get("inserted") else 1))
    return occ


def _format_narrative_ay(eids: list, corpus: Corpus, raw: str = "", unresolved: list = None) -> str:
    """Format a narrative author-year citation across all eids (e.g. 'Smith and Jones (2020, 2021)', '王明等（2021）')."""
    ents = [corpus.by_eid[eid] for eid in eids if eid in corpus.by_eid]
    if not ents:
        return ""
    use_fw = raw.endswith("）") or ("（" in raw) or any(tn.has_cjk(" ".join(e.get("authors") or [])) for e in ents)
    lp, rp = ("（", "）") if use_fw else (" (", ")")
    groups = []
    for e in ents:
        lab = styles.author_year_label(e)
        who, yr = lab.rsplit(", ", 1) if ", " in lab else (lab, e.get("year") or "n.d.")
        if not tn.has_cjk(who):
            who = re.sub(r"\s*&\s*", " and ", who)
        if groups and groups[-1][0] == who:
            groups[-1][1].append(yr)
        else:
            groups.append((who, [yr]))
    sep_y = "，" if use_fw else ", "
    rendered = [f"{who}{lp}{sep_y.join(yrs)}{rp}" for who, yrs in groups]
    if unresolved:
        rendered.extend(str(u) for u in unresolved)
    return ("；" if use_fw else "; ").join(rendered)


def renumber_and_render(ms, corpus: Corpus, occ: list, system: str, style: str, opts: dict) -> dict:
    """Assign first-appearance numbers (numeric) and build block edits plus the new reference list."""
    layout = M.citation_layout([c for c in occ if c["style"] == "numeric"])
    forced_marker = opts.get("marker") or ""
    if forced_marker:
        layout["variant"] = forced_marker

    order, seen = [], set()
    for c in sorted(occ, key=lambda x: _appear_key(ms, x)):
        if c.get("delete"):
            continue
        for eid in c.get("eids", []):
            if eid not in seen and eid in corpus.by_eid:
                seen.add(eid)
                order.append(eid)
    uncited = [e["eid"] for e in corpus.entries if e["eid"] not in seen]
    keep_uncited = opts.get("uncited", "drop_library_only")
    tail = []
    dropped = []
    for eid in uncited:
        e = corpus.by_eid[eid]
        if keep_uncited == "keep" or (keep_uncited == "drop_library_only" and not e.get("uncited_library_record")):
            tail.append(eid)
        else:
            dropped.append(eid)
    final = order + tail
    old_num = {e["eid"]: e.get("citation_number") for e in corpus.entries}
    newnum = {eid: i for i, eid in enumerate(final, 1)}
    is_ay_out = (system == "authoryear") or (
        styles.resolve_style(style or "") in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear")
        and system not in ("numeric", "footnote")
    )
    suffix_changed_eids = set()
    if is_ay_out:
        for ch in styles.assign_year_suffixes([corpus.by_eid[eid] for eid in final]):
            if ch.get("eid"):
                suffix_changed_eids.add(ch["eid"])
    edits, changes = {}, []
    latex_cmds = [c.get("command") for c in occ if c["style"] == "latex" and c.get("command")]
    latex_cmd = (
        "citep" if "citep" in latex_cmds else
        "parencite" if "parencite" in latex_cmds else
        "autocite" if "autocite" in latex_cmds else
        (latex_cmds[0] if latex_cmds else "cite")
    )
    for c in occ:
        b = ms.blocks[c["block"]]
        if c.get("delete"):
            s = c["start"]
            while s > 0 and b.text[s - 1] in " \u00a0" and not (c["style"] == "authoryear" and c.get("narrative")):
                s -= 1
            edits.setdefault(c["block"], []).append((s, c["end"], ""))
            changes.append({"citation": c["id"], "block": c["block"], "before": c["raw"], "after": "", "action": "deleted"})
            continue
        st = system if c["style"] == "new" else c["style"]
        if opts.get("unify_system") and c["style"] in ("numeric", "authoryear") and c["style"] != system                 and c.get("eids"):
            # the manuscript mixes systems; the task asks for one, so the minority markers are rewritten too
            st = system
            c["changed"] = True
            changes.append({"citation": c["id"], "block": c["block"], "section": c.get("section"),
                            "before": c.get("raw", ""), "action": "converted_to_" + st})
        new_text = None
        edit_s, edit_e = c["start"], c["end"]
        need_unsup = False
        if st == "numeric":
            nums = sorted({newnum[e] for e in c["eids"] if e in newnum})
            spec_dangling = [f"?{u}" for u in c.get("unresolved", [])]
            variant = (forced_marker if (forced_marker and c.get("variant") != "textual")
                       else (c.get("variant") or layout["variant"]))
            raw_for_render = c.get("raw", "")
            if c["style"] == "new" or (c.get("changed") and c["style"] != "numeric") or (forced_marker and c.get("variant") != "textual"):
                if not forced_marker:
                    variant = layout["variant"]
                if variant == "docx_sup" and (layout.get("docx_sup_bracket") or raw_for_render.strip().startswith(("[", "［"))):
                    raw_for_render = "["
                elif variant == "docx_sup":
                    raw_for_render = "[" if forced_marker == "docx_sup" else ""
            new_text = M.render_numeric(nums, variant, layout["dash"], layout["sep"], raw_for_render)
            if spec_dangling:
                inner = ",".join(filter(None, [M.compress_numbers(nums, layout["dash"], layout["sep"])] + spec_dangling))
                sample = M.render_numeric([1], variant, raw=raw_for_render)
                new_text = sample.replace("1", inner, 1) if "1" in sample else f"[{inner}]"
            # Narrative author-year -> numeric: preserve grammatical author subject, replace only the parenthetical year
            if c["style"] == "authoryear" and c.get("narrative"):
                pm_nar = re.search(r"\s*[(（][^()（）]+[)）]\s*$", c.get("raw", ""))
                if pm_nar:
                    edit_s = c["start"] + pm_nar.start()
                    if variant in ("bracket", "fullwidth") and not tn.has_cjk(c.get("raw", "")[:pm_nar.start()]):
                        new_text = " " + new_text
            elif c["style"] == "new" and variant in ("bracket", "fullwidth") and c["start"] > 0 and not b.text[c["start"] - 1].isspace() \
                    and not tn.has_cjk(b.text) and opts.get("space_before_bracket", True):
                new_text = " " + new_text
        elif st == "authoryear":
            raw_years = [it.get("year", "") for it in (c.get("items") or []) if it.get("year")]
            want_years = [
                (corpus.by_eid[eid].get("year") or "n.d.") + (corpus.by_eid[eid].get("extra", {}).get("year_suffix") or "")
                for eid in c.get("eids", []) if eid in corpus.by_eid
            ]
            ay_needs_update = (
                c["style"] == "new"
                or c.get("changed")
                or any(eid in suffix_changed_eids for eid in c.get("eids", []))
                or (bool(raw_years) and bool(want_years) and raw_years != want_years)
            )
            if ay_needs_update:
                labels = [styles.author_year_label(corpus.by_eid[e]) for e in c["eids"] if e in corpus.by_eid]
                labels += c.get("unresolved", [])
                if c.get("narrative"):
                    new_text = _format_narrative_ay(c["eids"], corpus, raw=c.get("raw", ""), unresolved=c.get("unresolved"))
                else:
                    cjk = any(tn.has_cjk(l) for l in labels)
                    use_fw = cjk and (c.get("raw", "").startswith("（") or tn.has_cjk(b.text))
                    new_text = ("（" if use_fw else "(") + ("；" if use_fw else "; ").join(labels) + ("）" if use_fw else ")")
                    if (c["style"] in ("new", "numeric") or c.get("variant") == "docx_sup") and c["start"] > 0 and not b.text[c["start"] - 1].isspace() and not tn.has_cjk(b.text):
                        new_text = " " + new_text
                if ms.fmt == "docx" and c.get("variant") == "docx_sup":
                    need_unsup = True
        elif st in ("latex",):
            keys = [corpus.by_eid[e].get("key") for e in c["eids"] if e in corpus.by_eid] + c.get("unresolved", [])
            cmd = c.get("command") or ("citet" if (c.get("narrative") and "citet" in latex_cmds) else latex_cmd)
            new_text = f"\\{cmd}{c.get('opts', '')}{{{','.join(keys)}}}"
            if c["style"] == "new":
                new_text = "~" + new_text if c["start"] > 0 and not b.text[c["start"] - 1].isspace() else new_text
        elif st in ("footnote", "footnote_ref"):
            nums = sorted({newnum[e] for e in c["eids"] if e in newnum})
            parts_fn = [f"[^{n}]" for n in nums] + [f"[^{u}?]" for u in c.get("unresolved", [])]
            new_text = "".join(parts_fn) if parts_fn else None
        elif st == "pandoc":
            keys = [corpus.by_eid[e].get("key") for e in c["eids"] if e in corpus.by_eid] + c.get("unresolved", [])
            new_text = "[" + "; ".join("@" + k for k in keys) + "]"
            if c["style"] == "new":
                new_text = " " + new_text
        need_sup = (ms.fmt == "docx" and st == "numeric" and (forced_marker == "docx_sup" or layout["variant"] == "docx_sup")
                    and c.get("variant") != "textual"
                    and (c["style"] == "new" or c.get("variant") != "docx_sup"))
        if new_text is not None and (new_text != c.get("raw") or need_sup or need_unsup or edit_s != c["start"]):
            e_opts = {}
            if need_sup:
                e_opts["sup"] = True
            if need_unsup:
                e_opts["unsup"] = True
            edit_item = (edit_s, edit_e, new_text, e_opts) if e_opts else (edit_s, edit_e, new_text)
            edits.setdefault(c["block"], []).append(edit_item)
            changes.append({"citation": c["id"], "block": c["block"], "section": c.get("section"),
                            "before": c.get("raw", ""), "after": new_text.strip(),
                            "action": "inserted" if c.get("inserted") else "renumbered" if st in ("numeric", "footnote", "footnote_ref") else "updated",
                            "sentence": (c.get("sentence") or "")[:200]})
    entries_out = []
    for eid in final:
        e = corpus.by_eid[eid]
        e2 = e
        e2.pop("uncited_library_record", None)
        if system in ("numeric", "footnote") or (system in ("latex",) and ms.fmt == "tex" and ms.ref_range):
            e2["citation_number"] = str(newnum[eid])
        entries_out.append(e2)
    if is_ay_out:
        entries_out.sort(key=styles.apa_sort_key)
    mapping = [{"key": corpus.by_eid[eid].get("key"), "old": old_num.get(eid) or "",
                "new": "" if is_ay_out else newnum[eid],
                "status": "cited" if eid in seen else "uncited (kept at end)"} for eid in final]
    mapping += [{"key": corpus.by_eid[eid].get("key"), "old": old_num.get(eid) or "", "new": "",
                 "status": "uncited library record (not listed)"} for eid in dropped]
    return {"edits": edits, "changes": changes, "entries": entries_out, "mapping": mapping, "layout": layout,
            "dropped": dropped}


def render_reference_lines(entries: list, style: str, system: str, label: str, keep_original: bool) -> tuple:
    lines, notes = [], []
    for i, e in enumerate(entries, 1):
        conf_ok = e.get("library_key") or e.get("parse_confidence", 1) >= 0.8 or not e.get("raw")
        if keep_original or (not conf_ok and e.get("raw")):
            body = e.get("raw") or styles.format_entry(e, style)
            if not keep_original:
                notes.append({"key": e.get("key"), "note": "kept original wording (low parse confidence, no library record)"})
        else:
            body = styles.format_entry(e, style)
        if system == "numeric" or "{n}" in label:
            lab = label.replace("{n}", str(e.get("citation_number") or i)).replace("{key}", e.get("key") or "")
        elif "{key}" in label:
            lab = label.replace("{key}", e.get("key") or "")
        else:
            lab = ""
        lines.append(lab + body)
    return lines, notes
