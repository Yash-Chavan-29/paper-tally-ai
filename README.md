# PaperTally AI

<p align="center">
  <img src="docs/overview_walkthrough.gif" alt="PaperTally AI Walkthrough" width="860px" style="border-radius: 12px;" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13-blue.svg" alt="Python 3.13"/>
  <img src="https://img.shields.io/badge/FastAPI-Production%20Ready-009688.svg?logo=fastapi" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Gemini-2.5%20Flash-8E75B2.svg?logo=googlegemini" alt="Gemini 2.5 Flash"/>
  <img src="https://img.shields.io/badge/Pytest-4%2F4%20Passing-22c55e.svg" alt="Tests Passing"/>
</p>

**PaperTally AI** is a teacher answer-booklet counting, verification, and record-keeping station built with **FastAPI**, **SQLite**, **adaptive WebP compression**, and **Gemini 2.5 Flash** structured mark extraction.

Designed specifically for lecturers grading **8–12+ page Hindi & English answer booklets** (80 marks) in batches of **80–100 papers**, it replaces manual mark counting with RAM-only phone capture, strict per-student booklet session locking, duplicate & subtotal guards, 1-tap side-by-side verification, and automated photo retention cleanup.

---

## Live Interface Snapshots (Dark & Light Modes)

<table align="center" width="100%">
  <tr>
    <td width="50%" align="center">
      <b>Studio Overview — Dark Mode (Default)</b><br/><br/>
      <img src="docs/screenshots/01_overview.png" alt="PaperTally Overview Dark Mode" width="100%" style="border-radius: 8px;" />
    </td>
    <td width="50%" align="center">
      <b>Studio Overview — Light Mode</b><br/><br/>
      <img src="docs/screenshots/02_overview_light.png" alt="PaperTally Overview Light Mode" width="100%" style="border-radius: 8px;" />
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <b>Live Grading Workbench — Dark Mode</b><br/><br/>
      <img src="docs/screenshots/04_workbench_dark.png" alt="PaperTally Workbench Dark Mode" width="100%" style="border-radius: 8px;" />
    </td>
    <td width="50%" align="center">
      <b>Live Grading Workbench — Light Mode</b><br/><br/>
      <img src="docs/screenshots/05_workbench_light.png" alt="PaperTally Workbench Light Mode" width="100%" style="border-radius: 8px;" />
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center">
      <b>Zero-Scroll Mobile RAM Scanner (Booklet &amp; Q-Paper Modes)</b><br/><br/>
      <img src="docs/screenshots/03_mobile_scanner.png" alt="PaperTally Mobile Scanner" width="320px" style="border-radius: 12px;" />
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
    C -->|"Valid Page 1..12+"| E["Append to booklet_session_id"]
    E -->|"Tap 'Done'"| F["Parallel 3-Page Chunked Gemini 2.5 Flash + Subtotal Filter"]
    F --> G["SQLite Records + Review Workbench + .xlsx/.csv Export"]
    G --> H["Retention Daemon: Purge Photos After Verification / Grace Window"]
```

---

## Key Features
- **RAM-Only Phone Camera Capture (`/mobile`):** Full-screen `100dvh` zero-scroll camera UI that captures rear-camera stills onto an offscreen `<canvas>` in browser RAM and streams WebP blobs straight to FastAPI—zero photos saved to the phone gallery. Includes **Booklet / Q-Paper** mode toggle, **Hands-Free Desk Stand Mode**, and **IP Webcam** (`/shot.jpg`).
- **Question Paper Rubric Cross-Check:** Scan or upload Hindi/English question paper pages once per exam; saved pages and extracted question max-marks appear directly in the Workbench **Question Paper** drawer.
- **Booklet Session ID, Mix-Up & Subtotal Guards:** Pins Pages `1..12+` to one student's `booklet_session_id` until **Done** is tapped, detects accidental cover pages, ignores double-marked page-end subtotals (`//14`, `//09`), and provides a 1-tap **Split** action.
- **Mathematically Bounded Storage (~25× Smaller):** Resizes long edge to `1600px` and encodes adaptive WebP (`<= 200 KB/page`), then auto-purges raw photos after finalization or grace expiry while keeping `.xlsx`/`.csv` reports and SQLite records.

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
