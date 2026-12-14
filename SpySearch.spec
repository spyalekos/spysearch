# -*- mode: python ; coding: utf-8 -*-
"""Slimmed PyInstaller spec for SpySearch (Linux standalone ELF binary)."""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

block_cipher = None

# 1. Targeted runtime data files (NO blind collect_all)
datas = collect_data_files("flet", includes=["**/*.json"])

# 2. Bundle cached Flet Desktop Linux client so binary is 100% standalone
flet_client_root = Path.home() / ".flet" / "client"
bundled_client_dir = None
for candidate_name in (
    "flet-desktop-light-ubuntu24.04-1.1.4",
    "flet-desktop-light-1.1.4",
):
    cand = flet_client_root / candidate_name / "flet"
    if (cand / "flet").is_file():
        bundled_client_dir = cand
        break

if bundled_client_dir is None and flet_client_root.is_dir():
    for cand in sorted(flet_client_root.glob("flet-desktop-*1.1.4*/flet"), reverse=True):
        if (cand / "flet").is_file():
            bundled_client_dir = cand
            break

if bundled_client_dir is not None:
    for root, _dirs, files in os.walk(bundled_client_dir):
        rel = os.path.relpath(root, bundled_client_dir)
        dest_dir = os.path.join("flet_desktop", "app", "flet", rel) if rel != "." else os.path.join("flet_desktop", "app", "flet")
        for fname in files:
            datas.append((os.path.join(root, fname), dest_dir))

# 3. Targeted hiddenimports
hiddenimports = [
    "flet_desktop",
    "PIL.Image",
    "PIL.ImageOps",
    "PIL.ExifTags",
    "PIL.JpegImagePlugin",
    "PIL.PngImagePlugin",
    "PIL.WebPImagePlugin",
    "PIL.GifImagePlugin",
    "PIL.BmpImagePlugin",
    "PIL.TiffImagePlugin",
    "pystray._xorg",
    "Xlib.ext.xtest",
]

# 4. OS-aware excludes
excludes = [
    "setuptools",
    "pkg_resources",
    "wheel",
    "_distutils_hack",
    "pip",
    "_pyrepl",
    "unittest",
    "doctest",
    "pdb",
    "pydoc",
    "test",
    "watchdog",
    "tkinter",
    "_tkinter",
    "pygments",
    "markdown_it",
    "mdurl",
    "oauthlib",
    "flet.cli",
    "flet.testing",
    "flet.pytest_plugin",
    "flet.auth",
    "flet.canvas",
    "flet.utils.griffe_deprecations",
    "PIL.AvifImagePlugin",
    "PIL.ImageCms",
    "PIL.SpiderImagePlugin",
]

if sys.platform == "win32":
    excludes += ["pystray._gtk", "pystray._appindicator", "pystray._xorg", "pystray._darwin", "gi"]
elif sys.platform.startswith("linux"):
    excludes += ["pystray._win32", "pystray._darwin"]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

# 5. Drop unused heavy C-extensions & root-level duplicate Flutter binaries
_DROP_PIL_SUBSTRINGS = ("_avif", "_imagingft", "_imagingcms")
_DUP_FLUTTER_SUBSTRINGS = (
    "libmpv",
    "flutter_windows",
    "libflutter_linux",
    "libegl",
    "libglesv2",
    "d3dcompiler_47",
    "vk_swiftshader",
    "vulkan-1",
    "rive_native",
    "_plugin.dll",
    "_plugin.so",
    "dartjni",
    "flutter_local_notifications",
)


def _keep_binary(entry):
    dest_norm = entry[0].replace("\\", "/").lower()
    if any(sub in dest_norm for sub in _DROP_PIL_SUBSTRINGS):
        return False
    if not dest_norm.startswith("flet_desktop/app/") and any(
        sub in dest_norm for sub in _DUP_FLUTTER_SUBSTRINGS
    ):
        return False
    return True


a.binaries = [item for item in a.binaries if _keep_binary(item)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SpySearch",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
