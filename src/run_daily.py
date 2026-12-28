"""Daily run: python -m src.run_daily [--dry-run]. Never applies; the only message is the digest to its owner."""
import argparse
import sys
import time
from datetime import datetime, timezone

from src import (analyze, boards, config, counts, digest, expiry, hirebase, local_linkedin, log, mailer, profile,
                 score, search, titles)
from src.cloudflare import Cloudflare
from src.db import IST, NEURON_DAY, TREG_DAY, TREG_MONTH, BudgetExceeded, Db
from src.net import transport
from src.treg import Treg, TregError

def read_secrets():
    return config.treg_token(), config.cloudflare_token(), config.account_id()

RUN = log.get("run")
SEARCH, FILTER, SAVE, SPEND = (log.get(n) for n in ("search", "filter", "save", "spend"))
MAIL = log.get("mail")

def report_spend(db):
    day, month, neurons = db.spent("treg"), db.spent("treg", month=True), db.spent("neurons")
    SPEND.info("Treg today $%.4f of $%.2f, month $%.4f of $%.2f", day / 1e6, TREG_DAY / 1e6, month / 1e6, TREG_MONTH / 1e6)
    SPEND.info("neurons today %.0f of %d", neurons, NEURON_DAY)
    for name, used, cap in (("Treg daily", day, TREG_DAY), ("Treg monthly", month, TREG_MONTH),
                            ("neuron daily", neurons, NEURON_DAY)):
        if used >= 0.8 * cap:
            SPEND.warning("%s cap is close: %d%% used", name, 100 * used / cap)

def switched(free):
    return [f"LinkedIn switched to paid Treg: {free.off}"] if free and free.off else []

def extra_searches(db, free):
    """One page per extra term, free tool only: it is not worth paying Treg for. Returns (found, new)."""
    found_total, added = 0, 0
    for term, role in titles.EXTRA_SEARCHES.items():
        for location in search.LOCATIONS:
            rows = free.search(term, location, pages=1) if free else None
            if rows is None:
                continue
            found = search.as_jobs(rows)
            found_total += len(found)
            added += search.ingest(db, found, role, search.ROLES.index(role))
            SEARCH.info("free %s @ %s: found %d", term, location.split(",")[0], len(found))
    return found_total, added

def linkedin(db, treg, problems, free=None):
    found_total, added = 0, 0
    for rank, role in enumerate(search.ROLES):
        for location in search.LOCATIONS:
            try:
                found = search.find(treg, role, location, free=free)
                found_total += len(found)
                added += search.ingest(db, found, role, rank)
            except TregError as e:
                if e.status in (401, 403):
                    raise
                SEARCH.warning("source failed for %s @ %s: %s", role, location.split(",")[0], e)
                problems.append(f"Treg search failed for {role}: {e}")
    found, new = extra_searches(db, free)
    score.fetch_details(db, treg, free=free)
    return found_total + found, added + new

def collect(db, treg, settings, which):
    """Run each source; one failing does not stop the next. Returns (problems, expired, stats per source)."""
    problems, expired, stats = [], [], {}
    steps = []
    free = local_linkedin.load(settings) if which == "all" else None
    if settings.get("watchlist"):
        steps.append(("watchlist", lambda: boards.collect(db, treg, settings["watchlist"])))
    if settings.get("hirebase_limit"):
        steps.append(("hirebase", lambda: hirebase.collect(db, treg, settings["hirebase_limit"])))
    if which == "all":
        steps.append(("linkedin", lambda: linkedin(db, treg, problems, free)))
    try:
        for number, (name, step) in enumerate(steps, 1):
            RUN.info("source %d/%d: %s", number, len(steps), name)
            before = db.spent("treg")
            try:
                found, new = step()
                stats[name] = (found, new, db.spent("treg") - before)
            except BudgetExceeded as e:
                SPEND.warning("%s stopped: %s", name, e)
                problems.append(f"{name} stopped: {e}")
                stats[name] = ("?", "?", db.spent("treg") - before)
            except TregError as e:
                if e.status in (401, 403):
                    raise
                SEARCH.warning("source failed: %s: %s", name, e)
                problems.append(f"{name} failed: {e}")
        RUN.info("step 2/5 check for closed jobs")
        if which == "all":
            try:
                expired = expiry.recheck(db, treg, free=free)
            except (BudgetExceeded, TregError) as e:
                if getattr(e, "status", None) in (401, 403):
                    raise
                log.get("expiry").warning("linkedin expiry check skipped: %s", e)
        log.get("expiry").info("newly expired: %d", len(expired))
    except TregError as e:
        SEARCH.warning("Treg refused the run, sources skipped: %s", e)
        problems.append(f"Treg refused the run, check the treg-agent-token Keychain item: {e}")
    problems += switched(free)
    return problems, expired, stats

def dry_run(root, clock, secrets, treg_transport):
    token = config.treg_token() if secrets is read_secrets else secrets()[0]
    log.mask(token)
    failed = counts.run(Treg(Db(":memory:", clock), token, treg_transport, free_only=True))
    path = root / "data" / "jobs.db"
    report_spend(Db(path if path.exists() else ":memory:", clock))
    return 1 if failed else 0

def notify_start(settings, account, cf_transport, email_token, clock):
    """A short mail so the owner knows the run began. A failure never stops the run."""
    if not settings.get("email"):
        return
    now = clock().astimezone(IST)
    text = (f"The job search started at {now:%H:%M} IST.\n\n"
            f"Follow it on your Mac:\ntail -f ~/treg-jobsearch/logs/run-{now:%Y-%m-%d}.log\n")
    try:
        token = email_token()
        log.mask(token)
        state = mailer.send(token, account, cf_transport, settings["email"], f"Job search started {now:%H:%M}", text=text)
        MAIL.info("start notice accepted by Cloudflare: %s", state)
    except (config.MissingSecret, mailer.MailError) as e:
        MAIL.warning("start notice not emailed: %s", e)

def daily(args, root, clock, secrets, treg_transport, cf_transport, notify, email_token):
    treg_token, cf_token, account = secrets()
    log.mask(treg_token, cf_token)
    (root / "data").mkdir(exist_ok=True)
    db = Db(root / "data" / "jobs.db", clock)
    start = db.now()
    settings = config.load(root)
    limit = None if args.treg_limit is None else round(args.treg_limit * 1_000_000)
    treg = Treg(db, treg_token, treg_transport, run_limit=limit)
    notify_start(settings, account, cf_transport, email_token, clock)
    RUN.info("step 1/5 search and fetch job details")
    problems, expired, stats = collect(db, treg, settings, args.sources)
    added = sum(new for _, new, _ in stats.values() if new != "?")
    for name, (found, new, cost) in stats.items():
        SEARCH.info("source %s: found %s, new %s, cost $%.4f", name, found, new, cost / 1e6)
    FILTER.info("duplicates removed: %d", sum(f - n for f, n, _ in stats.values() if f != "?"))
    rejected = db.con.execute("select reject_reason, count(*) from jobs where status='rejected' and last_checked>=?"
                              " group by 1", (start,)).fetchall()
    FILTER.info("rejected this run: %s", "; ".join(f"{r} {n}" for r, n in rejected) or "none")
    SAVE.info("new jobs saved: %d", added)
    scored = []
    try:
        RUN.info("step 3/5 score jobs")
        facts = profile.load(root / "profile.md")
        cf = Cloudflare(db, cf_token, account, cf_transport)
        scored = score.score_pending(db, cf, facts)
        RUN.info("step 4/5 analyse top jobs")
        analyze.run(db, cf, facts)
    except (profile.EmptyProfile, FileNotFoundError) as e:
        RUN.warning("scoring skipped: %s", type(e).__name__)
        problems.append(f"Nothing scored: {e}")
    RUN.info("step 5/5 write and email the digest")
    date = db.day()
    path = root / "data" / f"digest-{db.clock().astimezone(IST):%Y-%m-%d_%H%M}.md"
    path.write_text(digest.render(db, date, problems, expired, stats))
    SAVE.info("digest written: %s", path)
    report_spend(db)
    message = f"{len(scored)} jobs scored, {len(problems)} problems. See {path.name}"
    if settings.get("email"):
        try:
            token = email_token()
            log.mask(token)
            state = mailer.send(token, account, cf_transport, settings["email"], f"Jobs for {date}", path)
            MAIL.info("digest accepted by Cloudflare: %s", state)
        except (config.MissingSecret, mailer.MailError) as e:
            MAIL.warning("digest not emailed: %s", e)
            problems.append("email failed")
            message = f"Digest email failed. See {path.name}"
    notify(message)
    return (1 if problems else 0), f"{added} new, {len(scored)} scored, {len(problems)} problems"

def main(argv=None, root=config.ROOT, clock=lambda: datetime.now(timezone.utc), treg_transport=transport,
         cf_transport=transport, secrets=read_secrets, notify=digest.notify, email_token=config.email_token):
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="free calls only, writes only the log")
    parser.add_argument("--verbose", action="store_true", help="per-job detail")
    parser.add_argument("--sources", choices=["all", "new"], default="all", help="new: skip LinkedIn")
    parser.add_argument("--treg-limit", type=float, help="hard stop in USD for this run")
    args = parser.parse_args(argv)
    log.setup(root, clock(), args.verbose)
    started = time.monotonic()
    try:
        RUN.info("start%s", " (dry run, free calls only)" if args.dry_run else "")
        if args.dry_run:
            code, summary = dry_run(root, clock, secrets, treg_transport), "free counts only"
        else:
            code, summary = daily(args, root, clock, secrets, treg_transport, cf_transport, notify, email_token)
        RUN.info("finished in %.1fs: %s", time.monotonic() - started, summary)
        return code
    except KeyboardInterrupt:
        RUN.warning("stopped by user after %.1fs", time.monotonic() - started)
        return 130
    except Exception:
        RUN.exception("failed after %.1fs", time.monotonic() - started)
        return 1
    finally:
        log.close()

if __name__ == "__main__":
    sys.exit(main())
