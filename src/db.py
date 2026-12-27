"""SQLite storage and the two spending ledgers."""
import sqlite3
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
TREG_DAY, TREG_MONTH, NEURON_DAY = 250_000, 5_000_000, 3_500  # micro-USD, micro-USD, neurons

SCHEMA = """
create table if not exists jobs(
  id integer primary key, source_id text, dedupe_key text unique, role text, role_rank int,
  title text, company text, location text, city text, ncr int, url text, description text,
  status text, reject_reason text, match_score real, ai_score real,
  first_seen text, last_checked text, expired_at text, scored_at text, attempts int default 0,
  source text default 'linkedin', board text default '', link_rank int default 2);
create table if not exists state(key text primary key, value text);
create table if not exists analysis(job_id integer primary key, data text, created_at text);
create table if not exists ledger(
  id integer primary key, at text, service text, day text, month text, amount real, note text);
"""

class BudgetExceeded(Exception):
    pass

class Db:
    def __init__(self, path, clock=lambda: datetime.now(timezone.utc)):
        self.con = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        have = {r[1] for r in self.con.execute("pragma table_info(jobs)")}
        for column in ("source text default 'linkedin'", "board text default ''", "link_rank int default 2", "posted_at text"):
            if column.split()[0] not in have:
                self.con.execute(f"alter table jobs add column {column}")
        self.clock = clock

    def get(self, key):
        row = self.con.execute("select value from state where key=?", (key,)).fetchone()
        return row[0] if row else None

    def set(self, key, value):
        self.con.execute("insert or replace into state values(?,?)", (key, value))

    def now(self):
        return self.clock().isoformat()

    def day(self, service="treg"):
        """Treg caps run on the Indian day; Cloudflare resets neurons at 00:00 UTC."""
        return self.clock().astimezone(timezone.utc if service == "neurons" else IST).date().isoformat()

    def spent(self, service, month=False):
        column, value = ("month", self.day(service)[:7]) if month else ("day", self.day(service))
        return self.con.execute(
            f"select coalesce(sum(amount),0) from ledger where service=? and {column}=?",
            (service, value)).fetchone()[0]

    def reserve(self, service, amount, note, holdback=0):
        """Record the worst-case cost before a call, so a crash still counts it."""
        self.con.execute("begin immediate")
        try:
            limit = (TREG_DAY if service == "treg" else NEURON_DAY) - holdback
            if self.spent(service) + amount > limit:
                raise BudgetExceeded(f"{service} daily stop")
            if service == "treg" and self.spent(service, month=True) + amount > TREG_MONTH:
                raise BudgetExceeded("treg monthly stop")
            day = self.day(service)
            row = self.con.execute(
                "insert into ledger(at,service,day,month,amount,note) values(?,?,?,?,?,?)",
                (self.now(), service, day, day[:7], amount, note)).lastrowid
            self.con.execute("commit")
            return row
        except BaseException:
            self.con.execute("rollback")
            raise

    def settle(self, row, amount):
        self.con.execute("update ledger set amount=? where id=?", (amount, row))
