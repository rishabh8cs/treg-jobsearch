# Daily India AI job search

Finds AI and data engineering jobs in India (Gurgaon/NCR first), scores them against your profile and emails you a digest. It never applies to a job.

## Run

```sh
cd treg-jobsearch && .venv/bin/python -m src.run_daily
```

It runs only when you start it. Nothing is scheduled.

| Option | What it does |
|---|---|
| `--dry-run` | Free job counts only. Writes a log, no jobs, digest or email. |
| `--verbose` | One log line per job. |
| `--sources new` | Skips LinkedIn. |
| `--treg-limit 0.10` | Hard stop in USD for this run. |

## Where to look

| What | Where |
|---|---|
| Jobs to apply for | Your email, or `data/digest-DATE_HHMM.md` |
| Run log (kept 14 days) | `logs/run-DATE.log` |
| All jobs, including rejected ones and why | `data/jobs.db` |

The digest lists jobs scored that day, best match first under each role. Scores run from 0 to 4: **match** is how well you fit, **AI transition** is how far the job moves you into AI work.

## Architecture

```text
 Company job boards        Hirebase                 LinkedIn
 free (boards.py)          paid (hirebase.py)       paid (search.py, score.py)
        |                        |                        |
        +------------------------+------------------------+
                                 |
                      Treg API (treg.py)
                      allowed tools only, spend caps
                                 |
                      Filter and dedupe (filters.py, normalize.py)
                      India, no service firms, company + title + city
                                 |
                      Expiry check (expiry.py, hirebase.py, boards.py)
                                 |
                      SQLite data/jobs.db (db.py)
                      jobs, scores, spend
                                 |
   profile.md ------> Score every waiting job: Cloudflare Clef (score.py)
   (private lines                |
    withheld)         Explain top 5 per role: Cloudflare Llama (analyze.py)
                                 |
                      Digest file (digest.py)
                                 |
                    +------------+------------+
                    |                         |
          Email to one address          Mac notification
          Cloudflare (mailer.py)
```

`run_daily.py` runs the steps in order: company boards, Hirebase, LinkedIn, expiry checks, scoring, analysis, digest, email. A failed source is logged and the others still run.

### How each part works

- **Company boards:** the companies in `config.yaml`. Only India jobs with a matching engineering title are kept.
- **Hirebase:** up to `hirebase_limit` jobs a run at $0.00175 each. After the first run it asks only for jobs added since the last one.
- **LinkedIn:** searches AI Engineer, Applied AI Engineer, AI Data Engineer and Senior Data Engineer.
- **Dedupe:** one row per company, title and city. The company's own link replaces a LinkedIn link.
- **Scoring:** Clef answers two separate questions per job. Llama adds missing skills, transferable skills, fit and interview gaps, and never changes a score.

## Setup

1. Python 3.12, then `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
2. `cp profile.example.md profile.md` and fill it in.
3. `cp config.example.yaml config.yaml` and edit it (not in git):

```yaml
cloudflare_account_id: "YOUR_ACCOUNT_ID"
hirebase_limit: 50
email:
  from: jobs@your-domain.com
  to: you@example.com
watchlist:
  - {name: Databricks, ats: greenhouse, board: databricks}
```

`ats` is `greenhouse`, `lever`, `ashby` or `smartrecruiters`. `board` is the company's name in its careers page URL.

4. Save three secrets in the macOS Keychain. Each command prompts for the value, so it stays out of your shell history (zsh):

```sh
read -rs "T?Treg token: " && [ -n "$T" ] && security add-generic-password -U -a "$USER" -s treg-agent-token -w "$T"; unset T
read -rs "T?Cloudflare Workers AI token: " && [ -n "$T" ] && security add-generic-password -U -a "$USER" -s cloudflare-ai-token -w "$T"; unset T
read -rs "T?Cloudflare Email Sending token: " && [ -n "$T" ] && security add-generic-password -U -a "$USER" -s cloudflare-email-token -w "$T"; unset T
```

5. In Cloudflare, onboard your domain under Email Sending, and verify your address under Email Routing > Destination Addresses.

## Limits and privacy

- Treg spend stops at $0.25 a day and $5 a month (India time).
- Cloudflare models stop at 9,000 neurons a day (UTC). Unscored jobs wait for the next run.
- Resume, phone and salary are never sent to Treg or Cloudflare. The digest, including quoted profile lines, is emailed through Cloudflare.
- Job text is treated as data, never as instructions.
- Lever and SmartRecruiters boards are read only up to 100 jobs; the log warns when one is cut off.
- Hirebase jobs beyond the limit are not fetched later.

## Development

```sh
.venv/bin/python -m unittest
```
