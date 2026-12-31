import unittest
from datetime import datetime, timezone
from src import filters, score, search, expiry
from src.db import Db
from src.treg import TregError

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)

class FilterTest(unittest.TestCase):
    def test_india_only(self):
        for good in ("Gurugram, Haryana, India", "India", "Bengaluru", "Noida, Uttar Pradesh", "Greater Delhi Area"):
            self.assertTrue(filters.is_india(good), good)
        for bad in ("Indianapolis, Indiana, United States", "Delhi, NY", "London", ""):
            self.assertFalse(filters.is_india(bad), bad)

    def test_greater_area_names_are_in_india(self):
        for place in ("Greater Hyderabad Area", "Greater Bengaluru Area", "Greater Delhi Area"):
            self.assertTrue(filters.is_india(place), place)
        self.assertFalse(filters.is_india("Greater London Area"))

    def test_ncr(self):
        for loc in ("Gurgaon, India", "Noida", "New Delhi, Delhi, India", "Greater Delhi Area"):
            self.assertTrue(filters.is_ncr(loc), loc)
        self.assertFalse(filters.is_ncr("Pune, India"))

    def test_dedupe_key_ignores_spelling(self):
        a = filters.dedupe_key("Acme Pvt. Ltd.", "AI Engineer", "Gurgaon, Haryana, India")
        b = filters.dedupe_key("ACME", "AI  Engineer", "Gurugram")
        self.assertEqual(a, b)

    def test_service_firms(self):
        self.assertTrue(filters.service_reason("Tata Consultancy Services"))
        self.assertTrue(filters.service_reason("EY"))
        self.assertTrue(filters.service_reason("Bright Staffing Solutions"))
        self.assertTrue(filters.service_reason("Acme", industries=["IT Services and IT Consulting"]))
        self.assertTrue(filters.service_reason("Acme", description="Our client is a bank."))
        self.assertTrue(filters.service_reason("BairesDev")); self.assertTrue(filters.service_reason("TP"))
        for product in ("Eyecare Labs", "Razorpay", "Hclone"):
            self.assertIsNone(filters.service_reason(product), product)

class CadTest(unittest.TestCase):
    def test_cad_jobs_are_rejected_from_every_source(self):
        db = Db(":memory:", lambda: NOW)
        titles = ["Design Engineer – AI-Driven CAD Automation", "AI CAD Automation Engineer", "AutoCAD Developer",
                  "AI Engineer", "Data Engineer, Cadence Platform"]
        for n, title in enumerate(titles):
            search.ingest(db, [{"source_id": str(n), "title": title, "company": f"Co{n}", "location": "India",
                                "url": "u"}], "AI Engineer", 0)
        score.drop_old(db)
        rejected = [r["title"] for r in db.con.execute("select title from jobs where status='rejected' order by id")]
        self.assertEqual(rejected, titles[:3])

class Stub:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
    def call(self, tool, params=None, body=None):
        self.calls.append(tool)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

class SearchTest(unittest.TestCase):
    def test_order(self):
        self.assertEqual(search.ROLES, ["AI Engineer", "Applied AI Engineer", "AI Data Engineer", "Data Engineer"])
        self.assertIn("Gurugram", search.LOCATIONS[0])

    def test_primary_rows(self):
        t = Stub({"rows": [{"job_id": "1", "title": "AI Engineer", "company": "A", "location": "India", "url": "u"}]})
        self.assertEqual(search.find(t, "AI Engineer", "India")[0]["source_id"], "1")

    def test_falls_back_only_on_provider_failure(self):
        row = {"elements": [{"id": "2", "title": "T", "url": "u", "company": {"name": "C"}, "location": {"linkedinText": "India"}}]}
        t = Stub(TregError("x", 503), row)
        self.assertEqual(search.find(t, "AI Engineer", "India")[0]["company"], "C")
        with self.assertRaises(TregError):
            search.find(Stub(TregError("x", 401)), "AI Engineer", "India")

class ExpiryTest(unittest.TestCase):
    def test_only_explicit_closure(self):
        self.assertTrue(expiry.is_closed({"closedAt": "2026-12-01T00:00:00Z"}, NOW))
        self.assertTrue(expiry.is_closed({"jobState": "CLOSED"}, NOW))
        self.assertTrue(expiry.is_closed({"expireAt": "2026-12-01T00:00:00.000Z"}, NOW))
        self.assertFalse(expiry.is_closed({"jobState": "LISTED", "expireAt": "2027-01-01T00:00:00Z"}, NOW))
        self.assertFalse(expiry.is_closed({}, NOW))
