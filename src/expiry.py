"""A job is expired only when the posting itself says so."""
from datetime import datetime, timedelta

from src.db import BudgetExceeded
from src.treg import TregError

def is_closed(posting, now):
    if posting.get("closedAt"):
        return True
    if posting.get("jobState") and posting["jobState"].upper() != "LISTED":
        return True
    try:
        return datetime.fromisoformat(posting["expireAt"].replace("Z", "+00:00")) < now
    except (KeyError, AttributeError, ValueError, TypeError):
        return False

def recheck(db, treg, limit=20, days=3, free=None):
    """Recheck the oldest open jobs. Returns the ones newly marked expired."""
    cutoff = (db.clock() - timedelta(days=days)).isoformat()
    rows = db.con.execute(
        "select * from jobs where source='linkedin' and status in ('scored','pending') and expired_at is null and last_checked < ?"
        " order by last_checked limit ?", (cutoff, limit)).fetchall()
    expired = []
    for job in rows:
        try:
            answer = ((free.detail(job["source_id"]) if free else None)
                      or treg.call("harvestapi.linkedin.job.get", params={"jobId": job["source_id"]}))
            posting = answer.get("element") or {}
        except BudgetExceeded:
            break
        except TregError as e:
            if e.status in (401, 403):
                raise
            continue
        closed = is_closed(posting, db.clock())
        db.con.execute("update jobs set last_checked=?, expired_at=? where id=?",
                       (db.now(), db.now() if closed else None, job["id"]))
        if closed:
            expired.append(job)
    return expired
