"""FastAPI server for PaperTally AI: RAM-only capture, session guards, VLM tallying, retention."""

import asyncio
import io
import json
import logging
import shutil
import socket
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.config import (
    MAX_BOOKLET_PAGES_WARN,
    PORT,
    REPORTS_DIR,
    RETENTION_CHECK_INTERVAL_SEC,
    SCANS_DIR,
)
from core.database import Database
from core.dedup import check_register_duplicate, check_visual_duplicate, normalize_register_no
from core.exporter import export_exam_reports
from core.image_prep import prepare_page_image, save_prepared_page
from core.mark_extractor import (
    extract_booklet_marks,
    extract_question_paper_rubric,
    inspect_page_identity,
)
from core.retention import get_retention_alerts, run_retention_pass
from core.stream_manager import fetch_ip_webcam_still

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"

db = Database()


class LiveHub:
    """Broadcasts live scan/booklet updates to connected laptop dashboards."""

    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def broadcast(self, event: str, payload: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json({"event": event, "data": payload})
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)


hub = LiveHub()


async def _retention_loop() -> None:
    while True:
        try:
            run_retention_pass(db, scans_dir=SCANS_DIR, reports_dir=REPORTS_DIR)
        except Exception as exc:
            logger.error("Retention loop error: %s", exc)
        await asyncio.sleep(RETENTION_CHECK_INTERVAL_SEC)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.get_or_create_default_exam()
    run_retention_pass(db, scans_dir=SCANS_DIR, reports_dir=REPORTS_DIR)
    task = asyncio.create_task(_retention_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="PaperTally AI", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/scans", StaticFiles(directory=str(SCANS_DIR)), name="scans")


# ------------------------------------------------------------------
# Request Schemas
# ------------------------------------------------------------------
class CreateExamRequest(BaseModel):
    name: str
    subject: str = "Hindi"
    max_marks: float = 80.0
    expected_pages: int = 10


class StartBookletRequest(BaseModel):
    reuse_open: bool = True


class CaptureIpWebcamRequest(BaseModel):
    ip_webcam_url: str
    force_blur: bool = False
    force_duplicate: bool = False
    force_cover: bool = False


class QuestionMarkUpdate(BaseModel):
    question_label: str
    marks: float
    max_marks: Optional[float] = None
    page_num: Optional[int] = None


class UpdateMarksRequest(BaseModel):
    register_no: str = ""
    student_name: str = ""
    question_marks: List[QuestionMarkUpdate] = Field(default_factory=list)
    resolve_review: bool = True


class ManualBookletRequest(BaseModel):
    register_no: str
    student_name: str = ""
    question_marks: List[QuestionMarkUpdate] = Field(default_factory=list)


# ------------------------------------------------------------------
# HTML Pages
# ------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def dashboard_page():
    return HTMLResponse((STATIC_DIR / "dashboard.html").read_text(encoding="utf-8"))


@app.get("/mobile", response_class=HTMLResponse)
async def mobile_page():
    return HTMLResponse((STATIC_DIR / "mobile.html").read_text(encoding="utf-8"))


# ------------------------------------------------------------------
# Exam Endpoints
# ------------------------------------------------------------------
@app.get("/api/exams")
async def list_exams():
    db.get_or_create_default_exam()
    return {"exams": db.list_exams(), "retention_alerts": get_retention_alerts(db)}


@app.post("/api/exams")
async def create_exam(req: CreateExamRequest):
    exam = db.create_exam(
        name=req.name,
        subject=req.subject,
        max_marks=req.max_marks,
        expected_pages=req.expected_pages,
    )
    await hub.broadcast("exam_created", exam)
    return exam


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _get_ngrok_https_url() -> Optional[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels", timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for tun in data.get("tunnels", []):
            pub = tun.get("public_url", "")
            if pub.startswith("https://"):
                return pub.rstrip("/")
    except Exception:
        return None
    return None


def _make_qr_svg(url: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg

        img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
        buf = io.BytesIO()
        img.save(buf)
        return buf.getvalue().decode("utf-8")
    except Exception:
        return ""


def _compute_exam_analytics(booklets: List[Dict[str, Any]], max_marks: float) -> Dict[str, Any]:
    finished = [b for b in booklets if b.get("status") != "OPEN"]
    if not finished:
        return {"count": 0, "avg_score": 0.0, "highest_score": 0.0, "pass_count": 0, "pass_percent": 0.0}
    scores = [float(b.get("computed_total", 0.0)) for b in finished]
    pass_cutoff = max_marks * 0.40
    passed = sum(1 for s in scores if s >= pass_cutoff)
    return {
        "count": len(scores),
        "avg_score": round(sum(scores) / len(scores), 2),
        "highest_score": round(max(scores), 2),
        "pass_count": passed,
        "pass_percent": round((passed / len(scores)) * 100.0, 1),
    }


@app.get("/api/connect-info")
async def get_connect_info():
    lan_ip = _get_lan_ip()
    lan_url = f"http://{lan_ip}:{PORT}"
    https_url = _get_ngrok_https_url()
    base_url = https_url or lan_url
    mobile_url = f"{base_url}/mobile"
    return {
        "lan_url": lan_url,
        "https_url": https_url,
        "mobile_url": mobile_url,
        "is_https": bool(https_url),
        "qr_svg": _make_qr_svg(mobile_url),
    }


@app.get("/api/exams/{exam_id}/state")
async def get_exam_state(exam_id: str):
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    booklets = db.list_booklets(exam_id)
    return {
        "exam": exam,
        "open_booklet": db.get_open_booklet(exam_id),
        "booklets": booklets,
        "analytics": _compute_exam_analytics(booklets, float(exam.get("max_marks", 50.0))),
        "retention_alerts": get_retention_alerts(db),
    }


@app.post("/api/exams/{exam_id}/question-paper")
async def upload_question_paper(exam_id: str, files: List[UploadFile] = File(...)):
    """Upload Hindi/English question paper pages, save WebP copies, and extract rubric."""
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")

    qp_dir = SCANS_DIR / exam_id / "question_paper"
    if qp_dir.exists():
        shutil.rmtree(qp_dir, ignore_errors=True)
    qp_dir.mkdir(parents=True, exist_ok=True)

    page_blobs: List[bytes] = []
    page_urls: List[str] = []
    for idx, f in enumerate(files, start=1):
        raw = await f.read()
        if raw:
            prep = prepare_page_image(raw)
            out_path = qp_dir / f"qp_{idx:02d}.webp"
            out_path.write_bytes(prep.webp_bytes)
            page_blobs.append(prep.webp_bytes)
            page_urls.append(f"/scans/{exam_id}/question_paper/{out_path.name}")
    if not page_blobs:
        raise HTTPException(status_code=400, detail="No valid question paper images uploaded")

    rubric = extract_question_paper_rubric(page_blobs)
    rubric["page_urls"] = page_urls
    updated = db.save_question_paper(exam_id, rubric)
    await hub.broadcast("exam_updated", updated or {})
    return {"exam": updated, "rubric": rubric}


@app.post("/api/exams/{exam_id}/finalize")
async def finalize_exam(exam_id: str):
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    xlsx_path, csv_path = export_exam_reports(db, exam_id, reports_dir=REPORTS_DIR)
    updated = db.finalize_exam(exam_id, report_path=str(xlsx_path))
    await hub.broadcast("exam_finalized", updated or {})
    return {
        "exam": updated,
        "xlsx_file": xlsx_path.name,
        "csv_file": csv_path.name,
    }


@app.get("/api/exams/{exam_id}/export")
async def export_exam(exam_id: str, format: str = "xlsx"):
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    xlsx_path, csv_path = export_exam_reports(db, exam_id, reports_dir=REPORTS_DIR)
    target = csv_path if format.lower() == "csv" else xlsx_path
    media = (
        "text/csv"
        if target.suffix == ".csv"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return FileResponse(path=str(target), filename=target.name, media_type=media)


# ------------------------------------------------------------------
# Booklet Session & RAM-Only Page Ingestion
# ------------------------------------------------------------------
@app.post("/api/exams/{exam_id}/booklets/start")
async def start_booklet(exam_id: str, req: StartBookletRequest = StartBookletRequest()):
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    if req.reuse_open:
        existing = db.get_open_booklet(exam_id)
        if existing:
            return existing
    booklet = db.start_booklet(exam_id)
    await hub.broadcast("booklet_started", booklet)
    return booklet


def _ingest_page_bytes(
    booklet_id: str,
    raw_bytes: bytes,
    force_blur: bool = False,
    force_duplicate: bool = False,
    force_cover: bool = False,
) -> Dict[str, Any]:
    booklet = db.get_booklet(booklet_id)
    if not booklet:
        raise HTTPException(status_code=404, detail="Booklet session not found")
    if booklet["status"] != "OPEN":
        raise HTTPException(status_code=409, detail="Booklet is already completed")

    exam_id = booklet["exam_id"]
    prep = prepare_page_image(raw_bytes)

    if prep.is_blurry and not force_blur:
        return {
            "accepted": False,
            "reason": "blurry",
            "message": f"Image is blurry (sharpness={prep.blur_score}). Hold steady and retake.",
            "blur_score": prep.blur_score,
        }

    if not force_duplicate:
        vis_dup = check_visual_duplicate(
            db=db,
            exam_id=exam_id,
            incoming_dhash=prep.dhash,
            current_booklet_id=booklet_id,
        )
        if vis_dup.is_duplicate:
            return {
                "accepted": False,
                "reason": "visual_duplicate",
                "message": vis_dup.reason,
                "matched_booklet_id": vis_dup.matched_booklet_id,
                "matched_page_num": vis_dup.matched_page_num,
            }

    next_page_num = int(booklet["page_count"]) + 1
    identity = inspect_page_identity(prep.webp_bytes, page_num=next_page_num)

    # Guard against forgetting to click "Booklet Completed"
    if next_page_num >= 2 and identity.is_cover_page and not force_cover:
        return {
            "accepted": False,
            "reason": "accidental_new_booklet",
            "message": (
                "This looks like a NEW student's cover page! "
                "Tap 'Complete Current & Start New' to avoid mixing up booklets."
            ),
            "detected_register_no": identity.register_no,
            "detected_student_name": identity.student_name,
        }

    # On Page 1, immediately check Register No duplication if extracted
    if next_page_num == 1 and identity.register_no and not force_duplicate:
        reg_dup = check_register_duplicate(
            db=db,
            exam_id=exam_id,
            raw_register_no=identity.register_no,
            current_booklet_id=booklet_id,
        )
        if reg_dup.is_duplicate:
            return {
                "accepted": False,
                "reason": "register_duplicate",
                "message": reg_dup.reason,
                "matched_booklet_id": reg_dup.matched_booklet_id,
                "matched_register_no": reg_dup.matched_register_no,
                "matched_student_name": reg_dup.matched_student_name,
            }

    saved_path = save_prepared_page(
        webp_bytes=prep.webp_bytes,
        scans_dir=SCANS_DIR,
        exam_id=exam_id,
        booklet_id=booklet_id,
        page_num=next_page_num,
    )
    rel_url = f"/scans/{exam_id}/{booklet_id}/{saved_path.name}"
    page_row = db.add_page(
        booklet_id=booklet_id,
        file_path=str(saved_path),
        file_size_bytes=len(prep.webp_bytes),
        dhash=prep.dhash,
        blur_score=prep.blur_score,
        is_cover_like=identity.is_cover_page,
    )
    if next_page_num == 1 and (identity.register_no or identity.student_name):
        db.update_booklet_identity(booklet_id, identity.register_no, identity.student_name)

    updated_booklet = db.get_booklet(booklet_id)
    page_warning = ""
    if next_page_num > MAX_BOOKLET_PAGES_WARN:
        page_warning = f"Booklet now has {next_page_num} pages (typical max is {MAX_BOOKLET_PAGES_WARN})."

    return {
        "accepted": True,
        "page": page_row,
        "thumbnail_url": rel_url,
        "compressed_kb": round(len(prep.webp_bytes) / 1024, 1),
        "quality_used": prep.quality_used,
        "page_warning": page_warning,
        "booklet": updated_booklet,
    }


@app.post("/api/booklets/{booklet_id}/pages")
async def upload_page(
    booklet_id: str,
    file: UploadFile = File(...),
    force_blur: bool = Form(False),
    force_duplicate: bool = Form(False),
    force_cover: bool = Form(False),
):
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded image is empty")
    res = _ingest_page_bytes(
        booklet_id=booklet_id,
        raw_bytes=raw_bytes,
        force_blur=force_blur,
        force_duplicate=force_duplicate,
        force_cover=force_cover,
    )
    if res.get("accepted"):
        await hub.broadcast("page_added", res["booklet"])
    return res


@app.post("/api/booklets/{booklet_id}/capture-ip-webcam")
async def capture_from_ip_webcam(booklet_id: str, req: CaptureIpWebcamRequest):
    try:
        raw_bytes = fetch_ip_webcam_still(req.ip_webcam_url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"IP Webcam fetch failed: {exc}") from exc

    res = _ingest_page_bytes(
        booklet_id=booklet_id,
        raw_bytes=raw_bytes,
        force_blur=req.force_blur,
        force_duplicate=req.force_duplicate,
        force_cover=req.force_cover,
    )
    if res.get("accepted"):
        await hub.broadcast("page_added", res["booklet"])
    return res


@app.post("/api/booklets/{booklet_id}/undo-last-page")
async def undo_last_page(booklet_id: str):
    booklet = db.get_booklet(booklet_id)
    if not booklet:
        raise HTTPException(status_code=404, detail="Booklet not found")
    popped = db.pop_last_page(booklet_id)
    if not popped:
        raise HTTPException(status_code=400, detail="No pages to undo")
    if popped.get("file_path"):
        Path(popped["file_path"]).unlink(missing_ok=True)
    updated = db.get_booklet(booklet_id)
    await hub.broadcast("booklet_updated", updated or {})
    return {"removed_page": popped["page_num"], "booklet": updated}


@app.post("/api/booklets/{booklet_id}/split-last-page")
async def split_last_page(booklet_id: str):
    """Move the last page of `booklet_id` into a brand-new booklet session."""
    booklet = db.get_booklet(booklet_id)
    if not booklet:
        raise HTTPException(status_code=404, detail="Booklet not found")
    pages = booklet.get("pages") or []
    if len(pages) < 2:
        raise HTTPException(status_code=400, detail="Need at least 2 pages to split the last page")

    last_page = pages[-1]
    new_booklet = db.start_booklet(booklet["exam_id"])
    new_dir = SCANS_DIR / booklet["exam_id"] / new_booklet["id"]
    new_dir.mkdir(parents=True, exist_ok=True)
    new_path = new_dir / "page_01.webp"

    old_path_str = last_page.get("file_path")
    if old_path_str and Path(old_path_str).is_file():
        shutil.move(old_path_str, str(new_path))

    db.move_last_page(booklet_id, new_booklet["id"], str(new_path))

    # Inspect moved Page 1 identity so the new banner displays student details
    if new_path.is_file():
        ident = inspect_page_identity(new_path.read_bytes(), page_num=1)
        if ident.register_no or ident.student_name:
            db.update_booklet_identity(new_booklet["id"], ident.register_no, ident.student_name)

    completed_prev = await complete_booklet(booklet_id)
    fresh_new = db.get_booklet(new_booklet["id"])
    await hub.broadcast("booklet_started", fresh_new or {})
    return {"previous_booklet": completed_prev, "new_booklet": fresh_new}


@app.post("/api/booklets/{booklet_id}/re-tally")
async def re_tally_booklet(booklet_id: str):
    """Re-run Gemini Flash extraction on a completed or flagged booklet."""
    return await complete_booklet(booklet_id)


@app.post("/api/booklets/{booklet_id}/complete")
async def complete_booklet(booklet_id: str):
    booklet = db.get_booklet(booklet_id)
    if not booklet:
        raise HTTPException(status_code=404, detail="Booklet not found")
    if not booklet["pages"]:
        raise HTTPException(status_code=400, detail="Cannot complete an empty booklet")

    exam = db.get_exam(booklet["exam_id"])
    max_marks = float(exam["max_marks"]) if exam else 80.0
    rubric_json = None
    if exam and exam.get("question_paper_json"):
        try:
            rubric_json = json.loads(exam["question_paper_json"])
        except Exception:
            rubric_json = None
    page_paths = [Path(p["file_path"]) for p in booklet["pages"] if p.get("file_path")]

    outcome = extract_booklet_marks(
        page_paths=page_paths,
        exam_max_marks=max_marks,
        fallback_register_no=booklet.get("register_no") or "",
        fallback_student_name=booklet.get("student_name") or "",
        rubric_json=rubric_json,
    )

    # Check register number duplication across completed/existing booklets in this exam
    reg_no = normalize_register_no(outcome["register_no"])
    if reg_no:
        reg_dup = check_register_duplicate(
            db=db,
            exam_id=booklet["exam_id"],
            raw_register_no=reg_no,
            current_booklet_id=booklet_id,
        )
        if reg_dup.is_duplicate:
            outcome["needs_review"] = True
            existing_reason = outcome.get("review_reason", "")
            dup_msg = f"DUPLICATE REGISTER NO: {reg_dup.reason}"
            outcome["review_reason"] = f"{dup_msg}; {existing_reason}".strip("; ")

    completed = db.complete_booklet(
        booklet_id=booklet_id,
        register_no=reg_no,
        student_name=outcome["student_name"],
        question_marks=outcome["question_marks"],
        computed_total=outcome["computed_total"],
        written_total=outcome["written_total"],
        needs_review=outcome["needs_review"],
        review_reason=outcome["review_reason"],
        raw_ai_json=outcome["raw_ai_json"],
    )
    await hub.broadcast("booklet_completed", completed)
    return completed


@app.post("/api/exams/{exam_id}/booklets/manual")
async def create_manual_booklet(exam_id: str, req: ManualBookletRequest):
    exam = db.get_exam(exam_id)
    if not exam:
        raise HTTPException(status_code=404, detail="Exam not found")
    reg_no = normalize_register_no(req.register_no)
    if not reg_no:
        raise HTTPException(status_code=400, detail="Register number is required")

    booklet = db.start_booklet(exam_id)
    q_list = [q.model_dump() for q in req.question_marks]
    computed_total = round(sum(float(q["marks"]) for q in q_list), 2)

    reg_dup = check_register_duplicate(
        db=db,
        exam_id=exam_id,
        raw_register_no=reg_no,
        current_booklet_id=booklet["id"],
    )
    needs_review = bool(reg_dup.is_duplicate)
    review_reason = f"DUPLICATE REGISTER NO: {reg_dup.reason}" if reg_dup.is_duplicate else ""

    completed = db.complete_booklet(
        booklet_id=booklet["id"],
        register_no=reg_no,
        student_name=req.student_name.strip(),
        question_marks=q_list,
        computed_total=computed_total,
        written_total=computed_total,
        needs_review=needs_review,
        review_reason=review_reason,
        raw_ai_json={"mode": "manual_voice_entry"},
    )
    await hub.broadcast("booklet_completed", completed)
    return completed


@app.put("/api/booklets/{booklet_id}/marks")
async def update_marks(booklet_id: str, req: UpdateMarksRequest):
    updated = db.update_booklet_marks(
        booklet_id=booklet_id,
        register_no=normalize_register_no(req.register_no),
        student_name=req.student_name,
        question_marks=[q.model_dump() for q in req.question_marks],
        resolve_review=req.resolve_review,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Booklet not found")
    await hub.broadcast("booklet_updated", updated)
    return updated


@app.delete("/api/booklets/{booklet_id}")
async def delete_booklet(booklet_id: str):
    booklet = db.get_booklet(booklet_id)
    if not booklet:
        raise HTTPException(status_code=404, detail="Booklet not found")
    folder = SCANS_DIR / booklet["exam_id"] / booklet_id
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    db.delete_booklet(booklet_id)
    await hub.broadcast("booklet_deleted", {"id": booklet_id, "exam_id": booklet["exam_id"]})
    return {"deleted": True, "id": booklet_id}


# ------------------------------------------------------------------
# Retention & Live WebSocket
# ------------------------------------------------------------------
@app.post("/api/retention/run")
async def trigger_retention():
    actions = run_retention_pass(db, scans_dir=SCANS_DIR, reports_dir=REPORTS_DIR)
    return {"actions": actions, "retention_alerts": get_retention_alerts(db)}


@app.websocket("/ws/live")
async def websocket_live(ws: WebSocket):
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        hub.disconnect(ws)
