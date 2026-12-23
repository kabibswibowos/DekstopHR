"""Lapisan data HR untuk Appwrite TablesDB dan Storage.

Kunci dibaca dari apikey.txt di folder aplikasi.
Endpoint/project diselaraskan dengan Portal BR (Android) dan Function api.
"""
from __future__ import annotations

import datetime as dt
import getpass
import socket
import hashlib
import json
import math
import os
import secrets
import unicodedata
import sys

import requests

from logic import (
    DEFAULT_OFFICE,
    FACE_ENROLLMENT_HOURS,
    validate_interview_schedule,
    validate_work_assignment,
)

import config


def base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


class SetupError(Exception):
    pass

BASE = getattr(config, "APPWRITE_ENDPOINT", "https://sgp.cloud.appwrite.io/v1")
PROJECT = getattr(config, "APPWRITE_PROJECT_ID", "6b28d1ee00115d5b8027")
DB = getattr(config, "APPWRITE_DATABASE", "belgindo")
BUCKET = getattr(config, "APPWRITE_BUCKET", "berkas")
T = f"/tablesdb/{DB}/tables/karyawan/rows"
A = f"/tablesdb/{DB}/tables/absensi/rows"
L = f"/tablesdb/{DB}/tables/lembur/rows"
H = f"/tablesdb/{DB}/tables/holidays/rows"
D = f"/tablesdb/{DB}/tables/dok/rows"
G = f"/tablesdb/{DB}/tables/audit_log/rows"
WAKTU = ("interviewAt", "faceEnrollmentUntil")
WIB = dt.timezone(dt.timedelta(hours=7))

# jam mulai per (jadwal, is_saturday)
MULAI = {
    ("normal", False): "08:00",
    ("normal", True): "08:00",
    ("shift1", False): "06:00",
    ("shift1", True): "06:00",
    ("shift2", False): "14:00",
    ("shift2", True): "11:30",
}


def _waktu(v):
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v
    try:
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _iso(v=None):
    t = v or dt.datetime.now(dt.timezone.utc)
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.isoformat()


def jarak_m(a, b, c, d):
    p, q = math.radians(a), math.radians(c)
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(math.radians(d - b) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))


def late_time(iso):
    dt_obj = _waktu(iso)
    if dt_obj is None:
        return ""
    return dt_obj.astimezone(WIB).strftime("%H:%M")


def konversi(row):
    d = {k: v for k, v in row.items() if not str(k).startswith("$") and v is not None}
    d["$id"] = row.get("$id")
    try:
        d.update(json.loads(d.pop("ekstra", None) or "{}"))
    except (ValueError, TypeError):
        pass
    for k in ("education", "workHistory"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else ({} if k == "education" else [])
        except (ValueError, TypeError):
            d[k] = {} if k == "education" else []
    for k in ("faceEmbedding", "workDays"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else []
        except (ValueError, TypeError):
            d[k] = []
    for k in WAKTU:
        d[k] = _waktu(d.get(k))
    d["registrationConsent"] = bool(d.get("registrationConsentAt"))
    d["isCoordinator"] = bool(d.get("isCoordinator"))
    d["jadwal"] = d.get("jadwal") or "normal"
    d["division"] = d.get("division") or d.get("workArea") or ""
    return d


def _hr_decision_audit():
    """Return traceable desktop reviewer metadata; configure BELGINDO_HR_OPERATOR for HR identity."""
    operator = (os.getenv("BELGINDO_HR_OPERATOR") or "").strip()
    if operator:
        source = "configured_hr_operator"
    else:
        operator = getpass.getuser() or "unknown"
        source = "desktop_os_account_unverified"
    return {"reviewedBy": operator[:128], "reviewSource": source,
            "reviewHost": socket.gethostname()[:128], "reviewedAt": _iso()}


class AppwriteBackend:
    def __init__(self, folder=None):
        p = os.path.join(folder or base_dir(), "apikey.txt")
        if not os.path.exists(p):
            raise SetupError("apikey.txt tidak ditemukan di:\n" + p)
        key = open(p, encoding="utf-8-sig").read().strip()
        if not key:
            raise SetupError("apikey.txt kosong.")
        self.h = {
            "X-Appwrite-Project": PROJECT,
            "Content-Type": "application/json",
            "X-Appwrite-Key": key,
        }

    def _req(self, m, path, **kw):
        r = requests.request(m, BASE + path, headers=self.h, timeout=45, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", r.text)
            except Exception:
                msg = r.text or str(r.status_code)
            raise RuntimeError(msg)
        return r

    def _rows(self, table_path, queries=None, limit=100):
        hasil, off = [], 0
        while True:
            q = list(queries or [])
            q += [
                json.dumps({"method": "limit", "values": [limit]}),
                json.dumps({"method": "offset", "values": [off]}),
            ]
            rows = self._req("GET", table_path, params={"queries[]": q}).json().get("rows") or []
            hasil += rows
            if len(rows) < limit:
                return hasil
            off += limit

    # ---- karyawan ----

    def employees(self):
        rows = self._rows(T)
        return {r["$id"]: konversi(r) for r in rows}

    def _get(self, uid):
        try:
            return konversi(self._req("GET", f"{T}/{uid}").json())
        except RuntimeError as e:
            raise ValueError("Data pendaftar tidak ditemukan.") from e

    def _kolom(self):
        try:
            cols = self._req("GET", f"/tablesdb/{DB}/tables/karyawan/columns").json().get("columns") or []
            return {c.get("key") for c in cols if c.get("key")}
        except Exception:
            return set()

    def _patch(self, uid, data):
        normalized = {}
        for k, v in data.items():
            if isinstance(v, dt.datetime):
                normalized[k] = v.isoformat()
            else:
                normalized[k] = v

        cols = self._kolom()
        if cols:
            utama = {k: v for k, v in normalized.items() if k in cols}
            lain = {k: v for k, v in normalized.items() if k not in cols}
        else:
            utama, lain = dict(normalized), {}

        if lain:
            try:
                lama = self._req("GET", f"{T}/{uid}").json().get("ekstra")
                ekstra_obj = json.loads(lama or "{}")
            except Exception:
                ekstra_obj = {}
            for k, v in lain.items():
                if v is None:
                    ekstra_obj.pop(k, None)
                else:
                    ekstra_obj[k] = v
            utama["ekstra"] = json.dumps(ekstra_obj, ensure_ascii=False)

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
        try:
            d = self._get(uid)
            for key in ("ktpPhoto", "masterPhoto"):
                fid = d.get(key)
                if fid:
                    self.delete_photos([fid])
        except Exception:
            pass
        self._req("DELETE", f"{T}/{uid}")

    # ---- dok / office ----

    def _dok_get(self, doc_id):
        try:
            r = self._req("GET", f"{D}/{doc_id}").json()
            payload = r.get("payload") or "{}"
            if isinstance(payload, str):
                return json.loads(payload or "{}")
            return payload or {}
        except Exception:
            return {}

    def _dok_put(self, doc_id, data: dict):
        body = {"payload": json.dumps(data, ensure_ascii=False), "updatedAt": _iso()}
        try:
            self._req("GET", f"{D}/{doc_id}")
            self._req("PATCH", f"{D}/{doc_id}", json={"data": body})
        except RuntimeError:
            self._req(
                "POST",
                D,
                json={"rowId": doc_id, "data": body, "permissions": []},
            )

    def office(self):
        off = dict(
            DEFAULT_OFFICE,
            lat=config.WORK_SITE_LATITUDE,
            lng=config.WORK_SITE_LONGITUDE,
            radiusM=float(config.WORK_SITE_RADIUS_METERS),
            hrContact=config.HR_CONTACT_EMAIL,
        )
        off.update(self._dok_get("office"))
        return off

    def save_office(self, data):
        cur = self.office()
        cur.update(data or {})
        self._dok_put("office", cur)

    # ---- pemberitahuan ----
    P = f"/tablesdb/{DB}/tables/pemberitahuan/rows"

    def notifications(self):
        return sorted(self._rows(self.P), key=lambda r: r.get("waktu") or "", reverse=True)

    def send_notification(self, judul, isi):
        judul, isi = judul.strip(), isi.strip()
        if not judul or not isi:
            raise ValueError("Judul dan isi wajib diisi.")
        data = {"judul": judul[:120], "isi": isi[:2000], "waktu": dt.datetime.now(WIB).isoformat(timespec="seconds")}
        self._req("POST", self.P, json={"rowId": "n" + os.urandom(12).hex(), "data": data})

    def delete_notification(self, row_id):
        self._req("DELETE", f"{self.P}/{row_id}")

    # ---- holidays ----

    def holidays(self, year=None):
        rows = self._rows(H)
        out = []
        for r in rows:
            d = {k: v for k, v in r.items() if not str(k).startswith("$")}
            d["_id"] = r["$id"]
            d["date"] = d.get("tanggal") or d.get("date") or ""
            d["type"] = d.get("jenis") or d.get("type") or "national"
            if year is not None and not str(d["date"]).startswith(f"{int(year):04d}-"):
                continue
            out.append(d)
        return sorted(out, key=lambda x: (x.get("date", ""), x.get("type", "")))

    def save_holiday(self, date_value, name, kind, source="SKB 3 Menteri"):
        tgl, name = str(date_value).strip(), str(name).strip()
        dt.date.fromisoformat(tgl)
        if not name:
            raise ValueError("Nama hari libur wajib diisi.")
        kind_map = {"national": "nasional", "joint_leave": "cuti_bersama", "nasional": "nasional", "cuti_bersama": "cuti_bersama"}
        jenis = kind_map.get(kind, kind)
        for r in self._rows(H):
            if (r.get("tanggal") or "") == tgl:
                self._req(
                    "PATCH",
                    f"{H}/{r['$id']}",
                    json={"data": {"tanggal": tgl, "name": name, "jenis": jenis}},
                )
                return r["$id"]
        rid = hashlib.sha1(tgl.encode()).hexdigest()[:16]
        self._req(
            "POST",
            H,
            json={"rowId": rid, "data": {"tanggal": tgl, "name": name, "jenis": jenis}},
        )
        return rid

    def delete_holiday(self, doc_id):
        self._req("DELETE", f"{H}/{doc_id}")

    # ---- absensi / rekap ----

    def _absensi(self, date_from, date_to):
        rows = self._rows(
            A,
            [
                json.dumps({"method": "greaterThanEqual", "attribute": "tanggal", "values": [date_from]}),
                json.dumps({"method": "lessThanEqual", "attribute": "tanggal", "values": [date_to]}),
            ],
        )
        out = []
        for r in rows:
            item = {"id": r["$id"], **{k: v for k, v in r.items() if not str(k).startswith("$")}}
            try:
                info = json.loads(item.get("info") or "{}")
                if isinstance(info, dict): item.update(info)
            except (ValueError, TypeError):
                pass
            late = item.get("lateLevel")
            if late:
                item["statusKeterlambatan"] = {"ringan": "light", "berat": "heavy", "berat_menunggu_hr": "menunggu_hr"}.get(late, late)
            if item.get("scheduleStart") and not item.get("jamMulai"):
                item["jamMulai"] = item["scheduleStart"]
            if item.get("scheduleLabel") and not item.get("jadwalLabel"):
                item["jadwalLabel"] = item["scheduleLabel"]
            out.append(item)
        return out

    def attendance(self, date_from, date_to):
        hasil, off = {}, self.office()
        for r in self._absensi(date_from, date_to):
            key = f"{r.get('uid')}_{r.get('tanggal')}"
            x = hasil.setdefault(
                key,
                {"uid": r.get("uid", ""), "name": r.get("name", ""), "date": r.get("tanggal", "")},
            )
            e = {
                "ts": _waktu(r.get("waktu")),
                "photo": r.get("foto") if r.get("foto") not in (None, "", "-") else "",
                "catatan": r.get("note") or r.get("catatan") or "",
                "statusKeterlambatan": r.get("statusKeterlambatan") or "",
                "mockLocation": bool(r.get("mockLocation")),
                "outsideRadius": bool(r.get("outsideRadius")),
                "sessionId": r.get("sessionId") or "",
            }
            lat, lng = r.get("lat"), r.get("lng")
            if lat is not None and lng is not None:
                try:
                    e["distanceM"] = float(r["distanceM"]) if r.get("distanceM") is not None else jarak_m(
                        float(lat), float(lng), float(off["lat"]), float(off["lng"])
                    )
                except (TypeError, ValueError):
                    pass
            elif r.get("lokasi"):
                try:
                    e["distanceM"] = jarak_m(*map(float, str(r["lokasi"]).split(",")), off["lat"], off["lng"])
                except Exception:
                    pass
            if r.get("jenis") == "masuk":
                e["status"] = r.get("statusKeterlambatan") or r.get("status") or ""
                label = r.get("jadwalLabel") or r.get("jadwal") or "normal"
                try:
                    is_sat = dt.date.fromisoformat(r["tanggal"]).weekday() == 5
                except Exception:
                    is_sat = False
                e["scheduleStart"] = r.get("jamMulai") or MULAI.get((label, is_sat), "08:00")
                x["checkIn"] = e
            elif r.get("jenis") == "pulang":
                x["checkOut"] = e
        return sorted(hasil.items(), key=lambda v: (v[1].get("date", ""), v[1].get("name", "")))

    def photo(self, path):
        if not path or path == "-":
            raise RuntimeError("Foto tidak tersedia.")
        return self._req("GET", f"/storage/buckets/{BUCKET}/files/{path}/view").content

    def delete_photos(self, paths):
        for f in filter(None, paths):
            if f == "-":
                continue
            try:
                self._req("DELETE", f"/storage/buckets/{BUCKET}/files/{f}")
            except RuntimeError as e:
                msg = str(e).lower()
                if "not be found" not in msg and "could not be found" not in msg:
                    raise

    def last_purge(self):
        return self._dok_get("cleanup").get("lastRun", "")

    def run_purge(self, today):
        if isinstance(today, str):
            today = dt.date.fromisoformat(today)
        purge_day = int(getattr(config, "PHOTO_PURGE_DAY", 10))
        if today.day < purge_day:
            return 0
        awal = today.replace(day=1)
        batas = str(awal - dt.timedelta(days=1))
        n = 0
        for r in self._absensi("2000-01-01", batas):
            fid = r.get("foto")
            if fid and fid != "-":
                # Putuskan referensi database terlebih dahulu. Jika PATCH gagal,
                # file tetap ada sehingga tidak meninggalkan referensi yang rusak.
                self._req("PATCH", f"{A}/{r['id']}", json={"data": {"foto": "-"}})
                self.delete_photos([fid])
                n += 1
        self._dok_put("cleanup", {"lastRun": today.strftime("%Y-%m"), "deleted": n})
        return n

    # ---- keterlambatan ----

    def late_permission_requests(self, limit=300):
        hari = dt.datetime.now(WIB).date()
        label = {"menunggu_hr": "pending", "disetujui_hr": "approved", "ditolak_hr": "rejected", "heavy": "pending"}
        out = []
        for r in self._absensi(str(hari - dt.timedelta(days=60)), str(hari)):
            st = r.get("statusKeterlambatan") or r.get("status") or ""
            if st in label and r.get("jenis") == "masuk":
                out.append((r["id"], {"uid": r.get("uid", ""), "name": r.get("name"), "date": r.get("tanggal", ""),
                    "status": label[st], "reason": f"Status keterlambatan: {st}", "requestedTime": late_time(r.get("waktu")), "_source": "absensi"}))
        # Pengajuan eksplisit dari APK disimpan sebagai audit_log; gabungkan ke antrean HR.
        reviews = self._dok_get("late_permission_reviews")
        try:
            logs = self._rows(G, [json.dumps({"method": "equal", "attribute": "action", "values": ["ajukan_terlambat"]})], limit=limit)
        except Exception:
            logs = []
        for r in logs:
            try: meta = json.loads(r.get("toValue") or r.get("meta") or "{}")
            except Exception: meta = {}
            rid = r.get("$id")
            review = reviews.get(rid) or {}
            out.append((rid, {"uid": r.get("targetUid") or r.get("actor") or "", "name": r.get("actorName") or "",
                "date": meta.get("date") or "", "status": review.get("status") or "pending", "reason": meta.get("reason") or "",
                "requestedTime": meta.get("requestedTime") or "", "_source": "audit_log"}))
        out.sort(key=lambda x: x[1].get("date", ""), reverse=True)
        return out[:limit]

    def update_late_permission_status(self, rid, status):
        if status not in ("approved", "rejected", "pending"):
            raise ValueError("Status izin terlambat tidak valid.")
        # ID dari audit_log disimpan di dok, bukan dipatch sebagai row absensi.
        reviews = self._dok_get("late_permission_reviews")
        if rid in reviews or not self._row_exists(A, rid):
            reviews[str(rid)] = {"status": status, **_hr_decision_audit()}
            self._dok_put("late_permission_reviews", reviews)
            # Sinkronkan keputusan HR ke catatan absensi bila pengajuan dibuat
            # setelah karyawan sudah check-in.
            try:
                audit = self._req("GET", f"{G}/{rid}").json()
                meta = json.loads(audit.get("meta") or audit.get("toValue") or "{}")
                uid = audit.get("targetUid") or audit.get("actor") or ""
                tanggal = meta.get("date") or ""
                if uid and tanggal:
                    level = "disetujui_hr" if status == "approved" else "ditolak_hr" if status == "rejected" else "berat_menunggu_hr"
                    for attendance in self._absensi(tanggal, tanggal):
                        if attendance.get("uid") != uid or attendance.get("jenis") != "masuk":
                            continue
                        info = attendance.get("info") or {}
                        if isinstance(info, str):
                            try: info = json.loads(info)
                            except (ValueError, TypeError): info = {}
                        if not isinstance(info, dict): info = {}
                        info["lateLevel"] = level
                        self._req("PATCH", f"{A}/{attendance['id']}", json={"data": {"info": json.dumps(info, ensure_ascii=False)}})
            except Exception:
                # Review tetap tersimpan; rekap dapat diperbarui pada sinkronisasi berikutnya.
                pass
            return
        mapping = {"approved": "disetujui_hr", "rejected": "ditolak_hr", "pending": "menunggu_hr"}
        self._req("PATCH", f"{A}/{rid}", json={"data": {"statusKeterlambatan": mapping[status]}})

    def _row_exists(self, path, rid):
        try:
            self._req("GET", f"{path}/{rid}")
            return True
        except Exception:
            return False

    def decide_late(self, row_id, approve):
        self.update_late_permission_status(row_id, "approved" if approve else "rejected")

    # ---- izin ----

    def absence_requests(self, limit=300):
        try:
            rows = self._rows(
                G,
                [json.dumps({"method": "equal", "attribute": "action", "values": ["ajukan_izin"]})],
            )
        except Exception:
            return []
        reviews = self._dok_get("absence_reviews")
        out = []
        for r in rows[:limit]:
            meta = {}
            try:
                meta = json.loads(r.get("toValue") or r.get("meta") or "{}")
            except Exception:
                pass
            rid = r["$id"]
            rev = reviews.get(rid) or {}
            out.append(
                (
                    rid,
                    {
                        "uid": r.get("targetUid") or r.get("actor") or "",
                        "name": r.get("actorName") or "",
                        "startDate": meta.get("startDate") or "",
                        "endDate": meta.get("endDate") or meta.get("startDate") or "",
                        "date": meta.get("startDate") or "",
                        "status": rev.get("status") or "pending",
                        "reason": meta.get("reason") or "",
                        "category": meta.get("category") or "Tidak Masuk",
                        "reviewedAt": rev.get("reviewedAt"),
                    },
                )
            )
        return out

    def update_absence_status(self, rid, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Status pengajuan tidak valid.")
        reviews = self._dok_get("absence_reviews")
        reviews[str(rid)] = {"status": status, **_hr_decision_audit()}
        self._dok_put("absence_reviews", reviews)
        return status

    # ---- lembur ----

    def overtime_requests(self, limit=500):
        try:
            rows = self._rows(L)
        except Exception:
            return []
        out = []
        for r in rows[:limit]:
            d = {k: v for k, v in r.items() if not str(k).startswith("$")}
            d["_id"] = r["$id"]
            d["id"] = r["$id"]
            d["date"] = d.get("tanggal") or ""
            d["endTime"] = d.get("end") or d.get("endTime") or ""
            d["reason"] = d.get("note") or ""
            d["managerUid"] = d.get("approvedBy") or ""
            d["approvalRoute"] = "hr_standalone" if d.get("isMandiri") else "mandor"
            try:
                day = dt.date.fromisoformat(d["date"])
                def on_day(value):
                    if not value: return None
                    tm = dt.time.fromisoformat(str(value))
                    return dt.datetime.combine(day, tm, tzinfo=WIB)
                d["startAt"] = on_day(d.get("start"))
                d["endAt"] = on_day(d.get("end"))
                if d["startAt"] and d["endAt"]:
                    d["durationMinutes"] = max(0, int((d["endAt"] - d["startAt"]).total_seconds() // 60))
            except (TypeError, ValueError):
                d["startAt"] = d["endAt"] = None
            st = str(d.get("status") or "").lower()
            if st == "submitted_hr":
                d["status"] = "completed_pending_hr"
            elif st == "confirmed":
                d["status"] = "approved"
            elif st == "pending_coord":
                d["status"] = "pending"
            out.append((r["$id"], d))
        return out

    def confirm_standalone_overtime(self, rid):
        row = self._req("GET", f"{L}/{rid}").json()
        is_standalone = bool(row.get("isMandiri")) or row.get("approvalRoute") == "hr_standalone"
        st = str(row.get("status") or "").lower()
        if not is_standalone or st != "completed_pending_hr":
            raise ValueError("HR dapat mengonfirmasi setelah karyawan mandiri menyelesaikan lembur dan absen pulang.")
        self._req(
            "PATCH",
            f"{L}/{rid}",
            json={"data": {"status": "completed_hr_confirmed", "approvedAt": _iso()}},
        )
        return "completed_hr_confirmed"

    def team_verifications(self, date):
        return {}

    def cleanup_rejections(self, now=None):
        return 0

    # ---- rekrutmen ----

    def schedule_interview(self, uid, interview_at, interview_note, now=None):
        scheduled = validate_interview_schedule(interview_at, interview_note, now=now)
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
                "interviewAt": scheduled.isoformat(),
                "interviewNote": str(interview_note).strip(),
                "interviewResponse": "pending",
                "faceEnrollmentUntil": None,
            },
        )
        return scheduled

    def reject_applicant(self, uid, now=None):
        d = self._get(uid)
        if d.get("status") != "pending":
            raise ValueError("Pendaftar hanya dapat ditolak jika statusnya pending.")
        paths = []
        for key in ("ktpPhoto", "masterPhoto"):
            val = d.get(key)
            if isinstance(val, str) and val.strip() and val.strip() not in paths:
                paths.append(val.strip())
        if paths:
            self.delete_photos(paths)
        instant = dt.datetime.now(dt.timezone.utc)
        rejection_id = "r" + hashlib.sha1(str(uid).encode("utf-8")).hexdigest()[:31]
        self._dok_put(rejection_id, {
            "status": "rejected",
            "rejectedAt": instant.isoformat(timespec="seconds"),
            "expiresAt": (instant + dt.timedelta(days=180)).isoformat(timespec="seconds"),
        })
        self._req("DELETE", f"{T}/{uid}")
        return {"status": "rejected", "deleted": True}

    def open_face_enrollment(self, uid, now=None):
        d = self._get(uid)
        if d.get("status") != "invited" or d.get("interviewResponse") != "attending":
            raise ValueError("Pendaftar harus mengonfirmasi hadir sebelum pendaftaran wajah dibuka.")
        instant = now or dt.datetime.now(dt.timezone.utc)
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=dt.timezone.utc)
        until = instant.astimezone(dt.timezone.utc) + dt.timedelta(hours=FACE_ENROLLMENT_HOURS)
        self._patch(uid, {"faceEnrollmentUntil": until.isoformat()})
        return until

    def activate_applicant(self, uid, position, work_area, work_start, work_end):
        fields = validate_work_assignment(position, work_area, work_start, work_end)
        d = self._get(uid)
        if d.get("status") != "face_ready":
            raise ValueError("Aktivasi hanya dapat dilakukan setelah pendaftaran wajah selesai (status face_ready).")
        patch = {
            "status": "active",
            **fields,
            "division": work_area or d.get("division") or "",
            "jadwal": d.get("jadwal") or "normal",
            "faceEnrollmentUntil": None,
        }
        self._patch(uid, patch)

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

    def set_schedule(self, uid, jadwal, division):
        if jadwal not in ("normal", "shift1", "shift2"):
            raise ValueError("Jadwal tidak valid.")
        self._patch(uid, {"jadwal": jadwal, "division": str(division or "").strip()[:80]})

    @staticmethod
    def _team_group(position, work_area, division=""):
        def norm(value):
            value = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
            return " ".join(value.split())
        pos, area, div = norm(position), norm(work_area), norm(division)
        parts = [pos, area]
        if div:
            parts.append(div)
        raw = "\x1f".join(parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest(), pos, area, div


    def import_official_holidays_2027(self):
        # SKB 3 Menteri: 1205/2026, 3/2026, dan 2/2026.
        rows = [
            ("2026-12-24", "Cuti Bersama Natal", "joint_leave"),
            ("2026-12-25", "Hari Raya Natal", "national"),
            ("2027-01-01", "Tahun Baru 2027 Masehi", "national"),
            ("2027-01-05", "Isra Mikraj Nabi Muhammad SAW 1448 H", "national"),
            ("2027-02-06", "Tahun Baru Imlek 2578 Kongzili", "national"),
            ("2027-03-08", "Hari Suci Nyepi (Tahun Baru Saka 1949)", "national"),
            ("2027-03-10", "Idulfitri 1448 Hijriah", "national"),
            ("2027-03-11", "Idulfitri 1448 Hijriah", "national"),
            ("2027-03-26", "Wafat Yesus Kristus", "national"),
            ("2027-03-28", "Kebangkitan Yesus Kristus (Paskah)", "national"),
            ("2027-05-01", "Hari Buruh Internasional", "national"),
            ("2027-05-06", "Kenaikan Yesus Kristus", "national"),
            ("2027-05-17", "Iduladha 1448 Hijriah", "national"),
            ("2027-05-20", "Hari Raya Waisak 2571 BE", "national"),
            ("2027-06-01", "Hari Lahir Pancasila", "national"),
            ("2027-06-06", "1 Muharam Tahun Baru Islam 1449 H", "national"),
            ("2027-08-15", "Maulid Nabi Muhammad SAW", "national"),
            ("2027-08-17", "Proklamasi Kemerdekaan RI", "national"),
            ("2027-12-25", "Kelahiran Yesus Kristus (Natal)", "national"),
            ("2027-12-26", "Isra Mikraj Nabi Muhammad SAW 1449 H", "national"),
            ("2027-02-05", "Cuti Bersama Tahun Baru Imlek", "joint_leave"),
            ("2027-03-09", "Cuti Bersama Idulfitri 1448 H", "joint_leave"),
            ("2027-03-12", "Cuti Bersama Idulfitri 1448 H", "joint_leave"),
            ("2027-03-15", "Cuti Bersama Idulfitri 1448 H", "joint_leave"),
            ("2027-03-25", "Cuti Bersama Wafat Yesus Kristus", "joint_leave"),
            ("2027-05-18", "Cuti Bersama Iduladha 1448 H", "joint_leave"),
            ("2027-05-19", "Cuti Bersama Hari Raya Waisak", "joint_leave"),
            ("2027-12-24", "Cuti Bersama Natal", "joint_leave"),
        ]
        for date_value, name, kind in rows:
            self.save_holiday(date_value, name, kind, "SKB 3 Menteri 1205/2026, 3/2026, 2/2026")
        return len(rows)

