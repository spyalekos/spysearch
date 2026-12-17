"""Persistent user settings for SpySearch (atomic XDG JSON storage)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

VALID_LANGS = ("el", "en")
VALID_CATEGORIES = ("all", "image", "video", "audio", "document", "archive", "folder")
VALID_SORT_BY = ("mtime", "date_taken", "ctime", "size", "name", "path")
VALID_GPS_FILTERS = ("all", "with_gps", "without_gps")
VALID_VIEW_MODES = ("grid", "list")
VALID_LIMITS = (200, 400, 1000, 2500, 5000, 10000)
VALID_MIN_SIZES_KB = (0, 50, 200, 500, 1024, 5120, 10240, 51200, 102400)

DEFAULT_SETTINGS: dict[str, Any] = {
    "lang": "el",
    "limit": 400,
    "min_size_kb": 0,
    "home_only": True,
    "basename_only": False,
    "include_hidden": False,
    "category": "all",
    "sort_by": "mtime",
    "sort_desc": True,
    "gps_filter": "all",
    "view_mode": "grid",
    "thumb_size": 170,
    "window_width": 1360,
    "window_height": 860,
    "window_maximized": False,
}


def get_settings_path() -> Path:
    """Return path to settings.json, honoring SPYSEARCH_SETTINGS_FILE if set."""
    env_path = os.environ.get("SPYSEARCH_SETTINGS_FILE", "").strip()
    if env_path:
        return Path(env_path)
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "spysearch" / "settings.json"


def sanitize_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a settings dictionary against allowed values."""
    out = DEFAULT_SETTINGS.copy()
    if not isinstance(raw, dict):
        return out

    lang = str(raw.get("lang", out["lang"])).strip().lower()
    if lang in VALID_LANGS:
        out["lang"] = lang

    cat = str(raw.get("category", out["category"])).strip().lower()
    if cat in VALID_CATEGORIES:
        out["category"] = cat

    sort_by = str(raw.get("sort_by", out["sort_by"])).strip().lower()
    if sort_by in VALID_SORT_BY:
        out["sort_by"] = sort_by

    gps = str(raw.get("gps_filter", out["gps_filter"])).strip().lower()
    if gps in VALID_GPS_FILTERS:
        out["gps_filter"] = gps

    view = str(raw.get("view_mode", out["view_mode"])).strip().lower()
    if view in VALID_VIEW_MODES:
        out["view_mode"] = view

    try:
        lim = int(raw.get("limit", out["limit"]))
        if lim in VALID_LIMITS:
            out["limit"] = lim
    except (TypeError, ValueError):
        pass

    try:
        ms = int(raw.get("min_size_kb", out["min_size_kb"]))
        if ms in VALID_MIN_SIZES_KB:
            out["min_size_kb"] = ms
    except (TypeError, ValueError):
        pass

    for bkey in ("home_only", "basename_only", "include_hidden", "sort_desc", "window_maximized"):
        val = raw.get(bkey)
        if isinstance(val, bool):
            out[bkey] = val

    try:
        ts = int(raw.get("thumb_size", out["thumb_size"]))
        out["thumb_size"] = max(88, min(360, ts))
    except (TypeError, ValueError):
        pass

    try:
        ww = int(raw.get("window_width", out["window_width"]))
        out["window_width"] = max(960, min(3840, ww))
    except (TypeError, ValueError):
        pass

    try:
        wh = int(raw.get("window_height", out["window_height"]))
        out["window_height"] = max(640, min(2160, wh))
    except (TypeError, ValueError):
        pass

    return out


def load_settings() -> dict[str, Any]:
    """Load and sanitize persisted settings from disk."""
    try:
        sp = get_settings_path()
        if sp.exists():
            data = json.loads(sp.read_text(encoding="utf-8"))
            return sanitize_settings(data)
    except Exception:
        pass
    return DEFAULT_SETTINGS.copy()


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates into existing settings, sanitize, and write atomically."""
    merged = load_settings()
    if isinstance(updates, dict):
        merged.update(updates)
    sanitized = sanitize_settings(merged)
    try:
        sp = get_settings_path()
        sp.parent.mkdir(parents=True, exist_ok=True)
        tmp = sp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(sanitized, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, sp)
    except Exception:
        pass
    return sanitized
