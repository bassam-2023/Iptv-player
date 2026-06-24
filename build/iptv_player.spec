# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec — onedir, windowed Windows build of IPTV Player.
#
# Build:  pyinstaller --noconfirm --clean --workpath build/work --distpath dist build/iptv_player.spec
# Produces: dist/IPTVPlayer/IPTVPlayer.exe  (+ _internal/ with libmpv-2.dll)

import os

# Paths in a .spec are resolved relative to the spec's folder, so anchor
# everything to the project root (the parent of build/) via SPECPATH.
ROOT = os.path.dirname(SPECPATH)  # noqa: F821 - SPECPATH injected by PyInstaller
ICON = os.path.join(ROOT, "iptv_player", "resources", "app.ico")
LIBMPV = os.path.join(ROOT, "libmpv-2.dll")
RUN = os.path.join(ROOT, "run.py")

if not os.path.exists(LIBMPV):
    raise SystemExit(
        "libmpv-2.dll not found at project root. Run: python build/fetch_libmpv.py"
    )

a = Analysis(
    [RUN],
    pathex=[ROOT],
    # libmpv is loaded at runtime via ctypes (not an import), so bundle it
    # explicitly. '.' lands it next to the bundled mpv.py so python-mpv finds it.
    binaries=[(LIBMPV, ".")],
    datas=[(ICON, "iptv_player/resources")],
    hiddenimports=["mpv"],
    hookspath=[],
    excludes=[
        # Large, unused Qt modules — keep the bundle lean.
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtQuick",
        "PySide6.QtQml",
        "PySide6.QtMultimedia",
        "PySide6.Qt3DCore",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PIL",  # Pillow is only a build-time tool (icon conversion), not runtime
        "tkinter",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="IPTVPlayer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # windowed (no console)
    icon=ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="IPTVPlayer",
)
