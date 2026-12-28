<div align="center">

# Daily India AI Job Search

**One command finds AI and data engineering jobs in India, scores them against your skills and emails you a shortlist.**

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Platform: macOS](https://img.shields.io/badge/Platform-macOS-000000?logo=apple&logoColor=white)
![Scoring: Cloudflare Workers AI](https://img.shields.io/badge/Scoring-Cloudflare_Workers_AI-F38020?logo=cloudflare&logoColor=white)
![Dependencies: PyYAML only](https://img.shields.io/badge/Dependencies-PyYAML_only-2ea44f)

[Quick start](#quick-start) •
[Output](#what-you-get) •
[How it works](#how-it-works) •
[Configuration](#configuration) •
[Privacy](#privacy-and-safety) •
[Troubleshooting](#troubleshooting)

</div>

---

## Why

Checking many job sites every day is slow, and most listings are a poor fit. This project does the searching and the first filtering, so you only read and apply.

- **Three kinds of source:** company job boards, Hirebase and LinkedIn.
- **Gurugram first**, then Delhi NCR, then other places. Within each place, AI roles before data engineering roles.
- **Two separate scores:** how well you fit, and how far the job moves you into AI work.
- **Grounded analysis:** missing skills, transferable skills and interview gaps, based only on your profile and the job text.
- **No auto-apply:** you stay in control of every application.

## Quick start

You need macOS, Python 3.12, a [Treg](https://treg.to) account and a Cloudflare account with a domain.

```sh
git clone https://github.com/rishabh8cs/treg-jobsearch.git
cd treg-jobsearch
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp config.example.yaml config.yaml
cp profile.example.md profile.md
```

Then edit both files, save your three tokens in the macOS Keychain, and check your Treg token and job counts with a free run (it does not test Cloudflare or email):

```sh
.venv/bin/python -m src.run_daily --dry-run
```

Start the real search. This spends Treg credit.

```sh
.venv/bin/python -m src.run_daily
```

It runs only when you start it. Nothing is scheduled.

## What you get

An email with the digest, the same file on your Mac, and a notification. The digest lists jobs scored that day (UTC), grouped by role, best match first, so a second run on the same day repeats them. This example is made up:

```markdown
## AI Engineer
- **AI Engineer**, Example Corp, Gurugram, India (NCR): match 3.1, AI transition 3.4, via board. Apply: https://example.com/jobs/1
  - Fit: Strong data pipeline background, limited LLM production work.
  - Missing: vector databases
  - Transferable: Python from: built batch data pipelines
  - Interview gaps: retrieval evaluation
```

| Score (0 to 4) | Meaning |
|---|---|
| **match** | How well the job fits your profile |
| **AI transition** | How far the job moves you into AI work |

| Looking for | Location |
|---|---|
| Jobs to apply for | Your email, or `data/digest-DATE_HHMM.md` |
| Run log, kept 14 days | `logs/run-DATE.log` |
| All jobs, including rejected ones and why | `data/jobs.db` |

## How it works

<div align="center">
  <img src="docs/architecture.svg" alt="Architecture: job sources pass through Treg, are filtered and stored on the Mac, scored on Cloudflare, then delivered as a digest" width="900">
</div>

1. **Collect.** Read company boards for free, buy new jobs from Hirebase, and search LinkedIn. Job calls go through Treg, except LinkedIn when the free tool is set up (below).
2. **Clean.** Keep India jobs, drop service and consulting firms, and keep one row per company, title and city. The company's own apply link replaces a LinkedIn link.
3. **Check expiry.** Mark company-board and LinkedIn postings that have closed. Hirebase jobs are not checked: its closed-jobs feed covers all of Hirebase and takes hours to read.
4. **Score.** Cloudflare Clef answers two separate questions for every waiting job.
5. **Explain.** Llama analyses the top 5 new jobs per role. It never changes a score.
6. **Deliver.** Write the digest, email it and show a notification.

A short mail is also sent when a run starts. To follow a run: `tail -f logs/run-$(date +%F).log`. The log shows the step (1/5 to 5/5) and counts within it.

A failed source is logged and the others still run.

Roles searched, in order: AI Engineer, Applied AI Engineer, AI Data Engineer, Data Engineer. With the free LinkedIn tool, extra terms (GenAI, RAG, PySpark, Lead, Staff, Data Platform, Big Data, Kafka) are searched too, one page each. Jobs with a matching title are fetched and scored first. Jobs posted more than 3 days ago are left out (`MAX_AGE_DAYS`); without a date, the day first seen counts. Gurugram jobs come first, then the rest of Delhi NCR, then other places, both in the digest and when fetching and scoring. Jobs with ML in the title are listed last in the digest. Each job has a number; `python -m src.show 214` prints its saved posting. This is also the priority order; Gurgaon/NCR comes first within each role. Hirebase and company boards also match related titles such as LLM, RAG, GenAI and Data Platform Engineer.

## Usage

| Option | What it does |
|---|---|
| `--dry-run` | Free Hirebase job counts only. Writes a log, but no jobs, digest or email. |
| `--verbose` | Logs one line per job. |
| `--sources new` | Skips LinkedIn. |
| `--treg-limit 0.10` | Hard stop in USD for this run. |

## Tailor a resume for a job

Each digest line starts with a job number, such as `#259`. In a terminal, from any folder:

```bash
tailor 259
```

This uses the separate, private `ai-job-search` project on the same Mac. It reads the saved posting from this project, calls Claude to rewrite and review, and saves the PDF to `~/Downloads/tailored-resumes/`. Nothing is sent or applied.

Changes are logged in [RELEASES.md](RELEASES.md).

## Configuration

`config.yaml` holds your settings and is ignored by git.

```yaml
cloudflare_account_id: "YOUR_ACCOUNT_ID"
hirebase_limit: 50          # jobs bought per run; 0 turns Hirebase off
email:
  from: jobs@your-domain.example
  to: you@example.com
watchlist:
  - {name: "Databricks", ats: greenhouse, board: databricks}
```

| Watchlist key | Meaning |
|---|---|
| `ats` | `greenhouse`, `lever`, `ashby`, `smartrecruiters` or `workable` |
| `board` | The company's name in its careers page URL |

### Free LinkedIn search (optional)

With [bun](https://bun.sh) installed, `linkedin_free` in `config.yaml` makes LinkedIn search and job details use a local tool instead of paid Treg calls. The tool is not in this repo: copy `src/` and `package.json` of the `linkedin-search` CLI (MIT, from ai-job-search) into `vendor/linkedin-search/`. Use full paths, so a scheduled run finds them.

Treg is used when the tool gives no usable answer. After its first failure the tool stays off for the rest of the run, and the digest says so. It reads LinkedIn's public pages from your own machine. LinkedIn's terms forbid automated access and it may block you.

`profile.md` has four sections: Skills, Production experience, Project experience and Learning. Scores are only as good as this file. Do not put your name, phone, email or salary in it.

For email, onboard your domain under **Email Sending** in Cloudflare, then verify your address under **Email Routing > Destination Addresses**.

## Privacy and safety

- It never applies to a job. The only message it sends is your digest, to the one address in `config.yaml`.
- Resume, phone and salary are never sent to Treg or Cloudflare.
- The digest, including quoted profile lines, is emailed through Cloudflare.
- Job text is treated as data, never as instructions.
- `config.yaml`, `profile.md`, `data/` and `logs/` are ignored by git. They exist only on your machine, so back them up yourself.

## Troubleshooting

| You see | What to do |
|---|---|
| `treg daily stop` | The daily spend cap is reached. Run again after midnight IST. |
| `neurons daily stop` | The model limit is reached. Run again after 05:30 IST. |
| `listing cut off at 100` | Expected for large Lever or SmartRecruiters boards. |
| `digest not emailed` | Read the reason on that log line. The digest is still in `data/`. |
| No email and no error | Check spam, then the Email Sending activity log in Cloudflare. |

## Development

```sh
.venv/bin/python -m unittest
```

| Path | Contents |
|---|---|
| `src/run_daily.py` | Entry point and step order |
| `src/boards.py`, `hirebase.py`, `search.py` | Job sources |
| `src/normalize.py`, `filters.py`, `titles.py` | Cleaning, dedupe and role matching |
| `src/score.py`, `analyze.py`, `profile.py` | Scoring and analysis |
| `src/treg.py`, `cloudflare.py`, `db.py` | API clients, spend caps and storage |
| `src/digest.py`, `mailer.py`, `log.py` | Output |
| `tests/` | Tests that run offline with fake services |

## License

No license is granted. This is a private project.
