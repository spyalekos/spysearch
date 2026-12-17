"""SpySearch — Linux plocate file search with zoomable thumbnails, flat photo view & EXIF/GPS manager."""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import sys
import time
import webbrowser
from collections import deque
from pathlib import Path

import flet as ft

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.exif_manager import (
    ExifInfo,
    extract_exif_fast,
    format_dms,
    gmaps_url,
    has_exiftool,
    osm_url,
    strip_all_exif,
    strip_gps,
    update_exif_fields,
)
from src.i18n import load_language, save_language, t
from src.settings import load_settings, save_settings
from src.search_engine import (
    CategoryType,
    FileEntry,
    GpsFilterType,
    SortKeyType,
    format_size,
    format_ts,
    search_files,
    search_files_async,
    sort_entries,
)
from src.thumb_cache import (
    clear_thumbnail_cache,
    generate_thumbnail,
    get_cached_thumbnail,
    is_thumbnail_failed,
)
from src.tray_service import (
    TrayService,
    bring_window_to_front_x11,
    open_containing_folder,
    open_file_native,
    open_url_native,
    terminate_process_tree,
)
from src.version import __app_name__, __copyright__, __version__

CATEGORY_OPTIONS: list[tuple[CategoryType, str, ft.IconData]] = [
    ("all", "cat_all", ft.Icons.APPS),
    ("image", "cat_image", ft.Icons.PHOTO_LIBRARY),
    ("video", "cat_video", ft.Icons.MOVIE),
    ("document", "cat_document", ft.Icons.DESCRIPTION),
    ("audio", "cat_audio", ft.Icons.AUDIOTRACK),
    ("archive", "cat_archive", ft.Icons.FOLDER_ZIP),
    ("folder", "cat_folder", ft.Icons.FOLDER),
]

SORT_OPTIONS: list[tuple[SortKeyType, str]] = [
    ("mtime", "sort_mtime"),
    ("date_taken", "sort_date_taken"),
    ("ctime", "sort_ctime"),
    ("size", "sort_size"),
    ("name", "sort_name"),
    ("path", "sort_path"),
]

GPS_FILTER_OPTIONS: list[tuple[GpsFilterType, str]] = [
    ("all", "gps_all"),
    ("with_gps", "gps_with"),
    ("without_gps", "gps_without"),
]

MIN_SIZE_OPTIONS: list[tuple[int, str]] = [
    (0, "min_size_all"),
    (50, "> 50 KB"),
    (200, "> 200 KB"),
    (500, "> 500 KB"),
    (1024, "> 1 MB"),
    (5120, "> 5 MB"),
    (10240, "> 10 MB"),
    (51200, "> 50 MB"),
    (102400, "> 100 MB"),
]


_THUMB_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2)
_x11_disp = None
_x11_mod_cache: tuple[float, bool] = (0.0, False)


def _is_alt_or_ctrl_pressed_x11() -> bool:
    """Query live X11 modifier mask using a persistent Display connection (60ms cached)."""
    global _x11_disp, _x11_mod_cache
    if sys.platform != "linux" or not os.environ.get("DISPLAY"):
        return False
    now = time.monotonic()
    if (now - _x11_mod_cache[0]) < 0.06:
        return _x11_mod_cache[1]
    try:
        from Xlib import display

        if _x11_disp is None:
            _x11_disp = display.Display()
        mask = _x11_disp.screen().root.query_pointer().mask
        pressed = bool(mask & (0x08 | 0x04))
        _x11_mod_cache = (now, pressed)
        return pressed
    except Exception:
        _x11_disp = None
        _x11_mod_cache = (now, False)
        return False


def _category_icon(cat: str) -> ft.IconData:
    return {
        "image": ft.Icons.IMAGE,
        "video": ft.Icons.VIDEOCAM,
        "audio": ft.Icons.MUSIC_NOTE,
        "document": ft.Icons.DESCRIPTION,
        "archive": ft.Icons.ARCHIVE,
        "folder": ft.Icons.FOLDER,
    }.get(cat, ft.Icons.INSERT_DRIVE_FILE)


def _category_color(cat: str) -> str:
    return {
        "image": ft.Colors.BLUE_400,
        "video": ft.Colors.PURPLE_400,
        "audio": ft.Colors.TEAL_400,
        "document": ft.Colors.AMBER_400,
        "archive": ft.Colors.ORANGE_400,
        "folder": ft.Colors.LIGHT_BLUE_300,
    }.get(cat, ft.Colors.GREY_400)


async def main(page: ft.Page) -> None:
    saved = load_settings()

    page.title = f"{__app_name__} v{__version__}"
    page.theme_mode = ft.ThemeMode.DARK
    page.bgcolor = "#0F141C"
    page.padding = 0
    page.window.width = saved["window_width"]
    page.window.height = saved["window_height"]
    page.window.min_width = 960
    page.window.min_height = 640
    if saved["window_maximized"]:
        page.window.maximized = True
    page.window.prevent_close = True

    loop = asyncio.get_running_loop()

    init_cat = os.environ.get("SPYSEARCH_INIT_CATEGORY", "").strip().lower()
    init_query = os.environ.get("SPYSEARCH_INIT_QUERY", "")
    valid_cats = ("all", "image", "video", "audio", "document", "archive", "folder")

    PAGE_SIZE = 80

    # Application state (restored from persisted settings)
    state: dict = {
        "lang": load_language(),
        "query": init_query,
        "category": init_cat if init_cat in valid_cats else saved["category"],
        "home_only": saved["home_only"],
        "basename_only": saved["basename_only"],
        "include_hidden": saved["include_hidden"],
        "limit": saved["limit"],
        "min_size_kb": saved["min_size_kb"],
        "visible_count": PAGE_SIZE,
        "gps_filter": saved["gps_filter"],
        "camera_filter": "",
        "sort_by": saved["sort_by"],
        "sort_desc": saved["sort_desc"],
        "view_mode": saved["view_mode"],  # "grid" | "list"
        "thumb_size": saved["thumb_size"],
        "window_width": saved["window_width"],
        "window_height": saved["window_height"],
        "window_maximized": saved["window_maximized"],
        "multi_select": False,
        "selected_paths": set(),
        "active_entry": None,
        "active_grid": None,
        "active_list": None,
        "results": [],
        "search_seq": 0,
        "debounce_task": None,
        "thumb_task": None,
        "save_debounce_task": None,
        "load_more_task": None,
        "alt_or_ctrl_down": False,
        "last_url_open_ts": 0.0,
        "last_load_more_ts": 0.0,
        "user_busy_until": 0.0,
        "last_tap_path": "",
        "last_tap_ts": 0.0,
        "last_open_path": "",
        "last_open_ts": 0.0,
        "inspector_task": None,
        "is_loading_more": False,
        "at_scroll_bottom": False,
        "window_hidden": False,
        "is_closing": False,
    }

    def tr(key: str, **kwargs) -> str:
        return t(key, state["lang"], **kwargs)

    # Services (Flet v1.1+: append to page.services, never page.overlay)
    url_launcher = ft.UrlLauncher()
    clipboard = ft.Clipboard()
    page.services.append(url_launcher)
    page.services.append(clipboard)

    # Thumbnail image control & container registries
    thumb_controls: dict[str, list[ft.Image]] = {}
    thumb_containers: list[ft.Container] = []

    def show_snack(msg: str, is_error: bool = False) -> None:
        if not page.window.visible:
            return
        page.show_dialog(
            ft.SnackBar(
                content=ft.Text(msg, color=ft.Colors.WHITE),
                bgcolor=ft.Colors.RED_700 if is_error else ft.Colors.BLUE_700,
                duration=3000,
            )
        )

    # --- Settings Persistence Helpers ---
    def _collect_settings() -> dict:
        if page.window.maximized is not None:
            state["window_maximized"] = bool(page.window.maximized)
        if not state["window_maximized"]:
            try:
                if page.window.width and float(page.window.width) >= 960:
                    state["window_width"] = int(float(page.window.width))
                if page.window.height and float(page.window.height) >= 640:
                    state["window_height"] = int(float(page.window.height))
            except Exception:
                pass
        return {
            "lang": state["lang"],
            "limit": int(state["limit"]),
            "min_size_kb": int(state["min_size_kb"]),
            "home_only": bool(state["home_only"]),
            "basename_only": bool(state["basename_only"]),
            "include_hidden": bool(state["include_hidden"]),
            "category": state["category"],
            "sort_by": state["sort_by"],
            "sort_desc": bool(state["sort_desc"]),
            "gps_filter": state["gps_filter"],
            "view_mode": state["view_mode"],
            "thumb_size": int(state["thumb_size"]),
            "window_width": int(state["window_width"]),
            "window_height": int(state["window_height"]),
            "window_maximized": bool(state["window_maximized"]),
        }

    def _persist_settings_now() -> None:
        save_settings(_collect_settings())

    def _schedule_persist_settings(delay: float = 0.35) -> None:
        if state["save_debounce_task"] and not state["save_debounce_task"].done():
            state["save_debounce_task"].cancel()

        async def _delayed_save() -> None:
            await asyncio.sleep(delay)
            if not state["is_closing"]:
                _persist_settings_now()

        state["save_debounce_task"] = page.run_task(_delayed_save)

    # --- Tray & Window Lifecycle ---
    def toggle_window() -> None:
        if state["is_closing"]:
            return
        if not state["window_hidden"] and page.window.visible:
            state["window_hidden"] = True
            page.window.visible = False
            page.update()
        else:
            state["window_hidden"] = False
            page.window.visible = True
            page.update()
            bring_window_to_front_x11(page.title or __app_name__)

    async def safe_exit_async() -> None:
        if state["is_closing"]:
            return
        state["is_closing"] = True
        try:
            page.window.visible = False
            page.window.prevent_close = False
            page.update()
        except Exception:
            pass
        _persist_settings_now()
        tray_service.stop()
        for task_key in ("save_debounce_task", "load_more_task", "debounce_task", "thumb_task", "inspector_task"):
            t_obj = state.get(task_key)
            if t_obj and not t_obj.done():
                t_obj.cancel()
        try:
            await asyncio.wait_for(page.window.destroy(), timeout=0.05)
        except Exception:
            pass
        terminate_process_tree()

    def trigger_exit() -> None:
        page.run_task(safe_exit_async)

    tray_service = TrayService(on_toggle=toggle_window, on_exit=trigger_exit, loop=loop, lang=state["lang"])

    async def on_window_event(e: ft.WindowEvent) -> None:
        if e.type == ft.WindowEventType.CLOSE:
            await safe_exit_async()
        elif e.type in (
            ft.WindowEventType.RESIZED,
            ft.WindowEventType.MAXIMIZE,
            ft.WindowEventType.UNMAXIMIZE,
        ):
            if page.window.maximized is not None:
                state["window_maximized"] = bool(page.window.maximized)
            if not state["window_maximized"]:
                try:
                    if page.window.width and float(page.window.width) >= 960:
                        state["window_width"] = int(float(page.window.width))
                    if page.window.height and float(page.window.height) >= 640:
                        state["window_height"] = int(float(page.window.height))
                except Exception:
                    pass
            _schedule_persist_settings()

    page.window.on_event = on_window_event

    # --- Keyboard tracking for Alt/Ctrl fallback ---
    def on_keyboard(e: ft.KeyboardEvent) -> None:
        state["alt_or_ctrl_down"] = bool(e.alt or e.ctrl)

    page.on_keyboard_event = on_keyboard

    # --- UI Controls ---
    progress_ring = ft.ProgressRing(width=18, height=18, stroke_width=2.5, visible=False)
    status_text = ft.Text(tr("status_ready"), size=12, color=ft.Colors.BLUE_GREY_300)

    def _input_border() -> ft.OutlineInputBorder:
        return ft.OutlineInputBorder(
            border_radius=10,
            side=ft.BorderSide(width=1, color=ft.Colors.BLUE_GREY_700),
        )

    def _mark_user_activity(duration: float = 0.35) -> None:
        state["user_busy_until"] = max(state["user_busy_until"], time.monotonic() + duration)

    def _on_search_change(e) -> None:
        _mark_user_activity(0.35)
        val = e.data if isinstance(e.data, str) else (e.control.value or "")
        state["query"] = val
        q_stripped = val.strip()
        if 0 < len(q_stripped) < 2:
            state["search_seq"] += 1
            if state["debounce_task"] and not state["debounce_task"].done():
                state["debounce_task"].cancel()
            progress_ring.visible = False
            status_text.value = tr("status_min_chars")
            progress_ring.update()
            status_text.update()
            return
        schedule_search(immediate=False)

    def _on_search_submit(e) -> None:
        val = e.data if isinstance(e.data, str) else (e.control.value or "")
        state["query"] = val
        schedule_search(immediate=True)

    def _clear_search(e) -> None:
        search_field.value = ""
        state["query"] = ""
        search_field.update()
        schedule_search(immediate=True)

    clear_search_btn = ft.IconButton(
        icon=ft.Icons.CLEAR,
        icon_size=16,
        tooltip=tr("search_clear_tooltip"),
        on_click=_clear_search,
    )

    search_field = ft.TextField(
        value=init_query,
        hint_text=tr("search_hint"),
        prefix_icon=ft.Icons.SEARCH,
        suffix=clear_search_btn,
        autofocus=True,
        dense=True,
        expand=True,
        text_size=14,
        bgcolor="#161D28",
        border=_input_border(),
        on_change=_on_search_change,
        on_submit=_on_search_submit,
    )

    search_btn = ft.Button(
        content=ft.Text(tr("search_btn"), size=13),
        icon=ft.Icons.SEARCH,
        on_click=lambda e: schedule_search(immediate=True),
    )

    def _on_camera_change(e) -> None:
        val = e.control.value or ""
        state["camera_filter"] = val
        if 0 < len(val.strip()) < 2:
            return
        schedule_search(immediate=False)

    def _on_camera_submit(e) -> None:
        state["camera_filter"] = e.control.value or ""
        schedule_search(immediate=True)

    camera_field = ft.TextField(
        hint_text=tr("camera_hint"),
        prefix_icon=ft.Icons.CAMERA_ALT,
        dense=True,
        width=220,
        text_size=12,
        bgcolor="#161D28",
        border=_input_border(),
        visible=(state["category"] == "image"),
        on_change=_on_camera_change,
        on_submit=_on_camera_submit,
    )

    home_only_cb = ft.Checkbox(
        label=tr("home_only"),
        value=bool(state["home_only"]),
        on_change=lambda e: _on_filter_change("home_only", bool(e.control.value)),
    )

    basename_cb = ft.Checkbox(
        label=tr("basename_only"),
        value=bool(state["basename_only"]),
        on_change=lambda e: _on_filter_change("basename_only", bool(e.control.value)),
    )

    include_hidden_cb = ft.Checkbox(
        label=tr("include_hidden"),
        value=bool(state["include_hidden"]),
        on_change=lambda e: _on_filter_change("include_hidden", bool(e.control.value)),
    )

    sort_dropdown = ft.Dropdown(
        label=tr("sort_label"),
        value=state["sort_by"],
        width=165,
        dense=True,
        text_size=12,
        bgcolor="#161D28",
        border=_input_border(),
        options=[ft.dropdown.Option(k, tr(lbl_key)) for k, lbl_key in SORT_OPTIONS],
        on_select=lambda e: _on_filter_change("sort_by", e.control.value),
    )

    sort_dir_btn = ft.IconButton(
        icon=ft.Icons.ARROW_DOWNWARD if state["sort_desc"] else ft.Icons.ARROW_UPWARD,
        tooltip=tr("sort_dir_tooltip"),
        on_click=lambda e: _toggle_sort_dir(),
    )

    gps_dropdown = ft.Dropdown(
        label=tr("gps_filter_label"),
        value=state["gps_filter"],
        width=155,
        dense=True,
        text_size=12,
        bgcolor="#161D28",
        border=_input_border(),
        visible=(state["category"] == "image"),
        options=[ft.dropdown.Option(k, tr(lbl_key)) for k, lbl_key in GPS_FILTER_OPTIONS],
        on_select=lambda e: _on_filter_change("gps_filter", e.control.value),
    )

    min_size_dropdown = ft.Dropdown(
        label=tr("min_size_label"),
        value=str(state["min_size_kb"]),
        width=130,
        dense=True,
        text_size=12,
        bgcolor="#161D28",
        border=_input_border(),
        options=[
            ft.dropdown.Option(str(kb), tr(lbl) if kb == 0 else lbl)
            for kb, lbl in MIN_SIZE_OPTIONS
        ],
        on_select=lambda e: _on_filter_change("min_size_kb", int(e.control.value or 0)),
    )

    limit_dropdown = ft.Dropdown(
        label=tr("limit_label"),
        value=str(state["limit"]),
        width=115,
        dense=True,
        text_size=12,
        bgcolor="#161D28",
        border=_input_border(),
        options=[
            ft.dropdown.Option("200", "200"),
            ft.dropdown.Option("400", "400"),
            ft.dropdown.Option("1000", "1000"),
            ft.dropdown.Option("2500", "2500"),
            ft.dropdown.Option("5000", "5000"),
            ft.dropdown.Option("10000", "10000"),
        ],
        on_select=lambda e: _on_filter_change("limit", int(e.control.value or 400)),
    )

    zoom_label = ft.Text(f"{state['thumb_size']}px", size=12, color=ft.Colors.BLUE_GREY_200, width=44)
    zoom_slider = ft.Slider(
        min=88,
        max=360,
        divisions=27,
        value=state["thumb_size"],
        width=120,
        tooltip=tr("zoom_tooltip"),
        on_change=lambda e: set_zoom(int(float(e.control.value))),
    )

    view_toggle_btn = ft.IconButton(
        icon=ft.Icons.VIEW_LIST if state["view_mode"] == "grid" else ft.Icons.GRID_VIEW,
        tooltip=tr("view_toggle_tooltip"),
        on_click=lambda e: _toggle_view_mode(),
    )

    multi_select_btn = ft.IconButton(
        icon=ft.Icons.CHECK_BOX_OUTLINE_BLANK,
        tooltip=tr("multi_select_tooltip"),
        on_click=lambda e: _toggle_multi_select(),
    )

    batch_count_text = ft.Text(tr("batch_selected", cnt=0), size=12, weight=ft.FontWeight.BOLD, key="batch_count")
    batch_strip_gps_btn = ft.Button(
        content=ft.Text(tr("batch_strip_gps")),
        icon=ft.Icons.LOCATION_OFF,
        on_click=lambda e: page.run_task(run_batch_strip_gps),
    )
    batch_strip_exif_btn = ft.Button(
        content=ft.Text(tr("batch_strip_exif")),
        icon=ft.Icons.CLEANING_SERVICES,
        on_click=lambda e: page.run_task(run_batch_strip_exif),
    )
    batch_select_all_btn = ft.OutlinedButton(
        content=ft.Text(tr("batch_select_all")),
        on_click=lambda e: _select_all_visible(),
    )
    batch_clear_btn = ft.TextButton(
        content=ft.Text(tr("batch_clear")),
        on_click=lambda e: _clear_selection(),
    )

    batch_bar = ft.Container(
        visible=False,
        bgcolor="#1A2433",
        padding=ft.Padding.symmetric(horizontal=12, vertical=6),
        border=ft.Border.all(width=1, color=ft.Colors.BLUE_800),
        border_radius=8,
        content=ft.Row(
            spacing=8,
            controls=[
                batch_count_text,
                batch_strip_gps_btn,
                batch_strip_exif_btn,
                batch_select_all_btn,
                batch_clear_btn,
            ],
        ),
    )

    # Category chips row
    category_row = ft.Row(spacing=6, wrap=True)

    def rebuild_category_chips() -> None:
        chips: list[ft.Control] = []
        for key, lbl_key, icon in CATEGORY_OPTIONS:
            selected = state["category"] == key
            chips.append(
                ft.Chip(
                    label=ft.Text(tr(lbl_key), size=12),
                    leading=ft.Icon(icon, size=16),
                    selected=selected,
                    selected_color=ft.Colors.BLUE_800,
                    on_select=lambda e, k=key: _select_category(k),
                )
            )
        category_row.controls = chips

    # Main results container (fresh GridView / ListView per render for O(1) diff)
    empty_state_text = ft.Text(tr("empty_state"), size=14, color=ft.Colors.BLUE_GREY_300)
    empty_state = ft.Container(
        alignment=ft.Alignment(0, 0),
        content=ft.Column(
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=8,
            controls=[
                ft.Icon(ft.Icons.SEARCH_OFF, size=48, color=ft.Colors.BLUE_GREY_500),
                empty_state_text,
            ],
        ),
    )
    results_host = ft.Container(
        expand=True,
        content=empty_state,
    )

    def on_grid_scroll(e: ft.ScrollEvent) -> None:
        _mark_user_activity(0.25)
        if not e.scroll_delta:
            return
        dy = e.scroll_delta.y
        if dy == 0:
            return
        is_mod = _is_alt_or_ctrl_pressed_x11() or state["alt_or_ctrl_down"]
        if is_mod:
            step = -20 if dy > 0 else 20
            set_zoom(state["thumb_size"] + step)
        elif dy > 0 and state["at_scroll_bottom"]:
            _maybe_trigger_load_more()

    results_gesture = ft.GestureDetector(
        expand=True,
        on_scroll=on_grid_scroll,
        content=results_host,
    )

    # --- Inspector Panel (Right Side) ---
    inspector_content = ft.Column(
        spacing=10,
        scroll=ft.ScrollMode.AUTO,
    )
    inspector_panel = ft.Container(
        width=360,
        bgcolor="#141B24",
        border=ft.Border.only(left=ft.BorderSide(width=1, color=ft.Colors.BLUE_GREY_800)),
        padding=ft.Padding.all(12),
        visible=False,
        content=inspector_content,
    )

    def _build_inspector(entry: FileEntry | None, preloaded_preview: str | None = None) -> None:
        if entry is None:
            inspector_panel.visible = False
            inspector_panel.update()
            return

        inspector_panel.visible = True
        exif = entry.exif
        if entry.category == "image" and (exif is None or not exif.raw_tags):
            exif = extract_exif_fast(entry.path, entry.mtime_ns, full_tags=True)
            entry.exif = exif

        preview_src = preloaded_preview or get_cached_thumbnail(entry.path, entry.mtime_ns, entry.size)
        if not preview_src and entry.category == "image":
            preview_src = generate_thumbnail(entry.path, entry.mtime_ns, entry.size)

        if preview_src:
            preview_widget: ft.Control = ft.Container(
                height=190,
                bgcolor="#0B0F15",
                border_radius=8,
                alignment=ft.Alignment(0, 0),
                content=ft.Image(
                    src=preview_src,
                    fit=ft.BoxFit.CONTAIN,
                    gapless_playback=True,
                    height=184,
                ),
            )
        else:
            preview_widget = ft.Container(
                height=110,
                bgcolor="#0B0F15",
                border_radius=8,
                alignment=ft.Alignment(0, 0),
                content=ft.Icon(_category_icon(entry.category), size=52, color=_category_color(entry.category)),
            )

        controls: list[ft.Control] = [
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Text(tr("inspector_title"), size=14, weight=ft.FontWeight.BOLD),
                    ft.IconButton(
                        icon=ft.Icons.CLOSE,
                        icon_size=18,
                        tooltip=tr("close_btn"),
                        on_click=lambda e: _select_entry(None),
                    ),
                ],
            ),
            preview_widget,
            ft.Text(entry.name, size=13, weight=ft.FontWeight.BOLD, selectable=True),
            ft.Text(entry.parent, size=11, color=ft.Colors.BLUE_GREY_300, selectable=True),
            ft.Row(
                spacing=6,
                wrap=True,
                controls=[
                    ft.Button(
                        content=ft.Text(tr("open_btn"), size=12),
                        icon=ft.Icons.OPEN_IN_NEW,
                        on_click=lambda e, p=entry.path: open_file_native(p),
                    ),
                    ft.OutlinedButton(
                        content=ft.Text(tr("folder_btn"), size=12),
                        icon=ft.Icons.FOLDER_OPEN,
                        on_click=lambda e, p=entry.path: open_containing_folder(p),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.COPY,
                        tooltip=tr("copy_path_tooltip"),
                        on_click=lambda e, p=entry.path: page.run_task(_copy_text, p, tr("path_copied")),
                    ),
                ],
            ),
            ft.Divider(height=1, color=ft.Colors.BLUE_GREY_800),
            _kv_row(tr("size_label"), format_size(entry.size, entry.is_dir, state["lang"])),
            _kv_row(tr("modified_label"), format_ts(entry.mtime)),
            _kv_row(tr("created_label"), format_ts(entry.ctime)),
        ]

        if entry.category == "image" and exif:
            if exif.width and exif.height:
                controls.append(_kv_row(tr("resolution_label"), f"{exif.width} × {exif.height} px"))
            if exif.date_taken_str:
                controls.append(_kv_row(tr("date_taken_label"), exif.date_taken_str))
            cam = " ".join(x for x in (exif.camera_make, exif.camera_model) if x).strip()
            if cam:
                controls.append(_kv_row(tr("camera_label"), cam))
            if exif.lens_model:
                controls.append(_kv_row(tr("lens_label"), exif.lens_model))
            exposure_parts = [x for x in (exif.iso, exif.aperture, exif.shutter_speed, exif.focal_length) if x]
            if exposure_parts:
                controls.append(_kv_row(tr("exposure_label"), " • ".join(exposure_parts)))

            # GPS Card
            controls.append(ft.Divider(height=1, color=ft.Colors.BLUE_GREY_800))
            if exif.has_gps and exif.lat is not None and exif.lon is not None:
                lat_dms = format_dms(exif.lat, True)
                lon_dms = format_dms(exif.lon, False)
                alt_txt = f"\n{tr('gps_altitude', alt=exif.altitude)}" if exif.altitude is not None else ""
                coords_str = f"{exif.lat:.6f}, {exif.lon:.6f}"
                controls.append(
                    ft.Container(
                        bgcolor="#13261F",
                        border=ft.Border.all(width=1, color=ft.Colors.GREEN_800),
                        border_radius=8,
                        padding=ft.Padding.all(10),
                        content=ft.Column(
                            spacing=6,
                            controls=[
                                ft.Row(
                                    spacing=6,
                                    controls=[
                                        ft.Icon(ft.Icons.LOCATION_ON, color=ft.Colors.GREEN_400, size=18),
                                        ft.Text(tr("gps_data_title"), size=12, weight=ft.FontWeight.BOLD),
                                    ],
                                ),
                                ft.Text(f"{coords_str}\n{lat_dms}\n{lon_dms}{alt_txt}", size=11, selectable=True),
                                ft.Row(
                                    spacing=6,
                                    wrap=True,
                                    controls=[
                                        ft.Button(
                                            content=ft.Text("OpenStreetMap", size=11),
                                            icon=ft.Icons.MAP,
                                            on_click=lambda e, la=exif.lat, lo=exif.lon: page.run_task(
                                                _open_url, osm_url(la, lo)
                                            ),
                                        ),
                                        ft.OutlinedButton(
                                            content=ft.Text("Google Maps", size=11),
                                            on_click=lambda e, la=exif.lat, lo=exif.lon: page.run_task(
                                                _open_url, gmaps_url(la, lo)
                                            ),
                                        ),
                                        ft.IconButton(
                                            icon=ft.Icons.COPY,
                                            icon_size=16,
                                            tooltip=tr("gps_copy_tooltip"),
                                            on_click=lambda e, c=coords_str: page.run_task(
                                                _copy_text, c, tr("gps_copied")
                                            ),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    )
                )
            else:
                controls.append(
                    ft.Text(tr("gps_none"), size=11, color=ft.Colors.BLUE_GREY_400)
                )

            # EXIF Management buttons
            controls.append(
                ft.Row(
                    spacing=6,
                    wrap=True,
                    controls=[
                        ft.OutlinedButton(
                            content=ft.Text(tr("exif_edit_btn"), size=11),
                            icon=ft.Icons.EDIT,
                            on_click=lambda e, ent=entry: _open_exif_edit_dialog(ent),
                        ),
                        ft.OutlinedButton(
                            content=ft.Text(tr("exif_strip_gps_btn"), size=11),
                            icon=ft.Icons.LOCATION_OFF,
                            disabled=not exif.has_gps,
                            on_click=lambda e, p=entry.path: page.run_task(_strip_single_gps, p),
                        ),
                        ft.OutlinedButton(
                            content=ft.Text(tr("exif_strip_all_btn"), size=11),
                            icon=ft.Icons.DELETE_SWEEP,
                            disabled=not exif.has_exif,
                            on_click=lambda e, p=entry.path: page.run_task(_strip_single_exif, p),
                        ),
                    ],
                )
            )

            # All EXIF Tags
            if exif.raw_tags:
                controls.append(ft.Divider(height=1, color=ft.Colors.BLUE_GREY_800))
                controls.append(ft.Text(tr("exif_all_tags", cnt=len(exif.raw_tags)), size=12, weight=ft.FontWeight.BOLD))
                for k, v in sorted(exif.raw_tags.items()):
                    controls.append(_kv_row(k, v))

        inspector_content.controls = controls
        inspector_panel.update()

    def _kv_row(key: str, value: str) -> ft.Row:
        return ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.START,
            controls=[
                ft.Text(key, size=11, color=ft.Colors.BLUE_GREY_300, width=110),
                ft.Text(value, size=11, selectable=True, expand=True, text_align=ft.TextAlign.RIGHT),
            ],
        )

    async def _copy_text(txt: str, notice: str) -> None:
        await clipboard.set(txt)
        show_snack(notice)

    async def _open_url(url: str) -> None:
        now = time.monotonic()
        if now - state["last_url_open_ts"] < 1.5:
            return
        state["last_url_open_ts"] = now
        try:
            open_url_native(url)
        except Exception:
            try:
                await url_launcher.launch_url(url)
            except Exception:
                webbrowser.open(url)

    # --- EXIF Editing & Stripping Actions ---
    async def _strip_single_gps(path: str) -> None:
        ok, msg = await asyncio.to_thread(strip_gps, [path], state["lang"])
        show_snack(msg, is_error=(ok == 0))
        if ok > 0 and state["active_entry"] and state["active_entry"].path == path:
            state["active_entry"].exif = await asyncio.to_thread(
                extract_exif_fast, path, state["active_entry"].mtime_ns
            )
            _build_inspector(state["active_entry"])

    async def _strip_single_exif(path: str) -> None:
        ok, msg = await asyncio.to_thread(strip_all_exif, [path], state["lang"])
        show_snack(msg, is_error=(ok == 0))
        if ok > 0 and state["active_entry"] and state["active_entry"].path == path:
            state["active_entry"].exif = await asyncio.to_thread(
                extract_exif_fast, path, state["active_entry"].mtime_ns
            )
            _build_inspector(state["active_entry"])

    async def run_batch_strip_gps() -> None:
        paths = list(state["selected_paths"])
        if not paths:
            show_snack(tr("batch_select_first"), is_error=True)
            return
        ok, msg = await asyncio.to_thread(strip_gps, paths, state["lang"])
        show_snack(msg, is_error=(ok == 0))
        schedule_search(immediate=True)

    async def run_batch_strip_exif() -> None:
        paths = list(state["selected_paths"])
        if not paths:
            show_snack(tr("batch_select_first"), is_error=True)
            return
        ok, msg = await asyncio.to_thread(strip_all_exif, paths, state["lang"])
        show_snack(msg, is_error=(ok == 0))
        schedule_search(immediate=True)

    def _open_exif_edit_dialog(entry: FileEntry) -> None:
        exif = entry.exif or ExifInfo()
        date_tf = ft.TextField(
            label=tr("exif_date_label"),
            value=exif.date_taken_str,
            border=_input_border(),
            dense=True,
        )
        artist_tf = ft.TextField(
            label=tr("exif_artist_label"),
            value=exif.artist,
            border=_input_border(),
            dense=True,
        )
        copy_tf = ft.TextField(
            label=tr("exif_copyright_label"),
            value=exif.copyright,
            border=_input_border(),
            dense=True,
        )
        desc_tf = ft.TextField(
            label=tr("exif_desc_label"),
            value=exif.description,
            border=_input_border(),
            multiline=True,
            min_lines=2,
            max_lines=3,
        )

        async def _save(e) -> None:
            ok, msg = await asyncio.to_thread(
                update_exif_fields,
                entry.path,
                date_tf.value or None,
                artist_tf.value,
                copy_tf.value,
                desc_tf.value,
                state["lang"],
            )
            page.pop_dialog()
            show_snack(msg, is_error=not ok)
            if ok:
                entry.exif = await asyncio.to_thread(extract_exif_fast, entry.path, entry.mtime_ns)
                _build_inspector(entry)

        dlg = ft.AlertDialog(
            title=ft.Text(tr("exif_edit_title", name=entry.name), size=15),
            content=ft.Container(
                width=420,
                content=ft.Column(
                    tight=True,
                    spacing=10,
                    controls=[date_tf, artist_tf, copy_tf, desc_tf],
                ),
            ),
            actions=[
                ft.TextButton(content=ft.Text(tr("cancel_btn")), on_click=lambda e: page.pop_dialog()),
                ft.Button(content=ft.Text(tr("save_btn")), on_click=lambda e: page.run_task(_save, e)),
            ],
        )
        page.show_dialog(dlg)

    def _open_help_dialog() -> None:
        exiftool_ok = tr("yes") if has_exiftool() else tr("no_exiftool")
        dlg = ft.AlertDialog(
            title=ft.Text(tr("help_title", app=__app_name__, ver=__version__), size=16),
            content=ft.Container(
                width=460,
                content=ft.Column(
                    tight=True,
                    spacing=8,
                    controls=[
                        ft.Text(tr("help_desc"), size=13),
                        ft.Divider(height=1, color=ft.Colors.BLUE_GREY_800),
                        ft.Text(tr("help_shortcuts_title"), size=13, weight=ft.FontWeight.BOLD),
                        ft.Text(tr("help_s1"), size=12),
                        ft.Text(tr("help_s2"), size=12),
                        ft.Text(tr("help_s3"), size=12),
                        ft.Text(tr("help_s4"), size=12),
                        ft.Text(tr("help_s5"), size=12),
                        ft.Divider(height=1, color=ft.Colors.BLUE_GREY_800),
                        ft.Text(tr("help_exiftool", status=exiftool_ok), size=11, color=ft.Colors.BLUE_GREY_300),
                        ft.Text(__copyright__, size=11, color=ft.Colors.BLUE_GREY_400),
                    ],
                ),
            ),
            actions=[
                ft.OutlinedButton(
                    content=ft.Text(tr("clear_cache_btn")),
                    on_click=lambda e: _clear_cache_action(),
                ),
                ft.Button(
                    content=ft.Text(tr("creator_btn")),
                    icon=ft.Icons.OPEN_IN_NEW,
                    on_click=lambda e: page.run_task(_open_url, "https://github.com/spyalekos"),
                ),
                ft.TextButton(content=ft.Text(tr("close_btn")), on_click=lambda e: page.pop_dialog()),
            ],
        )
        page.show_dialog(dlg)

    def _clear_cache_action() -> None:
        removed = clear_thumbnail_cache()
        page.pop_dialog()
        show_snack(tr("cache_cleared", cnt=removed))

    # --- Selection & View Helpers ---
    def _update_batch_bar() -> None:
        cnt = len(state["selected_paths"])
        batch_bar.visible = state["multi_select"]
        batch_count_text.value = tr("batch_selected", cnt=cnt)
        batch_bar.update()

    def _toggle_multi_select() -> None:
        state["multi_select"] = not state["multi_select"]
        multi_select_btn.icon = (
            ft.Icons.CHECK_BOX if state["multi_select"] else ft.Icons.CHECK_BOX_OUTLINE_BLANK
        )
        if not state["multi_select"]:
            state["selected_paths"].clear()
        multi_select_btn.update()
        _update_batch_bar()
        _render_results()

    def _select_all_visible() -> None:
        for ent in state["results"]:
            if ent.category == "image":
                state["selected_paths"].add(ent.path)
        _update_batch_bar()
        _render_results()

    def _clear_selection() -> None:
        state["selected_paths"].clear()
        _update_batch_bar()
        _render_results()

    def _open_entry_dedup(path: str) -> None:
        if state["inspector_task"] and not state["inspector_task"].done():
            state["inspector_task"].cancel()
        now = time.monotonic()
        if path == state["last_open_path"] and (now - state["last_open_ts"]) < 0.6:
            return
        state["last_open_path"] = path
        state["last_open_ts"] = now
        _mark_user_activity(0.5)
        open_file_native(path)

    async def _delayed_select_entry(entry: FileEntry) -> None:
        await asyncio.sleep(0.24)
        if state["is_closing"]:
            return
        if entry.category == "image":
            if entry.exif is None or not entry.exif.raw_tags:
                entry.exif = await asyncio.to_thread(extract_exif_fast, entry.path, entry.mtime_ns, True)
            preview = get_cached_thumbnail(entry.path, entry.mtime_ns, entry.size)
            if not preview:
                preview = await asyncio.to_thread(generate_thumbnail, entry.path, entry.mtime_ns, entry.size)
        else:
            preview = None
        state["active_entry"] = entry
        _build_inspector(entry, preloaded_preview=preview)

    def _on_card_tap(entry: FileEntry) -> None:
        _mark_user_activity(0.35)
        now = time.monotonic()
        if entry.path == state["last_tap_path"] and (now - state["last_tap_ts"]) < 0.45:
            state["last_tap_path"] = ""
            _open_entry_dedup(entry.path)
            return
        state["last_tap_path"] = entry.path
        state["last_tap_ts"] = now
        if state["inspector_task"] and not state["inspector_task"].done():
            state["inspector_task"].cancel()
        state["inspector_task"] = page.run_task(_delayed_select_entry, entry)

    def _select_entry(entry: FileEntry | None) -> None:
        state["active_entry"] = entry
        _build_inspector(entry)

    def _on_item_check(path: str, checked: bool) -> None:
        if checked:
            state["selected_paths"].add(path)
        else:
            state["selected_paths"].discard(path)
        _update_batch_bar()

    def set_zoom(new_size: int) -> None:
        _mark_user_activity(0.35)
        clamped = max(88, min(360, int(new_size)))
        if clamped == state["thumb_size"]:
            return
        state["thumb_size"] = clamped
        _schedule_persist_settings()
        zoom_slider.value = clamped
        zoom_label.value = f"{clamped}px"
        thumb_h = max(64, int(clamped * 0.78))
        for tc in thumb_containers:
            tc.height = thumb_h
        zoom_slider.update()
        zoom_label.update()
        if state["view_mode"] == "grid" and state["active_grid"] is not None:
            grid = state["active_grid"]
            for c in grid.controls:
                c._isolated = False
            grid.max_extent = clamped + 28
            grid.update()
            for c in grid.controls:
                c._isolated = True
        else:
            _render_results()

    def _toggle_view_mode() -> None:
        state["view_mode"] = "list" if state["view_mode"] == "grid" else "grid"
        _persist_settings_now()
        is_grid = state["view_mode"] == "grid"
        view_toggle_btn.icon = ft.Icons.VIEW_LIST if is_grid else ft.Icons.GRID_VIEW
        view_toggle_btn.update()
        _render_results()

    def _can_resort_in_memory(new_sort_by: str) -> bool:
        if not state["results"]:
            return False
        if new_sort_by == "date_taken":
            return all(e.category != "image" or e.exif is not None for e in state["results"])
        return True

    def _toggle_sort_dir() -> None:
        state["sort_desc"] = not state["sort_desc"]
        _persist_settings_now()
        sort_dir_btn.icon = ft.Icons.ARROW_DOWNWARD if state["sort_desc"] else ft.Icons.ARROW_UPWARD
        sort_dir_btn.update()
        if _can_resort_in_memory(state["sort_by"]):
            sort_entries(state["results"], state["sort_by"], bool(state["sort_desc"]))
            _render_results()
            _enqueue_thumbs(state["results"][: state["visible_count"]], state["search_seq"], reset=True)
        else:
            schedule_search(immediate=True)

    def _on_filter_change(key: str, value) -> None:
        state[key] = value
        _persist_settings_now()
        if key == "sort_by" and _can_resort_in_memory(str(value)):
            sort_entries(state["results"], state["sort_by"], bool(state["sort_desc"]))
            _render_results()
            _enqueue_thumbs(state["results"][: state["visible_count"]], state["search_seq"], reset=True)
        else:
            schedule_search(immediate=True)

    def _select_category(cat: CategoryType) -> None:
        state["category"] = cat
        _persist_settings_now()
        is_photo_mode = cat == "image"
        gps_dropdown.visible = is_photo_mode
        camera_field.visible = is_photo_mode
        rebuild_category_chips()
        category_row.update()
        gps_dropdown.update()
        camera_field.update()
        schedule_search(immediate=True)

    # --- Rendering Results ---
    def _build_grid_card(entry: FileEntry) -> ft.Control:
        thumb_h = max(64, int(state["thumb_size"] * 0.78))
        cached = get_cached_thumbnail(entry.path, entry.mtime_ns, entry.size)
        is_media = entry.category in ("image", "video")
        if cached:
            img_ctrl = ft.Image(
                src=cached,
                fit=ft.BoxFit.COVER,
                gapless_playback=True,
                left=0,
                top=0,
                right=0,
                bottom=0,
            )
            thumb_controls.setdefault(entry.path, []).append(img_ctrl)
            media_box: ft.Control = img_ctrl
        elif is_media:
            img_ctrl = ft.Image(
                src="",
                fit=ft.BoxFit.COVER,
                gapless_playback=True,
                visible=False,
                left=0,
                top=0,
                right=0,
                bottom=0,
            )
            thumb_controls.setdefault(entry.path, []).append(img_ctrl)
            media_box = ft.Stack(
                left=0,
                top=0,
                right=0,
                bottom=0,
                controls=[
                    ft.Container(
                        left=0,
                        top=0,
                        right=0,
                        bottom=0,
                        alignment=ft.Alignment(0, 0),
                        content=ft.Icon(_category_icon(entry.category), size=40, color=_category_color(entry.category)),
                    ),
                    img_ctrl,
                ],
            )
        else:
            media_box = ft.Container(
                left=0,
                top=0,
                right=0,
                bottom=0,
                alignment=ft.Alignment(0, 0),
                content=ft.Icon(_category_icon(entry.category), size=44, color=_category_color(entry.category)),
            )

        overlay_badges: list[ft.Control] = []
        if entry.exif and entry.exif.has_gps:
            overlay_badges.append(
                ft.Container(
                    right=6,
                    top=6,
                    bgcolor="#AA103A20",
                    border_radius=6,
                    padding=ft.Padding.symmetric(horizontal=5, vertical=2),
                    content=ft.Icon(ft.Icons.LOCATION_ON, size=14, color=ft.Colors.GREEN_300),
                )
            )
        if state["multi_select"] and entry.category == "image":
            overlay_badges.append(
                ft.Container(
                    left=4,
                    top=4,
                    bgcolor="#AA0F141C",
                    border_radius=6,
                    content=ft.Checkbox(
                        value=entry.path in state["selected_paths"],
                        on_change=lambda e, p=entry.path: _on_item_check(p, bool(e.control.value)),
                    ),
                )
            )

        thumb_area = ft.Container(
            height=thumb_h,
            bgcolor="#0B0F15",
            border_radius=8,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.Stack(controls=[media_box, *overlay_badges]),
        )
        thumb_containers.append(thumb_area)

        sub_info = (
            entry.exif.date_taken_str
            if (entry.exif and entry.exif.date_taken_str)
            else f"{format_size(entry.size, entry.is_dir, state['lang'])} • {format_ts(entry.mtime)}"
        )

        card_inner = ft.Column(
            spacing=4,
            controls=[
                thumb_area,
                ft.Text(
                    entry.name,
                    size=12,
                    weight=ft.FontWeight.W_500,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    sub_info,
                    size=10,
                    color=ft.Colors.BLUE_GREY_300,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
        )

        card = ft.Container(
            bgcolor="#161E29",
            border=ft.Border.all(width=1, color=ft.Colors.BLUE_GREY_800),
            border_radius=10,
            padding=ft.Padding.all(6),
            tooltip=entry.path,
            on_click=lambda e, ent=entry: _on_card_tap(ent),
            content=card_inner,
        )
        card._isolated = True
        return card

    def _build_list_row(entry: FileEntry) -> ft.Control:
        row_thumb_sz = max(36, min(128, state["thumb_size"] // 2))
        cached = get_cached_thumbnail(entry.path, entry.mtime_ns, entry.size)
        if cached:
            img_ctrl = ft.Image(
                src=cached,
                width=row_thumb_sz,
                height=row_thumb_sz,
                fit=ft.BoxFit.COVER,
                gapless_playback=True,
                border_radius=6,
            )
            thumb_controls.setdefault(entry.path, []).append(img_ctrl)
            leading: ft.Control = img_ctrl
        elif entry.category in ("image", "video"):
            img_ctrl = ft.Image(
                src="",
                width=row_thumb_sz,
                height=row_thumb_sz,
                fit=ft.BoxFit.COVER,
                gapless_playback=True,
                border_radius=6,
                visible=False,
            )
            thumb_controls.setdefault(entry.path, []).append(img_ctrl)
            leading = ft.Stack(
                width=row_thumb_sz,
                height=row_thumb_sz,
                controls=[
                    ft.Container(
                        width=row_thumb_sz,
                        height=row_thumb_sz,
                        alignment=ft.Alignment(0, 0),
                        bgcolor="#0B0F15",
                        border_radius=6,
                        content=ft.Icon(_category_icon(entry.category), size=22, color=_category_color(entry.category)),
                    ),
                    img_ctrl,
                ],
            )
        else:
            leading = ft.Container(
                width=row_thumb_sz,
                height=row_thumb_sz,
                alignment=ft.Alignment(0, 0),
                bgcolor="#0B0F15",
                border_radius=6,
                content=ft.Icon(_category_icon(entry.category), size=22, color=_category_color(entry.category)),
            )

        gps_badge = (
            ft.Icon(ft.Icons.LOCATION_ON, size=16, color=ft.Colors.GREEN_400, tooltip=tr("has_gps_tooltip"))
            if (entry.exif and entry.exif.has_gps)
            else ft.Container(width=0)
        )

        row_controls: list[ft.Control] = []
        if state["multi_select"] and entry.category == "image":
            row_controls.append(
                ft.Checkbox(
                    value=entry.path in state["selected_paths"],
                    on_change=lambda e, p=entry.path: _on_item_check(p, bool(e.control.value)),
                )
            )
        row_controls.extend(
            [
                leading,
                ft.Column(
                    spacing=2,
                    expand=True,
                    controls=[
                        ft.Text(entry.name, size=13, weight=ft.FontWeight.W_500, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(entry.parent, size=11, color=ft.Colors.BLUE_GREY_400, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                ),
                gps_badge,
                ft.Text(format_size(entry.size, entry.is_dir, state["lang"]), size=12, width=80, text_align=ft.TextAlign.RIGHT),
                ft.Text(
                    entry.exif.date_taken_str if (entry.exif and entry.exif.date_taken_str) else format_ts(entry.mtime),
                    size=12,
                    color=ft.Colors.BLUE_GREY_300,
                    width=130,
                    text_align=ft.TextAlign.RIGHT,
                ),
                ft.IconButton(
                    icon=ft.Icons.FOLDER_OPEN,
                    icon_size=18,
                    tooltip=tr("open_folder_tooltip"),
                    on_click=lambda e, p=entry.path: open_containing_folder(p),
                ),
            ]
        )

        row_card = ft.Container(
            bgcolor="#161E29",
            border=ft.Border.all(width=1, color=ft.Colors.BLUE_GREY_900),
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            on_click=lambda e, ent=entry: _on_card_tap(ent),
            content=ft.Row(spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=row_controls),
        )
        row_card._isolated = True
        return row_card

    def _update_status_counts() -> None:
        total = len(state["results"])
        q = state["query"].strip()
        mode_lbl = tr("status_mode_photos") if state["category"] == "image" else tr("status_mode_all")
        q_part = tr("status_query_part", q=q) if q else ""
        shown = min(total, state["visible_count"])
        status_text.value = tr("status_counts", mode=mode_lbl, q_part=q_part, shown=shown, total=total)
        status_text.update()

    def _maybe_trigger_load_more(force: bool = False) -> None:
        if state["is_closing"] or state["is_loading_more"]:
            return
        if state["visible_count"] >= len(state["results"]):
            return
        now = time.monotonic()
        if not force and (now - state["last_load_more_ts"]) < 0.15:
            return
        state["last_load_more_ts"] = now
        state["load_more_task"] = page.run_task(_load_more_async)

    def _on_results_scroll(e: ft.OnScrollEvent) -> None:
        _mark_user_activity(0.25)
        pixels = float(e.pixels or 0)
        max_ext = float(e.max_scroll_extent or 0)
        overscroll = float(e.overscroll or 0)
        ev_type = str(getattr(e, "event_type", "") or "").lower()
        near_bottom = (max_ext > 0 and pixels >= max_ext - 420) or overscroll > 0 or ev_type == "overscroll"
        state["at_scroll_bottom"] = near_bottom
        if near_bottom:
            _maybe_trigger_load_more()

    load_more_text = ft.Text(tr("load_more", step=PAGE_SIZE, shown=0, total=0), size=11)
    load_more_btn = ft.OutlinedButton(
        content=load_more_text,
        visible=False,
        on_click=lambda e: _maybe_trigger_load_more(force=True),
    )

    def _update_load_more_btn() -> None:
        total = len(state["results"])
        shown = min(state["visible_count"], total)
        rem = total - shown
        load_more_btn.visible = rem > 0
        if rem > 0:
            step = min(PAGE_SIZE, rem)
            load_more_text.value = tr("load_more", step=step, shown=shown, total=total)
        load_more_btn.update()

    def _set_bg_activity(active: bool, label: str = "") -> None:
        if state["is_closing"] or state["window_hidden"]:
            return
        changed = (bg_activity_row.visible != active) or (bg_activity_text.value != label)
        if not changed:
            return
        bg_activity_row.visible = active
        bg_activity_text.value = label
        try:
            bg_activity_row.update()
        except Exception:
            pass

    async def _load_more_async() -> None:
        if state["is_closing"] or state["is_loading_more"]:
            return
        expected_seq = state["search_seq"]
        entries: list[FileEntry] = state["results"]
        old_cnt = state["visible_count"]
        new_cnt = min(len(entries), old_cnt + PAGE_SIZE)
        if new_cnt <= old_cnt:
            return
        state["is_loading_more"] = True
        _set_bg_activity(True, tr("bg_loading_more"))
        try:
            await asyncio.sleep(0)
            if expected_seq != state["search_seq"] or state["is_closing"]:
                return
            new_slice = entries[old_cnt:new_cnt]
            state["visible_count"] = new_cnt
            if state["view_mode"] == "grid" and state["active_grid"] is not None:
                state["active_grid"].controls.extend([_build_grid_card(ent) for ent in new_slice])
                state["active_grid"].update()
            elif state["active_list"] is not None:
                state["active_list"].controls.extend([_build_list_row(ent) for ent in new_slice])
                state["active_list"].update()
            state["at_scroll_bottom"] = False
            _update_load_more_btn()
            _update_status_counts()
            _enqueue_thumbs(new_slice, expected_seq, reset=False)
        except Exception as exc:
            print(f"[SpySearch] load_more error: {exc}", file=sys.stderr, flush=True)
        finally:
            state["is_loading_more"] = False
            if not thumb_queue:
                _set_bg_activity(False)

    bg_activity_text = ft.Text("", size=11, color=ft.Colors.BLUE_300)
    bg_activity_row = ft.Row(
        spacing=6,
        visible=False,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.ProgressRing(width=14, height=14, stroke_width=2, color=ft.Colors.BLUE_300),
            bg_activity_text,
        ],
    )

    def _render_results() -> None:
        thumb_controls.clear()
        thumb_containers.clear()
        state["at_scroll_bottom"] = False
        entries: list[FileEntry] = state["results"]
        visible_entries = entries[: state["visible_count"]]
        if not visible_entries:
            state["active_grid"] = None
            state["active_list"] = None
            results_host.content = empty_state
        elif state["view_mode"] == "grid":
            grid = ft.GridView(
                max_extent=state["thumb_size"] + 28,
                child_aspect_ratio=0.82,
                spacing=10,
                run_spacing=10,
                padding=ft.Padding.all(10),
                scroll_interval=120,
                on_scroll=_on_results_scroll,
                controls=[_build_grid_card(ent) for ent in visible_entries],
            )
            state["active_grid"] = grid
            state["active_list"] = None
            results_host.content = grid
        else:
            lv = ft.ListView(
                spacing=4,
                padding=ft.Padding.all(8),
                scroll_interval=120,
                on_scroll=_on_results_scroll,
                controls=[_build_list_row(ent) for ent in visible_entries],
            )
            state["active_list"] = lv
            state["active_grid"] = None
            results_host.content = lv
        results_host.update()
        _update_load_more_btn()

    # --- Low-Priority Serialized Thumbnail Queue (yields immediately to user input) ---
    thumb_queue: deque[tuple[FileEntry, int]] = deque()
    thumb_wake = asyncio.Event()

    def _enqueue_thumbs(entries: list[FileEntry], seq: int, reset: bool = False) -> None:
        if reset:
            thumb_queue.clear()
        for e in entries:
            if (
                e.category in ("image", "video")
                and not get_cached_thumbnail(e.path, e.mtime_ns, e.size)
                and not is_thumbnail_failed(e.path, e.mtime_ns)
            ):
                thumb_queue.append((e, seq))
        if thumb_queue:
            _set_bg_activity(True, tr("bg_loading_thumbs", rem=len(thumb_queue)))
            thumb_wake.set()
        elif not state["is_loading_more"]:
            _set_bg_activity(False)

    async def _thumb_queue_worker() -> None:
        while not state["is_closing"]:
            if not thumb_queue:
                if not state["is_loading_more"]:
                    _set_bg_activity(False)
                thumb_wake.clear()
                await thumb_wake.wait()
                continue
            if time.monotonic() < state["user_busy_until"]:
                await asyncio.sleep(0.12)
                continue

            batch: list[tuple[FileEntry, int]] = []
            while thumb_queue and len(batch) < 2:
                ent, seq = thumb_queue.popleft()
                if (
                    seq == state["search_seq"]
                    and not get_cached_thumbnail(ent.path, ent.mtime_ns, ent.size)
                    and not is_thumbnail_failed(ent.path, ent.mtime_ns)
                ):
                    batch.append((ent, seq))
            if not batch:
                continue

            _set_bg_activity(True, tr("bg_loading_thumbs", rem=len(thumb_queue) + len(batch)))
            pending = {
                asyncio.ensure_future(loop.run_in_executor(_THUMB_POOL, generate_thumbnail, ent.path, ent.mtime_ns, ent.size)): (ent, seq)
                for ent, seq in batch
            }
            while pending:
                if state["is_closing"]:
                    return
                done, _ = await asyncio.wait(pending.keys(), return_when=asyncio.FIRST_COMPLETED)
                if time.monotonic() < state["user_busy_until"]:
                    await asyncio.sleep(0.10)
                for fut in done:
                    ent, seq = pending.pop(fut)
                    try:
                        tp = fut.result()
                    except Exception:
                        tp = None
                    if seq != state["search_seq"] or state["is_closing"]:
                        continue
                    if tp and ent.path in thumb_controls:
                        for img_ctrl in thumb_controls[ent.path]:
                            img_ctrl.src = tp
                            img_ctrl.visible = True
                            try:
                                img_ctrl.update()
                            except Exception:
                                pass
            await asyncio.sleep(0.02)

    async def execute_search(seq: int) -> None:
        if state["window_hidden"] or state["is_closing"]:
            return
        progress_ring.visible = True
        status_text.value = tr("status_searching")
        progress_ring.update()
        status_text.update()
        await asyncio.sleep(0.01)

        q = state["query"].strip()
        cam_q = state["camera_filter"].strip()

        try:
            entries, err = await search_files_async(
                q,
                state["category"],
                bool(home_only_cb.value),
                bool(basename_cb.value),
                int(state["limit"]),
                state["gps_filter"],
                cam_q,
                state["sort_by"],
                bool(state["sort_desc"]),
                bool(include_hidden_cb.value),
                state["lang"],
                int(state["min_size_kb"]),
            )
        except asyncio.CancelledError:
            return

        if seq != state["search_seq"] or state["is_closing"]:
            return

        if state["load_more_task"] and not state["load_more_task"].done():
            state["load_more_task"].cancel()
        state["is_loading_more"] = False
        state["results"] = entries
        state["visible_count"] = PAGE_SIZE
        progress_ring.visible = False
        if err:
            status_text.value = err
        else:
            mode_lbl = tr("status_mode_photos") if state["category"] == "image" else tr("status_mode_all")
            q_part = tr("status_query_part", q=q) if q else ""
            shown = min(len(entries), state["visible_count"])
            status_text.value = tr("status_counts", mode=mode_lbl, q_part=q_part, shown=shown, total=len(entries))

        _render_results()
        progress_ring.update()
        status_text.update()
        await asyncio.sleep(0.01)

        _enqueue_thumbs(entries[: state["visible_count"]], seq, reset=True)

    def schedule_search(immediate: bool = False) -> None:
        state["search_seq"] += 1
        seq = state["search_seq"]
        if state["debounce_task"] and not state["debounce_task"].done():
            state["debounce_task"].cancel()

        async def _debounced() -> None:
            if not immediate:
                await asyncio.sleep(0.28)
            if seq == state["search_seq"]:
                await execute_search(seq)

        state["debounce_task"] = page.run_task(_debounced)

    # --- Build Initial Layout & Pre-load ---
    rebuild_category_chips()

    tip_text = ft.Text(
        tr("tip_zoom"),
        size=11,
        color=ft.Colors.BLUE_GREY_400,
    )

    def _apply_language() -> None:
        lang_btn.content = ft.Text(tr("switch_lang_label"), size=12, weight=ft.FontWeight.BOLD)
        lang_btn.tooltip = tr("switch_lang_tooltip")
        search_field.hint_text = tr("search_hint")
        clear_search_btn.tooltip = tr("search_clear_tooltip")
        search_btn.content = ft.Text(tr("search_btn"), size=13)
        camera_field.hint_text = tr("camera_hint")
        home_only_cb.label = tr("home_only")
        basename_cb.label = tr("basename_only")
        include_hidden_cb.label = tr("include_hidden")

        sort_dropdown.label = tr("sort_label")
        sort_dropdown.options = [ft.dropdown.Option(k, tr(lbl_key)) for k, lbl_key in SORT_OPTIONS]
        sort_dir_btn.tooltip = tr("sort_dir_tooltip")

        gps_dropdown.label = tr("gps_filter_label")
        gps_dropdown.options = [ft.dropdown.Option(k, tr(lbl_key)) for k, lbl_key in GPS_FILTER_OPTIONS]

        limit_dropdown.label = tr("limit_label")
        min_size_dropdown.label = tr("min_size_label")
        min_size_dropdown.options = [
            ft.dropdown.Option(str(kb), tr(lbl) if kb == 0 else lbl)
            for kb, lbl in MIN_SIZE_OPTIONS
        ]
        zoom_slider.tooltip = tr("zoom_tooltip")
        view_toggle_btn.tooltip = tr("view_toggle_tooltip")
        multi_select_btn.tooltip = tr("multi_select_tooltip")
        help_btn.tooltip = tr("help_tooltip")
        tray_btn.tooltip = tr("tray_tooltip")
        exit_btn.tooltip = tr("exit_tooltip")
        tray_menu_item.content = ft.Text(tr("tray_tooltip"))
        help_menu_item.content = ft.Text(tr("help_tooltip"))
        exit_menu_item.content = ft.Text(tr("exit_tooltip"))
        tray_service.set_language(state["lang"])

        batch_count_text.value = tr("batch_selected", cnt=len(state["selected_paths"]))
        batch_strip_gps_btn.content = ft.Text(tr("batch_strip_gps"))
        batch_strip_exif_btn.content = ft.Text(tr("batch_strip_exif"))
        batch_select_all_btn.content = ft.Text(tr("batch_select_all"))
        batch_clear_btn.content = ft.Text(tr("batch_clear"))

        empty_state_text.value = tr("empty_state")
        tip_text.value = tr("tip_zoom")

        rebuild_category_chips()
        total = len(state["results"])
        if total > 0:
            q = state["query"].strip()
            mode_lbl = tr("status_mode_photos") if state["category"] == "image" else tr("status_mode_all")
            q_part = tr("status_query_part", q=q) if q else ""
            shown = min(total, state["visible_count"])
            status_text.value = tr("status_counts", mode=mode_lbl, q_part=q_part, shown=shown, total=total)
        else:
            status_text.value = tr("status_ready")

        _render_results()
        if state["active_entry"] is not None:
            _build_inspector(state["active_entry"])
        page.update()

    def _toggle_language(e) -> None:
        state["lang"] = "en" if state["lang"] == "el" else "el"
        _persist_settings_now()
        _apply_language()

    lang_btn = ft.OutlinedButton(
        content=ft.Text(tr("switch_lang_label"), size=12, weight=ft.FontWeight.BOLD),
        tooltip=tr("switch_lang_tooltip"),
        on_click=_toggle_language,
    )
    help_btn = ft.IconButton(
        icon=ft.Icons.HELP_OUTLINE,
        tooltip=tr("help_tooltip"),
        on_click=lambda e: _open_help_dialog(),
    )
    tray_btn = ft.IconButton(
        icon=ft.Icons.MINIMIZE,
        tooltip=tr("tray_tooltip"),
        on_click=lambda e: toggle_window(),
    )
    exit_btn = ft.IconButton(
        icon=ft.Icons.POWER_SETTINGS_NEW,
        tooltip=tr("exit_tooltip"),
        icon_color=ft.Colors.RED_300,
        on_click=lambda e: trigger_exit(),
    )

    tray_menu_item = ft.PopupMenuItem(
        content=ft.Text(tr("tray_tooltip")),
        icon=ft.Icons.MINIMIZE,
        on_click=lambda e: toggle_window(),
    )
    help_menu_item = ft.PopupMenuItem(
        content=ft.Text(tr("help_tooltip")),
        icon=ft.Icons.HELP_OUTLINE,
        on_click=lambda e: _open_help_dialog(),
    )
    exit_menu_item = ft.PopupMenuItem(
        content=ft.Text(tr("exit_tooltip")),
        icon=ft.Icons.POWER_SETTINGS_NEW,
        on_click=lambda e: trigger_exit(),
    )
    app_menu_btn = ft.PopupMenuButton(
        icon=ft.Icon(ft.Icons.IMAGE_SEARCH, color=ft.Colors.BLUE_400, size=26),
        tooltip=__app_name__,
        items=[
            tray_menu_item,
            help_menu_item,
            ft.PopupMenuItem(),
            exit_menu_item,
        ],
    )

    top_bar = ft.Container(
        bgcolor="#141B24",
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
        border=ft.Border.only(bottom=ft.BorderSide(width=1, color=ft.Colors.BLUE_GREY_800)),
        content=ft.Column(
            spacing=8,
            controls=[
                ft.Row(
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        app_menu_btn,
                        ft.Text(__app_name__, size=17, weight=ft.FontWeight.BOLD),
                        search_field,
                        search_btn,
                        home_only_cb,
                        basename_cb,
                        include_hidden_cb,
                        lang_btn,
                        help_btn,
                        tray_btn,
                        exit_btn,
                    ],
                ),
                category_row,
                ft.Row(
                    spacing=8,
                    scroll=ft.ScrollMode.AUTO,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        camera_field,
                        gps_dropdown,
                        sort_dropdown,
                        sort_dir_btn,
                        min_size_dropdown,
                        limit_dropdown,
                        ft.Row(
                            spacing=2,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Icon(ft.Icons.ZOOM_IN, size=18, color=ft.Colors.BLUE_GREY_300),
                                zoom_slider,
                                zoom_label,
                            ],
                        ),
                        view_toggle_btn,
                        multi_select_btn,
                    ],
                ),
                batch_bar,
            ],
        ),
    )

    bottom_bar = ft.Container(
        bgcolor="#141B24",
        padding=ft.Padding.symmetric(horizontal=14, vertical=6),
        border=ft.Border.only(top=ft.BorderSide(width=1, color=ft.Colors.BLUE_GREY_800)),
        content=ft.Row(
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                progress_ring,
                status_text,
                load_more_btn,
                bg_activity_row,
                ft.Container(expand=True),
                tip_text,
            ],
        ),
    )

    main_layout = ft.Column(
        expand=True,
        spacing=0,
        controls=[
            top_bar,
            ft.Row(
                expand=True,
                spacing=0,
                controls=[results_gesture, inspector_panel],
            ),
            bottom_bar,
        ],
    )

    # Pre-load instant home entries before first frame when starting in 'all' mode
    preloaded = False
    if state["category"] == "all" and not state["query"].strip() and state["home_only"]:
        init_entries, init_err = search_files(
            "",
            "all",
            True,
            False,
            int(state["limit"]),
            "all",
            "",
            state["sort_by"],
            bool(state["sort_desc"]),
            bool(state["include_hidden"]),
            state["lang"],
            int(state["min_size_kb"]),
        )
        if not init_err:
            state["results"] = init_entries
            state["visible_count"] = PAGE_SIZE
            shown = min(len(init_entries), PAGE_SIZE)
            status_text.value = tr("status_counts", mode=tr("status_mode_all"), q_part="", shown=shown, total=len(init_entries))
            visible_entries = init_entries[:PAGE_SIZE]
            if visible_entries:
                if state["view_mode"] == "grid":
                    grid = ft.GridView(
                        max_extent=state["thumb_size"] + 28,
                        child_aspect_ratio=0.82,
                        spacing=10,
                        run_spacing=10,
                        padding=ft.Padding.all(10),
                        scroll_interval=120,
                        on_scroll=_on_results_scroll,
                        controls=[_build_grid_card(ent) for ent in visible_entries],
                    )
                    state["active_grid"] = grid
                    state["active_list"] = None
                    results_host.content = grid
                else:
                    lv = ft.ListView(
                        spacing=4,
                        padding=ft.Padding.all(8),
                        scroll_interval=120,
                        on_scroll=_on_results_scroll,
                        controls=[_build_list_row(ent) for ent in visible_entries],
                    )
                    state["active_list"] = lv
                    state["active_grid"] = None
                    results_host.content = lv
            rem = len(init_entries) - shown
            if rem > 0:
                load_more_btn.visible = True
                load_more_text.value = tr("load_more", step=min(PAGE_SIZE, rem), shown=shown, total=len(init_entries))
            preloaded = True

    page.add(main_layout)
    page.window.visible = True
    page.update()

    # Defer tray startup & background thumbnail worker until after first frame is visible
    tray_service.start()
    state["thumb_task"] = page.run_task(_thumb_queue_worker)

    if preloaded:
        _enqueue_thumbs(state["results"][:PAGE_SIZE], state["search_seq"], reset=True)
    else:
        schedule_search(immediate=True)


if __name__ == "__main__":
    ft.run(main)
