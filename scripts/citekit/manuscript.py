"""Manuscript model: blocks (paragraph-level units with exact separators), citation detection,
reference-section detection and sentence segmentation, for Markdown, plain text, LaTeX and DOCX.

Edits are applied per block through spans, so the output keeps every byte that was not changed.
"""
from __future__ import annotations

import re

from . import textnorm as tn

SUP_DIGITS = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
              "˒": ",", "⁻": "-", "‒": "-"}
TO_SUP = {v: k for k, v in SUP_DIGITS.items() if k not in ("˒", "‒")}
TO_SUP[","] = "˒"

REF_HEAD_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*|\\(?:section|chapter|subsection)\*?\{)?\s*(?:\d+[.\s]*)?"
    r"(References?|Bibliography|Works\s+Cited|Literature\s+Cited|Reference\s+List|Cited\s+Literature|参考文献|参\s*考\s*文\s*献|引用文献|主要参考文献)"
    r"\s*[:：]?\s*(?:\*\*|\})?\s*$", re.I)
POST_REF_HEAD_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*|\\(?:section|chapter|subsection)\*?\{)?\s*(?:[A-Z0-9一二三四五六七八九十]+[.\s、:：-]*)?"
    r"(附\s*录(?:\s*[A-Z0-9一二三四五六七八九十]+)?|附表|附图|致谢|致\s*谢|鸣谢|作者简介|补充材料|补充信息|补充数据|利益冲突声明|"
    r"Appendic(?:es)|Appendix(?:\s+[A-Z0-9]+)?|Supplementary\s+(?:Information|Material|Materials|Data|Methods|Notes|Figures?|Tables?)|"
    r"Extended\s+Data|Acknowledg(?:e)?ments?|Author\s+Contributions?|Funding|Ethics(?:\s+Statement)?|"
    r"Data\s+Availability|Code\s+Availability|Conflict(?:s)?\s+of\s+Interest|Competing\s+Interests?)"
    r"(?:[\s:：—–\-.、][^\n]{0,45})?(?:\*\*|\})?\s*$", re.I)
HEAD_RE = re.compile(r"^\s*(#{1,6})\s+\S|^\s*\\(?:part|chapter|section|subsection|subsubsection)\*?\{|^\s*\\appendix\b")
TEX_HEAD_LINE = re.compile(r"^\s*\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?\{[^{}]*\}")
CAPTION_RE = re.compile(
    r"^\s*(?:\*\*)?\s*(?:(?:Supplementary|Extended\s+Data)\s+)?(?:Figure|Fig\.|Table|Scheme|图|表|附图|附表)\s*(?:[A-Za-z][\-.]?)?\d+|\\caption\{",
    re.I,
)

NUM_LIST = r"\d{1,4}(?:\s*[,，、;；\-–—~～]\s*\d{1,4})*"
NUMERIC_PATTERNS = [
    ("sup_html", re.compile(r"<sup>\s*\[?\s*(" + NUM_LIST + r")\s*\]?\s*</sup>")),
    ("sup_caret", re.compile(r"\^\s*\[\s*(" + NUM_LIST + r")\s*\]\s*\^|\^\[(" + NUM_LIST + r")\]|\^(" + NUM_LIST + r")\^")),
    ("bracket_chain", re.compile(r"(?<![\\$!\]])\[\s*(" + NUM_LIST + r")\s*\]((?:\s*(?:[\-–—~～]|[,，、])?\s*\[\s*" + NUM_LIST +
                                 r"\s*\])+)(?!\s*[(:])")),
    ("bracket", re.compile(r"(?<![\\$!\]])\[\s*(" + NUM_LIST + r")\s*\](?!\s*[(:])")),
    ("fullwidth", re.compile(r"[［【]\s*(" + NUM_LIST + r")\s*[］】]")),
    ("unicode_sup", re.compile(r"(?<=[^\s\d⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺^])([⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[˒,‒\-⁻][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*)(?![⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹])")),
]
CHAIN_PART = re.compile(r"\[\s*(" + NUM_LIST + r")\s*\]")
UNIT_BEFORE_SUP = re.compile(
    r"(?:^|[\s(（/·⋅×*\d])(?:[kmcμµunpd]?m|[kM]?g|mol|[mμµd]?L|[mk]?s|h|min|K|J|W|[kMG]?Pa|N|A|V|Ω|eV|Å|cm|mm|nm|km|dm|ft|in|bar|atm|[MGk]?Hz)$")
_SCI_MATH_BEFORE_SUP = re.compile(r"(?:^|[\s(（=+\-*/×·,，;；])[Rrxynzχptekij]$")
_ISOTOPE_AFTER_SUP = re.compile(
    r"^(?:H|He|Li|Be|B|C|N|O|F|Ne|Na|Mg|Al|Si|P|S|Cl|Ar|K|Ca|Ti|Cr|Mn|Fe|Co|Ni|Cu|Zn|Ga|Ge|As|Se|Br|Kr|Rb|Sr|Y|Zr|Nb|Mo|Ru|Rh|Pd|Ag|Cd|In|Sn|Sb|Te|I|Xe|Cs|Ba|La|Ce|Gd|Pt|Au|Hg|Tl|Pb|Bi|Th|U)(?![a-z])")
_CJK_NON_AUTHOR_RE = re.compile(
    r"标准|规范|规定|方法|指南|政策|协议|条例|法律|法规|报告|计划|方案|系统|模型|数据|研究|实验|调查|统计|会议|"
    r"文件|通知|公告|年鉴|公报|白皮书|蓝皮书|草案|版本|目录|清单|手册|教材|大纲|原则|制度|机制|体系|架构|平台|"
    r"工具|软件|算法|技术|工艺|材料|设备|装置|产品|行业|市场|国内|国外|国际|世界|全球|全国|我国|中国|国家|政府|"
    r"部门|机构|组织|协会|学会|委员会|联合|巴黎|京都|哥本哈根|根据|按照|依据|参考|关于|针对|截至|自从|由于|"
    r"表明|证明|指出|发现|显示|认为|提出|报道|证实|综述|探讨|分析|讨论|已有|近期|此前|早期|前人|文献|学者|结果|理论|可见|可知|此外|另见|参见|采用|该方法")
_CJK_LEAD_PREP_RE = re.compile(r"^(?:据|由|被|从|对|向|将|把|经|同)+")
_CJK_STRICT_LEAD_PREP_RE = re.compile(r"^(?:据|由|被|将|把)+")
_EN_NON_AUTHOR_SET = {
    "in", "the", "this", "these", "since", "from", "table", "figure", "fig", "eq", "section", "see", "as", "at", "by",
    "on", "for", "to", "with", "agreement", "protocol", "act", "standard", "standards", "directive", "regulation",
    "guideline", "guidelines", "convention", "treaty", "declaration", "report", "survey", "census", "manual", "guide",
    "code", "law", "rule", "policy", "plan", "program", "programme", "project", "framework", "model", "method",
    "system", "version", "release", "edition", "update", "review", "study", "analysis", "data", "dataset", "database",
    "index", "scale", "test", "trial", "score", "criteria", "classification", "council", "committee", "commission",
    "parliament", "congress", "assembly", "summit", "conference", "forum", "workshop", "symposium", "meeting",
    "part", "chapter", "appendix", "box", "scheme", "chart", "graph", "panel", "year", "years", "period", "era",
}


def _is_scientific_sup(text: str, s: int, e: int) -> bool:
    """True when a bare superscript at [s:e] looks like scientific/math notation (R², 10⁶, ¹³C, µm²) rather than a citation."""
    pre = text[max(0, s - 10):s]
    if UNIT_BEFORE_SUP.search(pre):
        return True
    if pre and pre[-1].isdigit():
        return True
    if _SCI_MATH_BEFORE_SUP.search(pre):
        return True
    if (s == 0 or text[s - 1] in " \t\n(（[,;，；、-–/") and _ISOTOPE_AFTER_SUP.match(text[e:e + 4]):
        return True
    return False


def _plausible_narrative_author(author: str) -> bool:
    a = author.strip()
    if not a:
        return False
    if tn.has_cjk(a):
        if _CJK_NON_AUTHOR_RE.search(a):
            return False
        from . import pinyin_surnames
        def _cjk_person_ok(name: str) -> bool:
            if not (1 <= len(name) <= 4):
                return False
            if len(name) == 4 and name[:2] not in pinyin_surnames.SURNAMES:
                return False
            return bool(pinyin_surnames.readings(name))
        if a.endswith(("等", "等人")):
            core = re.sub(r"等人?$", "", a)
            return _cjk_person_ok(core)
        if "和" in a or "与" in a or "、" in a:
            parts = [p for p in re.split(r"[和与、]", a) if p]
            return len(parts) == 2 and all(_cjk_person_ok(p) for p in parts)
        if not (2 <= len(a) <= 4):
            return False
        if len(a) == 4 and a[:2] not in pinyin_surnames.SURNAMES:
            return False
        return bool(pinyin_surnames.readings(a))
    first = a.split()[0].rstrip(".,").lower()
    return first not in _EN_NON_AUTHOR_SET
TEXTUAL_RE = re.compile(r"(?:(?<![\w])(?:Refs?\.|[Rr]eferences?)\s+|文献\s*(?![\[［]))(\d{1,4}(?:\s*(?:,|and|&|–|-|和|、|至)\s*\d{1,4})*)")
LATEX_CITE_RE = re.compile(r"\\(cite|citep|citet|citealp|citealt|parencite|textcite|autocite|footcite|supercite|"
                           r"citeauthor|citeyear|nocite|Cite|Citep|Citet|Parencite|Textcite|Autocite|smartcite)\*?"
                           r"((?:\s*\[[^\]]*\]){0,2})\s*\{([^}]*)\}")
PANDOC_RE = re.compile(r"\[([^\[\]]*?-?@[\w:.#$%&\-+?<>~/]+[^\[\]]*)\]")
AUTHOR_TOKEN = (
    r"(?:(?:(?<![A-Za-z])(?:van|von|de|der|den|da|di|del|la|le|du|dos|ten|ter)\s+)*(?<![A-Za-z])[A-Z][A-Za-z'’\-]+"
    r"(?:\s+(?<![A-Za-z])(?:van|von|de|der|den|da|di|del|la|le|du|dos|ten|ter)\s+[A-Z][A-Za-z'’\-]+)*"
    r"|[\u4e00-\u9fff·]{1,6})"
)
_AY_CORP_TOKEN = r"(?:[A-Z][A-Za-z'’\-]+(?:\s+(?:of|the|for|and|on|in|&|[A-Z][A-Za-z'’\-]+)){1,6}|[\u4e00-\u9fff]{3,16})"
_AY_YEAR_LIST = r"(?:(?:1[5-9]\d\d|20\d\d)[a-z]?(?:\s*[,，]\s*(?:(?:1[5-9]\d\d|20\d\d)[a-z]?|[a-z]))*|n\.d\.)"
AY_ITEM_RE = re.compile(
    r"^\s*(?:see\s+|e\.g\.,?\s+|cf\.\s+|参见|如|见)?((?:" + AUTHOR_TOKEN +
    r"(?:\s*(?:,\s*)?(?:et\s+al\.?|等人?|and\s+" + AUTHOR_TOKEN + r"|&\s*" + AUTHOR_TOKEN + r"|和" + AUTHOR_TOKEN +
    r"|与" + AUTHOR_TOKEN + r"|、\s*" + AUTHOR_TOKEN + r"))?|" + _AY_CORP_TOKEN + r"))\s*[,，]?\s*(" + _AY_YEAR_LIST + r")"
    r"(?:\s*[,，:：]\s*(?:p{1,2}\.\s*)?[\d\-–]+)?\s*$")
AY_PAREN_RE = re.compile(r"[(（]([^()（）]{3,300}?(?:(?:1[5-9]\d\d|20\d\d)[a-z]?|n\.d\.)[^()（）]{0,40})[)）]")
AY_NARRATIVE_RE = re.compile(
    r"(" + AUTHOR_TOKEN + r"(?:\s+(?:et\s+al\.?|and\s+" + AUTHOR_TOKEN + r"|&\s*" + AUTHOR_TOKEN + r")|等人?|和" +
    AUTHOR_TOKEN + r"|与" + AUTHOR_TOKEN + r"|、" + AUTHOR_TOKEN + r")?)\s*[(（]\s*(" + _AY_YEAR_LIST + r")"
    r"(?:\s*[,，:：]\s*p{1,2}\.\s*[\d\-–]+)?\s*[)）]")

ABBREV = ("et al.", "e.g.", "i.e.", "cf.", "Fig.", "Figs.", "Eq.", "Eqs.", "Ref.", "Refs.", "No.", "Vol.", "vs.",
          "approx.", "Dr.", "Prof.", "Mr.", "Ms.", "pp.", "p.", "ca.", "etc.", "Inc.", "Ltd.", "Co.", "Jr.", "St.",
          "Tab.", "Sect.", "Ch.", "al.")


def expand_numbers(spec: str) -> list:
    s = "".join(SUP_DIGITS.get(c, c) for c in spec)
    s = tn.to_halfwidth_punct(tn.nfkc(s))
    out = []
    for part in re.split(r"\s*(?:[,;]|、|和|and|&)\s*", s):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:-|–|—|~|～|至)\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a < 200:
                out.extend(range(a, b + 1))
            else:
                out.extend([a, b])
        elif part.isdigit():
            out.append(int(part))
    return out


def compress_numbers(nums: list, dash: str = "–", sep: str = ",", min_range: int = 3) -> str:
    nums = sorted(set(nums))
    groups, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        run = nums[i:j + 1]
        if len(run) >= min_range:
            groups.append(f"{run[0]}{dash}{run[-1]}")
        else:
            groups.extend(str(n) for n in run)
        i = j + 1
    return sep.join(groups)


class Block:
    __slots__ = ("index", "text", "sep", "kind", "section", "level", "meta")

    def __init__(self, index, text, sep="", kind="body", section="", level=0, meta=None):
        self.index, self.text, self.sep, self.kind = index, text, sep, kind
        self.section, self.level, self.meta = section, level, meta or {}

    def to_dict(self):
        return {"index": self.index, "kind": self.kind, "section": self.section, "text": self.text}


class Manuscript:
    def __init__(self, fmt: str, blocks: list, path: str = "", docx=None, prefix: str = ""):
        self.fmt, self.blocks, self.path, self.docx, self.prefix = fmt, blocks, path, docx, prefix
        self.ref_range = None  # (first_block, last_block) inclusive, the reference list blocks incl. heading
        self.tex_bib = None
        self._classify()

    # ------------------------------------------------------------ structure
    def _classify(self):
        section = ""
        ref_start = None
        for b in self.blocks:
            if b.meta.get("part") in ("word/footnotes.xml", "word/endnotes.xml"):
                if ref_start is not None and self.ref_range is None:
                    self.ref_range = (ref_start, b.index - 1)
                b.kind = "footnote"
                b.section = "footnotes"
                continue
            if b.kind == "code":
                b.section = section
                continue
            t = b.text.strip()
            first = t.splitlines()[0] if t else ""
            if b.kind == "heading" or HEAD_RE.match(first) or (REF_HEAD_RE.match(first) and len(t) < 60) or (
                ref_start is not None and self.ref_range is None and len(t) < 80 and POST_REF_HEAD_RE.match(first)
            ):
                if REF_HEAD_RE.match(first):
                    ref_start = b.index
                    b.kind = "ref_heading"
                else:
                    if ref_start is not None and self.ref_range is None:
                        self.ref_range = (ref_start, b.index - 1)
                    b.kind = "heading"
                section = re.sub(r"^#+\s*|^\*\*|\*\*$|^\\\w+\*?\{|\}$", "", first).strip()
                b.section = section
                continue
            b.section = section
            if ref_start is not None and self.ref_range is None and not b.meta.get("textbox"):
                b.kind = "reference"
            elif CAPTION_RE.match(first):
                b.kind = "caption"
            elif first.startswith("|") or b.meta.get("table"):
                b.kind = "table"
            elif re.match(r"^\[\^[^\]]+\]:", first) or b.meta.get("footnote"):
                b.kind = "footnote"
            elif b.kind not in ("heading", "ref_heading"):
                b.kind = b.kind if b.kind in ("caption", "table", "footnote", "code", "math") else "body"
        if ref_start is not None and self.ref_range is None:
            self.ref_range = (ref_start, len(self.blocks) - 1)
        if self.fmt == "tex":
            self._classify_tex()

    def _classify_tex(self):
        full = self.text()
        m = re.search(r"\\begin\{thebibliography\}", full)
        if m:
            for b in self.blocks:
                if "\\begin{thebibliography}" in b.text:
                    start = b.index
                    end = start
                    for b2 in self.blocks[start:]:
                        end = b2.index
                        if "\\end{thebibliography}" in b2.text:
                            break
                    self.ref_range = (start, end)
                    for b2 in self.blocks[start:end + 1]:
                        b2.kind = "reference"
                    break
        bm = re.search(r"\\(?:bibliography|addbibresource)\{([^}]*)\}", full)
        if bm:
            self.tex_bib = [x.strip() for x in bm.group(1).split(",") if x.strip()]
        in_code = False
        for b in self.blocks:
            if re.search(r"\\begin\{(figure|table)\*?\}", b.text):
                b.meta["float"] = True
            if re.search(r"\\begin\{(verbatim|lstlisting|minted)\}", b.text):
                in_code = True
            if in_code:
                b.kind = "code"
            if re.search(r"\\end\{(verbatim|lstlisting|minted)\}", b.text):
                in_code = False

    def text(self) -> str:
        return self.prefix + "".join(b.text + b.sep for b in self.blocks)

    def body_blocks(self):
        lo, hi = self.ref_range if self.ref_range else (None, None)
        for b in self.blocks:
            if lo is not None and lo <= b.index <= hi:
                continue
            if b.kind in ("code",):
                continue
            if b.kind == "footnote" and self.fmt in ("md", "txt") and re.match(r"^\s*\[\^[^\]]+\]:", b.text):
                continue
            yield b

    def ref_list_text(self) -> str:
        if not self.ref_range:
            return ""
        lo, hi = self.ref_range
        parts = [b.text for b in self.blocks[lo:hi + 1] if b.kind != "ref_heading"]
        return "\n".join(parts)

    def bibitems(self) -> list:
        """LaTeX \\bibitem list: [(key, text)]."""
        out = []
        txt = "\n".join(b.text for b in self.blocks[self.ref_range[0]:self.ref_range[1] + 1]) if self.ref_range else ""
        for m in re.finditer(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}(.*?)(?=\\bibitem|\\end\{thebibliography\}|$)", txt, re.S):
            out.append((m.group(1).strip(), re.sub(r"\s+", " ", m.group(2)).strip()))
        return out


# ---------------------------------------------------------------- loading
def _split_blocks(text: str) -> tuple:
    prefix = ""
    m = re.match(r"^(---\n.*?\n---\n)", text, re.S)
    if m:
        prefix, text = m.group(1), text[m.end():]
    parts = re.split(r"(\n[ \t]*\n(?:[ \t]*\n)*)", text)
    blocks = []
    for i in range(0, len(parts), 2):
        t = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        blocks.append(Block(len(blocks), t, sep))
    in_code = False
    for b in blocks:
        n_fence = b.text.count("```")
        if b.text.lstrip().startswith("```"):
            b.kind = "code"
            if n_fence % 2 == 1:
                in_code = not in_code
        elif in_code:
            b.kind = "code"
            if n_fence % 2 == 1:
                in_code = False
    return blocks, prefix


def load_text(text: str, fmt: str, path: str = "") -> Manuscript:
    blocks, prefix = _split_blocks(text)
    if fmt in ("md", "tex", "txt"):
        expanded = []
        if fmt == "tex":
            # In LaTeX a heading command may share its line with body text; each heading line is its own block
            # and every run of following lines is one body block.
            for b in blocks:
                cur = []
                for l in b.text.split("\n"):
                    m = TEX_HEAD_LINE.match(l)
                    if m and l[m.end():].strip():
                        if cur:
                            expanded.append(Block(0, "\n".join(cur), "\n"))
                            cur = []
                        expanded.append(Block(0, l[:m.end()], "\n"))
                        cur.append(l[m.end():])
                    elif HEAD_RE.match(l) or REF_HEAD_RE.match(l):
                        if cur:
                            expanded.append(Block(0, "\n".join(cur), "\n"))
                            cur = []
                        expanded.append(Block(0, l, "\n"))
                    elif re.match(r"^\s*\\(?:begin\{thebibliography\}|bibliographystyle\b|bibliography\b|printbibliography\b|end\{document\}|appendix\b)", l):
                        if cur:
                            expanded.append(Block(0, "\n".join(cur), "\n"))
                            cur = []
                        cur.append(l)
                    elif re.match(r"^\s*\\end\{thebibliography\}", l):
                        cur.append(l)
                        expanded.append(Block(0, "\n".join(cur), "\n"))
                        cur = []
                    else:
                        cur.append(l)
                if cur:
                    expanded.append(Block(0, "\n".join(cur), b.sep))
                elif expanded:
                    expanded[-1].sep = b.sep
            for i, b in enumerate(expanded):
                b.index = i
            blocks = expanded
            ms = Manuscript(fmt, blocks, path, prefix=prefix)
            return ms
        _fn_def_re = re.compile(r"^\s*\[\^[^\]]+\]:")
        for b in blocks:
            if b.kind == "code":
                expanded.append(b)
                continue
            lines = b.text.split("\n")
            if len(lines) > 1 and any(HEAD_RE.match(l) or REF_HEAD_RE.match(l) or POST_REF_HEAD_RE.match(l) or _fn_def_re.match(l) for l in lines):
                cur = []
                for l in lines:
                    is_hdr = bool(HEAD_RE.match(l) or REF_HEAD_RE.match(l) or POST_REF_HEAD_RE.match(l))
                    if is_hdr:
                        if cur:
                            expanded.append(Block(0, "\n".join(cur), "\n"))
                            cur = []
                        expanded.append(Block(0, l, "\n"))
                    elif _fn_def_re.match(l):
                        if cur:
                            expanded.append(Block(0, "\n".join(cur), "\n"))
                            cur = []
                        cur.append(l)
                    else:
                        cur.append(l)
                if cur:
                    expanded.append(Block(0, "\n".join(cur), b.sep))
                elif expanded:
                    expanded[-1].sep = b.sep
            else:
                expanded.append(b)
        for i, b in enumerate(expanded):
            b.index = i
        blocks = expanded
    ms = Manuscript(fmt, blocks, path, prefix=prefix)
    if ms.ref_range and fmt in ("md", "txt"):
        _split_ref_items(ms)
    return ms


def _split_ref_items(ms: Manuscript) -> None:
    """Make each reference list item its own block so it can be replaced or reordered."""
    lo, hi = ms.ref_range
    new = ms.blocks[:lo + 1]
    for b in ms.blocks[lo + 1:hi + 1]:
        lines = b.text.split("\n")
        starts = [i for i, l in enumerate(lines) if re.match(r"^\s*(?:[-*+]\s+)?(?:\[\d+\]|［\d+］|\d+[.．、)]\s|【\d+】)", l)]
        if len(starts) > 1:
            starts.append(len(lines))
            if starts[0] > 0:
                new.append(Block(0, "\n".join(lines[:starts[0]]), "\n", kind="reference"))
            for a, z in zip(starts, starts[1:]):
                new.append(Block(0, "\n".join(lines[a:z]), "\n", kind="reference"))
            new[-1].sep = b.sep
        else:
            new.append(b)
    count = len(new) - (lo + 1)
    rest = ms.blocks[hi + 1:]
    new.extend(rest)
    for i, b in enumerate(new):
        b.index = i
    ms.blocks = new
    ms.ref_range = (lo, lo + count)


def load(path: str, data: bytes = None) -> Manuscript:
    low = path.lower()
    if low.endswith(".docx"):
        from . import docx_io
        return docx_io.load_docx(path)
    if data is None:
        with open(path, "rb") as fh:
            data = fh.read()
    text = decode(data).replace("\r\n", "\n").replace("\r", "\n")
    fmt = "tex" if low.endswith((".tex", ".ltx")) or re.search(r"\\documentclass|\\begin\{document\}", text[:5000]) else (
        "md" if low.endswith((".md", ".markdown", ".rmd", ".qmd")) or re.search(r"^#{1,6}\s", text, re.M) else "txt")
    return load_text(text, fmt, path)


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- citations
def _overlaps(spans, s, e):
    return any(not (e <= a or s >= b) for a, b in spans)


def find_citations(ms: Manuscript) -> list:
    cites = []
    for b in ms.body_blocks():
        if b.kind in ("heading", "ref_heading", "code", "math"):
            continue
        cites.extend(find_in_text(b.text, b.index, ms.fmt, b.kind, b.section, b.meta))
    for i, c in enumerate(cites, 1):
        c["id"] = f"C{i:03d}"
    return cites


MASK_RE = re.compile(r"`[^`\n]+`|\$\$[\s\S]+?\$\$|(?<![\\$])\$[^$\n]+\$|\\\(.+?\\\)|\\\[[\s\S]+?\\\]|"
                     r"(?<![\\A-Za-z0-9_])[a-z_][A-Za-z0-9_]{0,30}\[(?:\d+|[a-z_][A-Za-z0-9_]*)\](?=\s*(?:=|\)|,\s*[a-z_][A-Za-z0-9_]*\[|\.[a-z]|\[|\s+(?:and|or|in|is)\b))|"
                     r"(?<![\\A-Za-z0-9_])[a-z_][A-Za-z0-9_]{0,20}\[[a-z_][A-Za-z0-9_]*\]", re.ASCII)
_TEX_COMMENT_RE = re.compile(r"(?:^|(?<!\\)(?:\\\\)*)(?P<c>%[^\n]*)", re.M)


def _masked(text: str, fmt: str = "") -> list:
    """Code spans, inline/display math, LaTeX % comments, and array indexing are not citations: return their spans."""
    spans = [(m.start(), m.end()) for m in MASK_RE.finditer(text)]
    if fmt == "tex":
        spans.extend((m.start("c"), m.end("c")) for m in _TEX_COMMENT_RE.finditer(text))
    return spans


def find_in_text(text: str, block: int, fmt: str, kind: str = "body", section: str = "", meta=None) -> list:
    found = []
    spans = _masked(text, fmt)
    meta = meta or {}

    def add(style, s, e, **kw):
        if _overlaps(spans, s, e):
            return
        spans.append((s, e))
        found.append(dict(block=block, start=s, end=e, raw=text[s:e], style=style, kind=kind, section=section, **kw))

    for m in LATEX_CITE_RE.finditer(text):
        keys = [k.strip() for k in m.group(3).split(",") if k.strip()]
        add("latex", m.start(), m.end(), keys=keys, command=m.group(1), opts=m.group(2) or "")
    for m in PANDOC_RE.finditer(text):
        keys = re.findall(r"-?@([\w:.#$%&\-+?<>~/]+[\w])", m.group(1))
        if keys:
            add("pandoc", m.start(), m.end(), keys=keys)
    for m in re.finditer(r"\[\^([^\]]+)\](?!:)", text):
        add("footnote_ref", m.start(), m.end(), keys=[m.group(1)], footnote=True)
    # Scan bracket_chain first so DOCX superscript ranges like <sup>[1]</sup>-<sup>[3]</sup> keep [2]
    for name, rx in NUMERIC_PATTERNS:
        if name != "bracket_chain":
            continue
        for m in rx.finditer(text):
            parts = list(CHAIN_PART.finditer(m.group(0)))
            joins = [m.group(0)[a.end():b.start()].strip() for a, b in zip(parts, parts[1:])]
            nums = []
            for k, p in enumerate(parts):
                cur = expand_numbers(p.group(1))
                if k > 0 and joins[k - 1] in ("-", "–", "—", "~", "～") and nums and len(cur) == 1 and cur[0] > nums[-1]:
                    nums.extend(range(nums[-1] + 1, cur[0] + 1))
                else:
                    nums.extend(cur)
            if not nums or 0 in nums or max(nums) > 999:
                continue
            joiner = next((j for j in joins if j in (",", "，", "、")), "")
            add("numeric", m.start(), m.end(), numbers=nums, variant="bracket_chain", spec=m.group(0), joiner=joiner,
                dash_join=any(j in ("-", "–", "—", "~", "～") for j in joins))
    for i, rs in enumerate(meta.get("sup_runs", [])):
        s, e = rs
        raw_sup = text[s:e].strip()
        spec = raw_sup.strip("[]［］ ")
        nums = expand_numbers(spec)
        bare = not raw_sup.startswith(("[", "［"))
        if bare and _is_scientific_sup(text, s, e):
            continue
        balanced = re.fullmatch(r"(?:\[\s*" + NUM_LIST + r"\s*\]|［\s*" + NUM_LIST + r"\s*］|" + NUM_LIST + r")", raw_sup)
        if nums and 0 not in nums and max(nums) <= 999 and not _overlaps(spans, s, e) and balanced:
            add("numeric", s, e, numbers=nums, variant="docx_sup", spec=spec)
    for name, rx in NUMERIC_PATTERNS:
        if name == "bracket_chain":
            continue
        for m in rx.finditer(text):
            spec = next(g for g in m.groups() if g)
            nums = expand_numbers(spec)
            if not nums or max(nums) > 999 or 0 in nums:
                continue
            if name == "unicode_sup" and (len(spec) > 12 or _is_scientific_sup(text, m.start(), m.end())):
                continue
            if name == "bracket" and re.search(r"\]\s*\(", text[m.end() - 1:m.end() + 2]):
                continue
            add("numeric", m.start(), m.end(), numbers=nums, variant=name, spec=spec)
    for m in TEXTUAL_RE.finditer(text):
        nums = expand_numbers(m.group(1))
        if nums and max(nums) < 1000:
            add("numeric", m.start(1), m.end(1), numbers=nums, variant="textual", spec=m.group(1))
    for m in AY_PAREN_RE.finditer(text):
        inner = m.group(1)
        items = []
        for part in re.split(r"\s*[;；]\s*", inner):
            im = AY_ITEM_RE.match(part)
            if not im:
                items = []
                break
            last_y = ""
            for yr in re.split(r"\s*[,，]\s*", im.group(2)):
                yr = yr.strip()
                if re.fullmatch(r"[a-z]", yr) and last_y and len(last_y) >= 4:
                    yr = last_y[:4] + yr
                items.append({"author": im.group(1).strip(), "year": yr})
                last_y = yr
        if items:
            add("authoryear", m.start(), m.end(), items=items, narrative=False)
    for m in AY_NARRATIVE_RE.finditer(text):
        au_raw = m.group(1)
        m_start = m.start()
        # Strip unambiguous single-char leading preposition ('据张伟和李华', '由张伟') when remaining suffix is a valid author
        if tn.has_cjk(au_raw) and _CJK_STRICT_LEAD_PREP_RE.match(au_raw):
            pm = _CJK_STRICT_LEAD_PREP_RE.match(au_raw)
            rest = au_raw[pm.end():]
            if len(rest) >= 2 and _plausible_narrative_author(rest):
                au_raw = rest
                m_start += pm.end()
        if not _plausible_narrative_author(au_raw):
            # Chinese prose immediately preceding a narrative citation (e.g. '研究表明王明等（2021）',
            # '研究表明张伟和李华（2020）', '此外欧阳修等人（2020）', '该方法由张伟（2020）') gets greedily captured;
            # advance past the end of the last non-author phrase first, then find the longest valid author suffix!
            trimmed = False
            if tn.has_cjk(au_raw) and len(au_raw) >= 3:
                from . import pinyin_surnames
                non_hits = list(_CJK_NON_AUTHOR_RE.finditer(au_raw))
                min_shift = non_hits[-1].end() if non_hits else 1
                for shift in range(min_shift, len(au_raw) - 1):
                    cand = au_raw[shift:]
                    # When trimming prose, skip a leading preposition ('由张伟' -> '张伟') if the tail itself is a valid author
                    lp = _CJK_LEAD_PREP_RE.match(cand)
                    if lp and len(cand) - lp.end() >= 2 and _plausible_narrative_author(cand[lp.end():]):
                        continue
                    core = re.sub(r"等人?$", "", cand)
                    max_len = 9 if re.search(r"[和与、]", core) else 4
                    if not core or len(core) > max_len:
                        continue
                    if not _CJK_NON_AUTHOR_RE.search(cand) and pinyin_surnames.readings(cand) and _plausible_narrative_author(cand):
                        au_raw = cand
                        m_start = m.start() + shift
                        trimmed = True
                        break
            if not trimmed:
                continue
        years, last = [], ""
        for y in re.split(r"\s*[,，]\s*", m.group(2)):
            y = y.strip()
            if re.fullmatch(r"[a-z]", y) and last and len(last) >= 4:
                y = last[:4] + y
            years.append(y)
            last = y
        add("authoryear", m_start, m.end(), items=[{"author": au_raw.strip(), "year": y} for y in years], narrative=True)
    found.sort(key=lambda c: c["start"])
    return found


def sentences(text: str) -> list:
    """Return [(start, end)] sentence spans. Citations right after a terminator stay with the sentence before."""
    protected = text
    for ab in ABBREV:
        protected = protected.replace(ab, ab.replace(".", "\x01"))
    protected = re.sub(r"(\d)\.(\d)", "\\1\x01\\2", protected)
    protected = re.sub(r"\b([A-Z])\.(?=\s*[A-Z]\.(?:\s|$)|[A-Z]\b)", "\\1\x01", protected)
    spans, start = [], 0
    rx = re.compile(r"([.!?。！？]+)((?:\s*(?:\[[\d,\-–\s]+\]|\[\^[^\]]+\]|<sup>.*?</sup>|\^\[[^\]]*\]\^?|\^[\d,\-–]+\^|[⁰¹²³⁴⁵⁶⁷⁸⁹˒⁻]+))?)"
                    r"([\"”’)）]*)(\s+|(?=[\u4e00-\u9fff\"“(（A-Z0-9])|$)")
    for m in rx.finditer(protected):
        end = m.end(3)
        if end - start > 1:
            spans.append((start, end))
        start = m.end()
    if start < len(text) and text[start:].strip():
        spans.append((start, len(text)))
    out = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s < e:
            out.append((s, e))
    return out


def sentence_of(text: str, pos: int, spans=None) -> int:
    spans = spans if spans is not None else sentences(text)
    for i, (s, e) in enumerate(spans):
        if s <= pos < e:
            return i
    return max(0, len(spans) - 1)


def attach_context(ms: Manuscript, cites: list) -> None:
    cache = {}
    for c in cites:
        b = ms.blocks[c["block"]]
        if b.index not in cache:
            cache[b.index] = sentences(b.text)
        spans = cache[b.index]
        si = sentence_of(b.text, c["start"], spans)
        s, e = spans[si] if spans else (0, len(b.text))
        c["sentence_index"] = si
        sent_txt = b.text[s:e].strip()
        if ms.fmt == "tex" and "%" in sent_txt:
            sent_txt = re.sub(r"(?m)^\s*%[^\n]*\n?", "", sent_txt)
            sent_txt = re.sub(r"(?<!\\)%[^\n]*", "", sent_txt).strip()
        c["sentence"] = sent_txt
        c["sentence_span"] = [s, e]
        c["at_paragraph_end"] = si == len(spans) - 1 and len(spans) >= 2
        c["paragraph_sentences"] = len(spans)


def citation_layout(cites: list) -> dict:
    """Describe the manuscript's numeric marker conventions so new markers match them."""
    numeric = [c for c in cites if c["style"] == "numeric" and c.get("variant") != "textual"]
    variants = {}
    for c in numeric:
        variants[c["variant"]] = variants.get(c["variant"], 0) + 1
    dash = "–"
    seps = {}
    for c in numeric:
        sp = c.get("spec", "")
        if "-" in sp:
            dash = "-"
        elif "–" in sp:
            dash = "–"
        for s in (", ", ",", "，", "、"):
            if s in sp:
                seps[s] = seps.get(s, 0) + 1
                break
    sep = max(seps, key=seps.get) if seps else ","
    docx_sup_bracket = any(c.get("raw", "").strip().startswith(("[", "［")) for c in numeric if c.get("variant") == "docx_sup")
    return {"variant": max(variants, key=variants.get) if variants else "bracket", "variants": variants,
            "dash": dash, "sep": sep, "docx_sup_bracket": docx_sup_bracket}


def render_numeric(nums: list, variant: str, dash: str = "–", sep: str = ",", raw: str = "") -> str:
    spec = compress_numbers(nums, dash=dash, sep=sep)
    if variant == "sup_html":
        inner_br = "[" in raw
        return f"<sup>[{spec}]</sup>" if inner_br else f"<sup>{spec}</sup>"
    if variant == "sup_caret":
        if raw.startswith("^[") and raw.endswith("]^"):
            return f"^[{spec}]^"
        if raw.startswith("^[") and raw.endswith("]"):
            return f"^[{spec}]"
        return f"^{spec}^"
    if variant == "fullwidth":
        return (raw[:1] or "［") + spec + ({"［": "］", "【": "】"}.get(raw[:1], "］"))
    if variant == "unicode_sup":
        return "".join(TO_SUP.get(ch, ch) for ch in compress_numbers(nums, dash="-", sep=","))
    if variant == "textual":
        return compress_numbers(nums, dash=dash, sep=", " if sep in (",", ", ") else sep)
    if variant == "docx_sup":
        return f"[{spec}]" if raw.strip().startswith(("[", "［")) else spec
    if variant == "bracket_chain":
        groups, i, s = [], 0, sorted(set(nums))
        while i < len(s):
            j = i
            while j + 1 < len(s) and s[j + 1] == s[j] + 1:
                j += 1
            groups.append((s[i], s[j]))
            i = j + 1
        joiner = re.search(r"\]\s*([,，、])\s*\[", raw)
        joiner = joiner.group(1) if joiner else ""
        dash = re.search(r"\]\s*([\-–—~～])\s*\[", raw)
        dash = dash.group(1) if dash else "-"
        out = []
        dash_group = False
        for a, b in groups:
            if b > a and (dash or b - a >= 2):
                out.append(f"[{a}]{dash or '-'}[{b}]")
                dash_group = True
            elif b == a + 1:
                out.append(f"[{a}]{joiner}[{b}]")
            else:
                out.append(f"[{a}]")
        sep = joiner or ("," if dash_group else "")
        return sep.join(out)
    return f"[{spec}]"


def apply_edits(text: str, edits: list) -> str:
    """edits: [(start, end, replacement)] on one block; applied right to left."""
    for s, e, r in sorted(edits, key=lambda x: (x[0], x[1]), reverse=True):
        text = text[:s] + r + text[e:]
    return text
