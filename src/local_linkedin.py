"""Free LinkedIn search and details through vendor/linkedin-search. None means: ask Treg."""
import json
import os
import subprocess
import time
from pathlib import Path

from src import filters, log

LOG = log.get("linkedin")
PAGES, PAGE_SIZE, PAUSE, TIMEOUT = 3, 10, 2.5, 20
STATES = {"open": "LISTED", "closed": "CLOSED"}  # anything else is not the posting saying so

class LocalLinkedin:
    def __init__(self, bun, cli, runner=subprocess.run, pause=time.sleep):
        self.command, self.cwd = [bun, "run", cli], str(Path(cli).parent)
        self.runner, self.pause = runner, pause
        self.off = None  # why the tool was turned off for the rest of the run
        self.calls = 0

    def run(self, *args):
        if self.off:
            return None
        if self.calls:
            self.pause(PAUSE)
        self.calls += 1
        try:
            done = self.runner(self.command + list(args), capture_output=True, text=True, timeout=TIMEOUT,
                               cwd=self.cwd, env={k: os.environ.get(k, "") for k in ("HOME", "PATH")})
            if done.returncode == 0:
                return json.loads(done.stdout)
            error = json.loads(done.stderr.strip().splitlines()[-1])
            if error.get("code") == "NOT_FOUND":
                return None
            reason = str(error.get("error"))[:200]
        except (OSError, ValueError, IndexError, AttributeError, subprocess.SubprocessError) as e:
            reason = type(e).__name__
        # the first failure may be a block: do not keep asking LinkedIn
        self.off = reason
        LOG.warning("free tool turned off for this run: %s", reason)
        return None

    def search(self, role, location, pages=PAGES):
        """Rows of (id, title, company, location, url, date) from the last few days, or None."""
        rows = {}
        for page in range(1, pages + 1):
            answer = self.run("search", "--query", role, "--location", location, "--jobage", str(filters.MAX_AGE_DAYS), "--page", str(page))
            if answer is None:
                return None
            cards = answer.get("results") or []
            for c in cards:
                rows.setdefault(c.get("id"), tuple(c.get(k) for k in ("id", "title", "company", "location", "url", "date")))
            if len(cards) < PAGE_SIZE:
                break
        return list(rows.values()) or None

    def detail(self, job_id):
        """The parts of a harvestapi job answer that are used here, or None."""
        answer = self.run("detail", job_id) if str(job_id).isdigit() else None
        if not answer or answer.get("applyState") not in STATES or not answer.get("description"):
            return None
        listed = answer.get("industries") or ""  # one string, several industries joined by commas
        industries = []
        for name in filters.INDUSTRIES:
            start = listed.lower().find(name)
            if start >= 0:
                industries.append({"name": listed[start:start + len(name)]})
        return {"element": {"descriptionText": answer["description"], "company": {"industries": industries},
                            "jobState": STATES[answer["applyState"]]}}

def load(settings):
    """The free tool if config.yaml names it and both files exist, else None."""
    paths = settings.get("linkedin_free") or {}
    bun, cli = paths.get("bun"), paths.get("cli")
    if bun and cli and Path(bun).is_file() and Path(cli).is_file():
        return LocalLinkedin(bun, cli)
    if paths:
        LOG.warning("linkedin_free in config.yaml does not point to two files, using Treg")
    return None
