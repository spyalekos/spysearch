"""plocate-backed file search, stat collection, flat photo mode, and sorting."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .i18n import t
from .exif_manager import (
    ARCHIVE_EXTENSIONS,
    AUDIO_EXTENSIONS,
    DOCUMENT_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    ExifInfo,
    extract_exif_fast,
)

CategoryType = Literal["all", "image", "video", "audio", "document", "archive", "folder"]
SortKeyType = Literal["name", "size", "mtime", "ctime", "date_taken", "path"]
GpsFilterType = Literal["all", "with_gps", "without_gps"]


@dataclass(slots=True)
class FileEntry:
    """Represents a single matched filesystem entry with stat and optional EXIF."""

    path: str
    name: str
    parent: str
    ext: str
    category: str
    size: int
    mtime: float
    mtime_ns: int
    ctime: float
    is_dir: bool
    exif: ExifInfo | None = None


def classify_path(ext: str, is_dir: bool) -> str:
    """Classify file extension or directory into a UI category."""
    if is_dir:
        return "folder"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in DOCUMENT_EXTENSIONS:
        return "document"
    if ext in ARCHIVE_EXTENSIONS:
        return "archive"
    return "other"


def format_size(size_bytes: int, is_dir: bool = False, lang: str = "el") -> str:
    """Format byte size into human-readable string."""
    if is_dir:
        return t("folder_label", lang)
    if size_bytes < 1024:
        return f"{size_bytes} B"
    for unit in ("KB", "MB", "GB", "TB"):
        size_bytes /= 1024.0  # type: ignore[assignment]
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
    return f"{size_bytes:.1f} PB"


def format_ts(ts: float | None) -> str:
    """Format POSIX timestamp to DD-MM-YYYY HH:MM."""
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(ts).strftime("%d-%m-%Y %H:%M")
    except Exception:
        return "—"


def has_plocate() -> bool:
    """Return True if plocate binary is available."""
    return shutil.which("plocate") is not None


def _build_plocate_cmd(
    query: str,
    category: CategoryType,
    home_only: bool,
    basename_only: bool,
    raw_limit: int,
    include_hidden: bool = False,
) -> list[str]:
    cmd = ["plocate", "-0", "-N", "-i", "-l", str(raw_limit)]
    tokens = [t.strip() for t in query.strip().split() if t.strip()]

    if not tokens:
        # Empty query: use regex for the selected category (or home dir)
        cmd.append("--regex")
        home_esc = os.path.expanduser("~").replace(".", r"\.")
        prefix = f"^{home_esc}/[^.]" if (home_only and not include_hidden) else (f"^{home_esc}/" if home_only else "")
        if category == "image":
            ext_pat = r"\.(jpe?g|png|webp|bmp|gif|tiff?|heic|heif)$"
            cmd.append(f"{prefix}.*{ext_pat}" if prefix else ext_pat)
        elif category == "video":
            ext_pat = r"\.(mp4|mkv|avi|mov|webm|wmv|flv|m4v|3gp|mpe?g)$"
            cmd.append(f"{prefix}.*{ext_pat}" if prefix else ext_pat)
        elif category == "audio":
            ext_pat = r"\.(mp3|flac|wav|ogg|m4a|aac|opus|wma)$"
            cmd.append(f"{prefix}.*{ext_pat}" if prefix else ext_pat)
        elif category == "document":
            ext_pat = r"\.(pdf|docx?|odt|xlsx?|ods|pptx?|txt|md|csv|json|xml|html|rtf)$"
            cmd.append(f"{prefix}.*{ext_pat}" if prefix else ext_pat)
        elif category == "archive":
            ext_pat = r"\.(zip|tar|gz|bz2|xz|7z|rar|zst)$"
            cmd.append(f"{prefix}.*{ext_pat}" if prefix else ext_pat)
        else:
            if home_only:
                cmd.append(f"^{home_esc}/[^./][^/]*$" if not include_hidden else f"^{home_esc}/[^/]+$")
            else:
                cmd.append(".")
        return cmd

    if basename_only:
        cmd.append("-b")
    elif home_only:
        cmd.append(os.path.expanduser("~"))
    cmd.extend(tokens)
    return cmd


def _has_hidden_segment(path: str, home_dir: str) -> bool:
    """Return True if any path segment (relative to home_dir if inside it) starts with '.'."""
    rel = path[len(home_dir) + 1 :] if path.startswith(home_dir + os.sep) else path.lstrip(os.sep)
    return any(part.startswith(".") for part in rel.split(os.sep) if part)


def search_files(
    query: str,
    category: CategoryType = "all",
    home_only: bool = True,
    basename_only: bool = False,
    limit: int = 400,
    gps_filter: GpsFilterType = "all",
    camera_filter: str = "",
    sort_by: SortKeyType = "mtime",
    sort_desc: bool = True,
    include_hidden: bool = False,
    lang: str = "el",
) -> tuple[list[FileEntry], str | None]:
    """Execute a plocate search, stat matched files, apply filters & sorting."""
    if not has_plocate():
        return [], t("plocate_missing", lang)

    # Fetch extra from plocate when post-filtering by category/home/hidden/GPS
    raw_limit = (
        max(limit * 20, 15000)
        if (category != "all" or not include_hidden or home_only or gps_filter != "all")
        else limit
    )
    cmd = _build_plocate_cmd(query, category, home_only, basename_only, raw_limit, include_hidden)

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=15)
    except subprocess.TimeoutExpired:
        return [], t("search_timeout", lang)
    except Exception as exc:
        return [], t("exec_plocate_error", lang, exc=exc)

    if res.returncode not in (0, 1):
        err = res.stderr.decode("utf-8", errors="ignore").strip()
        return [], t("plocate_error", lang, err=err)

    raw_paths = [p for p in res.stdout.decode("utf-8", errors="ignore").split("\x00") if p]
    home_dir = os.path.expanduser("~")
    tokens = [t.strip().lower() for t in query.strip().split() if t.strip()]
    cam_q = camera_filter.strip().lower()
    need_exif = (
        sort_by == "date_taken"
        or gps_filter != "all"
        or bool(cam_q)
    )

    entries: list[FileEntry] = []
    for path in raw_paths:
        if home_only and not (path == home_dir or path.startswith(home_dir + os.sep)):
            continue
        if not include_hidden and _has_hidden_segment(path, home_dir):
            continue
        if tokens:
            target = (
                os.path.basename(path).lower()
                if basename_only
                else (path[len(home_dir) + 1 :].lower() if path.startswith(home_dir + os.sep) else path.lower())
            )
            if not all(tok in target for tok in tokens):
                continue

        try:
            st = os.stat(path)
        except OSError:
            continue

        is_dir = stat.S_ISDIR(st.st_mode)
        name = os.path.basename(path) or path
        ext = "" if is_dir else os.path.splitext(name)[1].lower()
        cat = classify_path(ext, is_dir)

        if category != "all" and cat != category:
            continue

        exif_info: ExifInfo | None = None
        if need_exif and cat == "image":
            exif_info = extract_exif_fast(path, st.st_mtime_ns)
            if gps_filter == "with_gps" and not exif_info.has_gps:
                continue
            if gps_filter == "without_gps" and exif_info.has_gps:
                continue
            if cam_q:
                cam_str = f"{exif_info.camera_make} {exif_info.camera_model}".lower()
                if cam_q not in cam_str:
                    continue
        elif gps_filter == "with_gps" or cam_q:
            # Non-image cannot match GPS or camera filter
            continue

        ctime = getattr(st, "st_birthtime", None)
        if ctime is None:
            ctime = st.st_ctime

        entries.append(
            FileEntry(
                path=path,
                name=name,
                parent=os.path.dirname(path),
                ext=ext,
                category=cat,
                size=0 if is_dir else st.st_size,
                mtime=st.st_mtime,
                mtime_ns=st.st_mtime_ns,
                ctime=float(ctime),
                is_dir=is_dir,
                exif=exif_info,
            )
        )

        if len(entries) >= limit and sort_by == "path" and not sort_desc:
            # Can stop early only when keeping default order
            break

    # Sort entries
    def _sort_key(e: FileEntry):
        if sort_by == "name":
            return e.name.lower()
        if sort_by == "size":
            return e.size
        if sort_by == "mtime":
            return e.mtime
        if sort_by == "ctime":
            return e.ctime
        if sort_by == "date_taken":
            if e.exif and e.exif.date_taken is not None:
                return e.exif.date_taken
            return e.mtime
        return e.path.lower()

    entries.sort(key=_sort_key, reverse=sort_desc)
    return entries[:limit], None
