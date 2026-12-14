"""Root entrypoint for SpySearch (`uv run flet run` / `uv run python main.py` / frozen binary)."""

import os
import stat
import sys

if sys.platform == "win32":
    os.environ.setdefault("FLET_NO_IMPELLER", "true")

if getattr(sys, "frozen", False):
    meipass = getattr(sys, "_MEIPASS", "")
    bundled_flet = os.path.join(meipass, "flet_desktop", "app", "flet")
    flet_bin = os.path.join(bundled_flet, "flet")
    if os.path.isfile(flet_bin):
        try:
            os.chmod(flet_bin, os.stat(flet_bin).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
        os.environ.setdefault("FLET_VIEW_PATH", bundled_flet)

import flet as ft

from src.main import main

if __name__ == "__main__":
    ft.run(main)
