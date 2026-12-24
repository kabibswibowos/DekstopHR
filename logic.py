"""Logika murni (tanpa GUI) agar mudah diuji."""
import datetime as dt
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

from leave_engine import hitung_cuti, normalize_sub  # mesin cuti tunggal (TS-04)

WIB = ZoneInfo("Asia/Jakarta")
DEFAULT_OFFICE = {
    "lat": -7.050674,
    "lng": 110.632633,
    "radiusM": 100.0,
    "maxAccuracyM": 50.0,
    "faceThreshold": 0.65,
    "spoofThreshold": 1.0,
    "hrContact": "kabib.belgindo@gmail.com",
}

ANNUAL_LEAVE_QUOTA = 12
LEBARAN_LEAVE_DEDUCTION = 6
BASE_REMAINING_LEAVE = ANNUAL_LEAVE_QUOTA - LEBARAN_LEAVE_DEDUCTION  # 6

REJECTION_RETENTION_DAYS = 30
FACE_ENROLLMENT_HOURS = 2
LIFECYCLE_STATUSES = ("pending", "invited", "face_ready", "active", "leave", "inactive", "terminated")


def to_wib(ts):
    """Normalize datetime or ISO-8601 text to an aware WIB datetime."""
    if ts is None or ts == "":
        return None
    if isinstance(ts, str):
        try:
            ts = dt.datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if not isinstance(ts, dt.datetime):
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(WIB)


def hhmm(ts):
    t = to_wib(ts)
    return t.strftime("%H:%M") if t else ""


def late_minutes(ts, work_start="08:00"):
    """Terlambat bila menit masuk > jam mulai (08:00 pas = tepat waktu)."""
    t = to_wib(ts)
    if t is None:
        return 0
    h, m = map(int, work_start.split(":"))
    diff = (t.hour * 60 + t.minute) - (h * 60 + m)
    return diff if diff > 0 else 0


def entry_flags(entry, office, tolerance_s=120):
    """Catatan untuk HRD dari satu entri checkIn/checkOut."""
    if not entry:
        return []
    flags = []
    ts, ct = entry.get("ts"), entry.get("clientTime")
    parsed_ts = to_wib(ts)
    try:
        client_ms = float(ct) if ct not in (None, "") else None
    except (TypeError, ValueError):
        client_ms = None
    if parsed_ts is not None and client_ms is not None:
        server_ms = parsed_ts.timestamp() * 1000
        if abs(server_ms - client_ms) > tolerance_s * 1000:
            flags.append("jam HP tidak sinkron")
    face_score = entry.get("faceScore")
    spoof_score = entry.get("spoofScore")
    try:
        if face_score is not None and float(face_score) < office["faceThreshold"]:
            flags.append("kecocokan wajah rendah")
    except (TypeError, ValueError):
        pass
    try:
        if spoof_score is not None and float(spoof_score) > office["spoofThreshold"]:
            flags.append("dicurigai spoof")
    except (TypeError, ValueError):
        pass
    try:
        if entry.get("distanceM") is not None and float(entry["distanceM"]) > office["radiusM"]:
            flags.append("di luar radius")
    except (TypeError, ValueError):
        pass
    return flags


def prev_months_to_clean(folders, today):
    """Folder bulan (YYYY-MM) yang boleh dihapus: sebelum bulan berjalan, dan hanya mulai tanggal 10."""
    if today.day < 10:
        return []
    cur = today.strftime("%Y-%m")
    return sorted(f for f in folders if len(f) == 7 and f < cur)


def _parse_iso_date(val):
    if isinstance(val, dt.date) and not isinstance(val, dt.datetime):
        return val
    if isinstance(val, dt.datetime):
        return val.astimezone(WIB).date() if val.tzinfo else val.date()
    if not val:
        return None
    try:
        return dt.date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def leave_deduction_for_request(req: dict, holidays: set[str] | None = None) -> tuple[int, list[str]]:
    """TS-04: CERMIN mesin cuti server. Seluruh aturan potongan cuti delegasikan
    penuh ke leave_engine.py (salinan identik dengan Function API) sehingga
    perhitungan Desktop HR selalu identik dengan server:
    - menempel tanggal merah/Minggu -> 3 hari; Selasa-Jumat non-merah -> 1 hari;
    - toleransi khusus (menikah 3, keluarga meninggal 2, opname/bencana tanpa
      batas); kelebihan & Lainnya -> menunggu kebijakan HR.
    Return: (hari_yang_pasti_dipotong, catatan_penjelasan).
    """
    holidays = holidays or set()
    category = str(req.get("category") or "").strip().lower()
    if category and "cuti" not in category and "tidak masuk" not in category:
        return 0, []

    start = _parse_iso_date(req.get("startDate") or req.get("date"))
    end = _parse_iso_date(req.get("endDate") or req.get("date") or start)
    if not start:
        return 1, ["Tanggal tidak terbaca; diasumsikan 1 hari."]
    if not end or end < start:
        end = start

    sub = normalize_sub(req.get("subReason") or (None if "tidak masuk" in category else category))
    hasil = hitung_cuti(start, end, sub, set(holidays))
    notes = [hasil["explanation"]]
    if hasil["pendingDays"]:
        notes.append(f"{hasil['pendingDays']} hari menunggu kebijakan HR (belum memotong saldo).")
    return int(hasil["deductionDays"]), notes


def calculate_employee_leave_balance(
    uid: str,
    absence_requests: list[tuple[str, dict]],
    year: int | None = None,
    holidays: set[str] | None = None,
) -> dict:
    """Menghitung sisa cuti karyawan untuk tahun berjalan."""
    target_year = year or dt.datetime.now(WIB).year
    used_approved = 0
    used_pending = 0
    details = []

    for rid, req in absence_requests:
        if req.get("uid") != uid:
            continue
        status = str(req.get("status") or "pending").lower()
        if status == "rejected":
            continue
        start = _parse_iso_date(req.get("startDate") or req.get("date"))
        end = _parse_iso_date(req.get("endDate") or req.get("date") or start)
        if not start:
            continue
        if not end or end < start:
            end = start
        year_start = dt.date(target_year, 1, 1)
        year_end = dt.date(target_year, 12, 31)
        clipped_start, clipped_end = max(start, year_start), min(end, year_end)
        if clipped_end < clipped_start:
            continue
        scoped = dict(req, startDate=clipped_start.isoformat(), endDate=clipped_end.isoformat())
        ded, notes = leave_deduction_for_request(scoped, holidays=holidays)
        # Keputusan HR mengalahkan hitungan otomatis (sama dengan server).
        if status == "approved":
            if req.get("deductFromSaldo") is False:
                ded = 0
            elif req.get("deductionDays") is not None:
                value = max(0.0, float(req["deductionDays"]))
                ded = int(value) if value.is_integer() else value
        if status == "approved":
            used_approved += ded
        elif status == "pending":
            used_pending += ded
        details.append({"id": rid, "status": status, "deduction": ded, "notes": notes, "raw": req})

    remaining = max(0, BASE_REMAINING_LEAVE - used_approved)
    return {
        "year": target_year,
        "quotaTotal": ANNUAL_LEAVE_QUOTA,
        "lebaranDeducted": LEBARAN_LEAVE_DEDUCTION,
        "baseRemaining": BASE_REMAINING_LEAVE,
        "usedApproved": used_approved,
        "usedPending": used_pending,
        "remaining": remaining,
        "details": details,
    }


def validate_interview_schedule(interview_at, interview_note, now=None):
    """Validate and normalize a future interview timestamp and its location/note."""
    if not isinstance(interview_at, dt.datetime):
        raise ValueError("Tanggal dan waktu wawancara tidak valid.")
    note = str(interview_note or "").strip()
    if not note:
        raise ValueError("Isi lokasi atau catatan wawancara.")
    if interview_at.tzinfo is None:
        interview_at = interview_at.replace(tzinfo=WIB)
    scheduled = interview_at.astimezone(dt.timezone.utc)
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.timezone.utc)
    if scheduled <= current.astimezone(dt.timezone.utc):
        raise ValueError("Jadwal wawancara harus berada di masa depan.")
    return scheduled


def validate_work_assignment(position, work_area, work_start, work_end):
    """Validate the required role and work hours before activating."""
    position = str(position or "").strip()
    work_area = str(work_area or "").strip()
    if not position:
        raise ValueError("Jabatan wajib diisi sebelum aktivasi.")
    normalized = {}
    for key, value, label in (("workStart", work_start, "jam masuk"), ("workEnd", work_end, "jam pulang")):
        value = str(value or "").strip()
        try:
            dt.datetime.strptime(value, "%H:%M")
        except ValueError as exc:
            raise ValueError(f"Format {label} harus HH:MM, mis. 08:00.") from exc
        normalized[key] = value
    return {"position": position, "workArea": work_area, **normalized}


def whatsapp_invite_url(phone, interview_at, interview_note):
    """Build a wa.me invitation URL; never sends a message or calls an external service."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0"):
        digits = "62" + digits[1:]
    elif digits.startswith("8"):
        digits = "62" + digits
    if not digits or len(digits) < 9:
        raise ValueError("Nomor WhatsApp pendaftar tidak valid.")
    if not isinstance(interview_at, dt.datetime):
        raise ValueError("Jadwal wawancara belum tersedia.")
    local_at = interview_at.replace(tzinfo=WIB) if interview_at.tzinfo is None else interview_at.astimezone(WIB)
    note = str(interview_note or "").strip()
    message = (
        "Halo, kami mengundang Anda untuk wawancara Belgindo. "
        f"Jadwal: {local_at:%d-%m-%Y} pukul {local_at:%H:%M} WIB. "
        f"Lokasi/catatan: {note}. Mohon konfirmasi kehadiran."
    )
    return f"https://wa.me/{digits}?text={quote(message, safe='')}"


def attendance_gate(current_time, has_late_permission=False, expected_time=None):
    """Return the existing app's attendance guidance state for a local time."""
    if has_late_permission and expected_time:
        h, m = map(int, expected_time.split(":"))
        return "allowed_late_permission" if current_time >= dt.time(h, m) else "wait_expected_time"
    minute = current_time.hour * 60 + current_time.minute
    start = 8 * 60
    if minute <= start - 5:
        return "normal"
    if minute < start:
        return "light_warning"
    if minute <= start + 5:
        return "heavy_warning"
    if minute <= start + 30:
        return "blocked"
    return "late_permission_required"


def hitung_alpa(year, today, start_date, work_days, holidays, attended, excused, inactive=()):
    """Tanggal hari kerja tanpa absen masuk dan tanpa izin/cuti disetujui, sampai kemarin.

    attended: set "YYYY-MM-DD"; excused: set date; inactive: [(dari, sampai_eksklusif)].
    """
    if not start_date:
        return []
    day = max(start_date, dt.date(year, 1, 1))
    last = min(today - dt.timedelta(days=1), dt.date(year, 12, 31))
    result = []
    while day <= last:
        iso = day.isoformat()
        workday = day.isoweekday() in work_days if work_days else day.isoweekday() != 7
        if (workday and iso not in holidays and iso not in attended and day not in excused
                and not any(a <= day < b for a, b in inactive)):
            result.append(iso)
        day += dt.timedelta(days=1)
    return result
