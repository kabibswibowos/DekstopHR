# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: kumpulkan seluruh modul, DLL, plugin Qt dan tzdata.
from PyInstaller.utils.hooks import collect_all

qt_datas, qt_binaries, qt_hiddenimports = collect_all('PySide6')
shib_datas, shib_binaries, shib_hiddenimports = collect_all('shiboken6')
tz_datas, tz_binaries, tz_hiddenimports = collect_all('tzdata')

a = Analysis(
    ['app_qt.py'],
    pathex=[],
    binaries=qt_binaries + shib_binaries + tz_binaries,
    datas=qt_datas + shib_datas + tz_datas,
    hiddenimports=qt_hiddenimports + shib_hiddenimports + tz_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name='PortalHR',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None,
    icon=['portal_hr.ico'],
)
coll = COLLECT(
    exe, a.binaries, a.datas, strip=False, upx=False, upx_exclude=[], name='PortalHR'
)
