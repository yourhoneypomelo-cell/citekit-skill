# Method, rules, scope and limits

citekit 1.6.0 · Python 3.8+ standard library · installed at `/skills/weekly-skill` · MIT License · GitHub:
`https://github.com/yourhoneypomelo-cell/citekit-skill` · no network needed except for external verification
(`api.crossref.org`, `doi.org`, `api.openalex.org`, `export.arxiv.org`, HTTPS, proxy settings honoured, 45 s default budget).

## Environment

| Item | Version / requirement | Used for | When missing |
| --- | --- | --- | --- |
| Python | 3.8 or newer, standard library only | everything | – |
| Network to api.crossref.org, doi.org, api.openalex.org, export.arxiv.org | optional | source verification (Crossref → doi.org → OpenAlex fallback, plus arXiv API for DOI-less preprints) | entries reported `not_checked_offline`; a verification task becomes `partial` |
| `pdftotext` (poppler, `-bbox` column order), `pymupdf` (`fitz`) or `pypdf` | optional | reading PDF source texts / PDF-only manuscripts (`pdftotext -bbox` reconstructs two-column order; `fitz`/`pypdf` are single-pass fallbacks) | PDFs listed as `source_unreadable` |
| `pdftoppm` (poppler) + `tesseract` (OCR) | optional | scanned image PDF OCR fallback (`chi_sim+eng` auto-detect, up to 8 pages) and PNG preview pages (`*.preview-page-*.png`) | scanned PDFs flagged `scanned_pdf_no_ocr_tool`; PDF preview kept without PNGs |
| `soffice` (LibreOffice) | optional | PDF (+ PNG via `pdftoppm`) preview of a revised DOCX | `preview.status = html_only` (HTML preview with superscripts, tables and footnotes written; missing renderer recorded) |
| `xelatex` / `pdflatex` (+ `bibtex`) | optional | best-effort compiled PDF + PNG preview for standalone `\documentclass` LaTeX manuscripts | LaTeX source still revised cleanly; `preview.status = not_needed` |

## What the toolkit does

| Problem (challenge term) | Method | Code |
| --- | --- | --- |
| Find every citation | `[1]`, `[1,3–5]`, `[1]-[3]`, `[6][7]`, `［1］`, `【2】`, `<sup>1</sup>`, `^[1]^`, `¹⁻³`, Word superscript runs (including `word/footnotes.xml` and `word/endnotes.xml`), "Refs. 7 and 8", 文献[2], `\cite`/`\citep`/`\citet` family, pandoc `[@key]`, author–year `(Smith et al., 2020a; 王明等, 2019)`, narrative `Smith et al. (2020a, 2020b)`, page locators. A marker right after a formula or unit (`CO2[5]`, `Ni/Al2O3[4]`, `nm[5]`) counts. Not counted: inline code, math, array indexing `a[0]`, Markdown links, scientific superscripts (`m⁻²`, `µm²`, `R²`, `10⁶`, `¹³C`), and prose years (`根据国家标准（2020）`, `Paris Agreement (2015)`). | `manuscript.py` |
| 挂得对 (placement) | Sentence splitter keeps a trailing marker with its sentence. The audit lists uncited sentences with literature cues, comparisons with earlier work, or quantities; a single marker at the end of a multi-sentence paragraph; citations on the work's own results; markers bundling six or more references. `/app/work/placement_guide.txt` decomposes paragraph-end bundles and uncited claims against titles, abstracts, full-text PDFs and language-independent quantities while flagging `OWN_RESULT` sentences. `plan.json` `set_citation` trims/splits any existing marker without deleting library entries; `insert` adds citations before sentence punctuation or right after an anchor clause (including real Word superscript runs) and automatically replaces explicit `[?]`/`[cite]`/`[待引用]`/`【待补引】` placeholders. | `ops.py`, `docx_io.py` |
| 编得顺 (numbering) | After inserts, removals, replacements, `set_citation`, merges and section moves/deletions/merges (Markdown, LaTeX, plain text, DOCX), numbers are reassigned by first appearance across body, captions (incl. `Fig. S-1`, `Table A-1`, `Supplementary Figure 1`), tables, footnotes/endnotes (anchor-position reading order, incl. Markdown `[^1]` / `[^1]: ...`), textboxes (`<w:txbxContent>` with `<mc:Fallback>` sync), and post-reference Appendices (`## 附录`/`Appendix`/`**致谢**`/`\appendix`); ranges are recompressed; stale prose chapter/section/table/figure cross-references (`见第3章`, `表2-1`, `Section 2`) are auto-detected (`stale_crossrefs`) and updated swap-safely across MD/TXT/LaTeX/DOCX via `plan.json` `replace_text`; unresolved markers stay visible (`[?7]`, `<sup>?7</sup>`, `［?7］`). Author–year `2020a/b` suffixes dynamically assign and clear on insert/remove/merge, Chinese narrative citations (`王明等（2021）`) are linked, and numeric↔author-year conversion runs automatically when a target style dictates the opposite system. DOCX edits preserve runs, `<w:hyperlink>`, hanging indent templates, and `marker: docx_sup`, while flagging Word/Zotero/EndNote dynamic citation fields. | `ops.renumber_and_render`, `docx_io.py`, `manuscript.py` |
| 收得净 (dedupe) | Pairwise rules, each with named evidence: M0 same ISBN-13 (books with title similarity ≥ 0.65, or chapters with title similarity ≥ 0.85 so two chapters from one edited book never falsely merge — recorded as `R3_same_isbn_distinct_chapters`); M1 same DOI; M2 same arXiv/PMID; M3 preprint vs published (title similarity ≥ 0.90, same first author, years within 2); M4 same title (≥ 0.97), first author and year with no conflicting DOI/volume/pages; M5 translated title matches (≥ 0.92); M6 a Chinese and an English record with identical year, volume, issue and first page whose first-author surname matches in pinyin. The kept record is the published one, then the most complete; missing fields are filled from the others and logged. Explicit non-merge guards (`R1` conf/journal, `R2` same-author-same-year distinct work, `R3` same-ISBN distinct chapters) and ambiguous pairs (`A1`–`A8`, including same surname with different initials `A8`) are never merged automatically. | `dedupe.py`, `pinyin_surnames.py` |
| 格式转换与字段补齐 | Reads BibTeX/BibLaTeX (with @string, months, TeX accents, recovery after an unclosed brace, duplicate-key & duplicate-field BIB07 detection, braced corporate authors), RIS, EndNote tagged/XML and NoteExpress/EndNote labeled exports (`Reference Type:`), CSL-JSON, CNKI/RefWorks export blocks, bibliographic CSV/TSV/XLSX exports (stdlib only, rejecting non-bib data tables), and printed lists in GB/T 7714, APA, Vancouver and IEEE forms (keeps 等/et al., handles name particles and expanded page ranges). Writes BibTeX, RIS, CSL-JSON, EndNote tagged and formatted lists in 9 built-in styles (GB/T 7714-2015/2025 numeric & author-year, APA 7, IEEE, Vancouver, Nature, ACS), flagging non-native journal styles (`Science`, `RSC`, `Chicago`, `MLA`, `Harvard`, etc.) cleanly for Escape Hatch post-processing. | `bibparse.py`, `styles.py`, `textnorm.py` |
| 对得上 (verification) | DOI → Crossref, then doi.org (DataCite etc.), then OpenAlex fallback; entries without DOI → Crossref bibliographic search with OpenAlex search fallback (plus arXiv Atom API lookup for arXiv-ID preprints), accepted only when title similarity ≥ 0.90 AND a second validation gate agrees (first-author surname incl. cross-script pinyin, or publication year within 1). Results are compared field by field (including cross-script first author) and cached in `/app/work`; budget limits and three consecutive network errors stop further lookups cleanly. Printed entries are compared with the library; a printed entry with no library record is flagged as unverified. | `verify.py`, `ops.build_corpus` |
| 对得上 (claim support) | For every citation link, quantities and lexical cues are compared against the cited work's abstract or full text (all extracted PDF/OCR texts are cached under `/app/work/extracted_sources/<key>.txt`). Cross-lingual fallback extracts salient Abstract/Results/Limitations passages (up to 650 chars) and surfaces deterministic `semantic_risks` (`cross_lingual`, `secondary_citation_cue`, `polarity_or_negation_cue`, `scope_caveat_cue`, `method_or_clinical_mismatch`) in `claim_review.txt`. When full text lacks a cited quantity, or when an abstract reports a conflicting same-unit value, `pre_judge` marks `does_not_support`; title-only entries stay `cannot_judge`. The agent confirms or overrides with a stated basis via `judge`. Full SHA-256 input/output checksums, pre-dedupe snapshot, **field-level source evidence** (`field_evidence`: per-field `file:line`, dedupe backfill origin, and external verification status), and `claim_evidence` quote excerpts are written to `/app/output/provenance.json`. | `verify.py`, `pipeline.py` |

## Rule sources

| Rule | Source |
| --- | --- |
| Document type codes [J][M][C][D][R][P][S][N][EB/OL][DS][CP][PP/OL][Z] | GB/T 7714-2015 default (online preprints as [EB/OL], offline as [A]); `--style gbt7714-2025` switches preprints to GB/T 7714-2025 ([PP]/[PP/OL]) |
| Up to three authors, then ", 等" / ", et al" | GB/T 7714-2015, 8.1.2 |
| Surname in capitals, initials without periods for Latin names | GB/T 7714-2015, 8.1.1 |
| 析出文献 `[M]//editors. book. place: publisher, year: pages` | GB/T 7714-2015, 4.2 / 8.6 |
| Electronic resources: (update date)[access date]. URL | GB/T 7714-2015, 8.8.2 |
| Sequential numbering by first citation; author–year order | GB/T 7714-2015, 9.1 and 9.2 |
| APA author list (up to 20), ampersand, sentence-case titles, a/b suffixes, DOI as URL | APA Publication Manual, 7th ed., 9.8–9.9, 9.34, 8.19 |

## Thresholds and why

Measured on the six benchmark cases and the 13 red-team cases (`references/benchmark.md`):

| Threshold | Value | Effect at this value |
| --- | --- | --- |
| Preprint ↔ published title similarity | 0.90 | merged both preprint pairs; no false merge; 0.80 would have merged a same-author different paper |
| Same title (rule M4) | 0.97 | keeps one-word differences ("nanofiltration" vs "forward osmosis") apart |
| List ↔ library match | ≥ 0.92, or ≥ 0.75 with the same first author | every printed entry matched its record; no wrong match |
| Crossref search acceptance | 0.90 | rejects near titles from other papers in live tests |
| Topic overlap for `supports` | 0.35 (with text, no numbers) | conservative; lower values give `partial` or `cannot_judge` |

## Comparison with other tools

| Capability | Zotero / EndNote / NoteExpress | Base agent (no Skill) | This Skill |
| --- | --- | --- | --- |
| Renumber a plain-text, Markdown, LaTeX `thebibliography` or DOCX manuscript that was not written with the tool's plugin | no (only fields inserted by its own plugin) | by hand, error-prone on chains (see benchmark) | yes, body + captions + tables + list in one pass |
| Merge a Chinese CNKI record with its English Zotero record | no (titles differ) | sometimes | yes (M5, M6) with reasons |
| Merge preprint with published version | partial (only identical metadata) | sometimes | yes (M3) with reasons |
| Keep same-name authors' different papers apart | yes | not reliably | yes, reported as ambiguous |
| Keep a dangling citation visible | n/a | usually silently renumbered | `[?n]` plus report |
| Check a number in a sentence against the cited abstract | no | only if it reads every abstract | every link, automatically |
| GB/T 7714 with type codes and 等/et al. | with a CSL style | inconsistent | yes |
| Explain every change | no | free text | change log, diff, report |

The base-agent column is from our own runs on the benchmark cases; see `references/benchmark.md`.

Why the rules are conservative rather than aggressive (numbers from published evaluations): systematic-review deduplication tools report
sensitivity 0.95–0.99 with specificity above 0.99 (ASySD, BMC Biology 2023) and recall 99.5 % at 100 %
precision with fixed rules (Deduklick, Syst Rev 2022), while tool comparisons find that the real risk is
deleting unique records (2–22 per comparison) as well as missing duplicates. For claim checking, a
meta-analysis of medical citations found 16.9 % of quotations do not support the cited claim (8.0 %
major errors, Res Integr Peer Rev 2025); this is why every link gets a judgment with named evidence and
`does_not_support` is reported, never silently fixed. The zero-false-positive principle (BibDedupe, JOSS
2024) is why ambiguous pairs are reported for review instead of merged.

## Failure handling

| Situation | What happens |
| --- | --- |
| No case.json, no manuscript, no library or list | `missing_material`; status `failed`, or library-only mode when libraries exist |
| Manuscript is .doc/.odt/.rtf/binary or a corrupt DOCX | `unsupported_input`; another manuscript-like file is used if present and flagged for human check |
| Unbalanced BibTeX braces, duplicate keys, RIS without ER, low-confidence reference string | parsed as far as possible; issue with file and line; low-confidence references keep their wording |
| Citation with no entry | left as `[?n]` or the key, listed in `needs_human_check` |
| Ambiguous author–year citation or duplicate pair | not resolved automatically; candidates listed |
| Plan operation fails (anchor not found or ambiguous, unknown key, unknown plan key) | listed under `plan_operations.failed` and in the CLI summary; status `partial` |
| DOI lookup failure or no network | status says so; nothing is reported as verified; verification task → `partial` |
| A stage raises an error | `run_failures` with the stage name; later stages run where possible; status `partial` |
| Earlier outputs in `/app/output` | the tool's own files are replaced; other files are listed in `output_dir_leftovers` |

## Limits

- Claim support from a title alone is never decided; it needs an abstract, full text or the agent's reading.
- Markdown `[^1]` / `[^1]: ...` footnote citations and numeric citations inside DOCX `word/footnotes.xml`, `word/endnotes.xml`, and `<w:txbxContent>` textboxes are renumbered and written back; Word/Zotero/EndNote dynamic citation fields (`CITATION`/`ADDIN`) are detected and flagged for manual refresh rather than overwritten blindly.
- `move_section`, `delete_section`, and `merge_section` work for Markdown, LaTeX, plain text, and DOCX (including tables and captions inside DOCX sections, using `word/styles.xml` heading levels).
- PDF-only manuscripts (with no editable DOCX/MD/TeX source) are extracted to editable `.txt` via `pdftotext`/OCR fallback and flagged for human layout review rather than silently discarded.
- LaTeX with an external `.bib` keeps `\cite` keys; the revised library is `references.bib`, so point
  `\bibliography{}` at it or copy it over the original name.
- Pinyin surname matching covers 415 common Chinese surnames (397 single + 18 compound); rarer surnames make an M6
  candidate ambiguous instead of merged.
- PDF sources need `pdftotext` (poppler, preferred for two-column `-bbox` reading order), `pymupdf` (`fitz`), or `pypdf` in the image (plus `pdftoppm` + `tesseract` for scanned image PDFs).

## Self-check after a run

1. `python3 /skills/weekly-skill/scripts/selftest.py` passes (demo + six benchmark cases, about 15 s).
2. `audit_after.passed` is true, or every remaining error is a listed dangling citation.
3. `plan_operations.failed` is empty.
4. `check_result_contract.py --check-files` reports no problems.

## Maintenance

Version history: 1.0.0 first release; 1.1.0 red-team round 1 (detection after formulas, chained brackets,
library-only mode, bilingual fingerprint merge, claim number checks, reports, judgments that survive reruns);
1.2.0 red-team rounds 2–4 (GB/T 7714-2015 vs 2025 `[PP/OL]` split, M0 ISBN-13 with chapter guard, Crossref second
validation gate, name particles/initials/corporate authors, BIB07 duplicate fields, DOCX `styles.xml` + `footnotes.xml`/
`endnotes.xml` + section move/delete + `<w:sdt>` support + superscript insertion, two-column `pdftotext -bbox` reader,
`plan.notes` surfacing, strict JSON library sniffing, scientific superscript and prose-year guards); 1.3.0–1.3.1
cross-model uplift & red-team round 5 (Zero-Hunt Dashboard with live contract check & `library_index.txt`, keyless
CNKI/RIS `library_key` fix, `plan.notes` in `agent_notes`, `RULE_SUPPORTS_SPOT_CHECK`, `--evidence-file` with control-
file/empty guards, `plan.merge` `"force": true`, series/part numeral dedupe guard, NFKC-safe `_loose` anchor indices,
LaTeX tail-safe section ops, DOCX loose heading hints, `abstract_in_sources` numeric checking, unsupported-style
detection across manuscript & library-only modes, and multi-paragraph fenced-code safety); 1.3.2–1.3.4 universal
cross-model refinement (4-format abstract/keywords export across BibTeX/RIS/CSL-JSON/EndNote, smart Crossref gating
so online lookup runs only when verification is requested or `--verify-online` is passed, `library_index.txt` sorted
by original `input#` with explicit `input#`/`output#` labels to prevent post-renumbering lookup confusion, and tighter
claim-consistency detection so non-claim tasks and `title_only`-only runs never emit spurious `JUDGE_CLAIMS`); 1.4.0
official-spec & container-tool parity (strict `yaml.safe_load`-compliant frontmatter with `name: weekly-skill`,
scanned PDF OCR fallback via `pdftoppm`+`tesseract`, DOCX PNG & standalone LaTeX PDF/PNG preview rendering, 3-pass
fuzzy PDF source matching across cover pages and hyphenated titles, stdlib CSV/TSV/XLSX reference library parser with
non-bib data-table rejection, PDF-only manuscript extraction fallback, `merge_section` across Markdown/LaTeX/TXT/DOCX,
Markdown `[^1]` / `[^1]: ...` footnote citation renumbering & write-back, DOCX `<w:txbxContent>` textbox boundary fix
+ Word/Zotero/EndNote dynamic citation field detection, OpenAlex DOI/search & arXiv Atom API verification fallbacks,
and explicit synthetic illustrative demo output `assets/minimal-demo-example-output.md`); 1.5.0 SOTA-Harbor v2
upgrades (`set_citation` bundle splitter, `placement_guide.txt`, swap-safe `replace_text` across MD/TeX/DOCX,
`stale_crossrefs` detection, cross-lingual salient passage extraction + deterministic `semantic_risks` cues,
native Nature and ACS styles, two-pass style intent parsing with negation guards); 1.6.0 deep-edge, qualitative
& harness-efficiency hardening (post-reference Appendix & Acknowledgements preservation across MD/TXT/DOCX/LaTeX,
GB/T-AY parser & dynamic `2020a/b` suffix sync + strict author-count matching + Chinese prose narrative linking
+ automatic numeric↔author-year conversion, clause-scoped multi-citation claim checking + DOI/volume/cite-key
quantity hygiene, DOCX `<mc:Fallback>` sync + endnote anchor ordering + `<w:hyperlink>` & blank-spacer template
safety + `marker: docx_sup` conversion + chapter/table stale cross-refs, `R2`/`R3` non-merge guards, `corrupt_pdf`
distinction, `plan.remove` excluded from `references.all.bib`, manuscript-mode `missing_fields.json` & DOI table,
SHA-256 `provenance.json` + pre-dedupe snapshot + field-level evidence in `result.json`, `report.write_all()` before
JSON-Schema type-safe `fill_contract()`, 45 s verification budget + top-loaded compact stdout dashboard + hard
`READY_TO_FINISH` stop rule, `sys.dont_write_bytecode = True` for read-only `/skills/weekly-skill`, and open-source
packaging `README.md`/`LICENSE.txt`/`GITHUB_URL.txt`).
Extend a style in `styles.py` (`format_entry`, `resolve_style`), a parser in `bibparse.py` (`sniff`,
`parse_library_text`), a dedupe rule in `dedupe.compare` with a new rule code, and add a benchmark case
under `benchmark/synthetic_cases/` with its expected result.
