---
name: weekly-skill
description: "参考文献与引用管理 (reference and citation management). Revise a manuscript's citations against its reference library and deliver an editable manuscript with a synchronized, formatted reference list and SHA-256 provenance. Renumbers by first appearance across body, captions, tables, footnotes, endnotes, appendix, ranges and Word superscripts; inserts, removes, splits and replaces citations; merges duplicates with stated rules (DOI, ISBN, preprint, bilingual CN/EN); converts BibTeX/RIS/EndNote/CNKI/CSL-JSON/CSV/XLSX to GB/T 7714-2015/2025 (numeric & author-year), APA 7, IEEE, Vancouver, Nature or ACS; checks Crossref/OpenAlex/arXiv and cited claims against PDFs (with OCR fallback). Markdown, LaTeX, DOCX, text, or libraries only. Never invents fields or support."
---

# Reference and citation management (`citekit 1.6.0`)

A deterministic stdlib-only toolkit under `/skills/weekly-skill/` (Python 3.8+, nothing to install) handles all
mechanical citation work: input discovery (incl. CSV/TSV/XLSX libraries), multi-format parsing, audit, explainable
deduplication (`M0`–`M6`, `A1`–`A8`, `R1`–`R3`), section move/delete/merge + swap-safe prose cross-ref replacement
(`replace_text`), citation bundle splitting (`set_citation`), first-appearance renumbering across body/tables/captions/
footnotes/endnotes/appendix/textboxes (incl. Word `<mc:Fallback>` sync & `marker: docx_sup`), APA 7 & GB/T 7714
author–year `2020a/b` suffix sync + numeric↔author-year conversion, 9 built-in styles, DOI/Crossref/OpenAlex/arXiv
verification, PDF two-column reading-order & OCR extraction (cached in `/app/work/extracted_sources/`), PDF/PNG
previews, SHA-256 `provenance.json`, reports, and strict JSON-Schema `output_contract` validation. **You** handle
semantic judgment: placement, ambiguous merges, claim-to-source verification, and custom requirements beyond built-in
styles.

Budget: ~64 requests / 900 s. Most cases finish in **1–2 toolkit runs (5–12 requests)**. Step 1 writes a complete,
honest `result.json` immediately; never finish without `/app/output/result.json`.

## Workflow (1–2 runs, fast & bounded)

1. **Read task & run baseline immediately.** Read `/input/case.json` and `/input/task.md` completely (note `case_id`,
   every `output_contract` field/type, any **exact required output filenames**, target style, requested edits, and "do
   not change" constraints), then run:
   ```bash
   python3 /skills/weekly-skill/scripts/citation_toolkit.py run \
     --input /input --output /app/output --work /app/work
   ```
   Optional flags (only when needed): `--offline` if network is forbidden; `--verify-online` to force lookup when
   `task.md` does not name verification; `--manuscript FILE` / `--library FILE` (repeatable) to override discovery;
   `--style gbt7714|gbt7714-authoryear|gbt7714-2025|gbt7714-2025-authoryear|apa7|vancouver|ieee|nature|acs`,
   `--keep-wording`, `--uncited keep|drop|drop_library_only` (CLI overrides `plan.json`).
   **Do NOT pipe stdout through `| head`** — stdout is compact and puts `status`, `contract_check`, and `next_actions`
   in the first 18 lines (full snapshot saved in `/app/work/dashboard.json`). Exit code `2` (`status: "partial"`,
   reason "no plan was applied") on baseline is normal when edits await Step 3.

2. **Inspect dashboard & batch all semantic decisions.** Read the stdout JSON (`status`, `contract_check`,
   `next_actions`, `headings`, `library_summary`, `ambiguous_merges`, `stale_crossrefs`, `placement_guide`,
   `top_problems`, `unmatched_sources`) and `/app/output/报告.md` (or `report.md`). **Never inspect `scripts/citekit/`
   or `benchmark/`, and never re-run `pdftotext`/`tesseract` on PDFs already extracted in `/app/work/extracted_sources/`.**

   | Condition | Action (batch everything needed before Step 3) |
   | --- | --- |
   | `contract_check.ok` is `true`, `next_actions` is `["READY_TO_FINISH"]` (or only `REVIEW_AMBIGUOUS_MERGES` for pairs you confirmed stay separate), and every task item is satisfied in `报告.md` / revised outputs | **STOP NOW — skip Step 3 and summarize concisely.** Do NOT run ad-hoc XML/regex post-audits on what `audit_after` already verified! |
   | Task asks to insert/remove/replace/split citations, move/delete/merge sections, update `stale_crossrefs`, convert marker style (`marker: docx_sup`) or system (`system: authoryear\|numeric`), merge an ambiguous pair, or log notes | Read `/app/work/placement_guide.txt` first when placement or bundle splitting (`SPLIT_BUNDLED_CITATIONS`) is needed; write `/app/work/plan.json` (keys below; full spec in `references/plan-format.md`) |
   | Task asks for claim/source checking (`论断/来源对应`) OR any row is rule-marked `does_not_support` | Read `/app/work/claim_review.txt` (includes fulltext/OCR salient passages + `semantic_risks` + `RULE_SUPPORTS_SPOT_CHECK`; read `/app/work/extracted_sources/<key>.txt` only if more context is needed); write `/app/work/judge_items.json` and run `judge --items` |
   | No manuscript exists in `/input/` AND `task.md` asks to draft a new section/summary from `/input/` materials | Read `/app/work/extracted_sources/*.txt` and `/app/work/library_index.txt`; write the grounded draft to `/app/work/draft.md` using ONLY verified facts, then pass `--manuscript /app/work/draft.md` in Step 3 |
   | `task.md` names exact output filenames beyond defaults, OR a custom `output_contract` field needs an explicit value | Copy/map the matching `/app/output/` artifact to the exact filename if needed and write `/app/work/result_overrides.json` as a flat JSON object `{"field_name": value}` (auto-loaded on rerun; overrides top-level `result.json` fields after autofill; never inspect `pipeline.py`) |

3. **Apply `plan.json` / `judgments` & run final pass** (skip if Step 2 said STOP):
   - **`/app/work/plan.json`** (copy `key` verbatim from `library_summary` / `/app/work/library_index.txt` and headings
     from `headings`; match numbers mentioned in `task.md` ONLY against `input#`, NEVER `output#`; never put
     `judgments` inside `plan.json`; note **`replace_text` runs BEFORE `insert`**, so anchors must match post-`replace_text` wording):
     - `insert`: `[{"anchor": "<10-60 chars>", "refs": ["<key|#old|Author Year>"], "position": "sentence_end|after_anchor", "reason": "..."}]` (auto-replaces explicit `[?]`/`[cite]`/`[待引用]`/`【待补引】` placeholders in that sentence)
     - `set_citation`: `[{"citation": "C001", "refs": ["k1","k2"], "reason": "..."}]` (trim/split a bundled `[1-4]` marker — list ONLY the refs that STAY at `C001`, or `"refs": []` to delete just that marker)
     - `remove`: `[{"ref": "<key|#old>", "reason": "..."}]` · `replace`: `[{"from": ..., "to": ..., "sentence_contains": "..."}]`
     - `move_section`: `[{"heading": "3 结果", "before": "2 实验"}]` · `delete_section`: `[{"heading": "4 讨论"}]` · `merge_section`: `[{"source": "3.2 讨论", "into": "3.1 结果"}]`
     - `replace_text`: `[{"old": "见第3节", "new": "见第2节"}, {"old": "如第2节所述", "new": "如第3节所述"}]` (swap-safe across MD/TXT/LaTeX/DOCX — never manually unzip `.docx`!)
     - `merge`: `[{"keep": "<key>", "drop": "<key>", "reason": "..."}]` (add `"force": true` with ≥12-char reason ONLY for verified renamed preprints/cross-script pairs)
     - Switches: `style`, `system` (`numeric`|`authoryear`|`latex`|`pandoc`|`footnote`), `marker` (`bracket`|`docx_sup`|`sup_html`|`sup_caret`|`unicode_sup`|`fullwidth`), `uncited` (`drop_library_only`|`keep`|`drop`), `keep_reference_wording` (`true` keeps original reference entry text verbatim while renumbering), `unify_system`, `renumber_headings`, `notes`.
   - **Claim judgments**: write `[{"citation": "C005", "key": "smith2020", "judgment": "does_not_support", "basis": "<>=8 chars citing concrete evidence>"}]` to `/app/work/judge_items.json`, then run:
     ```bash
     python3 /skills/weekly-skill/scripts/citation_toolkit.py judge \
       --output /app/output --work /app/work --items /app/work/judge_items.json
     ```
     Allowed: `supports`, `partial`, `background_only`, `does_not_support`, `cannot_judge`. Check
     `RULE_SUPPORTS_SPOT_CHECK` for polarity/scope/secondary-citation traps. Use `cannot_judge` for `title_only`
     entries with no local source (`supports` on `title_only` numeric claims is blocked without `"evidence_file"`).
   - **Final run** (applies `plan.json`, `judgments.json`, and `result_overrides.json` together):
     ```bash
     python3 /skills/weekly-skill/scripts/citation_toolkit.py run \
       --input /input --output /app/output --work /app/work --plan /app/work/plan.json
     ```
     Fix any `FAILED_PLAN_OPERATIONS` once; if newly inserted citations need claim judging, call `judge --items` and rerun once (verification is cached).

4. **Confirm & stop.** When stdout shows `contract_check.ok == true` and `next_actions == ["READY_TO_FINISH"]` (or
   after Escape Hatch edits, `check_result_contract.py --case /input/case.json --result /app/output/result.json --check-files`
   returns `ok: true`), immediately deliver a concise summary of status, key counts, and open human-check items.

## Input formats, special cases & Escape Hatch

- **DOCX**: never read `.docx` as text; read `/app/output/<name>.revised.txt` for anchors/headings and check `preview` (`pdf` + `.preview-page-*.png` when `soffice`/`pdftoppm` exist, else `html_only`). Handles `word/styles.xml`, `word/footnotes.xml`, `word/endnotes.xml` (anchor-position first-appearance ordering), tables, `<w:hyperlink>`, `<w:txbxContent>` + `<mc:Fallback>` sync, `marker: docx_sup`, and flags Word/Zotero/EndNote dynamic citation fields (`CITATION`/`ADDIN`).
- **Appendix & Author–Year**: post-reference sections (`## 附录`/`Appendix`/`**致谢**`/`\appendix`) are preserved with blank-line separation and synchronized citation renumbering; APA 7 & GB/T 7714 author–year `2020a/b` suffixes dynamically sync on insert/remove/merge, and Chinese narrative citations (`王明等（2021）`) are linked cleanly.
- **PDF sources & PDF-only manuscripts**: two-column reading order via `pdftotext -bbox` (+ `fitz`/`pypdf` and `pdftoppm`+`tesseract` OCR fallback), cached in `/app/work/extracted_sources/<key>.txt`. Corrupt PDFs are labeled `corrupt_pdf` (`source_unreadable`).
- **LaTeX & Libraries**: external `.bib` keeps `\cite` keys and syncs `references.bib`; standalone `\documentclass` gets best-effort compiled `.preview.pdf` + PNG. Libraries support BibTeX/BibLaTeX, RIS, EndNote tagged/XML, CNKI/RefWorks, CSL-JSON, printed lists, and CSV/TSV/XLSX (non-bib tables rejected).
- **Escape Hatch** (ONLY if `task.md` explicitly requires an unsupported journal style such as Science/RSC/Chicago/MLA/Harvard or unusual edits beyond `plan.json`): run the toolkit FIRST, then refine `/app/output/` directly (do NOT rerun `run` afterward), and end with `check_result_contract.py --check-files`. For multiple manuscripts, run each with `--manuscript ... --keep-existing-outputs`.

## Rules that are never relaxed

- `/skills/weekly-skill/` and `/input/` are strictly read-only. Never patch toolkit code or mutate `/input/`.
- Never invent author prose, numbers, claims, references, DOIs, volumes, or pages. Report gaps honestly.
- Unresolved citations stay visible (`[?7]`) and listed in `needs_human_check`; offline verification stays `partial`.
- All paths in `result.json` are absolute (`/app/output/...`); never hand-edit `result.json` before a rerun.

## Key outputs, single-step CLI & references

| Output in `/app/output` | Content |
| --- | --- |
| `<name>.revised.<ext>` | Edited manuscript in original format (DOCX keeps runs, tables, footnotes/endnotes, hyperlinks, hanging indent, superscripts; plus `.preview.html`/`.pdf`/`.png`) |
| `报告.md` / `report.md` & `manuscript.diff` | Bilingual audit report (changes, number map, merges, non-merge guards, missing fields/DOI table, claims, open items) and unified diff |
| `reference_list.txt` & `references.{bib,ris,json,all.bib}` | Formatted reference list, synchronized exports, and uncited-preserved `references.all.bib` (excluding `plan.remove`d entries) |
| `citation_map.json`, `dedupe_report.json`, `change_log.json` | Old→new map, rule-coded merges (`M0`–`M6`, `A1`–`A8`, `R1`–`R3`), and ordered edit log |
| `verification.json`, `missing_fields.json` & `claim_check.{json,md}` | Per-entry DOI/Crossref/OpenAlex/arXiv status, field-gap audit, and sentence-level claim support |
| `provenance.json`, `audit_{before,after}.json` & `result.json` | Input/output SHA-256 checksums, pre-dedupe snapshot, **field-level source evidence** (`field_evidence` file:line + dedupe/external origin, `claim_evidence` quotes), audits, and type-checked `result.json` |

Single-step CLI (`S=/skills/weekly-skill/scripts/citation_toolkit.py`): `inspect`, `audit`, `dedupe`, `format`, `convert`, `verify`, `judge`, `contract`. Exit codes: `0` ok, `2` `partial`/failed check, `3` unreadable input.
References: `references/method.md`, `references/plan-format.md`, `references/benchmark.md`, `references/failure-modes.md`, `scripts/selftest.py`, `README.md`, `LICENSE.txt`, `GITHUB_URL.txt` (`https://github.com/yourhoneypomelo-cell/citekit-skill`).

## Minimal illustrative example (synthetic, not a formal case)

```bash
python3 /skills/weekly-skill/scripts/citation_toolkit.py run --input /skills/weekly-skill/assets/minimal-demo \
  --output /tmp/demo-out --work /tmp/demo-work --offline
```

Illustrative result (explicitly marked as synthetic in `assets/minimal-demo-example-output.md`): body numbers reorder `[3] [1,2] [5] [4] [6]` → `[1] [2,3] [4] [5] [5]`; preprint+published merge (`M3`), bilingual CN/EN merge (`M5`); `[7]` stays `[?7]`; status `partial` (verification requested while `--offline`). `scripts/selftest.py` verifies this demo and six synthetic benchmark cases.
