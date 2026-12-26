"""Run logging: terminal and logs/run-DATE.log, secrets masked, 14 days kept."""
import logging
import re
import sys
from datetime import date, timedelta

from src.db import IST

KEEP_DAYS = 14
ROOT = logging.getLogger("jobsearch")
ROOT.addHandler(logging.NullHandler())
ROOT.propagate = False
SECRETS = set()

def get(step):
    return logging.getLogger(f"jobsearch.{step}")

class Masked(logging.Formatter):
    def format(self, record):
        record.step = record.name.rsplit(".", 1)[-1]
        text = super().format(record)  # includes any traceback
        for secret in SECRETS:
            text = text.replace(secret, "***")
        return re.sub(r"Bearer \S+", "Bearer ***", text)

def mask(*values):
    SECRETS.update(v for v in values if v and len(v) >= 6)

def setup(root, now, verbose=False, secrets=()):
    close()
    mask(*secrets)
    folder = root / "logs"
    folder.mkdir(exist_ok=True)
    today = now.astimezone(IST).date()
    for old in folder.glob("run-*.log"):
        try:
            if date.fromisoformat(old.stem[4:]) <= today - timedelta(days=KEEP_DAYS):
                old.unlink()
        except ValueError:
            pass
    path = folder / f"run-{today}.log"
    formatter = Masked("%(asctime)s %(levelname)s %(step)s %(message)s", "%Y-%m-%d %H:%M:%S")
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(path)):  # both flush every line
        handler.setFormatter(formatter)
        ROOT.addHandler(handler)
    ROOT.setLevel(logging.DEBUG if verbose else logging.INFO)
    return path

def close():
    for handler in list(ROOT.handlers):
        if not isinstance(handler, logging.NullHandler):
            ROOT.removeHandler(handler)
            handler.close()
