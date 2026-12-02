# plan.json format

The plan holds your decisions. The toolkit applies them and then renumbers everything. All keys are optional.
A reference (`ref`, `refs`, `from`, `to`, `keep`, `drop`) can be a library key (`joshi2014`, see `library_index`
in result.json), a DOI, the entry's number in the original list (`"3"`), `author year` (`"Zhang 2021"`) or a
unique title fragment. `refs` may be a single string. Synonyms are accepted and logged: `delete` → `remove`,
`add` → `insert`, `move` → `move_section`. Unknown keys are rejected and listed as failed operations.

```json
{
  "style": "gbt7714",
  "insert": [
    {"anchor": "fouling increases operating costs by about 30%", "refs": ["smith2020"],
     "position": "sentence_end", "reason": "quantitative claim from smith2020 abstract"}
  ],
  "remove": [{"ref": "lee2019", "reason": "task: entry retracted"}],
  "replace": [{"from": "4", "to": "smith2020", "sentence_contains": "Deep learning",
               "reason": "preprint cited where the published version exists"}],
  "set_citation": [{"citation": "C001", "refs": ["chen2022", "patel2019"],
                    "reason": "split paragraph-end bundle [1-4]; keep only sentence-4 refs here"}],
  "replace_text": [
    {"old": "见第3节", "new": "见第2节", "reason": "section 3 moved to 2"},
    {"old": "如第2节所述", "new": "如第3节所述", "reason": "section 2 shifted to 3"}
  ],
  "merge": [{"keep": "wang2020", "drop": "wang2020b", "reason": "same DOI in the full text; Chinese and English records"}],
  "move_section": [{"heading": "3 Discussion", "before": "2 Methods"}],
  "delete_section": [{"heading": "4 Discussion", "reason": "task: remove the whole section"}],
  "merge_section": [{"source": "3.2 Discussion", "into": "3.1 Results"}],
  "renumber_headings": true,
  "unify_system": true,
  "uncited": "drop_library_only",
  "keep_reference_wording": false,
  "marker": "bracket",
  "notes": ["Sentence 'X is widely used' needs a source; no library entry fits."]
}
```

| Key | Meaning |
| --- | --- |
| `insert[].block` | Optional block index from `citation_map.json` or an earlier failure message, to pick one of several sentences with the same anchor. |
| `insert[].anchor` | Text copied from the sentence (10 to 60 characters); punctuation width and spaces may differ. An anchor that occurs more than once fails with the list of blocks. The marker goes at the end of that sentence, before its final punctuation; with `"position": "after_anchor"` it goes right after the anchor text, for one clause of a long sentence. If the sentence contains an explicit citation placeholder (`[?]`, `[cite]`, `[待引用]`, `【待补引】`, `<!-- cite -->`), it is replaced automatically. If the sentence already has a marker there, the references are added to it. |
| `insert[].refs` | One or more entries; one marker lists all of them. |
| `remove` | Deletes the entry from the list and from every marker; a marker left empty is deleted with its space. |
| `replace` | Points markers from one entry to another; `sentence_contains` limits it to matching sentences. |
| `set_citation` | Replaces the exact `refs` list that STAYS at one citation marker (`{"citation": "C001", "refs": ["k3","k4"]}` or `"refs": []` to delete only that marker WITHOUT deleting entries from the library; also clears unresolved items on that marker). Ideal for splitting a paragraph-end bundle `[1-4]` when paired with `insert` on earlier sentences (never repeat all original bundled keys in `set_citation`). When combining with `move_section`/`delete_section`, target by `sentence_contains` rather than `C001` since section ops re-index marker IDs. |
| `replace_text` | Simultaneous single-pass exact text replacement across body prose (MD, TXT, LaTeX, and DOCX — preserves runs/superscripts and swaps `2↔3` safely without clobbering): `[{"old": "见第3节", "new": "见第2节"}]`. Runs **before** `insert`, so any `insert` anchor in the same plan must match the post-`replace_text` wording. Optional `"block"` narrows to one block. |
| `merge` | Forces a duplicate merge the rules left as ambiguous (`{"keep": ..., "drop": ..., "reason": "..."}`). Add `"force": true` with a ≥12-char `reason` only if you verified a renamed preprint or cross-script pair that the similarity guard rejected. |
| `move_section` | Moves a heading and its body (including tables/captions) before another heading (Markdown, LaTeX, plain text, and DOCX). Numbers follow the new order. |
| `delete_section` | Removes a heading, its body and every block until the next heading of the same or higher level (Markdown, LaTeX, plain text, and DOCX); citations inside go with it and the list closes up. The heading text is enough: `"讨论"` matches `## 4 讨论`. |
| `merge_section` | Merges `source` section's body (dropping its heading) into the end of `into` section (Markdown, LaTeX, plain text, and DOCX), refusing self-merge or nested merges; headings and citations renumber cleanly afterward. |
| `renumber_headings` | Default `true`: renumbers numbered headings after `move_section` / `delete_section` / `merge_section` in a single pass; set `false` to preserve original heading numbers. |
| `unify_system` | When the manuscript mixes numbering systems (e.g. author-year markers inside a numeric manuscript) and the task asks for one, `true` rewrites the minority markers into the main system. Set `false` to disable automatic unification. |
| `uncited` | `keep` (list uncited entries at the end), `drop` (remove them), `drop_library_only` (default: keep entries that were in the original printed list, drop library records nobody cited). |
| `keep_reference_wording` | `true` renumbers only and keeps each reference's original text. |
| `marker` | Force a marker form for numeric citations: `bracket` `[1]`, `docx_sup` (real Word superscript runs on DOCX, converting existing inline `[1]` too), `sup_html` `<sup>1</sup>`, `sup_caret` `^[1]^`, `unicode_sup` `¹`, `fullwidth` `［1］`. Default: the form most used in the manuscript. |
| `system` | Override the detected system: `numeric`, `authoryear`, `latex`, `pandoc`, `footnote`. |
| `notes` | String or list of strings for exceptions, missing sources, or agent summary notes; surfaced into `result.json` (`agent_notes`) and `报告.md` / `report.md` (`## Agent 说明` / `## Agent notes`) without polluting `needs_human_check`. |

Each operation is logged in `change_log.json` with status `done`, `no_change`, `no_match` or `failed` and its
detail. Failed and no-match operations also appear in `result.json` → `plan_operations.failed`, in the run's
printed summary as `FAILED_PLAN_OPERATIONS`, and make the status `partial`. A failed anchor message names the
closest sentence when one is similar.

If the manuscript has no markers at all but the task names the sentences that need citations, only `insert` is
needed: each insert creates the marker and the list entry, and the list is built from first appearance.

If the task adds a *new section of text* that is not yet in a plain-text/Markdown/LaTeX manuscript (the author
supplies the wording), copy the file into `/app/work/` first (never mutate `/input/`), add only the supplied text,
pass `--manuscript /app/work/<file>`, and insert its citations via `plan.json`; do not plain-text edit `.docx`.

Claim judgments do not go in `plan.json` (the key `"judgments"` is rejected as an error): record them with
`citation_toolkit.py judge` (kept in `/app/work/judgments.json`). Extra top-level `result.json` fields go in
`/app/work/result_overrides.json` as a flat JSON object (`{"custom_field": value}` — auto-loaded by `citation_toolkit.py run`,
preserving empty arrays/objects `[]`/`{}` without being overwritten by autofill; rerun `run` so both `result.json` and `报告.md` match).
