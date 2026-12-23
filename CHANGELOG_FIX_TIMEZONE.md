# Perbaikan Desktop - Asia/Jakarta

- Menambahkan `tzdata` sebagai dependensi Desktop.
- Build script PyInstaller mengumpulkan seluruh data zona waktu `tzdata`.
- File spec PyInstaller juga menyertakan data dan hidden imports `tzdata`.
- `logic.py` menyediakan fallback UTC+07:00 (WIB) bila database IANA tidak tersedia, karena Asia/Jakarta tidak menggunakan daylight saving time.

Versi aplikasi tetap 1.4.15 Build24. Ini adalah perbaikan packaging Desktop, bukan perubahan APK atau backend Appwrite.
