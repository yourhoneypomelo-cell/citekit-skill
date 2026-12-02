#!/usr/bin/env python3
"""Self-test shipped with the Skill: runs the minimal demo and the six benchmark cases offline and checks the results.

  python3 /skills/weekly-skill/scripts/selftest.py

Prints one line per check and exits 0 when all pass. Takes about 15 seconds. Uses only the standard library.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(SKILL, "benchmark"))


def compile_all():
    import py_compile
    bad = []
    for dp, _, fn in os.walk(SKILL):
        for f in fn:
            if f.endswith(".py"):
                try:
                    py_compile.compile(os.path.join(dp, f), doraise=True, cfile=os.path.join(tempfile.gettempdir(), "citekit_pyc"))
                except py_compile.PyCompileError as exc:
                    bad.append(f"{f}: {exc.msg.strip().splitlines()[-1]}")
    return bad


def main():
    fails = 0
    bad = compile_all()
    print(("PASS " if not bad else "FAIL ") + "every .py file compiles" + ("" if not bad else ": " + "; ".join(bad)))
    if bad:
        return 1
    tmp = tempfile.mkdtemp(prefix="citekit-selftest-")
    out, work = os.path.join(tmp, "out"), os.path.join(tmp, "work")
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "citation_toolkit.py"), "run", "--input",
                        os.path.join(SKILL, "assets", "minimal-demo"), "--output", out, "--work", work, "--offline"],
                       capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    text = open(os.path.join(out, "manuscript.revised.md"), encoding="utf-8").read()
    body = text.split("## 参考文献")[0]
    seq = [int(n) for g in re.findall(r"\[([\d,–\-]+)\]", body) for n in re.findall(r"\d+", g)]
    first = list(dict.fromkeys(seq))
    checks = [
        ("demo: result.json final", res.get("final") is True),
        ("demo: body numbers in first-appearance order", first == list(range(1, len(first) + 1))),
        ("demo: dangling [7] kept visible", "[?7]" in body),
        ("demo: two duplicate groups merged", (res.get("dedupe_summary") or {}).get("groups_merged") == 2),
        ("demo: report written", os.path.exists(os.path.join(out, "报告.md"))),
        ("demo: contract fields filled", all(res.get(k) not in (None, "") for k in (res.get("output_contract") or {}))),
    ]
    import score_case
    bench = score_case.run_skill(os.path.join(SKILL, "benchmark", "synthetic_cases"))
    for b in bench:
        checks.append((f"benchmark {b['case']}: {b['passed']}/{b['total']}", b["passed"] == b["total"]))
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
        fails += 0 if ok else 1
    print(f"{len(checks) - fails}/{len(checks)} checks passed")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
