"""Treg REST client: allowlisted tools only, capped and logged."""
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

from src.db import BudgetExceeded

BASE = "https://treg.to/call/"
# tool id -> (method, per-call cap in USD). Anything else, Jev included, is refused.
TOOLS = {
    "crawl4ai.linkedin.search.jobs": ("POST", 0.001),
    "harvestapi.linkedin.search.jobs": ("GET", 0.002),
    "harvestapi.linkedin.job.get": ("GET", 0.002),
    "hirebase.jobs.search.count": ("POST", 0),
    "hirebase.jobs.search": ("POST", None),  # priced per job: the cap follows the limit
    "hirebase.jobs.expired": ("GET", 0),
    "treg.companies.jobs": ("POST", 0),
    "workable.account.jobs": ("GET", 0),
    "greenhouse.companies.jobs.detail": ("GET", 0),
    "lever.postings.get": ("GET", 0),
    "smartrecruiters.company.posting": ("GET", 0),
}
PER_RESULT_MICRO = {"hirebase.jobs.search": 1750}

class TregError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

class Treg:
    def __init__(self, db, token, transport, free_only=False, run_limit=None):
        self.db, self.token, self.transport, self.free_only = db, token, transport, free_only
        self.run_limit, self.run_spent = run_limit, 0  # micro-USD, for a hard stop on one run

    def call(self, tool, params=None, body=None):
        request, amount = self._prepare(tool, params, body)
        row = self._reserve(tool, amount)
        return self._finish(tool, row, amount, self._send(tool, request))

    def call_free_many(self, tool, bodies, workers=6):
        """Run one free tool for many bodies at once. Returns an answer or TregError per body, in order."""
        if TOOLS.get(tool, ("", None))[1] != 0:
            raise TregError(f"only free tools run in parallel: {tool}")
        prepared = [self._prepare(tool, None, body) for body in bodies]
        rows = [self._reserve(tool, amount) for _, amount in prepared]

        def send(request):
            try:
                return self._send(tool, request)
            except TregError as e:
                return e

        with ThreadPoolExecutor(workers) as pool:
            sent = list(pool.map(send, [request for request, _ in prepared]))
        results = []
        for row, (_, amount), got in zip(rows, prepared, sent):
            try:
                if isinstance(got, TregError):
                    raise got
                results.append(self._finish(tool, row, amount, got))
            except TregError as e:
                results.append(e)
        return results

    def _prepare(self, tool, params, body):
        """((method, url, headers, data), worst-case cost in micro-USD)"""
        if tool not in TOOLS:
            raise TregError(f"tool not allowed: {tool}")
        method, cap = TOOLS[tool]
        if cap is None:
            limit = (body or {}).get("limit")
            if not isinstance(limit, int) or not 1 <= limit <= 100:
                raise TregError(f"{tool}: a limit from 1 to 100 is required")
            cap = limit * PER_RESULT_MICRO[tool] / 1_000_000
        if self.free_only and cap:
            raise TregError(f"paid tool refused in dry run: {tool}")
        url = BASE + tool + ("" if cap else ":free") + ("?" + urlencode(params) if params else "")
        headers = {"X-Treg-Token": self.token, "Idempotency-Key": str(uuid.uuid4())}
        if cap:
            headers["X-Treg-Route-Max-Cost"] = str(cap)
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        return (method, url, headers, data), round(cap * 1_000_000)

    def _reserve(self, tool, amount):
        if self.run_limit is not None and self.run_spent + amount > self.run_limit:
            raise BudgetExceeded("treg run stop")
        row = self.db.reserve("treg", amount, tool)
        self.run_spent += amount
        return row

    def _send(self, tool, request):
        """Network only, safe to run in a thread."""
        method, url, headers, data = request
        for attempt in (1, 2):
            try:
                return self.transport(method, url, headers, data, 90)
            except (TimeoutError, ConnectionError) as e:
                if attempt == 2:  # may have been charged: the reservation stays
                    raise TregError(f"{tool}: no answer ({type(e).__name__})") from e

    def _finish(self, tool, row, amount, response):
        status, got, raw = response
        cost = got.get("x-treg-original-cost-micro") or got.get("x-treg-cost-micro")
        if status in (409, 410):
            pass  # the first try may have been charged: the reservation stays
        elif cost is not None:
            self.db.settle(row, int(cost))
            self.run_spent += int(cost) - amount
        elif "x-treg-error" in got:
            self.db.settle(row, 0)
            self.run_spent -= amount
        if status != 200:
            raise TregError(f"{tool}: HTTP {status}", status)  # the body is never logged
        try:
            return json.loads(raw)
        except ValueError as e:
            raise TregError(f"{tool}: answer is not JSON", status) from e
