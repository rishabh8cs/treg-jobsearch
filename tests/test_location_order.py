import unittest
from datetime import datetime, timezone

from src import analyze, digest, filters, score, search
from src.db import Db

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

class LocationFirstTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)
        for sid, title, place in (("1", "AI Engineer", "Pune, India"), ("2", "Data Engineer", "Noida, India"),
                                  ("3", "Data Engineer", "Gurgaon, Haryana, India"),
                                  ("4", "AI Engineer", "Gurugram, Haryana, India"),
                                  ("5", "Machine Learning Engineer", "Gurugram, India")):
            search.ingest(self.db, [{"source_id": sid, "title": title, "company": "Co" + sid, "location": place,
                                     "url": "u"}], "AI Engineer", 0)

    def test_tiers(self):
        self.assertEqual([filters.tier(p) for p in ("Gurgaon", "Gurugram, India", "Noida, India", "Pune, India")],
                         [0, 0, 1, 2])

    def test_digest_lists_gurugram_then_ncr_then_others_then_ml(self):
        self.db.con.execute("update jobs set status='scored', match_score=1, ai_score=1, scored_at=?", (self.db.now(),))
        text = digest.render(self.db, "2026-12-26", [], [])
        self.assertEqual([l.split("**")[1] for l in text.splitlines() if l.startswith("- #")],
                         ["AI Engineer", "Data Engineer", "Data Engineer", "AI Engineer", "Machine Learning Engineer"])
        self.assertEqual([l.split(", ")[1] for l in text.splitlines() if l.startswith("- #")],
                         ["Co4", "Co3", "Co2", "Co1", "Co5"])
        self.assertLess(text.index("## Gurugram"), text.index("## Delhi NCR"))
        self.assertLess(text.index("## Delhi NCR"), text.index("## Other locations"))

    def test_descriptions_and_scores_go_to_gurugram_first(self):
        seen = []
        class Treg:
            def call(self, tool, params=None, body=None):
                seen.append(params["jobId"])
                return {"element": {"descriptionText": "Build things"}}
        score.fetch_details(self.db, Treg())
        self.assertEqual(seen, ["4", "5", "3", "2", "1"])
        order = []
        real, score.ask = score.ask, lambda cf, profile, job, holdback=0: (order.append(job["source_id"]) or (1.0, 1.0))
        try:
            score.score_pending(self.db, None, "profile")
        finally:
            score.ask = real
        self.assertEqual(order, ["4", "5", "3", "2", "1"])

    def test_analysis_picks_gurugram_first_within_a_role(self):
        self.db.con.execute("update jobs set status='scored', match_score=case source_id when '1' then 4 else 1 end,"
                            " ai_score=1, scored_at=?", (self.db.now(),))
        ai = [j["source_id"] for j in analyze.top_jobs(self.db) if j["role"] == "AI Engineer"]
        self.assertLess(ai.index("4"), ai.index("1"))
