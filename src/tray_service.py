"""System tray integration, X11 foreground activation, file/folder opening, and safe exit."""

from __future__ import annotations

import asyncio
import ctypes
import os
import shutil
import signal
import subprocess
import sys
import threading
from typing import Callable

from .exif_manager import IMAGE_EXTENSIONS
from .i18n import t


def create_tray_icon_image():
    """Create a crisp 64x64 SpySearch icon in memory (lazy PIL import)."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    # Rounded dark-blue background
    draw.rounded_rectangle([2, 2, 62, 62], radius=14, fill=(24, 90, 180, 255))
    # Magnifying glass lens
    draw.ellipse([13, 13, 43, 43], outline=(255, 255, 255, 255), width=5)
    # Handle
    draw.line([(39, 39), (53, 53)], fill=(255, 255, 255, 255), width=6)
    # Small accent dot inside lens
    draw.ellipse([24, 24, 32, 32], fill=(100, 210, 255, 255))
    return img


def bring_window_to_front_x11(window_title: str = "SpySearch") -> None:
    """Raise and focus the Flet window on Linux X11 using wmctrl/xdotool or libX11."""
    if sys.platform != "linux":
        return

    if shutil.which("wmctrl"):
        try:
            subprocess.run(["wmctrl", "-a", window_title], capture_output=True, timeout=1)
            return
        except Exception:
            pass

    if shutil.which("xdotool"):
        try:
            res = subprocess.run(
                ["xdotool", "search", "--name", window_title],
                capture_output=True,
                text=True,
                timeout=1,
            )
            wids = [w.strip() for w in res.stdout.splitlines() if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", wids[0]], capture_output=True, timeout=1)
                return
        except Exception:
            pass

    # Fallback: Xlib EWMH _NET_ACTIVE_WINDOW via python-xlib if DISPLAY is set
    if os.environ.get("DISPLAY"):
        try:
            from Xlib import X, display, protocol

            disp = display.Display()
            root = disp.screen().root
            net_client_list = disp.intern_atom("_NET_CLIENT_LIST")
            net_wm_name = disp.intern_atom("_NET_WM_NAME")
            wm_name = disp.intern_atom("WM_NAME")
            net_active = disp.intern_atom("_NET_ACTIVE_WINDOW")

            prop = root.get_full_property(net_client_list, X.AnyPropertyType)
            if prop and prop.value:
                for wid in prop.value:
                    win = disp.create_resource_object("window", wid)
                    name_prop = win.get_full_property(net_wm_name, 0) or win.get_full_property(wm_name, 0)
                    title = ""
                    if name_prop and name_prop.value:
                        val = name_prop.value
                        title = val.decode("utf-8", errors="ignore") if isinstance(val, bytes) else str(val)
                    if window_title.lower() in title.lower():
                        win.map()
                        win.configure(stack_mode=X.Above)
                        ev = protocol.event.ClientMessage(
                            window=win,
                            client_type=net_active,
                            data=(32, [1, X.CurrentTime, 0, 0, 0]),
                        )
                        root.send_event(
                            ev,
                            event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask,
                        )
                        disp.flush()
                        break
            disp.close()
        except Exception:
            pass


def _clean_subprocess_env() -> dict[str, str]:
    """Return environment without PyInstaller's LD_LIBRARY_PATH so external apps launch cleanly."""
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        orig_ld = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if orig_ld:
            env["LD_LIBRARY_PATH"] = orig_ld
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def open_url_native(url: str) -> None:
    """Open an HTTP/HTTPS URL with the system default browser."""
    if sys.platform == "win32":
        os.startfile(url)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(
            ["xdg-open", url],
            env=_clean_subprocess_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def open_file_native(path: str) -> None:
    """Open a file with feh (for images if installed) or system default application."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        ext = os.path.splitext(path)[1].lower()
        if ext in IMAGE_EXTENSIONS and shutil.which("feh") is not None:
            cmd = ["feh", "--scale-down", "--auto-zoom", path]
        else:
            cmd = ["xdg-open", path]
        subprocess.Popen(
            cmd,
            env=_clean_subprocess_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def open_containing_folder(path: str) -> None:
    """Open the containing folder and highlight the file if supported."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        return

    abs_path = os.path.abspath(path)
    uri = f"file://{abs_path}"
    if shutil.which("dbus-send"):
        try:
            res = subprocess.run(
                [
                    "dbus-send",
                    "--session",
                    "--dest=org.freedesktop.FileManager1",
                    "--type=method_call",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1.ShowItems",
                    f"array:string:{uri}",
                    "string:",
                ],
                capture_output=True,
                timeout=2,
            )
            if res.returncode == 0:
                return
        except Exception:
            pass

    parent = abs_path if os.path.isdir(abs_path) else os.path.dirname(abs_path)
    subprocess.Popen(
        ["xdg-open", parent],
        env=_clean_subprocess_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def terminate_process_tree() -> None:
    """Safely terminate child processes (Flet Flutter runner) and exit cleanly."""
    if sys.platform == "win32":
        subprocess.run(
            f"taskkill /F /T /PID {os.getpid()}",
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os._exit(0)
    else:
        my_pid = os.getpid()
        try:
            with os.scandir("/proc") as it:
                for de in it:
                    if not de.name.isdigit():
                        continue
                    cpid = int(de.name)
                    if cpid == my_pid:
                        continue
                    try:
                        with open(f"/proc/{cpid}/stat", "rb") as f:
                            parts = f.read().rsplit(b")", 1)[1].split()
                            if int(parts[1]) == my_pid:
                                os.kill(cpid, signal.SIGKILL)
                    except Exception:
                        pass
        except Exception:
            pass
        os._exit(0)


_GTK_TRAY_SCRIPT = """
import sys, threading
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import GLib, Gtk

icon_png, toggle_lbl, exit_lbl = sys.argv[1], sys.argv[2], sys.argv[3]
menu = Gtk.Menu()
toggle_item = Gtk.MenuItem(label=toggle_lbl)
toggle_item.connect('activate', lambda *a: print('toggle', flush=True))
exit_item = Gtk.MenuItem(label=exit_lbl)
exit_item.connect('activate', lambda *a: print('exit', flush=True))
menu.append(toggle_item)
menu.append(Gtk.SeparatorMenuItem())
menu.append(exit_item)
menu.show_all()

use_xapp = False
try:
    gi.require_version('XApp', '1.0')
    from gi.repository import XApp
    si = XApp.StatusIcon()
    si.set_icon_name(icon_png)
    si.set_tooltip_text('SpySearch')
    si.set_secondary_menu(menu)
    si.connect('activate', lambda *a: print('toggle', flush=True))
    use_xapp = True
except Exception:
    pass

if not use_xapp:
    si = Gtk.StatusIcon.new_from_file(icon_png)
    si.set_tooltip_text('SpySearch')
    si.connect('activate', lambda *a: print('toggle', flush=True))
    si.connect('popup-menu', lambda s, b, t: menu.popup(None, None, None, None, b, t))

def _stdin_loop():
    for raw in sys.stdin:
        line = raw.strip()
        if line == 'quit':
            break
        if line.startswith('labels:') and '|' in line:
            t_lbl, e_lbl = line[7:].split('|', 1)
            GLib.idle_add(toggle_item.set_label, t_lbl)
            GLib.idle_add(exit_item.set_label, e_lbl)
    GLib.idle_add(Gtk.main_quit)

threading.Thread(target=_stdin_loop, daemon=True).start()
Gtk.main()
"""


def _save_tray_icon_png() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    cache_dir = os.path.join(base, "spysearch")
    os.makedirs(cache_dir, exist_ok=True)
    icon_path = os.path.join(cache_dir, "tray_icon.png")
    if not os.path.isfile(icon_path):
        create_tray_icon_image().save(icon_path, format="PNG")
    return icon_path


class TrayService:
    """Manages the system tray icon (native XApp/GTK menu on Linux, pystray fallback)."""

    def __init__(
        self,
        on_toggle: Callable[[], None],
        on_exit: Callable[[], None],
        loop: asyncio.AbstractEventLoop | None = None,
        lang: str = "el",
    ) -> None:
        self._on_toggle = on_toggle
        self._on_exit = on_exit
        self._loop = loop
        self._lang = lang
        self._icon = None
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return

        if sys.platform.startswith("linux") and os.path.isfile("/usr/bin/python3"):
            try:
                icon_png = _save_tray_icon_png()
                proc = subprocess.Popen(
                    [
                        "/usr/bin/python3",
                        "-u",
                        "-c",
                        _GTK_TRAY_SCRIPT,
                        icon_png,
                        t("tray_toggle", self._lang),
                        t("tray_exit", self._lang),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    env=_clean_subprocess_env(),
                )
                self._proc = proc

                def _read_gtk() -> None:
                    if proc.stdout:
                        for line in proc.stdout:
                            cmd = line.strip()
                            if cmd == "toggle":
                                self._dispatch(self._on_toggle)
                            elif cmd == "exit":
                                self._dispatch(self._on_exit)

                self._thread = threading.Thread(target=_read_gtk, daemon=True)
                self._thread.start()
                return
            except Exception:
                self._proc = None

        def _run() -> None:
            try:
                import pystray

                menu = pystray.Menu(
                    pystray.MenuItem(t("tray_toggle", self._lang), self._handle_toggle, default=True),
                    pystray.MenuItem(t("tray_exit", self._lang), self._handle_exit),
                )
                self._icon = pystray.Icon(
                    "spysearch",
                    create_tray_icon_image(),
                    "SpySearch",
                    menu,
                )
                self._icon.run()
            except Exception:
                self._icon = None

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()

    def set_language(self, lang: str) -> None:
        self._lang = lang
        if self._proc is not None and self._proc.poll() is None and self._proc.stdin is not None:
            try:
                self._proc.stdin.write(f"labels:{t('tray_toggle', lang)}|{t('tray_exit', lang)}\n")
                self._proc.stdin.flush()
            except Exception:
                pass

    def _dispatch(self, fn: Callable[[], None]) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(fn)
        else:
            fn()

    def _handle_toggle(self, icon=None, item=None) -> None:
        self._dispatch(self._on_toggle)

    def _handle_exit(self, icon=None, item=None) -> None:
        self._dispatch(self._on_exit)

    def stop(self) -> None:
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass
        if self._icon is not None:
            icon = self._icon
            self._icon = None
            threading.Thread(target=icon.stop, daemon=True).start()
