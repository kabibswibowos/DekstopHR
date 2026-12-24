@echo off
cd /d "%~dp0"
rem RD-08: versi dependensi dipin agar build konsisten antar waktu.
py -m pip install "PySide6==6.8.1" "requests==2.32.3" "pyinstaller==6.11.1" || goto gagal
if exist requirements-fcm.txt py -m pip install -r requirements-fcm.txt || goto gagal
py -m PyInstaller --noconfirm --clean --windowed --name PortalHR --icon portal_hr.ico app_qt.py || goto gagal
if exist apikey.txt copy /y apikey.txt dist\PortalHR\ >nul
echo.
if not exist dist\PortalHR\apikey.txt echo PENTING: salin apikey.txt ke dist\PortalHR\ sebelum menjalankan.
echo SELESAI. Jalankan dist\PortalHR\PortalHR.exe
pause
exit /b
:gagal
echo BUILD GAGAL. Kirim tulisan di atas.
pause
