# PaperTally AI

<p align="center">
  <img src="web/static/assets/hero_studio.png" alt="PaperTally AI Overhead Exam Booklet Grading" width="760px" style="border-radius: 12px;" />
</p>

**PaperTally AI** is a teacher answer-booklet counting, verification, and record-keeping station built with **FastAPI**, **SQLite**, **adaptive WebP compression**, and **Gemini 2.5 Flash** structured mark extraction.

Designed specifically for lecturers grading 4–6 page physical answer booklets in batches of 80–100 papers, it replaces manual mark counting with RAM-only phone capture, strict per-student booklet session locking, duplicate prevention, 1-tap side-by-side verification, and automated photo retention cleanup.

---

## Key Features
- **RAM-Only Phone Camera Capture (`/mobile`):** Captures rear-camera stills onto an offscreen HTML5 `<canvas>` in browser RAM and streams WebP blobs straight to FastAPI—zero photos saved to the phone gallery. Also supports **Hands-Free Desk Stand Mode** (auto-snaps after a page flip settles) and **IP Webcam** (`/shot.jpg`).
- **Booklet Session ID & Mix-Up Guard:** Pins Pages `1..6` to one student's `booklet_session_id` until **Booklet Completed** is clicked, detects accidental cover pages while a booklet is open, and provides a 1-tap **Split** action to move an accidentally attached page into a new booklet.
- **Two-Layer Deduplication:** Perceptual 64-bit `dHash` blocks double-scanned pages, and normalized `Register No` checks prevent duplicate student entries within an exam.
- **Mathematically Bounded Storage (~25× Smaller):** Resizes long edge to `1600px` and encodes adaptive WebP (`<= 200 KB/page`), shrinking a 100-booklet (600-page) batch from ~2.7 GB down to <= 108 MB.
- **Structured VLM Mark Tallying & Review Workbench:** Sends all pages of a completed booklet to Gemini Flash (`temperature=0.0` + strict JSON schema), ignores struck-through digits, flags `computed_total != written_total` discrepancies, and provides a click-to-zoom (`1.75×`) verification modal with Dark (default) and Light modes.
- **Excel / CSV Export & Retention Daemon:** Exports formatted `.xlsx` / `.csv` mark sheets and automatically purges raw page images after verification (or after an extra grace period for unfinalized batches) while preserving all database records and reports.

---

## Quickstart
1. Copy `.env.example` to `.env` and add your `GEMINI_API_KEY`.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Launch the station:
   ```bash
   python run.py
   ```
4. Open `http://127.0.0.1:8000/` on your laptop, or click **Open Scanner** to scan the live HTTPS QR code (`ngrok` / `cloudflared`) from your phone.

---

## Testing
```bash
pytest -v
```
