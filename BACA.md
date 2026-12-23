# Portal HR (desktop)

## File yang ada (semuanya dibutuhkan)
| File | Fungsi |
|---|---|
| `app_qt.py` | Aplikasi utama (jalankan atau build dari sini) |
| `backend_appwrite.py` | Penghubung ke Appwrite |
| `logic.py`, `config.py` | Aturan jam kerja dan pengaturan koneksi |
| `ikon.py`, `portal_hr.ico` | Ikon aplikasi |
| `jadwal_hr.py`, `pemberitahuan_hr.py` | Jendela Jadwal dan Pemberitahuan |
| `Build_PortalHR.bat` | Membuat `PortalHR.exe` |

## File yang harus Anda siapkan sendiri
`apikey.txt` berisi API key Appwrite, diletakkan di folder yang sama dengan `app_qt.py` (atau dengan `PortalHR.exe`). Jangan diunggah ke GitHub.

## Menjalankan
- Langsung: `py app_qt.py`
- Jadi exe: klik `Build_PortalHR.bat`, hasilnya `dist\PortalHR\PortalHR.exe`
