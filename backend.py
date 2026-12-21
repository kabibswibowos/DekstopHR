"""Lapisan data HRD: Firestore (Admin SDK) + Supabase Storage.

Rahasia dibaca dari hr_local.json (di samping aplikasi), TIDAK tertanam di
source maupun .exe.
"""
import datetime as dt
import json
import os
import hashlib
import unicodedata
import sys

import config
from logic import DEFAULT_OFFICE, FACE_ENROLLMENT_HOURS, REJECTION_RETENTION_DAYS
from supa import Supa


def base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


class SetupError(Exception):
    pass


def _read_json_object(path, label):
    """Read a JSON object and report a safe, actionable file-specific error."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            value = json.load(f)
    except json.JSONDecodeError as exc:
        raise SetupError(
            f"Format {label} tidak valid. Periksa file:\n{path}\n"
            f"Kesalahan pada baris {exc.lineno}, kolom {exc.colno}.\n"
            "Pastikan file hanya berisi satu objek JSON utuh; jangan menambahkan teks di luar kurung kurawal."
        ) from exc
    except UnicodeDecodeError as exc:
        raise SetupError(f"{label} bukan teks UTF-8 yang valid:\n{path}") from exc
    except OSError as exc:
        raise SetupError(f"Tidak dapat membaca {label}:\n{path}\n{exc}") from exc
    if not isinstance(value, dict):
        raise SetupError(f"Isi {label} harus berupa objek JSON (diawali {{ dan diakhiri }}):\n{path}")
    return value


def load_local():
    p = os.path.join(base_dir(), "hr_local.json")
    if not os.path.exists(p):
        raise SetupError(f"hr_local.json tidak ditemukan di:\n{base_dir()}\n\nSalin hr_local.example.json menjadi hr_local.json lalu isi.")
    cfg = _read_json_object(p, "hr_local.json")
    sa = cfg.get("service_account", "serviceAccount.json")
    if not isinstance(sa, str) or not sa.strip():
        raise SetupError("Kolom service_account di hr_local.json harus berisi nama/lokasi file JSON service account.")
    if not os.path.isabs(sa):
        sa = os.path.join(base_dir(), sa)
    if not os.path.exists(sa):
        raise SetupError(f"File service account tidak ditemukan:\n{sa}")
    # Validate the credential file here, before Firebase attempts to create a JWT.
    # Keep the parsed object in memory; never print or expose private_key.
    service_account_data = _read_json_object(sa, "file Firebase service account")
    required = ("type", "project_id", "private_key", "client_email", "token_uri")
    missing = [name for name in required if not service_account_data.get(name)]
    if missing:
        raise SetupError(
            "File Firebase service account tidak lengkap. Kolom yang tidak ada/kosong: "
            + ", ".join(missing) + f"\nFile: {sa}"
        )
    if service_account_data.get("type") != "service_account":
        raise SetupError(f"File Firebase bukan kredensial service account yang benar:\n{sa}")
    if service_account_data.get("project_id") != config.FIREBASE_PROJECT_ID:
        raise SetupError(
            "Project ID pada file Firebase service account tidak cocok dengan aplikasi.\n"
            f"Aplikasi: {config.FIREBASE_PROJECT_ID}\n"
            f"File: {service_account_data.get('project_id')}"
        )
    key = cfg.get("supabase_secret_key", "")
    if not isinstance(key, str) or not key or key.startswith("ISI_"):
        raise SetupError("supabase_secret_key di hr_local.json belum diisi.")
    cfg["service_account"] = service_account_data
    return cfg


def _as_utc_datetime(value):
    """Convert Firestore Timestamp/datetime to an aware UTC datetime."""
    if hasattr(value, "to_datetime"):
        value = value.to_datetime()
    if not isinstance(value, dt.datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


class Backend:
    def __init__(self):
        import firebase_admin
        from firebase_admin import credentials, firestore
        self._fs = firestore
        cfg = load_local()
        try:
            firebase_admin.initialize_app(credentials.Certificate(cfg["service_account"]),
                                          {"projectId": config.FIREBASE_PROJECT_ID})
        except Exception as exc:
            # Avoid displaying credential contents while making auth failures diagnosable.
            raise RuntimeError(
                "Firebase gagal memuat kredensial. Pastikan file service account berasal "
                "dari project yang benar dan kuncinya masih aktif. "
                f"Detail: {type(exc).__name__}: {exc}"
            ) from exc
        self.db = firestore.client()
        self.supa = Supa(config.SUPABASE_URL, cfg["supabase_secret_key"], config.SUPABASE_BUCKET)

    # --- konfigurasi kantor ---
    def office(self):
        ref = self.db.collection("config").document("office")
        d = ref.get()
        off = dict(DEFAULT_OFFICE, lat=config.WORK_SITE_LATITUDE, lng=config.WORK_SITE_LONGITUDE,
                   radiusM=float(config.WORK_SITE_RADIUS_METERS), hrContact=config.HR_CONTACT_EMAIL)
        if d.exists:
            off.update(d.to_dict())
        else:
            ref.set(off)
        return off

    def save_office(self, data):
        self.db.collection("config").document("office").set(data)

    # --- karyawan dan alur rekrutmen ---
    def employees(self):
        return {d.id: d.to_dict() for d in self.db.collection("employees").stream()}

    def _employee_ref_and_data(self, uid):
        ref = self.db.collection("employees").document(uid)
        snap = ref.get()
        if not snap.exists:
            raise ValueError("Data pendaftar tidak ditemukan atau sudah berubah.")
        return ref, (snap.to_dict() or {})

    def _server_now(self):
        """Read a Firestore server timestamp so desktop clock changes cannot open face enrollment early."""
        import uuid
        probe = self.db.collection("_server_clock_probes").document(uuid.uuid4().hex)
        probe.set({"at": self._fs.SERVER_TIMESTAMP})
        try:
            snap = probe.get()
            value = snap.get("at") if hasattr(snap, "get") else (snap.to_dict() or {}).get("at")
            instant = _as_utc_datetime(value)
            if instant is None:
                raise RuntimeError("Waktu server Firebase tidak dapat dibaca.")
            return instant
        finally:
            probe.delete()

    def create_employee_id(self, uid):
        """Reserve a never-reused BR + first two job-title letters + six digits ID atomically."""
        import secrets
        ref, data = self._employee_ref_and_data(uid)
        if data.get("employeeId"):
            return data["employeeId"]
        if data.get("status") != "active":
            raise ValueError("ID hanya dapat dibuat untuk karyawan aktif.")
        letters = "".join(ch for ch in str(data.get("position") or "").upper() if ch.isalpha())[:2]
        if len(letters) != 2:
            raise ValueError("Jabatan harus memiliki minimal dua huruf untuk membuat ID.")
        transaction = self.db.transaction()
        @self._fs.transactional
        def reserve(tx):
            snap = ref.get(transaction=tx)
            if not snap.exists:
                raise ValueError("Data karyawan tidak ditemukan.")
            current = snap.to_dict() or {}
            if current.get("employeeId"):
                return current["employeeId"]
            if current.get("status") != "active":
                raise ValueError("ID hanya dapat dibuat untuk karyawan aktif.")
            current_letters = "".join(ch for ch in str(current.get("position") or "").upper() if ch.isalpha())[:2]
            if len(current_letters) != 2:
                raise ValueError("Jabatan harus memiliki minimal dua huruf.")
            for _ in range(100):
                candidate = f"BR{current_letters}-{secrets.randbelow(1_000_000):06d}"
                registry = self.db.collection("employee_ids").document(candidate)
                if not registry.get(transaction=tx).exists:
                    tx.create(registry, {"uid": uid, "employeeId": candidate,
                                         "createdAt": self._fs.SERVER_TIMESTAMP})
                    tx.update(ref, {"employeeId": candidate, "employeeIdCreatedAt": self._fs.SERVER_TIMESTAMP})
                    return candidate
            raise RuntimeError("Tidak berhasil mendapatkan nomor ID unik. Coba kembali.")
        return reserve(transaction)

    def update_employee(self, uid, **fields):
        """Update legacy employee fields; cannot skip a recruitment transition."""
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") in ("pending", "invited", "face_ready") and fields.get("status", data.get("status")) != data.get("status"):
            raise ValueError("Status pendaftar hanya boleh diubah melalui tindakan alur rekrutmen.")
        ref.update(fields)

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

    def save_employee_profile(self, uid, is_coordinator=False, **fields):
        """Save profile and atomically enforce one active coordinator per position/area."""
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") in ("pending", "invited", "face_ready") and fields.get("status", data.get("status")) != data.get("status"):
            raise ValueError("Status pendaftar hanya boleh diubah melalui tindakan alur rekrutmen.")
        status = fields.get("status", data.get("status"))
        position = fields.get("position", data.get("position", ""))
        work_area = fields.get("workArea", data.get("workArea", ""))
        division = fields.get("division", data.get("division", data.get("divisionName", "")))
        group_key, norm_position, norm_area, norm_division = self._team_group(position, work_area, division)
        if is_coordinator and status != "active":
            raise ValueError("Mandor/Koordinator harus berstatus aktif.")
        if is_coordinator and not norm_position:
            raise ValueError("Isi posisi/bagian sebelum menetapkan Mandor/Koordinator.")

        old_key = str(data.get("teamGroupKey") or self._team_group(data.get("position"), data.get("workArea"), data.get("division", data.get("divisionName", "")))[0])
        old_role = bool(data.get("isCoordinator", False))
        group_ref = self.db.collection("team_groups").document(group_key)
        old_group_ref = self.db.collection("team_groups").document(old_key)

        # Backward-compatible guard: detect an existing coordinator in legacy records.
        if is_coordinator:
            for other in self.db.collection("employees").stream():
                if other.id == uid:
                    continue
                od = other.to_dict() or {}
                if od.get("status") == "active" and od.get("isCoordinator") is True:
                    other_key = self._team_group(od.get("position"), od.get("workArea") or od.get("jobSection"), od.get("division", od.get("divisionName", "")))[0]
                    if other_key == group_key:
                        raise ValueError(f"Bagian/posisi ini sudah memiliki Mandor/Koordinator: {od.get('name') or other.id}. Cabut atau pindahkan jabatan tersebut terlebih dahulu.")

        fields.update({"teamGroupKey": group_key, "isCoordinator": bool(is_coordinator),
                       "teamGroupLabel": " / ".join(x for x in (str(position or '').strip(), str(work_area or '').strip()) if x),
                       "division": division or "", "teamAssignmentUpdatedAt": self._fs.SERVER_TIMESTAMP,
                       "managerUid": self._fs.DELETE_FIELD})
        transaction = self.db.transaction()
        @self._fs.transactional
        def save(tx):
            current_snap = ref.get(transaction=tx)
            if not current_snap.exists:
                raise ValueError("Data karyawan tidak ditemukan.")
            current = current_snap.to_dict() or {}
            lock_snap = group_ref.get(transaction=tx)
            old_lock_snap = old_group_ref.get(transaction=tx) if old_key != group_key else lock_snap
            lock_owner = lock_snap.get("coordinatorUid") if lock_snap.exists else ""
            if is_coordinator and lock_owner and lock_owner != uid:
                raise ValueError("Bagian/posisi ini sudah memiliki Mandor/Koordinator lain. Muat ulang data HR.")
            if is_coordinator:
                tx.set(group_ref, {"coordinatorUid": uid, "position": str(position or '').strip(),
                                   "workArea": str(work_area or '').strip(), "division": str(division or '').strip(),
                                   "updatedAt": self._fs.SERVER_TIMESTAMP})
            elif lock_snap.exists and lock_owner == uid:
                tx.delete(group_ref)
            if old_key != group_key and old_lock_snap.exists and old_lock_snap.get("coordinatorUid") == uid:
                tx.delete(old_group_ref)
            tx.update(ref, fields)
            if bool(current.get("isCoordinator", False)) != bool(is_coordinator) or old_key != group_key:
                event_ref = self.db.collection("team_assignment_history").document()
                tx.set(event_ref, {"employeeUid": uid, "oldTeamGroupKey": old_key,
                                   "newTeamGroupKey": group_key, "oldIsCoordinator": bool(current.get("isCoordinator", False)),
                                   "newIsCoordinator": bool(is_coordinator), "changedAt": self._fs.SERVER_TIMESTAMP})
        save(transaction)

    def delete_employee(self, uid):
        self.db.collection("employees").document(uid).delete()

    def schedule_interview(self, uid, interview_at, interview_note, now=None):
        """Accept a pending applicant by scheduling an interview; date is a Timestamp.

        ``now`` is injectable for deterministic tests; production callers omit it.
        """
        from logic import validate_interview_schedule
        scheduled_at = validate_interview_schedule(interview_at, interview_note, now=now)
        ref, data = self._employee_ref_and_data(uid)
        if not (data.get("status") == "pending" or
                (data.get("status") == "invited" and data.get("interviewResponse") == "cannot_attend")):
            raise ValueError("Pendaftar harus pending atau meminta penjadwalan ulang.")
        ref.update({"status": "invited", "interviewAt": scheduled_at,
                    "interviewNote": str(interview_note).strip(), "interviewResponse": "pending",
                    "faceEnrollmentUntil": self._fs.DELETE_FIELD})
        return scheduled_at

    def reject_applicant(self, uid, now=None):
        """Delete application photos and atomically tombstone + delete the pending employee."""
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") != "pending":
            raise ValueError("Pendaftar hanya dapat ditolak jika statusnya pending; undangan tidak dapat ditolak di sini.")
        instant = _as_utc_datetime(now or dt.datetime.now(dt.timezone.utc))
        if instant is None:
            raise ValueError("Waktu penolakan tidak valid.")

        paths = []
        for key in ("ktpPhoto", "masterPhoto"):
            path = data.get(key)
            if isinstance(path, str) and path.strip() and path.strip() not in paths:
                paths.append(path.strip())
        # Older clients use this canonical path even when the property is absent.
        canonical_master = f"master/{uid}.jpg"
        if canonical_master not in paths:
            paths.append(canonical_master)
        try:
            if paths:
                self.delete_photos(paths)
        except Exception as exc:
            raise RuntimeError(f"Gagal menghapus foto pendaftaran dari Supabase; data pendaftar belum ditolak: {exc}") from exc

        try:
            ref.delete()
        except Exception as exc:
            raise RuntimeError(f"Foto sudah dihapus, tetapi gagal menghapus data pendaftar di Firestore: {exc}") from exc
        return {"status": "rejected", "deleted": True}

    def open_face_enrollment(self, uid, now=None):
        """Open a two-hour face-registration window for an invited applicant without a face."""
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") != "invited" or data.get("interviewResponse") != "attending":
            raise ValueError("Pendaftar harus mengonfirmasi hadir sebelum pendaftaran wajah dibuka.")
        scheduled = _as_utc_datetime(data.get("interviewAt"))
        instant = _as_utc_datetime(now or dt.datetime.now(dt.timezone.utc))
        if scheduled is None or instant is None or scheduled > instant:
            raise ValueError("Pendaftaran wajah hanya dapat dibuka saat jadwal interview tiba.")
        if any(data.get(k) for k in ("faceEmbedding", "masterPhoto", "faceRegisteredAt")):
            raise ValueError("Pendaftar sudah memiliki data wajah.")
        if instant is None:
            raise ValueError("Waktu pembukaan pendaftaran wajah tidak valid.")
        until = instant + dt.timedelta(hours=FACE_ENROLLMENT_HOURS)
        ref.update({"faceEnrollmentUntil": until})
        return until

    def activate_applicant(self, uid, position, work_area, work_start, work_end):
        """Activate only a face_ready applicant, with all required work assignment fields."""
        from logic import validate_work_assignment
        fields = validate_work_assignment(position, work_area, work_start, work_end)
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") != "face_ready":
            raise ValueError("Aktivasi hanya dapat dilakukan setelah pendaftaran wajah selesai (status face_ready).")
        patch = {"status": "active", **fields}
        delete_field = getattr(self._fs, "DELETE_FIELD", None)
        if delete_field is not None:
            patch["faceEnrollmentUntil"] = delete_field
        else:
            # Fallback for test doubles; a real Firebase Admin SDK always has DELETE_FIELD.
            patch["faceEnrollmentUntil"] = None
        ref.update(patch)

    def cleanup_rejections(self, now=None):
        """Delete only tombstones whose expiresAt is at least 30 days old."""
        instant = _as_utc_datetime(now or dt.datetime.now(dt.timezone.utc))
        if instant is None:
            raise ValueError("Waktu pembersihan tidak valid.")
        expired_refs = []
        for snap in self.db.collection("registration_rejections").stream():
            record = snap.to_dict() or {}
            expires_at = _as_utc_datetime(record.get("expiresAt"))
            if expires_at is not None and expires_at <= instant:
                expired_refs.append(snap.reference)
        deleted = 0
        # Stay below Firestore's 500-write batch limit.
        for offset in range(0, len(expired_refs), 450):
            batch = self.db.batch()
            chunk = expired_refs[offset:offset + 450]
            for ref in chunk:
                batch.delete(ref)
            batch.commit()
            deleted += len(chunk)
        return deleted

    # --- absensi ---
    def attendance(self, date_from, date_to):
        """Ambil absensi pada rentang tanggal dengan batas waktu jaringan."""
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self.db.collection("attendance").where(
            filter=FieldFilter("date", ">=", date_from)
        ).where(
            filter=FieldFilter("date", "<=", date_to)
        )
        # Jangan biarkan proses startup menunggu stream Firestore tanpa batas.
        rows = [(d.id, d.to_dict()) for d in q.stream(timeout=30)]
        return sorted(rows, key=lambda x: (x[1].get("date", ""), x[1].get("name") or ""))

    def absence_requests(self, limit=300):
        q = self.db.collection("absences").order_by("ts", direction=self._fs.Query.DESCENDING).limit(limit)
        return [(d.id, d.to_dict()) for d in q.stream()]

    def late_permission_requests(self, limit=300):
        q = self.db.collection("late_permissions").order_by("ts", direction=self._fs.Query.DESCENDING).limit(limit)
        return [(d.id, d.to_dict()) for d in q.stream()]

    def update_late_permission_status(self, request_id, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Status izin terlambat tidak valid.")
        ref = self.db.collection("late_permissions").document(request_id)
        fields = {"status": status, "reviewedAt": self._fs.SERVER_TIMESTAMP}
        if status == "approved":
            snap = ref.get()
            data = snap.to_dict() or {}
            fields["allowedTime"] = data.get("requestedTime", "08:31")
        ref.update(fields)
        data = ref.get().to_dict() or {}
        self._finish_permission_lock(data, request_id, status)

    def _finish_permission_lock(self, data, request_id, status):
        uid = str(data.get("uid") or "")
        date = str(data.get("date") or data.get("startDate") or "")
        if not uid or not date:
            return
        lock = self.db.collection("permission_request_locks").document(f"{uid}_{date.replace('-', '')}")
        snap = lock.get()
        if snap.exists and snap.get("requestId") == request_id:
            lock.update({"status": status, "reviewedAt": self._fs.SERVER_TIMESTAMP,
                         "updatedAt": self._fs.SERVER_TIMESTAMP})

    def update_absence_status(self, request_id, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Status pengajuan tidak valid.")
        ref = self.db.collection("absences").document(request_id)
        ref.update({"status": status, "reviewedAt": self._fs.SERVER_TIMESTAMP})
        self._finish_permission_lock(ref.get().to_dict() or {}, request_id, status)

    def team_verifications(self, date):
        docs = self.db.collection("team_verifications").where("date", "==", date).stream()
        return {d.get("employeeUid"): d.to_dict() for d in docs if d.get("employeeUid")}

    def overtime_requests(self, limit=500):
        """Return both new Mandor requests and legacy overtime records.

        New requests may not have startAt yet, so do not order the Firestore
        query by that optional field (which would hide pending requests).
        """
        cap = max(1, min(int(limit), 1000))
        collection = self.db.collection("overtimes")
        # Ambil batch terbatas dari field waktu yang dipakai versi baru maupun legacy.
        # Ini menghindari stream seluruh koleksi yang makin membesar setiap bulan.
        docs_by_id = {}
        for field in ("createdAt", "startAt", "requestedAt"):
            try:
                batch = collection.order_by(field, direction=self._fs.Query.DESCENDING).limit(cap).stream(timeout=30)
                for doc in batch:
                    docs_by_id[doc.id] = doc
            except Exception:
                # Field legacy mungkin tidak memiliki index/data; batch lain tetap digunakan.
                continue
        rows = [(d.id, d.to_dict() or {}) for d in docs_by_id.values()]
        def sort_key(item):
            row = item[1]
            stamp = (_as_utc_datetime(row.get("createdAt")) or
                     _as_utc_datetime(row.get("startAt")) or
                     _as_utc_datetime(row.get("requestedAt")))
            return stamp.timestamp() if stamp else 0
        rows.sort(key=sort_key, reverse=True)
        return rows[:cap]

    def confirm_standalone_overtime(self, request_id):
        ref = self.db.collection("overtimes").document(str(request_id))
        snap = ref.get()
        if not snap.exists:
            raise ValueError("Data lembur tidak ditemukan.")
        row = snap.to_dict() or {}
        if row.get("approvalRoute") != "hr_standalone" or row.get("status") not in ("hr_pending", "completed_pending_hr"):
            raise ValueError("Konfirmasi HR hanya berlaku untuk karyawan tanpa Mandor yang belum diperiksa.")
        if row.get("status") != "completed_pending_hr":
            raise ValueError("HR dapat mengonfirmasi setelah karyawan menyelesaikan lembur dan absen pulang.")
        new_status = "completed_hr_confirmed"
        ref.update({"status": new_status, "hrReviewedAt": self._fs.SERVER_TIMESTAMP,
                    "hrReviewedBy": "desktop_hr"})
        return new_status

    # --- retensi foto ---
    def last_purge(self):
        return (self.db.collection("config").document("cleanup").get().to_dict() or {}).get("lastRun", "")

    def run_purge(self, today):
        n = self.supa.cleanup(today)
        self.db.collection("config").document("cleanup").set(
            {"lastRun": today.strftime("%Y-%m"), "deleted": n, "at": self._fs.SERVER_TIMESTAMP})
        return n


    # --- kalender hari libur Indonesia ---
    def holidays(self, year=None):
        query = self.db.collection("holidays")
        rows = []
        for snap in query.stream():
            row = snap.to_dict() or {}
            row["_id"] = snap.id
            date_value = str(row.get("date") or "")
            if year is None or date_value.startswith(f"{int(year):04d}-"):
                rows.append(row)
        return sorted(rows, key=lambda r: (str(r.get("date") or ""), str(r.get("type") or "")))

    def save_holiday(self, date_value, name, kind, source="SKB 3 Menteri"):
        date_value = str(date_value).strip()
        dt.date.fromisoformat(date_value)
        name = str(name).strip()
        if not name:
            raise ValueError("Nama hari libur wajib diisi.")
        if kind not in ("national", "joint_leave"):
            raise ValueError("Jenis tanggal tidak valid.")
        doc_id = f"{date_value}_{kind}"
        self.db.collection("holidays").document(doc_id).set({
            "date": date_value, "name": name, "type": kind,
            "year": int(date_value[:4]), "source": str(source or "Manual HR"),
            "updatedAt": self._fs.SERVER_TIMESTAMP,
        }, merge=True)
        return doc_id

    def delete_holiday(self, doc_id):
        self.db.collection("holidays").document(str(doc_id)).delete()

    def import_official_holidays_2027(self):
        # SKB 3 Menteri: 1205/2026, 3/2026, dan 2/2026.
        rows = [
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

    def photo(self, path):
        return self.supa.get(path)

    def delete_photos(self, paths):
        return self.supa.delete(paths)
