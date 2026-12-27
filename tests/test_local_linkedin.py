import inspect
import json
import subprocess
import unittest
from datetime import datetime, timezone

from src import expiry, local_linkedin, normalize, run_daily, score, search, titles
from src.db import Db

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

def done(data, code=0):
    out = json.dumps(data)
    return subprocess.CompletedProcess([], code, out if code == 0 else "", "" if code == 0 else out)

def page(*ids, company="Acme"):
    return done({"results": [{"id": str(i), "title": "AI Engineer", "company": company, "location": "Noida, India",
                              "url": f"https://in.linkedin.com/jobs/view/{i}"} for i in ids]})

def posting(state="open", industries="Software Development", description="Build things"):
    return done({"applyState": state, "industries": industries, "description": description})

BLOCKED = done({"error": "Request failed: 999", "code": "SEARCH_FAILED"}, 1)

class Tool:
    """Stands in for the subprocess."""
    def __init__(self, *answers):
        self.answers, self.commands, self.kwargs = list(answers), [], []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

class Treg:
    def __init__(self):
        self.calls = []

    def call(self, tool, params=None, body=None):
        self.calls.append(tool)
        if "search" in tool:
            return {"rows": [{"job_id": "900", "title": "AI Engineer", "company": "Paid", "location": "India", "url": "u"}]}
        return {"element": {"descriptionText": "Paid text", "jobState": "LISTED"}}

def free(*answers):
    tool = Tool(*answers)
    return local_linkedin.LocalLinkedin("bun", "/x/cli.ts", runner=tool, pause=lambda s: None), tool

class SearchTest(unittest.TestCase):
    def test_reads_pages_without_repeats_until_a_short_one(self):
        local, tool = free(page(*range(100, 110)), page(109, 110))
        treg = Treg()
        found = search.find(treg, "AI Engineer", "India", free=local)
        self.assertEqual([j["source_id"] for j in found], [str(i) for i in range(100, 111)])
        self.assertEqual((len(tool.commands), treg.calls), (2, []))

    def test_the_tool_gets_no_secrets_from_the_environment(self):
        local, tool = free(page(100))
        local.search("AI Engineer", "India")
        self.assertEqual(sorted(tool.kwargs[0]["env"]), ["HOME", "PATH"])

    def test_an_empty_first_page_uses_treg_but_keeps_the_free_tool_on(self):
        local, tool = free(page(), page(100))
        treg = Treg()
        self.assertEqual(search.find(treg, "AI Engineer", "India", free=local)[0]["source_id"], "900")
        self.assertEqual(search.find(treg, "Data Engineer", "India", free=local)[0]["source_id"], "100")
        self.assertIsNone(local.off)

    def test_a_failed_second_page_uses_treg_and_turns_the_tool_off_for_the_run(self):
        local, tool = free(page(*range(100, 110)), BLOCKED)
        treg = Treg()
        self.assertEqual(search.find(treg, "AI Engineer", "India", free=local)[0]["source_id"], "900")
        self.assertIsNone(local.detail("100"))
        self.assertEqual(len(tool.commands), 2)
        self.assertIn("999", local.off)

    def test_a_timeout_turns_the_tool_off(self):
        local, _ = free(subprocess.TimeoutExpired("bun", 20))
        self.assertIsNone(local.search("AI Engineer", "India"))
        self.assertIsNotNone(local.off)

class DetailTest(unittest.TestCase):
    def test_open_and_closed_map_to_job_states(self):
        local, _ = free(posting("open"), posting("closed"))
        self.assertEqual(local.detail("1")["element"]["jobState"], "LISTED")
        self.assertTrue(expiry.is_closed(local.detail("2")["element"], NOW))

    def test_every_listed_industry_is_checked(self):
        local, _ = free(posting(industries="Software Development, IT Services and IT Consulting, and Banking"))
        names = local.detail("1")["element"]["company"]["industries"]
        self.assertEqual(names, [{"name": "IT Services and IT Consulting"}])

    def test_unclear_answers_are_left_to_treg_without_turning_the_tool_off(self):
        missing = done({"error": "Job not found", "code": "NOT_FOUND"}, 1)
        local, _ = free(posting("likely-closed"), posting("unknown"), posting(description=None), missing)
        self.assertEqual([local.detail("1") for _ in range(4)], [None] * 4)
        self.assertIsNone(local.off)

    def test_only_digit_ids_reach_the_tool(self):
        local, tool = free()
        self.assertIsNone(local.detail("--help"))
        self.assertEqual(tool.commands, [])

class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)
        search.ingest(self.db, [{"source_id": "1", "title": "AI Engineer", "company": "Acme",
                                 "location": "Noida, India", "url": "u"}], "AI Engineer", 0)

    def test_details_and_rechecks_use_the_free_tool(self):
        local, _ = free(posting(), posting("closed"))
        treg = Treg()
        score.fetch_details(self.db, treg, free=local)
        self.db.con.execute("update jobs set last_checked='2000-01-01'")
        self.assertEqual(len(expiry.recheck(self.db, treg, free=local)), 1)
        self.assertEqual(treg.calls, [])

    def test_details_fall_back_to_treg(self):
        local, _ = free(BLOCKED)
        score.fetch_details(self.db, Treg(), free=local)
        self.assertEqual(self.db.con.execute("select description from jobs").fetchone()[0], "Paid text")

class ExtraSearchTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)

    def rows(self):
        return [dict(r) for r in self.db.con.execute("select * from jobs order by id")]

    def test_extra_terms_read_one_page_and_never_use_treg(self):
        local, tool = free(*[page(*range(100, 110))] * 30)
        treg = Treg()
        run_daily.extra_searches(self.db, local)
        self.assertEqual(len(tool.commands), 2 * len(titles.EXTRA_SEARCHES))
        self.assertEqual({c[c.index("--page") + 1] for c in tool.commands}, {"1"})
        self.assertEqual(treg.calls, [])
        self.assertIn("Kafka Engineer", [c[c.index("--query") + 1] for c in tool.commands])

    def test_extra_terms_are_skipped_without_the_free_tool_or_after_a_block(self):
        self.assertEqual(run_daily.extra_searches(self.db, None), (0, 0))
        local, tool = free(BLOCKED)
        self.assertEqual(run_daily.extra_searches(self.db, local), (0, 0))
        self.assertEqual(len(tool.commands), 1)

    def test_every_extra_term_counts_towards_one_of_the_roles(self):
        self.assertLessEqual(set(titles.EXTRA_SEARCHES.values()), set(titles.ROLES))
        self.assertEqual(normalize.role("Senior Kafka Engineer"), "Data Engineer")

class MatchingTitlesFirstTest(unittest.TestCase):
    def setUp(self):
        self.db = Db(":memory:", lambda: NOW)
        for sid, title in (("1", "Member of Technical Staff"), ("2", "Data Engineer")):
            search.ingest(self.db, [{"source_id": sid, "title": title, "company": "Co" + sid,
                                     "location": "Noida, India", "url": "u"}], "AI Engineer", 0)

    def test_details_go_to_matching_titles_before_other_titles(self):
        seen = []
        class Treg:
            def call(self, tool, params=None, body=None):
                seen.append(params["jobId"])
                return {"element": {"descriptionText": "Build things"}}
        score.fetch_details(self.db, Treg(), limit=1)
        self.assertEqual(seen, ["2"])

    def test_scores_go_to_matching_titles_before_other_titles(self):
        self.db.con.execute("update jobs set status='pending', description='d'")
        order = []
        def ask(cf, profile, job, holdback=0):
            order.append(job["source_id"])
            return 1.0, 1.0
        real, score.ask = score.ask, ask
        try:
            score.score_pending(self.db, None, "profile")
        finally:
            score.ask = real
        self.assertEqual(order, ["2", "1"])

    def test_a_hundred_descriptions_are_fetched_per_run(self):
        self.assertEqual(inspect.signature(score.fetch_details).parameters["limit"].default, 100)

class SettingsTest(unittest.TestCase):
    def test_no_setting_or_a_missing_file_means_treg_only(self):
        self.assertIsNone(local_linkedin.load({}))
        self.assertIsNone(local_linkedin.load({"linkedin_free": {"bun": "/no/bun", "cli": "/no/cli.ts"}}))
        self.assertIsNotNone(local_linkedin.load({"linkedin_free": {"bun": __file__, "cli": __file__}}))

    def test_the_digest_says_when_linkedin_switched_to_paid(self):
        local, _ = free(BLOCKED)
        local.search("AI Engineer", "India")
        self.assertIn("paid Treg", run_daily.switched(local)[0])
        self.assertEqual(run_daily.switched(None), [])

if __name__ == "__main__":
    unittest.main()
