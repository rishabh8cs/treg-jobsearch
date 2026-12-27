import unittest, json
from datetime import datetime, timezone
from src.db import Db, BudgetExceeded, NEURON_DAY
from src import score
from src.treg import Treg, TregError

NOW = datetime(2026, 12, 26, 20, 0, tzinfo=timezone.utc)  # 01:30 IST on the 27th

def fake(responses, seen):
    def transport(method, url, headers, body, timeout):
        seen.append((method, url, headers, body))
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    return transport

class BudgetTest(unittest.TestCase):
    def test_treg_day_is_ist_and_neuron_day_is_utc(self):
        db = Db(":memory:", clock=lambda: NOW)
        db.reserve("treg", 10, "x"); db.reserve("neurons", 10, "y")
        days = dict(db.con.execute("select service, day from ledger"))
        self.assertEqual(days, {"treg": "2026-12-27", "neurons": "2026-12-26"})

    def test_daily_and_monthly_caps(self):
        db = Db(":memory:", clock=lambda: NOW)
        db.reserve("treg", 250_000, "x")
        with self.assertRaises(BudgetExceeded):
            db.reserve("treg", 1, "over day")
        db.con.execute("update ledger set day='2026-12-01', amount=5000000")
        with self.assertRaises(BudgetExceeded):
            db.reserve("treg", 1, "over month")

    def test_neuron_stop_and_holdback(self):
        db = Db(":memory:", clock=lambda: NOW)
        db.reserve("neurons", 1300, "a")
        with self.assertRaises(BudgetExceeded):
            db.reserve("neurons", 200, "b", holdback=2100)
        db.reserve("neurons", 2200, "c")
        with self.assertRaises(BudgetExceeded):
            db.reserve("neurons", 1, "d")

    def test_neuron_limit_leaves_room_to_score_after_the_analysis_holdback(self):
        self.assertEqual(NEURON_DAY, 3_500)
        self.assertEqual(score.LLAMA_HOLDBACK, 2_100)

class TregTest(unittest.TestCase):
    def make(self, responses, **kw):
        self.seen, self.db = [], Db(":memory:", clock=lambda: NOW)
        return Treg(self.db, "tok", fake(responses, self.seen), **kw)

    def test_sends_token_and_cap_and_logs_actual_cost(self):
        t = self.make([(200, {"x-treg-cost-micro": "1000"}, b'{"element":{}}')])
        self.assertEqual(t.call("harvestapi.linkedin.job.get", params={"jobId": "1"}), {"element": {}})
        method, url, headers, _ = self.seen[0]
        self.assertEqual((method, url), ("GET", "https://treg.to/call/harvestapi.linkedin.job.get?jobId=1"))
        self.assertEqual(headers["X-Treg-Token"], "tok")
        self.assertEqual(headers["X-Treg-Route-Max-Cost"], "0.002")
        self.assertEqual(self.db.spent("treg"), 1000)

    def test_timeout_retries_with_same_key_and_counts_the_hold(self):
        t = self.make([TimeoutError(), TimeoutError()])
        with self.assertRaises(TregError):
            t.call("harvestapi.linkedin.job.get", params={"jobId": "1"})
        self.assertEqual(self.seen[0][2]["Idempotency-Key"], self.seen[1][2]["Idempotency-Key"])
        self.assertEqual(self.db.spent("treg"), 2000)

    def test_treg_refusal_costs_nothing(self):
        t = self.make([(401, {"x-treg-error": "1"}, b'{"detail":"invalid token"}')])
        with self.assertRaises(TregError) as e:
            t.call("harvestapi.linkedin.job.get", params={"jobId": "1"})
        self.assertEqual(e.exception.status, 401)
        self.assertEqual(self.db.spent("treg"), 0)

    def test_jev_and_unknown_tools_are_blocked(self):
        t = self.make([])
        for tool in ("typesafe.ai-judge.decide", "openrouter.ai-judge.decide"):
            with self.assertRaises(TregError):
                t.call(tool, body={})
        self.assertEqual(self.seen, [])

    def test_free_only_blocks_paid_and_uses_free_suffix(self):
        t = self.make([(200, {}, b'{"rows":3}')], free_only=True)
        with self.assertRaises(TregError):
            t.call("harvestapi.linkedin.job.get", params={"jobId": "1"})
        t.call("hirebase.jobs.search.count", body={})
        self.assertTrue(self.seen[0][1].endswith("hirebase.jobs.search.count:free"))
