@echo off
setlocal enabledelayedexpansion

cd /d "%~dp0"

set "APP_NAME=BelgindoAttend"
set "SPEC_FILE=BelgindoAttend.spec"
set "DIST_EXE=dist\%APP_NAME%\%APP_NAME%.exe"

echo ==================================================
echo   Build %APP_NAME%.exe (PyInstaller)
echo ==================================================

where py >nul 2>nul
if %errorlevel%==0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PY_CMD=python"
    ) else (
        echo [ERROR] Python tidak ditemukan di PATH.
        pause
        exit /b 1
    )
)

%PY_CMD% -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PyInstaller belum terpasang. Jalankan: %PY_CMD% -m pip install pyinstaller openpyxl PySide6
    pause
    exit /b 1
)

if exist "build" (
    echo Menghapus folder build lama...
    rmdir /s /q "build"
)
if exist "dist\%APP_NAME%" (
    echo Menghapus folder dist\%APP_NAME% lama...
    rmdir /s /q "dist\%APP_NAME%"
)

echo Menjalankan PyInstaller...
%PY_CMD% -m PyInstaller --noconfirm --clean "%SPEC_FILE%"
if errorlevel 1 (
    echo [ERROR] Proses PyInstaller gagal.
    pause
    exit /b 1
)

if not exist "%DIST_EXE%" (
    echo [ERROR] File %DIST_EXE% tidak ditemukan setelah build.
    pause
    exit /b 1
)

echo.
echo [SUKSES] Build selesai:
echo   %cd%\%DIST_EXE%
echo.
pause