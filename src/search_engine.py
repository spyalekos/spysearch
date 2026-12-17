"""plocate-backed file search, stat collection, flat photo mode, and sorting."""

from __future__ import annotations

import asyncio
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
    extract_exif_batch,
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


_CATEGORY_EXT_MAP: dict[str, set[str]] = {
    "image": IMAGE_EXTENSIONS,
    "video": VIDEO_EXTENSIONS,
    "audio": AUDIO_EXTENSIONS,
    "document": DOCUMENT_EXTENSIONS,
    "archive": ARCHIVE_EXTENSIONS,
}


def sort_entries(entries: list[FileEntry], sort_by: SortKeyType, sort_desc: bool) -> list[FileEntry]:
    """Sort a list of FileEntry items in place and return it."""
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
    return entries


def _fast_home_scandir(
    home_dir: str,
    include_hidden: bool,
    sort_by: SortKeyType,
    sort_desc: bool,
    limit: int,
) -> list[FileEntry]:
    """Instant os.scandir fast-path for empty home-only 'all' view."""
    entries: list[FileEntry] = []
    try:
        with os.scandir(home_dir) as it:
            for de in it:
                if not include_hidden and de.name.startswith("."):
                    continue
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = stat.S_ISDIR(st.st_mode)
                ext = "" if is_dir else os.path.splitext(de.name)[1].lower()
                ctime = getattr(st, "st_birthtime", None) or st.st_ctime
                entries.append(
                    FileEntry(
                        path=de.path,
                        name=de.name,
                        parent=home_dir,
                        ext=ext,
                        category=classify_path(ext, is_dir),
                        size=0 if is_dir else st.st_size,
                        mtime=st.st_mtime,
                        mtime_ns=st.st_mtime_ns,
                        ctime=float(ctime),
                        is_dir=is_dir,
                    )
                )
    except OSError:
        pass
    return sort_entries(entries, sort_by, sort_desc)[:limit]


def _compute_raw_limit(
    query: str,
    category: CategoryType,
    home_only: bool,
    include_hidden: bool,
    gps_filter: GpsFilterType,
    min_bytes: int,
    need_exif: bool,
    limit: int,
) -> int:
    if not query.strip() and category != "all" and min_bytes == 0:
        return max(limit * 4, 6000) if need_exif else max(limit * 2, 2000)
    if min_bytes > 0 or category != "all" or not include_hidden or home_only or gps_filter != "all":
        return max(limit * 5, 15000)
    return limit


def _stat_and_filter_chunk(
    paths: list[str],
    home_dir: str,
    home_only: bool,
    include_hidden: bool,
    tokens: list[str],
    basename_only: bool,
    target_exts: set[str] | None,
    category: CategoryType,
    gps_filter: GpsFilterType,
    cam_q: str,
    min_bytes: int,
    need_exif: bool,
    limit: int,
    sort_by: SortKeyType,
    sort_desc: bool,
    entries: list[FileEntry],
) -> bool:
    """Stat and filter a chunk of paths, appending to entries. Returns True if early-stop reached."""
    for path in paths:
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

        if target_exts is not None:
            pre_ext = os.path.splitext(path)[1].lower()
            if pre_ext not in target_exts:
                continue

        try:
            st = os.stat(path)
        except OSError:
            continue

        is_dir = stat.S_ISDIR(st.st_mode)
        if min_bytes > 0 and (is_dir or st.st_size <= min_bytes):
            continue
        name = os.path.basename(path) or path
        ext = "" if is_dir else os.path.splitext(name)[1].lower()
        cat = classify_path(ext, is_dir)

        if category != "all" and cat != category:
            continue

        if (gps_filter == "with_gps" or cam_q) and cat != "image":
            continue

        ctime = getattr(st, "st_birthtime", None) or st.st_ctime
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
            )
        )

        if not need_exif and len(entries) >= limit and sort_by == "path" and not sort_desc:
            return True
    return False


def _apply_exif_filters(
    entries: list[FileEntry],
    gps_filter: GpsFilterType,
    cam_q: str,
) -> list[FileEntry]:
    """Attach cached/extracted EXIF metadata and apply GPS/camera filters."""
    img_items = [(e.path, e.mtime_ns) for e in entries if e.category == "image"]
    if not img_items:
        return entries
    exif_map = extract_exif_batch(img_items)
    filtered: list[FileEntry] = []
    for e in entries:
        if e.category == "image":
            ex = exif_map.get(e.path)
            e.exif = ex
            if gps_filter == "with_gps" and not (ex and ex.has_gps):
                continue
            if gps_filter == "without_gps" and (ex and ex.has_gps):
                continue
            if cam_q:
                cam_str = f"{ex.camera_make} {ex.camera_model}".lower() if ex else ""
                if cam_q not in cam_str:
                    continue
        filtered.append(e)
    return filtered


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
    min_size_kb: int = 0,
) -> tuple[list[FileEntry], str | None]:
    """Execute a plocate search (or instant os.scandir), stat matched files, apply filters & sorting."""
    home_dir = os.path.expanduser("~")
    cam_q = camera_filter.strip().lower()
    need_exif = sort_by == "date_taken" or gps_filter != "all" or bool(cam_q)
    min_bytes = max(0, int(min_size_kb)) * 1024

    if not query.strip() and category == "all" and home_only and not need_exif and min_bytes == 0:
        return _fast_home_scandir(home_dir, include_hidden, sort_by, sort_desc, limit), None

    if not has_plocate():
        return [], t("plocate_missing", lang)

    raw_limit = _compute_raw_limit(query, category, home_only, include_hidden, gps_filter, min_bytes, need_exif, limit)
    cmd = _build_plocate_cmd(query, category, home_only, basename_only, raw_limit, include_hidden)

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=25)
    except subprocess.TimeoutExpired:
        return [], t("search_timeout", lang)
    except Exception as exc:
        return [], t("exec_plocate_error", lang, exc=exc)

    if res.returncode not in (0, 1):
        err = res.stderr.decode("utf-8", errors="ignore").strip()
        return [], t("plocate_error", lang, err=err)

    raw_paths = [p for p in res.stdout.decode("utf-8", errors="ignore").split("\x00") if p]
    tokens = [t_tok.strip().lower() for t_tok in query.strip().split() if t_tok.strip()]
    target_exts = _CATEGORY_EXT_MAP.get(category)

    entries: list[FileEntry] = []
    _stat_and_filter_chunk(
        raw_paths, home_dir, home_only, include_hidden, tokens, basename_only,
        target_exts, category, gps_filter, cam_q, min_bytes, need_exif,
        limit, sort_by, sort_desc, entries,
    )

    if need_exif and entries:
        entries = _apply_exif_filters(entries, gps_filter, cam_q)

    return sort_entries(entries, sort_by, sort_desc)[:limit], None


async def search_files_async(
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
    min_size_kb: int = 0,
) -> tuple[list[FileEntry], str | None]:
    """Async, cancellable plocate search that kills subprocess & aborts statting immediately on cancel."""
    home_dir = os.path.expanduser("~")
    cam_q = camera_filter.strip().lower()
    need_exif = sort_by == "date_taken" or gps_filter != "all" or bool(cam_q)
    min_bytes = max(0, int(min_size_kb)) * 1024

    if not query.strip() and category == "all" and home_only and not need_exif and min_bytes == 0:
        entries = await asyncio.to_thread(_fast_home_scandir, home_dir, include_hidden, sort_by, sort_desc, limit)
        return entries, None

    if not has_plocate():
        return [], t("plocate_missing", lang)

    raw_limit = _compute_raw_limit(query, category, home_only, include_hidden, gps_filter, min_bytes, need_exif, limit)
    cmd = _build_plocate_cmd(query, category, home_only, basename_only, raw_limit, include_hidden)

    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=25)
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        raise
    except asyncio.TimeoutError:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        return [], t("search_timeout", lang)
    except Exception as exc:
        return [], t("exec_plocate_error", lang, exc=exc)

    if proc.returncode not in (0, 1):
        err = stderr_b.decode("utf-8", errors="ignore").strip()
        return [], t("plocate_error", lang, err=err)

    raw_paths = [p for p in stdout_b.decode("utf-8", errors="ignore").split("\x00") if p]
    tokens = [t_tok.strip().lower() for t_tok in query.strip().split() if t_tok.strip()]
    target_exts = _CATEGORY_EXT_MAP.get(category)

    entries: list[FileEntry] = []
    chunk_size = 400
    for i in range(0, len(raw_paths), chunk_size):
        chunk = raw_paths[i : i + chunk_size]
        done = await asyncio.to_thread(
            _stat_and_filter_chunk,
            chunk, home_dir, home_only, include_hidden, tokens, basename_only,
            target_exts, category, gps_filter, cam_q, min_bytes, need_exif,
            limit, sort_by, sort_desc, entries,
        )
        if done:
            break
        await asyncio.sleep(0)

    if need_exif and entries:
        entries = await asyncio.to_thread(_apply_exif_filters, entries, gps_filter, cam_q)

    return sort_entries(entries, sort_by, sort_desc)[:limit], None
