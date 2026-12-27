"""Hirebase: the one paid source besides LinkedIn. Delhi NCR is bought first."""
import time
from datetime import timedelta

from src import filters, log, normalize
from src.titles import GROUPS

LOG = log.get("hirebase")
TIERS = (("ai", GROUPS["AI Engineer"] + GROUPS["AI Data Engineer"]), ("data", GROUPS["Data Engineer"]))  # bought in this order
NCR = ("Gurugram", "Noida", "Delhi")
METROS = ("Bengaluru", "Hyderabad", "Pune", "Mumbai", "Chennai")

def parse(row):
    title = row.get("job_title_raw") or row.get("job_title") or ""
    places = [l for l in row.get("locations") or [] if l.get("country") == "India"]
    cities = [l.get("city") or "" for l in places]
    city = next((c for c in cities if filters.is_ncr(c)), cities[0] if cities else None)
    place = normalize.india(f"{city or row.get('location_raw') or ''} India")
    company = row.get("company_name") or ""
    description = normalize.text(row.get("description_raw") or row.get("description"))
    role = normalize.role(title)
    agency = row.get("recruiter_agency") or "True" in [
        str((row.get("company_data") or {}).get(k)) for k in ("is_recruiting_agency", "is_3rd_party_agency")]
    reason = ("staffing or recruiting agency" if agency else filters.service_reason(company, description=description)
              or (None if role else "title is not one of the engineering roles")
              or (None if description else "no description available"))
    fallback = "Data Engineer" if "data" in normalize.words(title) else "AI Engineer"
    return {"source": "hirebase", "source_id": row.get("_id"), "board": "", "role": role or fallback, "title": title,
            "company": company, "location": place, "url": row.get("application_link"), "posted": filters.posted(row),
            "description": description, "reason": reason}

def collect(db, treg, limit):
    """Buy at most `limit` jobs; after the first run, only ones Hirebase saw since then. Returns (found, new)."""
    started = db.now()
    found = new = 0
    for tier, titles in TIERS:
        for name, cities in (("NCR", NCR), ("metros", METROS)):
            if limit - found <= 0:
                return found, new
            body = {"job_titles": titles, "geo_locations": [{"city": c, "country": "India"} for c in cities],
                    "exclude_job_board": ["linkedin"], "limit": min(limit - found, 100), "sort_by": "date_posted",
                    "return_raw_description": "true"}
            since = (db.get(f"hirebase_since_{tier}_{name}") or db.get(f"hirebase_since_{name}")
                     or db.get("hirebase_since"))
            body.update({"ingested_after": since} if since else {"days_ago": filters.MAX_AGE_DAYS})
            answer = treg.call("hirebase.jobs.search", body=body)
            rows = answer.get("jobs") or []
            for row in rows:
                job = parse(row)
                if job["source_id"] and job["title"] and job["company"]:
                    new += normalize.upsert(db, job)
            found += len(rows)
            LOG.info("%s %s: fetched %d of %s", tier, name, len(rows), answer.get("total_count"))
            db.set(f"hirebase_since_{tier}_{name}", started)  # saved per group: a paid group is never bought twice
    return found, new

def expire(db, treg, pause=time.sleep):
    """Match the free closed-jobs feed against ours. Returns the newly expired jobs."""
    open_jobs = {j["source_id"]: j for j in db.con.execute(
        "select * from jobs where source='hirebase' and status in ('pending','scored') and expired_at is null")}
    stale = (db.clock() - timedelta(days=1)).isoformat()
    if not any(j["last_checked"] < stale for j in open_jobs.values()):
        return []
    oldest = (db.clock() - timedelta(days=13)).date().isoformat()  # the feed keeps 14 days
    since = max(db.get("hirebase_expiry") or oldest, oldest)
    started, page, pages, expired = db.clock().date().isoformat(), 1, 1, []
    while page <= pages:
        answer = treg.call("hirebase.jobs.expired", params={"since": since, "page": page, "limit": 1000})
        pages = answer.get("total_pages") or 0
        for row in answer.get("jobs") or []:
            job = open_jobs.pop(row.get("_id"), None)
            if job:
                db.con.execute("update jobs set expired_at=? where id=?", (db.now(), job["id"]))
                expired.append(job)
        page += 1
        pause(0.7)  # the feed allows 100 requests a minute
    db.set("hirebase_expiry", started)
    db.con.executemany("update jobs set last_checked=? where id=?", [(db.now(), j["id"]) for j in open_jobs.values()])
    return expired
