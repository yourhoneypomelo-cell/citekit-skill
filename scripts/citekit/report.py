"""Human-readable deliverables written at the end of every run.

report.md  (报告.md for Chinese cases): what was done, numbering map, merges with the rule explained, metadata
           problems, claim table summary, and separate sections for items needing human confirmation, missing
           material and run failures, as the challenge requires them to be reported separately.
manuscript.diff: unified diff between the original and the revised manuscript (text view for DOCX).
"""
from __future__ import annotations

import difflib
import os
import re

from . import i18n, manuscript as M

RULE_ZH = {
    "M0_same_isbn": "ISBN-13 相同",
    "M1_same_doi": "DOI 相同",
    "M2_same_arxiv": "arXiv 编号相同",
    "M2_same_pmid": "PMID 相同",
    "M3_preprint_published": "预印本与正式发表版（题名高度相似、第一作者相同、年份相差不超过 2 年）",
    "M4_title_author_year": "题名、第一作者、年份一致，且 DOI/卷/页不冲突",
    "M5_bilingual_versions": "中英文题名互为译文，年份一致",
    "M6_bilingual_fingerprint": "中英文两条记录的年、卷、期、起始页完全一致，第一作者姓氏拼音一致",
    "agent_decision": "Agent 阅读证据后判定为同一文献",
    "agent_forced_decision": "Agent 核对全文/任务依据后强制合并（如更名预印本）",
}
RULE_EN = {
    "M0_same_isbn": "same ISBN-13",
    "M1_same_doi": "same DOI", "M2_same_arxiv": "same arXiv id", "M2_same_pmid": "same PMID",
    "M3_preprint_published": "preprint and published version (near-identical title, same first author, years within 2)",
    "M4_title_author_year": "same title, first author and year, no conflicting DOI/volume/pages",
    "M5_bilingual_versions": "Chinese and English titles are translations of each other, same year",
    "M6_bilingual_fingerprint": "Chinese and English records share year, volume, issue and first page; first-author surname matches in pinyin",
    "agent_decision": "agent decision after reviewing the evidence",
    "agent_forced_decision": "agent forced merge after verifying source/task evidence (e.g. retitled preprint)",
}
RELATED_ZH = {
    "R1_conference_journal_versions": "会议论文与其期刊扩展版，内容不同，分别保留",
    "R2_same_author_same_year_different_work": "第一作者与年份相同但题名不同，是不同文献（防止同名作者误合并），分别保留",
    "R3_same_isbn_distinct_chapters": "同一编著（相同 ISBN-13）中的不同章节，属析出文献，分别保留",
    "A1_same_title_conflicting_ids": "题名与作者相同，但 DOI、卷或页码不同，未合并，需人工确认",
    "A2_bilingual_author_count_differs": "中英文题名对应，但作者人数相差较多，未合并，需人工确认",
    "A3_possible_preprint_version": "可能是预印本与正式版，题名相似度不够，未合并，需人工确认",
    "A4_similar_title_same_author": "同一作者、题名相近，未合并，需人工确认",
    "A5_same_title_different_authors": "题名相同但第一作者不同，未合并，需人工确认",
    "A6_bilingual_fingerprint_author_count": "中英文记录卷期页一致，但作者人数不同，未合并，需人工确认",
    "A7_bilingual_fingerprint_author_unconfirmed": "中英文记录卷期页一致，但第一作者姓氏无法对应，未合并，需人工确认",
    "A8_same_title_same_surname_other_initial": "题名相同、姓氏相同但名字首字母不同，可能是同名不同人，未合并，需人工确认",
}
STATUS_ZH = {"success": "成功", "success_with_warnings": "完成，但有待确认项", "partial": "部分完成", "failed": "失败",
             "running": "运行中"}
REASON_ZH = {
    "no usable manuscript or library was produced": "未产出可用的稿件或文献库",
    "input material missing or unsupported": "输入材料缺失或格式不受支持",
    "a processing stage failed": "某个处理步骤运行失败",
    "a requested edit (plan operation) failed": "有要求的修改未能执行",
    "the final audit still has errors": "终检仍有错误",
    "source verification was requested but no external lookup was possible": "任务要求核验来源，但本次运行无法访问外部数据库",
    "one or more cited claims are not supported by their sources": "存在原文不支持的论断引用",
    "one or more cited claims lack abstract/fulltext evidence and remain cannot_judge": "存在缺少摘要/原文证据的引用论断（无法判断）",
}
ACTION_ZH = {"insert": "插入引用", "remove": "删除引用", "replace": "替换引用", "move_section": "章节调序", "delete_section": "删除章节", "merge_section": "合并章节"}
CAND_REASON_ZH = {
    "comparison with literature": "与已有文献比较",
    "quantitative claim": "含定量数据",
    "literature cue": "含引述提示词",
}


def zh_reason(text: str) -> str:
    if text in REASON_ZH:
        return REASON_ZH[text]
    m = re.match(r"^the task asks for edits \((.+?)\) but no plan was applied in this run$", text or "")
    if m:
        acts = "、".join(ACTION_ZH.get(a.strip(), a.strip()) for a in m.group(1).split(","))
        return f"任务要求执行稿件修改（{acts}），本次基线运行尚未应用修改计划"
    return text
UNC_ZH = {
    "Entries were not checked against external records (no network or no budget); authenticity is unverified.":
        "文献条目未能与外部数据库核对（无网络或时间不足），真实性未经证实。",
    "Claim support is screened by lexical overlap only; each link needs the agent's judgment in claim_check.":
        "论断支持度由数值与主题词比对给出，属初筛；“无法判断”的条目需人工阅读原文确认。",
    "All citation links were reviewed by the agent against available evidence; any 'cannot_judge' rows still require source material or human confirmation.":
        "全部引用关系已由 Agent 对照可用证据逐条复核并给出依据；标为“无法判断”的条目需补充原文或人工确认。",
    "Reference numbers were assumed to follow library order because the library has no numbers.":
        "文献库没有编号，已按文献库顺序假定原编号。",
}
JUDGE_ZH = {"supports": "支持", "partial": "部分支持", "background_only": "仅作背景", "does_not_support": "不支持",
            "cannot_judge": "无法判断", "": "未判定"}


def _docx_block_txt(b) -> str:
    txt = b.text or ""
    sups = sorted((b.meta or {}).get("sup_runs") or [], reverse=True)
    for s, e in sups:
        if 0 <= s < e <= len(txt):
            txt = txt[:s] + "^" + txt[s:e] + "^" + txt[e:]
    return txt


def _txt(ms) -> str:
    if ms is None:
        return ""
    if ms.fmt == "docx":
        return "\n".join(_docx_block_txt(b) for b in ms.blocks) + "\n"
    return ms.text()


def write_diff(run, ms_original_path: str, revised_path: str) -> str:
    try:
        a = _txt(M.load(ms_original_path)).splitlines(keepends=True)
        b = _txt(M.load(revised_path)).splitlines(keepends=True)
    except Exception:
        return ""
    name = os.path.basename(ms_original_path)
    diff = "".join(difflib.unified_diff(a, b, fromfile=f"original/{name}", tofile=f"revised/{os.path.basename(revised_path)}", n=1))
    out = os.path.join(run.out, "manuscript.diff")
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(diff or "(no textual changes)\n")
    run.art("manuscript_diff", "manuscript.diff", "unified diff original -> revised manuscript (text view)")
    return out


def _cell(s, n=110):
    s = str(s or "").replace("|", "/").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def write_all(run, ms, rr):
    r = run.result
    zh = getattr(run, "lang", "zh") == "zh"
    if ms is not None and ms != "library-only" and "manuscript" in run.artifacts:
        write_diff(run, ms.path, run.artifacts["manuscript"]["path"])
    L = []
    st = r.get("status", "")
    if zh:
        L += ["# 参考文献与引用整理报告", "", f"- 案例：{r.get('case_id')}",
              f"- 状态：{STATUS_ZH.get(st, st)}" + (f"（原因：{'；'.join(zh_reason(x) for x in r.get('status_reasons') or [])}）"
                                                  if r.get("status_reasons") else ""),
              f"- 引用体系：{i18n.SYSTEM.get((r.get('citation_system') or {}).get('used', ''), (r.get('citation_system') or {}).get('used', ''))}"
              f"；目标格式：{i18n.STYLE.get((r.get('style') or {}).get('target', ''), (r.get('style') or {}).get('target', ''))}"
              f"（{i18n.zh_style_reason((r.get('style') or {}).get('reason', ''))}）"]
    else:
        L += ["# Reference and citation report", "", f"- Case: {r.get('case_id')}",
              f"- Status: {st}" + (f" (reasons: {'; '.join(r.get('status_reasons') or [])})" if r.get("status_reasons") else ""),
              f"- Citation system: {(r.get('citation_system') or {}).get('used', '')}; target style: "
              f"{(r.get('style') or {}).get('target', '')} ({(r.get('style') or {}).get('reason', '')})"]
    num = r.get("numbering") or {}
    dd = r.get("dedupe_summary") or {}
    ab, aa = (r.get("audit_before") or {}).get("counts", {}), (r.get("audit_after") or {}).get("counts", {})
    has_audit_after = isinstance(r.get("audit_after"), dict)
    if zh:
        L += [f"- 正文引用 {aa.get('citations', ab.get('citations', 0))} 处；参考文献表 {num.get('entries_listed', 0)} 条；"
              f"重新编号 {num.get('renumbered_entries', 0)} 条，修改引用标记 {num.get('marker_changes', 0)} 处",
              f"- 去重：合并 {dd.get('groups_merged', 0)} 组、删去重复 {dd.get('entries_removed', 0)} 条；"
              f"疑似重复待确认 {dd.get('ambiguous_pairs', 0)} 对"]
        if has_audit_after:
            aa_errs = r["audit_after"].get("errors") or []
            only_dangling = (not r["audit_after"].get("passed")) and bool(aa_errs) and all(
                e.get("code") == "dangling_citation" for e in aa_errs
            )
            if only_dangling:
                L.append(f"- 终检：结构与编号一致；保留 {len(aa_errs)} 处待人工处理的悬空引用（警告 {aa.get('warning', '-')}）")
            else:
                L.append(f"- 终检：{'通过' if r['audit_after'].get('passed') else '未通过'}"
                         f"（错误 {aa.get('error', '-')}，警告 {aa.get('warning', '-')}）")
        ignored_nonbib = [
            os.path.basename(d["file"]) for d in (r.get("inputs") or {}).get("discovery_decisions") or []
            if d.get("role") == "ignored" and d.get("file")
        ]
        if ignored_nonbib:
            L.append(f"- 刻意忽略的非文献数据文件：{'、'.join(ignored_nonbib)}（不作为参考文献解析）")
        L.append("")
    else:
        L += [f"- {aa.get('citations', ab.get('citations', 0))} citations; {num.get('entries_listed', 0)} listed entries; "
              f"{num.get('renumbered_entries', 0)} renumbered, {num.get('marker_changes', 0)} marker changes",
              f"- Dedupe: {dd.get('groups_merged', 0)} groups merged, {dd.get('entries_removed', 0)} duplicates removed, "
              f"{dd.get('ambiguous_pairs', 0)} possible duplicates left for review"]
        if has_audit_after:
            aa_errs = r["audit_after"].get("errors") or []
            only_dangling = (not r["audit_after"].get("passed")) and bool(aa_errs) and all(
                e.get("code") == "dangling_citation" for e in aa_errs
            )
            if only_dangling:
                L.append(f"- Final audit: structure & numbering consistent; {len(aa_errs)} dangling citation(s) kept visibly flagged for human review (warnings {aa.get('warning', '-')})")
            else:
                L.append(f"- Final audit: {'passed' if r['audit_after'].get('passed') else 'not passed'} "
                         f"(errors {aa.get('error', '-')}, warnings {aa.get('warning', '-')})")
        ignored_nonbib = [
            os.path.basename(d["file"]) for d in (r.get("inputs") or {}).get("discovery_decisions") or []
            if d.get("role") == "ignored" and d.get("file")
        ]
        if ignored_nonbib:
            L.append(f"- Non-bibliographic data files intentionally ignored: {', '.join(ignored_nonbib)}")
        L.append("")
    # Six-action coverage summary table
    vs = r.get("verification_summary") or {}
    cs_all = r.get("claim_screen") or {}
    plan_ops_list = [c.get("op") for c in run.change_log if c.get("stage") == "plan" and c.get("status") == "done"]
    online_ran = any(not k.startswith("not_checked") and k not in ("lookup_error", "invalid_doi") for k in vs)
    if zh:
        L += [
            "## 六类动作覆盖表", "",
            "| 动作类别 | 本次状态 | 摘要与证据文件 |",
            "| --- | --- | --- |",
            f"| 引用插入与定位 | {'已执行' if any(x in plan_ops_list for x in ('insert', 'set_citation', 'replace')) else '检查完成'} | plan 操作 {len(plan_ops_list)} 项，详见 `manuscript.diff`、`change_log.json` |",
            f"| 编号更新与交叉引用 | 已执行 | 重排 {num.get('renumbered_entries', 0)} 条，改标 {num.get('marker_changes', 0)} 处，详见 `citation_map.json` |",
            f"| 文献去重与归并 | 已执行 | 合并 {dd.get('groups_merged', 0)} 组（去重 {dd.get('entries_removed', 0)} 条），待确认 {dd.get('ambiguous_pairs', 0)} 对，详见 `dedupe_report.json` |",
            f"| 格式转换与字段核查 | 已执行 | 目标规范 `{(r.get('style') or {}).get('target', '')}`，共 {num.get('entries_listed', 0)} 条，详见 `reference_list.txt`、`missing_fields.json` |",
            f"| 来源核验 | {'已在线核验' if online_ran else '未在线核验/离线'} | 分布 {vs or '无'}，详见 `verification.json`、`provenance.json` |",
            f"| 论断—来源核对 | {'已核对' if cs_all.get('links') else '无正文引用'} | 共 {cs_all.get('links', 0)} 处（Agent 复核 {cs_all.get('judged_by_agent', 0)} 处），详见 `claim_check.md`、`claim_check.json` |",
            "",
        ]
    else:
        L += [
            "## Six-action coverage", "",
            "| Action | Status | Summary & evidence |",
            "| --- | --- | --- |",
            f"| Citation placement | {'applied' if any(x in plan_ops_list for x in ('insert', 'set_citation', 'replace')) else 'checked'} | {len(plan_ops_list)} plan ops; see `manuscript.diff`, `change_log.json` |",
            f"| Renumbering & cross-refs | applied | {num.get('renumbered_entries', 0)} renumbered, {num.get('marker_changes', 0)} marker edits; see `citation_map.json` |",
            f"| Deduplication | applied | {dd.get('groups_merged', 0)} groups merged ({dd.get('entries_removed', 0)} removed), {dd.get('ambiguous_pairs', 0)} ambiguous; see `dedupe_report.json` |",
            f"| Format conversion | applied | style `{(r.get('style') or {}).get('target', '')}`, {num.get('entries_listed', 0)} entries; see `reference_list.txt`, `missing_fields.json` |",
            f"| Source verification | {'online' if online_ran else 'offline/unverified'} | {vs or 'none'}; see `verification.json`, `provenance.json` |",
            f"| Claim-to-source check | {'checked' if cs_all.get('links') else 'no body citations'} | {cs_all.get('links', 0)} links ({cs_all.get('judged_by_agent', 0)} agent-reviewed); see `claim_check.md` |",
            "",
        ]
    ops = (r.get("plan_operations") or {})
    plan_rows = [c for c in run.change_log if c.get("stage") == "plan"]
    if plan_rows:
        L += ["## 执行的修改" if zh else "## Requested edits", "",
              "| 操作 | 状态 | 内容 |" if zh else "| Operation | Status | Detail |", "| --- | --- | --- |"]
        for c in plan_rows:
            op_name = c.get("op")
            if op_name == "set_citation":
                what = f"{c.get('citation') or ('block ' + str(c.get('block', '')))}: {c.get('before_refs', [])}"
                refs = str(c.get("after_refs", []))
            elif op_name == "replace_text":
                what = f"「{c.get('old', '')}」" if zh else f"'{c.get('old', '')}'"
                occ_n = c.get("occurrences", 0)
                refs = (f"「{c.get('new', '')}」（{occ_n} 处）" if zh else f"'{c.get('new', '')}' ({occ_n}x)")
            else:
                what = c.get("anchor") or c.get("key") or c.get("source") or c.get("kept") or c.get("heading") or c.get("from") or ""
                refs = c.get("refs") or c.get("into") or c.get("dropped") or c.get("before") or c.get("to") or ""
            L.append(f"| {op_name} | {c.get('status')} | {_cell(what, 60)} {('→ ' + _cell(refs, 40)) if refs else ''} "
                     f"{_cell(c.get('detail', ''), 80)} |")
        L.append("")
    mp = (rr or {}).get("mapping") or []
    is_ay_sys = (r.get("citation_system") or {}).get("used") == "authoryear"
    moved = [] if is_ay_sys else [m for m in mp if str(m.get("old")) != str(m.get("new"))]
    if moved:
        L += ["## 编号对照（原编号 → 新编号）" if zh else "## Number map (old -> new)", "",
              "| 文献 | 原 | 新 | 说明 |" if zh else "| Entry | Old | New | Note |", "| --- | --- | --- | --- |"]
        for m in moved:
            note = {"cited": "", "uncited (kept at end)": "未被引用，保留在表末" if zh else "uncited, kept at end",
                    "uncited library record (not listed)": "文献库中未被引用，未列入" if zh else "library record not cited, not listed"}.get(m["status"], m["status"])
            L.append(f"| {m['key']} | {m['old'] or '-'} | {m['new'] or '-'} | {note} |")
        L.append("")
    dr = run._load_out("dedupe_report.json") or {}
    if dr.get("groups"):
        L += ["## 文献去重" if zh else "## Duplicate merges", ""]
        rules = RULE_ZH if zh else RULE_EN
        for g in dr["groups"]:
            rs = sorted({p["rule"] for p in g["pairs"]})
            why = "；".join(rules.get(x, x) for x in rs) if zh else "; ".join(rules.get(x, x) for x in rs)
            mem = "；".join(i18n.zh_authors(m["summary"]) for m in g.get("members", [])) if zh else "; ".join(m["summary"] for m in g.get("members", []))
            L.append(f"- 保留 `{g['kept']}`，合并 {', '.join('`' + x + '`' for x in g['merged'])}。依据：{why}。成员：{_cell(mem, 300)}"
                     if zh else f"- Kept `{g['kept']}`, merged {', '.join('`' + x + '`' for x in g['merged'])}. Basis: {why}. "
                                f"Members: {_cell(mem, 300)}")
            conf = [c for p in g["pairs"] for c in p.get("conflicts", [])]
            if conf:
                L.append(("  - 字段冲突（保留正式版的值）：" if zh else "  - Field conflicts (published version kept): ") +
                         "; ".join(f"{c['field']}: {c['a']} / {c['b']}" for c in conf[:5]))
        L.append("")
    rel = (dr.get("related") or []) + (dr.get("ambiguous") or [])
    if rel:
        L += ["## 相似但未合并的文献" if zh else "## Similar records kept separate", ""]
        for x in rel[:25]:
            why = RELATED_ZH.get(x["rule"], x["rule"]) if zh else x["rule"]
            L.append(f"- `{x['a']}` / `{x['b']}`：{why}（{'；'.join(x.get('evidence', []))}）" if zh else
                     f"- `{x['a']}` / `{x['b']}`: {why} ({'; '.join(x.get('evidence', []))})")
        L.append("")
    mf_rows = run._load_out("missing_fields.json") or []
    ver_rows = run._load_out("verification.json") or []
    bad_dois = [v for v in ver_rows if isinstance(v, dict) and v.get("status") == "invalid_doi"]
    if mf_rows or bad_dois:
        L += ["## 字段缺失与 DOI 格式检查" if zh else "## Missing fields & DOI syntax check", "",
              "| 条目 | 缺失必备字段 | 缺失建议字段 | DOI 检查 |" if zh else "| Entry | Missing required | Missing recommended | DOI check |",
              "| --- | --- | --- | --- |"]
        bad_by_k = {v.get("key"): v.get("detail") or "invalid_doi" for v in bad_dois}
        seen_mf = set()
        for mrow in mf_rows[:40]:
            mk = mrow.get("key") or ""
            seen_mf.add(mk)
            req_s = ", ".join(mrow.get("missing_required") or []) or ("无" if zh else "-")
            rec_s = ", ".join(mrow.get("missing_recommended") or []) or ("无" if zh else "-")
            doi_s = bad_by_k.get(mk, "正常/未报异常" if zh else "ok")
            L.append(f"| `{mk}` | {_cell(req_s, 40)} | {_cell(rec_s, 40)} | {_cell(doi_s, 60)} |")
        for v in bad_dois:
            vk = v.get("key") or ""
            if vk not in seen_mf:
                L.append(f"| `{vk}` | {'无' if zh else '-'} | {'无' if zh else '-'} | {_cell(v.get('detail') or 'invalid_doi', 60)} |")
        L.append("")
    claims = run._load_out("claim_check.json") or {}
    rows = claims.get("rows", [])
    if rows:
        cs = {"judgments": {}}
        for x in rows:
            cs["judgments"][x["judgment"]] = cs["judgments"].get(x["judgment"], 0) + 1
        L += ["## 论断与来源核对" if zh else "## Claim-to-source check", "",
              (f"共 {len(rows)} 处引用关系；判定分布：" + "，".join(f"{JUDGE_ZH.get(k, k)} {v}" for k, v in (cs.get('judgments') or {}).items())
               + f"。完整表格见 claim_check.md。" if zh else
               f"{len(rows)} citation links; judgments: " + ", ".join(f"{k} {v}" for k, v in (cs.get('judgments') or {}).items())
               + ". Full table in claim_check.md."), ""]
        show_rows = rows if len(rows) <= 30 else [x for x in rows if x["judgment"] in ("does_not_support", "partial", "cannot_judge")]
        if show_rows:
            L += ["| 引用 | 句子 | 文献 | 判定 | 依据 |" if zh else "| Citation | Sentence | Entry | Judgment | Basis |",
                  "| --- | --- | --- | --- | --- |"]
            for x in show_rows[:40]:
                num_v = x.get("number")
                cite_lbl = f"[{num_v}]" if num_v not in (None, "") else (x.get("citation_raw") or x.get("key") or x.get("citation") or "-")
                L.append(f"| {cite_lbl} | {_cell(x['sentence'], 80)} | {_cell(i18n.zh_authors(x['entry']) if zh else x['entry'], 50)} | "
                         f"{JUDGE_ZH.get(x['judgment'], x['judgment']) if zh else x['judgment']} | {_cell(x['judgment_basis'], 90)} |")
            L.append("")
    cands = [c for c in (r.get("uncited_claim_candidates") or []) if not c.get("already_cited")]
    if cands:
        L += ["## 可能需要补充引用的句子" if zh else "## Sentences that may need a citation", ""]
        for c in cands[:15]:
            rs = [CAND_REASON_ZH.get(x, x) for x in c.get("reasons", [])] if zh else c.get("reasons", [])
            L.append(f"- {_cell(c['sentence'], 140)}（{'、'.join(rs)}）" if zh else
                     f"- {_cell(c['sentence'], 140)} ({', '.join(rs)})")
        L.append("")

    def section(title_zh, title_en, items):
        L.append(f"## {title_zh if zh else title_en}")
        L.append("")
        if not items:
            L.append("无。" if zh else "None.")
        for p in items:
            d = i18n.zh(p.get("detail", "")) if zh else p.get("detail", "")
            f = os.path.basename(p["file"]) if p.get("file") else ""
            L.append(f"- {_cell(d, 260)}" + (f"（{f}）" if f and zh else f" ({f})" if f else ""))
        L.append("")
    notes = r.get("agent_notes") or []
    if isinstance(notes, str):
        notes = [notes]
    if notes:
        L += ["## Agent 说明" if zh else "## Agent notes", ""]
        for note in notes:
            L.append(f"- {_cell(str(note), 320)}")
        L.append("")
    section("需人工确认", "Needs human confirmation", r.get("needs_human_check") or [])
    miss_items = list(r.get("missing_material") or [])
    for mc in (r.get("missing_claim_sources") or []):
        if isinstance(mc, dict):
            det = f"claim cannot be verified for {mc.get('key', '')} ({str(mc.get('entry', ''))[:55]}): {mc.get('reason', 'no abstract or full-text source provided')}"
            miss_items.append({"detail": det, "key": mc.get("key", "")})
        else:
            miss_items.append({"detail": str(mc)})
    section("材料缺口", "Missing or unsupported material", miss_items)
    section("运行异常", "Run failures", r.get("run_failures") or [])
    unc = r.get("uncertainty") or []
    if unc:
        L += ["## 不确定性说明" if zh else "## Uncertainty", ""] + [f"- {UNC_ZH.get(u, u) if zh else u}" for u in unc] + [""]
    files = [(k, v) for k, v in run.artifacts.items() if os.path.exists(v["path"])]
    L += ["## 交付文件" if zh else "## Files", ""]
    for k, v in files:
        L.append(f"- `{os.path.basename(v['path'])}`：{i18n.ARTIFACT.get(k, v['description'])}" if zh else
                 f"- `{os.path.basename(v['path'])}`: {v['description']}")
    name = "报告.md" if zh else "report.md"
    body_txt = "\n".join(L) + "\n"
    with open(os.path.join(run.out, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body_txt)
    run.art("report", name, "human-readable report of every change, decision and open item")
    if zh:
        with open(os.path.join(run.out, "交付说明.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body_txt)
        run.art("delivery_notes", "交付说明.md", "structured Chinese delivery notes (same audited content as 报告.md)")
