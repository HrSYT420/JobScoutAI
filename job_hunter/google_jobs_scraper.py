# ============================================================
# JobScoutAI — Google Jobs scraper via ScraperAPI
#
# Uses ScraperAPI's structured Google Jobs endpoint to fetch
# job listings without getting blocked.  Requires a valid
# SCRAPER_API_KEY in .env or config/scraper_api.json.
#
# Entry point: scrape_google_jobs(keyword)
# Returns a list of job dicts in the standard pipeline format.
# ============================================================

import json
import os
import re
import time

import requests

try:
    from config.settings import JOB_LOCATION
except (ImportError, AttributeError):
    JOB_LOCATION = "Salt Lake City, UT"

_SCRAPER_API_ENDPOINT = "https://api.scraperapi.com/structured/google/jobs"
_POLITE_DELAY         = 2   # seconds between keyword requests


def _get_scraper_api_key():
    """Return the ScraperAPI key from env, then config/scraper_api.json fallback."""
    key = os.getenv("SCRAPER_API_KEY", "")
    if not key:
        try:
            cfg_path = os.path.join("config", "scraper_api.json")
            with open(cfg_path, "r", encoding="utf-8") as fh:
                key = json.load(fh).get("api_key", "")
        except Exception:
            pass
    return key


def _parse_salary(salary_text):
    """Extract a numeric salary/budget from a Google Jobs salary string.

    Handles ranges like '$60,000 - $80,000 a year' or '$25 - $35 an hour'.
    Returns the midpoint as a float, or None if no number is found.
    """
    if not salary_text:
        return None
    nums = re.findall(r"[\d,]+(?:\.\d+)?", salary_text)
    if not nums:
        return None
    values = []
    for n in nums[:2]:
        try:
            values.append(float(n.replace(",", "")))
        except ValueError:
            pass
    if not values:
        return None
    return sum(values) / len(values)


def scrape_google_jobs(keyword):
    """Fetch Google Jobs listings via ScraperAPI structured endpoint.

    Returns a list of standard job dicts with title, desc, budget, link, source, etc.
    Returns an empty list and prints a message if the API key is missing or the
    request fails.
    """
    api_key = _get_scraper_api_key()
    if not api_key:
        print("  Google Jobs: ScraperAPI key not configured — skipping.")
        print("  Add SCRAPER_API_KEY to .env or set it in Settings > Scraper.")
        return []

    print(f"  Searching Google Jobs for: {keyword}")
    params = {
        "api_key": api_key,
        "query":   f"{keyword} {JOB_LOCATION}",
    }

    try:
        resp = requests.get(_SCRAPER_API_ENDPOINT, params=params, timeout=30)
    except Exception as exc:
        print(f"  Google Jobs: request failed — {exc}")
        return []

    if resp.status_code == 401:
        print("  Google Jobs: API key invalid or expired.")
        return []
    if resp.status_code == 403:
        print("  Google Jobs: API credits exhausted.")
        return []
    if resp.status_code != 200:
        print(f"  Google Jobs: HTTP {resp.status_code}")
        return []

    try:
        data = resp.json()
    except Exception as exc:
        print(f"  Google Jobs: could not parse response — {exc}")
        return []

    jobs = []
    for item in data.get("jobs_results", []):
        title = (item.get("title") or "").strip()
        if not title:
            continue

        salary_text = item.get("salary", "") or ""
        budget      = _parse_salary(salary_text)
        is_hourly   = bool(re.search(r"\b(per hour|an hour|/hr|/hour)\b", salary_text, re.I))

        jobs.append({
            "title":       title,
            "desc":        (item.get("description") or "").strip(),
            "budget":      budget,
            "budget_text": salary_text or "Not specified",
            "link":        (item.get("link") or "").strip(),
            "is_hourly":   is_hourly,
            "source":      "Google Jobs",
            "source_key":  "google_jobs",
            "channel":     "scraper_api",
            "company":     (item.get("company") or "").strip(),
            "city":        (item.get("location") or "").strip(),
        })

    time.sleep(_POLITE_DELAY)
    print(f"  Google Jobs: {len(jobs)} job(s) found.")
    return jobs
