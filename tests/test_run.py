import contextlib, io, json, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
from src import digest, run_daily
from src.db import Db

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

def treg_transport(seen, status=200):
    def transport(method, url, headers, body, timeout):
        seen.append(url)
        if status != 200:
            return status, {"x-treg-error": "1"}, b'{"detail":"invalid token"}'
        if "count" in url:
            answer = {"rows": 7, "cost": 7.0}
        elif "search" in url:
            answer = {"rows": [{"job_id": "11", "title": "AI Engineer", "company": "Acme <b>[x](y)", "location": "Gurugram, India",
                                "url": "https://www.linkedin.com/jobs/view/11"}]}
        else:
            answer = {"element": {"jobState": "LISTED", "descriptionText": "Build", "location": {"countryCode": "IN"}}}
        return 200, {"x-treg-cost-micro": "450"}, json.dumps(answer).encode()
    return transport

def cf_transport(method, url, headers, body, timeout):
    if url.endswith("clef"):
        result = {"answers": {"match": {"score": 3}, "ai_transition": {"score": 2}}, "usage": {"input_tokens": 100}}
    else:
        result = {"response": {"missing_skills": ["Kafka"], "transferable_skills": [], "fit": "ok",
                               "interview_gaps": []}, "usage": {"neurons": 100}}
    return 200, {}, json.dumps({"success": True, "result": result}).encode()

class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "profile.md").write_text("## Skills\n- Python\n")
        self.seen, self.notes = [], []

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, argv=(), status=200):
        with contextlib.redirect_stdout(io.StringIO()):
            return run_daily.main(list(argv), root=self.root, clock=lambda: NOW,
                                  treg_transport=treg_transport(self.seen, status), cf_transport=cf_transport,
                                  secrets=lambda: ("t", "c", "a"), notify=self.notes.append)

    def test_full_run_writes_digest_and_notifies(self):
        self.assertEqual(self.run_it(), 0)
        text = (self.root / "data" / "digest-2026-12-26_1530.md").read_text()
        self.assertIn("match 3.0/4, AI transition 2.0/4", text)
        self.assertIn("Kafka", text)
        self.assertNotIn("<b>", text)
        self.assertNotIn("](y)", text)
        self.assertEqual(len(self.notes), 1)
        self.assertNotIn("Acme", self.notes[0])

    def test_dry_run_is_free_and_writes_nothing(self):
        self.assertEqual(self.run_it(["--dry-run"]), 0)
        self.assertTrue(all(url.endswith(":free") for url in self.seen))
        self.assertEqual(len(self.seen), 21)
        self.assertTrue(all("hirebase.jobs.search.count" in url for url in self.seen))
        self.assertFalse((self.root / "data").exists())
        self.assertEqual(self.notes, [])

    def test_bad_treg_token_is_reported(self):
        self.assertEqual(self.run_it(status=401), 1)
        self.assertIn("Treg", (self.root / "data" / "digest-2026-12-26_1530.md").read_text())
        self.assertEqual(len(self.seen), 1)
