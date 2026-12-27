"""Watchlist: read company job boards through Treg's free routes only."""
from src import filters, log, normalize
from src.treg import TregError

LOG = log.get("boards")
PAGE = 100  # Lever and SmartRecruiters stop here; Greenhouse and Ashby send the whole board
DETAIL = {"lever": ("lever.postings.get", "site", "posting_id"),
          "smartrecruiters": ("smartrecruiters.company.posting", "companyIdentifier", "postingId")}

def detail(treg, ats, board, job_id):
    if ats == "greenhouse":
        return treg.call("greenhouse.companies.jobs.detail", params={"board_token": board, "job_id": job_id})
    tool, board_name, id_name = DETAIL[ats]
    return treg.call(tool, params={board_name: board, id_name: job_id})

def lever_text(row):
    parts = [row.get("descriptionPlain")] + [f"{x.get('text', '')} {x.get('content', '')}" for x in row.get("lists") or []]
    return normalize.text(" ".join(p for p in parts + [row.get("additionalPlain")] if p))

def parse(ats, row):
    """(id, title, location or None, url, description or None) from a listing row."""
    job_id = str(row.get("id") or "")
    if ats == "workable":
        # The country must say India: several Indian city names exist elsewhere too.
        spots = [x for x in row.get("locations") or [] if x.get("countryCode") == "IN"]
        if row.get("country") == "India":
            spots.insert(0, row)
        place = (normalize.india(spots[0].get("city")) or "India") if spots else None
        return (str(row.get("shortcode") or ""), row.get("title"), place, row.get("url"),
                normalize.text(row.get("description")))
    if ats == "greenhouse":
        return job_id, row.get("title"), normalize.india((row.get("location") or {}).get("name")), row.get("absolute_url"), None
    if ats == "lever":
        where = (row.get("categories") or {}).get("location") or ""
        place = normalize.india(where) or ("India" if row.get("country") == "IN" else None)
        if row.get("country") not in (None, "", "IN"):
            place = None
        return job_id, row.get("text"), place, row.get("hostedUrl"), lever_text(row)
    if ats == "ashby":
        postal = (row.get("address") or {}).get("postalAddress") or {}
        where = f"{row.get('location') or ''} {postal.get('addressCountry') or ''}"
        place = normalize.india(where) if row.get("isListed", True) else None
        return job_id, row.get("title"), place, row.get("jobUrl"), normalize.text(row.get("descriptionPlain"))
    where = row.get("location") or {}
    place = (normalize.india(where.get("city")) or "India") if (where.get("country") or "").lower() == "in" else None
    return job_id, row.get("name"), place, None, None

def complete(treg, ats, board, job):
    """Fill the description and link from the free per-job call."""
    got = detail(treg, ats, board, job["source_id"])
    if ats == "greenhouse":
        job["description"] = normalize.text(got.get("content"))
        job["url"] = got.get("absolute_url") or job["url"]
    else:
        sections = (got.get("jobAd") or {}).get("sections") or {}
        job["description"] = normalize.text(" ".join((s or {}).get("text") or "" for s in sections.values()))
        job["url"] = got.get("postingUrl") or got.get("applyUrl")

def read(db, treg, entry, answer):
    """Store one company's India jobs. Returns (found, new)."""
    ats, board = entry["ats"], entry["board"]
    output = answer.get("output") or {}
    rows = output.get("jobs") or []
    ref, found, new, listed, live = f"{ats}:{board}", 0, 0, set(), {}
    total = output.get("count") or 0
    cut_off = ats not in ("greenhouse", "ashby", "workable") and (len(rows) >= PAGE or total > len(rows))
    if cut_off:
        LOG.warning("%s: listing cut off at %d of %s, the rest are not searched", entry["name"], len(rows),
                    total or "unknown")
    for row in rows:
        job_id, title, place, url, description = parse(ats, row)
        listed.add(job_id)
        role = normalize.role(title)
        if not (job_id and role and place):
            continue
        job = {"source": "board", "source_id": job_id, "board": ref, "role": role, "title": title,
               "company": entry["name"], "location": place, "url": url, "description": description,
               "posted": filters.posted(row),
               "reason": filters.service_reason(entry["name"])}
        if ats == "workable" and normalize.key(job) in live:
            continue  # Workable lists a job once per location
        live[normalize.key(job)] = job
        old = normalize.find(db, job)
        if old is None or old["status"] == "new" or old["link_rank"] > 0:
            if description is None:
                try:
                    complete(treg, ats, board, job)
                except TregError as e:
                    if e.status in (401, 403):
                        raise
                    LOG.warning("%s job %s skipped, no description: %s", entry["name"], job_id, e)
                    continue
            job["reason"] = job["reason"] or (None if job["description"] else "no description available")
        found += 1
        new += normalize.upsert(db, job)
        LOG.debug("%s: %s, %s", entry["name"], title, place)
    if rows:
        expire(db, treg, ats, board, listed, live, not cut_off, entry["name"])
    LOG.info("%s: found %d, new %d, cost $0.0000 (%d listed)", entry["name"], found, new, len(rows))
    return found, new

def expire(db, treg, ats, board, listed, live, whole, name):
    """Mark stored jobs that left the board. A cut-off listing proves nothing, so ask for the job."""
    open_jobs = db.con.execute("select * from jobs where source='board' and board=? and expired_at is null",
                               (f"{ats}:{board}",)).fetchall()
    missing = [j for j in open_jobs if j["source_id"] not in listed]
    if missing and not whole:
        LOG.warning("%s: checking %d stored jobs one by one", name, len(missing))
    for job in missing:
        twin = live.get(job["dedupe_key"])
        if twin:  # the same job is still listed under another id
            db.con.execute("update jobs set source_id=?, url=?, last_checked=? where id=?",
                           (twin["source_id"], twin["url"] or job["url"], db.now(), job["id"]))
            continue
        if not whole:
            try:
                detail(treg, ats, board, job["source_id"])
                continue
            except TregError as e:
                if e.status not in (404, 410):
                    continue
        db.con.execute("update jobs set expired_at=?, last_checked=? where id=?", (db.now(), db.now(), job["id"]))

def listings(treg, watchlist):
    """(entry, answer or TregError) per company. Workable's routed rows carry no description, so ask it directly."""
    routed = [e for e in watchlist if e["ats"] != "workable"]
    bodies = [{"ats": e["ats"], "board": e["board"], "limit": PAGE} for e in routed]
    if routed:
        yield from zip(routed, treg.call_free_many("treg.companies.jobs", bodies))
    for entry in watchlist:
        if entry["ats"] != "workable":
            continue
        try:
            got = treg.call("workable.account.jobs", params={"subdomain": entry["board"], "details": "true"})
            yield entry, {"output": {"jobs": got.get("jobs") or []}}
        except TregError as e:
            yield entry, e

def collect(db, treg, watchlist):
    found = new = 0
    for entry, answer in listings(treg, watchlist):
        try:
            if isinstance(answer, TregError):
                raise answer
            got = read(db, treg, entry, answer)
        except TregError as e:
            if e.status in (401, 403):
                raise
            LOG.warning("source failed for %s: %s", entry["name"], e)
            continue
        found, new = found + got[0], new + got[1]
    return found, new
