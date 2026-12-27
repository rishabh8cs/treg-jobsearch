import unittest
from datetime import datetime, timezone

from src import digest, search
from src.db import Db

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

class MlLastTest(unittest.TestCase):
    def test_ml_jobs_are_listed_after_all_others_and_data_ml_stays_in_place(self):
        db = Db(":memory:", lambda: NOW)
        titles = ["AI/ML Engineer", "Machine Learning Engineer", "MLOps Engineer", "AI Engineer", "Data Engineer",
                  "Data / ML Engineer"]
        for n, title in enumerate(titles):
            search.ingest(db, [{"source_id": str(n), "title": title, "company": f"Co{n}", "location": "India",
                                "url": "u"}], "AI Engineer", 0)
        db.con.execute("update jobs set status='scored', match_score=1, ai_score=1, scored_at=?", (db.now(),))
        text = digest.render(db, "2026-12-26", [], [])
        order = [line.split("**")[1] for line in text.splitlines() if line.startswith("- **")]
        self.assertEqual(set(order[-3:]), {"AI/ML Engineer", "Machine Learning Engineer", "MLOps Engineer"})
        self.assertEqual(len(order), 6)
        self.assertGreater(text.index("## ML roles"), text.index("Data / ML Engineer"))
