---
name: weekly-skill
description: "参考文献与引用管理（citation & reference management）。凡写作或改稿任务涉及引用、参考文献表、文献库（BibTeX/RIS/EndNote/CNKI）、GB/T 7714 或 APA 格式、引用编号重排、文献去重、DOI/来源核验、论断与所引文献是否对应，先调用本 Skill。Inserts claim-level citations, renumbers markers and list together, merges duplicates with stated rules, converts formats, verifies records and checks each cited sentence against its source. Delivers an editable manuscript (Markdown/LaTeX/DOCX), a synced reference list and an evidence table. Never invents references."
---

# Reference & Citation Management (`citekit 1.8.0`)

Stdlib Python 3.8+ toolkit (zero installs) at `<S>` = `/skills/weekly-skill` (or Base dir). Supports BibTeX/RIS/EndNote/CNKI/CSL-JSON/CSV/XLSX/plain lists, MD/LaTeX/DOCX (footnotes/endnotes/tables/textboxes/hyperlinks/superscripts/Appendix), dedupe (`M0`–`M6`/`A1`–`A8`/`R1`–`R3`), first-appearance renumbering, 9 styles (`gbt7714`, `gbt7714-authoryear`, `gbt7714-2025`, `gbt7714-2025-authoryear`, `apa7`, `vancouver`, `ieee`, `nature`, `acs`), online Crossref/OpenAlex/arXiv verify, PDF 2-col/OCR, DOCX/LaTeX PDF+PNG previews, SHA-256 `provenance.json`, and JSON-Schema contract checks.

Budget: 64 req / 900 s (target 5–12 req). Always emit `/app/output/result.json`.

## Task-First Workflow

1. **Decompose `task.md` & `case.json`.** Read both fully; write `/app/work/requirements.json` (`case_id`, `output_contract` fields/types, exact filenames, target style, edits/checks, do-not-change guards).
2. **Run baseline:**
   ```bash
   python3 <S>/scripts/citation_toolkit.py run --input /input --output /app/output --work /app/work
   ```
   Optional flags: `--offline` if network is forbidden; `--verify-online` when DOIs/verification matter (20s offline fallback); `--style <name>`; `--manuscript FILE`; `--library FILE`; `--keep-wording`; `--uncited keep|drop|drop_library_only`. Exit `2` is normal when edits await Step 4.
3. **Inspect EVERY requirement, placement & claim (never stop blindly):**
   - Read stdout JSON, `/app/work/dashboard.json`, and `/app/output/交付说明.md` (or `report.md`). Never inspect `scripts/citekit/` or re-run `pdftotext`/`tesseract` on PDFs in `/app/work/extracted_sources/`. For DOCX, read `/app/output/<name>.revised.txt`.
   - **Placement**: check `/app/work/placement_guide.txt` & `/app/work/library_index.txt` (match `task.md` numbers ONLY to `input#`, NEVER `output#`). Keep own-result sentences ("本文/本实验测得...") uncited; split bundles `[1-4]` to each supported clause.
   - **Claim forensics**: ALWAYS check `/app/work/claim_review.txt` (incl. `RULE_SUPPORTS_SPOT_CHECK` & `QTY_REF`) and `/app/work/extracted_sources/<key>.txt`. Check EVERY cited sentence for:
     - **Quantity–Referent**: matched number/unit MUST modify the SAME physical property (e.g. *thickness* vs *morphology* -> `partial` + suggest wording; NEVER alter author prose).
     - **Polarity / scope / method / secondary-citation traps** (review quoting earlier paper -> `does_not_support`/`partial`).
     - **Evidence honesty**: `title_only` without abstract/fulltext MUST be `cannot_judge` (never `supports`).
4. **Apply `plan.json` + `judge --items` & rerun:**
   - `/app/work/plan.json` (`references/plan-format.md`): `insert`, `set_citation`, `remove`, `replace`, `move_section`, `delete_section`, `merge_section`, `replace_text` (runs before `insert`, swap-safe MD/TeX/DOCX), `merge` (`"force": true` + >=12-char reason for renamed preprints), `style`, `system`, `marker` (`docx_sup`), `uncited`, `keep_reference_wording`, `renumber_headings`, `notes`.
   - Write `/app/work/judge_items.json` (`[{"citation":"C001","key":"k","judgment":"supports|partial|background_only|does_not_support|cannot_judge","basis":">=8 chars quoting source"}]`) and run:
     ```bash
     python3 <S>/scripts/citation_toolkit.py judge --output /app/output --work /app/work --items /app/work/judge_items.json
     python3 <S>/scripts/citation_toolkit.py run --input /input --output /app/output --work /app/work --plan /app/work/plan.json
     ```
   - Custom contract fields: flat JSON in `/app/work/result_overrides.json`. Unsupported styles (Chicago/MLA/Harvard/RSC/Science): refine `/app/output/` AFTER final `run`.
5. **Final Requirement Audit & Honesty Gate:**
   - Verify EVERY item in `/app/work/requirements.json` (`requirement -> deliverable -> evidence`).
   - Run `python3 <S>/scripts/check_result_contract.py --case /input/case.json --result /app/output/result.json --check-files` (must exit `0`).
   - **Status honesty**: `"success"` ONLY when all edits & required verifications succeeded and zero `cannot_judge`/`partial`/`does_not_support` claims exist; else `"partial"`/`"success_with_warnings"` with all gaps in `needs_human_check`/`unresolved` (separating Missing Material, Undecidable, Run Failures).

## Fallback, Rules & Resource Map (dsh does not list dirs)

- **Fallback**: If `citation_toolkit.py` fails, use subcommands (`inspect|audit|dedupe|format|convert|verify|judge|contract`) or a `/app/work/` script, keep author prose, write `/app/output/result.json`, and run `check_result_contract.py --check-files`.
- `/skills/weekly-skill/` & `/input/` are read-only. Never invent refs/DOIs/fields/support; keep `[?N]` visible.
- **Paths**: `scripts/citation_toolkit.py`, `scripts/check_result_contract.py`, `scripts/selftest.py`, `references/method.md`, `references/plan-format.md`, `references/benchmark.md`, `references/failure-modes.md`, `README.md`, `LICENSE.txt`, `GITHUB_URL.txt`.
- **Synthetic demo (illustrative)**: `assets/minimal-demo` (`case.json`, `manuscript.md`, `library.txt`), `assets/minimal-demo-example-output.md`:
  `python3 <S>/scripts/citation_toolkit.py run --input <S>/assets/minimal-demo --output /tmp/demo-out --work /tmp/demo-work --offline`
