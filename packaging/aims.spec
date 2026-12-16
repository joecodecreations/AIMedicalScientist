# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for A.I. Medical Scientist (AIMS) desktop app."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).resolve().parent
INIT_FILE = ROOT / "src" / "aims" / "__init__.py"
_match = re.search(
    r'^__version__\s*=\s*["\']([^"\']+)["\']',
    INIT_FILE.read_text(encoding="utf-8"),
    re.MULTILINE,
)
VERSION = _match.group(1) if _match else "0.0.0"

IS_MACOS = sys.platform == "darwin"
IS_WINDOWS = sys.platform == "win32"

ICONS_DIR = ROOT / "packaging" / "icons"
ICON_PATH = (
    str(ICONS_DIR / "aims.icns")
    if IS_MACOS
    else str(ICONS_DIR / "aims.ico")
    if IS_WINDOWS
    else str(ICONS_DIR / "aims.png")
)

datas = collect_data_files("aims")

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "anthropic",
    "openai",
    "reportlab",
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AIMS.exe" if IS_WINDOWS else "AIMS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AIMS",
)

if IS_MACOS:
    app = BUNDLE(
        coll,
        name="AIMS.app",
        icon=str(ICONS_DIR / "aims.icns"),
        bundle_identifier="net.codecreations.aims",
        info_plist={
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )
