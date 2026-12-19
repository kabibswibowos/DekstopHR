# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_dir = Path(SPECPATH)
icon_candidate = project_dir / "assets" / "app_icon.ico"
icon_path = str(icon_candidate) if icon_candidate.exists() else None

hidden_imports = [
    "config",
    "backend",
    "logic",
    "openpyxl",
    "qrcode",
    "qrcode.image.pil",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtPrintSupport",
]
hidden_imports += collect_submodules("openpyxl")
hidden_imports += collect_submodules("qrcode")

datas = []
# Jika ada file json/sertifikat/aset lokal yang ikut dibundel, tambahkan di sini.
# Contoh:
# if (project_dir / "serviceAccountKey.json").exists():
#     datas.append((str(project_dir / "serviceAccountKey.json"), "."))

datas += collect_data_files("openpyxl")

a = Analysis(
    [str(project_dir / "app_qt.py")],
    pathex=[str(project_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "unittest",
        "pytest",
        "matplotlib",
        "scipy",
        "pandas",
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtQml",
        "PySide6.QtQuick",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BelgindoAttend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # Windowed mode (tanpa jendela CMD hitam)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="BelgindoAttend",
)