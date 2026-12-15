"""Disk-backed thumbnail generator with O(1) cache index, <200KB bypass, and negative caching."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from pathlib import Path

from .exif_manager import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

THUMB_MAX_SIZE = (360, 360)
SMALL_IMAGE_BYTES = 200 * 1024
DIRECT_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

_CACHE_DIR: Path | None = None
_CACHE_INDEX: set[str] | None = None
_INDEX_LOCK = threading.Lock()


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


def _ensure_index() -> set[str]:
    """Load existing thumbnail & .fail filenames into memory once for O(1) lookups."""
    global _CACHE_INDEX
    if _CACHE_INDEX is not None:
        return _CACHE_INDEX
    with _INDEX_LOCK:
        if _CACHE_INDEX is not None:
            return _CACHE_INDEX
        names: set[str] = set()
        try:
            with os.scandir(get_cache_dir()) as it:
                for de in it:
                    if de.name.endswith(".jpg") or de.name.endswith(".fail"):
                        names.add(de.name)
        except OSError:
            pass
        _CACHE_INDEX = names
        return _CACHE_INDEX


def _thumb_key(path: str, mtime_ns: int) -> str:
    return hashlib.sha1(f"{path}:{mtime_ns}".encode("utf-8", errors="ignore")).hexdigest()


def get_cached_thumbnail(path: str, mtime_ns: int, size: int = 0) -> str | None:
    """Return original path for <200KB direct images or cached thumbnail path if present."""
    if 0 < size < SMALL_IMAGE_BYTES:
        ext = os.path.splitext(path)[1].lower()
        if ext in DIRECT_IMAGE_EXTENSIONS:
            return path

    key = _thumb_key(path, mtime_ns)
    fname = f"{key}.jpg"
    if fname in _ensure_index():
        return str(get_cache_dir() / fname)
    return None


def is_thumbnail_failed(path: str, mtime_ns: int) -> bool:
    """Return True if thumbnail generation previously failed for this file."""
    key = _thumb_key(path, mtime_ns)
    return f"{key}.fail" in _ensure_index()


def _mark_failed(key: str) -> None:
    fail_name = f"{key}.fail"
    try:
        (get_cache_dir() / fail_name).touch(exist_ok=True)
        with _INDEX_LOCK:
            if _CACHE_INDEX is not None:
                _CACHE_INDEX.add(fail_name)
    except OSError:
        pass


def generate_thumbnail(path: str, mtime_ns: int, size: int = 0) -> str | None:
    """Generate and cache a thumbnail for an image or video. Returns file path or None."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXTENSIONS and ext not in VIDEO_EXTENSIONS:
        return None

    if 0 < size < SMALL_IMAGE_BYTES and ext in DIRECT_IMAGE_EXTENSIONS:
        return path

    key = _thumb_key(path, mtime_ns)
    idx = _ensure_index()
    fname = f"{key}.jpg"
    if fname in idx:
        return str(get_cache_dir() / fname)
    if f"{key}.fail" in idx:
        return None

    tp = get_cache_dir() / fname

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
                with _INDEX_LOCK:
                    if _CACHE_INDEX is not None:
                        _CACHE_INDEX.add(fname)
                return str(tp)
        except Exception:
            _mark_failed(key)
            return None

    if ext in VIDEO_EXTENSIONS:
        if shutil.which("ffmpegthumbnailer") is None:
            _mark_failed(key)
            return None
        try:
            tmp_path = tp.with_suffix(".tmp.jpg")
            res = subprocess.run(
                ["ffmpegthumbnailer", "-i", path, "-o", str(tmp_path), "-s", "360", "-q", "8"],
                capture_output=True,
                timeout=4,
            )
            if res.returncode == 0 and tmp_path.exists() and tmp_path.stat().st_size > 0:
                os.replace(tmp_path, tp)
                with _INDEX_LOCK:
                    if _CACHE_INDEX is not None:
                        _CACHE_INDEX.add(fname)
                return str(tp)
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        _mark_failed(key)
        return None

    return None


def clear_thumbnail_cache() -> int:
    """Delete all cached thumbnails and failure markers, returning count of removed files."""
    global _CACHE_INDEX
    cache_dir = get_cache_dir()
    removed = 0
    for f in cache_dir.iterdir():
        if f.is_file():
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    with _INDEX_LOCK:
        _CACHE_INDEX = set()
    return removed
