"""DOCX read and write without third-party packages.

Each w:p (in word/document.xml, plus word/footnotes.xml and word/endnotes.xml when present) becomes a Block
whose text is the concatenation of its w:t runs. Superscript runs are recorded as (start, end) spans in
block.meta['sup_runs'] so superscript citations are detected. Writing maps text edits back onto runs: a
replacement goes into the first run it touches, keeping that run's formatting; new superscript citations
split the enclosing run and add a real superscript run; paragraphs can be moved/deleted by section or
replaced for the reference list. Everything outside modified XML parts is copied byte for byte.
"""
from __future__ import annotations

import copy
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET

from . import manuscript as msmod

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
q = lambda tag: f"{{{W}}}{tag}"

_NS_DECL = {}


def _register_namespaces(xml_bytes: bytes) -> None:
    for prefix, uri in re.findall(rb'xmlns:(\w+)="([^"]+)"', xml_bytes[:20000]):
        p, u = prefix.decode(), uri.decode()
        _NS_DECL[p] = u
        try:
            ET.register_namespace(p, u)
        except ValueError:
            pass


class DocxDoc:
    def __init__(self, path, tree, paragraphs, xml_name="word/document.xml", raw_root_tag=b"",
                 style_names=None, style_levels=None, extra_trees=None, citation_fields=None):
        self.path, self.tree, self.paragraphs, self.xml_name = path, tree, paragraphs, xml_name
        self.raw_root_tag = raw_root_tag
        self.style_names = style_names or {}
        self.style_levels = style_levels or {}
        self.extra_trees = extra_trees or {}  # {part_name: (ET.ElementTree, raw_root_tag)}
        self.citation_fields = citation_fields or []


_RUN_STOP_TAGS = {q("p"), q("txbxContent"), q("drawing"), q("pict"), q("del"), q("moveFrom")}


def _runs(p):
    """Yield (run_element, text_element) pairs in order for paragraph p only.
    Descends into hyperlinks, smartTags, sdtContent, fldSimple and w:ins, while stopping at
    nested w:p / w:txbxContent / w:drawing / w:pict / w:del so textbox paragraphs are never
    double-extracted or corrupted inside their anchor paragraph."""
    def _walk(node):
        for child in node:
            if child.tag in _RUN_STOP_TAGS:
                continue
            if child.tag == q("r"):
                for sub in child:
                    if sub.tag in (q("t"), q("tab"), q("br"), q("cr")):
                        yield child, sub
            else:
                yield from _walk(child)
    yield from _walk(p)


def _el_text(el) -> str:
    if el.tag == q("t"):
        return el.text or ""
    if el.tag == q("tab"):
        return "\t"
    return "\n"


def _is_sup(r) -> bool:
    rpr = r.find(q("rPr"))
    if rpr is None:
        return False
    va = rpr.find(q("vertAlign"))
    return va is not None and va.get(q("val")) == "superscript"


def _para_style(p) -> str:
    ppr = p.find(q("pPr"))
    if ppr is None:
        return ""
    st = ppr.find(q("pStyle"))
    return st.get(q("val"), "") if st is not None else ""


def _load_styles(z: zipfile.ZipFile) -> tuple:
    """Read word/styles.xml to map opaque styleIds (e.g. '1', 'a3') to style names and heading outline levels."""
    names, levels, based_on = {}, {}, {}
    if "word/styles.xml" not in z.namelist():
        return names, levels
    try:
        root = ET.fromstring(z.read("word/styles.xml"))
    except ET.ParseError:
        return names, levels
    for st in root.findall(q("style")):
        sid = (st.get(q("styleId")) or "").strip().lower()
        if not sid:
            continue
        nm_el = st.find(q("name"))
        nm = (nm_el.get(q("val")) or "").strip().lower() if nm_el is not None else ""
        if nm:
            names[sid] = nm
        bo_el = st.find(q("basedOn"))
        if bo_el is not None and (bo_el.get(q("val")) or "").strip():
            based_on[sid] = bo_el.get(q("val")).strip().lower()
        ppr = st.find(q("pPr"))
        if ppr is not None:
            ol = ppr.find(q("outlineLvl"))
            if ol is not None and (ol.get(q("val")) or "").isdigit():
                lv = int(ol.get(q("val"))) + 1
                if 1 <= lv <= 6:
                    levels[sid] = lv
        if sid not in levels and nm:
            m = re.match(r"^(?:heading|标题)\s*(\d+)$", nm)
            if m:
                levels[sid] = int(m.group(1))
    # Resolve <w:basedOn> inheritance chains for custom thesis heading/caption styles
    for sid in list(based_on.keys()):
        cur, seen = based_on[sid], {sid}
        while cur and cur not in seen:
            seen.add(cur)
            if sid not in levels and cur in levels:
                levels[sid] = levels[cur]
            if sid not in names and cur in names:
                names[sid] = names[cur]
            cur = based_on.get(cur)
    return names, levels


def _classify_para(style_id: str, text: str, style_names: dict, style_levels: dict) -> tuple:
    """Return (kind, level) for a paragraph in word/document.xml."""
    sid = (style_id or "").lower()
    sname = style_names.get(sid, sid)
    if "caption" in sname or "题注" in sname or "caption" in sid:
        return "caption", 0
    if "footnote" in sname or "endnote" in sname or "脚注" in sname:
        return "footnote", 0
    if text.strip():
        if sid in style_levels:
            return "heading", style_levels[sid]
        m = re.match(r"^(?:heading|title|标题)\s*(\d+)?$", sname)
        if m:
            return "heading", int(m.group(1)) if m.group(1) else 1
        if not style_names and re.fullmatch(r"[1-6]", sid):
            return "heading", int(sid)
    return "body", 0


def _para_to_text_and_sup(p) -> tuple:
    pieces, sup_runs, pos = [], [], 0
    for r, el in _runs(p):
        t = _el_text(el)
        if _is_sup(r) and t:
            sup_runs.append((pos, pos + len(t)))
        pieces.append(t)
        pos += len(t)
    text = "".join(pieces)
    merged = []
    for s, e in sup_runs:
        if merged and merged[-1][1] == s:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return text, merged


def _extract_blocks(doc: DocxDoc) -> tuple:
    root = doc.tree.getroot()
    body = root.find(q("body"))
    paragraphs, blocks = [], []
    parent_of = {c: p for p in root.iter() for c in p}
    for p in body.iter(q("p")):
        in_table = False
        in_textbox = False
        in_fallback = False
        anc = parent_of.get(p)
        while anc is not None:
            if anc.tag.endswith("}Fallback"):
                in_fallback = True
                break
            if anc.tag == q("tbl"):
                in_table = True
            if anc.tag == q("txbxContent"):
                in_textbox = True
            anc = parent_of.get(anc)
        if in_fallback:
            continue
        text, merged = _para_to_text_and_sup(p)
        style = _para_style(p).lower()
        kind, level = _classify_para(style, text, doc.style_names, doc.style_levels)
        if kind == "body" and text.strip():
            ppr = p.find(q("pPr"))
            ol = ppr.find(q("outlineLvl")) if ppr is not None else None
            if ol is not None and (ol.get(q("val")) or "").isdigit():
                lv = int(ol.get(q("val"))) + 1
                if 1 <= lv <= 6:
                    kind, level = "heading", lv
        meta = {"sup_runs": merged, "style": style, "style_name": doc.style_names.get(style, style),
                "table": in_table, "textbox": in_textbox, "part": doc.xml_name}
        b = msmod.Block(len(blocks), text, "\n\n", kind=kind, level=level, meta=meta)
        blocks.append(b)
        paragraphs.append(p)
    # Record anchor positions of footnoteReference / endnoteReference in body paragraphs for first-appearance ordering
    # Stop at _RUN_STOP_TAGS and mc:Fallback so anchored textboxes/VML never inflate offsets!
    note_anchors = {}
    for bi, p in enumerate(paragraphs):
        pos = [0]

        def _walk_note_refs(node):
            for child in node:
                if child.tag in _RUN_STOP_TAGS or child.tag.endswith("}Fallback") or child.tag == "Fallback":
                    continue
                if child.tag == q("t") and child.text:
                    pos[0] += len(child.text)
                elif child.tag in (q("tab"), q("br"), q("cr")):
                    pos[0] += 1
                elif child.tag == q("footnoteReference") and child.get(q("id")):
                    note_anchors.setdefault(("word/footnotes.xml", child.get(q("id"))), (bi, pos[0]))
                elif child.tag == q("endnoteReference") and child.get(q("id")):
                    note_anchors.setdefault(("word/endnotes.xml", child.get(q("id"))), (bi, pos[0]))
                else:
                    _walk_note_refs(child)

        _walk_note_refs(p)
    for part_name, (etree, _raw) in doc.extra_trees.items():
        eroot = etree.getroot()
        note_tag = q("footnote") if "footnote" in part_name else q("endnote")
        for note in eroot.findall(note_tag):
            ntype = (note.get(q("type")) or "").lower()
            if ntype in ("separator", "continuationseparator", "continuationnotice"):
                continue
            nid = note.get(q("id")) or ""
            anchor_pos = note_anchors.get((part_name, nid))
            for p in note.iter(q("p")):
                text, merged = _para_to_text_and_sup(p)
                if not text.strip():
                    continue
                style = _para_style(p).lower()
                meta = {"sup_runs": merged, "style": style, "table": False, "footnote": True,
                        "part": part_name, "footnote_id": nid}
                if anchor_pos is not None:
                    meta["anchor_pos"] = anchor_pos
                b = msmod.Block(len(blocks), text, "\n\n", kind="footnote", level=0, meta=meta)
                blocks.append(b)
                paragraphs.append(p)
    return blocks, paragraphs


def load_docx(path: str):
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml")
            style_names, style_levels = _load_styles(z)
            extra_raw = {}
            for part in ("word/footnotes.xml", "word/endnotes.xml"):
                if part in z.namelist():
                    extra_raw[part] = z.read(part)
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise ValueError(f"cannot open DOCX: {exc}")
    _register_namespaces(xml)
    m = re.search(rb"<w:document[^>]*>", xml)
    root = ET.fromstring(xml)
    tree = ET.ElementTree(root)
    extra_trees = {}
    for part, raw in extra_raw.items():
        _register_namespaces(raw)
        em = re.search(rb"<w:(?:footnotes|endnotes)[^>]*>", raw)
        try:
            extra_trees[part] = (ET.ElementTree(ET.fromstring(raw)), em.group(0) if em else b"")
        except ET.ParseError:
            continue
    cite_fields = []
    _cf_re = re.compile(r"\b(?:ADDIN\s+(?:ZOTERO|EN\.CITE|CSL_CITATION|Mendeley)|CITATION\s+\S+|BIBLIOGRAPHY\b)", re.I)

    def _scan_fields(scan_root):
        def _walk_p(node, stack):
            for ch in node:
                if ch.tag in _RUN_STOP_TAGS:
                    continue
                if ch.tag == q("fldChar"):
                    ft = (ch.get(q("fldCharType")) or "").lower()
                    if ft == "begin":
                        stack.append([])
                    elif ft in ("separate", "end") and stack:
                        buf = stack.pop()
                        full_ins = "".join(buf).strip()
                        if full_ins and _cf_re.search(full_ins):
                            cite_fields.append(full_ins[:80])
                elif ch.tag == q("instrText") and stack and ch.text:
                    stack[-1].append(ch.text)
                elif ch.tag == q("fldSimple"):
                    ins_f = (ch.get(q("instr")) or "").strip()
                    if ins_f and _cf_re.search(ins_f):
                        cite_fields.append(ins_f[:80])
                    _walk_p(ch, stack)
                else:
                    _walk_p(ch, stack)

        for p in scan_root.iter(q("p")):
            _walk_p(p, [])

    _scan_fields(root)
    for _et, _ in extra_trees.values():
        _scan_fields(_et.getroot())
    doc = DocxDoc(path, tree, [], raw_root_tag=m.group(0) if m else b"",
                  style_names=style_names, style_levels=style_levels, extra_trees=extra_trees,
                  citation_fields=cite_fields[:20])
    blocks, paragraphs = _extract_blocks(doc)
    doc.paragraphs = paragraphs
    ms = msmod.Manuscript("docx", blocks, path, docx=doc)
    return ms


def rebuild_blocks(ms) -> None:
    """Refresh Manuscript blocks and ref_range from the mutated in-memory XML trees."""
    blocks, paragraphs = _extract_blocks(ms.docx)
    ms.docx.paragraphs = paragraphs
    ms.blocks = blocks
    ms.ref_range = None
    ms._classify()


def _heading_level_of_block(b) -> int:
    if b.level and b.level > 0:
        return b.level
    m = re.match(r"^\s*((?:\d+\.)*\d+)\b", b.text.strip())
    if m:
        return m.group(1).count(".") + 1
    return 1


def _child_blocks(el, para_to_block: dict) -> list:
    """Return blocks directly represented by a <w:body> child (including paragraphs wrapped in <w:sdt>)."""
    if el in para_to_block:
        return [para_to_block[el]]
    if el.tag == q("sdt"):
        return [para_to_block[p] for p in el.iter(q("p")) if p in para_to_block]
    return []


def _docx_heading_score(text: str, needle: str) -> int:
    """Return 2 for exact normalized heading title match, 1 for substring match, 0 for no match."""
    t = (text or "").strip().lower()
    n = (needle or "").strip().lower()
    if not n:
        return 0
    t_core = re.sub(r"^(?:\d+\.)*\d+\.?\s*", "", t).strip()
    n_core = re.sub(r"^(?:\d+\.)*\d+\.?\s*", "", n).strip()
    if t == n or (n_core and t_core == n_core):
        return 2
    if n in t:
        return 1
    from . import ops
    ln, _ = ops._loose(n.lstrip("# "))
    lt, _ = ops._loose(t.lstrip("# "))
    if ln and lt == ln:
        return 2
    return 1 if (ln and ln in lt) else 0


def _docx_heading_matches(text: str, needle: str) -> bool:
    return _docx_heading_score(text, needle) > 0


def _docx_section_slice(ms, heading: str):
    """Return (body, children, start_idx, end_idx, error) for the direct <w:body> children of a DOCX section."""
    body = ms.docx.tree.getroot().find(q("body"))
    children = list(body)
    para_to_block = {ms.docx.paragraphs[b.index]: b for b in ms.blocks if b.meta.get("part") == ms.docx.xml_name}
    start_idx = None
    start_level = 1
    best_sc = 0
    for i, el in enumerate(children):
        for b in _child_blocks(el, para_to_block):
            if b.kind == "heading":
                sc = _docx_heading_score(b.text, heading)
                if sc > best_sc:
                    best_sc = sc
                    start_idx = i
                    start_level = _heading_level_of_block(b)
                    if sc == 2:
                        break
        if best_sc == 2:
            break
    if start_idx is None:
        heads = [b.text.strip()[:50] for b in ms.blocks if b.kind == "heading"][:10]
        return body, children, -1, -1, f"heading not found: {heading}; available headings: {heads}"
    end_idx = len(children)
    for j in range(start_idx + 1, len(children)):
        el = children[j]
        if el.tag == q("sectPr"):
            end_idx = j
            break
        hit_stop = False
        for b in _child_blocks(el, para_to_block):
            if b.kind == "ref_heading":
                hit_stop = True
                break
            if b.kind == "heading" and _heading_level_of_block(b) <= start_level:
                hit_stop = True
                break
        if hit_stop:
            end_idx = j
            break
    return body, children, start_idx, end_idx, ""


def delete_section_docx(ms, heading: str) -> str:
    body, children, start_idx, end_idx, err = _docx_section_slice(ms, heading)
    if err:
        return err
    removed_els = children[start_idx:end_idx]
    fn_ids, en_ids = set(), set()
    for el in removed_els:
        for ref in el.iter(q("footnoteReference")):
            if ref.get(q("id")):
                fn_ids.add(ref.get(q("id")))
        for ref in el.iter(q("endnoteReference")):
            if ref.get(q("id")):
                en_ids.add(ref.get(q("id")))
        body.remove(el)
    # Prune footnotes/endnotes that were only referenced inside the deleted section
    if fn_ids and "word/footnotes.xml" in ms.docx.extra_trees:
        still = {r.get(q("id")) for r in body.iter(q("footnoteReference"))}
        eroot = ms.docx.extra_trees["word/footnotes.xml"][0].getroot()
        for fn in list(eroot.findall(q("footnote"))):
            nid = fn.get(q("id"))
            if nid in fn_ids and nid not in still:
                eroot.remove(fn)
    if en_ids and "word/endnotes.xml" in ms.docx.extra_trees:
        still = {r.get(q("id")) for r in body.iter(q("endnoteReference"))}
        eroot = ms.docx.extra_trees["word/endnotes.xml"][0].getroot()
        for en in list(eroot.findall(q("endnote"))):
            nid = en.get(q("id"))
            if nid in en_ids and nid not in still:
                eroot.remove(en)
    rebuild_blocks(ms)
    return ""


def move_section_docx(ms, heading: str, before: str) -> str:
    body, children, start_idx, end_idx, err = _docx_section_slice(ms, heading)
    if err:
        return err
    para_to_block = {ms.docx.paragraphs[b.index]: b for b in ms.blocks if b.meta.get("part") == ms.docx.xml_name}
    target_el = None
    best_sc = 0
    for el in children:
        for b in _child_blocks(el, para_to_block):
            if b.kind in ("heading", "ref_heading"):
                sc = _docx_heading_score(b.text, before)
                if sc > best_sc:
                    best_sc = sc
                    target_el = el
                    if sc == 2:
                        break
        if best_sc == 2:
            break
    if target_el is None:
        heads = [b.text.strip()[:50] for b in ms.blocks if b.kind in ("heading", "ref_heading")][:10]
        return f"heading not found: {before}; available headings: {heads}"
    chunk = children[start_idx:end_idx]
    if target_el in chunk:
        return f"target heading '{before}' is inside section '{heading}'"
    for el in chunk:
        body.remove(el)
    ins = list(body).index(target_el)
    for k, el in enumerate(chunk):
        body.insert(ins + k, el)
    rebuild_blocks(ms)
    return ""


def merge_section_docx(ms, source_heading: str, into_heading: str) -> str:
    """Merge source section's body elements (dropping its heading) into the end of into_heading in DOCX."""
    body, children, s0, s1, err = _docx_section_slice(ms, source_heading)
    if err:
        return err
    _, _, t0, t1, err2 = _docx_section_slice(ms, into_heading)
    if err2:
        return err2
    if s0 == t0:
        return f"cannot merge section '{source_heading}' into itself"
    if t0 <= s0 < t1 or s0 <= t0 < s1:
        return f"cannot merge nested sections '{source_heading}' and '{into_heading}'"
    src_chunk = children[s0:s1]
    body_elems = children[s0 + 1:s1]
    anchor_before = children[t1 - 1]
    for el in src_chunk:
        body.remove(el)
    if anchor_before in list(body):
        ins = list(body).index(anchor_before) + 1
    else:
        sect = body.find(q("sectPr"))
        ins = list(body).index(sect) if sect is not None else len(body)
    for k, el in enumerate(body_elems):
        body.insert(ins + k, el)
    rebuild_blocks(ms)
    return ""


def _make_run_like(src_r, text: str, sup: bool = False):
    space = "{http://www.w3.org/XML/1998/namespace}space"
    nr = ET.Element(q("r"))
    rpr = src_r.find(q("rPr"))
    new_rpr = copy.deepcopy(rpr) if rpr is not None else ET.Element(q("rPr"))
    va = new_rpr.find(q("vertAlign"))
    if sup:
        if va is None:
            va = ET.SubElement(new_rpr, q("vertAlign"))
        va.set(q("val"), "superscript")
    elif va is not None:
        new_rpr.remove(va)
    if len(new_rpr):
        nr.append(new_rpr)
    nt = ET.SubElement(nr, q("t"))
    nt.text = text
    nt.set(space, "preserve")
    return nr


def _insert_sup_in_para(p, s: int, rep: str) -> bool:
    """Insert a superscript run at character offset s inside paragraph p, splitting the enclosing run if needed."""
    pos = 0
    for r, el in list(_runs(p)):
        t = _el_text(el)
        a, b = pos, pos + len(t)
        pos = b
        if el.tag != q("t"):
            continue
        if a <= s <= b:
            if _is_sup(r):
                el.text = t[:s - a] + rep + t[s - a:]
                el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                return True
            par = _parent(p, r)
            idx = list(par).index(r)
            pre, post = t[:s - a], t[s - a:]
            sup_r = _make_run_like(r, rep, sup=True)
            # Collect any trailing sibling children inside r after el (e.g. <w:br/> + second <w:t>)
            r_children = list(r)
            el_pos = r_children.index(el) if el in r_children else len(r_children) - 1
            trailing_children = r_children[el_pos + 1:]
            for tc in trailing_children:
                r.remove(tc)
            if pre and post:
                el.text = pre
                el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                after_r = _make_run_like(r, post, sup=False)
                for tc in trailing_children:
                    after_r.append(tc)
                par.insert(idx + 1, sup_r)
                par.insert(idx + 2, after_r)
            elif not pre:
                if trailing_children:
                    for tc in trailing_children:
                        r.append(tc)
                if par.tag == q("hyperlink") and idx == 0:
                    gpar = _parent(p, par)
                    gpar.insert(list(gpar).index(par), sup_r)
                else:
                    par.insert(idx, sup_r)
            else:
                if par.tag == q("hyperlink") and idx == len(list(par)) - 1 and not trailing_children:
                    gpar = _parent(p, par)
                    gpar.insert(list(gpar).index(par) + 1, sup_r)
                else:
                    par.insert(idx + 1, sup_r)
                if trailing_children:
                    after_r = _make_run_like(r, "", sup=False)
                    for child in list(after_r):
                        if child.tag == q("t"):
                            after_r.remove(child)
                    for tc in trailing_children:
                        after_r.append(tc)
                    par.insert(idx + 2, after_r)
            return True
    runs = list(p.iter(q("r")))
    base = runs[-1] if runs else ET.Element(q("r"))
    p.append(_make_run_like(base, rep, sup=True))
    return True


def _set_para_text_edits(p, edits):
    """Apply [(start, end, replacement[, opts])] edits to paragraph p by run surgery."""
    space = "{http://www.w3.org/XML/1998/namespace}space"
    norm = [(it[0], it[1], it[2], it[3] if len(it) > 3 else {}) for it in edits]
    for s, e, rep, opts in sorted(norm, key=lambda x: (x[0], x[1]), reverse=True):
        if opts.get("sup"):
            if s < e:
                # Delete [s, e) first, then insert rep as a real superscript run at s (e.g. unify_system -> docx_sup)
                _set_para_text_edits(p, [(s, e, "")])
            _insert_sup_in_para(p, s, rep)
            continue
        pos, placed = 0, False
        for r_el, el in list(_runs(p)):
            t = _el_text(el)
            a, b = pos, pos + len(t)
            pos = b
            if el.tag != q("t"):
                continue
            if not placed and (a <= s < b or (a <= s <= b and (s == e or b == s and a == b))):
                el.text = t[:s - a] + rep + t[min(e, b) - a:]
                if opts.get("unsup"):
                    rpr = r_el.find(q("rPr"))
                    if rpr is not None:
                        va = rpr.find(q("vertAlign"))
                        if va is not None and va.get(q("val")) == "superscript":
                            rpr.remove(va)
                placed = True
            elif placed and a < e and b > s:
                el.text = t[min(e, b) - a:]
            else:
                continue
            el.set(space, "preserve")
        if not placed:
            for _r, el in reversed(list(_runs(p))):
                if el.tag == q("t"):
                    el.text = (el.text or "") + rep
                    el.set(space, "preserve")
                    break


def set_para_text(p, text: str):
    """Replace all text of p with one run that keeps the first run's formatting."""
    runs = list(p.iter(q("r")))
    keep_rpr = None
    if runs and runs[0].find(q("rPr")) is not None:
        keep_rpr = copy.deepcopy(runs[0].find(q("rPr")))
        va = keep_rpr.find(q("vertAlign"))
        if va is not None:
            keep_rpr.remove(va)
    for child in list(p):
        if child.tag != q("pPr"):
            p.remove(child)
    r = ET.SubElement(p, q("r"))
    if keep_rpr is not None:
        r.append(keep_rpr)
    t = ET.SubElement(r, q("t"))
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _sync_alternate_content_fallbacks(root) -> None:
    """Mirror updated DrawingML <mc:Choice><w:txbxContent> text into sibling <mc:Fallback><w:txbxContent>
    so legacy Word/LibreOffice VML fallbacks never retain stale pre-renumbering citations."""
    for el in root.iter():
        if not el.tag.endswith("}AlternateContent"):
            continue
        choice = next((ch for ch in el if ch.tag.endswith("}Choice")), None)
        fallback = next((ch for ch in el if ch.tag.endswith("}Fallback")), None)
        if choice is None or fallback is None:
            continue
        c_paras = [p for tb in choice.iter(q("txbxContent")) for p in tb.findall(q("p"))]
        f_paras = [p for tb in fallback.iter(q("txbxContent")) for p in tb.findall(q("p"))]
        if not c_paras or len(c_paras) != len(f_paras):
            continue
        for cp, fp in zip(c_paras, f_paras):
            ct, _ = _para_to_text_and_sup(cp)
            ft, _ = _para_to_text_and_sup(fp)
            if ct != ft:
                _set_para_text_edits(fp, [(0, len(ft), ct)])


def save_docx(ms, out_path: str, block_edits: dict, ref_texts: list = None, ref_block_range=None,
              append_heading: str = "") -> None:
    """block_edits: {block_index: [(s,e,rep[,opts])]}. ref_texts replaces the reference blocks in ref_block_range
    (or is appended after a new heading when there is no list)."""
    doc = ms.docx
    for bi, edits in block_edits.items():
        if edits and 0 <= bi < len(doc.paragraphs):
            _set_para_text_edits(doc.paragraphs[bi], edits)
    _sync_alternate_content_fallbacks(doc.tree.getroot())
    if ref_texts is not None:
        root = doc.tree.getroot()
        body = root.find(q("body"))
        if ref_block_range:
            lo, hi = ref_block_range
            ref_paras = [doc.paragraphs[i] for i in range(lo, hi + 1)
                         if ms.blocks[i].kind == "reference" and ms.blocks[i].meta.get("part") == doc.xml_name
                         and not ms.blocks[i].meta.get("textbox")]
            if ref_paras:
                template = next((rp for rp in ref_paras if _para_to_text_and_sup(rp)[0].strip()), ref_paras[0])
                parent = _parent(root, template)
                insert_at = list(parent).index(ref_paras[0])
                for rp in ref_paras:
                    par = _parent(root, rp)
                    par.remove(rp)
            else:
                # Empty reference section after a ref_heading: insert AFTER the heading using a normal body template
                anchor_p = doc.paragraphs[hi]
                parent = _parent(root, anchor_p)
                insert_at = list(parent).index(anchor_p) + 1
                body_paras = [doc.paragraphs[b.index] for b in ms.blocks
                              if b.kind == "body" and b.meta.get("part") == doc.xml_name and not b.meta.get("table")]
                if body_paras:
                    template = body_paras[-1]
                else:
                    template = copy.deepcopy(anchor_p)
                    ppr = template.find(q("pPr"))
                    if ppr is not None:
                        pst = ppr.find(q("pStyle"))
                        if pst is not None:
                            ppr.remove(pst)
                        ol = ppr.find(q("outlineLvl"))
                        if ol is not None:
                            ppr.remove(ol)
        else:
            doc_paras = [doc.paragraphs[b.index] for b in ms.blocks if b.meta.get("part") == doc.xml_name]
            template = copy.deepcopy(doc_paras[-1]) if doc_paras else ET.Element(q("p"))
            ppr = template.find(q("pPr"))
            if ppr is None:
                ppr = ET.Element(q("pPr"))
                template.insert(0, ppr)
            ind = ppr.find(q("ind"))
            if ind is None:
                ind = ET.SubElement(ppr, q("ind"))
            ind.attrib.pop(q("firstLine"), None)
            ind.attrib.pop(q("firstLineChars"), None)
            ind.set(q("left"), "420")
            ind.set(q("hanging"), "420")
            parent = body
            sect = body.find(q("sectPr"))
            insert_at = list(body).index(sect) if sect is not None else len(body)
            if append_heading:
                hp = copy.deepcopy(doc_paras[-1]) if doc_paras else ET.Element(q("p"))
                set_para_text(hp, append_heading)
                parent.insert(insert_at, hp)
                insert_at += 1
        for t in ref_texts:
            np_ = copy.deepcopy(template)
            set_para_text(np_, t)
            parent.insert(insert_at, np_)
            insert_at += 1
    tmp = out_path + ".tmp"
    with zipfile.ZipFile(ms.path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == doc.xml_name:
                data = ET.tostring(doc.tree.getroot(), encoding="UTF-8", xml_declaration=True)
                data = _restore_ns(data, doc.raw_root_tag)
                zout.writestr(item, data)
            elif item.filename in doc.extra_trees:
                etree, eraw = doc.extra_trees[item.filename]
                data = ET.tostring(etree.getroot(), encoding="UTF-8", xml_declaration=True)
                data = _restore_ns(data, eraw)
                zout.writestr(item, data)
            else:
                zout.writestr(item, zin.read(item.filename))
    shutil.move(tmp, out_path)


def _restore_ns(data: bytes, raw_root_tag: bytes) -> bytes:
    """ElementTree drops unused namespace declarations; Word needs those named in mc:Ignorable."""
    m = re.search(rb"<w:(?:document|footnotes|endnotes)[^>]*>", data)
    if not m or not raw_root_tag:
        return data
    have = set(re.findall(rb'xmlns:(\w+)=', m.group(0)))
    add = b""
    for prefix, uri in re.findall(rb'xmlns:(\w+)="([^"]+)"', raw_root_tag):
        if prefix not in have:
            add += b' xmlns:' + prefix + b'="' + uri + b'"'
    ign = re.search(rb'mc:Ignorable="[^"]*"', raw_root_tag)
    tag = m.group(0)
    if ign and b"mc:Ignorable" not in tag:
        add += b" " + ign.group(0)
    if not add:
        return data
    new_tag = tag[:-1] + add + b">"
    return data[:m.start()] + new_tag + data[m.end():]


def _parent(root, el):
    for p in root.iter():
        for c in p:
            if c is el:
                return p
    return root


def docx_text(path: str) -> str:
    ms = load_docx(path)
    return "\n".join(b.text for b in ms.blocks)


def write_simple_docx(path: str, paragraphs: list) -> None:
    """Create a minimal valid DOCX. paragraphs: list of str or (str, {'style':..., 'sup': [(s,e)]})."""
    def para_xml(item):
        if isinstance(item, tuple):
            text, opts = item
        else:
            text, opts = item, {}
        style = opts.get("style")
        sup = sorted(opts.get("sup", []))
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        runs, pos = [], 0
        cuts = []
        for s, e in sup:
            cuts.append((pos, s, False))
            cuts.append((s, e, True))
            pos = e
        cuts.append((pos, len(text), False))
        for s, e, is_sup in cuts:
            if e <= s:
                continue
            seg = text[s:e].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            rpr = '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr>' if is_sup else ""
            runs.append(f'<w:r>{rpr}<w:t xml:space="preserve">{seg}</w:t></w:r>')
        return f"<w:p>{ppr}{''.join(runs)}</w:p>"

    body = "".join(para_xml(p) for p in paragraphs)
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<w:document xmlns:w="{W}"><w:body>{body}<w:sectPr/></w:body></w:document>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '</Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)
