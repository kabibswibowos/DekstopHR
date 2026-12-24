"""Mesin logika cuti Portal BR — SATU SUMBER ATURAN.

File ini disalin identik ke Desktop/leave_engine.py. Setiap perubahan aturan
WAJIB dilakukan di kedua salinan sekaligus, lalu jalankan
test_bugfix_regressions.py::test_leave_engine_parity untuk memastikan paritas.

Aturan tetap (keputusan manajemen):
- Hari merah = hari libur nasional/cuti bersama (tabel holidays) ATAU hari Minggu.
  (Sabtu tetap hari kerja sesuai pola kerja perusahaan Senin-Sabtu.)
- Cuti Tahunan (tanpa alasan khusus):
  * Bila hari sebelum tanggal mulai (H-1) atau hari sesudah tanggal akhir (H+1)
    merupakan hari merah, ATAU di dalam rentang cuti ada hari merah
    (cuti "menempel"/menjembatani libur) -> pemotongan saldo = 3 hari.
  * Bila cuti jatuh Selasa s.d. Jumat, satu hari, dan tidak menempel hari
    merah -> dihitung 1 hari.
  * Rentang lebih dari satu hari tanpa menempel hari merah -> dihitung
    sebanyak hari kerja di dalam rentang.
- Cuti dengan alasan khusus (toleransi perusahaan, keputusan manajemen final):
  * Menikah                  -> 3 hari pertama gratis; kelebihan hari LANGSUNG
                                  memotong saldo cuti.
  * Keluarga Meninggal       -> 2 hari pertama gratis; kelebihan hari menunggu
                                  kebijakan HR.
  * Opname di Rumah Sakit    -> gratis tanpa batas lamanya (tidak memotong saldo).
  * Bencana Alam             -> gratis tanpa batas lamanya (tidak memotong saldo).
  * Lainnya                  -> HR menentukan apakah memotong saldo dan berapa.
  * Kelebihan hari yang BERDEKATAN tanggal merah/Minggu -> pemotongan TIDAK
    otomatis; HR menentukan dipotong 1 hari atau 3 hari (mode 'hr_putusan').
"""
from __future__ import annotations

import datetime as dt

HARI_MERAH_LABEL = "tanggal merah/Minggu"

# Toleransi per kategori khusus. None = tanpa batas, 0 = selalu kebijakan HR.
TOLERANSI_KHUSUS = {
    "menikah": 3,
    "keluarga_meninggal": 2,
    "opname_rs": None,
    "bencana_alam": None,
    "lainnya": 0,
}

LABEL_KHUSUS = {
    "menikah": "Menikah",
    "keluarga_meninggal": "Keluarga Meninggal",
    "opname_rs": "Opname di Rumah Sakit",
    "bencana_alam": "Bencana Alam",
    "lainnya": "Lainnya",
}

_ALIASES = {
    "menikah": "menikah", "nikah": "menikah", "marriage": "menikah",
    "keluarga meninggal": "keluarga_meninggal", "meninggal": "keluarga_meninggal",
    "keluargameninggal": "keluarga_meninggal", "duka": "keluarga_meninggal",
    "opname": "opname_rs", "opname rs": "opname_rs", "opname di rumah sakit": "opname_rs",
    "rumah sakit": "opname_rs",
    "bencana alam": "bencana_alam", "bencanaalam": "bencana_alam",
    "lainnya": "lainnya", "lain": "lainnya", "other": "lainnya",
}


def normalize_sub(v) -> str | None:
    """Ubah pilihan dropdown menjadi kunci kanonik; None untuk Cuti Tahunan biasa."""
    s = " ".join(str(v or "").strip().lower().split())
    if not s or s in ("cuti_tahunan", "cuti tahunan", "cuti biasa", "ambil cuti", "tahunan", "annual", "cuti"):
        return None
    if s in TOLERANSI_KHUSUS:
        return s  # sudah kunci kanonik (mis. dibaca ulang dari meta pengajuan)
    return _ALIASES.get(s, "lainnya" if s else None)


def is_merah(d: dt.date, holidays: set[str]) -> bool:
    return d.isoweekday() == 7 or d.isoformat() in holidays


def hari_kerja_dalam(a: dt.date, b: dt.date, work_days) -> int:
    allowed = set(work_days) if work_days else {1, 2, 3, 4, 5, 6}
    total, d = 0, a
    while d <= b:
        if d.isoweekday() in allowed:
            total += 1
        d += dt.timedelta(days=1)
    return total


def hitung_cuti(start, end, sub, holidays: set[str], work_days=None) -> dict:
    """Hitung total hari, pemotongan saldo, dan status kebijakan untuk 1 pengajuan.

    sub: kunci kanonik kategori khusus, atau None untuk Cuti Tahunan biasa.
    holidays: kumpulan tanggal ISO 'YYYY-MM-DD' hari libur (nasional/cuti bersama).
    Hasil selalu memuat: totalDays, workdays, deductionDays (pasti terpotong),
    pendingDays (menunggu keputusan HR), toleranceUsed, mode, adjacentToRed,
    suggestionDays (saran pemotongan untuk HR), explanation.
    """
    a, b = (start, end) if isinstance(start, dt.date) else (dt.date.fromisoformat(str(start)), dt.date.fromisoformat(str(end)))
    if b < a:
        a, b = b, a
    total_days = (b - a).days + 1
    workdays = hari_kerja_dalam(a, b, work_days)
    merah_depan = is_merah(a - dt.timedelta(days=1), holidays)
    merah_belakang = is_merah(b + dt.timedelta(days=1), holidays)
    merah_dalam = any(is_merah(a + dt.timedelta(days=i), holidays) for i in range(total_days))
    menempel = merah_depan or merah_belakang or merah_dalam
    kunci = normalize_sub(sub)

    base = {
        "totalDays": total_days, "workdays": workdays, "deductionDays": 0,
        "pendingDays": 0, "toleranceUsed": 0, "suggestionDays": 0,
        "adjacentToRed": menempel, "startDate": a.isoformat(), "endDate": b.isoformat(),
    }

    if kunci is None:
        base["leaveKind"] = "annual"
        if menempel:
            base.update(mode="otomatis", deductionDays=3, suggestionDays=3)
            base["explanation"] = (
                f"Cuti menempel {HARI_MERAH_LABEL} (H-1/H+1 atau menjembatani), "
                "sesuai ketentuan perusahaan pemotongan saldo cuti 3 hari.")
        elif total_days == 1 and a.isoweekday() in (2, 3, 4, 5):
            base.update(mode="otomatis", deductionDays=1, suggestionDays=1)
            base["explanation"] = ("Cuti satu hari pada Selasa-Jumat dan tidak menempel "
                                   "tanggal merah/Minggu, dihitung 1 hari.")
        elif a.isoweekday() in (2, 3, 4, 5) and b.isoweekday() in (2, 3, 4, 5):
            base.update(mode="otomatis", deductionDays=workdays, suggestionDays=workdays)
            base["explanation"] = (f"Cuti {total_days} hari pada Selasa-Jumat tanpa menempel "
                                   f"tanggal merah/Minggu, dihitung {workdays} hari kerja.")
        else:
            base.update(mode="otomatis", deductionDays=workdays, suggestionDays=workdays)
            base["explanation"] = (f"Cuti {total_days} hari, dihitung {workdays} hari kerja "
                                   "menurut jadwal kerja.")
        return base

    base["leaveKind"] = "special"
    base["subReason"] = kunci
    base["subReasonLabel"] = LABEL_KHUSUS.get(kunci, kunci)
    tol = TOLERANSI_KHUSUS.get(kunci, 0)
    if tol is None:  # opname / bencana alam
        base.update(mode="toleransi_tanpa_batas", toleranceUsed=workdays)
        base["explanation"] = (f"{base['subReasonLabel']} ditoleransi perusahaan berapa pun "
                               "lamanya dan tidak memotong saldo cuti.")
        return base
    if tol == 0:  # lainnya
        base.update(mode="menunggu_kebijakan", pendingDays=workdays, suggestionDays=0)
        base["explanation"] = ("Kategori Lainnya menunggu kebijakan HR; aplikasi desktop HR "
                               "yang menentukan pemotongan saldo atau tidak.")
        return base
    if workdays <= tol:
        base.update(mode="toleransi", toleranceUsed=workdays)
        base["explanation"] = (f"{base['subReasonLabel']}: {workdays} hari masih dalam toleransi "
                               f"{tol} hari dari perusahaan, tidak memotong saldo cuti.")
        return base
    kelebihan = workdays - tol
    if menempel:
        # Keputusan manajemen: kelebihan hari yang berdekatan tanggal
        # merah/Minggu TIDAK dipotong otomatis — HR menentukan 1 atau 3 hari.
        base.update(mode="hr_putusan", toleranceUsed=tol,
                    pendingDays=kelebihan, suggestionDays=1 if kelebihan <= 1 else 3)
        base["explanation"] = (f"{base['subReasonLabel']}: {tol} hari pertama dalam toleransi "
                               f"perusahaan; kelebihan {kelebihan} hari berdekatan tanggal "
                               "merah/Minggu sehingga pemotongan tidak otomatis - HR "
                               "menentukan dipotong 1 atau 3 hari.")
        return base
    if kunci == "menikah":
        # Keputusan manajemen: kelebihan cuti menikah langsung memotong saldo.
        base.update(mode="otomatis", toleranceUsed=tol, deductionDays=kelebihan,
                    suggestionDays=kelebihan)
        base["explanation"] = (f"{base['subReasonLabel']}: {tol} hari pertama dalam toleransi "
                               f"perusahaan; kelebihan {kelebihan} hari langsung memotong "
                               "saldo cuti.")
        return base
    base.update(mode="menunggu_kebijakan", toleranceUsed=tol,
                pendingDays=kelebihan, suggestionDays=kelebihan)
    base["explanation"] = (f"{base['subReasonLabel']}: {tol} hari pertama dalam toleransi "
                           f"perusahaan; kelebihan {kelebihan} hari menunggu kebijakan HR "
                           "(aplikasi desktop HR yang menentukan).")
    return base


def ringkas_untuk_karyawan(hasil: dict) -> str:
    """Satu kalimat ringkas untuk pratinjau di form pengajuan."""
    if hasil["mode"] == "hr_putusan" and hasil["pendingDays"]:
        return (f"Kelebihan {hasil['pendingDays']} hari berdekatan tanggal merah/Minggu: "
                "pemotongan ditentukan HR (1 atau 3 hari), belum memotong saldo.")
    if hasil["mode"] == "menunggu_kebijakan" and hasil["pendingDays"]:
        return (f"Menunggu kebijakan HR untuk {hasil['pendingDays']} hari kelebihan "
                "(tidak langsung memotong saldo).")
    if hasil["deductionDays"]:
        return f"Pemotongan saldo cuti: {hasil['deductionDays']} hari. {hasil['explanation']}"
    return f"Tidak memotong saldo cuti. {hasil['explanation']}"
