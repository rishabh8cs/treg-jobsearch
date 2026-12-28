"""Markdown digest and Mac notification. Job text is escaped: it is not ours."""
import json
import re
import subprocess
from urllib.parse import urlsplit

from src import filters
from src.db import NEURON_DAY

def safe(text):
    return " ".join(re.sub(r"[\[\]<>()`*_#|!]", " ", str(text)).split())

def link(url):
    """Any https link made of plain URL characters: job sources are many, their text is not trusted."""
    if re.fullmatch(r"https://[A-Za-z0-9\-._~:/?#=&%+,;]+", url or "") and urlsplit(url).hostname:
        return url
    return "no link"

def is_ml(title):
    """An ML job by its title. Data engineering titles that mention ML are not."""
    plain = " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))
    return bool(re.search(r"\b(ml|mle|mlops|machine learning)\b", plain)) and not re.search(r"\bdata (ml )?engineer", plain)

def render(db, date, problems, expired, sources=None):
    lines = [f"# Jobs for {date}", ""]
    lines += [f"**Problem:** {safe(p)}" for p in problems]
    jobs = db.con.execute("select jobs.*, analysis.data from jobs left join analysis on job_id=jobs.id"
                          " where status='scored' and expired_at is null and substr(scored_at,1,10)=?"
                          " order by role_rank, match_score desc, ai_score desc", (db.day("neurons"),)).fetchall()
    role = None
    # Gurugram, then NCR, then elsewhere; ML after all of them. Within a place the role order stays.
    for job in sorted(jobs, key=lambda job: (is_ml(job["title"]), filters.tier(job["location"]))):
        heading = "ML roles" if is_ml(job["title"]) else filters.TIERS[filters.tier(job["location"])]
        if heading != role:
            role = heading
            lines += ["", f"## {role}"]
        lines.append(f"- #{job['id']} **{safe(job['title'])}**, {safe(job['company'])}, {safe(job['location'])}"
                     f"{' (NCR)' if job['ncr'] else ''}: match {job['match_score']:.1f}/4,"
                     f" AI transition {job['ai_score']:.1f}/4, via {job['source']}. Apply: {link(job['url'])}")
        data = json.loads(job["data"]) if job["data"] else {}
        if "fit" in data:
            skills = [f"{s['skill']} (from: {s['profile_quote']})" for s in data["transferable_skills"]]
            lines.append(f"  - Fit: {safe(data['fit'])}")
            for label, values in (("Missing", data["missing_skills"]), ("Transferable", skills),
                                  ("Interview gaps", data["interview_gaps"])):
                lines.append(f"  - {label}: {safe('; '.join(values) or 'none')}")
    if not jobs:
        lines += ["", "No newly scored jobs."]
    if expired:
        lines += ["", "## Expired"] + [f"- {safe(j['title'])}, {safe(j['company'])}" for j in expired]
    waiting = db.con.execute("select count(*) from jobs where status in ('new','pending') and expired_at is null").fetchone()[0]
    rejected = db.con.execute("select reject_reason, count(*) from jobs where status='rejected' group by 1").fetchall()
    if sources:
        lines += ["", "## Sources this run"]
        lines += [f"- {name}: found {found}, new {new}, cost ${cost / 1e6:.4f}"
                  for name, (found, new, cost) in sources.items()]
    lines += ["", "## Run", f"- Waiting for next run: {waiting}"]
    lines += [f"- Rejected, {safe(reason)}: {count}" for reason, count in rejected]
    lines += [f"- Treg today: ${db.spent('treg') / 1e6:.4f}, this month: ${db.spent('treg', month=True) / 1e6:.4f}",
              f"- Neurons today: {db.spent('neurons'):.0f} of {NEURON_DAY}"]
    return "\n".join(lines) + "\n"

def notify(message):
    subprocess.run(["osascript", "-e", "on run argv", "-e",
                    'display notification (item 1 of argv) with title "Job search"', "-e", "end run", message],
                   check=False)
