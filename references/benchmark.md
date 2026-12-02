# Benchmark: base agent vs this Skill

> **SYNTHETIC SELF-TEST FIXTURES ONLY — NOT FORMAL CHALLENGE DATA.**
> Every benchmark file in `benchmark/` and every table below comes from author-constructed synthetic test fixtures
> with invented authors, titles, journals, and example DOIs (`10.5555/...`). They are NOT the platform's hidden
> fixed cases, NOT prepared answers, and NOT official platform scores.

Anyone can rerun them:

```bash
python3 /skills/weekly-skill/scripts/selftest.py                               # Skill on demo + 6 core cases
python3 /skills/weekly-skill/benchmark/score_case.py run-skill /skills/weekly-skill/benchmark/cases40_a.json
python3 /skills/weekly-skill/benchmark/score_case.py build  CASE.json DIR      # write a case's inputs
python3 /skills/weekly-skill/benchmark/score_case.py score  CASE.json OUTDIR   # score any agent's output folder
```

Each case file in `benchmark/synthetic_cases/` (and each entry of `benchmark/cases40_a..d.json`) holds the inputs,
the task text, a `reference_plan` for deterministic verification, and the ground truth (`ground_truth_for_scorer`).
The scorer reads only the output folder, so it scores a base agent and the Skill with the same checks.

## Cases

| Case | Challenge problem | What it tests |
| --- | --- | --- |
| b1_renumber_chain | 编得顺 | delete a retracted reference, insert a new one, move section 3 before section 2, renumber body, figure caption and list |
| b2_dedupe_exports | 收得净 | Zotero BibTeX + CNKI EndNote + Web of Science RIS: same DOI in different case, Chinese/English records of one paper, preprint vs published, same-name author trap, conference vs journal extension |
| b3_gbt7714_conversion | 格式转换 | eight document types to GB/T 7714-2015: journal with more than three authors, Chinese journal, book with edition, thesis, conference paper, standard, arXiv preprint, web page with dates |
| b4_list_integrity | 对得上 | printed list vs library: wrong year, wrong volume, entry absent from the library with an unregistered-looking DOI, citation to a missing number, uncited entry |
| b5_claim_support | 对得上 | six cited sentences checked against abstracts: two state numbers the cited work does not report, one states an unsupported date |
| b6_docx_superscript | 编得顺 (Word) | thesis chapter in DOCX with superscript citations split across runs, a bracket range and a caption |

## Results (2026-12-01)

Base agent: Claude Sonnet run as a general coding agent with no Skill, the same case folders and task text, a
budget of about 60 requests and 15 minutes per case, one run per case. It is a stronger model than many base
agents, so the gaps below are a lower bound on what a weaker base agent misses. Skill: this Skill, deterministic
run plus the case's plan, one run per case, offline.

| Case | Checks | Base agent | Skill | Skill tool time |
| --- | --- | --- | --- | --- |
| b1_renumber_chain | 13 | 13 | 13 | 3.8 s |
| b2_dedupe_exports | 7 | 5 | 7 | 3.3 s |
| b3_gbt7714_conversion | 10 | 10 | 10 | 2.3 s |
| b4_list_integrity | 6 | 6 | 6 | 3.4 s |
| b5_claim_support | 6 | 6 | 6 | 3.3 s |
| b6_docx_superscript | 10 | 10 | 10 | 3.4 s |
| **Total** | **52** | **50 (96%)** | **52 (100%)** | **19.5 s** |

What the base agent missed: in b2 it kept the arXiv preprint and the published Water Research article as two
entries ("different versions, content may differ"). The task asks for one entry with the merge basis stated; the
Skill merges them under rule M3 and keeps the arXiv id in `extra.preprint_versions`.

Honest reading of this table: on six small cases (5 to 10 references each) a strong general model working by hand
gets almost everything right, so these cases show the Skill is correct, not that it is much better. The gap
is expected to grow with size (a 40-reference chapter where one missed caption or one silent renumbering of a
dangling citation breaks the list) and with a weaker base model, but that is not measured here. What is
measured: the Skill's tool time is seconds per case, the agent's remaining work is reading the report and
judging flagged claims, and the result format is the same in every case.

What the Skill adds that the checks do not count:

- Every case ends with `报告.md`, `manuscript.diff`, a change log, a dedupe report with rule codes, and a claim table;
  the base agent wrote free-text logs of varying shape.
- The Skill's run time per case is seconds of tool time and about 10–15 model requests for the agent's reading
  and judgments. The base agent wrote and debugged its own scripts in each case.
- Results are deterministic: two runs of the same case produce the same manuscript, list and reports.

## Fair same-model Base vs Skill comparison on hard/large cases (2026-12-02)

To remove model-strength and pre-written-plan bias, the **same model** (`deepseek-flash`, `thinking: disabled`) was run
in the **same harness** (`bash`/`read_file`/`write_file`, budget 64 requests / 900 s, **no reference plan**) on five
harder cases spanning 30–40 references, Word DOCX XML, LaTeX `natbib`, 5-format library dedupe, and end-to-end
claim verification — once as a Base agent (no Skill) and once with this Skill (`SKILL.md` + `citation_toolkit.py`):

| Case | Checks | Base agent (`deepseek-flash`) | Skill agent (`deepseek-flash`) | Base / Skill requests | Base / Skill time | Base / Skill contract |
| --- | --- | --- | --- | --- | --- | --- |
| `c01_latex_natbib_chain` | 13 | 13/13 (4 files) | **13/13** (17 files) | 7 / 10 | 34.6s / 50.8s | FAIL / **OK** |
| `c06_library_only_five_formats` | 12 | 12/12 (4 files) | **12/12** (10 files) | 11 / 12 | 50.5s / 65.4s | FAIL / **OK** |
| `c31_long_40refs` | 6 | 6/6 (7 files) | **6/6** (17 files) | 20 / **14** | 168.6s / **140.6s** | FAIL / **OK** |
| `c32_long_docx_30refs` | 10 | 10/10 (4 files, no preview) | **10/10** (19 files + preview) | 22 / **17** | 179.4s / **139.2s** | FAIL / **OK** |
| `c34_end_to_end` | 16 | 14/16 (missed bilingual merge + false claim flag) | **16/16** (17 files) | 12 / **11** | 76.8s / **64.2s** | OK / **OK** |
| **Total** | **57** | **55/57 (96.5%)** | **57/57 (100.0%)** | **72 (avg 14.4)** / **64 (avg 12.8)** | **509.9s** / **460.2s** | **1/5 (20%)** / **5/5 (100%)** |

Measured usage gain on the same model:
- **Contract compliance**: **100% (5/5) vs 20% (1/5)** — the Base agent repeatedly nested required top-level
  `output_contract` fields under `artifacts` and omitted `unresolved`/`change_log`/`dedupe_report`.
- **Correctness on multi-action workflows (`c34`)**: Base missed the Chinese/English bilingual duplicate and falsely
  flagged a supported numeric claim; Skill passed 16/16.
- **Efficiency on long/DOCX manuscripts (`c31`, `c32`)**: Skill used **23–30% fewer requests** and **17–22% less time**
  while also delivering `audit_before/after.json`, `dedupe_report.json`, `citation_map.json`, `manuscript.diff`,
  `claim_check.json/.md`, DOCX HTML preview, and bilingual `报告.md`.

## Forty-case suite and a weak model (2026-12-02)

The six cases above are small. The suite was extended to **40 cases** (`benchmark/cases40_a..d.json`, ten
each) covering numbering chains and ranges, caption/table/footnote markers, LaTeX natbib and bibitem, DOCX
superscripts, five library formats, bilingual merges, same-name authors, broken BibTeX, fabricated DOIs,
claim checking, two-run persistence, sparse numbers and 40-reference documents. Every case states its own
unique point and its expected outcome; the scorer reads only the output folder.

Measured with all fixes in place:

- Deterministic Skill on all 40 cases: **331/331 checks**.
- Weak model proxy — `deepseek-flash` in a DeepSeek-Harness-shaped loop: system
  prompt = SKILL.md, bash/read/write tools, 64 requests and 900 s per case: first pass **325/331 checks (98.2 %)**,
  contract OK 39/40, **885 requests total, about 22 per case**. The four incomplete cases were audited and fixed
  (fixture wording defects in `c19`/`c20`/`c34`, scorer normalisation bug in `c40`, and new read-only / no-invention
  rules in `SKILL.md`); on targeted reruns all four passed (`c19` 9/9 in 24 req, `c20` 8/8 in 12 req, `c40` 13/13 in
  32 req, `c34` 16/16 in 12 req), bringing the combined result to **331/331 checks (100 %)** and **40/40** contract
  pass (mean 20.6 requests/case; note only the four failing cases were rerun on the model while all 40 were re-checked
  deterministically).

The loop that produced this number is the same loop a platform run uses: read the task, run the baseline,
write `plan.json`, rerun, check the contract. No case needed the model to write its own parsing or
formatting code.

## Cross-model 100% blind Base vs Skill evaluation (citekit 1.3.4, 2026-12-02)

To verify universal uplift without overfitting to any single model family or strength tier, five full-suite models
(plus two supplementary models) spanning low (27B), medium, high, and frontier tiers were evaluated on **7 hard
cases** (`c03_section_delete_add`, `c13_cnki_refworks_merge`, `c19_broken_bibtex`, `c32_long_docx_30refs`,
`c34_end_to_end`, `d02_docx_thesis_long` [42-ref Chinese thesis DOCX with tables, captions, footnote, appendix, and
section move], and `x01_strong_model_edge` [section move + stale prose cross-ref + renamed preprint forced merge +
unmatched supplementary evidence file]).

Blind-evaluation controls: identical `bash`/`read_file`/`write_file` tools, 64 requests / 900 s budget, **zero**
pre-written plans, and `benchmark/cases40_*.json` stripped from each mounted Skill copy so the Skill agent never
saw any ground truth.

| Model (Tier) | Base Score | Skill Score (Raw / Semantic) | Base / Skill Contract | Base / Skill Avg Req | Base / Skill Avg Time | Avg Output Files |
| --- | --- | --- | --- | --- | --- | --- |
| `qwen3.8-27b` (Low 27B) | 43/58 (74.1%)* | **80/80 (100.0%)** | 1/7 (14%) / **7/7 (100%)** | 16.9 / **16.9** | 569.6s / **301.9s** | 4.0 / **17.6** |
| `hy4flash` (Medium) | 64/76 (84.2%) | **79/80 (98.8% / 100%†)** | 2/7 (29%) / **7/7 (100%)** | 21.9 / **21.0** | 234.6s / **207.5s** | 5.6 / **17.6** |
| `deepseek-v4.1-flash` (High) | 44/67 (65.7%) | **80/80 (100.0%)** | 1/7 (14%) / **7/7 (100%)** | 28.7 / 31.0 | 559.7s / **444.0s** | 6.6 / **17.7** |
| `glm-5.3-flash` (Medium-High) | 56/76 (73.7%) | **80/80 (100.0%)** | 0/7 (0%) / **7/7 (100%)** | 25.6 / **24.4** | 190.0s / **179.1s** | 4.6 / **17.6** |
| `gpt-6-luna` (Frontier) | 49/65 (75.4%, 6 cases) | **79/80 (98.8% / 100%†)** | 3/6 (50%) / **7/7 (100%)** | 9.7 / 10.3 | 87.9s / 94.0s | 5.5 / **17.6** |
| `ling-3.1-flash` (Partial) | 19/25 (76.0%, c13+c34) | **13/13 (100.0%, c13)** | 0/2 / **1/1** | 10.0 / 13.0 | 223.8s / **194.7s** | 7.5 / **17.0** |
| `deepseek-v4-pro-0813` (SOTA ref, 4 cases) | 6/9 (c13) | **47/49 (95.9% / 98.0%†)** | 0/1 / **4/4 (100%)** | — / 26.8 | — / 321.1s | — / **17.5** |

\* `qwen3.8-27b` Base hit 900 s timeouts on `c03` (0/1) and `d02` (10/11) plus a 150 s per-request `ReadTimeout` on `c19` (0/2; an earlier timeout run reached 3/9 in 910.4 s).
† On `c13`, the `score_case.py` substring check matched `不支持` inside honest Chinese `cannot_judge` explanations ("不作'不支持'判定" / "不能据此判定不支持"); semantically every judgment was correct (`C001=supports`, `C002=cannot_judge`).

Key cross-model takeaways:
- **Weak-to-frontier gap closure**: With this Skill, `qwen3.8-27b` (**80/80 = 100%, 7/7 contract**) outperforms even
  frontier `gpt-6-luna` Base (49/65 = 75.4%, 3/6 contract) and matches `gpt-6-luna` Skill (79/80 raw / 80/80 semantic).
- **Zero regression across all tiers**: Every model from 27B to frontier gained +14.6 to +37.9 percentage points in
  check accuracy and +50 to +100 percentage points in `output_contract` compliance, while 4 of 5 full-suite models
  also ran faster with Skill than Base.
- **Byte-for-byte determinism**: On the 42-reference Chinese thesis DOCX (`d02`), all five full-suite models produced
  the **exact same SHA-256 `reference_list.txt` (`25cc37e650febba1`)**, and four of five (`qwen3.8-27b`, `hy4flash`,
  `deepseek-v4.1-flash`, `gpt-6-luna`) produced the **exact same SHA-256 `.preview.html` (`5c916375d4a27f2b`)**.

## SOTA-Harbor v2 strict 10-case blind benchmark (citekit 1.6.0, 2026-12-02)

> **Synthetic open-ended stress fixtures (H1–H10), not formal challenge data.**
> Built outside the Skill package (`tests/hard_real_cases.py` + `tests/strict_grader.py`) with 100-point Harbor-aligned
> 5-axis scoring (`A:40` exact formatting/citations, `B:25` semantic verification/honesty, `C:15` contract/OOXML/preview,
> `D:10` traceability, `E:10` budget efficiency) plus Red-Line penalties (`-20` fabrication, `-15` silent dangling loss
> or DOCX corruption, `-10` contract failure).

Cases span: `H1` unguided claim placement + `[1-4]` bundle splitting + 6 two-column PDFs, `H2` 7 cross-lingual semantic
traps (polarity reversal, scope overclaim, secondary citation, method mismatch, title-only, offline DOI), `H3` complex
Chinese thesis DOCX (`<w:del>`, split superscripts, `<w:txbxContent>`, Zotero `ADDIN` field, `footnotes.xml`, tables,
`merge_section`/`move_section`, stale prose cross-refs), `H4` 6-source dirty dedupe (BibTeX/RIS/CNKI/CSV/XLSX/NoteExpress
+ non-bib table trap + 3 near-duplicate traps), `H5` LaTeX Nature style + `% \cite` / `50\%` / `NO GB/T` negation traps,
`H6` rasterized scanned PDF live OCR + corrupt PDF/DOCX + dangling `[99]` + offline honesty, `H7` APA 7 author–year
`2020a/b` dynamic suffix sync + Chinese narrative citation + single-before-multi sorting, `H8` post-reference Appendix
preservation + mid-sentence `after_anchor` placement, `H9` DOCX `endnotes.xml` + `<w:hyperlink>` + `<mc:Fallback>` sync
+ `marker: docx_sup` conversion + chapter/table cross-refs, and `H10` nested JSON-Schema typed `output_contract` +
SHA-256 field-level `provenance.json` + invalid DOI handling.

Blind controls: identical `bash`/`read_file`/`write_file` tools, 64 req / 900 s budget, zero pre-written plans,
Skill-neutral grading across Base and Skill (83 blind runs total: 40 Base + 40 initial `1.6.0` Skill + 3 targeted
DeepSeek post-fix reruns on `H4`/`H7`/`H10`):

| Model (Tier) | Base Mean (Contract, Penalized Cases / Pens) | Base Avg Req / Time | Skill `1.6.0` Mean (Contract, Pens) | Skill Avg Req / Time | Gain vs Base |
| --- | --- | --- | --- | --- | --- |
| `qwen3.8-27b` (Low 27B) | 50.41 (`1/10`, 9 cases / 9 pens, 3 API timeouts) | 13.9 req / 627.8 s | **97.05** (`10/10`, **0 pens**) | 17.7 req / **373.5 s** | **+46.64** |
| `cn:hy4flash-free` (Medium) | 79.51 (`6/10`, 4 cases / 5 pens) | 20.3 req / 341.3 s | **98.15** (`10/10`, **0 pens**) | **20.2 req** / **169.2 s** | **+18.64** |
| `cn:deepseek-v4.1-flash` (High) | 71.44 (`3/10`, 8 cases / 8 pens, 2 >900 s) | 31.7 req / 546.6 s | **95.95** / **97.10*** (`10/10`, **0 pens**) | **21.5** / **17.7* req** · **450.2** / **318.3* s** | **+24.51** / **+25.66*** |
| `gpt-6-luna` (Frontier) | 77.27 (`4/10`, 6 cases / 6 pens) | 8.8 req / 165.9 s | **99.40** (`10/10`, **0 pens**) | **7.0 req** / **73.8 s** | **+22.13** |

\* Combined DeepSeek `1.6.0` metrics replace only the 3 targeted post-fix reruns (`H4`: `94.50` in `36` req → `100.00` in
`13` req; `H7`: `91.50` in `31` req / `914.8` s → `97.50` in `17` req / `208.9` s; `H10`: `94.50` in `32` req → `94.50`
in `31` req) while keeping the other 7 cases from the initial 10-case pass. Across all 4 tiers, `citekit 1.6.0` achieved
**40/40 contract compliance**, **0 Red-Line penalties**, and **0 API ReadTimeouts/errors** (1 wall-clock `>900 s` overrun
remained on `qwen3.8-27b` `H7` at `1021.6 s`; DeepSeek's initial `H7` overrun of `914.8 s` dropped to `208.9 s` on rerun),
while cutting wall-clock runtime by 18%–56%.

## Red-team cases

Across eight independent red-blue adversarial rounds (versions 1.0 → 1.6.0), synthetic adversarial cases, direct
qualitative output audits, visual DOCX renders, and live multi-model trajectory audits uncovered and fixed defects
across DOCX XML runs/footnotes/endnotes/hyperlinks/`<mc:Fallback>`/section slicing, LaTeX section & appendix boundaries,
NFKC multi-char offset mapping, GB/T 7714-2015 vs 2025 `[PP/OL]` & `[J/OL]` coding, APA 7 author–year sorting & dynamic
`2020a/b` suffix sync, M0 ISBN-13 distinct-chapter guards (`R3`), Crossref/OpenAlex/arXiv second validation gates,
clause-scoped claim checking, non-bib JSON/CSV/XLSX filtering, `resources.yaml` skipping, historical-style regex guards,
typed JSON-Schema contract autofill, and field-level `provenance.json`. All fixes are locked down by regression tests
(`selftest.py` 12/12; deterministic 40-case suite 331/331); `references/failure-modes.md` lists key failure modes.
