"""Root entrypoint for SpySearch (`uv run flet run` / `uv run python main.py`)."""

import flet as ft

from src.main import main

if __name__ == "__main__":
    ft.run(main)
