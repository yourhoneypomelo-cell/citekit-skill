# Failure modes

What goes wrong in reference and citation work, how this Skill detects it, and what it does. "Seen in" names
where the failure was observed: a benchmark case (`b1`–`b6`, see `benchmark.md`) or a red-team case built during
development.

| # | Failure | Seen in | Detected by | Handling |
| --- | --- | --- | --- | --- |
| 1 | Marker after a chemical formula or unit (`CO2[5]`, `Ni/Al2O3[4]`, `m³/d[1]`) is not recognised, so renumbering leaves it pointing at the wrong entry | red-team, toolkit 1.0 | regression tests | detector accepts letters and digits before `[`; code, math and array indexing are masked instead |
| 2 | `[6][7]` or `[3]-[5]` read as separate markers, so 4 drops out or 7 is not renumbered | red-team, toolkit 1.0 | regression tests | chained brackets are one marker; the dash form is a range and is re-rendered in the same form |
| 3 | Renumbering the body but not captions, tables or the appendix | b1, b6 | benchmark checks per sentence | captions, tables and appendix are ordinary citation sites |
| 4 | Dangling citation silently renumbered to an existing entry | b4 | audit `dangling_citation` | kept as `[?n]`, listed for a human |
| 5 | Retracted or deleted reference still cited, or its marker left empty `[]` | b1 | audit after the run | entry removed from every marker; empty markers deleted with their space |
| 6 | Same paper twice: Chinese CNKI record and English Zotero record | b2, red-team | dedupe M5/M6 | merged with the rule and both records named |
| 7 | Preprint and published version listed separately | b2 | dedupe M3 | merged; preprint ids kept in `extra.preprint_versions` |
| 8 | Two different papers by "Zhang Wei, 2020" merged | b2, red-team | dedupe guard (title/DOI/volume conflict) | kept apart, listed as ambiguous |
| 9 | "等" / "et al." lost when converting a printed list | red-team, toolkit 1.0 | format tests | flag `extra.et_al` kept and printed |
| 10 | Chapter in an edited book loses editors, book title, publisher and pages | red-team, toolkit 1.0 | format tests | `[M]//` parsed per GB/T 7714 8.6 |
| 11 | Printed year/volume differs from the library record | b4 | list ↔ library comparison | reported with both values; library value used |
| 12 | Printed reference with no library record and a made-up DOI | b4 | list ↔ library match, DOI lookup | flagged as unverified / possibly fabricated |
| 13 | Number in a claim is not in the cited work ("30%" cited to a paper reporting 4% error) | b5 | quantity check against abstract | `does_not_support` with both numbers in the basis |
| 14 | Claim marked supported from the title alone | base agent runs | rule: title-only evidence is `cannot_judge` | agent must read evidence and state a basis |
| 15 | Edit requested but anchor not found, and the run still reports success | runtime audit | `plan_operations.failed` | status `partial`; CLI prints the failure |
| 16 | Agent judgments lost when the pipeline is rerun | runtime audit | – | judgments live in `work/judgments.json`, merged on every run |
| 17 | JSON-schema `output_contract` copied as junk fields; nested required fields missing | red-team | contract checker | contract parsed by type; nested objects filled; status mapped to the allowed enum |
| 18 | `.doc` manuscript loaded as garbage text | red-team | content check | `unsupported_input`; usable alternative used and flagged |
| 19 | Network hangs make verification take minutes | runtime audit | probe + error counter + 45 s budget | one HTTPS probe (3.5 s); three consecutive errors stop lookups; 45 s default budget prevents harness bash timeouts; results cached for reruns |
| 20 | Appendix or Acknowledgements after References deleted or glued onto the last reference line | hard-real & edge audit, toolkit 1.5 | `POST_REF_HEAD_RE` + `tail_sep` + LaTeX `\appendix` | post-reference sections (`## 附录`/`Appendix`/`**致谢**`/`\appendix`) close `ref_range`, keep blank-line separation, and renumber citations inside Appendix/Fig. S-1/Table A-1 |
| 21 | Author–year `2020a/b` suffixes go stale after insert/remove/merge, or `Smith (2020)` confuses with `Smith et al. (2020)` | hard-real H7, toolkit 1.5 | `assign_year_suffixes` + strict `_author_match` | suffixes clear when conflict disappears and sync in-text markers automatically; single/two/3+ author counts are matched strictly |
| 22 | Chinese prose before narrative citation (`已有研究表明王明等（2021）`) missed or over-captured | hard-real H7, toolkit 1.5 | `_CJK_NON_AUTHOR_RE` + surname left-trim | strips reporting verbs/phrases before surname lookup, linking `王明等（2021）` cleanly |
| 23 | Lazy paragraph-end citation bundle `[1-4]` left unsplit or `set_citation` repeats all original keys as a no-op | hard-real H1, cross-model audit | `placement_guide.txt` + `set_citation` guard | decomposes bundle against PDF/abstract evidence and refuses no-op `set_citation` that keeps all bundled keys unchanged while `insert` moves them |
| 24 | DOCX `<mc:AlternateContent><mc:Fallback>` VML textbox keeps stale `[6]` after `<mc:Choice>` updates | hard-real H3 visual/XML audit | `_sync_alternate_content_fallbacks` | mirrors updated `<mc:Choice><w:txbxContent>` into `<mc:Fallback><w:txbxContent>` on DOCX save |
| 25 | DOCX blank spacer paragraph after `参考文献` wipes hanging indent, or `<w:hyperlink>` swallows new superscript | edge audit, hard-real H9 | `docx_io` template & hyperlink guard | skips empty paragraphs when cloning list formatting and inserts new superscript runs after `</w:hyperlink>` |
| 26 | Corrupt PDF reported as `no_pdf_text_tool`, or scanned image PDF silently empty | hard-real H6, toolkit 1.5 | `has_tool` check + OCR fallback | distinguishes `corrupt_pdf` from `no_pdf_text_tool`, runs `pdftoppm`+`tesseract` OCR on scanned PDFs, never fabricates support |
| 27 | Multi-clause sentence (`45 LMH [1], 88% [2]`) or DOI/volume header numbers falsely trigger `does_not_support` | hard-real H1/H2/H5 | `_clause_for_citation` + `claim_quantities(is_source=True)` | scopes quantity checks to each marker's local clause and strips `\cite{...}`, DOIs, URLs, and journal volume/article-ID headers |
| 28 | JSON-Schema `output_contract` type mismatch (`boolean`/`integer`/`object`) or `manuscript_diff`/`report` unfilled | edge audit, hard-real H10 | `report.write_all` before `fill_contract` + `_coerce_contract_type` | generates `report`, `manuscript.diff`, and `provenance.json` before `fill_contract()` and strictly honors declared JSON Schema types |
| 29 | DeepSeek Harness truncates long stdout (`\| head -60`) and loops past `READY_TO_FINISH` | live DeepSeek H1–H6 trace audit | top-loaded stdout JSON + stop rule | puts `status`, `contract_check`, and `next_actions` in lines 1–18 (full snapshot in `/app/work/dashboard.json`) and enforces hard stop on `READY_TO_FINISH` |

