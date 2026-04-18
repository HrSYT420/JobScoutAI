# ============================================================
# JobScoutAI — Source Registry and Tag System
#
# SCRAPER_REGISTRY  — ordered list of all supported scraping sources.
# SOURCE_TAGS       — display metadata (badge label, color, name) per source.
#
# Entry points: get_enabled_sources(platforms_list),
#               load_scrape_fn(source),
#               get_source_tag(source_key)
# Dependencies: none at import time (importlib used lazily at runtime)
# ============================================================

import importlib

# ── Source Tags ───────────────────────────────────────────────
# Display metadata for each source key.  Used by the tracker UI
# to render color-coded source badges on available jobs.
SOURCE_TAGS = {
    "freelancer":   {"label": "FL", "name": "Freelancer.com", "color": "#4f8ef7"},
    "email_digest": {"label": "EM", "name": "Email Digest",   "color": "#e67e22"},
    "indeed":       {"label": "IN", "name": "Indeed",         "color": "#2557a7"},
    "linkedin":     {"label": "LI", "name": "LinkedIn",       "color": "#0a66c2"},
    "glassdoor":    {"label": "GD", "name": "Glassdoor",      "color": "#0caa41"},
    "ziprecruiter": {"label": "ZR", "name": "ZipRecruiter",   "color": "#5ba829"},
    "google_jobs":  {"label": "GJ", "name": "Google Jobs",    "color": "#ea4335"},
    "craigslist":   {"label": "CL", "name": "Craigslist",     "color": "#5c0099"},
    "upwork":       {"label": "UW", "name": "Upwork",         "color": "#6fda44"},
    "manual":       {"label": "MN", "name": "Manual",         "color": "#9b59b6"},
}


def get_source_tag(source_key):
    """Return the tag dict for a source key.

    Always returns a dict with 'label', 'name', and 'color' keys.
    Falls back to a generic grey tag using the first two letters of the key
    if the key is not found in SOURCE_TAGS.
    """
    return SOURCE_TAGS.get(
        source_key,
        {
            "label": source_key[:2].upper() if source_key else "?",
            "name":  source_key or "Unknown",
            "color": "#666",
        },
    )


# ── Scraper Registry ──────────────────────────────────────────
# Each entry describes a scraping source.
#
# Fields:
#   name              — human-readable display name (shown in Settings UI)
#   key               — short identifier; must match SOURCE_TAGS and PLATFORMS list
#   module            — Python module path containing the scrape function
#   function          — function name within that module
#   enabled_by_default — included in a fresh PLATFORMS list by default
#   needs_location    — informational: True if function reads JOB_LOCATION from settings
#   builtin           — True = ships with the tool, always available
SCRAPER_REGISTRY = [
    {
        "name":               "Freelancer.com",
        "key":                "freelancer",
        "module":             "job_hunter.scraper",
        "function":           "scrape_freelancer",
        "enabled_by_default": True,
        "needs_location":     False,
        "builtin":            True,
    },
    {
        "name":               "Indeed",
        "key":                "indeed",
        "module":             "job_hunter.indeed_scraper",
        "function":           "scrape_indeed",
        "enabled_by_default": False,
        "needs_location":     True,
        "builtin":            True,
        "requires_scraper_api": True,
    },
    {
        "name":               "LinkedIn",
        "key":                "linkedin",
        "module":             "job_hunter.jobspy_scraper",
        "function":           "scrape_linkedin",
        "enabled_by_default": True,
        "needs_location":     True,
        "builtin":            True,
    },
    {
        "name":               "ZipRecruiter",
        "key":                "ziprecruiter",
        "module":             "job_hunter.ziprecruiter_scraper",
        "function":           "scrape_ziprecruiter",
        "enabled_by_default": False,
        "needs_location":     True,
        "builtin":            True,
        "requires_scraper_api": True,
    },
    {
        "name":               "Craigslist",
        "key":                "craigslist",
        "module":             "job_hunter.craigslist_scraper",
        "function":           "scrape_craigslist",
        "enabled_by_default": False,
        "needs_location":     True,
        "builtin":            True,
    },
    {
        "name":               "Upwork",
        "key":                "upwork",
        "module":             "job_hunter.upwork_scraper",
        "function":           "scrape_upwork",
        "enabled_by_default": False,
        "needs_location":     False,
        "builtin":            True,
    },
    {
        "name":                "Google Jobs",
        "key":                 "google_jobs",
        "module":              "job_hunter.google_jobs_scraper",
        "function":            "scrape_google_jobs",
        "enabled_by_default":  False,
        "needs_location":      True,
        "builtin":             True,
        "requires_scraper_api": True,
    },
]


def get_enabled_sources(platforms_list):
    """Return SCRAPER_REGISTRY entries whose key is in platforms_list.

    The order of the returned list matches SCRAPER_REGISTRY, not platforms_list,
    so scraping order is predictable regardless of how PLATFORMS is ordered.
    Returns an empty list if platforms_list is None or empty.
    """
    if not platforms_list:
        return []
    key_set = set(platforms_list)
    return [s for s in SCRAPER_REGISTRY if s["key"] in key_set]


def load_scrape_fn(source):
    """Import and return the scrape function for a SCRAPER_REGISTRY entry.

    The module is imported lazily via importlib to avoid circular imports at
    module load time. Raises ImportError or AttributeError if missing.
    """
    mod = importlib.import_module(source["module"])
    return getattr(mod, source["function"])
