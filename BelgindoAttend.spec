"""Lapisan data HR untuk Appwrite (pengganti bertahap backend.py). Kunci dibaca dari apikey.txt."""
import datetime as dt
import hashlib
import json
import math
import os
import secrets
import sys
import requests

from logic import FACE_ENROLLMENT_HOURS, validate_interview_schedule, validate_work_assignment

sys.modules.setdefault("supa", type(sys)("supa")).__dict__.setdefault("Supa", None)
import config
from backend import Backend, SetupError, base_dir
from logic import DEFAULT_OFFICE, late_minutes

BASE = "https://sgp.cloud.appwrite.io/v1"
T = "/tablesdb/belgindo/tables/karyawan/rows"
WAKTU = ("interviewAt", "faceEnrollmentUntil")


def _waktu(v):
    try:
        return dt.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        return None


def konversi(row):
    d = {k: v for k, v in row.items() if not k.startswith("$") and v is not None}
    try:
        d.update(json.loads(d.pop("ekstra", None) or "{}"))
    except ValueError:
        pass
    for k in ("education", "workHistory"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else ({} if k == "education" else [])
        except ValueError:
            d[k] = {} if k == "education" else []
    for k in WAKTU:
        d[k] = _waktu(d.get(k))
    d["registrationConsent"] = bool(d.get("registrationConsentAt"))
    return d


class AppwriteBackend(Backend):
    def __init__(self, folder=None):
        p = os.path.join(folder or base_dir(), "apikey.txt")
        if not os.path.exists(p):
            raise SetupError("apikey.txt tidak ditemukan di:\n" + p)
        self.h = {
            "X-Appwrite-Project": "6b28d1ee00115d5b8027",
            "Content-Type": "application/json",
            "X-Appwrite-Key": open(p, encoding="utf-8-sig").read().strip(),
        }

    def _req(self, m, path, **kw):
        r = requests.request(m, BASE + path, headers=self.h, timeout=30, **kw)
        if r.status_code >= 400:
            raise RuntimeError(r.json().get("message", r.text) if r.text else str(r.status_code))
        return r

    def employees(self):
        hasil, off = {}, 0
        while True:
            q = [
                json.dumps({"method": "limit", "values": [100]}),
                json.dumps({"method": "offset", "values": [off]}),
            ]
            rows = self._req("GET", T, params={"queries[]": q}).json()["rows"]
            hasil.update({r["$id"]: konversi(r) for r in rows})
            if len(rows) < 100:
                return hasil
            off += 100

    def _get(self, uid):
        try:
            return konversi(self._req("GET", f"{T}/{uid}").json())
        except RuntimeError:
            raise ValueError("Data pendaftar tidak ditemukan atau sudah berubah.")

    def _kolom(self):
        if not hasattr(self, "_cols"):
            self._cols = {
                c["key"]
                for c in self._req(
                    "GET",
                    T[:-5] + "/columns",
                    params={"queries[]": json.dumps({"method": "limit", "values": [100]})},
                ).json()["columns"]
            }
        return self._cols

    def _patch(self, uid, data):
        data = {k: (v.isoformat() if isinstance(v, dt.datetime) else v) for k, v in data.items()}
        cols = self._kolom()
        utama = {k: v for k, v in data.items() if k in cols}
        lain = {k: v for k, v in data.items() if k not in cols}
        if lain:
            lama = self._req("GET", f"{T}/{uid}").json().get("ekstra")
            utama["ekstra"] = json.dumps({**json.loads(lama or "{}"), **lain})
        self._req("PATCH", f"{T}/{uid}", json={"data": utama})

    def _employee_ref_and_data(self, uid):
        return None, self._get(uid)

    def update_employee(self, uid, **fields):
        d = self._get(uid)
        if d.get("status") in ("pending", "invited", "face_ready") and fields.get("status", d.get("status")) != d.get("status"):
            raise ValueError("Status pendaftar hanya boleh diubah melalui tindakan alur rekrutmen.")
        self._patch(uid, fields)

    def save_employee_profile(self, uid, is_coordinator=False, **fields):
        d = self._get(uid)
        if d.get("status") in ("pending", "invited", "face_ready") and fields.get("status", d.get("status")) != d.get("status"):
            raise ValueError("Status pendaftar hanya boleh diubah melalui tindakan alur rekrutmen.")
        baru = {**d, **fields}
        grup = lambda x: self._team_group(x.get("position"), x.get("workArea"), x.get("division"))
        if is_coordinator:
            if baru.get("status") != "active" or not grup(baru)[1]:
                raise ValueError("Koordinator harus aktif dan memiliki posisi/bagian.")
            for u, o in self.employees().items():
                if u != uid and o.get("status") == "active" and o.get("isCoordinator") and grup(o)[0] == grup(baru)[0]:
                    raise ValueError(f"Bagian ini sudah memiliki koordinator: {o.get('name') or u}.")
        self._patch(uid, {**fields, "isCoordinator": bool(is_coordinator), "teamGroupKey": grup(baru)[0]})

    def delete_employee(self, uid):
        self._req("DELETE", f"{T}/{uid}")

    D = "/tablesdb/belgindo/tables/dok/rows"

    def _id(self, koleksi, kunci):
        return hashlib.sha1(f"{koleksi}/{kunci}".encode()).hexdigest()[:32]

    def _docs(self, koleksi):
        try:
            hasil, off = [], 0
            while True:
                q = [
                    json.dumps({"method": "equal", "attribute": "koleksi", "values": [koleksi]}),
                    json.dumps({"method": "limit", "values": [100]}),
                    json.dumps({"method": "offset", "values": [off]}),
                ]
                rows = self._req("GET", self.D, params={"queries[]": q}).json()["rows"]
                hasil += [(x["kunci"], x) for x in (json.loads(r["data"]) for r in rows)]
                if len(rows) < 100:
                    return hasil
                off += 100
        except RuntimeError as exc:
            if "could not be found" in str(exc).lower():
                return []
            raise

    def _put(self, koleksi, kunci, data):
        data = {**data, "kunci": kunci}
        self._req(
            "PUT",
            f"{self.D}/{self._id(koleksi, kunci)}",
            json={"data": {"koleksi": koleksi, "data": json.dumps(data)}},
        )

    def _ubah(self, koleksi, kunci, fields):
        d = dict(self._docs(koleksi)).get(kunci)
        if d is None:
            raise ValueError("Data tidak ditemukan.")
        self._put(koleksi, kunci, {**d, **fields})

    def office(self):
        off = dict(
            DEFAULT_OFFICE,
            lat=config.WORK_SITE_LATITUDE,
            lng=config.WORK_SITE_LONGITUDE,
            radiusM=float(config.WORK_SITE_RADIUS_METERS),
            hrContact=config.HR_CONTACT_EMAIL,
        )
        off.update(dict(self._docs("config")).get("office", {}))
        return off

    def save_office(self, data):
        self._put("config", "office", data)

    def holidays(self, year=None):
        rows = [
            {**d, "_id": k}
            for k, d in self._docs("holidays")
            if year is None or str(d.get("date", "")).startswith(f"{int(year):04d}-")
        ]
        return sorted(rows, key=lambda r: (r.get("date", ""), r.get("type", "")))

    def save_holiday(self, date_value, name, kind, source="SKB 3 Menteri"):
        tgl, name = str(date_value).strip(), str(name).strip()
        dt.date.fromisoformat(tgl)
        if not name:
            raise ValueError("Nama hari libur wajib diisi.")
        if kind not in ("national", "joint_leave"):
            raise ValueError("Jenis tanggal tidak valid.")
        self._put("holidays", f"{tgl}_{kind}", {"date": tgl, "name": name, "type": kind, "source": source})
        return f"{tgl}_{kind}"

    def delete_holiday(self, doc_id):
        self._req("DELETE", f"{self.D}/{self._id('holidays', doc_id)}")

    def absence_requests(self, limit=300):
        return self._docs("absences")[:limit]

    def update_absence_status(self, rid, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Status tidak valid.")
        self._ubah("absences", rid, {"status": status})

    def overtime_requests(self, limit=500):
        return self._docs("overtimes")[:limit]

    def confirm_standalone_overtime(self, rid):
        d = dict(self._docs("overtimes")).get(str(rid)) or {}
        if d.get("approvalRoute") != "hr_standalone" or d.get("status") != "completed_pending_hr":
            raise ValueError("Hanya lembur mandiri yang sudah selesai yang dapat dikonfirmasi.")
        self._ubah("overtimes", str(rid), {"status": "completed_hr_confirmed"})
        return "completed_hr_confirmed"

    def team_verifications(self, date):
        return {}

    def cleanup_rejections(self, now=None):
        return 0

    def late_permission_requests(self, limit=300):
        hari = dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).date()
        label = {"menunggu_hr": "pending", "disetujui_hr": "approved", "ditolak_hr": "rejected"}
        out = []
        for r in self._absensi(str(hari - dt.timedelta(days=60)), str(hari)):
            st = r.get("status")
            if st not in label or not r.get("waktu"):
                continue
            out.append(
                (
                    r["id"],
                    {
                        "uid": r.get("uid", ""),
                        "name": r.get("name"),
                        "date": r.get("tanggal", ""),
                        "status": label[st],
                        "reason": f"Absen terlambat {r.get('menit', '')} menit",
                        "requestedTime": late_time(r["waktu"]),
                    },
                )
            )
        return out[::-1][:limit]

    def update_late_permission_status(self, rid, status):
        self.decide_late(rid, status == "approved")

    def delete_photos(self, paths):
        for f in filter(None, paths):
            try:
                self._req("DELETE", f"/storage/buckets/berkas/files/{f}")
            except RuntimeError as e:
                if "not be found" not in str(e).lower():
                    raise

    def last_purge(self):
        return dict(self._docs("config")).get("cleanup", {}).get("lastRun", "")

    def run_purge(self, today):
        if today.day < 10:
            return 0
        awal = today.replace(day=1)
        n = 0
        for r in self._absensi("2000-01-01", str(awal - dt.timedelta(days=1))):
            if r.get("foto"):
                self.delete_photos([r["foto"]])
                self._req("PATCH", f"/tablesdb/belgindo/tables/absensi/rows/{r['id']}", json={"data": {"foto": "-"}})
                n += 1
        self._put("config", "cleanup", {"lastRun": today.strftime("%Y-%m"), "deleted": n})
        return n

    def schedule_interview(self, uid, interview_at, interview_note, now=None):
        at = validate_interview_schedule(interview_at, interview_note, now=now)
        d = self._get(uid)
        if not (
            d.get("status") == "pending"
            or (d.get("status") == "invited" and d.get("interviewResponse") == "cannot_attend")
        ):
            raise ValueError("Pendaftar harus pending atau meminta penjadwalan ulang.")
        self._patch(
            uid,
            {
                "status": "invited",
                "interviewAt": at.isoformat(),
                "interviewNote": str(interview_note).strip(),
                "interviewResponse": "pending",
                "faceEnrollmentUntil": None,
            },
        )
        return at

    def reject_applicant(self, uid, now=None):
        d = self._get(uid)
        if d.get("status") != "pending":
            raise ValueError("Pendaftar hanya dapat ditolak jika statusnya pending.")
        for f in filter(None, (d.get("ktpPhoto"), d.get("masterPhoto"))):
            try:
                self._req("DELETE", f"/storage/buckets/berkas/files/{f}")
            except RuntimeError as e:
                if "not be found" not in str(e).lower():
                    raise RuntimeError("Gagal menghapus foto; pendaftar belum ditolak: " + str(e))
        self._req("DELETE", f"{T}/{uid}")

    def open_face_enrollment(self, uid, now=None):
        d = self._get(uid)
        if d.get("status") != "invited" or d.get("interviewResponse") != "attending":
            raise ValueError("Pendaftar harus mengonfirmasi hadir sebelum pendaftaran wajah dibuka.")
        sekarang = now or dt.datetime.now(dt.timezone.utc)
        if d.get("interviewAt") is None or d["interviewAt"] > sekarang:
            raise ValueError("Pendaftaran wajah hanya dapat dibuka saat jadwal interview tiba.")
        if d.get("masterPhoto"):
            raise ValueError("Pendaftar sudah memiliki data wajah.")
        sampai = sekarang + dt.timedelta(hours=FACE_ENROLLMENT_HOURS)
        self._patch(uid, {"faceEnrollmentUntil": sampai.isoformat()})
        return sampai

    def activate_applicant(self, uid, position, work_area, work_start, work_end):
        f = validate_work_assignment(position, work_area, work_start, work_end)
        if self._get(uid).get("status") != "face_ready":
            raise ValueError("Aktivasi hanya dapat dilakukan setelah pendaftaran wajah selesai (status face_ready).")
        self._patch(uid, {"status": "active", "faceEnrollmentUntil": None, **f})

    def create_employee_id(self, uid):
        d = self._get(uid)
        if d.get("employeeId"):
            return d["employeeId"]
        if d.get("status") != "active":
            raise ValueError("ID hanya dapat dibuat untuk karyawan aktif.")
        huruf = "".join(c for c in str(d.get("position") or "").upper() if c.isalpha())[:2]
        if len(huruf) != 2:
            raise ValueError("Jabatan harus memiliki minimal dua huruf untuk membuat ID.")
        for _ in range(20):
            kode = f"BR{huruf}{secrets.randbelow(10**6):06d}"
            try:
                self._patch(uid, {"employeeId": kode})
                return kode
            except RuntimeError as e:
                if "already exists" not in str(e).lower() and "unique" not in str(e).lower():
                    raise
        raise RuntimeError("Gagal membuat ID unik, coba lagi.")

    def _absensi(self, date_from, date_to):
        hasil, off = [], 0
        while True:
            q = [
                json.dumps({"method": "greaterThanEqual", "attribute": "tanggal", "values": [date_from]}),
                json.dumps({"method": "lessThanEqual", "attribute": "tanggal", "values": [date_to]}),
                json.dumps({"method": "limit", "values": [100]}),
                json.dumps({"method": "offset", "values": [off]}),
            ]
            rows = self._req("GET", "/tablesdb/belgindo/tables/absensi/rows", params={"queries[]": q}).json()["rows"]
            hasil += [{"id": r["$id"], **{k: v for k, v in r.items() if not k.startswith("$")}} for r in rows]
            if len(rows) < 100:
                return hasil
            off += 100

    def photo(self, path):
        return self._req("GET", f"/storage/buckets/berkas/files/{path}/view").content

    def set_schedule(self, uid, jadwal, division):
        if jadwal not in ("normal", "shift1", "shift2"):
            raise ValueError("Jadwal tidak valid.")
        self._patch(uid, {"jadwal": jadwal, "division": str(division or "").strip()[:80]})

    def decide_late(self, row_id, approve):
        path = f"/tablesdb/belgindo/tables/absensi/rows/{row_id}"
        if self._req("GET", path).json().get("status") != "menunggu_hr":
            raise ValueError("Absen ini sudah diputuskan.")
        self._req("PATCH", path, json={"data": {"status": "disetujui_hr" if approve else "ditolak_hr"}})

    def attendance(self, date_from, date_to):
        hasil, off = {}, self.office()
        for r in self._absensi(date_from, date_to):
            key = f"{r['uid']}_{r['tanggal']}"
            x = hasil.setdefault(key, {"uid": r["uid"], "name": r.get("name", ""), "date": r["tanggal"]})
            e = {
                "ts": _waktu(r["waktu"]),
                "photo": r.get("foto") if r.get("foto") != "-" else "",
                "catatan": r.get("catatan") or "",
            }
            if r.get("lokasi"):
                e["distanceM"] = jarak_m(*map(float, r["lokasi"].split(",")), off["lat"], off["lng"])
            if r["jenis"] == "masuk":
                e["status"] = r.get("status") or ""
                e["scheduleStart"] = MULAI.get((r.get("jadwal"), dt.date.fromisoformat(r["tanggal"]).weekday() == 5), "08:00")
            x["checkIn" if r["jenis"] == "masuk" else "checkOut"] = e
        return sorted(hasil.items(), key=lambda v: (v[1]["date"], v[1]["name"]))


MULAI = {
    ("shift1", False): "06:00",
    ("shift1", True): "06:00",
    ("shift2", False): "14:00",
    ("shift2", True): "11:30",
}


def late_time(iso):
    dt_obj = _waktu(iso)
    if dt_obj is None:
        return ""
    return dt_obj.astimezone(dt.timezone(dt.timedelta(hours=7))).strftime("%H:%M")


def jarak_m(a, b, c, d):
    p, q = math.radians(a), math.radians(c)
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(math.radians(d - b) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))
```[cite: 9]
