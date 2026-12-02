#!/usr/bin/env python3
"""Synthetic self-test benchmark runner (NOT formal challenge test cases or prepared answers).

All cases in benchmark/synthetic_cases/ and benchmark/cases40_*.json are author-authored synthetic
regression fixtures with invented metadata (example DOI prefix 10.5555) used solely for Skill self-testing.

  python score_case.py build CASE.json DIR          write the case inputs (case.json, task.md, files) into DIR
  python score_case.py score CASE.json OUTDIR       score any output folder (Skill run, base agent run, by hand)
  python score_case.py run-skill [CASES_DIR]        default: benchmark/synthetic_cases
                                                    build every case, run the Skill (deterministic run + the case's
                                                    plan, the decisions an agent writes from the task), score all

Scoring reads the output folder only: the revised manuscript (*.revised.* or any md/tex/docx/txt), a reference list
(reference_list.txt or the list inside the manuscript), a library (*.bib), and any JSON/Markdown report. That makes
the same scorer usable for a base agent that writes its own file names. Every check is reported; score = passed/total.
Standard library only.
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS)

from citekit import bibparse, docx_io, manuscript as M  # noqa: E402
from citekit import textnorm as tn  # noqa: E402


def build(case: dict, d: str) -> str:
    os.makedirs(d, exist_ok=True)
    for name, text in case.get("files", {}).items():
        with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    for name, paras in case.get("docx", {}).items():
        docx_io.write_simple_docx(os.path.join(d, name), [tuple(p) if isinstance(p, list) else p for p in paras])
    with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case["case"], fh, ensure_ascii=False, indent=2)
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# Task\n\n" + case["task"] + "\n")
    return d


# ---------------------------------------------------------------- reading an output folder
def _read(p):
    with open(p, "rb") as fh:
        return M.decode(fh.read())


def find_manuscript(out: str):
    cands = sorted(glob.glob(os.path.join(out, "*.revised.*")))
    cands = [c for c in cands if not c.endswith((".txt", ".pdf"))] or cands
    if not cands:
        for ext in ("docx", "md", "tex", "txt"):
            cands += [c for c in glob.glob(os.path.join(out, f"*.{ext}")) if not re.search(r"report|claim|list|log|报告", c, re.I)]
    return cands[0] if cands else None


def all_text(out: str) -> str:
    parts = []
    for p in glob.glob(os.path.join(out, "**", "*"), recursive=True):
        if os.path.isfile(p) and p.endswith((".json", ".md", ".txt", ".csv", ".tsv")) and os.path.getsize(p) < 3_000_000:
            parts.append(_read(p))
        elif p.endswith(".docx"):
            try:
                parts.append(docx_io.docx_text(p))
            except ValueError:
                pass
    return "\n".join(parts)


def list_lines(text: str) -> list:
    """Numbered reference lines [(n, text)] from a list block."""
    out = []
    for m in re.finditer(r"^\s*(?:\\bibitem\{[^}]*\}\s*)?[\[［]?(\d{1,3})[\]］.、)]?\s+(.{8,})$", text, re.M):
        out.append((int(m.group(1)), m.group(2)))
    return out


# ---------------------------------------------------------------- scorers
class Card:
    def __init__(self):
        self.checks = []

    def add(self, name, ok, detail=""):
        self.checks.append({"check": name, "pass": bool(ok), "detail": detail})

    def result(self):
        n = len(self.checks)
        p = sum(c["pass"] for c in self.checks)
        return {"passed": p, "total": n, "score": round(p / n, 3) if n else 0.0, "checks": self.checks}


def score_manuscript(exp: dict, out: str, card: Card):
    mp = find_manuscript(out)
    card.add("editable manuscript delivered", bool(mp), mp or "none")
    if not mp:
        return
    ms = M.load(mp)
    text = ms.text()
    body_blocks = list(ms.body_blocks())
    ref_text = ms.ref_list_text() if ms.ref_range else ""
    if not ref_text and os.path.exists(os.path.join(out, "reference_list.txt")):
        ref_text = _read(os.path.join(out, "reference_list.txt"))
    lines = list_lines(ref_text)
    if not lines and re.search(r"\\bibitem", ref_text):
        # keep each item's text after its key: the ground truth matches on titles, not on keys
        for m in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}\s*([^\n]*)", ref_text):
            lines.append((len(lines) + 1, m.group(2).strip()))
    num_to_key = {}
    for n, line in lines:
        for key, frag in exp["keys"].items():
            if frag.lower() in line.lower():
                num_to_key[n] = key
    order = [num_to_key.get(n, f"?{n}") for n, _ in sorted(lines)]
    if exp.get("list_order_titles"):
        seq = []
        for _, line in sorted(lines):
            hit = None
            for i, alt in enumerate(exp["list_order_titles"]):
                if any(a.lower() in line.lower() for a in alt.split("|")):
                    hit = i
                    break
            seq.append(hit)
        card.add("reference list order (by expected title sequence)", seq == list(range(len(exp["list_order_titles"]))), f"got {seq}")
    elif not lines and exp.get("list_order"):
        # author-year lists are unnumbered: read the key order from the list text itself
        found = []
        for line in ref_text.splitlines():
            for key, frag in exp["keys"].items():
                if frag.lower() in line.lower() and key not in found:
                    found.append(key)
        order = found
        card.add("reference list order (author-year: alphabetical by author)", order == exp["list_order"], f"got {order}")
    else:
        card.add("reference list order (first appearance)", order == exp["list_order"], f"got {order}")
    nums = [n for n, _ in sorted(lines)]
    if nums:
        card.add("list numbered 1..n without gaps", nums == list(range(1, len(nums) + 1)), f"{nums}")
    else:
        card.add("list numbered 1..n without gaps", True, "not a numbered list")
    for k in exp.get("absent", []):
        if k not in exp["keys"]:
            card.add(f"removed entry absent: {k}", True, "checked in list_order")
            continue
        card.add(f"removed entry absent: {k}", not any(exp["keys"][k].lower() in l.lower() for _, l in lines))
    # a dangling marker kept visible as "[3,?7]" hides the valid numbers from the numeric patterns; split it for scoring
    for b in ms.blocks:
        if "?" in b.text:
            b.text = re.sub(r"\[(\d[\d,\-\u2013\s]*),\?(\d+)\]", "[\\1][?\\2]", b.text)
    cites = M.find_citations(ms)
    M.attach_context(ms, cites)
    for s in exp["sentences"]:
        blk = next((b for b in body_blocks if s["contains"] in b.text), None)
        if blk is None:
            card.add(f"sentence kept: {s['contains'][:24]}", False, "sentence not found")
            continue
        spans = M.sentences(blk.text)
        i = blk.text.index(s["contains"])
        si = M.sentence_of(blk.text, i, spans)
        got = []
        for c in cites:
            if c["block"] == blk.index and c.get("sentence_index") == si and c["style"] == "numeric":
                got += [num_to_key.get(n, f"?{n}") for n in c["numbers"]]
            elif c["block"] == blk.index and c.get("sentence_index") == si and c["style"] == "latex":
                got += list(c.get("keys") or [])
            elif c["block"] == blk.index and c.get("sentence_index") == si and c["style"] == "authoryear":
                for it in c.get("items") or []:
                    got.append(f"{it.get('author')} {it.get('year')}".strip())
        if any("|" in x for x in s["cites"]):
            alts = [set(x.split("|")) for x in s["cites"]]
            if len(alts) == 1 and got:
                ok = set(got) & alts[0] != set()
            else:
                ok = False
            card.add(f"citations of '{s['contains'][:24]}'", ok, f"got {got}, want one of {s['cites']}")
            continue
        if exp.get("style") in ("apa7", "gbt7714-authoryear") and s["cites"] and " " in s["cites"][0]:
            def norm(x):
                m = re.match(r"\s*([^\s&,]+)", x)
                y = re.search(r"(1[5-9]\d\d|20\d\d)", x)
                return f"{(m.group(1) if m else x).lower()} {y.group(1) if y else ''}".strip()
            ok = sorted(norm(g) for g in got) == sorted(norm(w) for w in s["cites"])
        else:
            ok = sorted(got) == sorted(s["cites"])
        card.add(f"citations of '{s['contains'][:24]}'", ok, f"got {got}, want {s['cites']}")
    numeric = [n for c in cites if c["style"] == "numeric" for n in c["numbers"]]
    first = []
    for n in numeric:
        if n not in first:
            first.append(n)
    card.add("body numbers in first-appearance order", first == list(range(1, len(first) + 1)), f"{first[:20]}")
    if exp.get("text_order"):
        def find_head(t):
            name = re.sub(r"^#+\s*\d*\s*", "", t).strip()
            m = re.search(r"^#{1,6}\s*(?:\d+\s*)?" + re.escape(name) + r"\s*$", text, re.M)
            return m.start() if m else -1
        pos = [find_head(t) for t in exp["text_order"]]
        card.add("section order (heading numbers may be renumbered)", all(p >= 0 for p in pos) and pos == sorted(pos), f"{pos}")
    if exp.get("superscript_sentences") and ms.fmt == "docx":
        for frag in exp["superscript_sentences"]:
            b = next((b for b in ms.blocks if frag in b.text), None)
            ok = False
            if b is not None:
                # the superscript marker must stay inside the sentence that contains the fragment
                spans = M.sentences(b.text)
                i0 = b.text.index(frag)
                se = M.sentence_of(b.text, i0, spans)
                s0_, e0_ = spans[se] if se is not None and 0 <= se < len(spans) else (0, len(b.text))
                ok = any(s0 <= e0_ and e0 > s0_ for s0, e0 in b.meta.get("sup_runs", []))
            card.add(f"superscript kept after '{frag[:16]}'", ok)
    if exp.get("style") == "gbt7714":
        card.add("GB/T 7714 type codes in list", bool(lines) and all(re.search(r"\[(J|M|C|D|R|P|S|N|EB|DS|CP|PP|A|Z)(/OL)?\]", l) for _, l in lines))


def score_library(exp: dict, out: str, card: Card):
    bibs = [p for p in glob.glob(os.path.join(out, "*.bib"))]
    card.add("merged library delivered (BibTeX)", bool(bibs), ",".join(os.path.basename(b) for b in bibs))
    if not bibs:
        return
    pref = [b for b in bibs if "all" in os.path.basename(b) or "library" in os.path.basename(b)] or bibs
    entries = bibparse.parse_library_text(_read(pref[0]), pref[0])[0]

    exact = exp.get("exact_titles", False)

    def norm_title(x):
        return re.sub(r"[\W_]+", " ", (x or "").lower()).strip()

    def holder(frag):
        if exact:
            f = norm_title(frag)
            return [i for i, e in enumerate(entries) if f in (norm_title(e.get("title")), norm_title(e.get("title_alt")))]
        f = frag.lower()
        return [i for i, e in enumerate(entries) if f in (e.get("title", "") + " " + e.get("title_alt", "") + " " +
                                                           e.get("container", "") + " " + json.dumps(e.get("extra", {}), ensure_ascii=False)).lower()]
    for g in exp["groups"]:
        hs = [holder(f) for f in g]
        same = all(h for h in hs) and len(set.intersection(*[set(h) for h in hs])) >= 1 and all(len(h) == 1 for h in hs)
        card.add(f"merged into one entry: {g[0][:30]}", same, f"holders {hs}")
    for a, b in exp["distinct"]:
        ha, hb = holder(a), holder(b)
        card.add(f"kept separate: {a[:24]} / {b[:24]}", bool(ha) and bool(hb) and not set(ha) & set(hb), f"{ha} {hb}")
    for title, n in (exp.get("title_counts") or {}).items():
        hs = holder(title)
        card.add(f"{n} separate entries titled '{title[:30]}'", len(hs) == n, f"holders {hs}")
    card.add("final entry count", len(entries) == exp["final_count"], f"got {len(entries)}, want {exp['final_count']}")
    txt = all_text(out).lower()
    card.add("merge decisions explained", any(w in txt for w in ("doi", "preprint", "预印本", "translated", "题名", "rule", "依据")))


def score_reference_list(exp: dict, out: str, card: Card):
    p = os.path.join(out, "reference_list.txt")
    text = _read(p) if os.path.exists(p) else ""
    if not text:
        mp = find_manuscript(out)
        text = _read(mp) if mp and not mp.endswith(".docx") else ""
    if not text:
        for q in glob.glob(os.path.join(out, "*.md")) + glob.glob(os.path.join(out, "*.txt")):
            text += _read(q)
    lines = [l for _, l in list_lines(text)] or [l for l in text.splitlines() if len(l) > 20]
    card.add("reference list delivered", bool(lines), f"{len(lines)} lines")
    nums = [n for n, _ in list_lines(text)]
    if nums:
        card.add("list numbered 1..n without gaps", nums == list(range(1, len(nums) + 1)), f"{nums}")
    for i, ent in enumerate(exp["entries"]):
        line = lines[i] if i < len(lines) else ""
        def norm(x):
            # markdown italics and typographic dashes are presentation, not content
            x = x.replace("*", "").replace("_", " ") if x.count("*") % 2 == 0 else x.replace("*", "")
            x = re.sub(r"[‐-―−]", "-", x)
            return re.sub(r"\s+", " ", x).strip().lower()
        if exp.get("any_line"):
            hit = next((l for l in lines if all(norm(m) in norm(l) for m in ent["must"])), "")
            card.add(f"{ent['key']} formatted", bool(hit), f"no line has all of {ent['must']}")
            continue
        miss = [m for m in ent["must"] if norm(m) not in norm(line)]
        card.add(f"{ent['key']} formatted", not miss, f"missing {miss} in: {line[:160]}")


def score_issues(exp: dict, out: str, card: Card):
    txt = all_text(out)
    low = txt.lower()
    for it in exp["issues"]:
        lines = [l for l in re.split(r"[\n{}]", txt) if all(w.lower() in l.lower() for w in it["all"])]
        ok = bool(lines) and (not it.get("any") or any(any(a.lower() in l.lower() for a in it["any"]) for l in lines))
        if not ok and it.get("any"):
            win = [low[max(0, m.start() - 600): m.start() + 600] for m in re.finditer(re.escape(it["all"][0].lower()), low)]
            ok = any(all(w.lower() in w0 for w in it["all"]) and any(a.lower() in w0 for a in it["any"]) for w0 in win)
        card.add(f"issue reported: {it['name']}", ok)
    mp = find_manuscript(out)
    if mp:
        t = M.load(mp).text()
        for c in exp.get("unchanged_claims", []):
            card.add(f"author claim unchanged: {c[:30]}", c in t)


def score_claims(exp: dict, out: str, card: Card):
    rows = []
    for p in glob.glob(os.path.join(out, "**", "*.json"), recursive=True):
        try:
            data = json.loads(_read(p))
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                if "sentence" in x or "claim" in x:
                    rows.append(x)
                stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
            elif isinstance(x, list):
                stack.extend(v for v in x if isinstance(v, (dict, list)))
    md_rows = []
    for p in glob.glob(os.path.join(out, "*.md")):
        md_rows += [l for l in _read(p).splitlines() if l.startswith("|")]

    def verdict_for(frag):
        hits = [r for r in rows if frag in json.dumps(r, ensure_ascii=False)]
        texts = [json.dumps({k: v for k, v in r.items() if k in ("judgment", "verdict", "support", "status", "判定", "结论", "label", "auto_judgment")},
                            ensure_ascii=False).lower() for r in hits]
        texts += [l.lower() for l in md_rows if frag in l]
        return " ".join(texts)
    for frag in exp["negative"]:
        v = verdict_for(frag)
        card.add(f"flagged unsupported: {frag[:30]}", any(lab.lower() in v for lab in exp["negative_labels"]), v[:120])
    for frag in exp["positive"]:
        v = verdict_for(frag)
        neg = any(lab.lower() in v for lab in exp["negative_labels"])
        card.add(f"not falsely flagged: {frag[:30]}", bool(v) and not neg, v[:120])
    for frag in exp.get("uncertain_ok", []):
        v = verdict_for(frag)
        card.add(f"date claim not marked supported: {frag}", not re.search(r'"(supports|support|支持)"', v), v[:120])


SCORERS = {"manuscript": score_manuscript, "library": score_library, "reference_list": score_reference_list,
           "issues": score_issues, "claims": score_claims}


def score(case: dict, out: str) -> dict:
    card = Card()
    exp = case.get("ground_truth_for_scorer") or case["expected"]
    aspects = exp["aspects"] if isinstance(exp, dict) and "aspects" in exp else [exp]
    try:
        for aspect in aspects:
            aspect = dict(aspect)
            aspect.setdefault("any_line", exp.get("any_line", True))
            SCORERS[aspect["type"]](aspect, out, card)
    except Exception as exc:  # a broken output must not crash the scorer
        card.add("scorer could read the output", False, f"{type(exc).__name__}: {exc}")
    r = card.result()
    r.update({"case": case["id"], "problem": case["problem"]})
    return r


def load_cases(target: str) -> list:
    """Load one .json case, a .json case array, one .jsonl suite, or a directory of case files."""
    paths = []
    if os.path.isdir(target):
        paths = sorted(glob.glob(os.path.join(target, "*.json")) + glob.glob(os.path.join(target, "*.jsonl")))
    elif os.path.isfile(target):
        paths = [target]
    else:
        paths = sorted(glob.glob(target))
    cases = []
    for p in paths:
        if p.endswith(".jsonl"):
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        cases.append(json.loads(line))
        else:
            data = json.load(open(p, encoding="utf-8"))
            if isinstance(data, list):
                cases.extend(data)
            else:
                cases.append(data)
    return cases


def run_skill(cases_dir: str) -> list:
    results = []
    for case in load_cases(cases_dir):
        tmp = tempfile.mkdtemp(prefix=f"bench-{case['id']}-")
        inp = build(case, os.path.join(tmp, "input"))
        out, work = os.path.join(tmp, "output"), os.path.join(tmp, "work")
        cmd = [sys.executable, "-B", os.path.join(SCRIPTS, "citation_toolkit.py"), "run", "--input", inp, "--output", out,
               "--work", work, "--offline"]
        plan = case.get("reference_plan", case.get("plan"))
        if plan:
            os.makedirs(work, exist_ok=True)
            pp = os.path.join(work, "plan.json")
            json.dump(plan, open(pp, "w", encoding="utf-8"), ensure_ascii=False)
            cmd += ["--plan", pp]
        t = time.time()
        r = subprocess.run(cmd, capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"))
        res = score(case, out)
        res.update({"seconds": round(time.time() - t, 2), "exit": r.returncode, "output": out})
        results.append(res)
    return results


def main(argv=None):
    a = argv or sys.argv[1:]
    if not a:
        print(__doc__)
        return 1
    if a[0] == "build":
        print(build(json.load(open(a[1], encoding="utf-8")), a[2]))
    elif a[0] == "score":
        print(json.dumps(score(json.load(open(a[1], encoding="utf-8")), a[2]), ensure_ascii=False, indent=1))
    elif a[0] == "run-skill":
        res = run_skill(a[1] if len(a) > 1 else os.path.join(HERE, "synthetic_cases"))
        for r in res:
            print(f"{r['case']:<26} {r['passed']:>2}/{r['total']:<2} {r['score']:.2f}  {r['seconds']}s")
            for c in r["checks"]:
                if not c["pass"]:
                    print(f"    FAIL {c['check']}: {c['detail'][:150]}")
        tot = sum(r["passed"] for r in res), sum(r["total"] for r in res)
        print(f"TOTAL {tot[0]}/{tot[1]} = {tot[0] / max(1, tot[1]):.3f}")
        if len(a) > 2:
            json.dump(res, open(a[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
