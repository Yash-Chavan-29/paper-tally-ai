"""Optional LAN IP Webcam still-frame fetcher (adapted from Sentinal-AI)."""

import urllib.error
import urllib.request


def normalize_ip_webcam_shot_url(raw_url: str) -> str:
    """Convert a phone IP or IP Webcam URL into its full-resolution /shot.jpg endpoint."""
    clean = raw_url.strip()
    if not clean:
        raise ValueError("IP Webcam URL cannot be empty")
    if not clean.startswith("http://") and not clean.startswith("https://"):
        clean = "http://" + clean
    clean = clean.rstrip("/")
    if clean.endswith("/video"):
        clean = clean[: -len("/video")]
    if not clean.endswith("/shot.jpg"):
        clean = clean + "/shot.jpg"
    return clean


def fetch_ip_webcam_still(raw_url: str, timeout: float = 5.0) -> bytes:
    """Pull a full-sensor JPEG frame straight from Android IP Webcam into server RAM."""
    shot_url = normalize_ip_webcam_shot_url(raw_url)
    req = urllib.request.Request(shot_url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if not data:
        raise ValueError("Empty frame received from IP Webcam")
    return data
