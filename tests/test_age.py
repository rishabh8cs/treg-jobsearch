import json
import unittest
from datetime import datetime, timezone

from src import boards, filters, hirebase, normalize, score, search
from src.db import Db

NOW = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)

def linkedin(sid, posted):
    return {"source_id": sid, "title": "Data Engineer", "company": "Co" + sid, "location": "Noida, India",
            "url": "u", "posted": posted}

class AgeTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)

    def status(self):
        return {r["source_id"]: (r["status"], r["reject_reason"]) for r in self.db.con.execute("select * from jobs")}

    def test_jobs_posted_more_than_three_days_ago_are_rejected_before_any_call(self):
        search.ingest(self.db, [linkedin("1", "2026-12-22"), linkedin("2", "2026-12-23")], "Data Engineer", 3)
        seen = []
        class Treg:
            def call(self, tool, params=None, body=None):
                seen.append(params["jobId"])
                return {"element": {"descriptionText": "Build things"}}
        score.fetch_details(self.db, Treg())
        self.assertEqual(seen, ["2"])
        self.assertEqual(self.status()["1"], ("rejected", "older than 3 days"))

    def test_a_job_without_a_date_ages_from_the_day_it_was_first_seen(self):
        search.ingest(self.db, [linkedin("1", ""), linkedin("2", "")], "Data Engineer", 3)
        self.db.con.execute("update jobs set first_seen='2026-12-20T00:00:00' where source_id='1'")
        score.drop_old(self.db)
        self.assertEqual(self.status()["1"][0], "rejected")
        self.assertEqual(self.status()["2"][0], "new")

    def test_fresher_and_intern_jobs_are_rejected_before_any_call(self):
        rows = [dict(linkedin(str(n), "2026-12-26"), title=t) for n, t in enumerate(
            ["Data Engineers (Fresher)", "Data Engineering Intern", "Graduate Engineer Trainee",
             "Senior Data Engineer, Internal Tools", "Associate Data Engineer"])]
        search.ingest(self.db, rows, "Data Engineer", 3)
        score.drop_old(self.db)
        status = self.status()
        self.assertEqual([status[str(n)][0] for n in range(5)], ["rejected"] * 3 + ["new"] * 2)
        self.assertEqual(status["0"][1], "entry level")

    def test_a_description_that_asks_for_a_fresher_is_rejected(self):
        search.ingest(self.db, [linkedin("1", "2026-12-26"), linkedin("2", "2026-12-26")], "Data Engineer", 3)
        put = "update jobs set status='pending', description=? where source_id=?"
        self.db.con.execute(put, ("Location: Pune\n\nExperience: Fresher\n", "1"))
        self.db.con.execute(put, ("Experience: 5 years. You will mentor freshers and graduates.", "2"))
        score.drop_old(self.db)
        self.assertEqual(self.status()["1"], ("rejected", "entry level"))
        self.assertEqual(self.status()["2"][0], "pending")
        self.db.con.execute(put, ("Experience: 0–2 years", "2"))
        score.drop_old(self.db)
        self.assertEqual(self.status()["2"], ("rejected", "entry level"))

    def test_old_waiting_jobs_are_not_scored(self):
        search.ingest(self.db, [linkedin("1", "2026-12-20")], "Data Engineer", 3)
        self.db.con.execute("update jobs set status='pending', description='d'")
        self.assertEqual(score.score_pending(self.db, None, "profile"), [])

    def test_every_source_keeps_the_posting_date(self):
        for row in ({"first_published": "2026-12-25T10:00:00-05:00"}, {"createdAt": 1798200000000},
                    {"publishedAt": "2026-12-25T10:00:00Z"}, {"releasedDate": "2026-12-25T10:00:00.000Z"},
                    {"published_on": "2026-12-25"}, {"date_posted": "2026-12-25"}):
            self.assertEqual(filters.posted(row), "2026-12-25", row)
        self.assertIsNone(filters.posted({"title": "x"}))
        self.assertEqual(hirebase.parse({"date_posted": "2026-12-25"})["posted"], "2026-12-25")
        boards.read(self.db, None, {"ats": "ashby", "board": "b", "name": "Acme"}, {"output": {"jobs": [
            {"id": "a", "title": "Data Engineer", "location": "Noida India", "descriptionPlain": "d",
             "publishedAt": "2026-12-25T00:00:00Z"}]}})
        self.assertEqual(self.db.con.execute("select posted_at from jobs").fetchone()[0], "2026-12-25")

    def test_linkedin_rows_carry_their_date(self):
        self.assertEqual(search.as_jobs([("1", "t", "c", "l", "u", "2026-12-25")])[0]["posted"], "2026-12-25")
