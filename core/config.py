"""Configuration and environment loading for PaperTally AI."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env without requiring external dotenv."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
SCANS_DIR = DATA_DIR / "scans"
REPORTS_DIR = DATA_DIR / "reports"
DB_PATH = DATA_DIR / "records.db"

for _d in (DATA_DIR, SCANS_DIR, REPORTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# AI / VLM settings
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

# Server settings
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))

# Image compression & quality constraints (108-MB worst-case batch target)
MAX_IMAGE_LONG_EDGE = int(os.getenv("MAX_IMAGE_LONG_EDGE", "1600"))
WEBP_QUALITY = int(os.getenv("WEBP_QUALITY", "80"))
WEBP_MIN_QUALITY = int(os.getenv("WEBP_MIN_QUALITY", "68"))
TARGET_MAX_PAGE_BYTES = int(os.getenv("TARGET_MAX_PAGE_BYTES", str(200 * 1024)))
BLUR_VARIANCE_THRESHOLD = float(os.getenv("BLUR_VARIANCE_THRESHOLD", "40.0"))
DHASH_MAX_DISTANCE = int(os.getenv("DHASH_MAX_DISTANCE", "8"))

# Booklet defaults (Hindi 80-mark booklets: typically 8-12 pages)
DEFAULT_EXPECTED_PAGES = int(os.getenv("DEFAULT_EXPECTED_PAGES", "10"))
MAX_BOOKLET_PAGES_WARN = int(os.getenv("MAX_BOOKLET_PAGES_WARN", "16"))

# Retention lifecycle (days)
FINALIZED_VERIFY_DAYS = int(os.getenv("FINALIZED_VERIFY_DAYS", "14"))
UNFINALIZED_IDLE_DAYS = int(os.getenv("UNFINALIZED_IDLE_DAYS", "14"))
UNFINALIZED_GRACE_DAYS = int(os.getenv("UNFINALIZED_GRACE_DAYS", "7"))
RETENTION_CHECK_INTERVAL_SEC = int(os.getenv("RETENTION_CHECK_INTERVAL_SEC", "3600"))
