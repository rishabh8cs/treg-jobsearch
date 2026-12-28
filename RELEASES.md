# Release log

Commit by commit, newest first. All of these are merged into `main`.

## 630a901 (2026-12-28): Faster daily run, start notice, progress logs
- Hirebase jobs are no longer checked for closure: its feed covers all of Hirebase and delayed the run by 1h43m.
- A short mail is sent when a run starts.
- The log shows the step (1/5 to 5/5) and counts within it.
- Files: `src/run_daily.py`, `src/hirebase.py`, `src/mailer.py`, `src/treg.py`, `src/score.py`, `src/analyze.py`, docs and tests.

## 68bbcc8 (2026-12-27): README and release log
- README describes job numbers and `tailor <number>`.
- This release log is committed in the commit after it.

## 2055c73 (2026-12-27): Job numbers and Gurugram first
- Each job in the digest has a number.
- `python -m src.show <number>` prints the saved posting.
- Order: Gurugram, then Delhi NCR, then other places. Applies to the digest, fetching and scoring.
- Files: `src/show.py` (new), `src/digest.py`, `src/filters.py`, `src/score.py`, `src/analyze.py`, docs and tests.

## 81cea61 (2026-12-27): More search terms, fresher jobs, lower limit
- 8 extra LinkedIn search terms, 100 descriptions per run, matching titles first.
- Jobs posted more than 3 days ago are left out.
- Cloudflare limit lowered from 9,000 to 3,500 neurons a day.
- Jobs with ML in the title are listed last. None are excluded.
- Files: `src/titles.py`, `src/normalize.py`, `src/run_daily.py`, `src/score.py`, `src/filters.py`, `src/db.py`, `src/digest.py`, source modules, docs and tests.

## da78ed0 (2026-12-27): Architecture diagram update
- The diagram shows the free LinkedIn search and the AI-first order.
- Files: `docs/architecture.svg`.

## eb8e879 (2026-12-27): Workable, data engineer roles, free LinkedIn search
- Added Workable boards.
- Every Data Engineer title is kept. AI roles rank ahead of data roles.
- Free LinkedIn search, with the paid Treg search as backup. The free tool lives in `vendor/`, which is not committed.
- Hirebase buys AI titles first.
- Files: `src/local_linkedin.py` (new), `src/boards.py`, `src/hirebase.py`, `src/search.py`, `src/score.py` and others, with tests.

## 1af140d (2026-12-26): README and architecture diagram
- Rewrote the README and added `docs/architecture.svg`.

## aa9780a (2026-12-26): First version
- Daily AI job search for India: LinkedIn, Hirebase and company job boards.
- Scores jobs with Cloudflare models and emails a digest.
- Private settings, profile and job data are kept out of git.

## Related: resume tailoring (`ai-job-search` repository)

### fb4f44b (2026-12-27): Fuller tailoring
- `tailor` uses Claude Opus and writes from the whole profile under the project's CV rules, with a fit check and a second review.
- Headline follows the job title, without team suffixes or "in production".
- Employers, dates, education, languages and certifications are fixed by Python. About 60,000 tokens per resume.
- Pushed and merged into `master`.

### 46d46bd (2026-12-27): README
- Describes how `/tailor` works.
- Pushed and merged into `master`.

### b9dc2df (2026-12-27): Script-based tailoring
- `tools/tailor.py` and the `tailor <number>` terminal command: Python does the loading, checks and PDF, Claude only rewrites and reviews.
- `/tailor` runs that script. README lists it.
- Also saves the profile, CV variants, cover letters, contacts list and LinkedIn search skill.
- Pushed and merged into `master`.

### 532c583 (2026-12-27): `/tailor` command
- First version of `/tailor <job number>`, using the full `/apply` steps.
- Pushed and merged into `master`.
