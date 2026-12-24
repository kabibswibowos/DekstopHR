import datetime as dt
import json
import unittest
from unittest.mock import patch

import logic
import backend_appwrite
from backend_appwrite import AppwriteBackend


class FakeReviews:
    def __init__(self, be, kind):
        self.kind = kind
        self.values = {}

    def load(self, ids):
        if self.kind == "attendance_correction_reviews":
            self.values = {rid: {"status": "approved", "correctedTime": "07:59"} for rid in ids}
        return self

    def get(self, rid, default=None):
        return self.values.get(rid, default)


class AttendanceBugfixTests(unittest.TestCase):
    def test_late_minutes_accepts_corrected_iso_text(self):
        self.assertEqual(logic.late_minutes("2026-12-24T08:20:00+07:00"), 20)

    def test_flags_detect_zero_face_score_spoof_and_client_clock(self):
        office = {"faceThreshold": 0.65, "spoofThreshold": 1.0, "radiusM": 100}
        entry = {
            "ts": "2026-12-24T08:00:00+07:00",
            "clientTime": 0,
            "faceScore": 0,
            "spoofScore": 1.5,
            "distanceM": 10,
        }
        flags = logic.entry_flags(entry, office)
        self.assertIn("kecocokan wajah rendah", flags)
        self.assertIn("dicurigai spoof", flags)
        self.assertIn("jam HP tidak sinkron", flags)

    def test_attendance_carries_security_and_location_metadata_and_parses_correction(self):
        be = AppwriteBackend.__new__(AppwriteBackend)
        be.office = lambda: {"lat": -7.05, "lng": 110.63, "radiusM": 100}
        be._rows = lambda *args, **kwargs: [{"$id": "corr-1", "targetUid": "u1", "meta": json.dumps({"date": "2026-12-24", "type": "masuk"})}]
        be._absensi = lambda *_: [{
            "uid": "u1", "name": "Test", "tanggal": "2026-12-24", "jenis": "masuk",
            "waktu": "2026-12-24T01:10:00+00:00", "foto": "photo-1", "lat": -7.05, "lng": 110.63,
            "accuracy": 8, "distanceM": 12, "faceScore": 0.7, "spoofScore": 0.2,
            "clientTime": 1798074600000, "deviceId": "device-1", "startSimilarity": 0.8,
            "scheduleStart": "08:00", "scheduleLabel": "normal",
        }]
        with patch.object(backend_appwrite, "_Reviews", FakeReviews):
            rows = be.attendance("2026-12-24", "2026-12-24")
        checkin = rows[0][1]["checkIn"]
        self.assertIsInstance(checkin["ts"], dt.datetime)
        self.assertEqual(checkin["ts"].strftime("%H:%M"), "07:59")
        self.assertEqual(checkin["faceScore"], 0.7)
        self.assertEqual(checkin["spoofScore"], 0.2)
        self.assertEqual(checkin["lat"], -7.05)
        self.assertEqual(checkin["lng"], 110.63)
        self.assertEqual(checkin["clientTime"], 1798074600000)

    def test_absence_requests_returns_all_rows_newest_first(self):
        be = AppwriteBackend.__new__(AppwriteBackend)
        be._rows = lambda *args, **kwargs: [
            {"$id": "old", "$createdAt": "2026-01-01T00:00:00Z", "actor": "u", "toValue": "{}"},
            {"$id": "new", "$createdAt": "2026-03-01T00:00:00Z", "actor": "u", "toValue": "{}"},
        ]
        with patch.object(backend_appwrite, "_Reviews", FakeReviews):
            rows = be.absence_requests(1)  # arg lama tetap diterima, tetapi tidak membatasi hasil
        self.assertEqual([rid for rid, _ in rows], ["new", "old"])

    def test_overtime_requests_returns_all_rows_newest_first(self):
        be = AppwriteBackend.__new__(AppwriteBackend)
        be._rows = lambda *args, **kwargs: [
            {"$id": "old", "$createdAt": "2026-01-01T00:00:00Z", "tanggal": "2026-01-01"},
            {"$id": "new", "$createdAt": "2026-03-01T00:00:00Z", "tanggal": "2026-03-01"},
        ]
        rows = be.overtime_requests(1)  # arg lama tetap diterima, tetapi tidak membatasi hasil
        self.assertEqual([rid for rid, _ in rows], ["new", "old"])


if __name__ == "__main__":
    unittest.main()
