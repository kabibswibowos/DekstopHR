@echo off
setlocal

cd /d "%~dp0"

call build_exe.bat
if errorlevel 1 exit /b 1

set "ISCC_EXE="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC_EXE if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC_EXE (
    where iscc >nul 2>nul
    if %errorlevel%==0 set "ISCC_EXE=iscc"
)

if not defined ISCC_EXE (
    echo [PERINGATAN] ISCC.exe (Inno Setup 6) tidak ditemukan. Lewati pembuatan installer.
    pause
    exit /b 0
)

echo ==================================================
echo   Membuat Installer dengan Inno Setup
echo ==================================================
"%ISCC_EXE%" "installer_belgindo_attend.iss"
if errorlevel 1 (
    echo [ERROR] Kompilasi Inno Setup gagal.
    pause
    exit /b 1
)

echo.
echo [SUKSES] Installer siap di folder:
echo   %cd%\installer_output
echo.
pause