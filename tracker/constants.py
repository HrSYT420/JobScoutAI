# ============================================================
# JobScoutAI — Shared constants for tracker blueprints
# ============================================================

import os

from job_hunter.sources import SOURCE_TAGS  # noqa: F401 (re-exported for convenience)

_ALL_PLATFORMS = [
    "Freelancer.com",
    "Indeed",
    "LinkedIn",
    "Craigslist",
    "ZipRecruiter",
    "Glassdoor",
    "Google Jobs",
    "PeoplePerHour",
    "Upwork",
    "Other",
]

_COMM_TYPES = ["Email", "Phone", "Interview", "Offer", "Rejection", "Follow-up", "Note", "Other"]

# ── Config file paths ────────────────────────────────────────
_SETTINGS_PY_PATH        = os.path.join("config", "settings.py")
_EMAIL_SOURCES_PATH_APP  = os.path.join("config", "email_sources.json")
_FILTER_CONFIG_PATH_APP  = os.path.join("config", "filter_config.json")
_NOTIF_CONFIG_PATH       = os.path.join("config", "notification_config.json")
_TAG_OVERRIDES_PATH_APP  = os.path.join("config", "tag_overrides.json")
_JOB_TYPE_RULES_PATH_APP = os.path.join("config", "job_type_rules.json")
_PROFILE_PATH_APP        = os.path.join("config", "profile.json")
_PROPOSAL_RULES_PATH_APP        = os.path.join("config", "proposal_rules.txt")
_RATING_PROMPT_STANDARD_PATH_APP = os.path.join("config", "rating_prompt_standard.txt")
_RATING_PROMPT_QUICKWIN_PATH_APP = os.path.join("config", "rating_prompt_quickwin.txt")
_SCHEDULER_CONFIG_PATH   = os.path.join("config", "scheduler_config.json")
_LAST_SCHEDULED_RUN_PATH = os.path.join("data",   "last_scheduled_run.txt")
_SCRAPER_API_CONFIG_PATH = os.path.join("config", "scraper_api.json")
_PROFILES_DIR_APP        = os.path.join("config", "profiles")
_RESUME_CONTENT_PATH_APP = os.path.join("config", "resume_content.txt")

# ── Source display names for job_type_rules table ────────────
# Defines canonical table order; keys match source_defaults keys.
_SOURCE_DISPLAY_NAMES = {
    "freelancer":    "Freelancer.com",
    "peopleperhour": "PeoplePerHour",
    "linkedin":      "LinkedIn",
    "indeed":        "Indeed",
    "craigslist":    "Craigslist",
    "ziprecruiter":  "ZipRecruiter",
    "glassdoor":     "Glassdoor",
    "google_jobs":   "Google Jobs",
    "manual":        "Manual (added by hand)",
}
