"""SQLite persistence layer for exams, booklet sessions, pages, and marks."""

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.config import (
    DB_PATH,
    DEFAULT_EXPECTED_PAGES,
    FINALIZED_VERIFY_DAYS,
    UNFINALIZED_GRACE_DAYS,
    UNFINALIZED_IDLE_DAYS,
)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def future_iso(days: int, from_iso: Optional[str] = None) -> str:
    """Return an ISO-8601 UTC timestamp offset by `days`."""
    base = datetime.fromisoformat(from_iso) if from_iso else datetime.now(timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    return (base + timedelta(days=days)).replace(microsecond=0).isoformat()


class Database:
    """Thread-safe SQLite storage manager for PaperTally AI."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS exams (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    subject TEXT DEFAULT '',
                    max_marks REAL NOT NULL DEFAULT 80.0,
                    expected_pages INTEGER NOT NULL DEFAULT 10,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    created_at TEXT NOT NULL,
                    finalized_at TEXT,
                    purge_at TEXT,
                    grace_extended INTEGER NOT NULL DEFAULT 0,
                    photos_purged INTEGER NOT NULL DEFAULT 0,
                    report_path TEXT,
                    question_paper_json TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS booklets (
                    id TEXT PRIMARY KEY,
                    exam_id TEXT NOT NULL,
                    register_no TEXT DEFAULT '',
                    student_name TEXT DEFAULT '',
                    page_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    computed_total REAL NOT NULL DEFAULT 0.0,
                    written_total REAL,
                    needs_review INTEGER NOT NULL DEFAULT 0,
                    review_reason TEXT DEFAULT '',
                    raw_ai_json TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    completed_at TEXT,
                    FOREIGN KEY (exam_id) REFERENCES exams(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS pages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    booklet_id TEXT NOT NULL,
                    page_num INTEGER NOT NULL,
                    file_path TEXT,
                    file_size_bytes INTEGER NOT NULL DEFAULT 0,
                    dhash TEXT NOT NULL,
                    blur_score REAL NOT NULL DEFAULT 0.0,
                    is_cover_like INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (booklet_id) REFERENCES booklets(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS question_marks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    booklet_id TEXT NOT NULL,
                    question_label TEXT NOT NULL,
                    marks REAL NOT NULL DEFAULT 0.0,
                    max_marks REAL,
                    confidence REAL NOT NULL DEFAULT 1.0,
                    page_num INTEGER,
                    FOREIGN KEY (booklet_id) REFERENCES booklets(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_booklets_exam_reg
                    ON booklets(exam_id, register_no);
                CREATE INDEX IF NOT EXISTS idx_pages_booklet
                    ON pages(booklet_id, page_num);
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(exams)").fetchall()}
            if "question_paper_json" not in cols:
                conn.execute("ALTER TABLE exams ADD COLUMN question_paper_json TEXT DEFAULT ''")

    # ------------------------------------------------------------------
    # Exams
    # ------------------------------------------------------------------
    def create_exam(
        self,
        name: str,
        subject: str = "Hindi",
        max_marks: float = 80.0,
        expected_pages: int = DEFAULT_EXPECTED_PAGES,
    ) -> Dict[str, Any]:
        exam_id = f"EXM-{uuid.uuid4().hex[:8].upper()}"
        now = utc_now_iso()
        purge_at = future_iso(UNFINALIZED_IDLE_DAYS, now)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO exams (id, name, subject, max_marks, expected_pages, status, created_at, purge_at)
                VALUES (?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
                """,
                (exam_id, name.strip(), subject.strip(), float(max_marks), int(expected_pages), now, purge_at),
            )
        return self.get_exam(exam_id)  # type: ignore[return-value]

    def get_exam(self, exam_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM exams WHERE id = ?", (exam_id,)).fetchone()
            return dict(row) if row else None

    def list_exams(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT e.*,
                       (SELECT COUNT(*) FROM booklets b WHERE b.exam_id = e.id AND b.status != 'OPEN') AS completed_booklets,
                       (SELECT COUNT(*) FROM booklets b WHERE b.exam_id = e.id AND b.needs_review = 1) AS flagged_booklets,
                       (SELECT COALESCE(SUM(p.file_size_bytes), 0)
                          FROM pages p JOIN booklets b ON p.booklet_id = b.id
                         WHERE b.exam_id = e.id AND p.file_path IS NOT NULL) AS storage_bytes
                FROM exams e
                ORDER BY e.created_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def save_question_paper(self, exam_id: str, rubric: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE exams SET question_paper_json = ? WHERE id = ?",
                (json.dumps(rubric, ensure_ascii=False), exam_id),
            )
        return self.get_exam(exam_id)

    def get_or_create_default_exam(self) -> Dict[str, Any]:
        exams = self.list_exams()
        for ex in exams:
            if ex["status"] == "ACTIVE":
                return ex
        if exams:
            return exams[0]
        return self.create_exam(name="Hindi Exam — 80 Marks", subject="Hindi", max_marks=80.0)

    def finalize_exam(self, exam_id: str, report_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
        now = utc_now_iso()
        purge_at = future_iso(FINALIZED_VERIFY_DAYS, now)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE exams
                   SET status = 'FINALIZED',
                       finalized_at = ?,
                       purge_at = ?,
                       report_path = COALESCE(?, report_path)
                 WHERE id = ?
                """,
                (now, purge_at, report_path, exam_id),
            )
        return self.get_exam(exam_id)

    def extend_exam_grace(self, exam_id: str, extra_days: int = UNFINALIZED_GRACE_DAYS) -> Optional[Dict[str, Any]]:
        new_purge = future_iso(extra_days)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE exams
                   SET grace_extended = 1,
                       purge_at = ?
                 WHERE id = ?
                """,
                (new_purge, exam_id),
            )
        return self.get_exam(exam_id)

    def mark_exam_purged(self, exam_id: str, report_path: Optional[str] = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE exams
                   SET photos_purged = 1,
                       report_path = COALESCE(?, report_path)
                 WHERE id = ?
                """,
                (report_path, exam_id),
            )
            conn.execute(
                """
                UPDATE pages
                   SET file_path = NULL,
                       file_size_bytes = 0
                 WHERE booklet_id IN (SELECT id FROM booklets WHERE exam_id = ?)
                """,
                (exam_id,),
            )

    # ------------------------------------------------------------------
    # Booklets & Pages
    # ------------------------------------------------------------------
    def start_booklet(self, exam_id: str) -> Dict[str, Any]:
        booklet_id = f"BKT-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO booklets (id, exam_id, status, created_at)
                VALUES (?, ?, 'OPEN', ?)
                """,
                (booklet_id, exam_id, now),
            )
        return self.get_booklet(booklet_id)  # type: ignore[return-value]

    def get_open_booklet(self, exam_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM booklets
                 WHERE exam_id = ? AND status = 'OPEN'
                 ORDER BY created_at DESC LIMIT 1
                """,
                (exam_id,),
            ).fetchone()
            return self.get_booklet(row["id"]) if row else None

    def get_booklet(self, booklet_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM booklets WHERE id = ?", (booklet_id,)).fetchone()
            if not row:
                return None
            booklet = dict(row)
            pages = conn.execute(
                "SELECT * FROM pages WHERE booklet_id = ? ORDER BY page_num ASC",
                (booklet_id,),
            ).fetchall()
            marks = conn.execute(
                "SELECT * FROM question_marks WHERE booklet_id = ? ORDER BY id ASC",
                (booklet_id,),
            ).fetchall()
            booklet["pages"] = [dict(p) for p in pages]
            booklet["question_marks"] = [dict(m) for m in marks]
            return booklet

    def list_booklets(self, exam_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM booklets
                 WHERE exam_id = ?
                 ORDER BY created_at DESC
                """,
                (exam_id,),
            ).fetchall()
            result = []
            for r in rows:
                b = dict(r)
                marks = conn.execute(
                    "SELECT * FROM question_marks WHERE booklet_id = ? ORDER BY id ASC",
                    (b["id"],),
                ).fetchall()
                pages = conn.execute(
                    "SELECT id, page_num, file_path, file_size_bytes, blur_score FROM pages WHERE booklet_id = ? ORDER BY page_num ASC",
                    (b["id"],),
                ).fetchall()
                b["question_marks"] = [dict(m) for m in marks]
                b["pages"] = [dict(p) for p in pages]
                result.append(b)
            return result

    def add_page(
        self,
        booklet_id: str,
        file_path: str,
        file_size_bytes: int,
        dhash: str,
        blur_score: float,
        is_cover_like: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(page_num), 0) AS max_p FROM pages WHERE booklet_id = ?",
                (booklet_id,),
            ).fetchone()
            next_num = int(row["max_p"]) + 1
            cur = conn.execute(
                """
                INSERT INTO pages (booklet_id, page_num, file_path, file_size_bytes, dhash, blur_score, is_cover_like, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (booklet_id, next_num, file_path, int(file_size_bytes), dhash, float(blur_score), int(is_cover_like), now),
            )
            conn.execute(
                "UPDATE booklets SET page_count = ? WHERE id = ?",
                (next_num, booklet_id),
            )
            page_row = conn.execute("SELECT * FROM pages WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(page_row)

    def update_booklet_identity(
        self, booklet_id: str, register_no: str, student_name: str
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE booklets
                   SET register_no = COALESCE(NULLIF(?, ''), register_no),
                       student_name = COALESCE(NULLIF(?, ''), student_name)
                 WHERE id = ?
                """,
                (register_no.strip().upper(), student_name.strip(), booklet_id),
            )

    def pop_last_page(self, booklet_id: str) -> Optional[Dict[str, Any]]:
        """Remove and return the last page of a booklet (for Split/Undo)."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pages WHERE booklet_id = ? ORDER BY page_num DESC LIMIT 1",
                (booklet_id,),
            ).fetchone()
            if not row:
                return None
            page = dict(row)
            conn.execute("DELETE FROM pages WHERE id = ?", (page["id"],))
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM pages WHERE booklet_id = ?", (booklet_id,)
            ).fetchone()
            conn.execute(
                "UPDATE booklets SET page_count = ? WHERE id = ?",
                (int(count_row["cnt"]), booklet_id),
            )
            return page

    def move_last_page(
        self, from_booklet_id: str, to_booklet_id: str, new_file_path: str
    ) -> Optional[Dict[str, Any]]:
        """Move the last page of `from_booklet_id` to become Page 1 of `to_booklet_id`."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM pages WHERE booklet_id = ? ORDER BY page_num DESC LIMIT 1",
                (from_booklet_id,),
            ).fetchone()
            if not row:
                return None
            page_id = row["id"]
            conn.execute(
                """
                UPDATE pages
                   SET booklet_id = ?, page_num = 1, file_path = ?
                 WHERE id = ?
                """,
                (to_booklet_id, new_file_path, page_id),
            )
            for bid in (from_booklet_id, to_booklet_id):
                cnt = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM pages WHERE booklet_id = ?", (bid,)
                ).fetchone()["cnt"]
                conn.execute(
                    "UPDATE booklets SET page_count = ? WHERE id = ?", (int(cnt), bid)
                )
            updated = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
            return dict(updated) if updated else None

    def delete_booklet(self, booklet_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM booklets WHERE id = ?", (booklet_id,))

    def complete_booklet(
        self,
        booklet_id: str,
        register_no: str,
        student_name: str,
        question_marks: List[Dict[str, Any]],
        computed_total: float,
        written_total: Optional[float],
        needs_review: bool,
        review_reason: str,
        raw_ai_json: Dict[str, Any],
    ) -> Dict[str, Any]:
        now = utc_now_iso()
        status = "FLAGGED" if needs_review else "COMPLETE"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE booklets
                   SET register_no = ?,
                       student_name = ?,
                       status = ?,
                       computed_total = ?,
                       written_total = ?,
                       needs_review = ?,
                       review_reason = ?,
                       raw_ai_json = ?,
                       completed_at = ?
                 WHERE id = ?
                """,
                (
                    register_no.strip().upper(),
                    student_name.strip(),
                    status,
                    float(computed_total),
                    float(written_total) if written_total is not None else None,
                    int(needs_review),
                    review_reason,
                    json.dumps(raw_ai_json),
                    now,
                    booklet_id,
                ),
            )
            conn.execute("DELETE FROM question_marks WHERE booklet_id = ?", (booklet_id,))
            for q in question_marks:
                conn.execute(
                    """
                    INSERT INTO question_marks (booklet_id, question_label, marks, max_marks, confidence, page_num)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        booklet_id,
                        str(q.get("question_label", "Q?")),
                        float(q.get("marks", 0.0)),
                        float(q["max_marks"]) if q.get("max_marks") is not None else None,
                        float(q.get("confidence", 1.0)),
                        int(q["page_num"]) if q.get("page_num") is not None else None,
                    ),
                )
        return self.get_booklet(booklet_id)  # type: ignore[return-value]

    def update_booklet_marks(
        self,
        booklet_id: str,
        register_no: str,
        student_name: str,
        question_marks: List[Dict[str, Any]],
        resolve_review: bool = True,
    ) -> Optional[Dict[str, Any]]:
        computed_total = round(sum(float(q.get("marks", 0.0)) for q in question_marks), 2)
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM booklets WHERE id = ?", (booklet_id,)).fetchone()
            if not row:
                return None
            new_status = "COMPLETE" if resolve_review else row["status"]
            new_review = 0 if resolve_review else row["needs_review"]
            new_reason = "" if resolve_review else row["review_reason"]
            conn.execute(
                """
                UPDATE booklets
                   SET register_no = ?,
                       student_name = ?,
                       computed_total = ?,
                       status = ?,
                       needs_review = ?,
                       review_reason = ?
                 WHERE id = ?
                """,
                (
                    register_no.strip().upper(),
                    student_name.strip(),
                    computed_total,
                    new_status,
                    new_review,
                    new_reason,
                    booklet_id,
                ),
            )
            conn.execute("DELETE FROM question_marks WHERE booklet_id = ?", (booklet_id,))
            for q in question_marks:
                conn.execute(
                    """
                    INSERT INTO question_marks (booklet_id, question_label, marks, max_marks, confidence, page_num)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        booklet_id,
                        str(q.get("question_label", "Q?")),
                        float(q.get("marks", 0.0)),
                        float(q["max_marks"]) if q.get("max_marks") is not None else None,
                        1.0,
                        int(q["page_num"]) if q.get("page_num") is not None else None,
                    ),
                )
        return self.get_booklet(booklet_id)

    # ------------------------------------------------------------------
    # Deduplication Lookups
    # ------------------------------------------------------------------
    def find_booklet_by_register_no(
        self, exam_id: str, register_no: str, exclude_booklet_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        norm = register_no.strip().upper()
        if not norm:
            return None
        with self._lock, self._connect() as conn:
            if exclude_booklet_id:
                row = conn.execute(
                    """
                    SELECT * FROM booklets
                     WHERE exam_id = ? AND register_no = ? AND id != ?
                     ORDER BY created_at DESC LIMIT 1
                    """,
                    (exam_id, norm, exclude_booklet_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM booklets
                     WHERE exam_id = ? AND register_no = ?
                     ORDER BY created_at DESC LIMIT 1
                    """,
                    (exam_id, norm),
                ).fetchone()
            return dict(row) if row else None

    def get_recent_page_hashes(self, exam_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.id, p.booklet_id, p.page_num, p.dhash, b.register_no, b.student_name
                  FROM pages p
                  JOIN booklets b ON p.booklet_id = b.id
                 WHERE b.exam_id = ?
                 ORDER BY p.id DESC
                 LIMIT ?
                """,
                (exam_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]
