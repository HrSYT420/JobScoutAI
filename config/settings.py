# ============================================================
# JobScoutAI — Settings
#
# This is your control panel for the job hunting agent.
# Change these values to adjust what the agent looks for.
# ============================================================

# --- TIER 1: SEARCH KEYWORDS ---
# What the agent actually searches on the platforms.
# Keep this list short — these become real search requests.
KEYWORDS = [
    "Excel VBA",
    "Excel automation",
    "spreadsheet automation",
    "Python automation",
    "data cleaning Excel",
    "Excel macro developer",
    "VBA workflow automation",
    "data standardization Excel",
    "Excel data processing",
    "accounts payable Excel",
]

# --- TIER 2: FILTER TERMS ---
# After grabbing results, the agent checks if any of these
# words appear in the job title or description.
# A job scores higher the more of these it matches.
FILTER_TERMS = [
    "macro", "template", "VBA", "CSV", "reporting", "data cleaning", "duplicate", "ERP", "Oracle", "file generation", "Python", "spreadsheet", "automation", "data entry", "data validation", "deduplication", "fuzzy matching", "reconciliation", "accounts payable", "accounts receivable", "invoice", "vendor", "data processing", "workbook", "xlsm", "xlsx", "pivot", "formula", "data transformation", "cleanup", "standardization", "audit trail", "changelog", "multi-source", "consolidation", "formatting", "normalization",
]

# --- BUDGET FILTER ---
# Jobs outside this range (in USD) will be ignored
MIN_BUDGET = 200
MAX_BUDGET = 1500

# --- HOURLY RATE FILTER ---
# Minimum acceptable hourly rate (USD) for hourly jobs
MIN_HOURLY_RATE = 30

# --- YOUR AVAILABILITY ---
# Helps the AI decide if a job is realistic for you
HOURS_PER_WEEK = 30

# --- PLATFORMS TO SEARCH ---
PLATFORMS = ["indeed", "craigslist", "linkedin", "ziprecruiter", "upwork"]

# --- JOB LOCATION ---
# Used by Indeed and Craigslist to target a specific city/area
JOB_LOCATION = "Salt Lake City, UT"

# --- REMOTE JOBS ---
# When True, JobSpy scrapers also run a second search with location="Remote"
INCLUDE_REMOTE = False

# --- YOUR CONTACT EMAIL ---
NOTIFICATION_EMAIL = ""

# --- SCRAPING METHOD ---
# Controls which browser is used for Indeed, ZipRecruiter, and Upwork.
# Options:
#   "auto"        — tries Firefox first, then Chrome, then ScraperAPI
#   "firefox"     — use Firefox only (must be installed)
#   "chrome"      — use Chrome only (must be installed)
#   "scraperapi"  — skip browser entirely, use ScraperAPI (requires key)
SCRAPER_BROWSER = "undetected"

# --- AI PROVIDER ---
# "claude" uses Anthropic API (requires ANTHROPIC_API_KEY in .env)
# "ollama" uses local Ollama — free, no API key (install from ollama.com)
AI_PROVIDER = "claude"

# Ollama model to use when AI_PROVIDER = "ollama"
# Run `ollama list` to see installed models; pull one with `ollama pull llama3`
OLLAMA_MODEL = "llama3"

# Ollama API base URL — change only if you run Ollama on a different host/port
OLLAMA_URL = "http://localhost:11434"

# --- CRAIGSLIST REGION ---
# Your local Craigslist subdomain (e.g. "saltlakecity", "newyork", "sfbay")
# Find yours at https://www.craigslist.org/about/sites
# Leave empty to auto-detect from JOB_LOCATION
CRAIGSLIST_REGION = "saltlakecity"

# --- ACCOUNTS (fill in after registration) ---
FREELANCER_USERNAME = ""    # fill in after creating account
PPH_USERNAME = ""           # fill in after creating account
