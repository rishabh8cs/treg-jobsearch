"""Free Hirebase job counts per title: India, last 7 days, LinkedIn left out."""
from src import log
from src.titles import TITLES
from src.treg import TregError

LOG = log.get("count")

def hirebase(treg, titles):
    return treg.call("hirebase.jobs.search.count", body={
        "job_titles": titles, "geo_locations": [{"country": "India"}], "days_ago": 7,
        "exclude_job_board": ["linkedin"], "limit": 0}).get("cost")

def run(treg):
    """Log one line per title, then one for all titles together (no double counting)."""
    failed = 0
    for label, titles in [(t, [t]) for t in TITLES] + [("ALL TITLES", TITLES)]:
        try:
            value = hirebase(treg, titles)
            LOG.info("%s: hirebase %s (7 days, cost $0)", label, "?" if value is None else int(value))
        except TregError as e:
            if e.status in (401, 403):
                raise
            failed += 1
            LOG.warning("source failed for %s: %s", label, e)
    return failed
