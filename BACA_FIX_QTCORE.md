# Perbaikan Desktop Portal HR v1.4.15 — QtCore, WIB, dan Python 3.12

Paket ini hanya berisi folder `desktop/`, tanpa source Android atau backend Appwrite.

## Penyebab build gagal sebelumnya
Log menunjukkan proses build memakai Python 3.15. Kombinasi PyInstaller/PySide6 yang digunakan gagal saat memindai `PySide6.support`. Untuk menghindari ketidakcocokan versi, build sekarang secara eksplisit memakai Python 3.12 64-bit dan virtual environment terpisah `.venv-build`.

## Langkah
1. Instal **Python 3.12 64-bit** dari python.org. Saat instalasi, aktifkan Python Launcher (`py`). Python 3.15 boleh tetap terpasang.
2. Ekstrak folder `desktop` dari ZIP ini.
3. Jalankan `Build_PortalHR.bat`.
4. BAT akan membuat `.venv-build`, memasang dependensi, lalu menjalankan `PortalHR.spec` menggunakan Python 3.12.
5. Jika build berhasil, jalankan `dist\PortalHR\PortalHR.exe`.
6. Jalankan seluruh folder `dist\PortalHR\` secara utuh. Jangan memindahkan EXE sendirian.

`apikey.txt` akan disalin otomatis jika tersedia di folder `desktop`. Jangan membagikan file tersebut.

## Catatan
- Jangan jalankan `py -3` atau Python 3.15 untuk build ini; BAT sudah memilih Python 3.12.
- Jika Python 3.12 belum terpasang, BAT akan berhenti dengan pesan yang jelas.
- Source dan konfigurasi sudah diperbarui, tetapi build Windows dan uji buka aplikasi tetap perlu diverifikasi di PC.
