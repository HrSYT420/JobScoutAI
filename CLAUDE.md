# JobScoutAI — Claude Code Guide

## Project Purpose

A Python-based job hunting agent that scrapes multiple platforms (Freelancer.com, LinkedIn, Upwork, Google Jobs, Gmail digest) for VBA and Python automation jobs, filters them using keyword matching, uses Claude AI to rate each job across two tiers (freelance and full-time), sends the best matches by email, drafts proposals and tailored resumes, and tracks applications through a Flask web UI with analytics dashboard.

## Owner Background

- Experienced in Excel VBA automation (separate repo for VBA projects)
- Beginner Python coder who relies heavily on Claude Code
- Familiar with architecture, QA, documentation and project management
- Not yet comfortable writing Python from scratch independently

## Project Structure

```text
config/
    settings.py               — keywords, budget range, filter terms, platforms, location
    profile.json              — skills, employment preferences, contact info, learning interests
    proposal_rules.txt        — AI proposal writing rules
    resume_content.txt        — work history and bullet points for AI resume builder
    filter_config.json        — AI filter thresholds and toggles
    notification_config.json  — per-event email notification preferences
    tag_overrides.json        — manual skip tag weight overrides
    scheduler_config.json     — auto-scheduler settings (time, enabled flag)
    job_type_rules.json       — configurable job type detection rules
    email_sources.json        — email digest sender addresses and parsers
    rating_prompt_standard.txt — customizable AI rating prompt (standard tier)
    rating_prompt_quickwin.txt — customizable AI rating prompt (quick win tier)
    profiles/                 — search profile JSON files (one per profile)
        accounting.json
        coding.json
        vba_freelance.json

job_hunter/
    scraper.py               — main pipeline: scrape, dedup, filter, rate, save, notify
    email_scraper.py         — Gmail digest scraper: reads notification emails, fetches full pages
    filter.py                — two-tier AI job rating with full-time employment track
    notifier.py              — HTML email notifications with skip reason analysis
    proposer.py              — AI proposal drafter (freelance + full-time cover letters)
    resume_builder.py        — AI-tailored resume generator (HTML output)
    sources.py               — scraper registry and SOURCE_TAGS badge definitions
    jobspy_scraper.py        — LinkedIn, Glassdoor via JobSpy library
    indeed_scraper.py        — Indeed via ScraperAPI direct page scrape (bypasses JobSpy)
    ziprecruiter_scraper.py  — ZipRecruiter via ScraperAPI + JSON-LD extraction (bypasses JobSpy)
    google_jobs_scraper.py   — Google Jobs via ScraperAPI structured endpoint
    upwork_scraper.py        — Upwork via ScraperAPI with RSS feed fallback
    craigslist_scraper.py    — Craigslist scraper (disabled — JS-rendered page)

tracker/
    app.py                   — Flask app factory, blueprint registration, secret key
    database.py              — SQLite setup and queries
    helpers.py               — shared helper functions used across blueprints
    constants.py             — platform lists, config path constants, SOURCE_TAGS import
    scheduler.py             — APScheduler singleton (avoids circular imports)
    routes/
        tracker_routes.py    — main page routes (/, /add, /edit, /delete, /draft, /skip, etc.)
        settings_routes.py   — all /settings/* save routes (including resume content)
        control_routes.py    — control panel SSE streams, cache clear, proposer jobs
        dashboard_routes.py  — /dashboard analytics
        api_routes.py        — JSON API endpoints (/api/*)
    templates/
        base.html            — shared CSS variables, nav include, theme toggle, flash messages
        index.html           — main tracker: stat cards, applications table, Available Jobs
        dashboard.html       — analytics dashboard with 14 Chart.js charts
        settings.html        — 9-tab settings page
        control.html         — control panel with live SSE log, phase progress bar
        detail.html          — application detail page with communication timeline
        rated_jobs.html      — rated jobs review page with Apply button
        resume.html          — generated resume preview and download
        components/
            nav.html         — navigation bar (included by base.html)

docs/
    python_playbook.html     — interactive Python learning guide using project code

scripts/
    clear_cache.py           — clears seen_jobs.json and deletes jobs_*.json result files

data/                        — gitignored runtime data
    tracker.db               — SQLite database (applications, scraper_runs, skip tags, etc.)
    seen_urls.json           — URL dedup store (URL → ISO date, auto-pruned after 90 days)
    seen_jobs.json           — job-level dedup (backward compat)
    jobs_YYYY-MM-DD.json     — daily AI-rated job results (archived after 30 days)
    scraper_log.json         — legacy run log (migrated to SQLite on first API load)
    skip_analysis_*.json     — per-run skip reason breakdown (archived after 30 days)
    monthly_stats.json       — aggregated stats from archived daily files
    archive/                 — old jobs_*.json and skip_analysis_*.json files

client_secret.json           — Gmail OAuth credential (required in project root, gitignored)
gmail_token.json             — Gmail OAuth token (auto-created after first auth, gitignored)
requirements.txt             — all Python dependencies
.env                         — API keys (gitignored, never touch this file)
```

## Current Status

- **Multi-source scraper pipeline fully working end to end**
- Freelancer.com: HTML scraping with BeautifulSoup
- Gmail digest: reads notification emails from configurable senders, extracts job links, fetches full pages
- LinkedIn: working via `jobspy_scraper.py` (python-jobspy library)
- Indeed: ScraperAPI direct page scrape via `indeed_scraper.py` (bypasses JobSpy; requires key in Settings)
- ZipRecruiter: ScraperAPI direct + JSON-LD extraction via `ziprecruiter_scraper.py` (bypasses JobSpy)
- Glassdoor: supported via JobSpy
- Google Jobs: via ScraperAPI structured endpoint (`google_jobs_scraper.py`)
- Upwork: ScraperAPI page scrape with RSS feed fallback (`upwork_scraper.py`)
- Craigslist: disabled — page is JS-rendered, needs Selenium
- PeoplePerHour: commented out — Hourlies endpoint returns seller services not buyer jobs
- **Two-tier AI filtering**: Tier 1 standard jobs (budget >= $200, score >= 7), Tier 2 quick wins (budget < $200 or hourly, score >= 5)
- **Full-time employment track**: `open_to_fulltime` flag in profile.json; LinkedIn/Indeed jobs routed through a full-time rating frame with salary context
- **Multi-profile search system**: separate search profiles (config/profiles/) with independent keywords, skills, and filter terms; run individually or together from Control Panel
- **URL-level deduplication** via `data/seen_urls.json` — tracks ALL processed URLs with dates, supports `--reprocess N` flag, auto-prunes entries older than 90 days
- **Scraper run log in SQLite** (`scraper_runs` table) — legacy `scraper_log.json` auto-migrated on first API call
- **Cross-profile keyword dedup** — same keyword+source searched once even across multiple profiles (saves ScraperAPI credits)
- **Auto-archiving** — `jobs_*.json` and `skip_analysis_*.json` older than 30 days archived to `data/archive/` with monthly stats aggregation
- **Granular skip categories** — 14 specific AI skip reasons (Mobile, Java, Frontend, Cloud, AI/ML, UX, etc.) replace generic "Outside skillset"
- **Phase markers** (`== PHASE N/4 ==`) printed during scraper run for Control Panel visibility
- **notifier.py** — sends HTML email via simplegmail after each run, with skip reason analysis
- **Application tracker** — Flask web UI at <http://localhost:5001>, refactored into Flask Blueprints + Jinja2 templates
- **Job skip feature** — skip with reason tags, apply-later date, skip modal UI, mass skip
- **Apply Later section** — skipped jobs with future apply-later date resurface automatically
- **Proposal drafter** — `proposer.py` drafts freelance proposals AND full-time cover letters via Claude; available from CLI and Control Panel browser UI
- **Resume builder** — `resume_builder.py` generates tailored HTML resumes per job using `config/resume_content.txt`
- **Rated Jobs page** at `/rated-jobs` — review all AI-rated jobs with score breakdown, Apply button for skip/unrated jobs
- **Analytics dashboard** at `/dashboard` — 14 Chart.js charts: proposals over time, win rate trend, source A/B, skip reasons, bid distribution, response times, scraper daily, rejection reasons, skills gap, pipeline funnel, weekly activity, source ROI, skills demand trend, profile comparison
- **Settings UI** at `/settings` — 9 tabs: Scraper, AI Filter, Profile, Notifications, Overrides, Proposal Rules, Scheduler, Profiles, Resume
- **Control Panel** at `/control` — run scraper, clear cache, draft proposals; live SSE log with phase progress bar, heartbeat indicator, color-coded output, profile selection
- **Skip tag learning system** — weighted tags fed back into AI rating prompts
- **Tag weight overrides** — manual slider overrides with temporary/permanent options
- **Communication timeline** per application (Email / Phone / Interview / Offer / Rejection / Follow-up / Note / Other)
- **Follow-up workflow** — chained follow-up answering with "Answer All Follow-ups" button
- **Deadline countdown** for won jobs (green / orange / red)
- **Available Jobs filtering toolbar** — sort by score/budget/title, filter by source/job type/min score, live title search, "Showing X of Y" count; all client-side JS
- **Sortable table headers** on Follow-up Due, In Progress, and Apply Later sections
- **Manual Job entry form** — add any job by URL directly to Available Jobs
- **Quick Apply modal** — apply directly from Available Jobs without visiting edit page
- **Auto-scheduler** via Flask-APScheduler — configurable daily/interval run time from Settings
- **Modular scraper architecture** — `sources.py` registry; new sources added without touching scraper.py
- **ScraperAPI integration** — proxy support for Indeed, ZipRecruiter, Google Jobs; key managed in Settings UI with live test button
- **Configurable email digest sources** — add any job board that sends notification emails
- **Customizable AI rating prompts** — editable from Settings > AI Filter tab with Reset buttons
- **Skill unlock system** — won jobs automatically expand `profile.json` skills
- **Flash messages** — success/error feedback across all form submissions

## How to Run

```bash
python -m job_hunter.scraper
```

Runs the full pipeline: scrape → dedup → keyword filter → AI rating → save → email notification → summary.

```bash
python -m job_hunter.scraper --reprocess 3
```

Re-fetches URLs processed within the last 3 days (does not overwrite their seen_urls.json date).

```bash
python -m job_hunter.scraper --profile coding,vba_freelance
```

Runs only the specified search profiles.

```bash
python -m tracker.app
```

Starts the application tracker web UI at <http://localhost:5001>.

```bash
python -m job_hunter.proposer
```

Starts the interactive CLI proposal drafter.

## Pipeline Overview (scraper.py → filter.py → notifier.py)

1. `_load_seen_urls()` — loads `data/seen_urls.json` (URL→ISO-date map) for date-aware dedup
1b. Auto-prune seen_urls entries older than 90 days
1c. Archive old `jobs_*.json` and `skip_analysis_*.json` files (>30 days) to `data/archive/`
2. `scrape_email_digest(seen_urls, reprocess_days)` — Gmail inbox pipeline (configurable senders)
3. `scrape_freelancer(keyword)` — fetches HTML, parses `.JobSearchCard-item` cards
4. `scrape_linkedin(keyword)` — calls `jobspy_scraper.scrape_linkedin()`
5. `scrape_indeed(keyword)` — calls `indeed_scraper.scrape_indeed()` (ScraperAPI direct)
5b. `scrape_ziprecruiter(keyword)` — calls `ziprecruiter_scraper.scrape_ziprecruiter()` (ScraperAPI + JSON-LD)
6. `scrape_upwork(keyword)` — ScraperAPI page scrape with RSS fallback
7. `scrape_google_jobs(keyword)` — calls ScraperAPI structured endpoint
8. `_is_url_seen(url, seen_urls, reprocess_days)` — dedup check; URL is "seen" if within 7-day window
9. `_polite_wait()` — random 2–5 second delay between each platform request
10. `extract_budget(text)` — cleans messy budget strings to a float or None; returns midpoint for ranges
11. `filter_jobs(jobs)` — keyword-only filter; keeps jobs matching at least one FILTER_TERM
12. `rate_jobs(jobs)` — two-tier AI rating; returns `(all_rated, passing, parse_errors)` sorted by score desc
13. `_save_seen_urls(seen_urls)` — persists all processed URLs with today's date
14. `save_results(jobs)` — writes AI-rated jobs to `data/jobs_YYYY-MM-DD.json`
15. `send_notification()` — loads latest results file, sends HTML email via simplegmail
16. Saves run stats to SQLite `scraper_runs` table (with JSON fallback)
17. Prints elapsed time summary

## Email Scraper Details (email_scraper.py)

Entry point: `scrape_email_digest(seen_urls, reprocess_days=0)`

**Configurable sources:** Email senders and parsers are configured in `config/email_sources.json`. Each source has: name, sender address, enabled flag, parser type (freelancer/indeed), and fetch_pages flag.

**Gmail search strategy (tried in order):**

1. Unread emails from configured senders in the last 7 days
2. If none found: all emails (read + unread) from same address in the last 7 days — dedup via `seen_urls.json` prevents reprocessing

Emails are NOT marked as read. `seen_urls.json` is the single source of truth for dedup.

**`_parse_email_jobs(html_body)` — two-pass extraction:**

- Pass 1: scan all `/projects/` anchors, build `url_to_anchor` dict preferring "See more" links over other anchors for the same URL
- Pass 2: for each unique URL, walk up the DOM to find the job card container, extract title, snippet, and budget
- `is_hourly` flag is set from `budget_text` immediately during email parsing so it survives even if the full page fetch fails later

**`_fetch_job_details(url)` — page enrichment:**
Fetches the full Freelancer project page and extracts `full_desc`, `budget_text`, `skills` using several fallback CSS selectors for each field.

## AI Rating Details (filter.py)

- Model: `claude-haiku-4-5-20251001`, max_tokens: 400
- Profile loaded from: `config/profile.json`
- Timeout: 30 seconds per API call
- Prompt templates: customizable from `config/rating_prompt_standard.txt` and `config/rating_prompt_quickwin.txt`

**Two-tier system:**

Tier 1 — Standard jobs:

- Criteria: budget >= MIN_BUDGET and not an hourly-rate posting
- Prompt: profile-match frame — scores against skills, proof points, and avoid list
- Claude returns JSON: `{"score": 1-10, "reason": "...", "verdict": "apply|skip", "task_summary": "...", "red_flags": "...|null", "skills_needed": "..."}`
- Threshold: score >= 7 → verdict = `"apply"`, tier = `"standard"`

Tier 2 — Quick wins:

- Criteria: budget < MIN_BUDGET OR hourly-rate posting
- Prompt: task-simplicity frame — scores on ease, speed, no complex logic
- Claude returns JSON: `{"score": 1-10, "reason": "...", "verdict": "quick_win|skip", "estimated_hours": int, "task_summary": "...", "red_flags": "...|null", "skills_needed": "..."}`
- Threshold: score >= 5 → verdict = `"quick_win"`, tier = `"quick_win"`

**Full-time track:**

`_detect_job_type(job)` — priority order:

1. Part-time keywords in title+desc (`part-time`, `part time`) → `"parttime"`
2. Full-time keywords in title+desc (`full-time`, `permanent`, `salaried`) → `"fulltime"`
3. Source default from `config/job_type_rules.json` (linkedin/indeed → `"fulltime"`, freelancer → `"freelance"`)
4. Freelance keywords in title+desc (`contract`, `gig`, `freelance`) → `"freelance"`
5. Ultimate fallback → `"freelance"`

Source default runs BEFORE freelance keywords so that "contract" in a LinkedIn job description does not override the linkedin→fulltime default.

When `job_type == "fulltime"`:

- If `profile.open_to_fulltime` is False → `_build_prompt()` returns None → job auto-skipped without API call
- Prompt uses full-time availability line with minimum salary context
- `time_rule` explicitly tells Claude not to penalize for time constraints or freelance availability

**Budget display in prompts:** both `_build_prompt` and `_build_quick_win_prompt` append `/hr` to the budget string when `_is_hourly_job()` is true.

**Budget extraction:** `extract_budget()` returns the midpoint of range budgets. INR budgets are converted to USD using `_INR_TO_USD = 84`.

## URL Deduplication (seen_urls.json)

- `data/seen_urls.json` — dict mapping each URL to the ISO date it was last processed
- ALL URLs are saved (not just ones that passed the filter/rating pipeline)
- A URL is "seen" (skip it) if present AND processed within the last 7 days (`_SEEN_URL_WINDOW`)
- `--reprocess N` flag: re-fetches URLs processed within the last N days without updating their date
- `data/seen_jobs.json` is kept for backward compatibility — stores links of jobs that passed the full pipeline

## Proposer Details (job_hunter/proposer.py)

Entry point: `run_proposer()`

- Loads the latest `data/jobs_YYYY-MM-DD.json` and cross-references `tracker.db` to remove already-tracked jobs
- Loads past proposals from `tracker.db` as style references, grouped by outcome (won/lost/neutral)
- Loads writing rules from `config/proposal_rules.txt`
- Appends performance summary (win rate, avg bids) when enough data exists

**Freelance proposals:** Full proposal with past proposal style matching, scope questions, bid context.

**Full-time cover letters:** Short (150 words max), direct, no scope questions or bid amounts. Delegated to `_build_fulltime_prompt()` when job source is LinkedIn/Indeed or job_type is "fulltime".

- Claude (`claude-sonnet-4-6`, max_tokens: 1000) drafts the text
- Saves to `tracker.db` as a new application with `status = "draft"`

Browser-based proposal drafting is also available via the Control Panel (`/control`).

## Resume Builder (job_hunter/resume_builder.py)

- Generates tailored HTML resumes per job application
- Loads work history from `config/resume_content.txt`
- Loads skills and contact info from `config/profile.json`
- Uses Claude to select most relevant bullets for each job
- Outputs styled HTML files viewable and downloadable from tracker UI

## ScraperAPI Integration

- API key stored in `config/scraper_api.json` (managed via Settings UI) or `SCRAPER_API_KEY` env var
- **Direct scrapers** (bypass JobSpy): Indeed (`indeed_scraper.py`), ZipRecruiter (`ziprecruiter_scraper.py`), Upwork (`upwork_scraper.py`)
- **Structured endpoint**: Google Jobs (`google_jobs_scraper.py`) uses `api.scraperapi.com/structured/google/jobs`
- **JobSpy proxy**: LinkedIn, Glassdoor still use JobSpy with proxy URL `http://scraperapi:{key}@proxy-server.scraperapi.com:8001`
- URL encoding: target URLs wrapped in `urllib.parse.quote(url, safe='')` to prevent `&` collision
- Retry logic: all direct scrapers retry up to 3 times on transient 500 errors
- Indeed/ZipRecruiter do NOT use `render=true` (server-rendered HTML); Upwork uses `render=true` (React SPA)
- ZipRecruiter uses JSON-LD `itemListElement` for job URLs — more resilient than CSS selectors
- **Credit-saving**: cross-profile keyword dedup prevents searching same keyword+source twice
- Settings UI includes live "Test Key" button that validates the key and shows credit usage

## Application Tracker Details (tracker/)

### Architecture

The tracker was refactored from a single 5500-line `app.py` into:

- `app.py` — app factory: creates Flask app, sets secret key, registers blueprints, starts scheduler
- `helpers.py` — all shared helper functions
- `constants.py` — platform lists, config path constants, SOURCE_TAGS re-export
- `scheduler.py` — APScheduler singleton (prevents circular import between app.py and helpers.py)
- `routes/` — 5 blueprints, one per functional area
- `templates/` — Jinja2 template files (base.html + 7 page templates + nav component)

### Database (tracker/database.py)

Six tables managed by `init_db()` (safe to call on every startup):

**applications** — one row per job application:

- `platform`, `job_title`, `job_url`, `client_name`, `bid_amount`
- `date_sent`, `status` (sent / replied / negotiating / won / lost / draft)
- `follow_up_date`, `complexity_score` (1–10), `notes`
- `proposal_text`, `estimated_days`
- `source`, `skills_needed`
- `created_at`, `updated_at`

**communications** — timeline entries linked to an application:

- `application_id` (FK → applications.id), `date` (auto timestamp)
- `type` (Email / Phone / Interview / Offer / Rejection / Follow-up / Note / Other), `subject`, `body`
- `job_fit_feedback` (for Rejection type: Good match bad timing / Overqualified / Underqualified / Wrong fit / Unknown)

**skipped_jobs** — jobs skipped from Available Jobs:

- `job_title`, `platform`, `budget`, `ai_score`, `job_url`
- `skipped_at` (auto timestamp), `reasons` (comma-separated), `custom_tags`
- `apply_later_date` (DATE), `notes`, `archived` (0/1)

**skip_tags** — tag frequency tracker:

- `tag` (UNIQUE), `count`, `first_used`, `last_used` — incremented each time a tag is used

**job_feedback** — thumbs up/down on rated jobs:

- `job_url`, `job_title`, `ai_score`, `feedback` ("up"/"down"), `created_at`

**scraper_runs** — scraper run history (migrated from scraper_log.json):

- `run_date`, `run_time`, `duration_seconds`, `profiles`, `sources`
- `total_found`, `total_filtered`, `total_rated`, `total_matches`, `total_skipped`, `total_errors`
- `error_details` (JSON), `source_details` (JSON), `email_details` (JSON), `skip_categories` (JSON)
- `summary`, `result_file`, `created_at`

### Web UI Routes

**Tracker (tracker_routes.py):**

- `GET /` — main tracker page: stat cards, applications table, Available Jobs
- `POST /add` — save new application
- `GET/POST /edit/<id>` — show/save edit form
- `POST /delete/<id>` — delete application + communications
- `POST /draft` — generate proposal draft for a job
- `POST /skip_job` — save job to skipped_jobs, update skip tag counts
- `POST /restore_job/<id>` — return skipped job to available pool
- `POST /archive_job/<id>` — permanently dismiss a skipped job
- `POST /delete_available_job` — remove a job from the current jobs JSON file
- `POST /add_manual_job` — append a manually entered job to the jobs JSON file
- `POST /quick_apply` — create sent application from Available Jobs modal
- `POST /mass_skip` — skip multiple visible jobs with auto-detected tags
- `POST /mass_skip_below` — skip all AI-rejected jobs below a score
- `GET/POST /application/<id>` — application detail page / add communication
- `GET /rated-jobs` — rated jobs review page
- `POST /rated-jobs/mark-reviewed` — save last reviewed date
- `POST /move_to_tracker` — change job verdict from skip to apply
- `POST /create_resume` — generate tailored HTML resume
- `GET /resume_view/<filename>` — view generated resume
- `GET /resume_download/<filename>` — download resume file

**Settings (settings_routes.py):**

- `GET /settings` — settings UI (9 tabs)
- `POST /settings/scraper` — save scraper settings
- `POST /settings/filter` — save AI filter settings
- `POST /settings/job_type_rules` — save job type detection rules
- `POST /settings/profile` — save profile fields
- `POST /settings/notifications` — save notification preferences
- `POST /settings/overrides` — save tag weight overrides
- `POST /settings/proposal_rules` — save proposal rules text
- `POST /settings/rating_prompts` — save AI rating prompt templates
- `POST /settings/scheduler` — save scheduler config
- `POST /settings/profiles/save` — create/update search profile
- `POST /settings/profiles/delete` — delete search profile
- `POST /settings/email_sources` — save email digest sources
- `POST /settings/resume_content` — save resume content and contact info

**Control Panel (control_routes.py):**

- `GET /control` — Control Panel page
- `GET /control/scraper/run` — SSE stream: run scraper subprocess
- `POST /control/cache/clear` — reset cache files
- `GET /control/proposer/jobs` — JSON list of untracked available jobs
- `GET /control/proposer/draft` — SSE stream: draft proposal with Claude

**Dashboard (dashboard_routes.py):**

- `GET /dashboard` — analytics dashboard (14 Chart.js charts)

**API (api_routes.py):**

- `GET /api/chart-drilldown` — JSON for chart click drilldown
- `GET /api/scheduler-status` — scheduler enabled/next-run JSON
- `GET /api/run-history` — last 20 scraper run entries
- `GET /api/test-scraper-key` — test ScraperAPI key validity
- `GET /api/scraper-key-status` — ScraperAPI key configured status
- `POST /api/job-feedback` — save thumbs up/down feedback for jobs

### Control Panel Live Log (control.html)

- Phase progress bar: parses `== PHASE N/4 ==` markers, fills proportionally
- Heartbeat indicator: shows "Last update: Xs ago", turns yellow after 30 seconds of silence
- Color-coded lines: blue/bold for phase markers, green for found/saved, yellow for warnings, red for errors
- Profile checkbox selection with "All" toggle and deduplication
- `_stream_command()` in helpers.py uses `iter(process.stdout.readline, "")` for true line-by-line delivery
- SSE response headers: `Cache-Control: no-cache`, `X-Accel-Buffering: no`, `Connection: keep-alive`

## Known Issues

- **Craigslist disabled**: Page is JS-rendered; needs Selenium or a Playwright-based scraper.
- **PeoplePerHour**: Commented out — correct buyer-posted jobs endpoint not identified.
- **Upwork blocked by anti-bot**: ScraperAPI returns 500 for all Upwork URLs regardless of render/premium flags. Architecture is in place (ScraperAPI → RSS → graceful []) but Upwork itself is not accessible.
- **Indeed/ZipRecruiter CSS selectors**: Both sites change their markup periodically. Multiple fallback selector strategies are in place, but if all return 0 jobs, save raw HTML and inspect selectors (see debug notes in scraper code).
- **LinkedIn full-time scoring**: Edge cases where job description contains ambiguous keywords can still trigger freelance framing.

## Coding Standards

- Always use descriptive variable names
- Every function must have a docstring explaining what it does
- Use f-strings for string formatting
- Handle errors gracefully with clear print messages
- Follow the same header block style as the VBA projects
- Keep functions small and single purpose
- Settings always come from `config/settings.py`, never hardcoded
- Private helpers are prefixed with `_` (e.g. `_polite_wait`, `_load_seen_links`)

### SQLite3 Row Access

`sqlite3.Row` objects do not support `.get()` like Python dicts. Always use square bracket notation:

```python
row["column_name"]       # correct
row.get("column_name")   # will crash — AttributeError
```

To safely access a column that might be absent, convert to a dict first:

```python
row_dict = dict(row)
value = row_dict.get("column_name")
```

This applies everywhere in `tracker/database.py` and all route files.

### Jinja2 Template Dict Key Names

Jinja2 resolves `d.key` by trying `getattr(obj, "key")` before `__getitem__`. Any dict key that matches a Python dict method name (`values`, `keys`, `items`, `get`, `update`, `pop`, `copy`) will silently return the bound method rather than the value when accessed in a template. Use non-method names for all dict keys passed to `render_template`.

### url_for() Blueprint Prefix

After the refactor, all endpoint names are prefixed with their blueprint name:

- `url_for('tracker.index')`, `url_for('tracker.draft_proposal')`, etc.
- `url_for('settings.settings_page')`, `url_for('settings.settings_resume_content_save')`, etc.
- `url_for('control.control_page')`, etc.
- `url_for('dashboard.dashboard')`, etc.
- `url_for('api.chart_drilldown')`, `url_for('api.scheduler_status')`, etc.

## Rules for Claude Code

- Never modify `.env`
- Never hardcode API keys
- Always import settings from `config/settings.py`
- When adding new settings, add them to `config/settings.py` first
- Run `python -m job_hunter.scraper` to test the scraper (not `python job_hunter/scraper.py`)
- Run `python -m tracker.app` to test the tracker (not `python tracker/app.py`)
- The PPH API credentials (`app_id`, `app_key`) live in `scraper.py` — they are public API keys embedded in the PPH website, not secrets, do not move them to `.env`
- Do NOT look at or use `tracker/app_backup.py` — it is the pre-refactor monolith, kept only as an emergency rollback. All active code is in the blueprint files.

## Pipeline — Next Steps

**Immediate:**

- Indeed email digest parser (bypass 403 by parsing Indeed notification emails like Freelancer digest)
- Reply detection — Gmail scan for client replies, auto-update tracker status to "replied"
- Proposal A/B testing with conversion rate tracking

**Future:**

- Multi-user support / SaaS deployment
- Browser extension for one-click job capture
- Interview preparation agent
