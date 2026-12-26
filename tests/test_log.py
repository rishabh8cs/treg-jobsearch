import contextlib, io, logging, re, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
from src import log, run_daily
from tests.test_run import cf_transport, treg_transport

NOW = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)

class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self):
        log.close(); self.tmp.cleanup()

    def test_line_format_masking_and_retention(self):
        (self.root / "logs").mkdir()
        for name in ("run-2026-12-12.log", "run-2026-12-13.log", "other.txt"):
            (self.root / "logs" / name).write_text("x")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            path = log.setup(self.root, NOW, secrets=["s3cret-token"])
            logging.getLogger("jobsearch.search").info("sent s3cret-token and Bearer abc.def")
            try:
                raise ValueError("s3cret-token")
            except ValueError:
                logging.getLogger("jobsearch.run").exception("boom")
            log.close()
        text = path.read_text()
        self.assertEqual(path.name, "run-2026-12-26.log")
        self.assertRegex(text.splitlines()[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO search sent \*\*\* and Bearer \*\*\*$")
        self.assertIn("Traceback", text)
        self.assertNotIn("s3cret", text + out.getvalue())
        self.assertEqual(out.getvalue(), text)
        self.assertEqual(sorted(p.name for p in (self.root / "logs").iterdir()),
                         ["other.txt", "run-2026-12-13.log", "run-2026-12-26.log"])

class RunLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        (self.root / "profile.md").write_text("## Skills\n- Zebrawrangling\n")
    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, argv=(), treg=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = run_daily.main(list(argv), root=self.root, clock=lambda: NOW,
                                  treg_transport=treg or treg_transport([]), cf_transport=cf_transport,
                                  secrets=lambda: ("TREGSECRET", "CFSECRET", "acct"), notify=lambda m: None)
        return code, out.getvalue()

    def test_full_run_reports_every_step(self):
        code, text = self.run_it()
        self.assertEqual(code, 0)
        for wanted in (r"INFO run start", r"INFO search crawl4ai AI Engineer @ India: found 1, cost \$0\.0004",
                       r"INFO filter duplicates removed: 7", r"INFO filter rejected this run: none",
                       r"INFO score scored 1/1", r"INFO save new jobs saved: 1",
                       r"INFO spend Treg today \$[\d.]+ of \$0\.25, month \$[\d.]+ of \$5\.00",
                       r"INFO run finished in [\d.]+s: "):
            self.assertRegex(text, wanted)
        for secret in ("TREGSECRET", "CFSECRET", "Zebrawrangling", "X-Treg-Token", "DEBUG"):
            self.assertNotIn(secret, text)
        self.assertEqual((self.root / "logs" / "run-2026-12-26.log").read_text(), text)

    def test_verbose_adds_per_job_lines(self):
        self.assertIn("DEBUG score job 1:", self.run_it(["--verbose"])[1])

    def test_failed_source_warns(self):
        def broken(method, url, headers, body, timeout):
            return 500, {}, b'{"secret":"BODYTEXT"}'
        code, text = self.run_it(treg=broken)
        self.assertEqual(code, 1)
        self.assertIn("WARNING search", text)
        self.assertNotIn("BODYTEXT", text)

    def test_crash_logs_traceback_and_fails(self):
        def crash(*args):
            raise RuntimeError("kaboom")
        code, text = self.run_it(treg=crash)
        self.assertEqual(code, 1)
        self.assertIn("ERROR run", text)
        self.assertIn("Traceback", text)

    def test_dry_run_logs_counts_and_writes_only_the_log(self):
        code, text = self.run_it(["--dry-run"])
        self.assertEqual(code, 0)
        self.assertRegex(text, r"INFO count AI Engineer: hirebase 7")
        self.assertFalse((self.root / "data").exists())
