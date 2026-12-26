import base64, contextlib, io, json, sqlite3, tempfile, threading, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from src import boards, config, digest, expiry, hirebase, mailer, normalize, run_daily, score
from src.db import BudgetExceeded, Db
from src.treg import Treg
from tests.test_run import cf_transport, treg_transport

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

def reply(body, cost=0, status=200):
    return status, {"x-treg-cost-micro": str(cost)}, json.dumps(body).encode()

class Fake:
    """Answers by tool name and records every call."""
    def __init__(self, **tools):
        self.tools, self.calls = tools, []
    def __call__(self, method, url, headers, body, timeout):
        parts = urlsplit(url)
        tool = parts.path.rsplit("/", 1)[-1].removesuffix(":free")
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        body = json.loads(body) if body else None
        self.calls.append((tool, params, body, url, headers))
        return self.tools[tool.replace(".", "_")](params, body)
    def named(self, tool):
        return [c for c in self.calls if c[0] == tool]

def board(rows, count=None):
    return reply({"output": {"jobs": rows, "count": count}, "_treg": {"served_by": "x"}})

def hb_job(i, title="AI Engineer", company="Acme", city="Noida", **extra):
    return {"_id": f"h{i}", "job_title": title, "job_title_raw": title, "company_name": company,
            "locations": [{"city": city, "country": "India"}], "location_raw": city, "job_board": "workday",
            "application_link": f"https://acme.wd1.myworkdayjobs.com/job/{i}",
            "description_raw": "<p>Build &amp; ship</p>", "recruiter_agency": False, **extra}

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.now = NOW
        self.db = Db(":memory:", lambda: self.now)
    def tearDown(self):
        self.tmp.cleanup()
    def rows(self):
        return [dict(r) for r in self.db.con.execute("select * from jobs order by id")]
    def add(self, **kw):
        job = dict(source="linkedin", source_id="1", board="", role="AI Engineer", title="AI Engineer", company="Acme",
                   location="Noida, India", url="https://www.linkedin.com/jobs/view/1", description="", reason=None)
        return normalize.upsert(self.db, {**job, **kw})

class NormalizeTest(Base):
    def test_roles_need_whole_words_and_an_engineering_word(self):
        self.assertEqual(normalize.role("Senior AI Data Engineer"), "AI Data Engineer")
        self.assertEqual(normalize.role("Applied AI Engineer II"), "Applied AI Engineer")
        self.assertEqual(normalize.role("Data Engineer III"), "Senior Data Engineer")
        self.assertEqual(normalize.role("LLM Developer"), "AI Engineer")
        self.assertIsNone(normalize.role("Storage Engineer"))
        self.assertEqual(normalize.role("Engineer - Agentic AI and Big Data"), "Senior Data Engineer")
        self.assertIsNone(normalize.role("Account Director - Agentic AI Sales"))

    def test_india_locations(self):
        self.assertEqual(normalize.india("London; Bangalore, Karnataka"), "Bengaluru, India")
        self.assertEqual(normalize.india("Remote - India"), "India")
        self.assertEqual(normalize.india("Gurgaon"), "Gurugram, India")
        self.assertIsNone(normalize.india("Tokyo, Japan"))

    def test_html_is_unescaped_then_stripped(self):
        self.assertEqual(normalize.text("&lt;p&gt;A &amp;amp; B&lt;/p&gt;<ul><li>C</li></ul>"), "A & B C")

    def test_company_link_replaces_linkedin_but_never_the_status(self):
        self.assertTrue(self.add())
        self.db.con.execute("update jobs set status='scored'")
        self.assertFalse(self.add(source="board", source_id="9", board="lever:acme", url="https://jobs.lever.co/acme/9"))
        self.assertFalse(self.add(source="hirebase", source_id="h", url="https://other.example/h"))
        row = self.rows()[0]
        self.assertEqual((row["url"], row["source"], row["source_id"], row["board"], row["status"]),
                         ("https://jobs.lever.co/acme/9", "board", "9", "lever:acme", "scored"))

    def test_new_linkedin_row_takes_the_other_sources_description(self):
        self.db.con.execute("insert into jobs(source_id,dedupe_key,title,company,status) values('1',?,?,?,'new')",
                            ("acme|ai engineer|noida", "AI Engineer", "Acme"))
        self.add(source="hirebase", description="Build")
        self.assertEqual((self.rows()[0]["status"], self.rows()[0]["description"]), ("pending", "Build"))

    def test_old_database_gains_the_new_columns(self):
        path = self.root / "old.db"
        con = sqlite3.connect(path)
        con.execute("create table jobs(id integer primary key, source_id text, dedupe_key text unique, status text)")
        con.execute("insert into jobs(source_id) values('5')")
        con.commit(); con.close()
        row = Db(path).con.execute("select source, link_rank from jobs").fetchone()
        self.assertEqual(tuple(row), ("linkedin", 2))

class UpsertFixTest(Base):
    def test_flagged_job_is_rejected_when_it_fills_a_new_linkedin_row(self):
        self.db.con.execute("insert into jobs(source_id,dedupe_key,status) values('1','acme|ai engineer|noida','new')")
        self.add(source="hirebase", description="Build", reason="staffing or recruiting agency")
        self.assertEqual((self.rows()[0]["status"], self.rows()[0]["reject_reason"]),
                         ("rejected", "staffing or recruiting agency"))

    def test_live_posting_reopens_an_expired_row(self):
        self.add(source="board", source_id="1", board="lever:acme", url="https://x.example/1", description="d")
        self.db.con.execute("update jobs set expired_at='x'")
        self.add(source="board", source_id="2", board="lever:acme", url="https://x.example/2", description="d")
        row = self.rows()[0]
        self.assertEqual((row["expired_at"], row["source_id"], row["url"]), (None, "2", "https://x.example/2"))

class TregLimitTest(Base):
    def test_hirebase_cap_follows_limit_and_run_limit_stops(self):
        fake = Fake(hirebase_jobs_search=lambda p, b: reply({"jobs": []}, b["limit"] * 1750))
        treg = Treg(self.db, "t", fake, run_limit=100_000)
        treg.call("hirebase.jobs.search", body={"limit": 50})
        self.assertEqual(fake.calls[0][4]["X-Treg-Route-Max-Cost"], "0.0875")
        with self.assertRaises(BudgetExceeded):
            treg.call("hirebase.jobs.search", body={"limit": 10})
        self.assertEqual(len(fake.calls), 1)
        with self.assertRaises(Exception):
            treg.call("hirebase.jobs.search", body={})

class LinkedInOnlyTest(Base):
    def test_other_sources_never_reach_linkedin_calls(self):
        self.add(source="board", url="https://x.example/1", description="d")
        self.db.con.execute("update jobs set status='new', last_checked='2000-01-01'")
        fake = Fake()
        score.fetch_details(self.db, Treg(self.db, "t", fake))
        self.db.con.execute("update jobs set status='pending'")
        expiry.recheck(self.db, Treg(self.db, "t", fake))
        self.assertEqual(fake.calls, [])

class BoardsTest(Base):
    WATCH = [{"name": "Acme", "ats": "greenhouse", "board": "acme"},
             {"name": "Paytm", "ats": "lever", "board": "paytm"},
             {"name": "Sarvam", "ats": "ashby", "board": "sarvam"},
             {"name": "Swiggy", "ats": "smartrecruiters", "board": "Swiggy"}]

    def fake(self, gh=None):
        def companies(p, b):
            return {"greenhouse": board(gh if gh is not None else [
                        {"id": 1, "title": "AI Engineer", "location": {"name": "Bangalore"}},
                        {"id": 2, "title": "AI Engineer", "location": {"name": "Tokyo, Japan"}},
                        {"id": 3, "title": "Sales Lead", "location": {"name": "Bangalore"}}]),
                    "lever": board([{"id": "l1", "text": "Data Engineer II", "country": "IN",
                                     "categories": {"location": "Noida, Uttar Pradesh"}, "descriptionPlain": "Spark",
                                     "lists": [{"text": "Needs", "content": "<li>SQL</li>"}],
                                     "hostedUrl": "https://jobs.lever.co/paytm/l1"}]),
                    "ashby": board([{"id": "a1", "title": "LLM Engineer", "location": "Bengaluru", "isListed": True,
                                     "address": {"postalAddress": {"addressCountry": "India"}},
                                     "descriptionPlain": "Train", "jobUrl": "https://jobs.ashbyhq.com/sarvam/a1"}]),
                    "smartrecruiters": board([{"id": "s1", "name": "Machine Learning Engineer",
                                               "location": {"city": "Gurgaon", "country": "in"}}], count=1)}[b["ats"]]
        return Fake(treg_companies_jobs=companies,
                    greenhouse_companies_jobs_detail=lambda p, b: reply(
                        {"content": "&lt;p&gt;Ship&lt;/p&gt;", "absolute_url": "https://acme.com/careers/1"}),
                    smartrecruiters_company_posting=lambda p, b: reply(
                        {"jobAd": {"sections": {"jobDescription": {"text": "<p>Models</p>"}}},
                         "postingUrl": "https://jobs.smartrecruiters.com/Swiggy/s1"}))

    def test_reads_all_four_board_types_for_free(self):
        fake = self.fake()
        found, new = boards.collect(self.db, Treg(self.db, "t", fake), self.WATCH)
        self.assertEqual((found, new), (4, 4))
        got = {r["company"]: (r["role"], r["location"], r["description"], r["url"], r["status"]) for r in self.rows()}
        self.assertEqual(got["Acme"], ("AI Engineer", "Bengaluru, India", "Ship", "https://acme.com/careers/1", "pending"))
        self.assertEqual(got["Paytm"][:3], ("Senior Data Engineer", "Noida, India", "Spark Needs SQL"))
        self.assertEqual(got["Sarvam"][2], "Train")
        self.assertEqual(got["Swiggy"][1:4], ("Gurugram, India", "Models", "https://jobs.smartrecruiters.com/Swiggy/s1"))
        self.assertTrue(all(c[3].split("?")[0].endswith(":free") for c in fake.calls))
        self.assertIn({"ats": "greenhouse", "board": "acme", "limit": 100},
                      [c[2] for c in fake.named("treg.companies.jobs")])
        self.assertEqual(len(fake.named("greenhouse.companies.jobs.detail")), 1)
        again = self.fake()
        boards.collect(self.db, Treg(self.db, "t", again), self.WATCH)
        self.assertEqual(again.named("greenhouse.companies.jobs.detail"), [])

    def test_job_gone_from_a_complete_board_expires_but_not_on_an_empty_answer(self):
        boards.collect(self.db, Treg(self.db, "t", self.fake()), self.WATCH[:1])
        boards.collect(self.db, Treg(self.db, "t", self.fake(gh=[])), self.WATCH[:1])
        self.assertIsNone(self.rows()[0]["expired_at"])
        boards.collect(self.db, Treg(self.db, "t", self.fake(gh=[{"id": 7, "title": "Chef", "location": {}}])), self.WATCH[:1])
        self.assertIsNotNone(self.rows()[0]["expired_at"])

    def test_truncated_board_checks_the_job_itself(self):
        self.add(source="board", source_id="gone", board="lever:paytm", company="Paytm", url="https://x.example/g")
        self.add(source="board", source_id="live", board="lever:paytm", company="Paytm", title="LLM Engineer",
                 url="https://x.example/l")
        fake = Fake(treg_companies_jobs=lambda p, b: board([{"id": str(i), "text": "Chef"} for i in range(100)]),
                    lever_postings_get=lambda p, b: reply({}, status=404) if p["posting_id"] == "gone" else reply({"id": "live"}))
        boards.collect(self.db, Treg(self.db, "t", fake), self.WATCH[1:2])
        self.assertEqual([bool(r["expired_at"]) for r in self.rows()], [True, False])

    def test_a_twin_posting_still_listed_keeps_the_job_open(self):
        twin = lambda i: {"id": i, "title": "AI Engineer", "location": {"name": "Bangalore"}}
        boards.collect(self.db, Treg(self.db, "t", self.fake(gh=[twin(1), twin(5)])), self.WATCH[:1])
        kept = self.rows()[0]["source_id"]
        other = 1 if kept == "5" else 5
        boards.collect(self.db, Treg(self.db, "t", self.fake(gh=[twin(other)])), self.WATCH[:1])
        row = self.rows()[0]
        self.assertEqual((row["expired_at"], row["source_id"]), (None, str(other)))

    def test_cut_off_board_is_logged(self):
        fake = Fake(treg_companies_jobs=lambda p, b: board([{"id": str(i), "text": "Chef"} for i in range(100)], 122))
        with self.assertLogs("jobsearch.boards", "WARNING") as seen:
            boards.collect(self.db, Treg(self.db, "t", fake), self.WATCH[1:2])
        self.assertIn("cut off at 100 of 122", seen.output[0])

    def test_listings_are_fetched_side_by_side_and_stored_on_the_main_thread(self):
        gate = threading.Barrier(2, timeout=5)  # breaks unless two fetches are in flight at once
        def companies(p, b):
            gate.wait()
            return board([])
        fake = Fake(treg_companies_jobs=companies)
        self.assertEqual(boards.collect(self.db, Treg(self.db, "t", fake), self.WATCH[:2]), (0, 0))
        self.assertEqual(self.db.con.execute("select count(*) from ledger").fetchone()[0], 2)

    def test_parallel_calls_are_for_free_tools_only(self):
        with self.assertRaises(Exception):
            Treg(self.db, "t", Fake()).call_free_many("harvestapi.linkedin.job.get", [{}])

    def test_one_broken_board_does_not_stop_the_rest(self):
        ok = self.fake()
        def companies(p, b):
            return reply({}, status=404) if b["ats"] == "greenhouse" else ok.tools["treg_companies_jobs"](p, b)
        fake = Fake(**{**ok.tools, "treg_companies_jobs": companies})
        self.assertEqual(boards.collect(self.db, Treg(self.db, "t", fake), self.WATCH[:2]), (1, 1))

class HirebaseTest(Base):
    def fake(self, ncr):
        def search(p, b):
            cities = {g["city"] for g in b["geo_locations"]}
            jobs = ncr if "Gurugram" in cities else [hb_job(99, city="Pune", company="Beta")]
            return reply({"jobs": jobs[:b["limit"]], "total_count": 36}, len(jobs[:b["limit"]]) * 1750)
        return Fake(hirebase_jobs_search=search)

    def test_ncr_first_then_metros_within_the_limit_then_only_newer_jobs(self):
        ncr = [hb_job(1), hb_job(2, company="Genpact"), hb_job(3, company="Gamma", recruiter_agency=True)]
        fake = self.fake(ncr)
        self.assertEqual(hirebase.collect(self.db, Treg(self.db, "t", fake), 10), (4, 4))
        first, second = [c[2] for c in fake.calls]
        self.assertEqual((first["limit"], second["limit"], first["days_ago"]), (10, 7, 7))
        self.assertEqual(first["exclude_job_board"], ["linkedin"])
        self.assertEqual(first["return_raw_description"], "true")
        self.assertNotIn("ingested_after", first)
        rows = self.rows()
        self.assertEqual((rows[0]["description"], rows[0]["status"], rows[0]["source"]), ("Build & ship", "pending", "hirebase"))
        self.assertEqual([r["status"] for r in rows[1:3]], ["rejected", "rejected"])
        self.now = NOW + timedelta(days=1)
        later = self.fake(ncr)
        hirebase.collect(self.db, Treg(self.db, "t", later), 10)
        self.assertEqual(later.calls[0][2]["ingested_after"], NOW.isoformat())
        self.assertNotIn("days_ago", later.calls[0][2])

    def test_paid_group_is_not_bought_again_when_the_next_one_fails(self):
        def search(p, b):
            if "Gurugram" in {g["city"] for g in b["geo_locations"]}:
                return reply({"jobs": [hb_job(1)], "total_count": 1}, 1750)
            return reply({}, status=500)
        with self.assertRaises(Exception):
            hirebase.collect(self.db, Treg(self.db, "t", Fake(hirebase_jobs_search=search)), 10)
        self.now = NOW + timedelta(days=1)
        later = self.fake([])
        hirebase.collect(self.db, Treg(self.db, "t", later), 10)
        self.assertEqual(later.calls[0][2]["ingested_after"], NOW.isoformat())
        self.assertIn("days_ago", later.calls[1][2])

    def test_ncr_location_wins_and_third_party_agency_is_rejected(self):
        row = hb_job(1, company_data={"is_3rd_party_agency": "True"})
        row["locations"] = [{"city": "Bengaluru", "country": "India"}, {"city": "Gurugram", "country": "India"}]
        job = hirebase.parse(row)
        self.assertEqual((job["location"], job["reason"]), ("Gurugram, India", "staffing or recruiting agency"))
        self.assertIn("name list", hirebase.parse(hb_job(2, company="Aivar Innovations"))["reason"])

    def test_expired_feed_marks_only_our_ids_and_skips_when_nothing_is_old(self):
        fake = Fake()
        hirebase.expire(self.db, Treg(self.db, "t", fake))
        self.assertEqual(fake.calls, [])
        self.add(source="hirebase", source_id="h1", url="https://x.example/1", description="d")
        self.now = NOW + timedelta(days=30)
        def expired(p, b):
            return reply({"jobs": [{"_id": "h1" if p["page"] == "2" else "zz"}], "total_pages": 2})
        fake = Fake(hirebase_jobs_expired=expired)
        self.assertEqual(len(hirebase.expire(self.db, Treg(self.db, "t", fake), pause=lambda s: None)), 1)
        self.assertEqual(fake.calls[0][1]["since"], (self.now - timedelta(days=13)).date().isoformat())
        self.assertIsNotNone(self.rows()[0]["expired_at"])

class MailTest(Base):
    def test_sends_text_and_attachment_to_the_fixed_recipient(self):
        sent = []
        def transport(method, url, headers, body, timeout):
            sent.append((url, headers, json.loads(body)))
            return reply({"success": True, "result": {"delivered": [], "queued": ["a@b.c"]}})
        path = self.root / "digest.md"; path.write_text("# Jobs")
        state = mailer.send("tok", "acct", transport, {"from": "j@d.com", "to": "a@b.c"}, "Jobs", path)
        url, headers, body = sent[0]
        self.assertEqual(state, "queued")
        self.assertTrue(url.endswith("/accounts/acct/email/sending/send"))
        self.assertEqual((body["from"], body["to"], body["text"]), ("j@d.com", "a@b.c", "# Jobs"))
        self.assertEqual(base64.b64decode(body["attachments"][0]["content"]), b"# Jobs")
        self.assertEqual(body["attachments"][0]["filename"], "digest.md")

    def test_bounce_or_error_raises(self):
        path = self.root / "d.md"; path.write_text("x")
        for answer in (reply({"success": False}, status=403),
                       reply({"success": True, "result": {"delivered": [], "queued": [], "permanent_bounces": ["a"]}})):
            with self.assertRaises(mailer.MailError):
                mailer.send("t", "a", lambda *a: answer, {"from": "f", "to": "t"}, "s", path)

class DigestLinkTest(Base):
    def test_any_safe_https_link(self):
        ok = "https://databricks.com/careers/job?gh_jid=8578146002"
        self.assertEqual(digest.link(ok), ok)
        for bad in ("http://a.com/x", "https://a.com/x)y", "https://u@a.com/", "javascript:alert(1)", "https://a .com", None):
            self.assertEqual(digest.link(bad), "no link")

class RunSourcesTest(Base):
    def setUp(self):
        super().setUp()
        (self.root / "profile.md").write_text("## Skills\n- Python\n")
        (self.root / "config.yaml").write_text(
            "cloudflare_account_id: a\nhirebase_limit: 5\nemail: {from: j@d.com, to: a@b.c}\n"
            "watchlist:\n  - {name: Acme, ats: ashby, board: acme}\n")
        self.mail = []

    def run_it(self, argv, token=lambda: "EMAILTOKEN", cf=None):
        def cloud(method, url, headers, body, timeout):
            if "email/sending" in url:
                self.mail.append(json.loads(body))
                return reply({"success": True, "result": {"delivered": ["a@b.c"], "queued": []}})
            return cf_transport(method, url, headers, body, timeout)
        self.fake = Fake(treg_companies_jobs=lambda p, b: board([]),
                         hirebase_jobs_search=lambda p, b: reply({"jobs": [hb_job(1)], "total_count": 1}, 1750))
        out, notes = io.StringIO(), []
        with contextlib.redirect_stdout(out):
            code = run_daily.main(argv, root=self.root, clock=lambda: NOW, treg_transport=self.fake,
                                  cf_transport=cloud, secrets=lambda: ("t", "c", "a"), notify=notes.append,
                                  email_token=token)
        return code, out.getvalue(), notes

    def test_new_sources_only_run_emails_a_timestamped_digest(self):
        code, log, _ = self.run_it(["--sources", "new", "--treg-limit", "0.10"])
        self.assertEqual(code, 0, log)
        path = self.root / "data" / "digest-2026-12-26_1530.md"
        text = path.read_text()
        self.assertIn("https://acme.wd1.myworkdayjobs.com/job/1", text)
        self.assertRegex(text, r"- hirebase: found 2, new 1, cost \$0\.0035")
        self.assertEqual({c[0] for c in self.fake.calls}, {"treg.companies.jobs", "hirebase.jobs.search"})
        self.assertEqual(self.mail[0]["to"], "a@b.c")
        self.assertIn("accepted by Cloudflare", log)
        self.assertNotIn("EMAILTOKEN", log)

    def test_missing_email_token_keeps_the_digest_and_reports(self):
        def missing():
            raise config.MissingSecret("Keychain item cloudflare-email-token not found")
        code, log, notes = self.run_it(["--sources", "new"], token=missing)
        self.assertEqual(code, 1)
        self.assertIn("WARNING mail", log)
        self.assertTrue((self.root / "data" / "digest-2026-12-26_1530.md").exists())
        self.assertTrue(any("email failed" in n for n in notes))
