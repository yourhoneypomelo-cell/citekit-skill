# citekit (`weekly-skill`) — Reference and Citation Management Agent Skill

An Agent-callable, zero-dependency Python 3.8+ Skill (`citekit 1.8.0`) for end-to-end academic reference and citation management (**挂得对 · 编得顺 · 收得净 · 对得上**). Designed for reproducible execution inside agent harnesses (including DeepSeek Harness) across Markdown, LaTeX, plain text, DOCX, and multi-format reference libraries.

## Why this Skill exists

General coding agents working without specialized tooling repeatedly fail on four mechanical-plus-semantic bottlenecks in academic citation workflows:

1. **挂得对 (Claim-level placement)**: leaving lazy paragraph-end bundles (`[1-4]`) unsplit, citing the work's own experimental results, or corrupting CJK/English punctuation spacing on mid-sentence inserts.
2. **编得顺 (Chained renumbering & cross-reference sync)**: losing synchronization across body text, figure/table captions, tables, Word `footnotes.xml`/`endnotes.xml`, `<w:txbxContent>`/`<mc:Fallback>` textboxes, post-reference Appendices (`## 附录`/`\appendix`), stale chapter/section prose cross-references (`第3章`/`表2-1`), and APA/GB/T author–year `2020a/b` suffixes.
3. **收得净 (Explainable deduplication)**: failing to merge preprint + published versions (`M3`) or bilingual CNKI/Zotero records (`M5`/`M6`), or falsely merging distinct works by the same author (`R2`) or distinct chapters from one edited book (`R3`).
4. **对得上 (Source verification & claim faithfulness)**: inventing DOIs/fields, claiming `verified` while offline, marking `title_only` or corrupt-PDF claims as `supports`, or missing polarity reversals, scope overclaims, and secondary-citation traps in cross-lingual PDFs.

`citekit 1.8.0` separates **deterministic mechanical precision** (stdlib-only Python scripts) from **semantic judgment** (guided via compact worksheets `placement_guide.txt`, `claim_review.txt`, and `plan.json` / `judge_items.json`).

## Architecture & Workflow

```text
/input/ (case.json, task.md, manuscript, libraries, PDFs)
   │
   ▼  Step 1: citation_toolkit.py run (2–15 s, compact top-loaded stdout JSON)
/app/work/ (original/ snapshot, library_index.txt, placement_guide.txt,
            claim_review.txt, extracted_sources/<key>.txt, dashboard.json)
   │
   ▼  Step 2: Agent semantic decisions (plan.json + judge_items.json)
   │          (Skip Step 3 immediately if next_actions == ["READY_TO_FINISH"])
   ▼  Step 3: citation_toolkit.py run --plan /app/work/plan.json
/app/output/
   ├── <name>.revised.<ext> (+ .preview.html/.pdf/.png for DOCX/LaTeX)
   ├── reference_list.txt & references.{bib,ris,json,all.bib}
   ├── 报告.md / report.md & manuscript.diff
   ├── citation_map.json, dedupe_report.json, change_log.json
   ├── verification.json, missing_fields.json, claim_check.{json,md}
   ├── provenance.json (SHA-256 checksums + field-level source evidence + claim lineage)
   └── audit_{before,after}.json & result.json (JSON-Schema type-checked)
```

## Key Capabilities (`citekit 1.8.0`)

- **Manuscript formats**: Markdown (incl. `[^1]` footnotes), LaTeX (`\cite*`, `\bibitem`, external `.bib`, `\appendix`), plain text, DOCX (`word/styles.xml`, `footnotes.xml`, `endnotes.xml` anchor-position ordering, tables, `<w:hyperlink>`, `<w:txbxContent>` + `<mc:Fallback>` sync, `marker: docx_sup`, Word/Zotero/EndNote dynamic field detection), plus PDF-only manuscript fallback.
- **Library formats**: BibTeX/BibLaTeX (`@string`, TeX accents, BIB07 duplicate-key/field detection), RIS, EndNote tagged/XML, CNKI/RefWorks, CSL-JSON, printed reference lists (GB/T numeric & author–year, APA, Vancouver, IEEE), and CSV/TSV/XLSX (strictly rejecting non-bibliographic data tables).
- **9 built-in target styles**: GB/T 7714-2015 (numeric & author–year), GB/T 7714-2025 (numeric & author–year with `[PP/OL]`), APA 7 (with proper-noun preservation, arXiv URLs, and dynamic `2020a/b` suffix sync), IEEE, Vancouver, Nature, and ACS — plus a clean Escape Hatch for custom journal styles.
- **Explainable deduplication**: deterministic merge rules (`M0` ISBN-13, `M1` DOI, `M2` arXiv/PMID, `M3` preprint–published, `M4` title+author+year, `M5` bilingual title, `M6` bilingual pinyin+volume/page fingerprint), explicit non-merge guards (`R1` conf/journal, `R2` same-author-same-year distinct work, `R3` same-ISBN distinct chapters), and human-review ambiguity rules (`A1`–`A8`).
- **Verification, OCR & Field-Level Provenance**: Crossref → doi.org → OpenAlex → arXiv API with bounded timeouts (`45 s` budget) and honest offline `not_checked_offline` reporting; two-column PDF extraction (`pdftotext -bbox`, `fitz`/`pypdf`) with `pdftoppm`+`tesseract` OCR fallback and explicit `corrupt_pdf` reporting; clause-scoped numeric checking + semantic risk cues (`polarity_or_negation_cue`, `scope_caveat_cue`, `secondary_citation_cue`, `method_or_clinical_mismatch`); full SHA-256 `provenance.json` with **field-level source evidence** (`field_evidence`: per-field `file:line`, dedupe backfill origin, and external verification status) and `claim_evidence` quotes.

## Quick Start & Self-Check

```bash
# Run on the included synthetic minimal demo (offline)
python3 scripts/citation_toolkit.py run \
  --input assets/minimal-demo --output /tmp/demo-out --work /tmp/demo-work --offline

# Run the built-in self-test (demo + 6 synthetic benchmark cases, ~15 s)
python3 scripts/selftest.py

# Run the 40-case synthetic regression suite
python3 benchmark/score_case.py run-skill benchmark/cases40_a.json
```

## Repository Layout

- `SKILL.md` — Primary Skill entry point loaded by the agent harness.
- `scripts/citation_toolkit.py` & `scripts/citekit/` — Stdlib-only Python 3.8+ engine.
- `scripts/check_result_contract.py` & `scripts/selftest.py` — Contract validator and offline self-test.
- `references/` — Detailed documentation: `method.md`, `plan-format.md`, `benchmark.md`, `failure-modes.md`.
- `assets/minimal-demo/` & `assets/minimal-demo-example-output.md` — Synthetic minimal example and illustrative output.
- `benchmark/` — Synthetic self-test fixtures (`synthetic_cases/`, `cases40_a..d.json`, `score_case.py`).

## License

Released under the [MIT License](LICENSE.txt).
