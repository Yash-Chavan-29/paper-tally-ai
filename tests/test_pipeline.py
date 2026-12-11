"""End-to-end verification tests for PaperTally AI."""

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from core.database import Database
from core.dedup import check_register_duplicate, check_visual_duplicate, normalize_register_no
from core.image_prep import prepare_page_image
from core.mark_extractor import PageIdentityCheck
from core.retention import get_retention_alerts, run_retention_pass
from web import app as web_app


def _make_sharp_sheet(seed_text: str, variant: int = 0, size=(2400, 3200)) -> bytes:
    """Create a high-contrast synthetic exam sheet image with distinct layout per variant."""
    img = Image.new("RGB", size, (250, 250, 245))
    draw = ImageDraw.Draw(img)
    for y in range(150, size[1] - 100, 90):
        draw.line([(80, y), (size[0] - 80, y)], fill=(180, 195, 220), width=3)
    # Distinct large dark ink blocks per variant so dHash separates different pages
    if variant == 0:
        draw.rectangle([(100, 100), (size[0] - 100, 620)], outline=(20, 20, 20), width=12)
        draw.rectangle([(180, 800), (1400, 1400)], fill=(35, 35, 35))
    elif variant == 1:
        draw.rectangle([(900, 1300), (2200, 2700)], fill=(30, 30, 30))
        draw.ellipse([(200, 300), (800, 900)], fill=(190, 25, 25))
    else:
        draw.rectangle([(150, 1700), (2100, 2300)], fill=(25, 25, 25))
        draw.rectangle([(1400, 200), (2200, 900)], fill=(180, 30, 30))
    draw.text((140, 160), f"STUDENT SHEET {seed_text}", fill=(10, 10, 10))
    draw.text((140, 260), "Q1: 4   Q2: 3   Q3: 5", fill=(200, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _make_blurry_sheet() -> bytes:
    img = Image.new("RGB", (800, 1000), (200, 200, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def test_image_prep_compression_and_blur():
    sharp_bytes = _make_sharp_sheet("1RN21CS045")
    prep = prepare_page_image(sharp_bytes)
    assert not prep.is_blurry
    assert max(prep.width, prep.height) <= 1600
    assert len(prep.webp_bytes) <= 200 * 1024
    assert len(prep.dhash) == 16

    blur_prep = prepare_page_image(_make_blurry_sheet())
    assert blur_prep.is_blurry


def test_dedup_visual_and_register_no(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    exam = db.create_exam("IA-1", max_marks=50)
    b1 = db.start_booklet(exam["id"])
    prep = prepare_page_image(_make_sharp_sheet("A"))
    db.add_page(b1["id"], "p1.webp", len(prep.webp_bytes), prep.dhash, prep.blur_score, True)
    db.complete_booklet(
        b1["id"],
        register_no=normalize_register_no("1rn 21-cs 045"),
        student_name="Rahul",
        question_marks=[{"question_label": "Q1", "marks": 4.0}],
        computed_total=4.0,
        written_total=4.0,
        needs_review=False,
        review_reason="",
        raw_ai_json={},
    )

    vis = check_visual_duplicate(db, exam["id"], prep.dhash, b1["id"])
    assert vis.is_duplicate

    b2 = db.start_booklet(exam["id"])
    reg = check_register_duplicate(db, exam["id"], "1RN21CS045", b2["id"])
    assert reg.is_duplicate
    assert reg.matched_student_name == "Rahul"


def test_fastapi_booklet_lifecycle_and_cover_guard(tmp_path: Path, monkeypatch):
    scans_dir = tmp_path / "scans"
    reports_dir = tmp_path / "reports"
    test_db = Database(tmp_path / "api.db")

    monkeypatch.setattr(web_app, "db", test_db)
    monkeypatch.setattr(web_app, "SCANS_DIR", scans_dir)
    monkeypatch.setattr(web_app, "REPORTS_DIR", reports_dir)

    client = TestClient(web_app.app)
    exam = client.post("/api/exams", json={"name": "Midterm", "max_marks": 30}).json()
    booklet = client.post(f"/api/exams/{exam['id']}/booklets/start").json()

    page1_bytes = _make_sharp_sheet("PAGE1_1RN21CS001", variant=0)
    page2_bytes = _make_sharp_sheet("PAGE2_ANSWERS_XYZ", variant=1)

    with patch(
        "web.app.inspect_page_identity",
        return_value=PageIdentityCheck(is_cover_page=True, register_no="1RN21CS001", student_name="Asha"),
    ):
        r1 = client.post(
            f"/api/booklets/{booklet['id']}/pages",
            files={"file": ("p1.jpg", page1_bytes, "image/jpeg")},
        ).json()
        assert r1["accepted"] is True
        assert r1["booklet"]["page_count"] == 1

    # Simulate accidentally scanning a new student's cover page on Page 2
    with patch(
        "web.app.inspect_page_identity",
        return_value=PageIdentityCheck(is_cover_page=True, register_no="1RN21CS002", student_name="Bala"),
    ):
        r_guard = client.post(
            f"/api/booklets/{booklet['id']}/pages",
            files={"file": ("new_cover.jpg", _make_sharp_sheet("COVER2", variant=2), "image/jpeg")},
        ).json()
        assert r_guard["accepted"] is False
        assert r_guard["reason"] == "accidental_new_booklet"

    # Normal Page 2 upload succeeds
    with patch(
        "web.app.inspect_page_identity",
        return_value=PageIdentityCheck(is_cover_page=False),
    ):
        r2 = client.post(
            f"/api/booklets/{booklet['id']}/pages",
            files={"file": ("p2.jpg", page2_bytes, "image/jpeg")},
        ).json()
        assert r2["accepted"] is True
        assert r2["booklet"]["page_count"] == 2

    # Complete booklet with mocked VLM discrepancy -> flagged -> manual verify
    with patch(
        "web.app.extract_booklet_marks",
        return_value={
            "register_no": "1RN21CS001",
            "student_name": "Asha",
            "question_marks": [
                {"question_label": "Q1", "marks": 4.0, "confidence": 0.95, "page_num": 1},
                {"question_label": "Q2", "marks": 5.0, "confidence": 0.92, "page_num": 2},
            ],
            "computed_total": 9.0,
            "written_total": 10.0,
            "needs_review": True,
            "review_reason": "Total mismatch: summed 9.0 vs written 10.0",
            "raw_ai_json": {"ok": True},
        },
    ):
        comp = client.post(f"/api/booklets/{booklet['id']}/complete").json()
        assert comp["status"] == "FLAGGED"
        assert comp["computed_total"] == 9.0

    # Resolve flag via 1-tap edit
    edited = client.put(
        f"/api/booklets/{booklet['id']}/marks",
        json={
            "register_no": "1RN21CS001",
            "student_name": "Asha",
            "question_marks": [
                {"question_label": "Q1", "marks": 7.0},
                {"question_label": "Q2", "marks": 6.0},
            ],
            "resolve_review": True,
        },
    ).json()
    assert edited["status"] == "COMPLETE"
    assert edited["computed_total"] == 13.0

    # Export CSV & XLSX + Finalize exam
    csv_resp = client.get(f"/api/exams/{exam['id']}/export?format=csv")
    assert csv_resp.status_code == 200
    assert "1RN21CS001" in csv_resp.text

    xlsx_resp = client.get(f"/api/exams/{exam['id']}/export?format=xlsx")
    assert xlsx_resp.status_code == 200
    assert len(xlsx_resp.content) > 500

    fin_resp = client.post(f"/api/exams/{exam['id']}/finalize")
    assert fin_resp.status_code == 200
    assert fin_resp.json()["exam"]["status"] == "FINALIZED"

    # Dashboard & mobile HTML + connect-info + analytics render cleanly
    assert client.get("/").status_code == 200
    assert client.get("/mobile").status_code == 200
    conn_info = client.get("/api/connect-info").json()
    assert conn_info["mobile_url"].endswith("/mobile")
    assert "<svg" in conn_info["qr_svg"]

    state_resp = client.get(f"/api/exams/{exam['id']}/state").json()
    assert state_resp["analytics"]["avg_score"] == 13.0
    assert state_resp["analytics"]["pass_count"] == 1

    # Split-last-page workflow: start a 2-page booklet then split page 2 into a new booklet
    b_split = client.post(f"/api/exams/{exam['id']}/booklets/start").json()
    with patch(
        "web.app.inspect_page_identity",
        return_value=PageIdentityCheck(is_cover_page=True, register_no="1RN21CS077", student_name="Meera"),
    ):
        r_s1 = client.post(
            f"/api/booklets/{b_split['id']}/pages",
            files={"file": ("s1.jpg", _make_sharp_sheet("SPLIT_A", variant=0), "image/jpeg")},
            data={"force_duplicate": "true"},
        ).json()
        assert r_s1["accepted"] is True
    with patch(
        "web.app.inspect_page_identity",
        return_value=PageIdentityCheck(is_cover_page=False),
    ):
        client.post(
            f"/api/booklets/{b_split['id']}/pages",
            files={"file": ("s2.jpg", _make_sharp_sheet("SPLIT_B", variant=1), "image/jpeg")},
            data={"force_duplicate": "true"},
        )
    with (
        patch(
            "web.app.inspect_page_identity",
            return_value=PageIdentityCheck(is_cover_page=True, register_no="1RN21CS088", student_name="Neha"),
        ),
        patch(
            "web.app.extract_booklet_marks",
            return_value={
                "register_no": "1RN21CS077",
                "student_name": "Meera",
                "question_marks": [{"question_label": "Q1", "marks": 7.0, "confidence": 0.95}],
                "computed_total": 7.0,
                "written_total": 7.0,
                "needs_review": False,
                "review_reason": "",
                "raw_ai_json": {},
            },
        ),
    ):
        split_res = client.post(f"/api/booklets/{b_split['id']}/split-last-page").json()
        assert split_res["previous_booklet"]["page_count"] == 1
        assert split_res["new_booklet"]["page_count"] == 1
        assert split_res["new_booklet"]["register_no"] == "1RN21CS088"


def test_retention_grace_and_auto_purge(tmp_path: Path):
    db = Database(tmp_path / "ret.db")
    scans_dir = tmp_path / "scans"
    reports_dir = tmp_path / "reports"

    ex = db.create_exam("Unfinalized Exam", max_marks=50)
    b = db.start_booklet(ex["id"])
    img_dir = scans_dir / ex["id"] / b["id"]
    img_dir.mkdir(parents=True, exist_ok=True)
    img_file = img_dir / "page_01.webp"
    img_file.write_bytes(b"fake-webp")
    db.add_page(b["id"], str(img_file), 9, "0123456789abcdef", 100.0, True)
    db.complete_booklet(
        b["id"], "1RN21CS099", "Kiran", [{"question_label": "Q1", "marks": 8.0}], 8.0, 8.0, False, "", {}
    )

    # 1. Idle deadline passed -> should grant grace period, NOT delete photos yet
    future_1 = datetime.now(timezone.utc) + timedelta(days=20)
    res1 = run_retention_pass(db, scans_dir=scans_dir, reports_dir=reports_dir, now=future_1)
    assert ex["id"] in res1["grace_extended"]
    assert img_file.exists()
    assert len(get_retention_alerts(db)) == 1

    # 2. Grace deadline also passed -> auto-generate report, delete photos, keep DB records
    future_2 = datetime.now(timezone.utc) + timedelta(days=30)
    res2 = run_retention_pass(db, scans_dir=scans_dir, reports_dir=reports_dir, now=future_2)
    assert ex["id"] in res2["purged"]
    assert not img_file.exists()

    updated_ex = db.get_exam(ex["id"])
    assert updated_ex is not None
    assert updated_ex["photos_purged"] == 1
    assert Path(updated_ex["report_path"]).is_file()
    assert db.get_booklet(b["id"])["computed_total"] == 8.0
