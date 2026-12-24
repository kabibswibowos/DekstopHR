"""RD-13: Uji mesin cuti baru v1.4.29, paritas Function<->Desktop, dan
perbaikan terkait (holidays JSON, meta passthrough backend).

Jalankan dari folder Desktop/:
    python -m pytest tests/ -v
"""
import datetime as dt
import json
import os
import sys
import unittest
from unittest.mock import patch

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)  # Desktop/
sys.path.insert(0, os.path.join(BASE, "..", "Appwrite_Function_API", "src"))  # Function/

import leave_engine  # salinan Desktop
import logic
import backend_appwrite


def _load_function_engine():
    """Muat salinan leave_engine dari folder Function API sebagai modul terpisah."""
    import importlib.util
    path = os.path.join(BASE, "..", "Appwrite_Function_API", "src", "leave_engine.py")
    spec = importlib.util.spec_from_file_location("function_leave_engine", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["function_leave_engine"] = mod
    spec.loader.exec_module(mod)
    return mod


function_leave_engine = _load_function_engine()

LIBUR = {"2027-01-01", "2027-12-25", "2027-03-10"}
D = dt.date


class LeaveEngineRuleTests(unittest.TestCase):
    def test_monday_is_always_adjacent_to_sunday(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 4), D(2027, 1, 4), None, LIBUR)  # Senin
        self.assertEqual(r["deductionDays"], 3)
        self.assertTrue(r["adjacentToRed"])

    def test_tuesday_single_day_costs_one(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 5), None, LIBUR)  # Selasa
        self.assertEqual(r["deductionDays"], 1)
        self.assertFalse(r["adjacentToRed"])

    def test_friday_before_holiday_costs_three(self):
        r = leave_engine.hitung_cuti(D(2027, 12, 24), D(2027, 12, 24), None, LIBUR)  # H+1 = Natal
        self.assertEqual(r["deductionDays"], 3)

    def test_range_containing_sunday_costs_three(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 6), D(2027, 1, 11), None, LIBUR)  # Rab-Min mengandung Minggu
        self.assertEqual(r["deductionDays"], 3)

    def test_multi_day_tuesday_to_friday_counts_workdays(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 8), None, LIBUR)  # Sel-Jum
        self.assertEqual(r["deductionDays"], 4)

    def test_marriage_within_tolerance_is_free(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 7), "menikah", LIBUR)
        self.assertEqual(r["deductionDays"], 0)
        self.assertEqual(r["toleranceUsed"], 3)
        self.assertEqual(r["mode"], "toleransi")

    def test_marriage_excess_deducts_balance_directly(self):
        # Keputusan manajemen: kelebihan menikah LANGSUNG memotong saldo
        # (kasus tidak berdekatan tanggal merah/Minggu).
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 8), "menikah", LIBUR)  # Sel-Jum, kelebihan 1
        self.assertEqual(r["mode"], "otomatis")
        self.assertEqual(r["deductionDays"], 1)
        self.assertEqual(r["toleranceUsed"], 3)

    def test_marriage_excess_adjacent_hr_decides_one_or_three(self):
        # Kelebihan yang BERDEKATAN tanggal merah/Minggu tidak otomatis:
        # HR menentukan dipotong 1 atau 3 hari.
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 9), "menikah", LIBUR)  # berakhir Sabtu, H+1 Minggu
        self.assertEqual(r["mode"], "hr_putusan")
        self.assertEqual(r["deductionDays"], 0)
        self.assertEqual(r["pendingDays"], 2)
        self.assertIn(r["suggestionDays"], (1, 3))

    def test_family_bereavement_tolerance_two(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 6), "keluarga_meninggal", LIBUR)
        self.assertEqual(r["deductionDays"], 0)
        r2 = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 8), "keluarga_meninggal", LIBUR)
        # Kelebihan duka (tidak berdekatan) menunggu kebijakan HR.
        self.assertEqual(r2["mode"], "menunggu_kebijakan")
        self.assertEqual(r2["pendingDays"], 2)
        self.assertEqual(r2["deductionDays"], 0)

    def test_bereavement_excess_adjacent_hr_decides(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 9), "keluarga_meninggal", LIBUR)  # menempel Minggu
        self.assertEqual(r["mode"], "hr_putusan")
        self.assertEqual(r["pendingDays"], 3)
        self.assertEqual(r["suggestionDays"], 3)

    def test_hospitalization_and_disaster_unlimited(self):
        for sub in ("opname_rs", "bencana_alam"):
            r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 25), sub, LIBUR)
            self.assertEqual(r["deductionDays"], 0)
            self.assertEqual(r["pendingDays"], 0)
            self.assertEqual(r["mode"], "toleransi_tanpa_batas")

    def test_other_category_awaits_hr_policy(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 7), "lainnya", LIBUR)
        self.assertEqual(r["mode"], "menunggu_kebijakan")
        self.assertEqual(r["pendingDays"], 3)
        self.assertEqual(r["deductionDays"], 0)

    def test_legacy_cut_annual_key_back_compatible(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 6), "cuti_tahunan", LIBUR)
        self.assertEqual(r["leaveKind"], "annual")

    def test_summary_text_for_employee(self):
        r = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 9), "menikah", LIBUR)  # hr_putusan
        self.assertIn("ditentukan HR", leave_engine.ringkas_untuk_karyawan(r))
        r2 = leave_engine.hitung_cuti(D(2027, 1, 5), D(2027, 1, 8), "keluarga_meninggal", LIBUR)  # menunggu kebijakan
        self.assertIn("kebijakan HR", leave_engine.ringkas_untuk_karyawan(r2))


class LeaveEngineParityTests(unittest.TestCase):
    """TS-04: salinan Desktop dan Function HARUS menghasilkan keluaran identik."""

    MATRIX = [
        (D(2027, 1, 4), D(2027, 1, 4), None),
        (D(2027, 1, 5), D(2027, 1, 5), None),
        (D(2027, 1, 5), D(2027, 1, 8), None),
        (D(2027, 1, 6), D(2027, 1, 11), None),
        (D(2027, 12, 24), D(2027, 12, 24), None),
        (D(2027, 1, 5), D(2027, 1, 7), "menikah"),
        (D(2027, 1, 5), D(2027, 1, 9), "menikah"),
        (D(2027, 1, 5), D(2027, 1, 6), "keluarga_meninggal"),
        (D(2027, 1, 5), D(2027, 1, 8), "keluarga_meninggal"),
        (D(2027, 1, 5), D(2027, 1, 25), "opname_rs"),
        (D(2027, 1, 5), D(2027, 1, 25), "bencana_alam"),
        (D(2027, 1, 5), D(2027, 1, 7), "lainnya"),
        (D(2027, 1, 5), D(2027, 1, 6), "cuti_tahunan"),
    ]

    def test_parity_on_matrix(self):
        for start, end, sub in self.MATRIX:
            a = leave_engine.hitung_cuti(start, end, sub, LIBUR)
            b = function_leave_engine.hitung_cuti(start, end, sub, LIBUR)
            self.assertEqual(a, b, f"Paritas pecah untuk {start}..{end} sub={sub}")

    def test_parity_normalize_sub(self):
        for raw in ("menikah", "Nikah", "Keluarga Meninggal", "opname", "bencana alam",
                    "lainnya", "cuti tahunan", "cuti_tahunan", "", None):
            self.assertEqual(leave_engine.normalize_sub(raw), function_leave_engine.normalize_sub(raw))


class LogicMirrorTests(unittest.TestCase):
    def test_desktop_wrapper_matches_engine_annual(self):
        req = {"category": "Ambil Cuti", "startDate": "2027-01-05", "endDate": "2027-01-05"}
        ded, notes = logic.leave_deduction_for_request(req, holidays=LIBUR)
        self.assertEqual(ded, 1)
        self.assertTrue(notes)

    def test_desktop_wrapper_special_marriage(self):
        req = {"category": "Ambil Cuti", "subReason": "menikah", "startDate": "2027-01-05", "endDate": "2027-01-07"}
        ded, notes = logic.leave_deduction_for_request(req, holidays=LIBUR)
        self.assertEqual(ded, 0)

    def test_non_leave_category_free(self):
        ded, notes = logic.leave_deduction_for_request({"category": "Izin Keluar Sementara"}, holidays=LIBUR)
        self.assertEqual((ded, notes), (0, []))


class HolidayDataTests(unittest.TestCase):
    def test_holidays_2027_json_valid_and_complete(self):
        path = os.path.join(BASE, "data", "holidays_2027.json")
        data = json.load(open(path, encoding="utf-8"))
        rows = data["rows"]
        self.assertGreaterEqual(len(rows), 27)
        for row in rows:
            dt.date.fromisoformat(row["tanggal"])  # format valid
            self.assertIn(row["jenis"], ("national", "joint_leave"))
            self.assertTrue(row["name"].strip())


class BackendAbsenceMetaTests(unittest.TestCase):
    def test_absence_requests_passes_leave_meta(self):
        be = backend_appwrite.AppwriteBackend.__new__(backend_appwrite.AppwriteBackend)
        be._rows = lambda *a, **k: [{
            "$id": "a" + "0" * 31, "$createdAt": "2026-01-01T00:00:00Z", "actor": "u1",
            "meta": json.dumps({"category": "Ambil Cuti", "subReason": "menikah",
                                "otherReason": "", "startDate": "2027-01-05",
                                "endDate": "2027-01-07",
                                "leave": {"mode": "toleransi", "deductionDays": 0}}),
        }]
        rows = be.absence_requests()
        rid, data = rows[0]
        self.assertEqual(data["subReason"], "menikah")
        self.assertEqual(data["leave"]["mode"], "toleransi")


if __name__ == "__main__":
    unittest.main()
