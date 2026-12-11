"""Multimodal VLM extractor for handwritten student info and marks tallying."""

import base64
import io
import json
import logging
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image, ImageEnhance, ImageOps
from pydantic import BaseModel, Field

from core.config import GEMINI_API_KEY, GEMINI_MODEL
from core.dedup import normalize_register_no
from core.image_prep import compute_dhash

logger = logging.getLogger(__name__)


class QuestionMarkItem(BaseModel):
    question_label: str = Field(description="Question label e.g. Q1, Q1a, Q2")
    marks: float = Field(description="Final awarded numeric mark (ignore crossed-out marks)")
    max_marks: Optional[float] = Field(default=None, description="Max marks if printed")
    confidence: float = Field(default=0.95, description="Confidence between 0.0 and 1.0")
    page_num: Optional[int] = Field(default=None, description="1-based page number")


class PageSubtotalItem(BaseModel):
    page_num: int = Field(description="1-based page number")
    subtotal: float = Field(description="Double-slashed // subtotal written at the bottom of that page")


class BookletExtraction(BaseModel):
    register_no: str = Field(default="", description="Student register number / USN from Page 1")
    student_name: str = Field(default="", description="Student full name from Page 1")
    question_marks: List[QuestionMarkItem] = Field(default_factory=list)
    page_subtotals: List[PageSubtotalItem] = Field(
        default_factory=list,
        description="Double-slashed // page-end subtotals for cross-checking each page",
    )
    written_total: Optional[float] = Field(
        default=None,
        description="Handwritten grand total if teacher already wrote one on the front sheet",
    )
    front_grid_filled: bool = Field(
        default=False,
        description="True ONLY if the printed marks-entry table / Grand Total box on Page 1 actually contains handwritten numbers; False if blank",
    )
    notes: str = Field(default="", description="Any ambiguity, illegible digits, or warnings")


class RubricQuestion(BaseModel):
    question_label: str = Field(description="Question/section number e.g. Q1, Q16, Q17, प्र.1")
    max_marks: float = Field(description="Maximum marks allocated to this question")


class QuestionPaperRubric(BaseModel):
    exam_title: str = Field(default="", description="Title/subject of the question paper")
    total_marks: float = Field(default=80.0, description="Total paper marks")
    questions: List[RubricQuestion] = Field(default_factory=list)


class PageIdentityCheck(BaseModel):
    is_cover_page: bool = Field(
        default=False,
        description="True if this page is a booklet cover/front page containing Name/Register No/USN header fields",
    )
    register_no: str = Field(default="", description="Register number / USN if visible")
    student_name: str = Field(default="", description="Student name if visible")
    confidence: float = Field(default=0.9)


def _call_gemini_rest(
    parts: List[Dict[str, Any]],
    response_schema: Dict[str, Any],
    api_key: str = GEMINI_API_KEY,
    model: str = GEMINI_MODEL,
) -> Dict[str, Any]:
    """Call Gemini generateContent REST API with strict JSON schema and backoff retries."""
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseSchema": response_schema,
        },
    }
    body = json.dumps(payload).encode("utf-8")
    delays = (1.5, 3.0, 5.0)
    last_exc: Exception | None = None

    for attempt in range(len(delays) + 1):
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates") or []
            if not candidates:
                raise ValueError("Gemini API returned no candidates")
            text = candidates[0]["content"]["parts"][0]["text"]
            return json.loads(text)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < len(delays):
                time.sleep(delays[attempt])
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last_exc = exc
            if attempt < len(delays):
                time.sleep(delays[attempt])
                continue
            raise

    raise last_exc or RuntimeError("Gemini call failed")


def _inline_image_part(
    image_bytes: bytes, mime_type: str = "image/webp", enhance_pencil: bool = False
) -> Dict[str, Any]:
    payload_bytes = image_bytes
    if enhance_pencil:
        try:
            with Image.open(io.BytesIO(image_bytes)) as im:
                rgb = ImageOps.autocontrast(im.convert("RGB"), cutoff=1)
                rgb = ImageEnhance.Sharpness(rgb).enhance(1.35)
                buf = io.BytesIO()
                rgb.save(buf, format="WEBP", quality=85)
                payload_bytes = buf.getvalue()
        except Exception:
            payload_bytes = image_bytes
    return {
        "inlineData": {
            "mimeType": mime_type,
            "data": base64.b64encode(payload_bytes).decode("ascii"),
        }
    }


def _inline_margin_crop_part(image_bytes: bytes) -> Optional[Dict[str, Any]]:
    """Create a high-contrast left-margin strip (38% width) so faint pencil digits are unmistakable."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            w, h = im.size
            crop = im.crop((0, 0, max(1, int(w * 0.38)), h)).convert("RGB")
            crop = ImageOps.autocontrast(crop, cutoff=2)
            crop = ImageEnhance.Contrast(crop).enhance(1.25)
            crop = ImageEnhance.Sharpness(crop).enhance(1.6)
            buf = io.BytesIO()
            crop.save(buf, format="WEBP", quality=90)
            return {
                "inlineData": {
                    "mimeType": "image/webp",
                    "data": base64.b64encode(buf.getvalue()).decode("ascii"),
                }
            }
    except Exception:
        return None


def _clean_schema_for_gemini(model_cls: type[BaseModel]) -> Dict[str, Any]:
    """Convert Pydantic JSON schema into Gemini-compatible OpenAPI schema subset."""
    raw = model_cls.model_json_schema()
    defs = raw.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                ref_name = node["$ref"].split("/")[-1]
                return resolve(dict(defs[ref_name]))
            if "anyOf" in node:
                non_null = [opt for opt in node["anyOf"] if opt.get("type") != "null"]
                chosen = resolve(non_null[0]) if non_null else {"type": "string"}
                if "description" in node and isinstance(chosen, dict):
                    chosen["description"] = node["description"]
                return chosen
            cleaned: Dict[str, Any] = {}
            for k, v in node.items():
                if k in ("default", "title"):
                    continue
                cleaned[k] = resolve(v)
            return cleaned
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(raw)


def inspect_page_identity(
    webp_bytes: bytes,
    page_num: int,
    api_key: Optional[str] = None,
) -> PageIdentityCheck:
    """Inspect a single page to extract Page 1 student info or detect forgotten booklet boundary."""
    key = (api_key if api_key is not None else GEMINI_API_KEY).strip()
    if not key:
        return PageIdentityCheck(
            is_cover_page=(page_num == 1),
            register_no="",
            student_name="",
            confidence=0.0,
        )

    prompt = (
        "Inspect this Hindi / English exam answer booklet page. "
        "1) Set is_cover_page=true ONLY if this page is a printed front/cover sheet with student metadata fields "
        "(like Roll No., Register No., USN, Name, Subject, or the top 'FOR THE USE OF EXAMINERS ONLY' marks grid). "
        "2) Extract Roll No. / Register No. / USN cleanly. Only extract Student Name if a Name field is actually present; otherwise return empty string."
    )
    parts = [{"text": prompt}, _inline_image_part(webp_bytes)]
    schema = _clean_schema_for_gemini(PageIdentityCheck)
    try:
        parsed = _call_gemini_rest(parts, schema, api_key=key)
        check = PageIdentityCheck.model_validate(parsed)
        check.register_no = normalize_register_no(check.register_no)
        return check
    except Exception as exc:
        logger.warning("Page identity inspection failed (%s); falling back.", exc)
        return PageIdentityCheck(is_cover_page=(page_num == 1), confidence=0.0)


def extract_question_paper_rubric(
    page_images: List[bytes],
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract question numbering and max marks from uploaded Hindi/English question paper pages."""
    key = (api_key if api_key is not None else GEMINI_API_KEY).strip()
    if not key:
        raise ValueError("GEMINI_API_KEY not configured")

    prompt = (
        "Read this Hindi / English question paper (such as PUC / University exam paper) and extract EVERY question or sub-section with its maximum marks.\n"
        "Rules:\n"
        "1. If marks are written per section like '6x1=6' or '1-6 (1 mark each)' or '3x3=9', list each question (Q1..Q6: 1 mark each, or section 'Q1-Q6': 6 marks) clearly in `questions`.\n"
        "2. Convert any Devanagari numerals (१, २, ५) to standard numbers.\n"
        "3. Never return an empty `questions` list if questions/sections are visible on the paper."
    )
    parts: List[Dict[str, Any]] = [{"text": prompt}]
    for idx, img_bytes in enumerate(page_images, start=1):
        parts.append({"text": f"--- Question Paper Page {idx} ---"})
        parts.append(_inline_image_part(img_bytes))

    schema = _clean_schema_for_gemini(QuestionPaperRubric)
    raw = _call_gemini_rest(parts, schema, api_key=key)
    rubric = QuestionPaperRubric.model_validate(raw)
    return rubric.model_dump()


def _strip_page_subtotals(marks_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deterministically drop a page-end subtotal (e.g. 14 == 4+5+5) if VLM included it."""
    by_page: Dict[Optional[int], List[Dict[str, Any]]] = {}
    for m in marks_list:
        by_page.setdefault(m.get("page_num"), []).append(m)

    drop_labels: set[str] = set()
    for page_num, items in by_page.items():
        if page_num is None or len(items) < 3:
            continue
        # If the largest mark on a page equals the exact sum of the other marks on that page, it's a subtotal
        max_item = max(items, key=lambda x: float(x["marks"]))
        max_val = float(max_item["marks"])
        others_sum = round(sum(float(x["marks"]) for x in items if x is not max_item), 2)
        if max_val > 0 and abs(max_val - others_sum) < 0.01:
            drop_labels.add(max_item["question_label"])
            logger.info("Stripped page-%s subtotal %s=%s", page_num, max_item["question_label"], max_val)

    return [m for m in marks_list if m["question_label"] not in drop_labels]


def _extract_chunk(
    chunk_pages: List[tuple[int, Path]],
    exam_max_marks: float,
    rubric_text: str,
    api_key: str,
    context_page: Optional[tuple[int, Path]] = None,
) -> BookletExtraction:
    """Extract marks from a 3-page chunk with optional 1-page overlap context for split answers."""
    prompt = (
        f"You are tallying pages {[n for n, _ in chunk_pages]} of a graded Hindi/English exam booklet (max {exam_max_marks} marks).\n"
        "CRITICAL RULES:\n"
        "1. INK COLOR & LOCATION: The teacher's marks and tick marks (✓ or /) may be written in PENCIL (gray graphite), blue pen, black pen, or red pen — usually in the LEFT MARGIN next to question numbers or sections. Look carefully at the left margin of every target page, even if the front-page marks grid is blank. Do NOT confuse a pencil `0` or `1` with `3` or `5`; if answers have `✗` or `?` or `0` marks, record `0` or `1`.\n"
        "2. DOUBLE-MARKED PAGE TOTALS (CRITICAL): At the bottom/end of a page, the teacher writes the page sum with a DOUBLE SLASH or DOUBLE LINE (e.g. //14, //12, //09, //07, //05, //06, //04, //02). For EVERY target page in this chunk that shows a // number at the bottom, you MUST record it in `page_subtotals` and NEVER include it in `question_marks`! (Exception: if a page contains ONLY ONE single question such as a Letter/Essay and the only mark on that page is //02 or //04, record that mark for that question.)\n"
        "3. MULTI-PAGE QUESTIONS: If an answer starts at the bottom of the CONTEXT PAGE (no mark yet on that page; ignore the // subtotal at the bottom of the context page!) and finishes at the top of the next TARGET page where the teacher wrote the mark (e.g. 4 at top-left of Page 6 for Q32), assign that mark to the ORIGINAL question number (e.g. Q32) and set page_num to the TARGET page where the mark is written!\n"
        "4. SKIPPED & EXTRA QUESTIONS: Do NOT output questions the student skipped (only record 0 if the teacher explicitly wrote 0). If the teacher marked an answer as 'Extra' / 'अतिरिक्त' or struck it out because the student exceeded the choice limit, do NOT count it.\n"
        "5. OUTPUT COMPLETENESS: Put EVERY awarded mark from EVERY TARGET page into `question_marks` from top to bottom (including `0` and `1` marks — NEVER skip earlier questions on a page, NEVER leave `question_marks` empty if marks exist, and NEVER only mention them in `notes`). For objective/group sections where one mark covers a range (e.g. 6 for Q1-Q6, 3 for Q7-Q10, 5 for Q11-Q15, 4 for Q16), record it as `Q1-Q6: 6`, `Q7-Q10: 3`, `Q11-Q15: 5`, `Q16: 4`.\n"
        "6. CROSS-VERIFY WITH TICK MARKS: For 1-mark objective/fill-in-the-blank/match sections, count the teacher's tick marks (/) and verify they match the margin number (e.g. 6 ticks = 6 marks, 4 ticks = 4 marks).\n"
        "7. DUPLICATE / RE-SNAPPED PAGES: If two pages show the exact same question numbers and handwriting, count those marks only ONCE.\n"
        "8. STRIKETHROUGHS: Ignore crossed-out marks and record only the final mark.\n"
        "9. STUDENT INFO: Extract Roll No. / Register No. / USN only if Page 1 is in this chunk. ONLY extract student_name if an explicit 'Name:' / 'नाम:' field is printed and filled in on the cover; otherwise return '' (do NOT guess from answers).\n"
        "10. WRITTEN TOTAL: Set `front_grid_filled=true` and `written_total` ONLY if the printed 'Grand Total in Figures' box on Page 1 has a handwritten number inside it. If that box is blank (or Page 1 is not in this chunk), set `front_grid_filled=false` and `written_total=null` (NEVER invent `written_total` by summing the chunk)."
    )
    if rubric_text:
        prompt += f"\n10. QUESTION PAPER RUBRIC (cross-verify question labels and max_marks against this):\n{rubric_text}"

    parts: List[Dict[str, Any]] = [{"text": prompt}]
    if context_page is not None:
        ctx_num, ctx_path = context_page
        parts.append({"text": f"--- CONTEXT ONLY Page {ctx_num} (DO NOT extract marks from this page; use ONLY to see which question started at the bottom and continued onto Page {chunk_pages[0][0]}) ---"})
        parts.append(_inline_image_part(ctx_path.read_bytes(), enhance_pencil=True))
    for page_num, p in chunk_pages:
        img_bytes = p.read_bytes()
        parts.append({"text": f"--- TARGET Page {page_num} ---"})
        parts.append(_inline_image_part(img_bytes, enhance_pencil=True))
        margin_part = _inline_margin_crop_part(img_bytes)
        if margin_part is not None:
            parts.append({"text": f"--- ZOOMED LEFT MARGIN of Page {page_num} (read pencil digits here carefully; do not confuse 0 or 1 with 3) ---"})
            parts.append(margin_part)

    schema = _clean_schema_for_gemini(BookletExtraction)
    if "properties" in schema:
        schema["required"] = ["register_no", "student_name", "question_marks", "page_subtotals", "front_grid_filled"]
    raw_dict = _call_gemini_rest(parts, schema, api_key=api_key)
    return BookletExtraction.model_validate(raw_dict)


def _reverify_page_against_subtotal(
    page_num: int,
    page_path: Path,
    expected_sub: float,
    current_items: List[Dict[str, Any]],
    prev_page: Optional[tuple[int, Path]],
    rubric_text: str,
    api_key: str,
) -> List[Dict[str, Any]]:
    """Re-read a single mismatched page with a zoomed left-margin crop to match its // subtotal."""
    prev_summary = ", ".join(f"{m['question_label']}={m['marks']}" for m in current_items) or "none"
    prompt = (
        f"VERIFICATION PASS for Page {page_num} ONLY.\n"
        f"The teacher wrote a double-slashed page subtotal `//{expected_sub:g}` at the bottom of Page {page_num}, "
        f"but the initial pass read [{prev_summary}] which does NOT sum to {expected_sub:g}.\n"
        "You are given:\n"
        "- The full enhanced image of Page {0}\n".format(page_num)
        + "- A zoomed-in HIGH-CONTRAST LEFT-MARGIN strip of Page {0} where all pencil marks and question numbers sit.\n".format(page_num)
        + (f"- Context image of Page {prev_page[0]} ONLY to see which question continued onto the top of Page {page_num}.\n" if prev_page else "")
        + "INSTRUCTIONS:\n"
        f"1. Read EVERY awarded pencil/pen mark in the left margin of Page {page_num} from TOP to BOTTOM (including any mark at the very top-left for a question continued from the previous page, and including explicit `0` marks).\n"
        "2. Do NOT include the bottom `//` subtotal itself in `question_marks` (unless there is only one question on the page and the `//` number IS its only mark).\n"
        f"3. Ensure the sum of `question_marks` on Page {page_num} equals {expected_sub:g} if all marks on the page are legible.\n"
        f"4. Set `page_num` = {page_num} on every item."
    )
    if rubric_text:
        prompt += f"\nRUBRIC:\n{rubric_text}"

    parts: List[Dict[str, Any]] = [{"text": prompt}]
    if prev_page is not None:
        parts.append({"text": f"--- CONTEXT ONLY Page {prev_page[0]} ---"})
        parts.append(_inline_image_part(prev_page[1].read_bytes(), enhance_pencil=True))

    img_bytes = page_path.read_bytes()
    parts.append({"text": f"--- TARGET Page {page_num} (Full Page) ---"})
    parts.append(_inline_image_part(img_bytes, enhance_pencil=True))
    margin_part = _inline_margin_crop_part(img_bytes)
    if margin_part is not None:
        parts.append({"text": f"--- ZOOMED LEFT MARGIN of Page {page_num} ---"})
        parts.append(margin_part)

    schema = _clean_schema_for_gemini(BookletExtraction)
    if "properties" in schema:
        schema["required"] = ["register_no", "student_name", "question_marks"]
    raw_dict = _call_gemini_rest(parts, schema, api_key=api_key)
    parsed = BookletExtraction.model_validate(raw_dict)
    reverified: List[Dict[str, Any]] = []
    seen_reverified: set[str] = set()
    for q in parsed.question_marks:
        raw_lbl = q.question_label.strip().upper()
        canon_lbl = raw_lbl if raw_lbl.startswith("Q") or not raw_lbl[:1].isdigit() else f"Q{raw_lbl}"
        if not canon_lbl:
            continue
        item = q.model_dump()
        if canon_lbl in seen_reverified:
            canon_lbl = f"{canon_lbl} (p.{page_num})"
        seen_reverified.add(canon_lbl)
        item["question_label"] = canon_lbl
        item["page_num"] = page_num
        reverified.append(item)
    return _strip_page_subtotals(reverified)


def extract_booklet_marks(
    page_paths: List[Path],
    exam_max_marks: float = 80.0,
    fallback_register_no: str = "",
    fallback_student_name: str = "",
    rubric_json: Optional[Dict[str, Any]] = None,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract student metadata & question marks across 8-12+ pages using parallel 3-page chunks."""
    key = (api_key if api_key is not None else GEMINI_API_KEY).strip()
    if not key:
        return {
            "register_no": normalize_register_no(fallback_register_no),
            "student_name": fallback_student_name,
            "question_marks": [],
            "computed_total": 0.0,
            "written_total": None,
            "needs_review": True,
            "review_reason": "GEMINI_API_KEY not configured — enter marks manually or add API key in .env.",
            "raw_ai_json": {"mode": "no_api_key"},
        }

    valid_pages = [(idx, p) for idx, p in enumerate(page_paths, start=1) if p.is_file()]
    if not valid_pages:
        return {
            "register_no": normalize_register_no(fallback_register_no),
            "student_name": fallback_student_name,
            "question_marks": [],
            "computed_total": 0.0,
            "written_total": None,
            "needs_review": True,
            "review_reason": "No readable page images found",
            "raw_ai_json": {},
        }

    # Deterministically skip consecutive duplicate / re-snapped photos of the same page (dHash distance <= 14)
    deduped_pages: List[tuple[int, Path]] = []
    skipped_dup_notes: List[str] = []
    prev_hash: Optional[str] = None
    prev_idx: Optional[int] = None
    for idx, p in valid_pages:
        cur_hash: Optional[str] = None
        try:
            with Image.open(p) as im:
                cur_hash = compute_dhash(im)
        except Exception:
            cur_hash = None
        if cur_hash and prev_hash and bin(int(cur_hash, 16) ^ int(prev_hash, 16)).count("1") <= 14:
            skipped_dup_notes.append(f"Skipped duplicate Page {idx} (re-snap of Page {prev_idx})")
            logger.info("Skipping duplicate Page %s (dHash matches Page %s)", idx, prev_idx)
            continue
        deduped_pages.append((idx, p))
        if cur_hash:
            prev_hash = cur_hash
            prev_idx = idx
    valid_pages = deduped_pages

    rubric_text = ""
    rubric_max_map: Dict[str, float] = {}
    if rubric_json and rubric_json.get("questions"):
        lines = []
        for rq in rubric_json["questions"]:
            lbl = str(rq.get("question_label", "")).strip()
            mm = rq.get("max_marks")
            if lbl and mm is not None:
                rubric_max_map[lbl.upper()] = float(mm)
                lines.append(f"- {lbl}: max {mm}")
        rubric_text = "\n".join(lines)

    chunks = [valid_pages[i : i + 2] for i in range(0, len(valid_pages), 2)]
    chunk_results: List[BookletExtraction] = []
    errors: List[str] = []

    with ThreadPoolExecutor(max_workers=min(2, len(chunks))) as pool:
        futures = []
        for idx, ch in enumerate(chunks):
            ctx = chunks[idx - 1][-1] if idx > 0 else None
            futures.append(pool.submit(_extract_chunk, ch, exam_max_marks, rubric_text, key, ctx))
        for fut in futures:
            try:
                chunk_results.append(fut.result())
            except Exception as exc:
                logger.error("Chunk extraction failed: %s", exc)
                errors.append(str(exc))

    if not chunk_results:
        return {
            "register_no": normalize_register_no(fallback_register_no),
            "student_name": fallback_student_name,
            "question_marks": [],
            "computed_total": 0.0,
            "written_total": None,
            "needs_review": True,
            "review_reason": f"AI extraction error ({'; '.join(errors)}). Please review manually.",
            "raw_ai_json": {"errors": errors},
        }

    reg = ""
    name = ""
    written_total: Optional[float] = None
    notes_list: List[str] = []
    seen_marks: Dict[str, Dict[str, Any]] = {}
    page_subtotals_map: Dict[int, float] = {}

    for chunk_idx, cr in enumerate(chunk_results):
        if not reg and cr.register_no:
            reg = normalize_register_no(cr.register_no)
        if not name and cr.student_name.strip():
            name = cr.student_name.strip()
        if chunk_idx == 0 and cr.front_grid_filled and cr.written_total is not None and cr.written_total > 0:
            written_total = cr.written_total
        if cr.notes.strip():
            notes_list.append(cr.notes.strip())
        for ps in cr.page_subtotals:
            if ps.page_num not in page_subtotals_map and ps.subtotal > 0:
                page_subtotals_map[ps.page_num] = float(ps.subtotal)
        for q in cr.question_marks:
            raw_lbl = q.question_label.strip().upper()
            # Normalize "18" and "Q18" to canonical "Q18" so duplicate pages across chunks merge
            canon_lbl = raw_lbl if raw_lbl.startswith("Q") or not raw_lbl[:1].isdigit() else f"Q{raw_lbl}"
            if not canon_lbl:
                continue
            item = q.model_dump()
            item["question_label"] = canon_lbl
            if canon_lbl in rubric_max_map and item.get("max_marks") is None:
                item["max_marks"] = rubric_max_map[canon_lbl]

            if canon_lbl not in seen_marks:
                seen_marks[canon_lbl] = item
            else:
                prev_pnum = seen_marks[canon_lbl].get("page_num")
                cur_pnum = item.get("page_num")
                # If the same label appears on a different non-adjacent page (e.g. Q41 on p.10 and Q41 on p.11),
                # preserve it under a page-disambiguated label instead of dropping marks.
                if cur_pnum is not None and prev_pnum is not None and cur_pnum != prev_pnum:
                    is_adjacent_dup = abs(cur_pnum - prev_pnum) == 1 and cur_pnum not in page_subtotals_map
                    if not is_adjacent_dup:
                        dedup_key = f"{canon_lbl}@p{cur_pnum}"
                        if dedup_key not in seen_marks:
                            item["question_label"] = f"{canon_lbl} (p.{cur_pnum})"
                            seen_marks[dedup_key] = item

    reg = reg or normalize_register_no(fallback_register_no)
    name = name or fallback_student_name.strip()
    marks_list = _strip_page_subtotals(list(seen_marks.values()))

    # Self-correct any page whose extracted sum disagrees with its // page-end subtotal
    # (Skip consecutive duplicate pages that Gemini intentionally left with 0 marks)
    page_lookup = {n: p for n, p in valid_pages}
    mismatched_pages = []
    for pnum, expected_sub in sorted(page_subtotals_map.items()):
        page_items = [m for m in marks_list if m.get("page_num") == pnum]
        page_sum = round(sum(float(m["marks"]) for m in page_items), 2)
        if not page_items and (pnum - 1) in page_subtotals_map and abs(page_subtotals_map[pnum - 1] - expected_sub) < 0.01:
            prev_sum = round(sum(float(m["marks"]) for m in marks_list if m.get("page_num") == pnum - 1), 2)
            if abs(prev_sum - expected_sub) < 0.01:
                page_subtotals_map.pop(pnum, None)
                continue
        if abs(page_sum - expected_sub) > 0.01 and pnum in page_lookup:
            mismatched_pages.append((pnum, expected_sub, page_items))

    if mismatched_pages:
        with ThreadPoolExecutor(max_workers=min(2, len(mismatched_pages))) as fix_pool:
            fix_futures = {}
            for pnum, expected_sub, page_items in mismatched_pages:
                prev_pair = (pnum - 1, page_lookup[pnum - 1]) if (pnum - 1) in page_lookup else None
                fix_futures[pnum] = (
                    expected_sub,
                    page_items,
                    fix_pool.submit(
                        _reverify_page_against_subtotal,
                        pnum,
                        page_lookup[pnum],
                        expected_sub,
                        page_items,
                        prev_pair,
                        rubric_text,
                        key,
                    ),
                )
            for pnum, (expected_sub, old_items, fut) in fix_futures.items():
                try:
                    new_items = fut.result()
                    if not new_items:
                        continue
                    old_diff = abs(sum(float(m["marks"]) for m in old_items) - expected_sub)
                    new_sum = round(sum(float(m["marks"]) for m in new_items), 2)
                    new_diff = abs(new_sum - expected_sub)
                    if new_diff <= old_diff:
                        existing_labels = {
                            m["question_label"] for m in marks_list if m.get("page_num") != pnum
                        }
                        for ni in new_items:
                            if ni["question_label"] in existing_labels:
                                ni["question_label"] = f"{ni['question_label']} (p.{pnum})"
                            if ni.get("max_marks") is None and ni["question_label"] in rubric_max_map:
                                ni["max_marks"] = rubric_max_map[ni["question_label"]]
                        marks_list = [m for m in marks_list if m.get("page_num") != pnum] + new_items
                        logger.info(
                            "Re-verified Page %s against //%s: sum %s -> %s",
                            pnum,
                            expected_sub,
                            round(sum(float(m["marks"]) for m in old_items), 2),
                            new_sum,
                        )
                except Exception as exc:
                    logger.warning("Page %s subtotal re-verification failed: %s", pnum, exc)

    marks_list.sort(key=lambda m: (m.get("page_num") or 999, m["question_label"]))
    computed_total = round(sum(float(q["marks"]) for q in marks_list), 2)

    reasons: List[str] = []
    if errors:
        reasons.append(f"Partial chunk error: {'; '.join(errors)}")
    if not reg:
        reasons.append("Missing or illegible Register Number")
    if not marks_list:
        reasons.append("No marks detected")
    if computed_total > exam_max_marks:
        reasons.append(f"Computed total ({computed_total}) exceeds exam max ({exam_max_marks})")
    for q in marks_list:
        if q.get("max_marks") is not None and float(q["marks"]) > float(q["max_marks"]):
            reasons.append(f"{q['question_label']} ({q['marks']}) exceeds max ({q['max_marks']})")
    if written_total is not None and abs(computed_total - written_total) > 0.01:
        reasons.append(
            f"Total mismatch: summed {computed_total} vs written {written_total}"
        )
    low_conf = [q["question_label"] for q in marks_list if float(q.get("confidence", 1.0)) < 0.80]
    if low_conf:
        reasons.append(f"Low confidence on {', '.join(low_conf)}")

    # Cross-check each page's extracted sum against teacher's // page subtotal
    for pnum, expected_sub in sorted(page_subtotals_map.items()):
        page_sum = round(sum(float(q["marks"]) for q in marks_list if q.get("page_num") == pnum), 2)
        if abs(page_sum - expected_sub) > 0.01:
            reasons.append(f"Page {pnum} check: summed {page_sum} vs //{expected_sub:g} subtotal")

    if notes_list or skipped_dup_notes:
        reasons.append(" | ".join(skipped_dup_notes + notes_list))

    return {
        "register_no": reg,
        "student_name": name,
        "question_marks": marks_list,
        "computed_total": computed_total,
        "written_total": written_total,
        "needs_review": len(reasons) > 0,
        "review_reason": "; ".join(reasons),
        "raw_ai_json": {"chunks": [cr.model_dump() for cr in chunk_results]},
    }
