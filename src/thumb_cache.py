"""Disk-backed thumbnail generator for images and videos."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from .exif_manager import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

THUMB_MAX_SIZE = (360, 360)
_CACHE_DIR: Path | None = None


def get_cache_dir() -> Path:
    """Return the XDG cache directory for SpySearch thumbnails (memoized)."""
    global _CACHE_DIR
    if _CACHE_DIR is not None:
        return _CACHE_DIR
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    cache_dir = Path(base) / "spysearch" / "thumbs"
    cache_dir.mkdir(parents=True, exist_ok=True)
    _CACHE_DIR = cache_dir
    return cache_dir


def _thumb_path_for(path: str, mtime_ns: int) -> Path:
    key = hashlib.sha1(f"{path}:{mtime_ns}".encode("utf-8", errors="ignore")).hexdigest()
    return get_cache_dir() / f"{key}.jpg"


def get_cached_thumbnail(path: str, mtime_ns: int) -> str | None:
    """Return existing cached thumbnail path if present, else None."""
    tp = _thumb_path_for(path, mtime_ns)
    if tp.exists() and tp.stat().st_size > 0:
        return str(tp)
    return None


def generate_thumbnail(path: str, mtime_ns: int) -> str | None:
    """Generate and cache a thumbnail for an image or video. Returns file path or None."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXTENSIONS and ext not in VIDEO_EXTENSIONS:
        return None

    tp = _thumb_path_for(path, mtime_ns)
    if tp.exists() and tp.stat().st_size > 0:
        return str(tp)

    if ext in IMAGE_EXTENSIONS:
        try:
            from PIL import Image, ImageOps

            with Image.open(path) as img:
                if img.format == "JPEG":
                    img.draft("RGB", (THUMB_MAX_SIZE[0] * 2, THUMB_MAX_SIZE[1] * 2))
                img = ImageOps.exif_transpose(img)
                if img.mode == "P" or "transparency" in img.info:
                    img = img.convert("RGBA")
                if img.mode in ("RGBA", "LA"):
                    bg = Image.new("RGB", img.size, (15, 20, 28))
                    bg.paste(img, mask=img.split()[-1])
                    img = bg
                elif img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.thumbnail(THUMB_MAX_SIZE, Image.Resampling.BILINEAR)
                tmp_path = tp.with_suffix(".tmp.jpg")
                img.save(tmp_path, format="JPEG", quality=82, optimize=False)
                os.replace(tmp_path, tp)
                return str(tp)
        except Exception:
            return None

    if ext in VIDEO_EXTENSIONS:
        if shutil.which("ffmpegthumbnailer") is None:
            return None
        try:
            tmp_path = tp.with_suffix(".tmp.jpg")
            res = subprocess.run(
                ["ffmpegthumbnailer", "-i", path, "-o", str(tmp_path), "-s", "360", "-q", "8"],
                capture_output=True,
                timeout=8,
            )
            if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                os.replace(tmp_path, tp)
                return str(tp)
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        except Exception:
            return None

    return None


def clear_thumbnail_cache() -> int:
    """Delete all cached thumbnails and return count of removed files."""
    cache_dir = get_cache_dir()
    removed = 0
    for f in cache_dir.iterdir():
        if f.is_file():
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed
