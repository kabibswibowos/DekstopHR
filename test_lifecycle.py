import datetime as dt
from types import SimpleNamespace

import pytest

from backend import Backend
from logic import (
    FACE_ENROLLMENT_HOURS,
    REJECTION_RETENTION_DAYS,
    WIB,
    validate_interview_schedule,
    validate_work_assignment,
    whatsapp_invite_url,
)


class FakeSnapshot:
    def __init__(self, ref, data):
        self.reference = ref
        self.id = ref.doc_id
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


class FakeDocument:
    def __init__(self, collection, doc_id):
        self.collection = collection
        self.doc_id = doc_id

    def get(self):
        data = self.collection.records.get(self.doc_id)
        return FakeSnapshot(self, data)

    def update(self, fields):
        if self.doc_id not in self.collection.records:
            raise KeyError(self.doc_id)
        record = self.collection.records[self.doc_id]
        for key, value in fields.items():
            if value is self.collection.db.delete_field:
                record.pop(key, None)
            else:
                record[key] = value

    def set(self, data):
        self.collection.records[self.doc_id] = dict(data)

    def delete(self):
        self.collection.records.pop(self.doc_id, None)


class FakeCollection:
    def __init__(self, db, name):
        self.db = db
        self.name = name
        self.records = db.data.setdefault(name, {})

    def document(self, doc_id):
        return FakeDocument(self, doc_id)

    def stream(self):
        return [FakeSnapshot(FakeDocument(self, doc_id), data) for doc_id, data in list(self.records.items())]


class FakeBatch:
    def __init__(self, db):
        self.db = db
        self.ops = []

    def set(self, ref, value):
        self.ops.append(("set", ref, value))

    def delete(self, ref):
        self.ops.append(("delete", ref, None))

    def commit(self):
        for op, ref, value in self.ops:
            if op == "set":
                ref.set(value)
            else:
                ref.delete()


class FakeDb:
    def __init__(self):
        self.data = {}
        self.delete_field = object()

    def collection(self, name):
        return FakeCollection(self, name)

    def batch(self):
        return FakeBatch(self)


def backend_with(records=None):
    be = Backend.__new__(Backend)
    be.db = FakeDb()
    be.db.data["employees"] = records or {}
    be._fs = SimpleNamespace(DELETE_FIELD=be.db.delete_field)
    be.deleted_paths = []
    be.delete_photos = lambda paths: be.deleted_paths.extend(paths) or len(paths)
    return be


def test_schedule_interview_accepts_only_pending_and_stores_wib_timestamp():
    now = dt.datetime(2026, 12, 18, 1, 0, tzinfo=dt.timezone.utc)
    scheduled = dt.datetime(2026, 12, 20, 10, 30, tzinfo=WIB)
    be = backend_with({"u1": {"status": "pending", "name": "Applicant"}})
    returned = be.schedule_interview("u1", scheduled, "Kantor HR / bawa CV", now=now)
    record = be.db.data["employees"]["u1"]
    assert returned == scheduled.astimezone(dt.timezone.utc)
    assert record["status"] == "invited"
    assert record["interviewAt"] == returned
    assert record["interviewNote"] == "Kantor HR / bawa CV"

    with pytest.raises(ValueError, match="pending"):
        be.schedule_interview("u1", scheduled, "Kantor HR", now=now)


def test_interview_validation_requires_future_time_and_note():
    now = dt.datetime(2026, 12, 18, 0, 0, tzinfo=dt.timezone.utc)
    with pytest.raises(ValueError, match="masa depan"):
        validate_interview_schedule(now, "Kantor", now=now)
    with pytest.raises(ValueError, match="lokasi"):
        validate_interview_schedule(now + dt.timedelta(days=1), "  ", now=now)
    assert validate_interview_schedule(now + dt.timedelta(days=1), "Kantor", now=now).tzinfo == dt.timezone.utc


def test_rejection_deletes_storage_and_all_registration_data():
    instant = dt.datetime(2026, 12, 18, 1, 2, tzinfo=dt.timezone.utc)
    be = backend_with({"app-1": {"status": "pending", "name": "Sensitive", "ktpPhoto": "ktp/a.jpg", "masterPhoto": "master/a.png"}})
    result = be.reject_applicant("app-1", now=instant)

    assert be.deleted_paths == ["ktp/a.jpg", "master/a.png", "master/app-1.jpg"]
    assert "app-1" not in be.db.data["employees"]
    assert result == {"status": "rejected", "deleted": True}
    assert "app-1" not in be.db.data.get("registration_rejections", {})


def test_rejection_is_pending_only_and_storage_error_prevents_firestore_delete():
    be = backend_with({"invite": {"status": "invited"}})
    with pytest.raises(ValueError, match="pending"):
        be.reject_applicant("invite")
    assert "invite" in be.db.data["employees"]

    be = backend_with({"pending": {"status": "pending", "ktpPhoto": "ktp/p.jpg"}})
    def fail_delete(_paths):
        raise RuntimeError("storage offline")
    be.delete_photos = fail_delete
    with pytest.raises(RuntimeError, match="belum ditolak"):
        be.reject_applicant("pending")
    assert "pending" in be.db.data["employees"]
    assert "pending" not in be.db.data.get("registration_rejections", {})


def test_cleanup_legacy_tombstones_deletes_expired_but_not_younger_tombstones():
    now = dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc)
    be = backend_with()
    tombs = be.db.collection("registration_rejections")
    tombs.records.update({
        "expired": {"status": "rejected", "expiresAt": now - dt.timedelta(microseconds=1)},
        "exact": {"status": "rejected", "expiresAt": now},
        "young": {"status": "rejected", "expiresAt": now + dt.timedelta(seconds=1)},
    })
    assert be.cleanup_rejections(now=now) == 2
    assert set(tombs.records) == {"young"}


def test_face_enrollment_gate_is_two_hours_and_invited_only_without_existing_face():
    now = dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc)
    be = backend_with({"invite": {"status": "invited", "interviewResponse": "attending", "interviewAt": now}, "pending": {"status": "pending"}})
    until = be.open_face_enrollment("invite", now=now)
    assert until == now + dt.timedelta(hours=FACE_ENROLLMENT_HOURS)
    assert be.db.data["employees"]["invite"]["faceEnrollmentUntil"] == until
    with pytest.raises(ValueError, match="mengonfirmasi"):
        be.open_face_enrollment("pending", now=now)
    be.db.data["employees"]["invite"]["interviewResponse"] = "cannot_attend"
    with pytest.raises(ValueError, match="mengonfirmasi"):
        be.open_face_enrollment("invite", now=now)
    be.db.data["employees"]["invite"]["interviewResponse"] = "attending"
    be.db.data["employees"]["invite"]["interviewAt"] = now + dt.timedelta(minutes=5)
    with pytest.raises(ValueError, match="jadwal interview"):
        be.open_face_enrollment("invite", now=now)
    be.db.data["employees"]["invite"]["interviewAt"] = now
    be.db.data["employees"]["invite"]["faceEmbedding"] = [0.1, 0.2]
    with pytest.raises(ValueError, match="sudah memiliki"):
        be.open_face_enrollment("invite", now=now)


def test_activate_requires_face_ready_and_assignment_then_clears_gate():
    be = backend_with({
        "pending": {"status": "pending"},
        "ready": {"status": "face_ready", "faceEnrollmentUntil": dt.datetime.now(dt.timezone.utc)},
    })
    with pytest.raises(ValueError, match="face_ready"):
        be.activate_applicant("pending", "Operator", "Packing", "08:00", "16:00")
    with pytest.raises(ValueError, match="Jabatan"):
        validate_work_assignment("", "Packing", "08:00", "16:00")
    with pytest.raises(ValueError, match="HH:MM"):
        validate_work_assignment("Operator", "Packing", "8am", "16:00")
    assert validate_work_assignment("Operator", "", "08:00", "16:00")["workArea"] == ""

    be.activate_applicant("ready", "Operator", "Packing", "08:00", "16:00")
    record = be.db.data["employees"]["ready"]
    assert record["status"] == "active"
    assert record["position"] == "Operator"
    assert record["workArea"] == "Packing"
    assert record["workStart"] == "08:00" and record["workEnd"] == "16:00"
    assert "faceEnrollmentUntil" not in record


def test_generic_employee_update_cannot_skip_applicant_flow():
    be = backend_with({"pending": {"status": "pending"}, "old": {"status": "active"}})
    with pytest.raises(ValueError, match="alur rekrutmen"):
        be.update_employee("pending", status="active")
    be.update_employee("old", status="inactive")
    assert be.db.data["employees"]["old"]["status"] == "inactive"


def test_whatsapp_link_normalizes_indonesian_phone_and_prefills_invite():
    when = dt.datetime(2026, 12, 20, 10, 30, tzinfo=WIB)
    url = whatsapp_invite_url("0812-3456-7890", when, "Kantor HR lantai 2")
    assert url.startswith("https://wa.me/6281234567890?text=")
    assert "%3A" in url and "%20" in url
    assert "6281234567890" in url
