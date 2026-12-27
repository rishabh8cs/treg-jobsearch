"""Job search: the free tool if set, then crawl4ai, then harvestapi only when the provider fails."""
from src import filters, log
from src import normalize
from src.titles import ROLES
from src.treg import TregError

LOCATIONS = ["Gurugram, Haryana, India", "India"]

LOG = log.get("search")

def as_jobs(rows):
    """(id, title, company, location, url) rows as jobs; ones without an id, title or company are dropped."""
    keys = ("source_id", "title", "company", "location", "url", "posted")
    return [dict(zip(keys, (str(v or "") for v in row))) for row in rows if row[0] and row[1] and row[2]]

def find(treg, role, location, free=None):
    db = getattr(treg, "db", None)
    before, used = db.spent("treg") if db else 0, "free"
    rows = free.search(role, location) if free else None
    if rows is None:
        used = "crawl4ai"
        try:
            answer = treg.call("crawl4ai.linkedin.search.jobs",
                               body={"query": role, "location": location, "posted": "week", "limit": 25})
            rows = [(r.get("job_id"), r.get("title"), r.get("company"), r.get("location"), r.get("url"), filters.posted(r))
                    for r in answer.get("rows") or []]
        except TregError as e:
            if e.status not in (424, 429) and not (e.status or 0) >= 500:
                raise
            LOG.warning("crawl4ai failed (HTTP %s) for %s, trying harvestapi", e.status, role)
            used = "harvestapi"
            answer = treg.call("harvestapi.linkedin.search.jobs",
                               params={"search": role, "location": location, "postedLimit": "week"})
            rows = [(r.get("id"), r.get("title"), (r.get("company") or {}).get("name"),
                     (r.get("location") or {}).get("linkedinText"), r.get("url"),
                     filters.posted(r))
                    for r in answer.get("elements") or []]
    found = as_jobs(rows)
    LOG.info("%s %s @ %s: found %d, cost $%.4f", used, role, location.split(",")[0], len(found),
             ((db.spent("treg") if db else 0) - before) / 1e6)
    return found

def ingest(db, found, role, rank):
    """Store new jobs, rejected ones included. Returns how many were new."""
    added = 0
    for job in found:
        if not filters.is_india(job["location"]):
            reason = "not in India"
        else:
            reason = filters.service_reason(job["company"])
        # the title decides the priority; a query also returns other titles
        found_as = normalize.role(job["title"]) or role
        added += db.con.execute(
            "insert or ignore into jobs(source_id,dedupe_key,role,role_rank,title,company,location,city,ncr,url,"
            "status,reject_reason,first_seen,last_checked,posted_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job["source_id"], filters.dedupe_key(job["company"], job["title"], job["location"]), found_as,
             ROLES.index(found_as) if found_as != role else rank,
             job["title"], job["company"], job["location"], filters.city(job["location"]),
             filters.is_ncr(job["location"]), job["url"], "rejected" if reason else "new", reason,
             db.now(), db.now(), job.get("posted") or None)).rowcount
    return added
