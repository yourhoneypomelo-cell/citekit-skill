#!/usr/bin/env python3
"""Check /app/output/result.json against /input/case.json.

Checks: result.json parses; case_id matches; every top-level output_contract field (and nested required keys
when the contract gives a JSON-schema-like 'required' list or a dict template) exists in result.json; status is
an allowed value; with --check-files, every artifact path in artifact_index/artifacts and every string value that
looks like an output path exists. Prints JSON and exits 0 when clean, 2 when problems were found, 3 when files
cannot be read.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.dont_write_bytecode = True

ALLOWED_STATUS = {"success", "success_with_warnings", "partial", "failed", "completed", "complete", "ok", "error"}


def _load(path):
    with open(path, "rb") as fh:
        data = fh.read()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return json.loads(data.decode(enc))
        except (UnicodeDecodeError, ValueError):
            continue
    raise ValueError(f"{path} is not valid JSON")


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from citekit.pipeline import contract_spec  # noqa: E402

TYPES = {"string": str, "array": list, "object": dict, "integer": int, "number": (int, float), "boolean": bool}


def _type_ok(val, t: str) -> bool:
    if t not in TYPES:
        return True
    if t in ("integer", "number") and isinstance(val, bool):
        return False
    return isinstance(val, TYPES[t])


def contract_fields(oc):
    """Return (top-level field names, {field: nested required keys}, {field: spec})."""
    spec = contract_spec(oc)
    names = [f["name"] for f in spec]
    nested = {f["name"]: [c["name"] for c in f["children"]] for f in spec if f["children"]}
    return names, nested, {f["name"]: f for f in spec}


def _paths_in(obj, out_dir: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "path" and isinstance(v, str) and v.strip() and len(v) < 400 and "\n" not in v:
                yield v
            else:
                yield from _paths_in(v, out_dir)
    elif isinstance(obj, list):
        for v in obj:
            yield from _paths_in(v, out_dir)
    elif isinstance(obj, str) and len(obj) < 400 and "\n" not in obj:
        norm = obj.replace("\\", "/")
        od = out_dir.replace("\\", "/").rstrip("/") if out_dir else ""
        if norm.startswith("/app/output/") or (od and norm.startswith(od + "/")):
            yield obj


def check(case_path, result_path, check_files=False):
    problems = []
    try:
        case = _load(case_path) if os.path.exists(case_path) else {}
    except ValueError as exc:
        return [f"case.json unreadable: {exc}"]
    try:
        res = _load(result_path)
    except (OSError, ValueError) as exc:
        return [f"result.json unreadable: {exc}"]
    if not isinstance(res, dict):
        return ["result.json is not an object"]
    cid = case.get("case_id") or case.get("id")
    if cid is not None and str(res.get("case_id")) != str(cid):
        problems.append(f"case_id mismatch: result {res.get('case_id')!r} vs case {cid!r}")
    if "case_id" not in res:
        problems.append("result.json has no case_id")
    names, nested, spec = contract_fields(case.get("output_contract"))
    for n in names:
        if n not in res:
            problems.append(f"missing output_contract field: {n}")
        elif res[n] is None:
            problems.append(f"output_contract field is null (fill it or explain in status): {n}")
        else:
            t = spec[n].get("type")
            if t in TYPES and not _type_ok(res[n], t):
                problems.append(f"field {n} should be {t}, got {type(res[n]).__name__}")
            if spec[n].get("enum") and res[n] not in spec[n]["enum"]:
                problems.append(f"field {n} value {res[n]!r} not in allowed {spec[n]['enum']}")
    for k, keys in nested.items():
        if isinstance(res.get(k), dict):
            child_specs = {c["name"]: c for c in spec[k].get("children", [])}
            for sub in keys:
                if sub not in res[k]:
                    problems.append(f"missing nested field {k}.{sub}")
                elif res[k][sub] is None:
                    problems.append(f"nested field {k}.{sub} is null")
                else:
                    ct = child_specs.get(sub, {}).get("type")
                    if ct in TYPES and not _type_ok(res[k][sub], ct):
                        problems.append(f"nested field {k}.{sub} should be {ct}, got {type(res[k][sub]).__name__}")
    oc = case.get("output_contract")
    if isinstance(oc, dict) and isinstance(oc.get("properties"), dict):
        for junk in ("type", "required", "properties"):
            if junk in res and junk not in oc["properties"]:
                problems.append(f"schema keyword '{junk}' copied into result.json as a field")
    st = res.get("status")
    enum = spec.get("status", {}).get("enum") if spec.get("status") else None
    if st is None:
        problems.append("status missing")
    elif not enum and isinstance(st, str) and st.lower() not in ALLOWED_STATUS:
        problems.append(f"unusual status value {st!r}")
    if check_files:
        out_dir = os.path.dirname(os.path.abspath(result_path))
        for p in set(_paths_in(res, out_dir)):
            cand = p if os.path.isabs(p) else os.path.join(out_dir, p)
            if not os.path.exists(cand):
                problems.append(f"referenced file does not exist: {p}")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--result", default="/app/output/result.json")
    ap.add_argument("--check-files", action="store_true")
    a = ap.parse_args(argv)
    problems = check(a.case, a.result, a.check_files)
    print(json.dumps({"ok": not problems, "problems": problems}, ensure_ascii=False, indent=2))
    if problems and any("unreadable" in p for p in problems):
        return 3
    return 0 if not problems else 2


if __name__ == "__main__":
    sys.exit(main())
