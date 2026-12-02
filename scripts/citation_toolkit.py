#!/usr/bin/env python3
"""citation_toolkit.py: citekit command line. Standard library only; Python 3.8+.

  run       whole case: /input -> /app/output (result.json written first, then every artifact)
  inspect   discovery + citation system + audit, read only (JSON to stdout)
  audit     audit one manuscript against one library
  dedupe    explainable duplicate groups for a library
  format    format a library in a target style (gbt7714, gbt7714-authoryear, gbt7714-2025, gbt7714-2025-authoryear, apa7, vancouver, ieee, nature, acs)
  convert   convert a library between bibtex / ris / json / enw
  verify    DOI / Crossref check of a library
  judge     record agent claim-support judgments in work/judgments.json
  contract  check result.json against case.json output_contract

Exit codes: 0 ok, 1 usage error, 2 checks failed, 3 input could not be read or parsed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from citekit import bibparse, dedupe, discover, manuscript as M, ops, pipeline, styles, verify  # noqa: E402


def _out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2, default=str) + "\n")


def _load_lib(paths):
    entries, issues = [], []
    for p in paths or []:
        try:
            es, iss, fmt = bibparse.parse_library_file(p)
        except OSError as exc:
            print(f"cannot read {p}: {exc}", file=sys.stderr)
            sys.exit(3)
        entries += es
        issues += iss
    return entries, issues


def _next_actions(res: dict, contract_ok: bool, failed_ops: list) -> list:
    acts = []
    if res.get("run_failures") or str(res.get("status") or "").lower() == "failed":
        acts.append("FIX_RUN_FAILURES")
    if failed_ops:
        acts.append("FIX_FAILED_PLAN_OPS")
    aa = res.get("audit_after") or {}
    if aa.get("passed") is False:
        non_actionable = {"dangling_citation", "invalid_doi"}
        actionable = [e for e in (aa.get("errors") or []) if e.get("code") not in non_actionable]
        if actionable or not (aa.get("errors") or []):
            acts.append("FIX_AUDIT_ERRORS")
    for r in res.get("status_reasons") or []:
        if "no plan was applied" in r:
            acts.append("WRITE_PLAN")
    already_acted = bool(
        (res.get("plan_operations") or {}).get("done")
        or res.get("agent_notes")
        or res.get("agent_judgments_applied")
    )
    if res.get("ambiguous_merges") and not already_acted:
        acts.append("REVIEW_AMBIGUOUS_MERGES")
    cs = res.get("claim_screen") or {}
    ev_levels = cs.get("evidence_levels") or {}
    has_real_evidence = any(ev_levels.get(lv, 0) > 0 for lv in ("fulltext", "abstract", "agent_source"))
    if cs.get("unjudged_does_not_support"):
        acts.append("JUDGE_CLAIMS")
    elif (cs.get("requested") and (has_real_evidence or res.get("unmatched_sources"))
          and (cs.get("to_review") or (cs.get("judged_by_agent", 0) == 0 and cs.get("links", 0) > 0))):
        acts.append("JUDGE_CLAIMS")
    if res.get("stale_crossrefs"):
        acts.append("UPDATE_STALE_CROSSREFS")
    pg = res.get("placement_guide") or {}
    if pg.get("bundled_paragraphs") and not already_acted:
        acts.append("SPLIT_BUNDLED_CITATIONS")
    if res.get("unmatched_sources") and not already_acted:
        acts.append("CHECK_UNMATCHED_SOURCES")
    if (res.get("style") or {}).get("native_supported") is False:
        acts.append("POSTPROCESS_UNSUPPORTED_STYLE")
    if not contract_ok:
        acts.append("FIX_CONTRACT_ISSUES")
    if not acts:
        acts.append("READY_TO_FINISH")
    return list(dict.fromkeys(acts))


def cmd_run(a):
    res = pipeline.run_case(input_dir=a.input, output_dir=a.output, work_dir=a.work, plan_path=a.plan, style=a.style,
                            offline=True if a.offline else None, keep_original_refs=a.keep_wording or None,
                            uncited=a.uncited, verify_budget=a.verify_budget, marker=a.marker,
                            override={"manuscript": a.manuscript or [], "library": a.library or []},
                            keep_existing_outputs=a.keep_existing_outputs, verify_online=a.verify_online)
    from check_result_contract import check as _check_contract
    c_probs = _check_contract(os.path.join(a.input, "case.json"), os.path.join(a.output, "result.json"), check_files=True)
    contract_check = {"ok": not c_probs, "problems": c_probs[:10]}
    failed_ops = (res.get("plan_operations") or {}).get("failed") or []
    art_idx = res.get("artifact_index") or {}
    key_files = {k: art_idx[k]["path"] for k in ("manuscript", "report", "reference_list", "provenance", "preview_html", "preview_pdf")
                 if k in art_idx}
    key_files["result"] = os.path.join(os.path.abspath(a.output), "result.json")
    cr_path = os.path.join(os.path.abspath(a.work), "claim_review.txt")
    if os.path.exists(cr_path):
        key_files["claim_review"] = cr_path
    li_path = os.path.join(os.path.abspath(a.work), "library_index.txt")
    if os.path.exists(li_path):
        key_files["library_index"] = li_path
    pg_path = os.path.join(os.path.abspath(a.work), "placement_guide.txt")
    if os.path.exists(pg_path):
        key_files["placement_guide"] = pg_path
    ext_dir = os.path.join(os.path.abspath(a.work), "extracted_sources")
    if os.path.isdir(ext_dir) and os.listdir(ext_dir):
        key_files["extracted_sources_dir"] = ext_dir
    next_acts = _next_actions(res, contract_check["ok"], failed_ops)
    # Top-load decision-critical fields (lines 1-20) so output is compact and never truncated
    brief = {
        "status": res.get("status"),
        "contract_check": contract_check,
        "next_actions": next_acts,
    }
    if failed_ops:
        brief["FAILED_PLAN_OPERATIONS"] = [{k: x.get(k) for k in ("op", "anchor", "detail")} for x in failed_ops]
    if res.get("status_reasons"):
        brief["status_reasons"] = res["status_reasons"]
    if res.get("problems"):
        brief["top_problems"] = [
            f"[{p.get('type')}] {str(p.get('detail') or '')[:140]}" for p in res["problems"][:8]
        ]
    for k in ("case_id", "citation_system", "style", "numbering", "dedupe_summary",
              "verification_summary", "claim_screen", "placement_guide", "preview", "runtime_seconds"):
        brief[k] = res.get(k)
    if res.get("stale_crossrefs"):
        brief["stale_crossrefs"] = res["stale_crossrefs"][:12]
    brief["audit_before_errors"] = (res.get("audit_before") or {}).get("counts", {}).get("error")
    brief["audit_after"] = {k: (res.get("audit_after") or {}).get(k) for k in ("passed", "counts")}
    brief["problems"] = len(res.get("problems", []))
    if res.get("manuscript_headings"):
        brief["headings"] = res["manuscript_headings"][:25]
    if res.get("ambiguous_merges"):
        brief["ambiguous_merges"] = res["ambiguous_merges"][:8]
    if res.get("unmatched_sources"):
        brief["unmatched_sources"] = res["unmatched_sources"][:10]
    lib_idx = sorted(
        res.get("library_index") or [],
        key=lambda x: (
            0 if str(x.get("old_number") or "").isdigit() else 1,
            int(x["old_number"]) if str(x.get("old_number") or "").isdigit() else 999999,
            str(x.get("key") or ""),
        ),
    )
    if len(lib_idx) <= 35:
        brief["library_summary"] = [
            f"{x.get('key')} | "
            + ("removed" if x.get("removed")
               else f"merged->{x['merged_into']}" if x.get("merged_into")
               else (f"in#{x.get('old_number') or '-'}->out#{x.get('new_number') or '-'}"
                     if (x.get("old_number") or x.get("new_number")) else "uncited"))
            + f" | {x.get('first_author','')} {x.get('year','')} | {(x.get('title') or '')[:42]}"
            for x in lib_idx
        ]
    else:
        brief["library_summary"] = f"{len(lib_idx)} entries — read {li_path}"
    brief["key_files"] = key_files
    try:
        pipeline.write_json(os.path.join(a.work, "dashboard.json"), brief)
    except OSError:
        pass
    _out(brief)
    eff_status = str(res.get("status_detail") or res.get("status") or "").lower()
    return 0 if (contract_check["ok"] and eff_status in ("success", "success_with_warnings", "completed", "complete", "ok")) else 2


def cmd_inspect(a):
    task = pipeline.read_text(a.task) if a.task and os.path.exists(a.task) else ""
    if not task:
        t = os.path.join(a.input, "task.md")
        task = pipeline.read_text(t) if os.path.exists(t) else ""
    found = discover.discover(a.input, task)
    out = {"case_keys": list(found["case"].keys()) if isinstance(found["case"], dict) else [],
           "output_contract": found["options"].get("output_contract"), "decisions": found["decisions"],
           "files": [{k: f.get(k) for k in ("path", "kind", "size", "lib_format", "citation_markers")} for f in found["files"]],
           "options": {k: v for k, v in found["options"].items() if k != "output_contract"}}
    if found["manuscripts"]:
        ms = M.load(found["manuscripts"][0])
        lib, _ = _load_lib(found["libraries"])
        corpus, info = ops.build_corpus(ms, lib, [])
        cites = M.find_citations(ms)
        M.attach_context(ms, cites)
        li = ops.link(ms, corpus, cites)
        au = ops.audit(ms, corpus, cites, li)
        out["manuscript"] = {"path": ms.path, "format": ms.fmt, "blocks": len(ms.blocks), "reference_list_blocks": ms.ref_range,
                             "sections": sorted({b.section for b in ms.blocks if b.section})[:40]}
        out["citation_system"] = li
        out["audit_counts"] = au["counts"]
        out["audit_errors"] = [f for f in au["findings"] if f["severity"] == "error"][:25]
        out["uncited_claim_candidates"] = au["uncited_claim_candidates"][:25]
        out["list_matches"] = info.get("list_matches", [])[:60]
    _out(out)
    return 0


def cmd_audit(a):
    ms = M.load(a.manuscript)
    lib, issues = _load_lib(a.library)
    corpus, info = ops.build_corpus(ms, lib, issues)
    cites = M.find_citations(ms)
    M.attach_context(ms, cites)
    li = ops.link(ms, corpus, cites)
    rep = ops.audit(ms, corpus, cites, li)
    rep["parse_issues"] = issues
    if a.report:
        pipeline.write_json(a.report, rep)
    _out({"passed": rep["passed"], "counts": rep["counts"], "report": a.report})
    return 0 if rep["passed"] else 2


def cmd_dedupe(a):
    lib, _ = _load_lib(a.library)
    res = dedupe.dedupe(lib)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(styles.to_bibtex(res["entries"]))
    rep = {"groups": res["groups"], "ambiguous": res["ambiguous"], "related": res["related"], "key_map": res["key_map"]}
    if a.report:
        pipeline.write_json(a.report, rep)
    _out({"entries_in": len(lib), "entries_out": len(res["entries"]), "groups": len(res["groups"]),
          "ambiguous": len(res["ambiguous"]), "report": a.report})
    return 0


def cmd_format(a):
    lib, _ = _load_lib(a.library)
    st = styles.resolve_style(a.style)
    if st in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear"):
        styles.assign_year_suffixes(lib)
        lib = sorted(lib, key=styles.apa_sort_key)
        lines = [styles.format_entry(e, a.style) for e in lib]
        text = "\n".join(lines)
    else:
        lines = [styles.format_entry(e, a.style) for e in lib]
        if st == "nature":
            text = "\n".join(f"{i}. {l}" for i, l in enumerate(lines, 1))
        elif st == "acs":
            text = "\n".join(f"({i}) {l}" for i, l in enumerate(lines, 1))
        else:
            text = "\n".join(f"[{i}] {l}" for i, l in enumerate(lines, 1))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0


def cmd_convert(a):
    lib, _ = _load_lib(a.library)
    w = styles.WRITERS.get(a.to)
    if not w:
        print(f"unknown target {a.to}; use one of {sorted(styles.WRITERS)}", file=sys.stderr)
        return 1
    text = w(lib)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


def cmd_verify(a):
    lib, _ = _load_lib(a.library)
    online = (not a.offline) and verify.network_available()
    rows = verify.verify_entries(lib, online=online, budget_s=a.budget)
    if a.report:
        pipeline.write_json(a.report, rows)
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    _out({"online": online, "counts": counts, "report": a.report})
    return 0


def cmd_judge(a):
    """Record agent judgments in work/judgments.json; the next run merges them into claim_check and report."""
    allowed = {"supports", "partial", "background_only", "does_not_support", "cannot_judge"}
    jp = os.path.join(a.work, "judgments.json")
    raw_existing = json.loads(pipeline.read_text(jp)) if os.path.exists(jp) else []
    if isinstance(raw_existing, dict):
        data = raw_existing.get("items") or raw_existing.get("judgments") or raw_existing.get("rows") or [raw_existing]
        if not isinstance(data, list):
            data = []
    elif isinstance(raw_existing, list):
        data = raw_existing
    else:
        data = []
    cc_path = os.path.join(a.output, "claim_check.json")
    rows = json.loads(pipeline.read_text(cc_path))["rows"] if os.path.exists(cc_path) else []
    by_cid = {}
    for r in rows:
        by_cid.setdefault(r["citation"], []).append(r)
    raw_items = json.loads(pipeline.read_text(a.items)) if a.items else []
    if isinstance(raw_items, dict):
        unwrapped = next((raw_items[k] for k in ("items", "judgments", "rows") if isinstance(raw_items.get(k), list)), None)
        items = unwrapped if unwrapped is not None else [raw_items]
    elif isinstance(raw_items, list):
        items = raw_items
    else:
        items = []
    if a.citation:
        items.append({"citation": a.citation, "key": a.key, "judgment": a.judgment, "basis": a.basis,
                      **({"evidence_file": a.evidence_file} if getattr(a, "evidence_file", None) else {})})
    added, errors = 0, []
    for it in items:
        if not isinstance(it, dict):
            errors.append(f"item must be a JSON object, got {type(it).__name__}")
            continue
        if it.get("judgment") not in allowed:
            errors.append(f"{it.get('citation')}: judgment must be one of {sorted(allowed)}")
            continue
        basis = (it.get("basis") or "").strip()
        if len(basis) < 8:
            errors.append(f"{it.get('citation')}: basis is required and must name the evidence (at least 8 characters)")
            continue
        cid = str(it.get("citation") or "").strip()
        cand = by_cid.get(cid, []) if cid else list(rows)
        if not cand and cid:
            cand = by_cid.get(cid.upper(), [])
        if it.get("key"):
            want_k = str(it["key"]).strip().lower().lstrip("#[［").rstrip("]］")
            cand = [r for r in cand if str(r["key"]).lower() == want_k or str(r.get("number", "")) == want_k]
        elif not cid:
            cand = []
        if not cand:
            avail = [f"{r['citation']}/{r['key']}" for r in rows[:12]]
            errors.append(f"{it.get('citation')}/{it.get('key') or '*'}: no such row in claim_check.json; available: {avail}")
            continue
        ev_file = (it.get("evidence_file") or getattr(a, "evidence_file", None) or "").strip()
        ev_abs, ev_err = pipeline.Run.validate_evidence_file(ev_file, out_dir=a.output) if ev_file else ("", "")
        has_ev_file = bool(ev_abs and len(basis) >= 12)
        if it["judgment"] == "supports" and any(r["evidence_level"] == "title_only" and r.get("claim_quantities") for r in cand):
            if not has_ev_file:
                why = f" ({ev_err})" if ev_err else (" (basis must be >=12 chars with evidence_file)" if ev_abs else "")
                errors.append(f"{it.get('citation')}: 'supports' refused{why}: only the title is available and the sentence states "
                              f"{', '.join(cand[0].get('claim_quantities') or [])}; use partial/cannot_judge, or pass "
                              f"--evidence-file <readable_source_path> (or JSON 'evidence_file') with a >=12-char basis")
                continue
        for r in cand:
            data = [d for d in data if not (d.get("sentence_key") == r["sentence_key"] and d.get("key") == r["key"])]
            rec = {"citation": r["citation"], "key": r["key"], "sentence_key": r["sentence_key"],
                   "judgment": it["judgment"], "basis": basis}
            if has_ev_file:
                rec["evidence_file"] = ev_abs
                if r["evidence_level"] == "title_only":
                    r["evidence_level"] = "agent_source"
                r["evidence_file"] = ev_abs
            data.append(rec)
            r["judgment"], r["judgment_basis"], r["judged_by"] = it["judgment"], basis, "agent"
            added += 1
    os.makedirs(a.work, exist_ok=True)
    pipeline.write_json(jp, data)
    if rows:
        cc = json.loads(pipeline.read_text(cc_path))
        cc["rows"] = rows
        pipeline.write_json(cc_path, cc)
    _out({"recorded": added, "total_judgments": len(data), "errors": errors, "file": jp,
          "note": "saved to work/judgments.json; rerun 'citation_toolkit.py run' so claim_check.md, report, and result.json reflect these judgments"})
    return 0 if not errors else 2


def cmd_contract(a):
    from check_result_contract import check
    problems = check(a.case, a.result, a.check_files)
    _out({"ok": not problems, "problems": problems})
    return 0 if not problems else 2


def main(argv=None):
    p = argparse.ArgumentParser(prog="citation_toolkit.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--input", default="/input")
    r.add_argument("--output", default="/app/output")
    r.add_argument("--work", default="/app/work")
    r.add_argument("--plan", help="plan.json with insert/remove/replace/merge/move_section operations")
    r.add_argument("--style", help="target style; default from case/task, else by citation system")
    r.add_argument("--marker", help="force numeric marker form: bracket | docx_sup | sup_html | sup_caret | unicode_sup | fullwidth")
    r.add_argument("--offline", action="store_true")
    r.add_argument("--verify-online", action="store_true", help="force online Crossref/DOI lookup even when task.md does not request verification")
    r.add_argument("--keep-wording", action="store_true", help="keep original reference wording, only renumber")
    r.add_argument("--uncited", default=None, choices=["keep", "drop", "drop_library_only"])
    r.add_argument("--verify-budget", type=float, default=45.0)
    r.add_argument("--manuscript", action="append", help="use this file as the manuscript (overrides discovery)")
    r.add_argument("--library", action="append", help="use this file as a library; repeat for several (overrides discovery)")
    r.add_argument("--keep-existing-outputs", action="store_true", help="keep other manuscripts' revised outputs in --output")
    r.set_defaults(fn=cmd_run)
    i = sub.add_parser("inspect")
    i.add_argument("--input", default="/input")
    i.add_argument("--task")
    i.set_defaults(fn=cmd_inspect)
    au = sub.add_parser("audit")
    au.add_argument("--manuscript", required=True)
    au.add_argument("--library", nargs="*")
    au.add_argument("--report")
    au.set_defaults(fn=cmd_audit)
    d = sub.add_parser("dedupe")
    d.add_argument("--library", nargs="+", required=True)
    d.add_argument("--out")
    d.add_argument("--report")
    d.set_defaults(fn=cmd_dedupe)
    f = sub.add_parser("format")
    f.add_argument("--library", nargs="+", required=True)
    f.add_argument("--style", default="gbt7714")
    f.add_argument("--out")
    f.set_defaults(fn=cmd_format)
    c = sub.add_parser("convert")
    c.add_argument("--library", nargs="+", required=True)
    c.add_argument("--to", required=True)
    c.add_argument("--out")
    c.set_defaults(fn=cmd_convert)
    v = sub.add_parser("verify")
    v.add_argument("--library", nargs="+", required=True)
    v.add_argument("--report")
    v.add_argument("--offline", action="store_true")
    v.add_argument("--budget", type=float, default=45.0)
    v.set_defaults(fn=cmd_verify)
    j = sub.add_parser("judge", help="record claim judgments (kept across reruns)")
    j.add_argument("--output", default="/app/output")
    j.add_argument("--work", default="/app/work")
    j.add_argument("--items", help="JSON file: [{citation, key?, judgment, basis}]")
    j.add_argument("--citation")
    j.add_argument("--key")
    j.add_argument("--judgment")
    j.add_argument("--basis", default="")
    j.add_argument("--evidence-file", help="existing local file path supporting a verified claim on title_only entries")
    j.set_defaults(fn=cmd_judge)
    k = sub.add_parser("contract")
    k.add_argument("--case", default="/input/case.json")
    k.add_argument("--result", default="/app/output/result.json")
    k.add_argument("--check-files", action="store_true")
    k.set_defaults(fn=cmd_contract)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except (ValueError, OSError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
