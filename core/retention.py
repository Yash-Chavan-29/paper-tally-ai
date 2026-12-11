"""Automated retention & grace-period photo cleanup daemon."""

import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.config import REPORTS_DIR, SCANS_DIR, UNFINALIZED_GRACE_DAYS
from core.database import Database
from core.exporter import export_exam_reports

logger = logging.getLogger(__name__)


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def run_retention_pass(
    db: Database,
    scans_dir: Path = SCANS_DIR,
    reports_dir: Path = REPORTS_DIR,
    now: datetime | None = None,
) -> Dict[str, Any]:
    """
    Enforce storage retention policy across all exams:
    - FINALIZED exams past `purge_at`: ensure report exists, delete raw photos, keep DB records.
    - ACTIVE (unfinalized) exams past `purge_at`:
        * First time (`grace_extended == 0`): grant extra `UNFINALIZED_GRACE_DAYS` grace period.
        * After grace expires (`grace_extended == 1`): auto-generate report, delete photos, keep DB records.
    """
    current = now or datetime.now(timezone.utc)
    actions: Dict[str, List[str]] = {"purged": [], "grace_extended": []}

    for exam in db.list_exams():
        if exam.get("photos_purged"):
            continue
        purge_at_str = exam.get("purge_at")
        if not purge_at_str:
            continue

        purge_at = _parse_iso(purge_at_str)
        if current < purge_at:
            continue

        exam_id = exam["id"]
        if exam["status"] == "FINALIZED":
            report_path = exam.get("report_path")
            if not report_path or not Path(report_path).is_file():
                xlsx_p, _ = export_exam_reports(db, exam_id, reports_dir=reports_dir)
                report_path = str(xlsx_p)
            _delete_exam_photos(scans_dir, exam_id)
            db.mark_exam_purged(exam_id, report_path=report_path)
            actions["purged"].append(exam_id)
            logger.info("Purged finalized exam photos for %s; report kept at %s", exam_id, report_path)
        else:
            if not exam.get("grace_extended"):
                db.extend_exam_grace(exam_id, extra_days=UNFINALIZED_GRACE_DAYS)
                actions["grace_extended"].append(exam_id)
                logger.warning(
                    "Exam %s is unfinalized past idle deadline; granted +%d grace days.",
                    exam_id,
                    UNFINALIZED_GRACE_DAYS,
                )
            else:
                xlsx_p, _ = export_exam_reports(db, exam_id, reports_dir=reports_dir)
                _delete_exam_photos(scans_dir, exam_id)
                db.mark_exam_purged(exam_id, report_path=str(xlsx_p))
                actions["purged"].append(exam_id)
                logger.info(
                    "Grace expired for unfinalized exam %s; auto-saved report %s and purged photos.",
                    exam_id,
                    xlsx_p,
                )

    return actions


def _delete_exam_photos(scans_dir: Path, exam_id: str) -> None:
    target = scans_dir / exam_id
    if target.exists() and target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def get_retention_alerts(db: Database) -> List[Dict[str, Any]]:
    """Return active warnings for exams in grace period or nearing photo purge."""
    alerts: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for exam in db.list_exams():
        if exam.get("photos_purged"):
            continue
        if exam.get("grace_extended") and exam["status"] != "FINALIZED":
            purge_at = exam.get("purge_at") or ""
            days_left = 0
            if purge_at:
                days_left = max(0, (_parse_iso(purge_at) - now).days)
            alerts.append(
                {
                    "exam_id": exam["id"],
                    "exam_name": exam["name"],
                    "level": "warning",
                    "message": (
                        f"'{exam['name']}' is still unfinalized. Grace period active: "
                        f"photos will be auto-purged in ~{days_left} day(s) while keeping the report."
                    ),
                }
            )
    return alerts
