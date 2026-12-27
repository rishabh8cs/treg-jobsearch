from pathlib import Path
import json, os, tempfile, unittest
from datetime import datetime, timezone
from unittest import mock
from src.db import Db
from src import analyze, config, profile, score, search
from src.cloudflare import Cloudflare, CfError, CLEF, LLAMA

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

def clef_ok(match=3.0, ai=2.0, neurons=None):
    return (200, {}, json.dumps({"success": True, "result": {
        "answers": {"match": {"score": match}, "ai_transition": {"score": ai}},
        "usage": {"input_tokens": 1000, "output_tokens": 0}}}).encode())

def llama_ok(response):
    return (200, {}, json.dumps({"success": True, "result": {
        "response": response, "usage": {"neurons": 200}}}).encode())

GOOD = {"missing_skills": ["Kafka"], "fit": "Partly.", "interview_gaps": ["LLM evals"],
        "transferable_skills": [{"skill": "Pipelines", "profile_quote": "batch pipelines on AWS"},
                                {"skill": "Agents", "profile_quote": "built production agents"}]}
PROFILE = "## Production experience\n- 4 years building batch pipelines on AWS"

class Base(unittest.TestCase):
    def setUp(self):
        self.db, self.sent = Db(":memory:", clock=lambda: NOW), []

    def cf(self, *responses):
        queue = list(responses)
        def transport(method, url, headers, body, timeout):
            self.sent.append((url, headers, json.loads(body)))
            r = queue.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        return Cloudflare(self.db, "tok", "acct", transport)

    def job(self, sid="1", role="AI Engineer", company="Acme", status="pending"):
        search.ingest(self.db, [{"source_id": sid, "title": role + " " + sid, "company": company,
                                 "location": "Gurugram, India", "url": "https://www.linkedin.com/jobs/view/" + sid}], role, 0)
        self.db.con.execute("update jobs set status=?, description='Build things' where source_id=? and status='new'", (status, sid))

    def rows(self):
        return self.db.con.execute("select * from jobs order by id").fetchall()

class IngestTest(Base):
    def test_rejects_are_kept_with_reason_and_duplicates_skipped(self):
        found = [{"source_id": "1", "title": "AI Engineer", "company": "Infosys", "location": "India", "url": "u"},
                 {"source_id": "2", "title": "AI Engineer", "company": "Acme", "location": "London", "url": "u"},
                 {"source_id": "3", "title": "AI Engineer", "company": "Acme Inc", "location": "London", "url": "u"}]
        search.ingest(self.db, found, "AI Engineer", 0)
        self.assertEqual([r["status"] for r in self.rows()], ["rejected", "rejected"])
        self.assertIn("service", self.rows()[0]["reject_reason"])
        self.assertEqual(self.rows()[1]["reject_reason"], "not in India")

    def test_role_comes_from_the_title_and_falls_back_to_the_query(self):
        found = [{"source_id": "1", "title": "Data Engineer", "company": "Acme", "location": "India", "url": "u"},
                 {"source_id": "2", "title": "Member of Technical Staff", "company": "Acme", "location": "India",
                  "url": "u"}]
        search.ingest(self.db, found, "AI Engineer", 0)
        self.assertEqual([(r["role"], r["role_rank"]) for r in self.rows()], [("Data Engineer", 3), ("AI Engineer", 0)])

class OrderTest(Base):
    def test_ai_roles_are_scored_and_fetched_before_ncr_or_older_data_jobs(self):
        for sid, title, place in (("1", "Data Engineer", "Gurugram, India"), ("2", "AI Engineer", "Pune, India")):
            search.ingest(self.db, [{"source_id": sid, "title": title, "company": "Co" + sid, "location": place,
                                     "url": "u"}], "AI Engineer", 0)
        seen = []
        class Treg:
            def call(self, tool, params=None, body=None):
                seen.append(params["jobId"])
                return {"element": {"descriptionText": "Build things"}}
        score.fetch_details(self.db, Treg())
        self.assertEqual(seen, ["2", "1"])
        self.db.con.execute("update jobs set first_seen='2000-01-01' where source_id='1'")
        self.assertEqual(score.score_pending(self.db, self.cf(clef_ok(), clef_ok()), "profile"), [2, 1])

class CloudflareTest(Base):
    def test_neurons_from_tokens(self):
        self.cf(clef_ok()).run(CLEF, {"state": "x"})
        self.assertAlmostEqual(self.db.spent("neurons"), 21.818)

    def test_bad_token_costs_nothing_and_timeout_counts(self):
        with self.assertRaises(CfError):
            self.cf((401, {}, b'{"success":false}')).run(CLEF, {"state": "x"})
        self.assertEqual(self.db.spent("neurons"), 0)
        with self.assertRaises(CfError):
            self.cf(TimeoutError()).run(CLEF, {"state": "x"})
        self.assertGreater(self.db.spent("neurons"), 0)

    def test_only_two_models(self):
        with self.assertRaises(CfError):
            self.cf().run("typesafe/jev", {"state": "x"})

class SecretTest(unittest.TestCase):
    def test_env_first_then_keychain_then_config(self):
        with mock.patch.dict(os.environ, {"CLOUDFLARE_AUTH_TOKEN": "env", "CLOUDFLARE_ACCOUNT_ID": ""}):
            self.assertEqual(config.cloudflare_token(lambda s: "chain"), "env")
        with mock.patch.dict(os.environ, {"CLOUDFLARE_AUTH_TOKEN": "", "CLOUDFLARE_ACCOUNT_ID": ""}):
            self.assertEqual(config.cloudflare_token(lambda s: s), "cloudflare-ai-token")
            with tempfile.TemporaryDirectory() as folder:
                Path(folder, "config.yaml").write_text("cloudflare_account_id: abc\n")
                self.assertEqual(config.account_id(folder), "abc")

class ProfileTest(unittest.TestCase):
    def test_only_allowed_sections_and_no_private_lines(self):
        text = ("# Me\nPhone +91 98765 43210\n## Skills\n- Python\n<!-- - Secret -->\n- call 9876543210\n- CTC 30 LPA\n"
                "- a@b.com\n## Resume\nfull resume\n## Learning\n- LLM course")
        self.assertEqual(profile.load_text(text), "## Skills\n- Python\n## Learning\n- LLM course")

    def test_empty_profile_is_refused(self):
        with self.assertRaises(profile.EmptyProfile):
            profile.load_text("## Skills\n<!-- nothing -->\n")

class ScoreTest(Base):
    def test_two_separate_scores_and_job_text_only_in_state(self):
        self.job()
        done = score.score_pending(self.db, self.cf(clef_ok(3.2, 1.1)), PROFILE)
        self.assertEqual(len(done), 1)
        row = self.rows()[0]
        self.assertEqual((row["match_score"], row["ai_score"], row["status"]), (3.2, 1.1, "scored"))
        url, _, body = self.sent[0]
        self.assertTrue(url.endswith("/accounts/acct/ai/run/@cf/cloudflare/clef"))
        self.assertNotIn("Build things", json.dumps(body["questions"]))
        self.assertIn("Build things", json.dumps(body["state"]))

    def test_stop_leaves_jobs_pending(self):
        self.job()
        self.db.reserve("neurons", 4900, "earlier")
        self.assertEqual(score.score_pending(self.db, self.cf(), PROFILE), [])
        self.assertEqual(self.rows()[0]["status"], "pending")

    def test_failure_leaves_job_pending_with_no_fallback(self):
        self.job()
        score.score_pending(self.db, self.cf((500, {}, b"{}")), PROFILE)
        self.assertEqual(self.rows()[0]["status"], "pending")
        self.assertEqual(len(self.sent), 1)

class DetailsTest(Base):
    def test_job_without_description_is_not_fetched_forever(self):
        self.job(status="new")
        stub = type("T", (), {"call": lambda *a, **k: {"element": {}}})()
        score.fetch_details(self.db, stub)
        self.assertEqual(self.rows()[0]["reject_reason"], "no description available")

class AnalyzeTest(Base):
    def scored(self, n):
        for i in range(n):
            self.job(str(i))
        self.db.con.execute("update jobs set status='scored', match_score=id % 5, ai_score=1, scored_at=?", (self.db.now(),))

    def test_top_five_per_role_and_scores_unchanged(self):
        self.scored(7)
        before = [(r["match_score"], r["ai_score"]) for r in self.rows()]
        cf = self.cf(*[llama_ok(dict(GOOD, match_score=0))] * 5)
        self.assertEqual(analyze.run(self.db, cf, PROFILE), 5)
        self.assertEqual(before, [(r["match_score"], r["ai_score"]) for r in self.rows()])
        self.assertEqual(analyze.run(self.db, self.cf(), PROFILE), 0)

    def test_invented_quotes_are_dropped(self):
        self.scored(1)
        analyze.run(self.db, self.cf(llama_ok(json.dumps(GOOD))), PROFILE)
        data = json.loads(self.db.con.execute("select data from analysis").fetchone()[0])
        self.assertEqual([s["skill"] for s in data["transferable_skills"]], ["Pipelines"])
        self.assertNotIn("match_score", data)

    def test_invalid_json_retries_once_then_skips(self):
        self.scored(1)
        self.assertEqual(analyze.run(self.db, self.cf(llama_ok("nope"), llama_ok({"fit": "x"})), PROFILE), 0)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(analyze.run(self.db, self.cf(), PROFILE), 0)
