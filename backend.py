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


def load_local():
    p = os.path.join(base_dir(), "hr_local.json")
    if not os.path.exists(p):
        raise SetupError(f"hr_local.json tidak ditemukan di:\n{base_dir()}\n\nSalin hr_local.example.json menjadi hr_local.json lalu isi.")
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    sa = cfg.get("service_account", "serviceAccount.json")
    if not os.path.isabs(sa):
        sa = os.path.join(base_dir(), sa)
    if not os.path.exists(sa):
        raise SetupError(f"File service account tidak ditemukan:\n{sa}")
    key = cfg.get("supabase_secret_key", "")
    if not key or key.startswith("ISI_"):
        raise SetupError("supabase_secret_key di hr_local.json belum diisi.")
    cfg["service_account"] = sa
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
        firebase_admin.initialize_app(credentials.Certificate(cfg["service_account"]),
                                      {"projectId": config.FIREBASE_PROJECT_ID})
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
    def _team_group(position, work_area):
        def norm(value):
            value = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
            return " ".join(value.split())
        pos, area = norm(position), norm(work_area)
        raw = f"{pos}\x1f{area}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest(), pos, area

    def save_employee_profile(self, uid, is_coordinator=False, **fields):
        """Save profile and atomically enforce one active coordinator per position/area."""
        ref, data = self._employee_ref_and_data(uid)
        if data.get("status") in ("pending", "invited", "face_ready") and fields.get("status", data.get("status")) != data.get("status"):
            raise ValueError("Status pendaftar hanya boleh diubah melalui tindakan alur rekrutmen.")
        status = fields.get("status", data.get("status"))
        position = fields.get("position", data.get("position", ""))
        work_area = fields.get("workArea", data.get("workArea", ""))
        group_key, norm_position, norm_area = self._team_group(position, work_area)
        if is_coordinator and status != "active":
            raise ValueError("Mandor/Koordinator harus berstatus aktif.")
        if is_coordinator and not norm_position:
            raise ValueError("Isi posisi/bagian sebelum menetapkan Mandor/Koordinator.")

        old_key = str(data.get("teamGroupKey") or self._team_group(data.get("position"), data.get("workArea"))[0])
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
                    other_key = str(od.get("teamGroupKey") or self._team_group(od.get("position"), od.get("workArea"))[0])
                    if other_key == group_key:
                        raise ValueError(f"Bagian/posisi ini sudah memiliki Mandor/Koordinator: {od.get('name') or other.id}. Cabut atau pindahkan jabatan tersebut terlebih dahulu.")

        fields.update({"teamGroupKey": group_key, "isCoordinator": bool(is_coordinator),
                       "teamGroupLabel": " / ".join(x for x in (str(position or '').strip(), str(work_area or '').strip()) if x),
                       "teamAssignmentUpdatedAt": self._fs.SERVER_TIMESTAMP,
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
                                   "workArea": str(work_area or '').strip(), "updatedAt": self._fs.SERVER_TIMESTAMP})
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

    def schedule_interview(self, uid, interview_at, interview_note):
        """Accept a pending applicant by scheduling an interview; date is a Timestamp."""
        from logic import validate_interview_schedule
        scheduled_at = validate_interview_schedule(interview_at, interview_note)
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
        q = self.db.collection("attendance").where("date", ">=", date_from).where("date", "<=", date_to)
        rows = [(d.id, d.to_dict()) for d in q.stream()]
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
        q = self.db.collection("overtimes").order_by("startAt", direction=self._fs.Query.DESCENDING).limit(limit)
        return [(d.id, d.to_dict()) for d in q.stream()]

    def update_overtime_status(self, request_id, status):
        if status not in ("approved", "rejected"):
            raise ValueError("Status lembur tidak valid.")
        self.db.collection("overtimes").document(request_id).update({
            "status": status, "reviewedAt": self._fs.SERVER_TIMESTAMP
        })

    # --- retensi foto ---
    def last_purge(self):
        return (self.db.collection("config").document("cleanup").get().to_dict() or {}).get("lastRun", "")

    def run_purge(self, today):
        n = self.supa.cleanup(today)
        self.db.collection("config").document("cleanup").set(
            {"lastRun": today.strftime("%Y-%m"), "deleted": n, "at": self._fs.SERVER_TIMESTAMP})
        return n

    def photo(self, path):
        return self.supa.get(path)

    def delete_photos(self, paths):
        return self.supa.delete(paths)
