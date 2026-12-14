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
    """Open a file with the system default application."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(
            ["xdg-open", path],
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
        try:
            subprocess.run(
                ["pkill", "-9", "-P", str(os.getpid())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
        os._exit(0)


class TrayService:
    """Manages the pystray background icon and menu actions."""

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
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return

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
        if self._icon is not None:
            icon = self._icon
            self._icon = None
            threading.Thread(target=icon.stop, daemon=True).start()
