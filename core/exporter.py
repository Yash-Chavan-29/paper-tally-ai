"""Excel (.xlsx) and CSV mark-sheet exporter."""

import csv
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.config import REPORTS_DIR
from core.database import Database


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip())
    return cleaned.strip("_") or "exam"


def _collect_question_columns(booklets: List[Dict[str, Any]]) -> List[str]:
    seen: List[str] = []
    for b in booklets:
        for q in b.get("question_marks", []):
            lbl = str(q.get("question_label", "")).strip()
            if lbl and lbl not in seen:
                seen.append(lbl)
    return seen


def export_exam_reports(
    db: Database,
    exam_id: str,
    reports_dir: Path = REPORTS_DIR,
) -> Tuple[Path, Path]:
    """Generate both CSV and formatted XLSX (if openpyxl installed) reports for an exam."""
    exam = db.get_exam(exam_id)
    if not exam:
        raise ValueError(f"Exam {exam_id} not found")

    reports_dir.mkdir(parents=True, exist_ok=True)
    booklets = [b for b in db.list_booklets(exam_id) if b["status"] != "OPEN"]
    booklets.sort(key=lambda b: (b.get("register_no") or "ZZZ", b.get("created_at") or ""))
    q_cols = _collect_question_columns(booklets)

    base_name = f"{exam_id}_{_safe_filename(exam['name'])}"
    csv_path = reports_dir / f"{base_name}.csv"
    xlsx_path = reports_dir / f"{base_name}.xlsx"

    headers = [
        "Register No",
        "Student Name",
        "Pages",
        *q_cols,
        "Computed Total",
        "Written Total",
        "Max Marks",
        "Status",
        "Review Notes",
        "Completed At",
    ]

    rows: List[List[Any]] = []
    for b in booklets:
        mark_map = {
            str(q["question_label"]): q["marks"] for q in b.get("question_marks", [])
        }
        rows.append(
            [
                b.get("register_no") or "",
                b.get("student_name") or "",
                b.get("page_count", 0),
                *[mark_map.get(col, "") for col in q_cols],
                b.get("computed_total", 0.0),
                b.get("written_total") if b.get("written_total") is not None else "",
                exam.get("max_marks", 50.0),
                b.get("status", ""),
                b.get("review_reason") or "",
                b.get("completed_at") or "",
            ]
        )

    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = "Marks Sheet"

        ws.append([f"{exam['name']} ({exam.get('subject') or 'Exam'}) — Max Marks: {exam['max_marks']}"])
        ws["A1"].font = Font(bold=True, size=13)
        ws.append([])
        ws.append(headers)

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        for cell in ws[3]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        warn_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
        for r in rows:
            ws.append(r)
            if r[headers.index("Status")] == "FLAGGED":
                for cell in ws[ws.max_row]:
                    cell.fill = warn_fill

        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=8)
            col_letter = col[0].column_letter
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 36)

        wb.save(xlsx_path)
    except ImportError:
        # Fallback if openpyxl is not yet installed
        xlsx_path = csv_path

    return xlsx_path, csv_path
