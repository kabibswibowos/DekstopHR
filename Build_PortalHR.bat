@echo off
setlocal
cd /d "%~dp0"
echo ============================================
echo Build Portal HR Desktop - Python 3.12
echo ============================================
where py >nul 2>nul
if errorlevel 1 goto launcher_tidak_ada
py -3.12 --version >nul 2>nul
if errorlevel 1 goto python312_tidak_ada

if not exist ".venv-build\Scripts\python.exe" (
  echo Membuat virtual environment Python 3.12...
  py -3.12 -m venv .venv-build || goto gagal
)
set "PYTHON=.venv-build\Scripts\python.exe"
"%PYTHON%" --version
"%PYTHON%" -m pip install --upgrade pip || goto gagal
"%PYTHON%" -m pip install --upgrade -r requirements.txt || goto gagal
"%PYTHON%" -m PyInstaller --noconfirm --clean PortalHR.spec || goto gagal
if exist apikey.txt copy /y apikey.txt dist\PortalHR\ >nul
echo.
echo BUILD SELESAI.
echo Jalankan dist\PortalHR\PortalHR.exe
if not exist apikey.txt echo PERHATIAN: salin apikey.txt ke dist\PortalHR\ sebelum menjalankan aplikasi.
pause
exit /b 0
:launcher_tidak_ada
echo Python Launcher (py.exe) tidak ditemukan. Instal Python 3.12 64-bit dari python.org dan aktifkan Python Launcher.
goto akhir_gagal
:python312_tidak_ada
echo Python 3.12 tidak ditemukan. Python 3.15 yang terpasang saat ini tidak digunakan untuk build ini.
echo Instal Python 3.12 64-bit, lalu jalankan ulang file BAT ini.
goto akhir_gagal
:gagal
echo.
echo BUILD GAGAL. Salin seluruh pesan error di atas.
:akhir_gagal
pause
exit /b 1
