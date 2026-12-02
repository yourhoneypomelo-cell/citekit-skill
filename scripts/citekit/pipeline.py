"""End-to-end case runner: discover -> snapshot -> early result.json -> parse -> audit(before) -> dedupe ->
plan edits -> renumber/render -> write manuscript and library -> verify -> claim worksheet -> audit(after)
-> result.json. Each stage is wrapped so a failure is recorded and later stages still run where possible.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
import traceback

from . import __version__, bibparse, dedupe as dd, discover, manuscript as M, model, ops, styles, verify
from . import textnorm as tn


RESERVED = {"case_id", "status", "final", "updated_at", "runtime_seconds", "stages", "artifact_index"}
JUDGE_ZH = {"supports": "支持", "partial": "部分支持", "background_only": "仅作背景", "does_not_support": "不支持",
            "cannot_judge": "无法判断", "": "未判定"}
LEVEL_ZH = {"fulltext": "全文", "abstract": "摘要", "title_only": "仅题名"}


def contract_spec(oc) -> list:
    """Normalize output_contract to [{name, type, enum, children:[{name,type}]}].

    Accepts a JSON-schema object (properties/required), a dict of field -> description or template,
    a list of names or {name, type} items, or {fields: ...}/{required_fields: ...} wrappers.
    """
    def typ(v):
        if isinstance(v, dict):
            t = v.get("type")
            if isinstance(t, list):
                t = next((x for x in t if x != "null"), "")
            if t:
                return t
            if v.get("properties") or v.get("required"):
                return "object"
            return "object" if v and not ({"description", "enum", "items", "format"} & set(v)) else ""
        if isinstance(v, list):
            return "array"
        return ""

    def children(v):
        if not isinstance(v, dict):
            return []
        if isinstance(v.get("properties"), dict):
            names = list(dict.fromkeys(list(v.get("required") or []) + list(v["properties"])))
            return [{"name": k, "type": typ(v["properties"].get(k, {}))} for k in names]
        if isinstance(v.get("required"), list):
            return [{"name": k, "type": "string"} for k in v["required"] if isinstance(k, str)]
        if v and not ({"type", "description", "enum", "items"} & set(v)) and all(isinstance(x, (str, dict, list)) for x in v.values()):
            return [{"name": k, "type": typ(x)} for k, x in v.items()]
        return []

    out = []
    if oc is None:
        return out
    if isinstance(oc, dict) and isinstance(oc.get("properties"), dict):
        req = list(oc.get("required") or [])
        for k in dict.fromkeys(req + list(oc["properties"])):
            v = oc["properties"].get(k, {})
            out.append({"name": k, "type": typ(v), "enum": v.get("enum") if isinstance(v, dict) else None,
                        "children": children(v) if typ(v) == "object" else []})
        return out
    if isinstance(oc, dict) and ("fields" in oc or "required_fields" in oc):
        return contract_spec(oc.get("fields") or oc.get("required_fields"))
    if isinstance(oc, dict):
        for k, v in oc.items():
            out.append({"name": k, "type": typ(v), "enum": v.get("enum") if isinstance(v, dict) else None,
                        "description": v if isinstance(v, str) else (v.get("description", "") if isinstance(v, dict) else ""),
                        "children": children(v) if typ(v) == "object" else []})
        return out
    if isinstance(oc, list):
        for it in oc:
            if isinstance(it, str):
                out.append({"name": it, "type": "", "enum": None, "children": []})
            elif isinstance(it, dict):
                n = it.get("name") or it.get("field") or it.get("key")
                if n:
                    out.append({"name": n, "type": it.get("type", ""), "enum": it.get("enum"), "children": children(it)})
    return out


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp, path)


def write_text(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def read_text(path):
    with open(path, "rb") as fh:
        return M.decode(fh.read())


def _bbox_xml_to_text(xml_bytes: bytes) -> str:
    """Reconstruct natural column reading order from `pdftotext -bbox` XML (stdlib only)."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return ""
    pages_out = []
    for page in root.iter():
        if not page.tag.endswith("page"):
            continue
        pw = float(page.get("width") or 0)
        words = []
        for w in page.iter():
            if not w.tag.endswith("word"):
                continue
            txt = (w.text or "").strip()
            if not txt:
                continue
            words.append((float(w.get("xMin", 0)), float(w.get("yMin", 0)),
                          float(w.get("xMax", 0)), float(w.get("yMax", 0)), txt))
        if not words:
            continue
        # Group words into visual lines by vertical overlap and horizontal gap (allowing slight kerning overlap)
        words.sort(key=lambda t: (t[1], t[0]))
        lines = []  # [x0, y0, x1, y1, [tokens]]
        gutter = max(24.0, pw * 0.045) if pw else 30.0
        for x0, y0, x1, y1, txt in words:
            yc = (y0 + y1) / 2.0
            placed = False
            best_ln = None
            best_dx = None
            for ln in lines:
                lyc = (ln[1] + ln[3]) / 2.0
                lh = max(1.0, ln[3] - ln[1], y1 - y0)
                if abs(yc - lyc) <= max(4.5, lh * 0.65):
                    dx = x0 - ln[2]
                    if -4.0 <= dx <= gutter and (best_dx is None or dx < best_dx):
                        best_dx = dx
                        best_ln = ln
            if best_ln is not None:
                best_ln[0] = min(best_ln[0], x0)
                best_ln[2] = max(best_ln[2], x1)
                best_ln[1], best_ln[3] = min(best_ln[1], y0), max(best_ln[3], y1)
                best_ln[4].append(txt)
                placed = True
            if not placed:
                lines.append([x0, y0, x1, y1, [txt]])
        mid = pw * 0.5 if pw else 300.0
        left, right, wide = [], [], []
        for ln in lines:
            # Mutually exclusive assignment: centered lines near mid stay in wide (never duplicated)
            if ln[2] <= mid + 6 and ln[0] < mid - 12:
                left.append(ln)
            elif ln[0] >= mid - 6 and ln[2] > mid + 12:
                right.append(ln)
            else:
                wide.append(ln)
        # Only reorder as two-column when left & right genuinely co-occur vertically and dominate narrow lines
        co_y = []
        for ll in left:
            if any(abs(((ll[1] + ll[3]) - (rl[1] + rl[3])) / 2.0) <= 14.0 for rl in right):
                co_y.append(ll[1])
        is_two_col = (len(co_y) >= 3 and len(left) >= 3 and len(right) >= 3
                      and (len(left) + len(right)) > len(wide))
        if is_two_col:
            # Skip tiny top running headers above wide title/abstract blocks when finding where columns begin
            wide_sorted = sorted(wide, key=lambda l: (l[1], l[0]))
            co_y_sorted = sorted(co_y)
            col_top = co_y_sorted[0]
            # If wide title/abstract lines sit below a single top header line, start columns after those wide lines
            below_first = [w for w in wide_sorted if col_top < w[1] < (co_y_sorted[-1] if co_y_sorted else col_top)]
            if below_first:
                # Check if at least 3 co-occurring column lines still sit below the last top-wide block
                last_top_w = below_first[-1][3]
                after_w = [y for y in co_y_sorted if y >= last_top_w - 2.0]
                if len(after_w) >= 3:
                    col_top = after_w[0]
            top_lines = sorted([ln for ln in lines if ln[1] < col_top - 2.0], key=lambda l: (l[1], l[0]))
            top_set = {id(ln) for ln in top_lines}
            col_left = sorted([ln for ln in left if id(ln) not in top_set], key=lambda l: (l[1], l[0]))
            col_right = sorted([ln for ln in right if id(ln) not in top_set], key=lambda l: (l[1], l[0]))
            bot_wide = sorted([ln for ln in wide if id(ln) not in top_set], key=lambda l: (l[1], l[0]))
            ordered = top_lines + col_left + col_right + bot_wide
        else:
            ordered = sorted(lines, key=lambda l: (l[1], l[0]))
        pages_out.append("\n".join(" ".join(ln[4]) for ln in ordered))
    return "\n\n".join(pages_out)


def _ocr_pdf(path: str, max_pages: int = 8) -> tuple:
    """Fallback OCR for scanned/image-only PDFs using pdftoppm (or pymupdf) + tesseract."""
    path = os.path.abspath(path)
    tess = shutil.which("tesseract")
    if not tess:
        return "", ""
    import tempfile
    pdftoppm = shutil.which("pdftoppm")
    lang = "eng"
    try:
        rl = subprocess.run([tess, "--list-langs"], capture_output=True, timeout=10)
        langs = M.decode(rl.stdout + rl.stderr)
        if "chi_sim" in langs:
            lang = "chi_sim+eng"
    except (OSError, subprocess.TimeoutExpired):
        pass
    with tempfile.TemporaryDirectory() as td:
        imgs = []
        if pdftoppm:
            try:
                subprocess.run([pdftoppm, "-png", "-r", "200", "-f", "1", "-l", str(max_pages),
                                path, os.path.join(td, "page")], capture_output=True, timeout=45)
                imgs = sorted(os.path.join(td, f) for f in os.listdir(td) if f.endswith(".png"))
            except (OSError, subprocess.TimeoutExpired):
                imgs = []
        if not imgs:
            try:
                import fitz
                doc = fitz.open(path)
                for idx in range(min(len(doc), max_pages)):
                    pix = doc[idx].get_pixmap(dpi=200)
                    out_p = os.path.join(td, f"page-{idx + 1:02d}.png")
                    pix.save(out_p)
                    imgs.append(out_p)
                doc.close()
            except Exception:
                imgs = []
        if not imgs:
            return "", ""
        chunks = []
        t_start = time.time()
        for img in imgs:
            if time.time() - t_start > 55.0:
                break
            try:
                r = subprocess.run([tess, img, "stdout", "-l", lang], capture_output=True, timeout=25)
                if r.returncode == 0 and r.stdout.strip():
                    chunks.append(M.decode(r.stdout).strip())
            except (OSError, subprocess.TimeoutExpired):
                continue
        txt = "\n\n".join(chunks)
        if len(re.sub(r"\s+", "", txt)) >= 20:
            return txt, f"ocr-tesseract({lang})"
    return "", ""


def pdf_text(path: str, max_pages: int = 30, max_ocr_pages: int = 8) -> tuple:
    """Return (text, origin). Reconstructs natural column order; falls back to OCR for scanned PDFs."""
    path = os.path.abspath(path)
    opened_pdf = False
    has_tool = False
    best_txt, best_origin = "", ""
    is_pdf_header = False
    try:
        with open(path, "rb") as _fh:
            is_pdf_header = b"%PDF-" in _fh.read(16)
    except OSError:
        return "", "no_pdf_text_tool"
    exe = shutil.which("pdftotext")
    if exe:
        has_tool = True
        try:
            rb = subprocess.run([exe, "-bbox", "-l", str(max_pages), path, "-"], capture_output=True, timeout=60)
            if rb.returncode == 0:
                opened_pdf = True
                if rb.stdout.strip():
                    txt = _bbox_xml_to_text(rb.stdout)
                    if len(re.sub(r"\s+", "", txt)) >= 40:
                        return txt, "pdftotext-bbox"
                    if txt.strip():
                        best_txt, best_origin = txt, "pdftotext-bbox"
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            r = subprocess.run([exe, "-l", str(max_pages), path, "-"], capture_output=True, timeout=60)
            if r.returncode == 0:
                opened_pdf = True
                if r.stdout.strip():
                    txt = M.decode(r.stdout)
                    if len(re.sub(r"\s+", "", txt)) >= 40:
                        return txt, "pdftotext"
                    if len(txt.strip()) > len(best_txt.strip()):
                        best_txt, best_origin = txt, "pdftotext"
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        import fitz  # optional PyMuPDF
        has_tool = True
        doc = fitz.open(path)
        opened_pdf = True
        txt = "\n".join(doc[i].get_text("text") for i in range(min(len(doc), max_pages)))
        doc.close()
        if len(re.sub(r"\s+", "", txt)) >= 40:
            return txt, "pymupdf"
        if len(txt.strip()) > len(best_txt.strip()):
            best_txt, best_origin = txt, "pymupdf"
    except Exception:
        pass
    try:
        import pypdf  # optional
        has_tool = True
        rd = pypdf.PdfReader(path)
        if len(rd.pages) > 0:
            opened_pdf = True
        txt = "\n".join((p.extract_text() or "") for p in rd.pages[:max_pages])
        if len(re.sub(r"\s+", "", txt)) >= 40:
            return txt, "pypdf"
        if len(txt.strip()) > len(best_txt.strip()):
            best_txt, best_origin = txt, "pypdf"
    except Exception:
        pass
    # Scanned / image-only PDF fallback using container ocr-tool (tesseract + pdftoppm/pymupdf)
    if opened_pdf or is_pdf_header:
        ocr_txt, ocr_origin = _ocr_pdf(path, max_pages=max_ocr_pages)
        if ocr_txt:
            return ocr_txt, ocr_origin
    if best_txt.strip():
        return best_txt, best_origin
    if opened_pdf:
        return "", "scanned_pdf_no_ocr_tool"
    if has_tool and (is_pdf_header or path.lower().endswith(".pdf")):
        return "", "corrupt_pdf"
    return "", "no_pdf_text_tool"


class Run:
    def __init__(self, input_dir, output_dir, work_dir, plan_path=None, style=None, offline=None,
                 keep_original_refs=None, uncited=None, verify_budget=45.0, marker=None,
                 override=None, keep_existing_outputs=False, verify_online=False):
        self.input_dir, self.out, self.work = (os.path.abspath(input_dir), os.path.abspath(output_dir),
                                               os.path.abspath(work_dir))
        self.plan_path, self.style_arg, self.offline_arg = plan_path, style, offline
        self.keep_original_refs, self.uncited, self.verify_budget, self.marker = keep_original_refs, uncited, verify_budget, marker
        self.override = override or {}
        self.keep_existing_outputs = bool(keep_existing_outputs)
        self.verify_online = bool(verify_online)
        self.t0 = time.time()
        self.stages, self.problems, self.change_log = [], [], []
        self.artifacts = {}
        self.result = {}

    # ------------------------------------------------------------ helpers
    def stage(self, name, fn):
        t = time.time()
        try:
            val = fn()
            self.stages.append({"stage": name, "status": "ok", "seconds": round(time.time() - t, 2)})
            return val
        except Exception as exc:
            self.stages.append({"stage": name, "status": "failed", "seconds": round(time.time() - t, 2),
                                "error": f"{type(exc).__name__}: {exc}"})
            self.problems.append({"type": "run_failure", "stage": name, "detail": f"{type(exc).__name__}: {exc}",
                                  "trace": traceback.format_exc(limit=3)[-800:]})
            return None

    def art(self, name, rel, desc, editable=False):
        self.artifacts[name] = {"path": os.path.join(self.out, rel).replace("\\", "/"), "description": desc,
                                "editable": editable}

    def save_result(self, status, final=False):
        index = {}
        for k, v in self.artifacts.items():
            if os.path.exists(v["path"]):
                item = dict(v)
                if final:
                    try:
                        item["size"] = os.path.getsize(v["path"])
                        item["sha256"] = discover.sha256(v["path"])
                    except OSError:
                        pass
                index[k] = item
        self.result.update({"status": status, "final": final, "updated_at": now(),
                            "runtime_seconds": round(time.time() - self.t0, 2), "stages": self.stages,
                            "artifact_index": index})
        names = {f["name"] for f in getattr(self, "contract", [])}
        if "artifacts" in names and "artifacts" not in self.result:
            self.result["artifacts"] = index
        # Keep serialized result.json concise and readable (~6-15 KB); full work tables live in /app/work/dashboard.json
        compact = {k: v for k, v in self.result.items()
                   if k not in ("library_index", "uncited_claim_candidates", "placement_guide", "contract_autofill", "artifacts") or k in names}
        write_json(os.path.join(self.out, "result.json"), compact)

    # ------------------------------------------------------------ main
    def run(self):
        os.makedirs(self.out, exist_ok=True)
        os.makedirs(self.work, exist_ok=True)
        self.clean_output()
        task_text = ""
        task_cands = [os.path.join(self.input_dir, "task.md")]
        if os.path.abspath(self.input_dir) == os.path.abspath("/input"):
            task_cands.append("/app/task.md")
        for cand in task_cands:
            if os.path.isfile(cand):
                task_text = read_text(cand)
                break
        found = self.stage("discover", lambda: discover.discover(self.input_dir, task_text, self.override)) or {
            "case": {}, "manuscripts": [], "libraries": [], "sources": [], "files": [], "decisions": [],
            "unsupported": [], "options": {"actions": [], "style": "", "offline": False}}
        case = found["case"] if isinstance(found.get("case"), dict) else {}
        blob = json.dumps(case, ensure_ascii=False) + task_text
        self.lang = "zh" if len(re.findall(r"[一-鿿]", blob)) >= 6 else "en"
        oc = case.get("output_contract")
        self.result = {"case_id": case.get("case_id") or case.get("id") or os.path.basename(os.path.normpath(self.input_dir)),
                       "tool": f"citekit {__version__}", "started_at": now(), "status": "running",
                       "inputs": {"case_json": os.path.join(self.input_dir, "case.json"), "task_md_found": bool(task_text),
                                  "files": [{"path": f["path"], "kind": f["kind"], "size": f["size"],
                                             "sha256": discover.sha256(f["path"]) if f["kind"] not in ("unreadable",) else ""}
                                            for f in found["files"]][:200],
                                  "discovery_decisions": found["decisions"]},
                       "output_contract": oc}
        self.contract = contract_spec(oc)
        for f in self.contract:
            if f["name"] not in RESERVED:
                self.result.setdefault(f["name"], None)
        self.save_result("running")
        self.snapshot(found)
        if case.get("_missing"):
            self.problems.append({"type": "missing_material", "detail": "case.json not found in input directory"})
        for u in found["unsupported"]:
            self.problems.append({"type": "unsupported_input", "file": u["path"], "detail": u["kind"]})
        for d in found["decisions"]:
            if d.get("role") == "not_used":
                self.problems.append({"type": "needs_human_check", "file": d["file"], "detail": d["reason"]})
        opts = found["options"]
        style = self.style_arg or opts.get("style") or ""
        style_reason = "command line" if self.style_arg else opts.get("style_reason", "")
        offline = self.offline_arg if self.offline_arg is not None else opts.get("offline", False)
        plan, self.plan_log = {}, []
        if self.plan_path:
            if not os.path.exists(self.plan_path):
                self.problems.append({"type": "plan_error", "detail": f"plan file not found: {self.plan_path}"})
            else:
                try:
                    plan = ops.normalize_plan(json.loads(read_text(self.plan_path)), self.plan_log)
                except ValueError as exc:
                    self.problems.append({"type": "plan_error", "detail": f"plan JSON invalid: {exc}"})
        if plan.get("style") and not self.style_arg:
            style, style_reason = plan["style"], "plan.json"
        raw_notes = plan.get("notes")
        if isinstance(raw_notes, str):
            agent_notes = [raw_notes]
        elif isinstance(raw_notes, (list, tuple)):
            agent_notes = list(raw_notes)
        elif isinstance(raw_notes, dict):
            agent_notes = [json.dumps(raw_notes, ensure_ascii=False)]
        elif raw_notes:
            agent_notes = [str(raw_notes)]
        else:
            agent_notes = []
        agent_notes = [str(x).strip() for x in agent_notes if str(x).strip()]
        if agent_notes:
            self.result["agent_notes"] = agent_notes
        unsupported = {u["path"] for u in found["unsupported"]}
        mlist = [m for m in found["manuscripts"] if m not in unsupported and not m.lower().endswith((".doc", ".odt", ".rtf", ".wps", ".pages", ".pdf"))]
        for m in found["manuscripts"]:
            if m not in mlist and not m.lower().endswith(".pdf"):
                self.problems.append({"type": "unsupported_input", "file": m,
                                      "detail": "manuscript format not supported (save as .docx, .md, .tex or .txt)"})
        if not mlist:
            alt = [f["path"] for f in found["files"] if f["kind"] in ("manuscript", "docx") and f["path"] not in found["manuscripts"]]
            if alt:
                mlist = alt[:1]
                self.problems.append({"type": "needs_human_check", "file": alt[0],
                                      "detail": "the named manuscript is unusable; used this other manuscript-like file instead"})
        if not mlist:
            explicit_pdfs = [m for m in found["manuscripts"] if m.lower().endswith(".pdf")]
            if explicit_pdfs:
                cand_pdfs = list(explicit_pdfs)
            else:
                all_pdfs = [f["path"] for f in found["files"] if f["kind"] == "pdf"]
                hinted_pdfs = [
                    p for p in all_pdfs
                    if discover.MANUSCRIPT_HINT.search(os.path.basename(p))
                    and not discover.SOURCE_HINT.search(os.path.splitext(p)[0])
                ]
                if hinted_pdfs:
                    cand_pdfs = hinted_pdfs
                elif not found["libraries"]:
                    cand_pdfs = sorted(
                        all_pdfs,
                        key=lambda p: (
                            0 if discover.MANUSCRIPT_HINT.search(os.path.basename(p)) else 1,
                            1 if discover.SOURCE_HINT.search(os.path.splitext(p)[0]) else 0,
                            p,
                        ),
                    )
                else:
                    cand_pdfs = []
            for pdf_p in cand_pdfs:
                ptxt, porig = pdf_text(pdf_p)
                if not ptxt.strip():
                    if pdf_p in explicit_pdfs:
                        self.problems.append({"type": "source_unreadable", "file": pdf_p, "detail": porig})
                    continue
                c_cnt = len(re.findall(
                    r"\[\d{1,3}(?:[,\-–]\s*\d{1,3})*\]|\([A-Z][A-Za-z\-]+[^()]{0,40}(?:19|20)\d\d\)|"
                    r"[（(][\u4e00-\u9fff·]{1,6}(?:等|和[\u4e00-\u9fff]+)?[,，\s]*(?:19|20)\d\d[)）]",
                    ptxt,
                ))
                if pdf_p in explicit_pdfs or c_cnt >= 3 or discover.MANUSCRIPT_HINT.search(os.path.basename(pdf_p)):
                    ext_path = os.path.join(self.work, os.path.splitext(os.path.basename(pdf_p))[0] + ".pdf_extracted.txt")
                    write_text(ext_path, ptxt)
                    mlist = [ext_path]
                    found["sources"] = [s for s in found["sources"] if s != pdf_p]
                    self.problems.append({
                        "type": "needs_human_check", "file": pdf_p,
                        "detail": f"manuscript is a PDF ({porig}); audited/revised extracted text to editable .txt (original PDF cannot be edited in place)",
                    })
                    break
        found["manuscripts"] = mlist
        library_only = not mlist and bool(found["libraries"])
        if not mlist and not library_only:
            self.problems.append({"type": "missing_material", "detail": "no manuscript file found (md/txt/tex/docx)"})
        ms = None
        if mlist:
            mpath = mlist[0]
            ms = self.stage("load_manuscript", lambda: M.load(mpath))
            if ms is None:
                self.problems.append({"type": "unsupported_input", "file": mpath, "detail": "manuscript could not be parsed"})
            elif ms.fmt != "docx" and ("�" * 3 in ms.text()[:20000] or "\x00" in ms.text()[:20000]):
                self.problems.append({"type": "unsupported_input", "file": mpath, "detail": "manuscript is not readable text"})
                ms = None
            elif self.lang == "en" and len(re.findall(r"[一-鿿]", ms.text()[:6000])) >= 20 and \
                    not re.search(r"\b(?:in english|english report)\b", blob, re.I):
                self.lang = "zh"
        library, lib_issues, lib_formats = [], [], []
        for lp in found["libraries"]:
            res = self.stage(f"parse_library:{os.path.basename(lp)}", lambda lp=lp: bibparse.parse_library_file(lp))
            if res:
                es, iss, fmt = res
                library.extend(es)
                lib_issues.extend(iss)
                lib_formats.append({"file": lp, "format": fmt, "entries": len(es)})
        if ms and ms.fmt == "tex" and ms.tex_bib and not found["libraries"]:
            for name in ms.tex_bib:
                for cand in (name, name + ".bib"):
                    p = os.path.join(os.path.dirname(ms.path), cand)
                    if os.path.isfile(p):
                        es, iss, fmt = bibparse.parse_library_text(read_text(p), p)
                        library.extend(es)
                        lib_issues.extend(iss)
                        lib_formats.append({"file": p, "format": fmt, "entries": len(es)})
        self.result["library_sources"] = lib_formats
        has_fn_defs = bool(ms and ms.fmt in ("md", "txt") and re.search(r"^\s*\[\^[^\]]+\]:", ms.text(), re.M))
        if not library and not (ms and ms.ref_range) and not has_fn_defs:
            self.problems.append({"type": "missing_material", "detail": "no reference library and no reference list in the manuscript"})
        for i in lib_issues:
            self.problems.append({"type": "library_parse_issue", **i})
        self.save_result("running")
        if ms is None and library_only and library:
            self.stage("library_only", lambda: self.run_library_only(library, plan, style, style_reason, offline, found))
            return self.result
        if ms is None:
            if found.get("sources"):
                self.stage("load_sources", lambda: self.load_sources(found["sources"], ops.Corpus([], "none")))
            self.finish(None, None, found, style, style_reason)
            return self.result
        issues = []
        corpus, listinfo = ops.build_corpus(ms, library, issues)
        self._all_entries = [model.copy_entry(e) for e in corpus.entries]
        for i in issues:
            self.problems.append({"type": "reference_list_issue", **i})
        for e in corpus.entries:
            for d in e.get("metadata_diff") or []:
                if d["field"] == "first_author" and tn.surname_key(d["printed"]) == tn.surname_key(d["library"]):
                    continue
                self.problems.append({"type": "needs_human_check", "key": e.get("key"),
                                      "detail": f"printed reference [{e.get('citation_number')}] {model.summary(e, 60)}: "
                                                f"{d['field']} is '{d['printed']}' in the manuscript but '{d['library']}' in the library",
                                      "field": d["field"], "printed": d["printed"], "library": d["library"]})
            if e.get("citation_number") and not e.get("library_key") and corpus.origin == "embedded_list+library":
                self.problems.append({"type": "needs_human_check", "key": e.get("key"),
                                      "detail": f"printed reference [{e.get('citation_number')}] {model.summary(e, 70)} has no record "
                                                f"in the library; authenticity unverified, possibly fabricated" +
                                                (f"; DOI {e['doi']} to check" if e.get("doi") else "")})
        cites = M.find_citations(ms)
        M.attach_context(ms, cites)
        linkinfo = ops.link(ms, corpus, cites)
        if linkinfo.get("numbered_by_order"):
            # Freeze original 1..N library numbers so dedupe + move_section/delete_section relinking never shifts papers
            for i, e in enumerate(corpus.entries, 1):
                if not e.get("citation_number"):
                    e["citation_number"] = str(i)
        if ms and ms.fmt == "docx" and getattr(ms.docx, "citation_fields", None):
            self.problems.append({
                "type": "needs_human_check",
                "detail": f"DOCX contains {len(ms.docx.citation_fields)} Word/Zotero/EndNote citation field code(s); "
                          f"visible text was synchronized — unlink fields in Word before clicking 'Update Fields' to keep edits",
            })
        system = plan.get("system") or linkinfo["main_system"]
        st_resolved = styles.resolve_style(style or "")
        if system == "none":
            system = "authoryear" if st_resolved in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear") else "numeric"
        elif not plan.get("system") and style:
            if system == "numeric" and st_resolved in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear"):
                system = "authoryear"
            elif system == "authoryear" and st_resolved in ("gbt7714-numeric", "gbt7714-2025-numeric", "ieee", "vancouver", "nature", "acs"):
                system = "numeric"
        if not style:
            style = "apa7" if system == "authoryear" and not any(tn.has_cjk(e.get("title", "")) for e in corpus.entries[:10]) else (
                "gbt7714-authoryear" if system == "authoryear" else "gbt7714-numeric")
            style_reason = f"default for {system} citations (no style named in the case)"
        before = self.stage("audit_before", lambda: ops.audit(ms, corpus, cites, linkinfo, "before"))
        if before:
            write_json(os.path.join(self.out, "audit_before.json"), before)
            self.art("audit_before", "audit_before.json", "audit of the original manuscript and library")
        self.result["citation_system"] = {"detected": linkinfo["main_system"], "used": system, "counts": linkinfo["systems"],
                                          "numbered_by_list_order": linkinfo.get("numbered_by_order", False)}
        self.result["style"] = self._build_style_info(style, style_reason, found, plan)
        self.result["manuscript_headings"] = [b.text.strip()[:70] for b in ms.blocks if b.kind in ("heading", "ref_heading")][:30]
        self._orig_numbers = {e.get("key"): str(e.get("citation_number") or "") for e in corpus.entries}
        self.save_result("running")
        dres = self.stage("dedupe", lambda: self.do_dedupe(corpus, cites, plan))
        log = []
        sec_state = {"deleted": False, "moved": False, "merged": False, "heading_changes": [], "merged_list": []}

        def _do_section_ops():
            if plan.get("delete_section"):
                for dv in plan["delete_section"]:
                    h = dv.get("heading") if isinstance(dv, dict) else str(dv)
                    err = ops.delete_section(ms, h or "")
                    log.append({"op": "delete_section", "status": "failed" if err else "done", "detail": err,
                                "heading": h})
                    sec_state["deleted"] = sec_state["deleted"] or not err
            if plan.get("merge_section"):
                for mg in plan["merge_section"]:
                    if not isinstance(mg, dict):
                        log.append({"op": "merge_section", "status": "failed",
                                    "detail": f"merge_section item must be an object with 'source' and 'into': {mg!r}"})
                        continue
                    src_h = str(mg.get("source") or mg.get("heading") or mg.get("from") or "")
                    into_h = str(mg.get("into") or mg.get("target") or mg.get("to") or "")
                    err = ops.merge_section(ms, src_h, into_h)
                    log.append({"op": "merge_section", "status": "failed" if err else "done", "detail": err, **mg})
                    if not err:
                        sec_state["merged"] = True
                        sec_state["merged_list"].append({"source": src_h, "into": into_h})
            if plan.get("move_section"):
                for mv in plan["move_section"]:
                    if not isinstance(mv, dict):
                        log.append({"op": "move_section", "status": "failed",
                                    "detail": f"move_section item must be an object with 'heading' and 'before': {mv!r}"})
                        continue
                    err = ops.move_section(ms, str(mv.get("heading") or ""), str(mv.get("before") or ""))
                    log.append({"op": "move_section", "status": "failed" if err else "done", "detail": err, **mv})
                    sec_state["moved"] = sec_state["moved"] or not err
            if (sec_state["deleted"] or sec_state["moved"] or sec_state["merged"]) and plan.get("renumber_headings", True):
                hc = ops.renumber_headings(ms)
                sec_state["heading_changes"] = hc
                for h in hc:
                    log.append({"op": "renumber_heading", "status": "done", "detail": f"{h['old']} -> {h['new']}", "heading": h["before"]})

        if plan.get("delete_section") or plan.get("move_section") or plan.get("merge_section"):
            self.stage("section_ops", _do_section_ops)
        n_replaced_text, replaced_spans = 0, []
        if plan.get("replace_text"):
            res_rt = self.stage("replace_text", lambda: ops.apply_replace_text(ms, plan["replace_text"], log))
            if res_rt:
                n_replaced_text, replaced_spans = res_rt
        if sec_state["heading_changes"] or sec_state["merged_list"]:
            stale_xr = ops.find_stale_crossrefs(ms, sec_state["heading_changes"], sec_state["merged_list"], ignore_spans=replaced_spans)
            if stale_xr:
                self.result["stale_crossrefs"] = stale_xr
                sugg = "; ".join(f"{x['match']}→{x['suggested_new']}" for x in stale_xr[:8])
                self.problems.append({
                    "type": "needs_human_check",
                    "detail": f"stale prose section cross-references detected after section renumbering ({sugg}); "
                              f"update via plan.json 'replace_text'",
                })
            elif sec_state["heading_changes"] and not plan.get("replace_text"):
                hc = sec_state["heading_changes"]
                self.problems.append({"type": "needs_human_check", "detail":
                                      "section numbers changed after section edits (" + ", ".join(f"{h['old']}→{h['new']}" for h in hc) +
                                      "); check cross-references such as 第2节 / Section 2 in the text"})
        deleted_sec, moved, merged_sec = sec_state["deleted"], sec_state["moved"], sec_state["merged"]
        if deleted_sec or moved or merged_sec or n_replaced_text:
            eid_by_key = {e.get("key"): e["eid"] for e in corpus.entries}
            cites = M.find_citations(ms)
            M.attach_context(ms, cites)
            saved = {e["eid"]: e.get("citation_number") for e in corpus.entries}
            ops.link(ms, corpus, cites)
            for e in corpus.entries:
                e["citation_number"] = saved.get(e["eid"])
            self.stage("dedupe_remap_after_sections", lambda: self.remap_after_dedupe(cites, eid_by_key))
            self.result["manuscript_headings"] = [b.text.strip()[:70] for b in ms.blocks if b.kind in ("heading", "ref_heading")][:30]
        occ = self.stage("apply_plan", lambda: ops.apply_plan(ms, corpus, cites, plan, log)) or cites
        log = self.plan_log + log
        self._removed_keys = {x.get("key") for x in log if x.get("op") == "remove" and x.get("status") == "done" and x.get("key")}
        self.change_log.extend({"stage": "plan", **x} for x in log)
        self.result["plan_operations"] = {"done": sum(x["status"] == "done" for x in log),
                                          "failed": [x for x in log if x["status"] in ("failed", "no_match")]}
        for x in log:
            if x["status"] in ("failed", "no_match"):
                self.problems.append({"type": "plan_op_failed", "op": x.get("op"), "detail": x.get("detail") or x["status"],
                                      "anchor": x.get("anchor", ""), "refs": x.get("refs") or x.get("from") or x.get("ref", "")})
        keep_orig = self.keep_original_refs
        if keep_orig is None:
            if "keep_reference_wording" in plan:
                keep_orig = bool(plan.get("keep_reference_wording"))
            else:
                keep_orig = bool((found or {}).get("options", {}).get("keep_reference_wording", False))
        uncited_mode = self.uncited or plan.get("uncited") or "drop_library_only"
        system_switched = (
            linkinfo["main_system"] in ("numeric", "authoryear")
            and system in ("numeric", "authoryear")
            and system != linkinfo["main_system"]
        )
        unify = bool(plan["unify_system"]) if "unify_system" in plan else (
            system_switched or bool((found or {}).get("options", {}).get("unify_system"))
        )
        rr = self.stage("renumber_render", lambda: ops.renumber_and_render(
            ms, corpus, occ, system, style, {"uncited": uncited_mode, "marker": self.marker or plan.get("marker"),
                                             "unify_system": unify}))
        if rr:
            for c in occ:
                if c.get("unresolved") and not c.get("delete"):
                    self.problems.append({"type": "needs_human_check", "detail":
                                          f"dangling citation {c.get('raw')} in section '{c.get('section', '')}': "
                                          f"{', '.join(c['unresolved'])} has no entry; marked with '?' in the output",
                                          "sentence": (c.get("sentence") or "")[:200]})
            self.write_outputs(ms, corpus, rr, system, style, listinfo, keep_orig, found)
        vres = None
        if rr:
            verify_asked = self.verify_online or ("verify" in ((found or {}).get("options", {}).get("actions", []) if found else []))
            do_online = verify_asked and (not offline) and verify.network_available()
            vres = self.stage("verify_sources", lambda: verify.verify_entries(
                rr["entries"], online=do_online, budget_s=self.verify_budget,
                cache_path=os.path.join(self.work, "verification_cache.json")))
            if vres is not None:
                write_json(os.path.join(self.out, "verification.json"), vres)
                self.art("verification", "verification.json", "per-entry DOI/Crossref verification with field differences")
        srcs = self.stage("load_sources", lambda: self.load_sources(found["sources"], corpus))
        if rr:
            new_ms = self.stage("reload_output", lambda: self.reload_output(ms))
            if new_ms is not None:
                c2 = M.find_citations(new_ms)
                M.attach_context(new_ms, c2)
                corpus2, _ = ops.build_corpus(new_ms, [model.copy_entry(e) for e in rr["entries"]], [])
                li2 = ops.link(new_ms, corpus2, c2)
                srcs_by_key = {corpus.by_eid[eid].get("key"): v for eid, v in (srcs or {}).items() if eid in corpus.by_eid}
                srcs_c2 = {e["eid"]: srcs_by_key[e.get("key")] for e in corpus2.entries if e.get("key") in srcs_by_key}
                after = self.stage("audit_after", lambda: ops.audit(new_ms, corpus2, c2, li2, "after", sources=srcs_c2))
                if after is not None:
                    self._after_ms, self._after_cites, self._after_audit = new_ms, c2, after
                    write_json(os.path.join(self.out, "audit_after.json"), after)
                    self.art("audit_after", "audit_after.json", "audit of the revised manuscript against the revised list")
                    self.result["audit_after"] = {"passed": after["passed"], "counts": after["counts"],
                                                  "errors": [f for f in after["findings"] if f["severity"] == "error"][:30]}
                key_to_eid = {e.get("key"): e["eid"] for e in corpus.entries}
                for c in c2:
                    c["eids"] = [key_to_eid.get(corpus2.by_eid[x].get("key"), x) for x in c.get("eids", []) if x in corpus2.by_eid]
                rows = verify.claim_evidence(c2, corpus, srcs or {}, lang=getattr(self, "lang", "zh"))
                self.write_claims(rows, vres, after, found)
                guide_txt, guide_meta = ops.build_placement_guide(new_ms, corpus, c2, sources=srcs or {}, audit_res=after)
                pg_out = os.path.join(self.work, "placement_guide.txt")
                if guide_txt:
                    write_text(pg_out, guide_txt)
                    self.result["placement_guide"] = guide_meta
                elif os.path.exists(pg_out):
                    try:
                        os.remove(pg_out)
                    except OSError:
                        pass
        if before:
            self.result["audit_before"] = {"passed": before["passed"], "counts": before["counts"],
                                           "errors": [f for f in before["findings"] if f["severity"] == "error"][:30]}
        cand_src = []
        if getattr(self, "_after_audit", None):
            cand_src = self._after_audit.get("uncited_claim_candidates", [])
        elif before:
            cand_src = before["uncited_claim_candidates"]
        ranked = ops.rank_candidates(cand_src)
        self.result["uncited_claim_candidates"] = ranked[:40]
        for row in ranked:
            mc = row.get("maybe_candidates") or []
            if len(mc) >= 2 and mc[0]["score"] == mc[1]["score"]:
                self.problems.append({"type": "needs_human_check", "detail":
                                      f"possible duplicate via sentence match: {' / '.join(x['key'] or '' for x in mc[:2])}",
                                      "sentence": row.get("sentence", "")[:200],
                                      "evidence": f"two library records match the uncited sentence equally well; insert only after a human decides"})
        self.result["library_index"] = self.library_index(
            corpus_all=getattr(self, "_all_entries", None) or corpus.entries,
            listed=rr["entries"] if rr else [],
            mapping=rr.get("mapping") if rr else None,
        )
        self._write_library_index_txt()
        self.finish(ms, rr, found, style, style_reason, dres=dres, vres=vres)
        return self.result

    def _build_style_info(self, style: str, style_reason: str, found, plan: dict) -> dict:
        target = styles.resolve_style(style)
        info = {"target": target, "reason": style_reason, "native_supported": True}
        raw_req = self.style_arg or (plan.get("style") if isinstance(plan, dict) else "") or ""
        unsup_st = (found or {}).get("options", {}).get("unsupported_style", "")
        non_native = ""
        if raw_req and not styles.is_native_style(raw_req):
            non_native = raw_req
        elif unsup_st and not raw_req:
            non_native = unsup_st
        if non_native:
            info["native_supported"] = False
            info["requested_style"] = non_native
            info["warning"] = (
                f"requested style '{non_native}' is not a built-in formatter; used {target} as base — "
                f"apply targeted post-processing on /app/output/ deliverables for exact '{non_native}' rules"
            )
        return info

    def _write_library_index_txt(self):
        """Write a compact 1-line-per-entry library index into work/library_index.txt sorted by original input#."""
        lines = [
            "# Use 'key' in plan.json. Match task.md reference numbers ONLY against 'input#' (original /input/ order), NEVER 'output#' (post-renumbering).",
            "key | input# | output# | status | first_author | year | title",
        ]
        items = sorted(
            self.result.get("library_index") or [],
            key=lambda x: (
                0 if str(x.get("old_number") or "").isdigit() else 1,
                int(x["old_number"]) if str(x.get("old_number") or "").isdigit() else 999999,
                str(x.get("key") or ""),
            ),
        )
        for it in items:
            if it.get("merged_into"):
                st = f"merged->{it['merged_into']}"
            elif it.get("removed"):
                st = "removed"
            elif it.get("cited") or it.get("listed"):
                st = "listed"
            else:
                st = "uncited"
            lines.append(f"{it.get('key','')} | {it.get('old_number') or '-'} | {it.get('new_number') or '-'} | "
                         f"{st} | {it.get('first_author','')} | {it.get('year','')} | {(it.get('title') or '')[:55]}")
        write_text(os.path.join(self.work, "library_index.txt"), "\n".join(lines) + "\n")

    OWN_OUTPUTS = re.compile(r"^(?:result\.json|report\.md|报告\.md|交付说明\.md|manuscript\.diff|.*\.preview\.(?:html|pdf)|.*\.preview-page-\d+\.png|.*\.revised\.[\w]+|references\.(?:bib|ris|json|all\.bib)|"
                             r"reference_list\.txt|citation_map\.json|claim_check\.(?:json|md)|audit_(?:before|after)\.json|"
                             r"change_log\.json|dedupe_report\.json|verification\.json|missing_fields\.json|provenance\.json)$")

    def clean_output(self):
        """Remove this tool's own artifacts from an earlier run; keep other manuscripts' revised outputs only when --keep-existing-outputs is set."""
        keep_other_revised = self.keep_existing_outputs
        cur_stem = ""
        if self.override.get("manuscript"):
            cur_stem = os.path.splitext(os.path.basename(self.override["manuscript"][0]))[0]
        left = []
        for name in os.listdir(self.out):
            p = os.path.join(self.out, name)
            if os.path.isfile(p) and self.OWN_OUTPUTS.match(name):
                if keep_other_revised and (".revised." in name or name.endswith((".preview.html", ".preview.pdf")) or ".preview-page-" in name):
                    if not cur_stem or not name.startswith(cur_stem + ".revised."):
                        left.append(name)
                        continue
                try:
                    os.remove(p)
                except OSError:
                    pass
            elif not name.endswith(".tmp"):
                left.append(name)
        self.leftovers = left

    def apply_overrides(self):
        """Fields the agent wrote to /app/work/result_overrides.json win over generated values on every run."""
        p = os.path.join(self.work, "result_overrides.json")
        if not os.path.exists(p):
            return []
        try:
            ov = json.loads(read_text(p))
        except ValueError:
            self.problems.append({"type": "plan_error", "detail": "work/result_overrides.json is not valid JSON; ignored"})
            return []
        if not isinstance(ov, dict):
            return []
        for k, v in ov.items():
            if k in ("case_id", "final", "updated_at", "runtime_seconds", "stages"):
                continue
            self.result[k] = v
        return sorted(ov)

    # ------------------------------------------------------------ library-only cases
    def run_library_only(self, library, plan, style, style_reason, offline, found=None):
        """No manuscript: merge/dedupe libraries, apply plan removals, format a list, verify, write everything."""
        style = style or "gbt7714-numeric"
        if not style_reason:
            style_reason = "default (no style named in the case)"
        for i, e in enumerate(library, 1):
            e["eid"] = f"E{i:03d}"
        model.ensure_keys(library)
        self._orig_numbers = {e.get("key"): str(e.get("citation_number") or "") for e in library}
        self._all_entries = [model.copy_entry(e) for e in library]
        corpus = ops.Corpus(library, "library")
        dres = self.do_dedupe(corpus, [], plan)
        log = []
        for unsupported_op in ("insert", "replace", "set_citation", "replace_text", "move_section", "delete_section", "merge_section"):
            if plan.get(unsupported_op):
                log.append({"op": unsupported_op, "status": "failed",
                            "detail": f"'{unsupported_op}' requires a manuscript (library-only run)"})
        for op in plan.get("remove", []):
            ref = op.get("ref") if isinstance(op, dict) else op
            e = ops._resolve_ref(ref, corpus)
            if e is None:
                sugg = ops._suggest_keys(ref, corpus)
                log.append({"op": "remove", "status": "no_match", "ref": str(ref),
                            "detail": f"reference not found: {ref}; closest keys: {sugg}"})
            else:
                corpus.entries = [x for x in corpus.entries if x["eid"] != e["eid"]]
                corpus.by_eid.pop(e["eid"], None)
                log.append({"op": "remove", "status": "done", "key": e.get("key"),
                            "reason": op.get("reason", "") if isinstance(op, dict) else ""})
        log = self.plan_log + log
        self._removed_keys = {x.get("key") for x in log if x.get("op") == "remove" and x.get("status") == "done" and x.get("key")}
        if log:
            self.change_log.extend({"stage": "plan", **x} for x in log)
            self.result["plan_operations"] = {"done": sum(x["status"] == "done" for x in log),
                                              "failed": [x for x in log if x["status"] in ("failed", "no_match")]}
            for x in log:
                if x["status"] in ("failed", "no_match"):
                    self.problems.append({"type": "plan_op_failed", "op": x.get("op"),
                                          "detail": x.get("detail") or x["status"],
                                          "anchor": x.get("anchor", ""), "refs": x.get("refs") or x.get("ref", "")})
        entries = corpus.entries
        for i, e in enumerate(entries, 1):
            e["citation_number"] = str(i)
        st = styles.resolve_style(style)
        if st in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear"):
            styles.assign_year_suffixes(entries)
            entries.sort(key=styles.apa_sort_key)
            label = ""
        elif st == "nature":
            label = "{n}. "
        elif st == "acs":
            label = "({n}) "
        else:
            label = "[{n}] "
        lines, _ = ops.render_reference_lines(entries, style, "numeric" if label else "authoryear", label, False)
        clean = [self._clean_entry(e) for e in entries]
        write_text(os.path.join(self.out, "reference_list.txt"), "\n".join(lines) + "\n")
        write_text(os.path.join(self.out, "references.bib"), styles.to_bibtex(clean))
        write_text(os.path.join(self.out, "references.ris"), styles.to_ris(clean))
        write_text(os.path.join(self.out, "references.json"), styles.to_csl_json(clean))
        self.art("reference_list", "reference_list.txt", f"formatted reference list ({st})", True)
        self.art("library_bib", "references.bib", "merged, deduplicated library (BibTeX)", True)
        self.art("library_ris", "references.ris", "merged, deduplicated library (RIS)", True)
        self.art("library_json", "references.json", "merged, deduplicated library (CSL-JSON)", True)
        miss = []
        for e in entries:
            mf = model.missing_fields(e)
            if mf["required"] or mf["recommended"]:
                miss.append({"key": e.get("key"), "entry": model.summary(e), "missing_required": mf["required"],
                             "missing_recommended": mf["recommended"]})
                if mf["required"]:
                    self.problems.append({"type": "missing_material", "detail": f"{e.get('key')}: required fields missing: "
                                          f"{', '.join(mf['required'])} (left out, not invented)"})
        write_json(os.path.join(self.out, "missing_fields.json"), miss)
        self.art("missing_fields", "missing_fields.json", "fields each entry lacks for the target style (not invented)")
        self.result["citation_system"] = {"detected": "none (library only)", "used": "list order", "counts": {}}
        self.result["style"] = self._build_style_info(style, style_reason, found, plan)
        self.result["numbering"] = {"entries_listed": len(entries), "renumbered_entries": 0, "marker_changes": 0}
        verify_asked = (self.verify_online
                        or ("verify" in ((found or {}).get("options", {}).get("actions", []) if found else []))
                        or bool(getattr(self, "_verify_asked", False)))
        do_online = verify_asked and (not offline) and verify.network_available()
        vres = self.stage("verify_sources", lambda: verify.verify_entries(
            entries, online=do_online, budget_s=self.verify_budget,
            cache_path=os.path.join(self.work, "verification_cache.json")))
        if vres is not None:
            write_json(os.path.join(self.out, "verification.json"), vres)
            self.art("verification", "verification.json", "per-entry DOI/Crossref verification with field differences")
        if found and found.get("sources"):
            self.stage("load_sources", lambda: self.load_sources(found["sources"], corpus))
        self.result["library_index"] = self.library_index(self._all_entries, entries)
        self._write_library_index_txt()
        self.finish("library-only", {"entries": entries, "mapping": [], "changes": []}, found, style, style_reason,
                    dres=dres, vres=vres)

    @staticmethod
    def _clean_entry(e):
        x = model.copy_entry(e)
        for k in ("eid", "printed", "metadata_diff", "uncited_library_record", "raw_fields", "abstract_from_record"):
            x.pop(k, None)
        return x

    def library_index(self, corpus_all, listed, mapping=None):
        """Compact list of every record the agent can cite: key, old/new number, first author, year, title, DOI, cited."""
        num = {e.get("key"): str(e.get("citation_number") or "") for e in listed}
        old_map = dict(getattr(self, "_orig_numbers", None) or {})
        for m in (mapping or []):
            if m.get("key") and m.get("old") not in (None, ""):
                old_map[m["key"]] = str(m["old"])
        removed_keys = getattr(self, "_removed_keys", None) or set()
        out, seen = [], set()
        for e in list(listed) + list(corpus_all or []):
            k = e.get("key")
            if k in seen:
                continue
            seen.add(k)
            a = (e.get("authors") or [""])[0]
            new_n = num.get(k, "") or ""
            old_n = old_map.get(k, "") or str(e.get("citation_number") or "")
            is_listed = k in num
            out.append({"key": k, "number": new_n, "old_number": old_n, "new_number": new_n,
                        "first_author": a, "year": e.get("year", ""),
                        "title": (e.get("title") or "")[:70], "doi": e.get("doi", ""),
                        "listed": is_listed, "cited": is_listed, "removed": k in removed_keys, "merged_into": ""})
        km = (getattr(self, "_dedupe_keymap", None) or {})
        for row in out:
            if km.get(row["key"]) and km[row["key"]] != row["key"]:
                row["merged_into"] = km[row["key"]]
        return out

    # ------------------------------------------------------------ stages
    def snapshot(self, found):
        snap = os.path.join(self.work, "original")
        os.makedirs(snap, exist_ok=True)
        for f in found["files"]:
            try:
                rel = os.path.relpath(f["path"], self.input_dir)
                if rel.startswith(".."):
                    rel = os.path.basename(f["path"])
                dst = os.path.join(snap, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                if f["size"] < 50_000_000:
                    shutil.copy2(f["path"], dst)
            except OSError:
                pass
        self.result["inputs"]["snapshot_dir"] = snap

    def remap_after_dedupe(self, cites, eid_by_key):
        """Re-detected citations still point at merged-away eids; send them to the kept entry."""
        remap = getattr(self, "_dedupe_remap", {})
        for c in cites:
            new = []
            for x in c.get("eids", []):
                y = remap.get(x, x)
                if y not in new:
                    new.append(y)
            c["eids"] = new

    def do_dedupe(self, corpus, cites, plan):
        res = dd.dedupe(corpus.entries)
        forced = plan.get("merge", [])
        live_by_key = {e.get("key"): e for e in res["entries"]}
        dropped_keys = set()
        merged_pairs = set()
        for pair in forced:
            if not isinstance(pair, dict):
                msg = f"merge item must be an object: {pair!r}"
                self.plan_log.append({"op": "merge", "status": "failed", "detail": msg})
                self.problems.append({"type": "plan_op_failed", "op": "merge", "detail": msg})
                continue
            a0, b0 = ops._resolve_ref(pair.get("keep"), corpus), ops._resolve_ref(pair.get("drop"), corpus)
            a = live_by_key.get(res["key_map"].get(a0.get("key"), a0.get("key"))) if a0 else None
            b = live_by_key.get(res["key_map"].get(b0.get("key"), b0.get("key"))) if b0 else None
            if not (a and b):
                msg = f"merge target not found: keep={pair.get('keep')!r}, drop={pair.get('drop')!r}"
                self.plan_log.append({"op": "merge", "status": "failed", "detail": msg})
                self.problems.append({"type": "plan_op_failed", "op": "merge", "detail": msg})
                continue
            a_key, b_key = a.get("key"), b.get("key")
            if a_key == b_key:
                self.plan_log.append({"op": "merge", "status": "no_change", "detail": f"'{a_key}' already merged"})
                continue
            # guard: a forced merge must look like one work unless explicitly forced with a >=12-char reason
            chk = dd.compare(a, b)
            ya_i = int(a["year"]) if str(a.get("year") or "").isdigit() else 0
            yb_i = int(b["year"]) if str(b.get("year") or "").isdigit() else 0
            bilingual_ok = (tn.has_cjk(a.get("title", "")) != tn.has_cjk(b.get("title", ""))
                            and dd._surname_match(a, b)
                            and (not ya_i or not yb_i or abs(ya_i - yb_i) <= 1))
            explicit_force = bool(pair.get("force")) and len(str(pair.get("reason") or "").strip()) >= 12
            if chk["decision"] == "distinct" and chk.get("score", 0) < 0.5 and not bilingual_ok and not explicit_force:
                msg = (f"merge refused: '{b_key}' does not look like '{a_key}' "
                       f"(title similarity {chk.get('score', 0):.2f}, no shared DOI); add \"force\": true with a >=12-char "
                       f"reason only if you verified from full text/task they are one work")
                self.plan_log.append({"op": "merge", "status": "failed", "detail": msg})
                self.problems.append({"type": "plan_op_failed", "op": "merge", "detail": msg})
                continue
            merge_rule_name = "agent_forced_decision" if explicit_force and chk["decision"] == "distinct" else "agent_decision"
            # merge b's missing fields into a while keeping a as primary
            field_log = []
            for f in model.FIELDS:
                if f in ("key", "citation_number"):
                    continue
                pv, ov = a.get(f), b.get(f)
                if ov and not pv:
                    a[f] = model.copy_entry({"x": ov})["x"]
                    field_log.append({"field": f, "action": "filled", "value": ov if not isinstance(ov, list) else "; ".join(ov),
                                      "from": b_key})
                elif ov and pv and f == "title" and tn.has_cjk(str(ov)) != tn.has_cjk(str(pv)) and not a.get("title_alt"):
                    a["title_alt"] = ov
                    field_log.append({"field": "title_alt", "action": "kept_other_language_title", "value": ov, "from": b_key})
            a_old_num = a.get("citation_number", "")
            nums = sorted({str(x) for x in ([a_old_num, b.get("citation_number")] +
                                            list(a.get("extra", {}).get("merged_numbers") or []) +
                                            list(b.get("extra", {}).get("merged_numbers") or [])) if x},
                          key=lambda x: int(x) if x.isdigit() else 9999)
            if nums:
                a["citation_number"] = nums[0]
                a.setdefault("extra", {})["merged_numbers"] = nums
            mf = list(a.get("extra", {}).get("merged_from") or [a_key])
            for mk in (b.get("extra", {}).get("merged_from") or [b_key]):
                if mk not in mf:
                    mf.append(mk)
            a.setdefault("extra", {})["merged_from"] = mf
            for k, v in list(res["key_map"].items()):
                if v == b_key:
                    res["key_map"][k] = a_key
            res["key_map"][b_key] = a_key
            dropped_keys.add(b_key)
            merged_pairs.add(frozenset((a_key, b_key)))
            res["groups"].append({"kept": a_key, "merged": [b_key], "members": [
                {"key": a_key, "summary": model.summary(a), "doi": a.get("doi", ""), "citation_number": a_old_num,
                 "source": a.get("source", {})},
                {"key": b_key, "summary": model.summary(b), "doi": b.get("doi", ""), "citation_number": b.get("citation_number", ""),
                 "source": b.get("source", {})}],
                "pairs": [{"rule": merge_rule_name, "evidence": [pair.get("reason", "agent decided after review")]}],
                "field_log": field_log, "old_numbers": nums})
            self.plan_log.append({"op": "merge", "status": "done", "kept": a_key, "dropped": b_key,
                                  "detail": pair.get("reason", "agent decided after review")})
        if dropped_keys:
            res["entries"] = [e for e in res["entries"] if e.get("key") not in dropped_keys]
            km_now = res["key_map"]
            res["ambiguous"] = [x for x in res["ambiguous"]
                                if km_now.get(x.get("a"), x.get("a")) != km_now.get(x.get("b"), x.get("b"))]
            res["related"] = [x for x in res["related"]
                              if km_now.get(x.get("a"), x.get("a")) != km_now.get(x.get("b"), x.get("b"))]
            for x in res["ambiguous"] + res["related"]:
                x["a"] = km_now.get(x.get("a"), x.get("a"))
                x["b"] = km_now.get(x.get("b"), x.get("b"))
        km = res["key_map"]
        old_eid = {e.get("key"): e["eid"] for e in corpus.entries}
        new_entries = res["entries"]
        for e in new_entries:
            e["eid"] = old_eid.get(e.get("key"), e.get("eid"))
        new_eid_by_key = {e.get("key"): e["eid"] for e in new_entries}
        remap = {}
        for old_key, new_key in km.items():
            if old_key in old_eid and new_key in new_eid_by_key:
                remap[old_eid[old_key]] = new_eid_by_key[new_key]
        self._dedupe_remap = remap
        self._dedupe_keymap = dict(km)
        for c in cites:
            if c.get("eids"):
                new = []
                for x in c["eids"]:
                    y = remap.get(x, x)
                    if y not in new:
                        new.append(y)
                if new != c["eids"]:
                    c["changed"] = True
                c["eids"] = new
            # Re-resolve author-year ambiguous_candidates that collapse to a single surviving entry after dedupe
            amb = c.get("ambiguous_candidates") or []
            if amb and c.get("unresolved"):
                new_amb, new_unres = [], []
                amb_idx = 0
                resolved_any = False
                for u in c.get("unresolved", []):
                    if "(ambiguous:" in str(u) and amb_idx < len(amb):
                        collapsed = []
                        for x in amb[amb_idx]:
                            y = remap.get(x, x)
                            if y not in collapsed:
                                collapsed.append(y)
                        amb_idx += 1
                        if len(collapsed) == 1:
                            if collapsed[0] not in c["eids"]:
                                c["eids"].append(collapsed[0])
                            resolved_any = True
                            continue
                        if collapsed:
                            new_amb.append(collapsed)
                    new_unres.append(u)
                if resolved_any:
                    c["unresolved"] = new_unres
                    c["ambiguous_candidates"] = new_amb
                    c["changed"] = True
        corpus.entries = new_entries
        corpus.by_eid = {e["eid"]: e for e in new_entries}
        write_json(os.path.join(self.out, "dedupe_report.json"),
                   {"groups": res["groups"], "ambiguous": res["ambiguous"], "related": res["related"],
                    "rules": dd.RULES})
        self.art("dedupe_report", "dedupe_report.json", "merged duplicate groups with rule, evidence and field log; ambiguous pairs")
        for g in res["groups"]:
            self.change_log.append({"stage": "dedupe", "op": "merge", "kept": g["kept"], "merged": g["merged"],
                                    "rules": [p["rule"] for p in g["pairs"]]})
        for a in res["ambiguous"]:
            self.problems.append({"type": "needs_human_check", "detail": f"possible duplicate {a['a']} / {a['b']}: {a['rule']}",
                                  "evidence": a["evidence"]})
        return res

    def write_outputs(self, ms, corpus, rr, system, style, listinfo, keep_orig, found):
        ext = {"md": ".md", "txt": ".txt", "tex": ".tex", "docx": ".docx"}[ms.fmt]
        base = os.path.splitext(os.path.basename(ms.path))[0] or "manuscript"
        out_name = f"{base}.revised{ext}"
        st_res = styles.resolve_style(style)
        label = listinfo.get("list_label") or ("[^{n}]: " if system == "footnote" else "[{n}] " if system == "numeric" else "")
        if not listinfo.get("embedded_list"):
            if st_res == "nature":
                label = "{n}. "
            elif st_res == "acs":
                label = "({n}) "
            elif st_res in ("apa7", "gbt7714-authoryear", "gbt7714-2025-authoryear"):
                label = ""
            elif system == "latex":
                label = "[{n}] "
        elif st_res == "nature" and system == "numeric" and not keep_orig and ms.fmt != "tex":
            label = "{n}. "
        elif system not in ("numeric", "footnote") and "{n}" in label:
            label = ""
        lines, notes = ops.render_reference_lines(rr["entries"], style, system, label, keep_orig)
        for n in notes:
            self.problems.append({"type": "needs_human_check", "detail": f"{n['key']}: {n['note']}"})
        edits = rr["edits"]
        if ms.fmt == "docx":
            from . import docx_io
            rng = ms.ref_range
            heading = "" if rng else ("参考文献" if any(tn.has_cjk(b.text) for b in ms.blocks[:30]) else "References")
            docx_io.save_docx(ms, os.path.join(self.out, out_name), edits, ref_texts=lines, ref_block_range=rng,
                              append_heading=heading)
            text_preview = "\n\n".join(b.text for b in M.load(os.path.join(self.out, out_name)).blocks)
            write_text(os.path.join(self.out, f"{base}.revised.txt"), text_preview)
            self.art("manuscript_text", f"{base}.revised.txt", "plain-text view of the revised DOCX for review")
        else:
            for bi, ed in edits.items():
                ms.blocks[bi].text = M.apply_edits(ms.blocks[bi].text, ed)
            if ms.fmt == "tex" and not (ms.ref_range and listinfo["embedded_list"]):
                pass
            elif ms.ref_range and ms.fmt == "tex":
                lo, hi = ms.ref_range
                tail_sep = ms.blocks[hi].sep
                if hi + 1 < len(ms.blocks):
                    tail_sep = tail_sep if "\n\n" in (tail_sep or "") else "\n\n"
                else:
                    tail_sep = tail_sep or "\n"
                bib_lines = []
                for e, line in zip(rr["entries"], lines):
                    bib_lines.append(line if line.startswith("\\bibitem") else f"\\bibitem{{{e.get('key')}}} {line}")
                width = max(2, len(str(len(bib_lines))))
                block_text = f"\\begin{{thebibliography}}{{{'9' * width}}}\n" + "\n\n".join(bib_lines) + "\n\\end{thebibliography}"
                full = "\n\n".join(b.text for b in ms.blocks[lo:hi + 1])
                pre = full[:full.find("\\begin{thebibliography}")] if "\\begin{thebibliography}" in full else ""
                post = full[full.find("\\end{thebibliography}") + len("\\end{thebibliography}"):] if "\\end{thebibliography}" in full else ""
                ms.blocks[lo].text = pre + block_text + post
                for b in ms.blocks[lo + 1:hi + 1]:
                    b.text, b.sep = "", ""
                ms.blocks[lo].sep = tail_sep
            elif ms.ref_range:
                lo, hi = ms.ref_range
                ref_blocks = [b for b in ms.blocks[lo:hi + 1] if b.kind == "reference"]
                if ref_blocks:
                    sep = "\n" if all(b.sep == "\n" for b in ref_blocks[:-1]) else "\n\n"
                    trail = ref_blocks[-1].text[len(ref_blocks[-1].text.rstrip("\n")):]
                    tail_sep = ref_blocks[-1].sep
                    if hi + 1 < len(ms.blocks):
                        tail_sep = tail_sep if "\n\n" in (tail_sep or "") else "\n\n"
                    else:
                        tail_sep = tail_sep or "\n"
                    ref_blocks[0].text = sep.join(lines) + trail
                    for b in ref_blocks[1:]:
                        b.text = ""
                        b.sep = ""
                    ref_blocks[0].sep = tail_sep
                else:
                    ms.blocks[lo].sep = "\n\n"
                    ms.blocks[lo].text += "\n\n" + "\n".join(lines)
            elif getattr(ms, "footnote_def_blocks", None):
                fn_idxs = [i for i in ms.footnote_def_blocks if 0 <= i < len(ms.blocks)]
                if fn_idxs:
                    sep = "\n" if all(ms.blocks[i].sep == "\n" for i in fn_idxs[:-1]) else "\n\n"
                    tail_sep = ms.blocks[fn_idxs[-1]].sep
                    if fn_idxs[-1] + 1 < len(ms.blocks):
                        tail_sep = tail_sep if "\n\n" in (tail_sep or "") else "\n\n"
                    else:
                        tail_sep = tail_sep or "\n"
                    ms.blocks[fn_idxs[0]].text = sep.join(lines)
                    ms.blocks[fn_idxs[0]].sep = tail_sep
                    for i in fn_idxs[1:]:
                        ms.blocks[i].text = ""
                        ms.blocks[i].sep = ""
            elif system == "footnote" and lines:
                last = ms.blocks[-1]
                last.sep = "\n\n" if not last.sep.endswith("\n\n") else last.sep
                ms.blocks.append(M.Block(len(ms.blocks), "\n".join(lines), "\n", kind="footnote"))
            elif system in ("numeric", "authoryear") and lines:
                head = "参考文献" if any(tn.has_cjk(b.text) for b in ms.blocks[:30]) else "References"
                prefix = "## " if ms.fmt == "md" else ""
                last = ms.blocks[-1]
                last.sep = "\n\n" if not last.sep.endswith("\n\n") else last.sep
                ms.blocks.append(M.Block(len(ms.blocks), f"{prefix}{head}\n\n" + "\n".join(lines), "\n", kind="reference"))
            write_text(os.path.join(self.out, out_name), ms.text())
        self.art("manuscript", out_name, "revised editable manuscript", editable=True)
        lib_entries = []
        for e in rr["entries"]:
            x = model.copy_entry(e)
            for k in ("eid", "printed", "metadata_diff", "uncited_library_record", "raw_fields", "abstract_from_record"):
                x.pop(k, None)
            lib_entries.append(x)
        write_text(os.path.join(self.out, "references.bib"), styles.to_bibtex(lib_entries))
        write_text(os.path.join(self.out, "references.ris"), styles.to_ris(lib_entries))
        write_text(os.path.join(self.out, "references.json"), styles.to_csl_json(lib_entries))
        write_text(os.path.join(self.out, "reference_list.txt"), "\n".join(lines) + "\n")
        self.art("library_bib", "references.bib", "synchronized library, BibTeX (citation_number field = list number)", True)
        listed_keys = {e.get("key") for e in lib_entries}
        merged_away = set((getattr(self, "_dedupe_keymap", None) or {}).keys()) - set((getattr(self, "_dedupe_keymap", None) or {}).values())
        removed_keys = getattr(self, "_removed_keys", None) or set()
        extra = [self._clean_entry(e) for e in (getattr(self, "_all_entries", None) or [])
                 if e.get("key") not in listed_keys and e.get("key") not in merged_away and e.get("key") not in removed_keys]
        for e in extra:
            e["citation_number"] = ""
            e.setdefault("extra", {})["note_citekit"] = "not cited in the revised manuscript"
        if extra or removed_keys:
            write_text(os.path.join(self.out, "references.all.bib"), styles.to_bibtex(lib_entries + extra))
            rem_note = f", {len(removed_keys)} removed by plan excluded" if removed_keys else ""
            self.art("library_all", "references.all.bib",
                     f"full library: the {len(lib_entries)} listed entries plus {len(extra)} uncited records{rem_note}", True)
        self.art("library_ris", "references.ris", "synchronized library, RIS", True)
        self.art("library_json", "references.json", "synchronized library, CSL-JSON", True)
        self.art("reference_list", "reference_list.txt", f"formatted reference list ({styles.resolve_style(style)})", True)
        miss = []
        for e in rr["entries"]:
            mf = model.missing_fields(e)
            if mf["required"] or mf["recommended"]:
                miss.append({"key": e.get("key"), "entry": model.summary(e), "missing_required": mf["required"],
                             "missing_recommended": mf["recommended"]})
        write_json(os.path.join(self.out, "missing_fields.json"), miss)
        self.art("missing_fields", "missing_fields.json", "fields each listed entry lacks for the target style (not invented)")
        write_json(os.path.join(self.out, "citation_map.json"),
                   {"system": system, "number_mapping": rr["mapping"], "marker_changes": rr["changes"],
                    "layout": rr["layout"], "list_matches": listinfo.get("list_matches", [])})
        self.art("citation_map", "citation_map.json", "old -> new numbers, every marker change with its sentence, list-to-library matches")
        for ch in rr["changes"]:
            self.change_log.append({"stage": "renumber", **ch})
        renum = [m for m in rr["mapping"] if str(m["old"]) != str(m["new"]) and m["new"] != ""]
        if renum and not rr["changes"]:
            # Pure list reordering (e.g. LaTeX \bibitem order changed while \cite{key} stayed identical)
            for m in renum:
                self.change_log.append({"stage": "renumber_list", "key": m["key"], "before": str(m["old"]),
                                        "after": str(m["new"]), "action": "list_reordered"})
        self.result["numbering"] = {"entries_listed": len(rr["entries"]), "renumbered_entries": len(renum),
                                    "marker_changes": len(rr["changes"]),
                                    "dropped_uncited_library_records": len(rr.get("dropped", []))}
        try:
            self.preview(os.path.join(self.out, out_name))
        except Exception as exc:
            self.result["preview"] = {"status": "render_failed", "detail": str(exc)}

    def _render_pdf_pngs(self, pdf_path: str, max_pages: int = 6) -> list:
        """Render up to max_pages of a PDF preview to PNG via pdftoppm for visual/multimodal inspection."""
        pdf_path = os.path.abspath(pdf_path)
        pdftoppm = shutil.which("pdftoppm")
        if not pdftoppm or not os.path.isfile(pdf_path):
            return []
        stem = os.path.splitext(os.path.basename(pdf_path))[0]
        if stem.endswith(".preview"):
            stem = stem[:-len(".preview")]
        prefix = os.path.join(self.out, stem + ".preview-page")
        try:
            subprocess.run([pdftoppm, "-png", "-r", "150", "-f", "1", "-l", str(max_pages), pdf_path, prefix],
                           capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired):
            return []
        pngs = sorted(
            os.path.join(self.out, f) for f in os.listdir(self.out)
            if f.startswith(stem + ".preview-page-") and f.endswith(".png")
        )
        if pngs:
            self.art("preview_png", os.path.basename(pngs[0]), f"rendered PNG preview page(s) ({len(pngs)} page(s))")
        return pngs

    def _preview_tex(self, path: str):
        """Best-effort LaTeX PDF+PNG preview when a standalone .tex document and compiler are present."""
        import tempfile
        try:
            txt = read_text(path)
        except OSError:
            txt = ""
        if "\\documentclass" not in txt:
            self.result["preview"] = {"status": "not_needed", "detail": "LaTeX snippet without \\documentclass"}
            return
        use_xe = bool(re.search(r"xeCJK|ctex|fontspec|[\u4e00-\u9fff]", txt))
        compiler = (shutil.which("xelatex") if use_xe else None) or shutil.which("pdflatex") or shutil.which("xelatex")
        if not compiler:
            self.result["preview"] = {"status": "not_needed", "detail": "LaTeX source revised; no TeX compiler installed"}
            return
        try:
            with tempfile.TemporaryDirectory() as scratch:
                scratch_abs = os.path.abspath(scratch)
                tex_dst = os.path.join(scratch_abs, "doc.tex")
                shutil.copy2(path, tex_dst)
                out_bib = os.path.join(self.out, "references.bib")
                txt_no_comments = re.sub(r"(?<!\\)%[^\n]*", "", txt)
                if os.path.isfile(out_bib):
                    shutil.copy2(out_bib, os.path.join(scratch_abs, "references.bib"))
                    for m in re.finditer(r"\\(?:bibliography|addbibresource)\{([^}]+)\}", txt_no_comments):
                        for bname in m.group(1).split(","):
                            bn = bname.strip()
                            if not bn or os.path.isabs(bn) or ".." in bn.replace("\\", "/").split("/"):
                                continue
                            rel_bib = bn if bn.endswith(".bib") else bn + ".bib"
                            dst_bib = os.path.abspath(os.path.join(scratch_abs, rel_bib))
                            if not dst_bib.startswith(scratch_abs + os.sep):
                                continue
                            os.makedirs(os.path.dirname(dst_bib), exist_ok=True)
                            shutil.copy2(out_bib, dst_bib)
                cmd = [compiler, "-interaction=nonstopmode", "-halt-on-error", "doc.tex"]
                subprocess.run(cmd, cwd=scratch_abs, capture_output=True, timeout=30)
                if "\\bibliography{" in txt_no_comments and shutil.which("bibtex"):
                    subprocess.run([shutil.which("bibtex"), "doc"], cwd=scratch_abs, capture_output=True, timeout=20)
                    subprocess.run(cmd, cwd=scratch_abs, capture_output=True, timeout=30)
                    subprocess.run(cmd, cwd=scratch_abs, capture_output=True, timeout=30)
                compiled_pdf = os.path.join(scratch_abs, "doc.pdf")
                if os.path.isfile(compiled_pdf) and os.path.getsize(compiled_pdf) > 500:
                    dst_pdf = os.path.join(self.out, os.path.splitext(os.path.basename(path))[0] + ".preview.pdf")
                    shutil.copy2(compiled_pdf, dst_pdf)
                    self.art("preview_pdf", os.path.basename(dst_pdf), "compiled PDF preview of revised LaTeX manuscript")
                    pngs = self._render_pdf_pngs(dst_pdf, max_pages=4)
                    self.result["preview"] = {"status": "rendered", "path": dst_pdf, **({"pngs": pngs} if pngs else {})}
                    return
        except (OSError, subprocess.TimeoutExpired, Exception):
            pass
        self.result["preview"] = {"status": "not_needed", "detail": "LaTeX source revised; optional preview compile skipped/incomplete"}

    def preview(self, path):
        if path.lower().endswith((".tex", ".ltx")):
            self._preview_tex(path)
            return
        if not path.lower().endswith(".docx"):
            self.result["preview"] = {"status": "not_needed", "detail": "text manuscript; no rendering required"}
            return
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            import glob as _g
            for pat in ("/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice", "/opt/libreoffice*/program/soffice",
                        "/usr/local/bin/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice",
                        "C:/Program Files/LibreOffice/program/soffice.exe"):
                hit = sorted(_g.glob(pat))
                if hit:
                    soffice = hit[-1]
                    break
        html = self.html_preview(path)
        if not soffice:
            # Fallback to headless Chromium/Chrome/Edge print-to-pdf when available
            browser = (
                shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
                or shutil.which("chrome") or shutil.which("msedge")
            )
            if not browser:
                for bpath in (
                    "C:/Program Files/Google/Chrome/Application/chrome.exe",
                    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
                    "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
                ):
                    if os.path.isfile(bpath):
                        browser = bpath
                        break
            if browser and html and os.path.isfile(html):
                try:
                    import pathlib, tempfile
                    pdf = os.path.splitext(path)[0] + ".pdf"
                    html_uri = pathlib.Path(html).resolve().as_uri()
                    with tempfile.TemporaryDirectory() as br_prof:
                        subprocess.run(
                            [browser, "--headless", "--disable-gpu", "--no-sandbox",
                             "--disable-dev-shm-usage", "--no-pdf-header-footer",
                             f"--user-data-dir={br_prof}",
                             f"--print-to-pdf={os.path.abspath(pdf)}", html_uri],
                            capture_output=True, timeout=45,
                        )
                    if os.path.isfile(pdf) and os.path.getsize(pdf) > 500:
                        self.art("preview_pdf", os.path.basename(pdf), "rendered PDF preview of the revised DOCX (browser print)")
                        pngs = self._render_pdf_pngs(pdf, max_pages=6)
                        self.result["preview"] = {"status": "rendered", "renderer": os.path.basename(browser),
                                                  "path": pdf, "html": html, **({"pngs": pngs} if pngs else {})}
                        return
                except (OSError, subprocess.TimeoutExpired, Exception):
                    pass
            self.result["preview"] = {"status": "html_only", "detail": "no office renderer (soffice) found in this environment",
                                      "html": html}
            self.problems.append({"type": "preview_missing", "detail": "DOCX preview PDF not produced: no soffice"})
            return
        try:
            import pathlib, tempfile
            with tempfile.TemporaryDirectory() as lo_prof:
                prof_uri = pathlib.Path(lo_prof).resolve().as_uri()
                lo_env = dict(os.environ)
                lo_env.setdefault("HOME", os.path.abspath(self.work))
                r = subprocess.run(
                    [soffice, f"-env:UserInstallation={prof_uri}", "--headless", "--convert-to", "pdf", "--outdir", self.out, path],
                    capture_output=True, timeout=120, env=lo_env,
                )
            pdf = os.path.splitext(path)[0] + ".pdf"
            if os.path.exists(pdf):
                self.art("preview_pdf", os.path.basename(pdf), "rendered PDF preview of the revised DOCX")
                pngs = self._render_pdf_pngs(pdf, max_pages=6)
                self.result["preview"] = {"status": "rendered", "path": pdf, "html": html, **({"pngs": pngs} if pngs else {})}
            else:
                self.result["preview"] = {"status": "render_failed", "html": html, "detail": M.decode(r.stderr)[-300:]}
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.result["preview"] = {"status": "render_failed", "html": html, "detail": str(exc)}

    def html_preview(self, path):
        """Render the revised DOCX to HTML, keeping superscript runs, headings, tables and footnotes, for inspection."""
        import html as _h
        from . import docx_io
        try:
            ms = docx_io.load_docx(path)
        except ValueError:
            return ""

        def render_block(b):
            t, sup = b.text, b.meta.get("sup_runs", [])
            out, pos = [], 0
            for s0, e0 in sup:
                out.append(_h.escape(t[pos:s0]))
                out.append("<sup>" + _h.escape(t[s0:e0]) + "</sup>")
                pos = e0
            out.append(_h.escape(t[pos:]))
            return "".join(out)

        parts = ['<!doctype html><html><head><meta charset="utf-8"><title>preview</title>',
                 '<style>body{font-family:"SimSun","Songti SC",serif;max-width:48em;margin:2em auto;line-height:1.7;color:#111}'
                 'p.caption{font-size:.9em;text-align:center;color:#333}h2{font-size:1.25em}h3{font-size:1.08em}'
                 'table{border-collapse:collapse;width:100%;margin:1em 0;font-size:.92em}'
                 'th,td{border:1px solid #999;padding:4px 8px;text-align:left}'
                 'aside.footnotes{margin-top:2em;padding-top:.8em;border-top:1px solid #bbb;font-size:.88em;color:#333}</style></head><body>']
        para_to_block = {ms.docx.paragraphs[b.index]: b for b in ms.blocks if b.meta.get("part") == ms.docx.xml_name}
        body = ms.docx.tree.getroot().find(docx_io.q("body"))

        def emit_el(el):
            if el.tag == docx_io.q("sdt"):
                sdt_c = el.find(docx_io.q("sdtContent"))
                if sdt_c is not None:
                    for ch in list(sdt_c):
                        emit_el(ch)
                return
            if el.tag == docx_io.q("tbl"):
                rows_html = []
                for tr in el.findall(docx_io.q("tr")):
                    cells = []
                    for tc in tr.findall(docx_io.q("tc")):
                        cell_parts = [render_block(para_to_block[p]) for p in tc.findall(docx_io.q("p")) if p in para_to_block]
                        cells.append("<td>" + "<br>".join(cell_parts) + "</td>")
                    if cells:
                        rows_html.append("<tr>" + "".join(cells) + "</tr>")
                if rows_html:
                    parts.append("<table>" + "".join(rows_html) + "</table>")
            elif el in para_to_block:
                b = para_to_block[el]
                txt = render_block(b)
                if b.kind in ("heading", "ref_heading"):
                    tag = "h3" if (b.level and b.level >= 2) else "h2"
                    parts.append(f"<{tag}>{txt}</{tag}>")
                elif b.kind == "caption":
                    parts.append(f'<p class="caption">{txt}</p>')
                elif txt.strip():
                    parts.append(f"<p>{txt}</p>")

        for el in list(body):
            emit_el(el)
        tb_blocks = [b for b in ms.blocks if b.meta.get("textbox") and b.text.strip()]
        if tb_blocks:
            parts.append('<aside class="footnotes"><h3>Textboxes</h3>')
            for b in tb_blocks:
                parts.append(f"<p>{render_block(b)}</p>")
            parts.append("</aside>")
        fn_blocks = [b for b in ms.blocks if b.meta.get("part") in ("word/footnotes.xml", "word/endnotes.xml")]
        if fn_blocks:
            parts.append('<aside class="footnotes">')
            for b in fn_blocks:
                fid = _h.escape(str(b.meta.get("footnote_id", "")))
                parts.append(f'<p><sup>{fid}</sup> {render_block(b)}</p>')
            parts.append('</aside>')
        parts.append('</body></html>')
        name = os.path.splitext(os.path.basename(path))[0] + ".preview.html"
        write_text(os.path.join(self.out, name), "\n".join(parts) + "\n")
        self.art("preview_html", name, "HTML preview of the revised DOCX (superscripts, tables and footnotes kept)")
        return self.artifacts["preview_html"]["path"]

    def reload_output(self, ms):
        p = self.artifacts["manuscript"]["path"]
        return M.load(p)

    def load_sources(self, paths, corpus):
        out = {}
        texts = []
        _ref_split_re = re.compile(r"(?im)^\s*(?:#+\s*)?(?:\d+\.?\s*)?(?:references|bibliography|参考文献)\s*$")
        for p in paths:
            if p.lower().endswith(".pdf"):
                t, origin = pdf_text(p)
                if not t:
                    self.problems.append({"type": "source_unreadable", "file": p, "detail": origin})
                    continue
            elif p.lower().endswith(".docx"):
                from . import docx_io
                try:
                    t, origin = docx_io.docx_text(p), "docx"
                except (ValueError, OSError) as exc:
                    self.problems.append({"type": "source_unreadable", "file": p, "detail": str(exc)})
                    continue
            else:
                try:
                    t, origin = read_text(p), "text"
                except OSError as exc:
                    self.problems.append({"type": "source_unreadable", "file": p, "detail": str(exc)})
                    continue
            # Strip trailing References section before indexing front-matter titles/DOIs to prevent cross-paper contamination
            front_raw = _ref_split_re.split(t[:20000], maxsplit=1)[0]
            front_joined = re.sub(r"-\s*\n\s*", "", front_raw[:15000])
            head_norm = tn.norm_title(front_joined)
            doi_blob = re.sub(r"\s+", "", front_raw[:15000].lower())
            stem_raw = os.path.splitext(os.path.basename(p))[0].lower()
            base = tn.norm_title(os.path.basename(p))
            raw_lines = [ln.strip() for ln in front_joined.splitlines() if ln.strip()][:120]
            cands = list(raw_lines)
            cands += [f"{raw_lines[i]} {raw_lines[i + 1]}" for i in range(max(0, len(raw_lines) - 1))]
            cands += [f"{raw_lines[i]} {raw_lines[i + 1]} {raw_lines[i + 2]}" for i in range(min(30, max(0, len(raw_lines) - 2)))]
            texts.append((p, t, origin, front_joined, head_norm, doi_blob, base, stem_raw, cands))
        for e in corpus.entries:
            raw_title = e.get("title", "")
            title = tn.norm_title(raw_title)
            doi_clean = re.sub(r"\s+", "", (e.get("doi") or "").lower())
            key_l = (e.get("key") or "").lower()
            non_generic_key = bool(len(key_l) >= 5 and not re.fullmatch(r"ref\d+", key_l))
            raw_fam = tn.parse_name((e.get("authors") or [""])[0])["family"] if e.get("authors") else ""
            first_sur = tn.norm_title(raw_fam)
            year_s = str(e.get("year") or "")
            # Pass 1: score all candidates by earliest front-matter title/DOI hit or stem-bounded BibTeX key
            p1_best = None  # (priority, pos, p, t)
            for p, t, origin, front_joined, head_norm, doi_blob, base, stem_raw, cands in texts:
                if title and len(title) >= 8:
                    pos = head_norm.find(title[:40])
                    if pos >= 0:
                        cand_rank = (0, pos, p, t)
                        if p1_best is None or cand_rank[:2] < p1_best[:2]:
                            p1_best = cand_rank
                if doi_clean and len(doi_clean) >= 8:
                    dpos = doi_blob.find(doi_clean)
                    if dpos >= 0:
                        cand_rank = (1, dpos, p, t)
                        if p1_best is None or cand_rank[:2] < p1_best[:2]:
                            p1_best = cand_rank
                if non_generic_key and re.search(rf"(?:^|[^a-z0-9]){re.escape(key_l)}(?:$|[^a-z0-9])", stem_raw):
                    cand_rank = (2, 0, p, t)
                    if p1_best is None or cand_rank[:2] < p1_best[:2]:
                        p1_best = cand_rank
            if p1_best is not None:
                out[e["eid"]] = {"text": p1_best[3][:200000], "origin": "fulltext", "file": p1_best[2]}
            # Pass 2: fuzzy title matching across hyphen-rejoined PDF header lines (handles cover pages/OCR/ligatures/CJK)
            min_tlen = 6 if tn.has_cjk(raw_title) else 12
            if e["eid"] not in out and title and len(title) >= min_tlen:
                best = (0.0, None)
                tlen = len(title)
                for p, t, origin, front_joined, head_norm, doi_blob, base, stem_raw, cands in texts:
                    if first_sur and year_s:
                        if tn.has_cjk(raw_fam):
                            sur_ok = first_sur in head_norm or first_sur in base
                        else:
                            sur_ok = bool(
                                re.search(rf"\b{re.escape(raw_fam.strip())}\b", front_joined[:12000], re.I)
                                or re.search(rf"(?:^|[^a-z0-9]){re.escape(first_sur)}(?:$|[^a-z0-9])", stem_raw)
                            )
                        author_year_ok = sur_ok and (year_s in head_norm or year_s in base)
                    else:
                        author_year_ok = False
                    thresh = 0.68 if author_year_ok else 0.78
                    for cand in cands:
                        nc = tn.norm_title(cand)
                        if len(nc) < (6 if tn.has_cjk(cand) else 10):
                            continue
                        if not (0.45 * tlen <= len(nc) <= 2.2 * tlen):
                            continue
                        sim = tn.title_similarity(raw_title, cand)
                        if sim >= thresh and sim > best[0]:
                            best = (sim, (p, t))
                if best[1] is not None:
                    out[e["eid"]] = {"text": best[1][1][:200000], "origin": "fulltext", "file": best[1][0]}
            # Pass 3: multi-abstract / compiled notes source chunks
            if e["eid"] not in out and title and len(title) >= 8:
                for p, t, origin, front_joined, head_norm, doi_blob, base, stem_raw, cands in texts:
                    if len(t) > 200000:
                        continue
                    for chunk in re.split(r"\n\s*\n", t):
                        ch_head = tn.norm_title(chunk[:400])
                        if title[:30] in ch_head or tn.title_similarity(raw_title, chunk[:260]) >= 0.78:
                            out[e["eid"]] = {"text": chunk[:6000], "origin": "abstract_in_sources", "file": p}
                            break
                    if e["eid"] in out:
                        break
        self.result["sources_matched"] = {e_id: v["file"] for e_id, v in out.items()}
        matched_files = {v["file"] for v in out.values()}
        self.result["unmatched_sources"] = [p for p in paths if p not in matched_files]
        # Save extracted full texts (incl. OCR output) into /app/work/extracted_sources/ so agents never re-run pdftotext/tesseract
        if out or texts:
            ext_dir = os.path.join(self.work, "extracted_sources")
            os.makedirs(ext_dir, exist_ok=True)
            for eid, v in out.items():
                e = corpus.by_eid.get(eid) or {}
                safe_k = re.sub(r"[^A-Za-z0-9._-]+", "_", str(e.get("key") or eid)).strip("_") or eid
                ep = os.path.join(ext_dir, safe_k + ".txt")
                write_text(ep, f"# key: {e.get('key', eid)} | source: {v.get('file', '')} | origin: {v.get('origin', '')}\n\n" + (v.get("text") or "")[:60000] + "\n")
                v["extracted_path"] = ep
            for p, t, origin, *_ in texts:
                if p not in matched_files and t.strip():
                    safe_n = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(p))[0]).strip("_") or "source"
                    write_text(os.path.join(ext_dir, f"_unmatched_{safe_n}.txt"), f"# unmatched_source: {p} | origin: {origin}\n\n" + t[:60000] + "\n")
        return out

    def load_judgments(self):
        """Agent judgments kept in /app/work/judgments.json survive every rerun."""
        p = os.path.join(self.work, "judgments.json")
        if not os.path.exists(p):
            return {}
        try:
            data = json.loads(read_text(p))
        except ValueError:
            self.problems.append({"type": "plan_error", "detail": "work/judgments.json is not valid JSON; agent judgments ignored"})
            return {}
        items = data if isinstance(data, list) else data.get("items", []) if isinstance(data, dict) else []
        out = {}
        for it in items:
            if isinstance(it, dict) and it.get("judgment"):
                out[(str(it.get("sentence_key") or ""), str(it.get("key") or ""))] = it
                if it.get("citation"):
                    out[("cid:" + str(it["citation"]), str(it.get("key") or ""))] = it
        return out

    @staticmethod
    def sentence_key(sentence: str) -> str:
        return re.sub(r"[\s\[\]［］\d,，、\-–^<>/sup]+", "", sentence or "")[:60]

    _DISALLOWED_EVIDENCE_BASENAMES = {
        "case.json", "task.md", "plan.json", "judgments.json", "judge_items.json",
        "result.json", "result_overrides.json", "claim_review.txt", "library_index.txt",
        "manuscript.diff", "report.md", "报告.md", "交付说明.md",
    }
    _ALLOWED_JUDGMENTS = {"supports", "partial", "background_only", "does_not_support", "cannot_judge"}

    @classmethod
    def validate_evidence_file(cls, ev_file: str, out_dir: str = "", input_dir: str = "") -> tuple:
        """Return (resolved_abs_path, error_message). Rejects missing, empty, output-dir, or control files."""
        raw = (ev_file or "").strip()
        if not raw:
            return "", "no evidence_file provided"
        cand = raw
        if not os.path.isabs(cand):
            for base in (os.getcwd(), input_dir or "/input"):
                p = os.path.join(base, cand)
                if os.path.isfile(p):
                    cand = p
                    break
        if not os.path.isfile(cand):
            return "", f"evidence_file not found: {raw}"
        absp = os.path.abspath(cand)
        if os.path.basename(absp).lower() in cls._DISALLOWED_EVIDENCE_BASENAMES:
            return "", f"evidence_file cannot be a task/control file: {os.path.basename(absp)}"
        if out_dir:
            abs_out = os.path.abspath(out_dir)
            if absp == abs_out or absp.startswith(abs_out + os.sep):
                return "", f"evidence_file cannot be an output artifact inside {out_dir}"
        try:
            if os.path.getsize(absp) <= 0:
                return "", f"evidence_file is empty (0 bytes): {raw}"
            if not absp.lower().endswith((".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg")):
                with open(absp, "rb") as _ef:
                    if not _ef.read(4096).strip():
                        return "", f"evidence_file contains only whitespace: {raw}"
        except OSError as exc:
            return "", f"evidence_file unreadable: {exc}"
        return absp, ""

    def write_claims(self, rows, vres, after, found=None):
        vmap = {v["key"]: v for v in (vres or [])}
        judged = self.load_judgments()
        zh = getattr(self, "lang", "zh") == "zh"
        applied = 0
        for r in rows:
            v = vmap.get(r["key"]) or {}
            r["entry_verification"] = v.get("status", "not_checked")
            r["sentence_key"] = self.sentence_key(r["sentence"])
            j = judged.get((r["sentence_key"], str(r["key"]))) or judged.get(("cid:" + str(r["citation"]), str(r["key"])))
            if j and j.get("judgment") in self._ALLOWED_JUDGMENTS:
                basis = str(j.get("basis") or "").strip()
                ev_path, ev_err = ("", "")
                if j.get("evidence_file"):
                    ev_path, ev_err = self.validate_evidence_file(str(j["evidence_file"]), self.out, self.input_dir)
                if (j["judgment"] == "supports" and r["evidence_level"] == "title_only" and r.get("claim_quantities")
                        and not (ev_path and len(basis) >= 12)):
                    continue
                r["judgment"], r["judgment_basis"], r["judged_by"] = j["judgment"], basis, "agent"
                if ev_path:
                    r["evidence_file"] = ev_path
                    if r["evidence_level"] == "title_only":
                        r["evidence_level"] = "agent_source"
                applied += 1
            if v.get("status") in ("doi_not_found", "doi_points_to_other_work") and r["judged_by"] != "agent":
                r["judgment"] = "cannot_judge"
                r["judgment_basis"] = (
                    f"所引文献本身未通过核验（{v['status']}），先确认文献真实性" if zh else
                    f"cited entry failed verification ({v['status']}); confirm entry authenticity first"
                )
        self.result["agent_judgments_applied"] = applied
        write_json(os.path.join(self.out, "claim_check.json"), {"method": verify.__doc__, "rows": rows})
        lab = JUDGE_ZH if zh else {k: k for k in JUDGE_ZH}
        lev = dict(LEVEL_ZH, agent_source="Agent核对原文") if zh else {k: k for k in list(LEVEL_ZH) + ["agent_source"]}
        head = ("| 引用 | 编号 | 文献 | 正文句子 | 证据 | 判定 | 依据 | 判定者 |" if zh else
                "| Citation | No. | Entry | Sentence | Evidence | Judgment | Basis | By |")
        lines = [head, "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in rows:
            sent = r["sentence"].replace("|", "\\|").replace("\n", " ")
            sent = sent if len(sent) <= 120 else sent[:119] + "…"
            ent = (r["entry"] or r["key"]).replace("|", "\\|")[:60]
            who = {"agent": "Agent", "toolkit_rule": "规则" if zh else "rule"}.get(r["judged_by"], r["judged_by"])
            num_disp = r["number"] if r.get("number") not in (None, "") else "-"
            lines.append(f"| {r['citation']} | {num_disp} | {ent} | {sent} | {lev.get(r['evidence_level'], r['evidence_level'])} | "
                         f"{lab.get(r['judgment'], r['judgment'])} | {r['judgment_basis'].replace('|', '/')} | {who} |")
        intro = ("# 论断—来源逐句核对表\n\n每一行是正文中的一处引用与所引文献的对应关系。“规则”判定由工具按数值与主题词比对给出，"
                 "偏保守；“Agent”判定由 Agent 阅读证据后给出。“无法判断”表示证据不足，需要人工核对原文。\n\n" if zh else
                 "# Claim-to-source table\n\nOne row per citation link. 'rule' judgments come from number and topic matching and are "
                 "conservative; 'Agent' judgments were made after reading the evidence.\n\n")
        write_text(os.path.join(self.out, "claim_check.md"), intro + "\n".join(lines) + "\n")
        def _cr_line(r, rule_tag=None):
            pass_txt = re.sub(r"\s+", " ", (r.get("best_passage") or r.get("entry") or "")).strip()[:650]
            risks_s = ",".join(r.get("semantic_risks") or []) or "-"
            miss_s = ",".join(r.get("claim_numbers_missing_in_source") or []) or "-"
            qmis = [x for x in (r.get("quantity_referent_checks") or []) if x.get("mismatch")]
            if qmis:
                qm = qmis[0]
                risks_s += f" [QTY_REF:{qm['quantity']} claim={qm['claim_properties']} vs src={qm['source_properties']}]"
            sent_s = re.sub(r"\s+", " ", (r.get("sentence") or "")).strip()[:160]
            return f"{r['citation']}|{r['key']}|{r['evidence_level']}|{rule_tag or r['judgment']}|{miss_s}|{risks_s}|{sent_s}|{pass_txt}"

        review = [
            _cr_line(r)
            for r in rows
            if r["judgment"] in ("cannot_judge", "partial", "does_not_support") and r["judged_by"] != "agent"
        ]
        review_out = [
            "# Full extracted PDF/OCR source texts are saved under /app/work/extracted_sources/<key>.txt (do not re-run pdftotext/tesseract).",
            "citation|key|evidence_level|rule_judgment|missing_nums|semantic_risks|sentence|evidence_passage_or_entry",
        ] + review
        consistency_asked = "consistency" in ((found or {}).get("options", {}).get("actions", []) if found else [])
        spot = [
            _cr_line(r, "supports")
            for r in rows if r["judgment"] == "supports" and r["judged_by"] != "agent" and r.get("best_passage")
        ]
        if (consistency_asked or any(r.get("semantic_risks") for r in rows)) and spot:
            review_out += ["", "## RULE_SUPPORTS_SPOT_CHECK (verify polarity/scope; override via judge if contradicted or overclaimed)"] + spot[:20]
        write_text(os.path.join(self.work, "claim_review.txt"), "\n".join(review_out) + "\n")
        self.art("claim_check", "claim_check.json", "every citation link: sentence, entry, evidence, judgment and basis")
        self.art("claim_check_md", "claim_check.md", "the same table in Markdown, in the case language")
        counts = {}
        for r in rows:
            counts[r["judgment"]] = counts.get(r["judgment"], 0) + 1
        self.result["claim_screen"] = {"links": len(rows), "judgments": counts,
                                       "judged_by_agent": sum(r["judged_by"] == "agent" for r in rows),
                                       "to_review": len(review), "requested": consistency_asked,
                                       "unjudged_does_not_support": sum(r["judgment"] == "does_not_support" and r["judged_by"] != "agent" for r in rows),
                                       "evidence_levels": {lv: sum(r["evidence_level"] == lv for r in rows)
                                                           for lv in ("fulltext", "abstract", "agent_source", "title_only")}}
        missing_claim_srcs = []
        seen_mcs = set()
        for r in rows:
            num_tag = f"[{r['number']}] " if r.get("number") not in (None, "") else ""
            if r["judgment"] == "does_not_support":
                self.problems.append({"type": "needs_human_check", "key": r["key"], "citation": r["citation"],
                                      "detail": f"claim not supported by the cited work: '{r['sentence'][:90]}' -> "
                                                f"{num_tag}{r['key']}: {r['judgment_basis']}"})
            elif r["judgment"] == "partial":
                self.problems.append({"type": "needs_human_check", "key": r["key"], "citation": r["citation"],
                                      "detail": f"claim partially supported (needs wording/scope check): '{r['sentence'][:90]}' -> "
                                                f"{num_tag}{r['key']}: {r['judgment_basis']}"})
            elif r["judgment"] == "cannot_judge" and (consistency_asked or r.get("claim_quantities")):
                k = r.get("key") or ""
                if r["evidence_level"] == "title_only" and k not in seen_mcs:
                    seen_mcs.add(k)
                    missing_claim_srcs.append({
                        "key": k,
                        "entry": r.get("entry") or k,
                        "citation": r.get("citation"),
                        "reason": "no abstract or full-text source provided for claim verification",
                    })
                elif r["evidence_level"] != "title_only":
                    self.problems.append({"type": "needs_human_check", "key": k, "citation": r["citation"],
                                          "detail": f"claim cannot be judged automatically: '{r['sentence'][:90]}' -> "
                                                    f"{num_tag}{k}: {r['judgment_basis']}"})
        if missing_claim_srcs:
            self.result["missing_claim_sources"] = missing_claim_srcs
            for mcs in missing_claim_srcs:
                self.problems.append({
                    "type": "needs_human_check",
                    "key": mcs["key"],
                    "detail": f"claim cannot be verified for {mcs['key']} ({mcs['entry'][:55]}): no abstract or full-text source provided",
                })

    def write_provenance(self, found, rr, dres, vres):
        """Write output/provenance.json with input/output SHA-256 checksums, pre-dedupe snapshot, and lineage."""
        inputs = []
        for f in (found or {}).get("files", [])[:200]:
            p = f.get("path", "")
            inputs.append({
                "path": p,
                "kind": f.get("kind", ""),
                "size": f.get("size", 0),
                "sha256": discover.sha256(p) if f.get("kind") != "unreadable" and os.path.isfile(p) else "",
            })
        lib_snap = []
        orig_nums = getattr(self, "_orig_numbers", None) or {}
        for e in (getattr(self, "_all_entries", None) or [])[:500]:
            k = e.get("key", "")
            src = e.get("source") or {}
            lib_snap.append({
                "key": k,
                "old_number": orig_nums.get(k, "") or str(e.get("citation_number") or ""),
                "doi": e.get("doi") or e.get("extra", {}).get("doi_unparsed", ""),
                "title": (e.get("title") or "")[:140],
                "source_file": src.get("file", ""),
                "source_line": src.get("line", 0),
            })
        outputs = {}
        for k, v in self.artifacts.items():
            if k == "provenance":
                continue
            p = v.get("path", "")
            if os.path.isfile(p):
                try:
                    outputs[k] = {"path": p, "size": os.path.getsize(p), "sha256": discover.sha256(p)}
                except OSError:
                    outputs[k] = {"path": p}
        # Build field-level source evidence for every listed entry (source file:line, dedupe backfill origin, external check)
        src_by_key = {}
        for e in (getattr(self, "_all_entries", None) or []):
            s = e.get("source") or {}
            bn = os.path.basename(s.get("file", "")) if s.get("file") else ""
            src_by_key[e.get("key", "")] = f"{bn}:{s.get('line', 0)}" if bn else "embedded_list"
        donor_by_kept = {}
        for g in ((dres or {}).get("groups") or []):
            fm = {}
            for fl in g.get("field_log") or []:
                fm[fl.get("field", "")] = (fl.get("action", ""), fl.get("from", ""))
            donor_by_kept[g.get("kept", "")] = fm
        ver_by_key = {v.get("key", ""): v for v in (vres or []) if isinstance(v, dict)}
        core_fields = ("authors", "title", "year", "container", "volume", "issue", "pages",
                       "article_number", "doi", "url", "accessed", "publisher", "isbn", "issn")
        field_evidence = {}
        for e in ((rr or {}).get("entries") or [])[:500]:
            ek = e.get("key", "")
            s = e.get("source") or {}
            base_src = f"{os.path.basename(s.get('file', ''))}:{s.get('line', 0)}" if s.get("file") else src_by_key.get(ek, "embedded_list")
            dmap = donor_by_kept.get(ek, {})
            ver = ver_by_key.get(ek) or {}
            vst = ver.get("status", "")
            vdiffs = {d.get("field"): d for d in (ver.get("diffs") or []) if isinstance(d, dict)}
            fe = {}
            for fld in core_fields:
                val = e.get(fld)
                if not val and fld == "doi" and e.get("extra", {}).get("doi_unparsed"):
                    val = e["extra"]["doi_unparsed"]
                if not val:
                    continue
                act, donor = dmap.get(fld, ("", ""))
                if act == "filled" and donor:
                    origin, fsrc = "merged_backfill", src_by_key.get(donor, donor)
                elif act == "replaced_abbreviation" and donor:
                    origin, fsrc = "merged_expanded", src_by_key.get(donor, donor)
                elif e.get("library_key") and e.get("printed"):
                    origin, fsrc = "embedded_list_plus_library", base_src
                else:
                    origin, fsrc = "parsed", base_src
                diff_obj = vdiffs.get(fld)
                if fld == "authors" and diff_obj is None:
                    diff_obj = vdiffs.get("first_author") or vdiffs.get("author_count")
                if fld == "doi" and vst == "invalid_doi":
                    ext_chk = "invalid_format"
                elif diff_obj is not None:
                    ext_chk = "differs"
                elif vst in ("verified", "verified_with_minor_differences") and fld in (
                    "authors", "title", "year", "container", "volume", "issue", "pages", "doi"
                ):
                    ext_chk = "confirmed"
                else:
                    ext_chk = "not_verified"
                item = {"source": fsrc, "origin": origin, "external_check": ext_chk}
                if diff_obj is not None:
                    ext_val = diff_obj.get("record") if diff_obj.get("record") is not None else diff_obj.get("crossref")
                    if ext_val is not None:
                        item["external_value"] = ext_val
                    if fld == "authors" and diff_obj.get("field") in ("first_author", "author_count"):
                        item["diff_field"] = diff_obj["field"]
                fe[fld] = item
            if fe:
                field_evidence[ek] = fe
        claim_ev = []
        cc_data = self._load_out("claim_check.json") or {}
        for r in (cc_data.get("rows") or [])[:500]:
            claim_ev.append({
                "citation": r.get("citation", ""),
                "key": r.get("key", ""),
                "evidence_level": r.get("evidence_level", ""),
                "source_file": os.path.basename(r.get("source_file", "")) if r.get("source_file") else "",
                "quote_excerpt": (r.get("best_passage") or "")[:200],
                "judgment": r.get("judgment", ""),
                "judged_by": r.get("judged_by", ""),
            })
        prov = {
            "tool": f"citekit {__version__}",
            "generated_at": now(),
            "case_id": self.result.get("case_id", ""),
            "inputs": inputs,
            "discovery_decisions": (found or {}).get("decisions", []),
            "library_snapshot_count": len(lib_snap),
            "library_snapshot": lib_snap,
            "field_evidence": field_evidence,
            "claim_evidence": claim_ev,
            "dedupe_lineage": {
                "groups": [{"kept": g.get("kept"), "merged": g.get("merged", []),
                            "rules": [p.get("rule") for p in g.get("pairs", [])]}
                           for g in ((dres or {}).get("groups") or [])],
                "related_kept_separate": [{"a": x.get("a"), "b": x.get("b"), "rule": x.get("rule")}
                                          for x in ((dres or {}).get("related") or [])],
            },
            "removed_keys": sorted(getattr(self, "_removed_keys", None) or ()),
            "verification_statuses": {v.get("key", ""): v.get("status", "") for v in (vres or [])},
            "outputs": outputs,
        }
        write_json(os.path.join(self.out, "provenance.json"), prov)
        self.art("provenance", "provenance.json",
                 "input/output SHA-256 checksums, pre-dedupe snapshot, field-level source evidence, and citation lineage")

    def finish(self, ms, rr, found, style, style_reason, dres=None, vres=None):
        v_counts = {}
        for v in vres or []:
            v_counts[v["status"]] = v_counts.get(v["status"], 0) + 1
            if v["status"] in ("doi_not_found", "doi_points_to_other_work", "metadata_mismatch", "mismatch", "invalid_doi"):
                summ = (v.get("summary") or "").strip()[:60]
                extra_det = (v.get("detail") or "").strip()
                if extra_det:
                    det = f"{v['key']} ({summ}): {v['status']} — {extra_det}" if summ else f"{v['key']}: {v['status']} — {extra_det}"
                elif summ:
                    det = f"{v['key']} ({summ}): {v['status']}"
                else:
                    det = v["status"]
                self.problems.append({"type": "source_verification", "key": v["key"], "status": v["status"],
                                      "detail": det, "diffs": v.get("diffs", [])})
            if v.get("retraction_or_update"):
                self.problems.append({"type": "source_verification", "key": v["key"], "detail": "record has updates/retraction notice",
                                      "update": v["retraction_or_update"]})
        self.result["verification_summary"] = v_counts
        if dres:
            self.result["dedupe_summary"] = {"groups_merged": len(dres["groups"]), "entries_removed": sum(len(g["merged"]) for g in dres["groups"]),
                                             "ambiguous_pairs": len(dres["ambiguous"]), "related_kept_separate": len(dres["related"])}
            self.result["ambiguous_merges"] = [
                {"a": x["a"], "b": x["b"], "rule": x["rule"], "evidence": x.get("evidence", [])[:3]}
                for x in dres["ambiguous"][:12]
            ]
        write_json(os.path.join(self.out, "change_log.json"), self.change_log)
        self.art("change_log", "change_log.json", "every edit: dedupe merges, plan operations, marker changes")
        self.result["change_log_entries"] = len(self.change_log)
        seen_p, uniq = set(), []
        for p in self.problems:
            k = json.dumps({x: p.get(x) for x in ("type", "detail", "file", "key")}, ensure_ascii=False, sort_keys=True)
            if k not in seen_p:
                seen_p.add(k)
                uniq.append(p)
        self.problems = uniq
        if getattr(self, "lang", "en") == "zh":
            from . import i18n
            for p in self.problems:
                if p.get("detail") and "detail_en" not in p:
                    t = i18n.zh(p["detail"])
                    if t != p["detail"]:
                        p["detail_en"], p["detail"] = p["detail"], t
        self.result["problems"] = self.problems
        self.result["needs_human_check"] = [p for p in self.problems if p["type"] in (
            "needs_human_check", "source_verification", "plan_op_failed", "library_parse_issue",
            "reference_list_issue", "preview_missing")]
        self.result["missing_material"] = [p for p in self.problems if p["type"] in ("missing_material", "source_unreadable",
                                                                                        "unsupported_input")]
        self.result["run_failures"] = [p for p in self.problems if p["type"] in ("run_failure", "plan_error")]
        library_only = ms == "library-only"
        after_all = [f for f in (getattr(self, "_after_audit", None) or {}).get("findings", []) if f.get("severity") == "error"]
        after_errs = after_all if getattr(self, "_after_audit", None) else (self.result.get("audit_after") or {}).get("errors", [])
        after_ok = library_only or (bool(self.result.get("audit_after")) and all(e["code"] in ("dangling_citation", "invalid_doi") for e in after_errs))
        verify_asked = "verify" in ((found or {}).get("options", {}).get("actions", []) if found else [])
        if library_only:
            verify_asked = verify_asked or bool(getattr(self, "_verify_asked", False))
        unverified = bool(vres) and any(v["status"].startswith("not_checked") for v in vres) and not any(
            v["status"] in ("verified", "verified_with_minor_differences", "metadata_mismatch", "mismatch",
                            "doi_not_found", "doi_points_to_other_work", "not_found_by_search")
            for v in vres
        )
        if unverified and (verify_asked or any(v.get("doi") for v in (vres or []))):
            n_unv = sum(1 for v in (vres or []) if v["status"].startswith("not_checked"))
            self.problems.append({
                "type": "needs_human_check",
                "detail": f"{n_unv} reference record(s) were not verified against online registries (offline or budget limit); confirm authenticity before publication",
            })
            self.result["problems"] = self.problems
            self.result["needs_human_check"] = [p for p in self.problems if p["type"] in (
                "needs_human_check", "source_verification", "plan_op_failed", "library_parse_issue",
                "reference_list_issue", "preview_missing")]
        cc_counts = ((self.result.get("claim_screen") or {}).get("judgments") or {})
        consistency_asked = bool((self.result.get("claim_screen") or {}).get("requested"))
        has_bad_claims = bool(cc_counts.get("does_not_support", 0))
        has_partial_claims = bool(cc_counts.get("partial", 0))
        has_unjudged_numeric = bool(self.result.get("missing_claim_sources"))
        reasons = []
        if ms is None or rr is None:
            status = "failed"
            reasons.append("no usable manuscript or library was produced")
        else:
            if self.result["missing_material"]:
                reasons.append("input material missing or unsupported")
            if self.result["run_failures"]:
                reasons.append("a processing stage failed")
            if any(p["type"] == "plan_op_failed" for p in self.problems):
                reasons.append("a requested edit (plan operation) failed")
            if not after_ok:
                reasons.append("the final audit still has errors")
            if verify_asked and unverified:
                reasons.append("source verification was requested but no external lookup was possible")
            if has_bad_claims and (consistency_asked or ((self.result.get("claim_screen") or {}).get("judged_by_agent", 0) > 0)):
                reasons.append("one or more cited claims are not supported by their sources")
            if consistency_asked and has_unjudged_numeric:
                reasons.append("one or more cited claims lack abstract/fulltext evidence and remain cannot_judge")
            edit_actions = [a for a in ("insert", "remove", "replace", "move_section") if a in (found or {}).get("options", {}).get("actions", [])]
            if library_only:
                edit_actions = [a for a in edit_actions if a == "remove"]
            if edit_actions and not self.plan_path:
                reasons.append("the task asks for edits (" + ", ".join(edit_actions) + ") but no plan was applied in this run")
            if reasons:
                status = "partial"
            elif self.problems or has_partial_claims:
                status = "success_with_warnings"
            else:
                status = "success"
        self.result["status_reasons"] = reasons
        self.result["uncertainty"] = self.uncertainty_notes(vres, library_only=library_only)
        if getattr(self, "lang", "en") == "zh":
            from . import report as _rep
            self.result["uncertainty"] = [_rep.UNC_ZH.get(u, u) for u in self.result["uncertainty"]]
            self.result["status_reasons_zh"] = [_rep.zh_reason(x) for x in reasons]
        if getattr(self, "leftovers", None):
            self.result["output_dir_leftovers"] = self.leftovers
        self.result["status"] = status
        overridden = self.apply_overrides()
        self._overridden = set(overridden or [])
        if overridden:
            self.result["agent_overrides"] = overridden
            if "status" in overridden:
                status = self.result["status"]
        try:
            self.write_provenance(found, rr, dres, vres)
        except Exception:
            pass
        try:
            from . import report
            report.write_all(self, ms, rr)
        except Exception as exc:
            err_p = {"type": "run_failure", "stage": "report", "detail": f"{type(exc).__name__}: {exc}"}
            self.problems.append(err_p)
            self.result["problems"] = self.problems
            self.result["run_failures"].append(err_p)
            if "a processing stage failed" not in reasons:
                reasons.append("a processing stage failed")
            if "status" not in (overridden or []):
                status = "partial"
                self.result["status"] = status
        try:
            self.write_provenance(found, rr, dres, vres)
        except Exception:
            pass
        self.fill_contract()
        mapped = self.contract_status(status)
        if mapped != status:
            self.result["status_detail"] = status
        if "status" in (overridden or []):
            mapped = self.result["status"]
        self.save_result(mapped, final=True)

    CONTRACT_RULES = [
        (r"missing_field", "missing_fields"),
        (r"manuscript_diff|\bdiff\b|差异", "manuscript_diff"),
        (r"provenance|snapshot|溯源", "provenance"),
        (r"dedup|duplicate|去重|merge", "dedupe_report"),
        (r"delivery_notes|交付说明", "delivery_notes"),
        (r"(?:^|_)report$|^报告$|summary_md|audit_report", "report"),
        (r"manuscript|draft|revised|稿|正文|document|target|artifact|product|产物|成品|output_file", "manuscript"),
        (r"reference_list|bibliograph|参考文献表|文献表|ref_list|formatted", "reference_list"),
        (r"librar|bib|ris|文献库", "library_bib"),
        (r"citation_map|number|编号|renumber", "citation_map"),
        (r"source|mapping|evidence|来源|映射|claim|论断|support", "claim_check"),
        (r"change|修改|log|record|记录|version", "change_log"),
        (r"verif|核验|authentic|真实", "verification"),
        (r"audit|check|检查|qa", "audit_after"),
    ]

    DATA_RULES = [
        (r"unresolv|uncertain|human|confirm|人工|未决|待确认|open_item", "human"),
        (r"gap|缺口|missing|缺失|材料", "missing"),
        (r"fail|error|失败|异常|anomal|exception", "failures"),
        (r"issue|problem|warning|limit|boundar|边界|问题", "problems"),
        (r"renumber|number_map|mapping_table|编号对照|old_new|编号映射", "renumbering"),
        (r"fabricat|fake|编造|虚假|not_found", "fabricated"),
        (r"mismatch|错配|不一致|discrepan", "mismatches"),
        (r"merge|dedup|duplicate|去重|合并", "merges"),
        (r"claim|论断|support|支撑|对应", "claims"),
        (r"change|diff|修改|log|record|记录|version|版本", "changes"),
        (r"verif|核验|authentic|真实", "verification"),
        (r"source|mapping|provenance|evidence|来源|映射", "claims"),
        (r"ref|bib|文献", "references"),
    ]

    @staticmethod
    def _coerce_contract_type(val, origin: str, typ: str):
        """Ensure returned contract value strictly matches declared JSON Schema type."""
        if val is None or not typ:
            return val, origin
        if typ == "string":
            if isinstance(val, str):
                return val, origin
            return (json.dumps(val, ensure_ascii=False)[:4000] if val else "none"), origin
        if typ == "boolean":
            if isinstance(val, bool):
                return val, origin
            if isinstance(val, (list, dict)):
                return bool(val), origin
            return bool(val), origin
        if typ == "integer":
            if isinstance(val, bool):
                return int(val), origin
            if isinstance(val, int):
                return val, origin
            if isinstance(val, float):
                return int(val), origin
            if isinstance(val, (list, dict)):
                return len(val), origin
            return 0, origin
        if typ == "number":
            if isinstance(val, bool):
                return int(val), origin
            if isinstance(val, (int, float)):
                return val, origin
            if isinstance(val, (list, dict)):
                return len(val), origin
            return 0, origin
        if typ == "array":
            if isinstance(val, list):
                return val, origin
            return [val], origin
        if typ == "object":
            if isinstance(val, dict):
                return val, origin
            if isinstance(val, list):
                return {"count": len(val), "items": val}, origin
            return {"path": val, "artifact": origin}, origin
        return val, origin

    def contract_value(self, name: str, typ: str, desc: str = ""):
        """Return (value, origin) for a contract field from what this run produced, strictly honoring typ."""
        low = name.lower()
        if typ == "boolean":
            if re.search(r"pass|ok|valid|success|complete|clean", low):
                if "audit" in low:
                    return bool((self.result.get("audit_after") or {}).get("passed", False)), "audit_after"
                return self.result.get("status") in ("success", "success_with_warnings"), "status"
            for rx, kind in self.DATA_RULES:
                if re.search(rx, low):
                    data = self.contract_data(kind)
                    return bool(data), kind
            return False, "boolean_default"
        art_path = None
        for rx, art in self.CONTRACT_RULES:
            if re.search(rx, low):
                cand_art = art
                if cand_art == "claim_check" and not (
                    cand_art in self.artifacts and os.path.exists(self.artifacts[cand_art]["path"])
                ):
                    for fb in ("citation_map", "provenance", "verification"):
                        if fb in self.artifacts and os.path.exists(self.artifacts[fb]["path"]):
                            cand_art = fb
                            break
                if cand_art in self.artifacts and os.path.exists(self.artifacts[cand_art]["path"]):
                    art_path = (self.artifacts[cand_art]["path"], cand_art)
                    break
        wants_path = bool(re.search(r"\b(?:path|file|filepath)\b|\.(?:json|txt|md|bib|ris|docx|tex)\b|路径|文件", desc or "", re.I))
        inline_pref = (typ == "") and (not wants_path) and bool(re.search(
            r"reference_list|source_mapping|change_log|unresolved|claim_check|dedupe_report|verification", low
        ))
        if typ in ("string", "") and art_path and not inline_pref and not re.search(
            r"unresolv|human|confirm|人工|未决|gap|缺口|missing(?!_field)|缺失|fail|失败|issue|problem|warning|异常", low
        ):
            return art_path
        if typ in ("integer", "number") and re.search(r"count|num|total", low) and re.search(r"ref|entr|list|cite", low):
            return int((self.result.get("numbering") or {}).get("entries_listed", 0)), "numbering"
        for rx, kind in self.DATA_RULES:
            if re.search(rx, low):
                data = self.contract_data(kind)
                return self._coerce_contract_type(data, kind, typ)
        if art_path:
            return self._coerce_contract_type(art_path[0], art_path[1], typ)
        return None, ""

    def contract_data(self, kind: str):
        pr = lambda types: [{"type": p["type"], "detail": p.get("detail", ""), **({"file": p["file"]} if p.get("file") else {}),
                             **({"key": p["key"]} if p.get("key") else {})} for p in self.problems if p["type"] in types]
        if kind == "human":
            return pr({"needs_human_check", "source_verification", "plan_op_failed"})
        if kind == "missing":
            return pr({"missing_material", "source_unreadable", "unsupported_input"})
        if kind == "failures":
            return pr({"run_failure", "plan_error", "plan_op_failed"})
        if kind == "problems":
            return pr({p["type"] for p in self.problems})
        cm = self._load_out("citation_map.json") or {}
        if kind == "renumbering":
            return [{"key": m["key"], "old": m["old"], "new": m["new"], "status": m["status"]} for m in cm.get("number_mapping", [])]
        if kind in ("fabricated", "mismatches", "verification"):
            ver = self._load_out("verification.json") or []
            rows = []
            if kind == "fabricated":
                rows += [{"key": v["key"], "status": v["status"], "detail": v.get("detail", "")} for v in ver
                         if v["status"] in ("doi_not_found", "doi_points_to_other_work", "not_found_by_search", "invalid_doi")]
                rows += [{"key": p.get("key"), "status": "not_in_library", "detail": p["detail"]} for p in self.problems
                         if "possibly fabricated" in (p.get("detail_en") or p.get("detail") or "")]
                unchecked = [v["key"] for v in ver if v["status"].startswith("not_checked") or v["status"] == "lookup_error"]
                if unchecked:
                    rows.append({"status": "undetermined", "keys": unchecked,
                                 "detail": f"{len(unchecked)} entries could not be checked against an external database in this "
                                           f"run; they are neither confirmed real nor flagged as fabricated"})
                return rows
            if kind == "mismatches":
                rows += [{"key": v["key"], "status": v["status"], "diffs": v.get("diffs", [])} for v in ver
                         if v["status"] in ("metadata_mismatch", "verified_with_minor_differences", "mismatch")]
                rows += [{"key": p.get("key"), "field": p.get("field"), "printed": p.get("printed"), "library": p.get("library")}
                         for p in self.problems if p.get("field") and p.get("printed") is not None]
                return rows
            return [{"key": v["key"], "status": v["status"], "detail": v.get("detail", "")} for v in ver]
        if kind == "merges":
            dr = self._load_out("dedupe_report.json") or {}
            return [{"kept": g["kept"], "merged": g["merged"], "rules": [p["rule"] for p in g["pairs"]],
                     "evidence": [e for p in g["pairs"] for e in p.get("evidence", [])][:6]} for g in dr.get("groups", [])]
        if kind == "claims":
            cc = self._load_out("claim_check.json") or {}
            return [{
                "citation": r["citation"], "citation_raw": r.get("citation_raw", ""),
                "number": r["number"], "key": r["key"], "sentence": r["sentence"][:300],
                "judgment": r["judgment"], "basis": r["judgment_basis"], "evidence_level": r["evidence_level"],
                "source_file": r.get("source_file", ""), "entry_source": r.get("entry_source", ""),
                "best_passage": (r.get("best_passage") or "")[:300],
                "claim_quantities": r.get("claim_quantities", []),
            } for r in cc.get("rows", [])]
        if kind == "changes":
            return [{k: v for k, v in c.items() if k in ("stage", "op", "action", "key", "before", "after", "kept", "merged", "status",
                                                          "detail", "section")} for c in self.change_log][:400]
        if kind == "references":
            p = os.path.join(self.out, "reference_list.txt")
            return [l for l in read_text(p).splitlines() if l.strip()] if os.path.exists(p) else []
        return []

    def _load_out(self, name):
        p = os.path.join(self.out, name)
        try:
            return json.loads(read_text(p)) if os.path.exists(p) else None
        except ValueError:
            return None

    def _default_for_type(self, ft: str):
        if ft == "string":
            return "not produced in this run; see artifact_index"
        if ft == "array":
            return []
        if ft in ("integer", "number"):
            return 0
        if ft == "boolean":
            return False
        if ft == "object":
            return {"note": "no artifact of this run matches this field name; see artifact_index",
                    "artifact_index": {k: x["path"] for k, x in self.artifacts.items() if os.path.exists(x["path"])}}
        return "not produced in this run; see artifact_index"

    def fill_contract(self):
        """Fill output_contract fields the agent has not filled, following the declared type and nested required keys."""
        filled = {}
        ov_keys = getattr(self, "_overridden", None) or set()
        for f in getattr(self, "contract", []):
            n = f["name"]
            if n in RESERVED or n in ov_keys or self.result.get(n) not in (None, "", [], {}):
                continue
            if f["type"] == "object" and f["children"]:
                obj = {}
                for ch in f["children"]:
                    v, origin = self.contract_value(ch["name"], ch["type"])
                    if v is None:
                        v = self._default_for_type(ch.get("type", ""))
                        origin = "not_produced"
                    obj[ch["name"]] = v
                    filled[f"{n}.{ch['name']}"] = origin
                self.result[n] = obj
                continue
            v, origin = self.contract_value(n, f["type"], f.get("description", ""))
            if v is None:
                v = self._default_for_type(f.get("type", ""))
                origin = "artifact_index"
            if f.get("enum") and v not in f["enum"]:
                v = f["enum"][0]
                origin = "enum_default"
            self.result[n] = v
            filled[n] = origin
        self.result["contract_autofill"] = filled

    def contract_status(self, status: str) -> str:
        """Map our status to the case's allowed values when the contract enumerates them."""
        enum = next((f.get("enum") for f in getattr(self, "contract", []) if f["name"] == "status" and f.get("enum")), None)
        if not enum or status in enum:
            return status
        prefs = {"success_with_warnings": ["success_with_warnings", "partial", "success", "completed"],
                 "success": ["success", "completed", "complete", "ok"],
                 "partial": ["partial", "incomplete", "success_with_warnings", "failed"],
                 "failed": ["failed", "error", "partial"]}
        for cand in prefs.get(status, []):
            if cand in enum:
                return cand
        return enum[0]

    def uncertainty_notes(self, vres, library_only: bool = False):
        notes = []
        if not vres or any(v["status"].startswith("not_checked") for v in vres):
            notes.append("Entries were not checked against external records (no network or no budget); authenticity is unverified.")
        if not library_only:
            cs = self.result.get("claim_screen") or {}
            if cs.get("links", 0) > 0 and cs.get("judged_by_agent", 0) >= cs.get("links", 0):
                notes.append("All citation links were reviewed by the agent against available evidence; any 'cannot_judge' rows still require source material or human confirmation.")
            else:
                notes.append("Claim support is screened by lexical overlap only; each link needs the agent's judgment in claim_check.")
        if self.result.get("citation_system", {}).get("numbered_by_list_order"):
            notes.append("Reference numbers were assumed to follow library order because the library has no numbers.")
        return notes


def run_case(**kw):
    return Run(**kw).run()
