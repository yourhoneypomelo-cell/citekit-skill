"""Chinese wording for every user-facing message. Messages are produced in English inside the toolkit and translated
here when the case is Chinese, so reports, problem lists and result.json read in the case language.
Patterns are tried in order; {0}, {1} ... refer to the regex groups.
"""
import re

PATTERNS = [
    (r"^dangling citation (.+?) in section '(.*?)': (.+?) has no entry; marked with '\?' in the output$",
     "{1}一节的引用 {0} 在参考文献表中没有对应条目（{2}），已在正文中标为“?”，请补充文献或删除该引用"),
    (r"^printed reference \[(.*?)\] (.+?): (\w+) is '(.*?)' in the manuscript but '(.*?)' in the library$",
     "参考文献表第[{0}]条（{1}）的{2}在稿件中为“{3}”，在文献库中为“{4}”，已按文献库著录，请确认"),
    (r"^printed reference \[(.*?)\] (.+?) has no record in the library; authenticity unverified, possibly fabricated(?:; DOI (.+?) to check)?$",
     "参考文献表第[{0}]条（{1}）在文献库中没有对应记录，真实性未经证实，疑似编造{2}"),
    (r"^possible duplicate (.+?) / (.+?): (\S+)$", "{0} 与 {1} 可能是同一文献（{2}），未自动合并，请人工确认"),
    (r"^possible duplicate via (\S+): (.+?) / (.+)$", "{1} 与 {2} 可能是同一文献（依据 {0}），未自动合并，请人工确认"),
    (r"^claim not supported by the cited work: '(.+?)' -> \[(.*?)\] (\S+): (.+)$",
     "论断与所引文献不符：“{0}” → [{1}] {2}：{3}"),
    (r"^case\.json not found in input directory$", "输入目录中没有 case.json"),
    (r"^plan file not found: (.+)$", "找不到修改计划文件：{0}"),
    (r"^plan JSON invalid: (.+)$", "修改计划 JSON 格式错误：{0}"),
    (r"^manuscript format not supported \(save as \.docx, \.md, \.tex or \.txt\)$", "稿件格式不受支持（请另存为 .docx、.md、.tex 或 .txt）"),
    (r"^the named manuscript is unusable; used this other manuscript-like file instead$", "指定的稿件无法使用，已改用该文件，请确认"),
    (r"^no manuscript file found \(md/txt/tex/docx\)$", "没有找到稿件文件（md/txt/tex/docx）"),
    (r"^manuscript could not be parsed$", "稿件无法解析"),
    (r"^manuscript is not readable text$", "稿件不是可读文本"),
    (r"^no reference library and no reference list in the manuscript$", "既没有文献库，稿件中也没有参考文献表"),
    (r"^work/result_overrides\.json is not valid JSON; ignored$", "work/result_overrides.json 格式错误，已忽略"),
    (r"^work/judgments\.json is not valid JSON; agent judgments ignored$", "work/judgments.json 格式错误，Agent 判定已忽略"),
    (r"^DOCX preview PDF not produced: no soffice$", "环境中没有 Office 渲染器，未生成 DOCX 的 PDF 预览（已生成 HTML 预览）"),
    (r"^record has updates/retraction notice$", "该文献有更正或撤稿通知，请核实"),
    (r"^(.+?): kept original wording \(low parse confidence, no library record\)$", "{0}：解析把握不高且文献库无记录，保留原著录文字"),
    (r"^(.+?): required fields missing: (.+?) \(left out, not invented\)$", "{0}：缺少必备字段 {1}（未编造，已留空）"),
    (r"^section numbers changed after (?:the move|section edits) \((.+?)\); check cross-references such as 第2节 / Section 2 in the text$",
     "章节调整后章节编号已更新（{0}），请检查正文中“第X节”等交叉引用"),
    (r"^stale prose section cross-references detected after section renumbering \((.+?)\); update via plan\.json 'replace_text'$",
     "章节重排后检出过时的正文交叉引用（{0}），可通过 plan.json 的 replace_text 同步更新"),
    (r"^unknown plan key '(.+?)' ignored; allowed: (.+)$", "修改计划中有未知字段“{0}”，已忽略；可用字段：{1}"),
    (r"^anchor occurs (\d+) times \(blocks (.+?)\); use a longer anchor or add \"block\"$", "定位文字出现 {0} 次（段落 {1}），请加长定位文字或指定 block"),
    (r"^anchor text not found(?:; closest sentence: (.+))?$", "找不到定位文字{0}"),
    (r"^reference not found: (.+?); (?:take keys from result\.json library_index|closest keys: (.+))$",
     "找不到文献 {0}（请从 library_index 取文献键；最接近键：{1}）"),
    (r"^citation key '(.+?)' is used by two different entries \(lines (.+?) and (.+?)\): '(.*?)' / '(.*?)'; \\cite\{.+?\} is ambiguous$",
     "BibTeX 键 {0} 被两条不同文献使用（第 {1} 行与第 {2} 行：“{3}”/“{4}”），\\cite 无法确定指向"),
    (r"^(\d+) entries could not be checked against an external database in this run; they are neither confirmed real nor flagged as fabricated$",
     "本次运行有 {0} 条文献无法与外部数据库核对，既未确认真实，也未判定为编造"),
    (r"^text manuscript; no rendering required$", "文本稿件，无需渲染"),
    (r"^no office renderer \(soffice\) found in this environment$", "环境中没有 Office 渲染器（soffice）"),
    (r"^DOCX contains (\d+) Word/Zotero/EndNote citation field code\(s\); visible text was synchronized — unlink fields in Word before clicking 'Update Fields' to keep edits$",
     "DOCX 包含 {0} 处 Word/Zotero/EndNote 动态引用域；可见文本已同步更新，请在 Word 中执行“转换为静态文本/取消链接域”后再点“更新域”，以免覆盖本次重排结果"),
    (r"^corrupt_docx$", "DOCX 文件已损坏或截断，无法读取"),
    (r"^corrupt_pdf$", "PDF 文件已损坏或结构异常，无法解析文本"),
    (r"^no_pdf_text_tool$", "环境中未找到 PDF 文本提取工具，无法读取该 PDF"),
    (r"^scanned_pdf_no_ocr_tool$", "扫描版 PDF（无文本层）且环境中无 OCR 工具，无法提取文字"),
    (r"^no BibTeX entries found$", "未解析到任何有效 BibTeX 条目（空文件或语法为空）"),
    (r"^(\S+) \((.+?)\): invalid_doi — (.+)$", "条目 `{0}`（{1}）：DOI 格式错误（{2}），未编造替代值，请核实补正"),
    (r"^(\S+): invalid_doi — (.+)$", "条目 `{0}`：DOI 格式错误（{1}），未编造替代值，请核实补正"),
    (r"^(\S+) \((.+?)\): (doi_not_found|doi_points_to_other_work|metadata_mismatch|mismatch) — (.+)$", "条目 `{0}`（{1}）：来源核验异常（{2}：{3}）"),
    (r"^claim cannot be verified \(missing abstract/full text\): (.+?) (\S+): (.+)$", "论断缺少原文/摘要无法核验：{0} `{1}`（{2}）"),
    (r"^claim cannot be verified for (\S+) \((.+?)\): (.+)$", "论断缺少原文/摘要无法核验：条目 `{0}`（{1}），缺少摘要或全文证据"),
]

STYLE_REASON = [
    (r"^task text mentions '(.+)'$", "任务说明中提到“{0}”"),
    (r"^case\.json (.+?) = (.+)$", "case.json 字段 {0} = {1}"),
    (r"^default for (\w+) citations \(no style named in the case\)$", "案例未指定格式，按{0}引用体系的默认格式"),
    (r"^default \(no style named in the case\)$", "案例未指定格式，使用默认格式"),
    (r"^command line$", "命令行参数"),
    (r"^plan\.json$", "修改计划"),
]

SYSTEM = {"numeric": "顺序编码制", "authoryear": "著者—出版年制", "latex": "LaTeX \\cite 键", "pandoc": "pandoc [@key]",
          "footnote": "脚注", "none": "无", "none (library only)": "无（仅文献库）", "list order": "按文献库顺序"}
STYLE = {"gbt7714-numeric": "GB/T 7714—2015 顺序编码制", "gbt7714-authoryear": "GB/T 7714—2015 著者—出版年制",
         "gbt7714-2025-numeric": "GB/T 7714—2025 顺序编码制", "gbt7714-2025-authoryear": "GB/T 7714—2025 著者—出版年制",
         "apa7": "APA 第 7 版", "vancouver": "Vancouver", "ieee": "IEEE", "nature": "Nature", "acs": "ACS"}

ARTIFACT = {
    "audit_before": "原稿与文献库的审计结果", "audit_after": "修改后稿件与参考文献表的终检结果",
    "dedupe_report": "去重合并记录：规则、证据、字段冲突，以及待确认的疑似重复",
    "manuscript": "修改后的可编辑稿件", "manuscript_text": "修改后 DOCX 的纯文本视图",
    "library_bib": "与稿件同步的文献库（BibTeX，citation_number 为表中编号）", "library_ris": "与稿件同步的文献库（RIS）",
    "library_json": "与稿件同步的文献库（CSL-JSON）", "library_all": "完整文献库：表中文献加全部未引用记录，未删除任何条目",
    "reference_list": "按目标格式著录的参考文献表", "citation_map": "新旧编号对照、每处引用标记的改动及所在句子、表与文献库的匹配",
    "verification": "逐条来源核验（DOI/Crossref）及字段差异", "claim_check": "逐处引用的论断—来源核对（句子、文献、证据、判定、依据）",
    "claim_check_md": "论断—来源核对表（Markdown）", "change_log": "全部改动的顺序记录",
    "manuscript_diff": "原稿到修改稿的差异（统一 diff 格式）", "report": "整理报告：改动、决定和待确认事项",
    "missing_fields": "各条文献相对目标格式缺少的字段（未编造）", "preview_pdf": "修改后 DOCX 的 PDF 预览",
    "preview_html": "修改后 DOCX 的 HTML 预览（保留上标）",
    "provenance": "输入/文献库/产物 SHA-256 溯源快照与引用血缘清单",
}


def _fill(tpl, m):
    groups = [g or "" for g in m.groups()]
    out = tpl
    for i, g in enumerate(groups):
        out = out.replace("{" + str(i) + "}", g)
    return out


def zh(msg: str) -> str:
    if not msg:
        return msg
    for rx, tpl in PATTERNS:
        m = re.match(rx, msg, re.S)
        if m:
            t = _fill(tpl, m)
            if "疑似编造" in t and m.lastindex and m.lastindex >= 3 and m.group(3):
                t = t.replace("疑似编造" + m.group(3), f"疑似编造；请核对 DOI {m.group(3)}")
            if rx.startswith("^anchor text not found") and m.group(1):
                t = f"找不到定位文字；最接近的句子：{m.group(1)}"
            return t
    return msg


def zh_style_reason(msg: str) -> str:
    for rx, tpl in STYLE_REASON:
        m = re.match(rx, msg or "")
        if m:
            t = _fill(tpl, m)
            return t.replace("按numeric", "按顺序编码制").replace("按authoryear", "按著者—出版年制")
    return msg


def zh_authors(summary: str) -> str:
    """'王明 et al. (2020)' -> '王明 等 (2020)' for Chinese names."""
    return re.sub(r"([\u4e00-\u9fff·]{1,6}) et al\.", r"\1 等", summary or "")
