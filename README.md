# JobScoutAI

AI-powered job hunting agent that scrapes job boards, rates each posting against your skills, generates tailored resumes, drafts proposals, and tracks applications — all from a local web dashboard.

[Features](#features) · [Quick Start](#quick-start) · [User Guide](docs/USER_GUIDE.html) · [Screenshots](#screenshots) · [Roadmap](#roadmap)

---

## What it does

1. **Scrapes** multiple job boards automatically (LinkedIn, Indeed\*, ZipRecruiter\*, Freelancer, and more)
2. **AI-rates** each job 1–10 against your skill profile using Claude or free local Ollama
3. **Generates** tailored HTML resumes and proposal drafts per job posting
4. **Tracks** every application with a full CRM — status, follow-ups, communications, deadlines
5. **Learns** from your skip patterns and adjusts future ratings automatically

*\*Requires a ScraperAPI subscription for Indeed / ZipRecruiter. LinkedIn works free via JobSpy.*

> **Stop scrolling job boards. Let AI find and rate the opportunities that match your skills.**

---

## Screenshots

> *Screenshots coming soon.* Placeholder slots:
>
> - Main tracker with Available Jobs
> - Dashboard with funnel chart
> - Mobile view
> - Resume builder output
> - Demo page

---

## Features

### Scraping &amp; Discovery

- Multi-platform job scraping (LinkedIn, Indeed, ZipRecruiter, Freelancer, Upwork, Craigslist, Google Jobs)
- Multiple search profiles with separate keywords and filters
- 7-day rolling dedup prevents re-processing the same jobs
- Background scraper runs without freezing the UI
- Keyword dedup across profiles saves API credits
- Gmail digest email parsing (Freelancer notifications)

### AI &amp; Intelligence

- Two-tier AI rating: Standard (7+) and Quick Win (5+)
- Claude API or free local Ollama — switchable from Settings
- Skip tag learning — the system learns what you don't want
- Anti-fabrication detection on generated resumes
- Configurable rating prompts and score thresholds

### Resume &amp; Proposal

- One-click tailored resume generation per job posting
- AI proposal drafter using your past proposals as style reference
- Proposal writing rules engine (tone, structure, formatting)
- Resume content library managed from Settings
- Generated resumes indexed and accessible from the UI

### Tracking &amp; Analytics

- Full application CRM (Sent → Replied → Negotiating → Won / Lost)
- Communication timeline per application
- Follow-up date tracking with overdue alerts
- Pipeline funnel chart (Scraped → Rated → Applied → Won)
- Skills demand tracker — see which skills appear most in scraped jobs
- Source performance comparison
- Daily scraper activity charts

### Mobile &amp; Access

- Responsive mobile UI with card-based layouts
- Bottom navigation on phones
- Run and stop the scraper from your phone
- Remote access via ngrok
- Demo page for quick presentations

---

## Tech Stack

```text
Python 3.11+ · Flask · SQLite · Selenium · undetected-chromedriver
Anthropic API (Claude) · Ollama · JobSpy · BeautifulSoup · feedparser
Chart.js · HTML/CSS/JS (no frontend framework)
```

---

## Quick Start

```bash
# Clone
git clone https://github.com/HrSYT420/JobScoutAI.git
cd JobScoutAI

# Setup
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Mac/Linux
pip install -r requirements.txt

# Configure
cp .env.example .env                                  # Add your API keys
cp config/profile.example.json config/profile.json    # Add your skills
cp config/resume_content.example.txt config/resume_content.txt

# Run
python -m tracker.app         # Web UI at http://localhost:5001
python -m job_hunter.scraper  # Run scraper from terminal
```

See [docs/USER_GUIDE.html](docs/USER_GUIDE.html) for the full setup walkthrough and feature reference.

---

## API Keys

| Key | Required? | What it enables | Where to get it |
| --- | --- | --- | --- |
| Anthropic API | Yes (for AI features) | Job rating, resume generation, proposal drafting | [console.anthropic.com](https://console.anthropic.com) |
| ScraperAPI | Optional | Indeed, ZipRecruiter, Google Jobs scraping | [scraperapi.com](https://scraperapi.com) |
| Gmail OAuth | Optional | Email digest scraping, notifications | [Google Cloud Console](https://console.cloud.google.com) |
| Ollama | Optional (free) | Local AI alternative for job rating | [ollama.com](https://ollama.com) |

All keys can be entered from the web UI (**Settings → API Keys**) instead of editing `.env` by hand.

---

## Scraper Source Status

Complete transparency — web scraping is inherently fragile and platforms change their blocking frequently. This table reflects the current real-world state.

| Source | Method | Free? | Status |
| --- | --- | --- | --- |
| LinkedIn | JobSpy | Yes | ✅ Working — primary source |
| Indeed | ScraperAPI | $49/mo | ⚠️ Requires ScraperAPI — Cloudflare blocks direct scraping |
| ZipRecruiter | ScraperAPI | $49/mo | ⚠️ Requires ScraperAPI |
| Freelancer | HTML scraping | Yes | ✅ Working |
| Upwork | RSS | — | ❌ RSS feeds removed by Upwork |
| Craigslist | RSS | — | ❌ Blocked (403) |
| Google Jobs | ScraperAPI | $49/mo | ⚠️ Requires ScraperAPI |

> If you only have one source working, make it LinkedIn. Job boards evolve their anti-bot measures constantly, so some paths that work today may break tomorrow — that's the nature of scraping, not a bug in JobScoutAI.

---

## Project Structure

```text
JobScoutAI/
├── config/                  # keywords, profile, writing rules, API keys
├── job_hunter/              # scraper pipeline, AI rating, proposal + resume builders
│   ├── scraper.py           # main orchestrator
│   ├── filter.py            # two-tier AI rating
│   ├── ai_client.py         # unified Claude / Ollama interface
│   ├── proposer.py          # proposal drafter
│   ├── resume_builder.py    # AI resume generator
│   └── *_scraper.py         # per-platform scrapers
├── tracker/                 # Flask web UI
│   ├── app.py               # app factory
│   ├── database.py          # SQLite queries
│   ├── routes/              # Flask blueprints
│   └── templates/           # HTML templates
├── docs/                    # user guide
├── data/                    # database, job results, generated resumes (gitignored)
├── requirements.txt
├── CLAUDE.md                # developer guide
└── README.md
```

---

## Roadmap

| Feature | Status |
| --- | --- |
| Residential proxy support | Planned |
| Scheduled daily runs | Planned |
| First-time setup wizard | Planned |
| PyInstaller .exe build | Planned |
| More AI providers (OpenAI, Gemini) | Planned |
| Webhook notifications (Slack, Discord) | Planned |

---

## Contributing

Contributions welcome. To get started:

1. Fork the repo and create a feature branch off `main`.
2. Follow the coding standards in [CLAUDE.md](CLAUDE.md) — docstrings on every function, f-strings for formatting, graceful error handling.
3. Keep functions small and single-purpose.
4. Test end-to-end before opening a PR (run the scraper, click through the tracker UI).
5. Open a pull request with a clear description of the change and why it matters.

---

## License

Released under the [MIT License](LICENSE). Free to use, modify, and distribute — attribution appreciated.

---

## Acknowledgements

- [JobSpy](https://github.com/Bunsly/JobSpy) — LinkedIn / Indeed scraping library
- [Anthropic](https://anthropic.com) — Claude AI API
- [Ollama](https://ollama.com) — Local AI runtime
- [undetected-chromedriver](https://github.com/ultrafunkamsterdam/undetected-chromedriver) — CAPTCHA avoidance
