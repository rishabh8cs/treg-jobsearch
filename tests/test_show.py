import unittest
from datetime import datetime, timezone

from src import digest, search, show
from src.db import Db

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

class NumberTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)
        search.ingest(self.db, [{"source_id": "s", "title": "AI Engineer", "company": "Acme", "location": "India",
                                "url": "https://x.example/1"}], "AI Engineer", 0)
        self.db.con.execute("update jobs set status='scored', match_score=1, ai_score=1, scored_at=?,"
                            " description='Build agents'", (db_now := self.db.now(),))

    def test_digest_line_starts_with_the_job_number(self):
        self.assertIn("- #1 **AI Engineer**, Acme", digest.render(self.db, "2026-12-26", [], []))

    def test_show_gives_the_saved_job_for_a_number(self):
        text = show.job_text(self.db.con, 1)
        for part in ("AI Engineer", "Acme", "https://x.example/1", "Build agents"):
            self.assertIn(part, text)

    def test_show_says_when_there_is_no_such_job_or_no_description(self):
        self.assertIsNone(show.job_text(self.db.con, 99))
        self.db.con.execute("update jobs set description=null")
        self.assertIsNone(show.job_text(self.db.con, 1))
