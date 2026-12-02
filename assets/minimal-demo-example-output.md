# Minimal Demo — Illustrative Example Output

> **ILLUSTRATIVE EXAMPLE OUTPUT ONLY — NOT A FORMAL CHALLENGE CASE.**
> All authors, titles, journals, DOIs, and results below are synthetic demonstration data generated from
> `assets/minimal-demo/` to illustrate the Skill's input/output structure. They are NOT formal evaluation data or
> prepared challenge answers.

## Command run

```bash
python3 /skills/weekly-skill/scripts/citation_toolkit.py run \
  --input /skills/weekly-skill/assets/minimal-demo \
  --output /tmp/demo-out --work /tmp/demo-work --offline
```

## Illustrative `result.json` excerpt

```json
{
  "_illustrative_example": true,
  "tool": "citekit 1.8.0",
  "case_id": "minimal-demo (synthetic example, not a formal case)",
  "status": "partial",
  "status_reasons": [
    "source verification was requested but no external lookup was possible"
  ],
  "citation_system": {
    "detected": "numeric",
    "used": "numeric",
    "counts": {"numeric": 9},
    "numbered_by_list_order": false
  },
  "style": {
    "target": "gbt7714-numeric",
    "reason": "task text mentions '按 GB/T 7714-2015'",
    "native_supported": true
  },
  "numbering": {
    "entries_listed": 5,
    "renumbered_entries": 5,
    "marker_changes": 9,
    "dropped_uncited_library_records": 1
  },
  "dedupe_summary": {
    "groups_merged": 2,
    "entries_removed": 2,
    "ambiguous_pairs": 0,
    "related_kept_separate": 0
  },
  "verification_summary": {
    "not_checked_offline": 5
  },
  "revised_manuscript": "/tmp/demo-out/manuscript.revised.md",
  "reference_list": "/tmp/demo-out/reference_list.txt",
  "source_mapping": "/tmp/demo-out/claim_check.json",
  "change_log": "/tmp/demo-out/change_log.json",
  "unresolved": [
    {
      "type": "needs_human_check",
      "detail": "3 讨论一节的引用 [7] 在参考文献表中没有对应条目（7），已在正文中标为“?”，请补充文献或删除该引用"
    }
  ]
}
```

## Illustrative `manuscript.diff`

```diff
--- original/manuscript.md
+++ revised/manuscript.revised.md
@@ -4,5 +4,5 @@
 
-膜分离技术已被广泛应用于海水淡化和废水处理[3]。近年来，石墨烯氧化物膜因其可调的层间距受到大量关注[1,2]。有研究表明，界面聚合制备的聚酰胺薄层决定了反渗透膜的截留率[5]。
+膜分离技术已被广泛应用于海水淡化和废水处理[1]。近年来，石墨烯氧化物膜因其可调的层间距受到大量关注[2,3]。有研究表明，界面聚合制备的聚酰胺薄层决定了反渗透膜的截留率[4]。
 
-Deep learning has been used to predict membrane fouling [4]. A recent survey reported that fouling increases operating costs by about 30% [6].
+Deep learning has been used to predict membrane fouling [5]. A recent survey reported that fouling increases operating costs by about 30% [5].
 
@@ -10,3 +10,3 @@
 
-本文采用界面聚合法制备复合膜，测试条件参照文献[2]。我们测得的水通量为 45 L m⁻² h⁻¹。
+本文采用界面聚合法制备复合膜，测试条件参照文献[3]。我们测得的水通量为 45 L m⁻² h⁻¹。
 
@@ -14,5 +14,5 @@
 
-我们的结果与已有研究一致[7]。Graphene oxide membranes show molecular sieving behaviour [1].
+我们的结果与已有研究一致[?7]。Graphene oxide membranes show molecular sieving behaviour [2].
 
-Figure 1. Flux decline curves adapted from [4].
+Figure 1. Flux decline curves adapted from [5].
```

## Illustrative `reference_list.txt` (GB/T 7714-2015)

```text
[1] SHANNON M A, BOHN P W, ELIMELECH M, et al. Science and technology for water purification in the coming decades[J]. Nature, 2008, 452(7185): 301-310. DOI:10.1038/nature06599.
[2] JOSHI R K, CARBONE P, WANG F C, et al. Precise and Ultrafast Molecular Sieving Through Graphene Oxide Membranes[J]. Science, 2014, 343(6172): 752-754. DOI:10.1126/science.1245711.
[3] 王明, 李华. 氧化石墨烯膜的制备与应用研究进展[J]. 化工学报, 2020, 71(3): 1001-1010.
[4] LAU W J, ISMAIL A F, MISDAN N, et al. A recent progress in thin film composite membrane: A review[J]. Desalination, 2012, 287: 190-199. DOI:10.1016/j.desal.2011.04.004.
[5] SMITH J, LEE K. Deep learning for membrane fouling prediction[J]. Water Research, 2020, 170: 115342.
```

## What this illustrative run demonstrates

1. **First-appearance renumbering**: `[3] [1,2] [5] [4] [6]` + body `[2]` + caption `[4]` + `[1]` → `[1] [2,3] [4] [5] [5]` + `[3]` + `[5]` + `[2]`.
2. **Explainable deduplication**: preprint `smith2019arxiv` merged into published `smith2020` (`M3`); bilingual CN/EN pair `wang2020` / `wang2020en` merged (`M5`); uncited library entry `smith2015` preserved in `references.all.bib` while excluded from the cited list.
3. **Honest failure & uncertainty reporting**: dangling `[7]` stays visible as `[?7]` in the manuscript and `unresolved`; scientific superscript `45 L m⁻² h⁻¹` is untouched; because `--offline` prevented external lookup for a verification task, `status` stays `"partial"` instead of claiming `"success"`.
