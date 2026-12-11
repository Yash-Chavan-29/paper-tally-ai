"""Two-layer deduplication: visual perceptual dHash + normalized Register Number."""

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

from core.config import DHASH_MAX_DISTANCE
from core.database import Database


@dataclass
class DuplicateCheckResult:
    """Outcome of checking a page or register number for duplicates."""

    is_duplicate: bool
    reason: str = ""
    matched_booklet_id: Optional[str] = None
    matched_page_num: Optional[int] = None
    matched_register_no: str = ""
    matched_student_name: str = ""
    distance: Optional[int] = None


def normalize_register_no(raw: str) -> str:
    """Normalize a student register/USN identifier for reliable comparison."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    return cleaned.upper()


def hamming_distance_hex(hex_a: str, hex_b: str) -> int:
    """Compute bit-level Hamming distance between two 16-char hex dHashes."""
    if not hex_a or not hex_b or len(hex_a) != len(hex_b):
        return 64
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def check_visual_duplicate(
    db: Database,
    exam_id: str,
    incoming_dhash: str,
    current_booklet_id: str,
    max_distance: int = DHASH_MAX_DISTANCE,
) -> DuplicateCheckResult:
    """Check if an incoming page visually matches a recently scanned page in the exam."""
    recent = db.get_recent_page_hashes(exam_id, limit=150)
    best_match: Optional[Dict[str, Any]] = None
    best_dist = 65

    for item in recent:
        dist = hamming_distance_hex(incoming_dhash, item["dhash"])
        if dist <= max_distance and dist < best_dist:
            best_dist = dist
            best_match = item

    if best_match is None:
        return DuplicateCheckResult(is_duplicate=False)

    same_booklet = best_match["booklet_id"] == current_booklet_id
    if same_booklet:
        reason = (
            f"Duplicate of Page {best_match['page_num']} in the current booklet "
            f"(visual similarity distance={best_dist})."
        )
    else:
        reg = best_match.get("register_no") or best_match["booklet_id"]
        reason = (
            f"This page looks identical to Page {best_match['page_num']} "
            f"already scanned for {reg}."
        )

    return DuplicateCheckResult(
        is_duplicate=True,
        reason=reason,
        matched_booklet_id=best_match["booklet_id"],
        matched_page_num=best_match["page_num"],
        matched_register_no=best_match.get("register_no") or "",
        matched_student_name=best_match.get("student_name") or "",
        distance=best_dist,
    )


def check_register_duplicate(
    db: Database,
    exam_id: str,
    raw_register_no: str,
    current_booklet_id: Optional[str] = None,
) -> DuplicateCheckResult:
    """Check if the student's normalized register number already exists in this exam."""
    norm = normalize_register_no(raw_register_no)
    if not norm:
        return DuplicateCheckResult(is_duplicate=False)

    existing = db.find_booklet_by_register_no(
        exam_id=exam_id,
        register_no=norm,
        exclude_booklet_id=current_booklet_id,
    )
    if not existing:
        return DuplicateCheckResult(is_duplicate=False)

    return DuplicateCheckResult(
        is_duplicate=True,
        reason=(
            f"Register No. {norm} ({existing.get('student_name') or 'Unknown'}) "
            f"was already scanned (Total: {existing.get('computed_total', 0)})."
        ),
        matched_booklet_id=existing["id"],
        matched_register_no=norm,
        matched_student_name=existing.get("student_name") or "",
    )
