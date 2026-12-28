"""Hirebase: the one paid source besides LinkedIn. Delhi NCR is bought first."""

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
