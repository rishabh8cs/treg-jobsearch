"""Turn jobs from any source into one shape, and store them once."""
import html
import re

from src import filters
from src.titles import GROUPS, ROLES

RANK = {"board": 0, "hirebase": 1, "linkedin": 2}  # lower is the better apply link
DATA_ENGINEER = r"\bdata engineer(s|ing)?\b"
ENGINEERING = {"engineer", "engineers", "engineering", "developer", "scientist", "architect", "sde", "swe", "mts"}

def words(text):
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))

def role(title):
    """The role a title counts towards, or None. Whole words; most specific group first."""
    have, plain = words(title), " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))
    if not have & ENGINEERING:
        return None
    if {"applied", "ai", "engineer"} <= have:
        return "Applied AI Engineer"
    if re.search(r"\b(ai|ml|machine learning) (engineer|developer)", plain):
        return "AI Engineer"  # said outright, so a data team or domain in the title does not lower it
    if re.search(r"\bdata (engineer|engineering|platform)", plain):  # "AI" and "data" far apart do not count
        singular = {"engineer" if w in ("engineers", "engineering") else w for w in have}
        if any(words(t) <= singular for t in GROUPS["AI Data Engineer"]):
            return "AI Data Engineer"
    if re.search(DATA_ENGINEER, plain) or any(words(t) <= have for t in ("Big Data", "Spark", "Data Platform Engineer", "Kafka Engineer")):
        return "Data Engineer"
    if any(words(t) <= have for t in GROUPS["AI Engineer"]):
        return "AI Engineer"
    return None

def india(location):
    """'City, India' or 'India' when the text names an Indian place, else None."""
    text = f" {re.sub(r'[^a-z]+', ' ', (location or '').lower())} "
    for name in sorted(filters.CITIES, key=len, reverse=True):
        if f" {re.sub(r'[^a-z]+', ' ', name)} " in text:
            return f"{filters.ALIASES.get(name, name).title()}, India"
    return "India" if " india " in text else None

def text(markup):
    """Plain text from HTML that may itself be escaped."""
    plain = re.sub(r"<[^>]*>", " ", html.unescape(markup or ""))
    return " ".join(html.unescape(plain).split())

def key(job):
    return filters.dedupe_key(job["company"], job["title"], job["location"])

def find(db, job):
    return db.con.execute("select * from jobs where dedupe_key=?", (key(job),)).fetchone()

def upsert(db, job):
    """Insert a new job (True), or improve the stored one. Scores and statuses are never changed."""
    rank, old = RANK[job["source"]], find(db, job)
    if old is None:
        db.con.execute(
            "insert into jobs(source,source_id,board,link_rank,dedupe_key,role,role_rank,title,company,location,city,ncr,"
            "url,description,status,reject_reason,first_seen,last_checked,posted_at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job["source"], job["source_id"], job["board"], rank, key(job), job["role"], ROLES.index(job["role"]),
             job["title"], job["company"], job["location"], filters.city(job["location"]),
             filters.is_ncr(job["location"]), job["url"], job["description"],
             "rejected" if job["reason"] else "pending", job["reason"], db.now(), db.now(), job.get("posted")))
        return True
    reopen = old["expired_at"] and job["source"] != "linkedin"  # it is listed again
    if reopen:
        db.con.execute("update jobs set expired_at=null, last_checked=? where id=?", (db.now(), old["id"]))
    if reopen or rank < old["link_rank"]:
        db.con.execute("update jobs set source=?, source_id=?, board=?, url=?, link_rank=? where id=?",
                       (job["source"], job["source_id"], job["board"], job["url"], rank, old["id"]))
    if old["status"] == "new" and job["description"]:
        db.con.execute("update jobs set description=?, status=?, reject_reason=? where id=?",
                       (job["description"], "rejected" if job["reason"] else "pending", job["reason"], old["id"]))
    return False
