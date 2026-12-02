"""Find the case's manuscript, reference library, source texts and task options from /input.

The case format is not public, so discovery reads case.json for explicit paths first, then sniffs file
contents. Every decision is recorded with its reason so the agent (and a reviewer) can check it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile

from . import bibparse
from . import manuscript as M

TEXT_EXT = (".md", ".markdown", ".txt", ".tex", ".ltx", ".rmd", ".qmd", ".rst", ".html", ".htm")
LIB_EXT = (".bib", ".bibtex", ".ris", ".enw", ".nbib", ".json", ".xml", ".csl", ".txt", ".refs")
SKIP_NAMES = {"case.json", "task.md", "result.json", "resources.yaml", "resources.yml"}

MANUSCRIPT_HINT = re.compile(r"manuscript|draft|paper|article|稿|正文|论文|main|chapter|section|thesis|report|text", re.I)
LIBRARY_HINT = re.compile(r"librar|biblio|refer|refs|citation|文献|zotero|endnote|cnki|mendeley|export|\.bib|\.ris", re.I)
SOURCE_HINT = re.compile(r"source|fulltext|full_text|abstract|evidence|原文|摘要|pdf|papers?/|sources?/", re.I)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


SKIP_DIRS = {"__pycache__", "node_modules", "original", "citekit_cache"}
SKIP_FILE_RE = re.compile(r"(?:^|[\\/])(?:plan[\w\-]*\.json|judgments\.json|result_overrides\.json|result\.json|"
                          r"[^\\/]*\.revised\.[^\\/]+|claim_check\.\w+|audit_(?:before|after)\.json|change_log\.json|"
                          r"citation_map\.json|dedupe_report\.json|verification\.json)$", re.I)


def walk(root: str, limit: int = 400) -> list:
    out = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".") and d not in SKIP_DIRS]
        for f in fn:
            p = os.path.normpath(os.path.join(dp, f))
            if SKIP_FILE_RE.search(p):
                continue
            out.append(p)
            if len(out) >= limit:
                return out
    return out


def _flatten(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _flatten(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _flatten(v, f"{prefix}[{i}]")
    else:
        yield prefix, obj


def load_case(input_dir: str) -> dict:
    p = os.path.join(input_dir, "case.json")
    if not os.path.exists(p):
        return {"_missing": True}
    try:
        with open(p, "rb") as fh:
            return json.loads(M.decode(fh.read()))
    except (ValueError, OSError) as exc:
        return {"_error": f"case.json unreadable: {exc}"}


def _resolve(path_value: str, roots: list) -> str:
    if not isinstance(path_value, str) or len(path_value) > 400 or "\n" in path_value:
        return ""
    cands = [path_value] if os.path.isabs(path_value) else []
    for r in roots:
        cands.append(os.path.join(r, path_value))
        cands.append(os.path.join(r, os.path.basename(path_value)))
    for c in cands:
        if os.path.isfile(c):
            return os.path.normpath(c)
    return ""


def classify_file(path: str) -> dict:
    low = path.lower()
    info = {"path": path, "size": os.path.getsize(path), "ext": os.path.splitext(low)[1]}
    if low.endswith(".pdf"):
        info["kind"] = "pdf"
        return info
    if low.endswith(".docx"):
        try:
            with zipfile.ZipFile(path) as z:
                z.getinfo("word/document.xml")
            info["kind"] = "docx"
        except (zipfile.BadZipFile, KeyError, OSError):
            info["kind"] = "corrupt_docx"
        return info
    if low.endswith((".doc", ".odt", ".rtf", ".pages", ".wps")):
        info["kind"] = "unsupported_document"
        return info
    if low.endswith(".xlsx"):
        if bibparse.peek_xlsx_headers(path):
            info["kind"] = "library"
            info["lib_format"] = "xlsx"
        else:
            info["kind"] = "other_binary"
        return info
    if low.endswith((".csv", ".tsv")):
        try:
            with open(path, "rb") as fh:
                raw_h = fh.read(32768)
            if len(raw_h) == 32768 and b"\n" in raw_h:
                raw_h = raw_h.rsplit(b"\n", 1)[0]
            head_txt = M.decode(raw_h)
            if bibparse.looks_like_bib_csv(head_txt, path):
                info["kind"] = "library"
                info["lib_format"] = "csv"
                return info
        except OSError:
            pass
        info["kind"] = "table"
        return info
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".tif", ".tiff", ".bmp", ".svg", ".zip", ".gz", ".pptx")):
        info["kind"] = "other_binary"
        return info
    try:
        read_limit = 20_000_000 if low.endswith(".json") else 400_000
        with open(path, "rb") as fh:
            data = fh.read(read_limit)
    except OSError:
        info["kind"] = "unreadable"
        return info
    if b"\x00" in data[:2000] and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        info["kind"] = "binary"
        return info
    if len(data) == read_limit and not low.endswith(".json") and b"\n" in data:
        data = data.rsplit(b"\n", 1)[0]
    text = M.decode(data)
    fmt = bibparse.sniff(text, path)
    info["lib_format"] = fmt
    n_refs = 0
    if fmt != "reflist":
        info["kind"] = "library"
        return info
    if low.endswith(".json"):
        info["kind"] = "json_other"
        return info
    items = bibparse.split_reference_list(text)
    n_refs = sum(1 for num, s, _ in items if num is not None and len(s) > 20)
    paras = [p for p in re.split(r"\n\s*\n", text) if len(p.strip()) > 80]
    has_ref_head = bool(re.search(r"^\s*(?:#+\s*)?(?:references|bibliography|参考文献)\s*$", text, re.I | re.M))
    cites = len(re.findall(r"\[\d{1,3}(?:[,\-–]\s*\d{1,3})*\]|\[\^[^\]]+\]|\\cite\w*\{|\(\w[^()]{0,60}(?:19|20)\d\d\)", text))
    if low.endswith((".tex", ".ltx")) or re.search(r"\\documentclass|\\section\{", text):
        info["kind"] = "manuscript"
    elif n_refs >= 3 and n_refs >= len(paras) * 0.6 and not has_ref_head:
        info["kind"] = "reference_list"
    elif cites >= 1 or has_ref_head or len(paras) >= 3:
        info["kind"] = "manuscript"
    elif (low.endswith((".md", ".markdown", ".rmd", ".qmd")) or re.search(r"^#{1,6}\s+\S", text, re.M)) and \
            not SOURCE_HINT.search(os.path.basename(low)) and len(text.strip()) >= 20:
        info["kind"] = "manuscript"
    else:
        info["kind"] = "text"
    info["citation_markers"] = cites
    info["numbered_items"] = n_refs
    return info


def _role_items(case) -> list:
    """[(role_text, path)] from list items like {"role": "draft", "path": "..."} anywhere in case.json."""
    out = []
    stack = [case]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            path = next((x[k] for k in ("path", "file", "filename", "uri", "location") if isinstance(x.get(k), str)), None)
            if path:
                role = " ".join(str(x.get(k, "")) for k in ("role", "type", "kind", "name", "description", "label", "id"))
                out.append((role, path))
            stack.extend(v for v in x.values() if isinstance(v, (dict, list)))
        elif isinstance(x, list):
            stack.extend(v for v in x if isinstance(v, (dict, list)))
    return out


def discover(input_dir: str, task_text: str = "", override: dict = None) -> dict:
    case = load_case(input_dir)
    roots = [input_dir, os.path.join(input_dir, "materials"), os.path.join(input_dir, "files"), "/app/input", os.getcwd()]
    files = [f for f in walk(input_dir) if os.path.basename(f) not in SKIP_NAMES]
    if override:
        for role in ("manuscript", "library"):
            for p in override.get(role) or []:
                if os.path.isfile(p):
                    p = os.path.normpath(p)
                    if p not in files:
                        files.append(p)
    if not files:
        for extra in ("/app/input", "/app/materials", "/data"):
            if os.path.isdir(extra) and os.path.abspath(extra) != os.path.abspath(input_dir):
                files += [f for f in walk(extra, 200) if f not in files]
    decisions = []
    explicit = {"manuscript": [], "library": [], "source": []}
    if override:
        for role in ("manuscript", "library"):
            for p in override.get(role) or []:
                if os.path.isfile(p):
                    explicit[role].append(os.path.normpath(p))
                    decisions.append({"file": os.path.normpath(p), "role": role, "reason": f"--{role} command-line option"})
    for role_text, v in _role_items(case if isinstance(case, (dict, list)) else {}):
        p = _resolve(v, roots)
        if not p:
            continue
        rl = role_text.lower()
        role = ("library" if LIBRARY_HINT.search(rl) else "manuscript" if MANUSCRIPT_HINT.search(rl) or re.search(r"draft|稿", rl) else
                "source" if SOURCE_HINT.search(rl) else "")
        if role and p not in explicit[role] and not (override and override.get(role)):
            explicit[role].append(p)
            decisions.append({"file": p, "role": role, "reason": f"case.json item with role '{role_text.strip()}'"})
        elif p not in files:
            files.append(p)
    for k, v in _flatten(case if isinstance(case, dict) else {}):
        if not isinstance(v, str):
            continue
        p = _resolve(v, roots)
        if not p:
            continue
        if any(p in explicit[r] for r in explicit):
            continue
        kl = re.sub(r"\[\d+\]", "", k).lower()
        if re.search(r"(?:^|\.)(?:path|file|filename|uri|location)$", kl):
            if p not in files:
                files.append(p)
            continue
        role = ("library" if LIBRARY_HINT.search(kl) else "manuscript" if MANUSCRIPT_HINT.search(kl) else
                "source" if SOURCE_HINT.search(kl) else "")
        if role and not (override and override.get(role)):
            explicit[role].append(p)
            decisions.append({"file": p, "role": role, "reason": f"case.json field '{k}'"})
        elif p not in files:
            files.append(p)
    infos = {}
    for f in files:
        try:
            infos[f] = classify_file(f)
        except OSError as exc:
            infos[f] = {"path": f, "kind": "unreadable", "error": str(exc)}
    manuscripts = list(dict.fromkeys(explicit["manuscript"]))
    libraries = list(dict.fromkeys(explicit["library"]))
    sources = list(dict.fromkeys(explicit["source"]))
    if not manuscripts:
        cands = [i for i in infos.values() if i["kind"] in ("manuscript", "docx")]
        cands.sort(key=lambda i: (bool(MANUSCRIPT_HINT.search(os.path.basename(i["path"]))), i.get("citation_markers", 0),
                                  i["kind"] == "docx", i["size"]), reverse=True)
        if cands:
            manuscripts = [cands[0]["path"]]
            decisions.append({"file": cands[0]["path"], "role": "manuscript",
                              "reason": f"content sniff: {cands[0]['kind']}, {cands[0].get('citation_markers', '?')} citation markers"})
            for c in cands[1:]:
                if SOURCE_HINT.search(c["path"]):
                    sources.append(c["path"])
                    decisions.append({"file": c["path"], "role": "source", "reason": "secondary text under a source-like path"})
                else:
                    decisions.append({"file": c["path"], "role": "secondary_manuscript",
                                      "reason": "another manuscript-like file; not edited, listed for the agent"})
    if not libraries:
        for i in infos.values():
            if i["path"] in manuscripts:
                continue
            if i["kind"] == "library" or (i["kind"] == "reference_list"):
                libraries.append(i["path"])
                decisions.append({"file": i["path"], "role": "library",
                                  "reason": f"content sniff: {i.get('lib_format', i['kind'])}"})
    for i in infos.values():
        p = i["path"]
        if p in manuscripts or p in libraries or p in sources:
            continue
        if i["kind"] == "pdf" or (i["kind"] == "text" and SOURCE_HINT.search(p)) or (i["kind"] == "text" and i["size"] > 400):
            sources.append(p)
            decisions.append({"file": p, "role": "source", "reason": f"{i['kind']} file, used as possible source text"})
        elif i["kind"] in ("manuscript", "docx") and manuscripts:
            # Skip spurious not_used warning when the agent explicitly passed a /app/work copy of the same manuscript
            if override and override.get("manuscript") and any(
                os.path.basename(p).lower() == os.path.basename(m).lower() for m in manuscripts
            ):
                continue
            # a manuscript-like file the case did not name: leave it alone, but say so, so a decoy is visible
            decisions.append({"file": p, "role": "not_used",
                              "reason": "manuscript-like file that case.json does not name; not edited, not merged into the library"})
    unsupported = [i for i in infos.values() if i["kind"] in ("unsupported_document", "corrupt_docx", "binary", "unreadable")]
    opts = task_options(case, task_text)
    return {"case": case, "files": list(infos.values()), "manuscripts": manuscripts, "libraries": libraries,
            "sources": sources, "decisions": decisions, "unsupported": unsupported, "options": opts}


STYLE_PAT = [
    (re.compile(r"GB\s*/?\s*T\s*7714\s*[-—–]?\s*2025[^\n]{0,30}?(?:著者|author)", re.I), "gbt7714-2025-authoryear"),
    (re.compile(r"GB\s*/?\s*T\s*7714\s*[-—–]?\s*2025", re.I), "gbt7714-2025-numeric"),
    (re.compile(r"GB\s*/?\s*T\s*7714[^\n]{0,30}?(?:著者|author)", re.I), "gbt7714-authoryear"),
    (re.compile(r"GB\s*/?\s*T\s*7714|国标", re.I), "gbt7714-numeric"),
    (re.compile(r"\bAPA(?:\s*7(?:th)?)?\b", re.I), "apa7"),
    (re.compile(r"\bNature\s*(?:journal\s+)?(?:style|format|citation|reference|格式|样式|体例)|(?:format(?:ted)?\s+(?:strictly\s+)?(?:in|as|to)|按|按照|采用|使用|遵循|符合|转换为|改为|转为|统一为|输出为|目标格式[:：]?)\s*Nature\b", re.I), "nature"),
    (re.compile(r"\bACS\s*(?:journal\s+)?(?:style|format|citation|reference|格式|样式|体例)|(?:format(?:ted)?\s+(?:strictly\s+)?(?:in|as|to)|按|按照|采用|使用|遵循|符合|转换为|改为|转为|统一为|输出为|目标格式[:：]?)\s*ACS\b", re.I), "acs"),
    (re.compile(r"\bVancouver\b|\bICMJE\b|\bAMA\b", re.I), "vancouver"),
    (re.compile(r"\bIEEE\b", re.I), "ieee"),
    (re.compile(r"著者[-—–]?出版年制?", re.I), "gbt7714-authoryear"),
    (re.compile(r"顺序编码制?", re.I), "gbt7714-numeric"),
]
UNSUPPORTED_STYLE_RE = re.compile(
    r"\b(Science|RSC|Chicago|MLA|Harvard|Cell|Lancet|Springer|Elsevier)\s*(?:journal\s+)?(?:style|format|citation|reference|格式|样式|体例|注释体)|"
    r"(?:按|按照|采用|使用|遵循|符合|转换为|改为|转为|统一为|输出为|目标格式[:：]?\s*|format(?:ted)?\s+(?:strictly\s+)?(?:in|as|to)\s+)\s*(Science|RSC|Chicago|MLA|Harvard|Cell|Lancet|Springer|Elsevier)\b",
    re.I,
)
_STYLE_TOK = (
    r"GB\s*/?\s*T\s*7714(?:\s*[-—–]?\s*(?:2015|2025))?(?:\s*(?:顺序编码制?|著者[-—–]?出版年制?|numeric|author[- ]?year))?|"
    r"国标|顺序编码制?|著者[-—–]?出版年制?|APA(?:\s*7(?:th)?)?|IEEE|Vancouver|ICMJE|AMA|Nature|ACS|"
    r"Science|RSC|Chicago|MLA|Harvard|Cell|Lancet|Springer|Elsevier"
)
_NEGATED_STYLE_RE = re.compile(
    rf"\b(?:no|not|without|avoid|instead\s+of|rather\s+than|do\s+not\s+use|never\s+use|"
    rf"(?:originally|previously|formerly)\s+(?:uses?|used|using|in|formatted\s+in))\s+(?:{_STYLE_TOK})\b|"
    rf"(?:不要|不得|禁止|严禁|而非|不用|勿用|原本|原来|原先|此前)(?:使用|采用|按|套用|输出为|为|是)?\s*(?:{_STYLE_TOK})",
    re.I,
)
_CONVERT_TARGET_RE = re.compile(
    rf"(?:(?:convert|transform|reformat|change|switch)\s+(?:[^.,;。\n]{{0,55}}?\s+)?(?:to|into)\s+(?:strictly\s+)?|"
    rf"(?:转换为|改为|转为|统一为|输出为|目标格式[:：]?)\s*)"
    rf"(?P<st>{_STYLE_TOK})(?:\s*(?:journal\s+)?(?:style|format|citation|reference|格式|样式|体例|注释体))?",
    re.I,
)
_FORMAT_TARGET_RE = re.compile(
    rf"(?:format(?:ted)?\s+(?:[^.,;。\n]{{0,55}}?\s+)?(?:in|as|to)\s+(?:strictly\s+)?|"
    rf"(?:按|按照|采用|使用|遵循|符合|保持|维持|沿用)\s*)"
    rf"(?P<st>{_STYLE_TOK})(?:\s*(?:journal\s+)?(?:style|format|citation|reference|格式|样式|体例|注释体))?",
    re.I,
)


def _match_style_snippet(text: str) -> tuple:
    """Return (native_style, unsupported_style, matched_text) for a positive style snippet."""
    for rx, st in STYLE_PAT:
        m = rx.search(text)
        if m:
            return st, "", m.group(0)
    um = UNSUPPORTED_STYLE_RE.search(text)
    if um:
        return "", (um.group(1) or um.group(2) or ""), um.group(0)
    # Direct bare style token inside an explicit target clause
    m_raw = re.search(r"\b(Science|RSC|Chicago|MLA|Harvard|Cell|Lancet|Springer|Elsevier)\b", text, re.I)
    if m_raw:
        return "", m_raw.group(1), m_raw.group(0)
    return "", "", ""


def task_options(case: dict, task_text: str) -> dict:
    blob = json.dumps(case, ensure_ascii=False) + "\n" + (task_text or "")
    blob_style = _NEGATED_STYLE_RE.sub(" ", blob)
    opts = {"style": "", "style_reason": "", "unsupported_style": "", "actions": [], "offline": False}
    for k, v in _flatten(case if isinstance(case, dict) else {}):
        kl = k.lower()
        if isinstance(v, str) and re.search(r"style|format|规范|格式|csl", kl) and len(v) < 80:
            v_pos = _NEGATED_STYLE_RE.sub(" ", v)
            for rx, st in STYLE_PAT:
                if rx.search(v_pos):
                    opts["style"], opts["style_reason"] = st, f"case.json {k} = {v}"
                    break
            if not opts["style"]:
                um = re.search(r"\b(Science|RSC|Chicago|MLA|Harvard|Cell|Lancet|Springer|Elsevier)\b", v_pos, re.I)
                if um:
                    opts["unsupported_style"] = um.group(1)
        if opts["style"] or opts["unsupported_style"]:
            break
    # Pass 1a: explicit conversion-target clauses ("convert X to Y", "将 X 转换为 Y") always outrank current-format mentions
    for rx_pass in (_CONVERT_TARGET_RE, _FORMAT_TARGET_RE):
        if opts["style"] or opts["unsupported_style"]:
            break
        for tm in rx_pass.finditer(blob_style):
            st, unsup, _ = _match_style_snippet(tm.group("st") + " style")
            if st:
                opts["style"], opts["style_reason"] = st, f"task text mentions '{tm.group(0).strip()}'"
                break
            if unsup:
                opts["unsupported_style"] = unsup
                break
    # Pass 2: general style mentions in positive text
    if not opts["style"] and not opts["unsupported_style"]:
        for rx, st in STYLE_PAT:
            m = rx.search(blob_style)
            if m:
                opts["style"], opts["style_reason"] = st, f"task text mentions '{m.group(0)}'"
                break
    if not opts["style"] and not opts["unsupported_style"]:
        um = UNSUPPORTED_STYLE_RE.search(blob_style)
        if um:
            opts["unsupported_style"] = um.group(1) or um.group(2) or ""
    # Strip benign phrases ('删除重复', '不要删除', 'remove duplicates') before checking explicit entry-removal intent
    blob_for_remove = re.sub(
        r"(?:删除|删去|去除|移除)\s*重复[^\n。.;；]{0,12}|(?:不要|不得|不可|请勿|勿)(?:删除|删去|改动)|"
        r"\b(?:remove|delete)\s+duplicates?\b|\bdo\s+not\s+(?:remove|delete)\b", "", blob, flags=re.I)
    acts = {"insert": r"插入|insert|add citations?|补充引用|添加引用|补引|补充.{0,6}文献",
            "renumber": r"编号|renumber|reorder|顺序|重排|调序",
            "dedupe": r"去重|dedup|duplicate|重复|合并",
            "format": r"格式|format|style|GB\s*/?\s*T|APA|转换|convert",
            "verify": (
                r"核验|核实|查验|真伪|真实性?|虚假|伪造|幻觉|编造|"
                r"(?:检查|核查|排查|检测|识别).{0,8}撤稿|\b(?:check|screen|detect|audit)\b.{0,14}\bretract\w*|"
                r"\bverify\b|\bvalidation\b|\bauthentic(?:ity)?\b|\bfabricat\w*|\bhallucinat\w*|\bfake\b|\bCrossref\b|\bOpenAlex\b|"
                r"(?:查|验证|核对|校验).{0,8}DOI|DOI.{0,10}(?:有效|合法|存在|真伪|格式)|\bcheck.{0,12}DOI\b|"
                r"元数据.{0,6}(?:错误|不符|一致|核对|错配)|metadata\s*(?:mismatch|error|verif|check)"
            ),
            "consistency": (
                r"(?:论断|主张|陈述|句子|原文|摘要|内容|引用|文献).{0,10}(?:一致|支持|相符|核对|核查)|"
                r"(?:一致|支持|相符)性?(?:核查|核对|检查|检验|判断|评估)|"
                r"逐句(?:核对|核查|检查)|是否支持|能否支持|不支持|"
                r"\bclaim[s]?\b|\bsupport(?:s|ed|ing)?\b.{0,18}\b(?:claim|statement|sentence|citation)|"
                r"\b(?:consistency|faithfulness)\s+(?:check|verif|audit)\b|\bcheck\s+(?:whether|if)\s+(?:each|the)\s+(?:cited|citation|claim)"
            ),
            "remove": r"删除|删去|remove|delete|撤稿|撤回|retract",
            "replace": r"替换.{0,8}(?:引用|文献|条目)|改为引用|换成.{0,8}文献|\breplace\s+(?:citation|reference|ref)\b",
            "move_section": r"调换章节|移动章节|章节调序|合并章节|合并.{0,12}(?:节|章|部分|到|入|并入)|调到第|移到第|调至|(?:移|调|放)(?:到|至)[^\n]{1,20}之前|move section|reorder section|swap section|merge sections?|merge\s+.{1,30}\binto\b|move (?:the )?section"}
    for a, rx in acts.items():
        target_blob = blob_for_remove if a == "remove" else blob
        if re.search(rx, target_blob, re.I):
            opts["actions"].append(a)
    if re.search(r"offline|no network|离线|不联网|禁止联网", blob, re.I):
        opts["offline"] = True
    if re.search(r"保持(?:现有|原有?|原来)(?:的)?(?:文献)?(?:著录|格式|写法|文字)|仅重排(?:编号|顺序)|keep (?:the )?(?:existing|original) (?:entry )?wording|renumber only", blob, re.I):
        opts["keep_reference_wording"] = True
    if re.search(r"(?:引用|标注|体例|格式|风格).{0,6}不一致|统一为|改为顺序编码|改为著者|convert .{0,20}(?:to|into) (?:numeric|author)|混合", blob, re.I)             or re.search(r"(?:著者[-－—]?出版年|author[-\s]?year).{0,40}(?:顺序编码|numeric)", blob, re.I)             or re.search(r"(?:顺序编码|numeric).{0,40}(?:著者[-－—]?出版年|author[-\s]?year)", blob, re.I):
        opts["unify_system"] = True
    oc = case.get("output_contract") if isinstance(case, dict) else None
    opts["output_contract"] = oc
    return opts
