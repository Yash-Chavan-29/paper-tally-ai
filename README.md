# PaperTally AI

<p align="center">
  <img src="docs/overview_walkthrough.gif" alt="PaperTally AI Walkthrough" width="840px" style="border-radius: 12px;" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13-blue.svg" alt="Python 3.13"/>
  <img src="https://img.shields.io/badge/FastAPI-Production%20Ready-009688.svg?logo=fastapi" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Gemini-2.5%20Flash-8E75B2.svg?logo=googlegemini" alt="Gemini 2.5 Flash"/>
  <img src="https://img.shields.io/badge/Pytest-4%2F4%20Passing-22c55e.svg" alt="Tests Passing"/>
</p>

**PaperTally AI** is a teacher answer-booklet counting, verification, and record-keeping station built with **FastAPI**, **SQLite**, **adaptive WebP compression**, and **Gemini 2.5 Flash** structured mark extraction.

Designed specifically for lecturers grading **4–6 page physical answer booklets** in batches of **80–100 papers**, it replaces manual mark counting with RAM-only phone capture, strict per-student booklet session locking, duplicate prevention, 1-tap side-by-side verification, and automated photo retention cleanup.

---

## Live Interface Snapshots

<table align="center" width="100%">
  <tr>
    <td width="65%" align="center">
      <b>Studio Dashboard (Dark Mode Default + Light Mode Toggle)</b><br/><br/>
      <img src="docs/screenshots/01_overview.png" alt="PaperTally Studio Overview" width="100%" style="border-radius: 8px;" />
    </td>
    <td width="35%" align="center">
      <b>Mobile RAM-Only Scanner</b><br/><br/>
      <img src="docs/screenshots/03_mobile_scanner.png" alt="PaperTally Mobile Scanner" width="100%" style="border-radius: 8px;" />
    </td>
  </tr>
  <tr>
    <td align="center">
      <b>Booklet Stack Capture (4–6 Pages / Student)</b><br/><br/>
      <img src="web/static/assets/detail_stack.png" alt="4-Page Booklet Stack" width="100%" style="border-radius: 8px;" />
    </td>
    <td align="center">
      <b>Red-Pen Margin Mark Extraction</b><br/><br/>
      <img src="web/static/assets/detail_marks.png" alt="Red-Ink Margin Marks" width="100%" style="border-radius: 8px;" />
    </td>
  </tr>
</table>

---

## Architecture & Session State Flow

```mermaid
flowchart TD
    A["Phone Camera (/mobile Canvas RAM or IP Webcam /shot.jpg)"] -->|"Direct WebP Upload (0 bytes on phone)"| B["Sharpness & Adaptive WebP Prep (1600px, <=200 KB)"]
    B --> C{"Duplicate / Cover Guard"}
    C -->|"Blurry / dHash Match / New Cover Page"| D["Instant Audio Alert + 1-Tap Split / Retake"]
    C -->|"Valid Page 1..6"| E["Append to booklet_session_id"]
    E -->|"Tap 'Booklet Completed'"| F["Gemini 2.5 Flash Structured Tally (Temp 0.0)"]
    F --> G["SQLite Records + Review Workbench + .xlsx/.csv Export"]
    G --> H["Retention Daemon: Purge Photos After Verification / Grace Window"]
```

---

## Key Features
- **RAM-Only Phone Camera Capture (`/mobile`):** Captures rear-camera stills onto an offscreen HTML5 `<canvas>` in browser RAM and streams WebP blobs straight to FastAPI—zero photos saved to the phone gallery. Includes **Hands-Free Desk Stand Mode** (auto-snaps after a page flip settles) and **IP Webcam** (`/shot.jpg`).
- **Booklet Session ID & Mix-Up Guard:** Pins Pages `1..6` to one student's `booklet_session_id` until **Booklet Completed** is clicked, detects accidental cover pages while a booklet is open, and provides a 1-tap **Split** action (`POST /api/booklets/{id}/split-last-page`) to move an accidentally attached page into a new booklet.
- **Two-Layer Deduplication:** Perceptual 64-bit `dHash` blocks double-scanned pages, and normalized `Register No` checks prevent duplicate student entries within an exam.
- **Mathematically Bounded Storage (~25× Smaller):** Resizes long edge to `1600px` and encodes adaptive WebP (`<= 200 KB/page`), shrinking a 100-booklet (600-page) batch from **~2.7 GB** down to **<= 108 MB**.
- **Automated Retention & Grace-Period Daemon:** Purges raw images after `FINALIZED_VERIFY_DAYS` (or grants `+UNFINALIZED_GRACE_DAYS` with a dashboard warning before auto-generating the final `.xlsx`/`.csv` report and deleting photos).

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
4. Open `http://127.0.0.1:8000/` on your laptop, or click **Scan Paper** to scan the live HTTPS QR code (`ngrok` / `cloudflared`) from your phone.

---

## Testing
```bash
pytest -v
```
