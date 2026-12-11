"""Multimodal VLM extractor for handwritten student info and marks tallying."""

import base64
import json
import logging
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from core.config import GEMINI_API_KEY, GEMINI_MODEL
from core.dedup import normalize_register_no

logger = logging.getLogger(__name__)


class QuestionMarkItem(BaseModel):
    question_label: str = Field(description="Question label e.g. Q1, Q1a, Q2")
    marks: float = Field(description="Final awarded numeric mark (ignore crossed-out marks)")
    max_marks: Optional[float] = Field(default=None, description="Max marks if printed")
    confidence: float = Field(default=0.95, description="Confidence between 0.0 and 1.0")
    page_num: Optional[int] = Field(default=None, description="1-based page number")


class BookletExtraction(BaseModel):
    register_no: str = Field(default="", description="Student register number / USN from Page 1")
    student_name: str = Field(default="", description="Student full name from Page 1")
    question_marks: List[QuestionMarkItem] = Field(default_factory=list)
    written_total: Optional[float] = Field(
        default=None,
        description="Handwritten grand total if teacher already wrote one on the front sheet",
    )
    notes: str = Field(default="", description="Any ambiguity, illegible digits, or warnings")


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
    """Call Gemini generateContent REST API with strict JSON schema and temperature=0."""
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
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini API returned no candidates")
    text = candidates[0]["content"]["parts"][0]["text"]
    return json.loads(text)


def _inline_image_part(image_bytes: bytes, mime_type: str = "image/webp") -> Dict[str, Any]:
    return {
        "inlineData": {
            "mimeType": mime_type,
            "data": base64.b64encode(image_bytes).decode("ascii"),
        }
    }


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
        "1) Set is_cover_page=true ONLY if this page is a front/cover sheet with printed student metadata fields "
        "(like Name/नाम, Register No/USN/अनुक्रमांक, Subject/विषय, or front marks grid). "
        "2) If a Register No / USN and Student Name (in Hindi Devanagari or English) are written, extract them cleanly."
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


def extract_booklet_marks(
    page_paths: List[Path],
    exam_max_marks: float = 80.0,
    fallback_register_no: str = "",
    fallback_student_name: str = "",
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract student metadata & question marks across all pages of one booklet."""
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

    prompt = (
        f"You are tallying a graded Hindi/English student exam answer booklet consisting of {len(page_paths)} sequential pages (max {exam_max_marks} marks).\n"
        "Rules:\n"
        "1. Extract the student's Register Number / USN / Roll No (alphanumeric) and Name (preserve Hindi Devanagari or English script cleanly) from Page 1.\n"
        "2. Extract every final awarded question mark (typically written in red pen in margins, headers, or front marks table; convert any Devanagari numerals like १, २, ५ to standard decimal numbers).\n"
        "3. If a mark is crossed out / struck through and replaced nearby, IGNORE the crossed-out value and record only the final mark.\n"
        "4. Do NOT double-count a front-page summary table AND the individual inside-page marks for the same question; deduplicate by question label.\n"
        "5. If the teacher wrote a grand total on the front sheet, put it in written_total; otherwise leave written_total null.\n"
        "6. Report honest per-question confidence (0.0 to 1.0) and note any illegible digits in notes."
    )
    parts: List[Dict[str, Any]] = [{"text": prompt}]
    for idx, p in enumerate(page_paths, start=1):
        if p.is_file():
            parts.append({"text": f"--- Page {idx} ---"})
            parts.append(_inline_image_part(p.read_bytes()))

    schema = _clean_schema_for_gemini(BookletExtraction)
    try:
        raw_dict = _call_gemini_rest(parts, schema, api_key=key)
        parsed = BookletExtraction.model_validate(raw_dict)
    except (urllib.error.URLError, ValueError, KeyError, json.JSONDecodeError) as exc:
        logger.error("VLM extraction failed: %s", exc)
        return {
            "register_no": normalize_register_no(fallback_register_no),
            "student_name": fallback_student_name,
            "question_marks": [],
            "computed_total": 0.0,
            "written_total": None,
            "needs_review": True,
            "review_reason": f"AI extraction error ({exc}). Please review manually.",
            "raw_ai_json": {"error": str(exc)},
        }

    reg = normalize_register_no(parsed.register_no) or normalize_register_no(fallback_register_no)
    name = parsed.student_name.strip() or fallback_student_name.strip()
    marks_list = [q.model_dump() for q in parsed.question_marks]
    computed_total = round(sum(float(q["marks"]) for q in marks_list), 2)

    reasons: List[str] = []
    if not reg:
        reasons.append("Missing or illegible Register Number")
    if not marks_list:
        reasons.append("No marks detected")
    if computed_total > exam_max_marks:
        reasons.append(f"Computed total ({computed_total}) exceeds exam max ({exam_max_marks})")
    if parsed.written_total is not None and abs(computed_total - parsed.written_total) > 0.01:
        reasons.append(
            f"Total mismatch: summed {computed_total} vs written {parsed.written_total}"
        )
    low_conf = [q["question_label"] for q in marks_list if float(q.get("confidence", 1.0)) < 0.80]
    if low_conf:
        reasons.append(f"Low confidence on {', '.join(low_conf)}")
    if parsed.notes.strip():
        reasons.append(parsed.notes.strip())

    return {
        "register_no": reg,
        "student_name": name,
        "question_marks": marks_list,
        "computed_total": computed_total,
        "written_total": parsed.written_total,
        "needs_review": len(reasons) > 0,
        "review_reason": "; ".join(reasons),
        "raw_ai_json": raw_dict,
    }
