"""Image preprocessing, blur scoring, adaptive WebP compression, and dHash."""

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from PIL import Image, ImageFilter, ImageOps

from core.config import (
    BLUR_VARIANCE_THRESHOLD,
    MAX_IMAGE_LONG_EDGE,
    TARGET_MAX_PAGE_BYTES,
    WEBP_MIN_QUALITY,
    WEBP_QUALITY,
)


@dataclass
class PreparedPage:
    """Result of preprocessing a captured page image in memory."""

    webp_bytes: bytes
    width: int
    height: int
    blur_score: float
    is_blurry: bool
    dhash: str
    quality_used: int


def compute_laplacian_variance(gray_img: Image.Image) -> float:
    """Compute focus sharpness via 3x3 Laplacian kernel variance without requiring OpenCV."""
    # Downscale to consistent analysis size so threshold doesn't drift with sensor MP
    sample = gray_img.copy()
    sample.thumbnail((800, 800), Image.Resampling.BILINEAR)
    lap_kernel = ImageFilter.Kernel(
        size=(3, 3),
        kernel=(0, 1, 0, 1, -4, 1, 0, 1, 0),
        scale=1,
        offset=128,
    )
    filtered = sample.filter(lap_kernel)
    pixels = list(
        filtered.get_flattened_data()
        if hasattr(filtered, "get_flattened_data")
        else filtered.getdata()
    )
    if not pixels:
        return 0.0
    n = len(pixels)
    mean = sum(pixels) / n
    variance = sum((p - mean) ** 2 for p in pixels) / n
    return round(variance, 2)


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    """Compute a 64-bit difference hash (dHash) as a 16-character hex string."""
    resized = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    pixels = list(
        resized.get_flattened_data()
        if hasattr(resized, "get_flattened_data")
        else resized.getdata()
    )
    bits = 0
    for row in range(hash_size):
        row_start = row * (hash_size + 1)
        for col in range(hash_size):
            left = pixels[row_start + col]
            right = pixels[row_start + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def _resize_long_edge(img: Image.Image, max_edge: int) -> Image.Image:
    w, h = img.size
    longest = max(w, h)
    if longest <= max_edge:
        return img
    scale = max_edge / float(longest)
    new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    return img.resize(new_size, Image.Resampling.LANCZOS)


def _encode_adaptive_webp(img: Image.Image) -> Tuple[bytes, int]:
    """Encode RGB image to WebP, stepping quality down if file exceeds target byte cap."""
    qualities = [WEBP_QUALITY]
    for q in (74, 70, WEBP_MIN_QUALITY):
        if q < WEBP_QUALITY and q >= WEBP_MIN_QUALITY:
            qualities.append(q)

    best_bytes = b""
    used_q = WEBP_QUALITY
    for q in qualities:
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=q, method=4)
        data = buf.getvalue()
        best_bytes = data
        used_q = q
        if len(data) <= TARGET_MAX_PAGE_BYTES:
            break
    return best_bytes, used_q


def prepare_page_image(
    raw_bytes: bytes,
    blur_threshold: float = BLUR_VARIANCE_THRESHOLD,
) -> PreparedPage:
    """Normalize orientation, score sharpness, compress to <=200KB WebP, and compute dHash."""
    with Image.open(io.BytesIO(raw_bytes)) as src:
        oriented = ImageOps.exif_transpose(src)
        rgb = oriented.convert("RGB")

    gray = rgb.convert("L")
    blur_score = compute_laplacian_variance(gray)
    dhash = compute_dhash(rgb)

    resized = _resize_long_edge(rgb, MAX_IMAGE_LONG_EDGE)
    webp_bytes, quality_used = _encode_adaptive_webp(resized)

    return PreparedPage(
        webp_bytes=webp_bytes,
        width=resized.width,
        height=resized.height,
        blur_score=blur_score,
        is_blurry=blur_score < blur_threshold,
        dhash=dhash,
        quality_used=quality_used,
    )


def save_prepared_page(
    webp_bytes: bytes,
    scans_dir: Path,
    exam_id: str,
    booklet_id: str,
    page_num: int,
) -> Path:
    """Persist compressed WebP page on the server under scans/<exam_id>/<booklet_id>/."""
    target_dir = scans_dir / exam_id / booklet_id
    target_dir.mkdir(parents=True, exist_ok=True)
    file_path = target_dir / f"page_{page_num:02d}.webp"
    file_path.write_bytes(webp_bytes)
    return file_path
