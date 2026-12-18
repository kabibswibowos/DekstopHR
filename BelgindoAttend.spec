# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['app_qt.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['firebase_admin', 'google.cloud.firestore', 'zoneinfo', 'tzdata'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='BelgindoAttend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
)