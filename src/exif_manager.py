"""Fast EXIF/GPS extraction (Pillow + SQLite WAL cache) and safe metadata editing (exiftool)."""

from __future__ import annotations

import concurrent.futures
import os
import shutil
import sqlite3
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .i18n import t

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".tif", ".heic", ".heif",
}
EXIF_CAPABLE_EXTENSIONS = {".jpg", ".jpeg", ".tiff", ".tif", ".webp", ".heic", ".heif"}
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v", ".3gp", ".mpg", ".mpeg",
}
AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".wma",
}
DOCUMENT_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx",
    ".txt", ".md", ".csv", ".json", ".xml", ".html", ".rtf",
}
ARCHIVE_EXTENSIONS = {
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".zst",
}


@dataclass(slots=True)
class ExifInfo:
    """Structured EXIF and GPS metadata for an image file."""

    has_exif: bool = False
    has_gps: bool = False
    lat: float | None = None
    lon: float | None = None
    altitude: float | None = None
    date_taken: float | None = None
    date_taken_str: str = ""
    camera_make: str = ""
    camera_model: str = ""
    lens_model: str = ""
    width: int | None = None
    height: int | None = None
    iso: str = ""
    aperture: str = ""
    shutter_speed: str = ""
    focal_length: str = ""
    artist: str = ""
    copyright: str = ""
    description: str = ""
    raw_tags: dict[str, str] = field(default_factory=dict)


_EXIF_CACHE: dict[tuple[str, int], ExifInfo] = {}
_MAX_CACHE_ENTRIES = 10000
_DB_LOCK = threading.Lock()
_DB_CONN: sqlite3.Connection | None = None


def _get_db() -> sqlite3.Connection | None:
    global _DB_CONN
    if _DB_CONN is not None:
        return _DB_CONN
    try:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        db_dir = Path(base) / "spysearch"
        db_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_dir / "exif_cache.sqlite"), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS exif_cache (
                path TEXT PRIMARY KEY,
                mtime_ns INTEGER NOT NULL,
                has_exif INTEGER NOT NULL,
                has_gps INTEGER NOT NULL,
                lat REAL,
                lon REAL,
                altitude REAL,
                date_taken REAL,
                date_taken_str TEXT,
                camera_make TEXT,
                camera_model TEXT,
                width INTEGER,
                height INTEGER
            )
            """
        )
        conn.commit()
        _DB_CONN = conn
        return conn
    except Exception:
        return None


def invalidate_exif_cache(path: str | None = None) -> None:
    """Invalidate cached EXIF entries for a specific path or all paths."""
    if path is None:
        _EXIF_CACHE.clear()
        with _DB_LOCK:
            conn = _get_db()
            if conn is not None:
                try:
                    conn.execute("DELETE FROM exif_cache")
                    conn.commit()
                except Exception:
                    pass
        return
    keys = [k for k in _EXIF_CACHE if k[0] == path]
    for k in keys:
        _EXIF_CACHE.pop(k, None)
    with _DB_LOCK:
        conn = _get_db()
        if conn is not None:
            try:
                conn.execute("DELETE FROM exif_cache WHERE path = ?", (path,))
                conn.commit()
            except Exception:
                pass


def _to_float(val: Any) -> float | None:
    """Convert a Pillow IFDRational, tuple(num, den), or number to float."""
    if val is None:
        return None
    try:
        if isinstance(val, tuple) and len(val) == 2:
            num, den = val
            return float(num) / float(den) if den else None
        return float(val)
    except Exception:
        return None


def _dms_to_decimal(dms: Any, ref: str | None) -> float | None:
    """Convert EXIF GPS DMS sequence + hemisphere ref to signed decimal degrees."""
    if not dms or len(dms) < 3:
        return None
    d = _to_float(dms[0])
    m = _to_float(dms[1])
    s = _to_float(dms[2])
    if d is None or m is None or s is None:
        return None
    dec = d + (m / 60.0) + (s / 3600.0)
    if ref and str(ref).strip().upper() in ("S", "W"):
        dec = -abs(dec)
    return round(dec, 7)


def format_dms(decimal_deg: float, is_lat: bool) -> str:
    """Format decimal degrees as human-readable DMS string."""
    hemi = ("N" if decimal_deg >= 0 else "S") if is_lat else ("E" if decimal_deg >= 0 else "W")
    val = abs(decimal_deg)
    deg = int(val)
    rem = (val - deg) * 60.0
    mins = int(rem)
    secs = (rem - mins) * 60.0
    return f"{deg}° {mins}' {secs:.2f}\" {hemi}"


def osm_url(lat: float, lon: float) -> str:
    """Return an OpenStreetMap URL centered on the coordinates."""
    return f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=16/{lat:.6f}/{lon:.6f}"


def gmaps_url(lat: float, lon: float) -> str:
    """Return a Google Maps URL for the coordinates."""
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore").strip("\x00 ").strip()
    return str(val).strip("\x00 ").strip()


def _parse_exif_datetime(dt_str: str) -> tuple[float | None, str]:
    """Parse EXIF datetime 'YYYY:MM:DD HH:MM:SS' into timestamp and display string."""
    s = _clean_str(dt_str)
    if not s:
        return None, ""
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            return dt.timestamp(), dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None, s


def _row_to_exif(row: tuple) -> ExifInfo:
    return ExifInfo(
        has_exif=bool(row[2]),
        has_gps=bool(row[3]),
        lat=row[4],
        lon=row[5],
        altitude=row[6],
        date_taken=row[7],
        date_taken_str=row[8] or "",
        camera_make=row[9] or "",
        camera_model=row[10] or "",
        width=row[11],
        height=row[12],
    )


def _parse_image_exif(path: str, full_tags: bool = False) -> ExifInfo:
    from PIL import ExifTags, Image

    info = ExifInfo()
    try:
        with Image.open(path) as img:
            info.width, info.height = img.size
            exif = img.getexif()
            if exif and len(exif) > 0:
                info.has_exif = True
                base_tags = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
                exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                if exif_ifd:
                    for k, v in exif_ifd.items():
                        base_tags[ExifTags.TAGS.get(k, str(k))] = v

                info.camera_make = _clean_str(base_tags.get("Make"))
                info.camera_model = _clean_str(base_tags.get("Model"))

                dt_raw = (
                    base_tags.get("DateTimeOriginal")
                    or base_tags.get("DateTimeDigitized")
                    or base_tags.get("DateTime")
                )
                if dt_raw:
                    ts, disp = _parse_exif_datetime(str(dt_raw))
                    info.date_taken = ts
                    info.date_taken_str = disp

                gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
                if gps_ifd:
                    gps_tags = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_ifd.items()}
                    lat = _dms_to_decimal(gps_tags.get("GPSLatitude"), gps_tags.get("GPSLatitudeRef"))
                    lon = _dms_to_decimal(gps_tags.get("GPSLongitude"), gps_tags.get("GPSLongitudeRef"))
                    if lat is not None and lon is not None:
                        info.has_gps = True
                        info.lat = lat
                        info.lon = lon
                    alt = _to_float(gps_tags.get("GPSAltitude"))
                    if alt is not None:
                        alt_ref = gps_tags.get("GPSAltitudeRef", 0)
                        if alt_ref in (1, b"\x01"):
                            alt = -abs(alt)
                        info.altitude = round(alt, 1)

                if full_tags:
                    info.lens_model = _clean_str(base_tags.get("LensModel"))
                    info.artist = _clean_str(base_tags.get("Artist"))
                    info.copyright = _clean_str(base_tags.get("Copyright"))
                    info.description = _clean_str(base_tags.get("ImageDescription"))

                    iso_val = base_tags.get("ISOSpeedRatings") or base_tags.get("PhotographicSensitivity")
                    if iso_val is not None:
                        info.iso = f"ISO {iso_val}"

                    fnum = _to_float(base_tags.get("FNumber"))
                    if fnum:
                        info.aperture = f"f/{fnum:.1f}"

                    exp = _to_float(base_tags.get("ExposureTime"))
                    if exp:
                        if exp >= 1.0:
                            info.shutter_speed = f"{exp:.1f}s"
                        elif exp > 0:
                            info.shutter_speed = f"1/{round(1.0 / exp)}s"

                    fl = _to_float(base_tags.get("FocalLength"))
                    if fl:
                        info.focal_length = f"{fl:.0f}mm"

                    skip_keys = {"MakerNote", "UserComment", "PrintImageMatching", "GPSInfo"}
                    for k, v in base_tags.items():
                        if str(k) in skip_keys:
                            continue
                        s_val = _clean_str(v)
                        if s_val and len(s_val) <= 160:
                            info.raw_tags[str(k)] = s_val
    except Exception:
        pass
    return info


def extract_exif_fast(path: str, mtime_ns: int = 0, full_tags: bool = False) -> ExifInfo:
    """Extract EXIF, dimensions, and GPS metadata from an image quickly."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in IMAGE_EXTENSIONS:
        return ExifInfo()

    if not full_tags and ext not in EXIF_CAPABLE_EXTENSIONS:
        return ExifInfo()

    cache_key = (path, mtime_ns)
    if not full_tags:
        cached = _EXIF_CACHE.get(cache_key)
        if cached is not None:
            return cached
        with _DB_LOCK:
            conn = _get_db()
            if conn is not None:
                try:
                    row = conn.execute(
                        "SELECT * FROM exif_cache WHERE path = ? AND mtime_ns = ?",
                        (path, mtime_ns),
                    ).fetchone()
                    if row is not None:
                        info = _row_to_exif(row)
                        _EXIF_CACHE[cache_key] = info
                        return info
                except Exception:
                    pass

    info = _parse_image_exif(path, full_tags=full_tags)

    if not full_tags:
        if len(_EXIF_CACHE) >= _MAX_CACHE_ENTRIES:
            _EXIF_CACHE.clear()
        _EXIF_CACHE[cache_key] = info
        with _DB_LOCK:
            conn = _get_db()
            if conn is not None:
                try:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO exif_cache
                        (path, mtime_ns, has_exif, has_gps, lat, lon, altitude,
                         date_taken, date_taken_str, camera_make, camera_model, width, height)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            path,
                            mtime_ns,
                            int(info.has_exif),
                            int(info.has_gps),
                            info.lat,
                            info.lon,
                            info.altitude,
                            info.date_taken,
                            info.date_taken_str,
                            info.camera_make,
                            info.camera_model,
                            info.width,
                            info.height,
                        ),
                    )
                    conn.commit()
                except Exception:
                    pass

    return info


def extract_exif_batch(items: list[tuple[str, int]]) -> dict[str, ExifInfo]:
    """Batch-extract summary EXIF/GPS for many images using SQLite cache + parallel threads."""
    results: dict[str, ExifInfo] = {}
    misses: list[tuple[str, int]] = []

    for path, mtime_ns in items:
        ext = os.path.splitext(path)[1].lower()
        if ext not in EXIF_CAPABLE_EXTENSIONS:
            results[path] = ExifInfo()
            continue
        cached = _EXIF_CACHE.get((path, mtime_ns))
        if cached is not None:
            results[path] = cached
        else:
            misses.append((path, mtime_ns))

    if not misses:
        return results

    # 1. Batched SQLite lookup
    remaining: list[tuple[str, int]] = []
    with _DB_LOCK:
        conn = _get_db()
        if conn is not None:
            try:
                for i in range(0, len(misses), 500):
                    chunk = misses[i : i + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT * FROM exif_cache WHERE path IN ({placeholders})",
                        [p for p, _ in chunk],
                    ).fetchall()
                    by_path = {r[0]: r for r in rows}
                    for path, mtime_ns in chunk:
                        row = by_path.get(path)
                        if row is not None and row[1] == mtime_ns:
                            info = _row_to_exif(row)
                            _EXIF_CACHE[(path, mtime_ns)] = info
                            results[path] = info
                        else:
                            remaining.append((path, mtime_ns))
            except Exception:
                remaining = misses
        else:
            remaining = misses

    if not remaining:
        return results

    # 2. Parallel Pillow parsing for cache misses
    def _parse_one(item: tuple[str, int]) -> tuple[str, int, ExifInfo]:
        p, mns = item
        return p, mns, _parse_image_exif(p, full_tags=False)

    parsed: list[tuple[str, int, ExifInfo]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for p, mns, info in pool.map(_parse_one, remaining):
            parsed.append((p, mns, info))
            if len(_EXIF_CACHE) >= _MAX_CACHE_ENTRIES:
                _EXIF_CACHE.clear()
            _EXIF_CACHE[(p, mns)] = info
            results[p] = info

    # 3. Single bulk SQLite upsert
    if parsed:
        with _DB_LOCK:
            conn = _get_db()
            if conn is not None:
                try:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO exif_cache
                        (path, mtime_ns, has_exif, has_gps, lat, lon, altitude,
                         date_taken, date_taken_str, camera_make, camera_model, width, height)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                p,
                                mns,
                                int(info.has_exif),
                                int(info.has_gps),
                                info.lat,
                                info.lon,
                                info.altitude,
                                info.date_taken,
                                info.date_taken_str,
                                info.camera_make,
                                info.camera_model,
                                info.width,
                                info.height,
                            )
                            for p, mns, info in parsed
                        ],
                    )
                    conn.commit()
                except Exception:
                    pass

    return results


def has_exiftool() -> bool:
    """Return True if exiftool is available on PATH."""
    return shutil.which("exiftool") is not None


def strip_gps(paths: list[str], lang: str = "el") -> tuple[int, str]:
    """Remove GPS metadata from the given image files using exiftool."""
    if not paths:
        return 0, t("no_files_selected", lang)
    if not has_exiftool():
        return 0, t("exiftool_missing", lang)

    ok = 0
    errors: list[str] = []
    chunk_size = 50
    for i in range(0, len(paths), chunk_size):
        batch = paths[i : i + chunk_size]
        res = subprocess.run(
            ["exiftool", "-overwrite_original", "-gps:all=", *batch],
            capture_output=True,
            text=True,
        )
        for p in batch:
            invalidate_exif_cache(p)
        if res.returncode == 0:
            ok += len(batch)
        else:
            errors.append(res.stderr.strip() or res.stdout.strip())
    if errors:
        return ok, t("partial_error", lang, ok=ok, total=len(paths), err=errors[0][:140])
    return ok, t("gps_stripped_ok", lang, ok=ok)


def strip_all_exif(paths: list[str], lang: str = "el") -> tuple[int, str]:
    """Remove all EXIF/XMP/IPTC metadata (preserving orientation/ICC where possible) using exiftool."""
    if not paths:
        return 0, t("no_files_selected", lang)
    if not has_exiftool():
        return 0, t("exiftool_missing", lang)

    ok = 0
    errors: list[str] = []
    chunk_size = 50
    for i in range(0, len(paths), chunk_size):
        batch = paths[i : i + chunk_size]
        res = subprocess.run(
            ["exiftool", "-overwrite_original", "-EXIF:all=", "-XMP:all=", "-IPTC:all=", *batch],
            capture_output=True,
            text=True,
        )
        for p in batch:
            invalidate_exif_cache(p)
        if res.returncode == 0:
            ok += len(batch)
        else:
            errors.append(res.stderr.strip() or res.stdout.strip())
    if errors:
        return ok, t("partial_error", lang, ok=ok, total=len(paths), err=errors[0][:140])
    return ok, t("exif_stripped_ok", lang, ok=ok)


def update_exif_fields(
    path: str,
    date_taken: str | None = None,
    artist: str | None = None,
    copyright_text: str | None = None,
    description: str | None = None,
    lang: str = "el",
) -> tuple[bool, str]:
    """Update editable EXIF fields on a single image via exiftool."""
    if not has_exiftool():
        return False, t("exiftool_missing", lang)

    args = ["exiftool", "-overwrite_original"]
    if date_taken is not None:
        val = date_taken.strip().replace("-", ":")
        args.append(f"-DateTimeOriginal={val}")
        args.append(f"-CreateDate={val}")
    if artist is not None:
        args.append(f"-Artist={artist.strip()}")
    if copyright_text is not None:
        args.append(f"-Copyright={copyright_text.strip()}")
    if description is not None:
        args.append(f"-ImageDescription={description.strip()}")

    args.append(path)
    res = subprocess.run(args, capture_output=True, text=True)
    invalidate_exif_cache(path)
    if res.returncode == 0:
        return True, t("exif_updated_ok", lang)
    return False, res.stderr.strip() or t("exif_update_fail", lang)
