import json, unittest
from datetime import datetime, timezone
from src import profile, score, search
from src.db import Db
from src.treg import Treg, TregError

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

def treg(db, *responses):
    queue = list(responses)
    def transport(*args):
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    return Treg(db, "t", transport)

class ProfileTest(unittest.TestCase):
    def test_real_experience_is_kept(self):
        text = ("## Production experience\n### Acme\n- Data engineer 2019 - 2023\n- Built mobile analytics pipeline\n"
                "- Built a resume parser\n- Phone: 98765 43210\n- Current salary: 30 LPA\n- +91-9876543210")
        self.assertEqual(profile.load_text(text), "## Production experience\n### Acme\n- Data engineer 2019 - 2023\n"
                         "- Built mobile analytics pipeline\n- Built a resume parser")
        self.assertEqual(profile.withheld(text), 3)

class SpendTest(unittest.TestCase):
    def call(self, *responses):
        db = Db(":memory:", clock=lambda: NOW)
        try:
            treg(db, *responses).call("harvestapi.linkedin.job.get", params={"jobId": "1"})
        except TregError:
            pass
        return db.spent("treg")

    def test_replay_counts_the_original_charge(self):
        headers = {"x-treg-cost-micro": "0", "x-treg-original-cost-micro": "1000"}
        self.assertEqual(self.call(TimeoutError(), (200, headers, b"{}")), 1000)

    def test_idempotency_refusal_keeps_the_hold(self):
        for status in (409, 410):
            self.assertEqual(self.call(TimeoutError(), (status, {"x-treg-error": "1"}, b"{}")), 2000)

class DetailTest(unittest.TestCase):
    def test_unclean_answer_is_retried_then_given_up(self):
        db = Db(":memory:", clock=lambda: NOW)
        search.ingest(db, [{"source_id": "1", "title": "AI Engineer", "company": "Acme", "location": "India", "url": "u"}], "AI Engineer", 0)
        stub = type("T", (), {"call": lambda *a, **k: {"status": 500, "error": "upstream"}})()
        status = lambda: db.con.execute("select status from jobs").fetchone()[0]
        score.fetch_details(db, stub)
        self.assertEqual(status(), "new")
        score.fetch_details(db, stub); score.fetch_details(db, stub)
        self.assertEqual(status(), "rejected")
