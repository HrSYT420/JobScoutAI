# ============================================================
# JobScoutAI — Craigslist Job Scraper
#
# RSS feed (primary) + Selenium (fallback) for Craigslist jobs.
#
# Craigslist has public RSS feeds for every search — just append
# ?format=rss to the search URL.  This is free, no CAPTCHA, no
# browser needed.  Selenium is the fallback for edge cases.
#
# Entry point:  scrape_craigslist(keyword)
# Dependencies: feedparser, config/settings.py, job_hunter/scraper.py
# ============================================================

import os
import re
import time
import random

import feedparser
import requests
from bs4 import BeautifulSoup


# Default Craigslist region subdomain
_DEFAULT_REGION = "saltlakecity"

# Maps lowercase city name from JOB_LOCATION to Craigslist subdomain
_CITY_MAP = {
    "salt lake city": "saltlakecity",
    "salt lake":      "saltlakecity",
    "new york":       "newyork",
    "los angeles":    "losangeles",
    "chicago":        "chicago",
    "san francisco":  "sfbay",
    "seattle":        "seattle",
    "denver":         "denver",
    "austin":         "austin",
    "portland":       "portland",
    "boston":          "boston",
    "phoenix":        "phoenix",
    "dallas":         "dallas",
    "houston":        "houston",
    "atlanta":        "atlanta",
    "miami":          "miami",
}


def _get_region():
    """Load the Craigslist region from settings.

    Checks CRAIGSLIST_REGION first (explicit setting), then falls back
    to deriving a subdomain from JOB_LOCATION via the city map.
    Defaults to 'saltlakecity' if nothing matches.
    """
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_cl_settings", os.path.join("config", "settings.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Prefer explicit CRAIGSLIST_REGION if set
        explicit = getattr(mod, "CRAIGSLIST_REGION", "").strip()
        if explicit:
            return explicit

        # Derive from JOB_LOCATION
        loc = getattr(mod, "JOB_LOCATION", "Salt Lake City, UT")
        loc_lower = loc.lower().split(",")[0].strip()
        for city_key, subdomain in _CITY_MAP.items():
            if city_key in loc_lower:
                return subdomain
    except Exception:
        pass
    return _DEFAULT_REGION


def _get_include_remote():
    """Check whether INCLUDE_REMOTE is enabled in settings."""
    try:
        from config.settings import INCLUDE_REMOTE
        return INCLUDE_REMOTE
    except (ImportError, AttributeError):
        return True


# ── RSS Feed (primary path — free, no CAPTCHA) ──────────────

def scrape_craigslist(keyword):
    """Search Craigslist jobs via RSS feed, with Selenium fallback.

    This is the main entry point called by the scraper registry.
    Searches both local and remote listings by default.
    Returns a list of job dicts in the standard format.
    """
    jobs = scrape_craigslist_rss(keyword)

    if not jobs:
        # RSS returned nothing — try Selenium fallback
        jobs = scrape_craigslist_selenium(keyword)

    return jobs


def scrape_craigslist_rss(keyword):
    """Search Craigslist jobs via RSS feed.

    Returns job listings in the standard dict format.
    Searches both local and remote listings when INCLUDE_REMOTE is True.
    """
    from job_hunter.scraper import _polite_wait

    region = _get_region()
    include_remote = _get_include_remote()
    jobs = []

    # Local search
    local_url = (
        f"https://{region}.craigslist.org/search/jjj"
        f"?query={keyword.replace(' ', '+')}&format=rss"
    )
    jobs += _parse_craigslist_feed(local_url, keyword, region)

    # Remote/telecommuting search
    if include_remote:
        remote_url = (
            f"https://www.craigslist.org/search/jjj"
            f"?query={keyword.replace(' ', '+')}&is_telecommuting=1&format=rss"
        )
        _polite_wait()
        remote_jobs = _parse_craigslist_feed(remote_url, keyword, "remote")

        # Dedup by URL against local results
        existing_urls = {j["link"] for j in jobs}
        for rj in remote_jobs:
            if rj["link"] not in existing_urls:
                jobs.append(rj)

    return jobs


def _parse_craigslist_feed(url, keyword, region_label):
    """Parse a Craigslist RSS feed URL and return job dicts."""
    from job_hunter.scraper import extract_budget, is_hourly_text

    print(f"  Searching Craigslist ({region_label}) for: {keyword}")

    try:
        feed = feedparser.parse(url)
    except Exception as e:
        print(f"  Craigslist RSS error: {e}")
        return []

    if not feed.entries:
        print(f"  Craigslist ({region_label}): no results for '{keyword}'")
        return []

    jobs = []

    for entry in feed.entries:
        title = entry.get("title", "").strip()
        link = entry.get("link", "").strip()

        if not title or not link:
            continue

        # Craigslist RSS description is usually the first ~300 chars of the post
        desc = entry.get("summary", "") or entry.get("description", "")
        # Clean HTML entities and tags
        desc = re.sub(r'<[^>]+>', ' ', desc).strip()
        desc = re.sub(r'\s+', ' ', desc)

        # Extract compensation if mentioned in title or description
        # Craigslist often puts salary in the title: "Bookkeeper ($20/hr)"
        budget_text = ""
        budget = None

        salary_match = re.search(
            r'\$[\d,]+(?:\.\d+)?(?:\s*[-–]\s*\$[\d,]+(?:\.\d+)?)?'
            r'(?:\s*/\s*(?:hr|hour|yr|year))?',
            title + " " + desc,
            re.IGNORECASE,
        )
        if salary_match:
            budget_text = salary_match.group()
            budget = extract_budget(budget_text)

        # Determine if hourly
        is_hourly = is_hourly_text(budget_text) or is_hourly_text(title)

        # Extract location from Craigslist's dc:source or from the URL
        location = ""
        if hasattr(entry, "source") and entry.source:
            location = entry.source.get("value", "")

        jobs.append({
            "title":      title,
            "desc":       desc[:2000],
            "budget":     budget,
            "budget_text": budget_text or "Not specified",
            "link":       link,
            "is_hourly":  is_hourly,
            "source":     "Craigslist",
            "source_key": "craigslist",
            "channel":    "web_scraper",
            "company":    "",
            "city":       location,
        })

    print(f"  Craigslist ({region_label}): {len(jobs)} job(s) found for '{keyword}'")
    return jobs


# ── Selenium fallback ────────────────────────────────────────

def scrape_craigslist_selenium(keyword, driver=None):
    """Fallback: scrape Craigslist via Selenium for JS-rendered content.

    Uses the active shared browser session if available.
    Returns job listings in the standard dict format.
    """
    from job_hunter.scraper import extract_budget, is_hourly_text

    if driver is None:
        try:
            from job_hunter.browser import get_active_driver
            driver = get_active_driver()
        except Exception:
            pass

    if driver is None:
        print(f"  Craigslist Selenium: no browser available, skipping")
        return []

    region = _get_region()
    url = f"https://{region}.craigslist.org/search/jjj?query={keyword.replace(' ', '+')}"

    print(f"  Searching Craigslist via Selenium for: {keyword}")

    try:
        from job_hunter.browser import fetch_page
        html = fetch_page(driver, url, wait_selector=".cl-search-result", wait_seconds=10)
    except Exception as e:
        print(f"  Craigslist Selenium error: {e}")
        return []

    if not html:
        print(f"  Craigslist Selenium: empty page for '{keyword}'")
        return []

    soup = BeautifulSoup(html, "html.parser")
    jobs = []

    # 2025/2026 Craigslist markup; fall back to older .result-row
    listings = soup.select("li.cl-search-result") or soup.select(".result-row")

    for card in listings:
        # Title and link — try 2025 selector first, then fallbacks
        link_el = (
            card.select_one("a.cl-app-anchor.text-only.posting-title") or
            card.select_one("a.cl-app-anchor") or
            card.select_one(".result-title") or
            card.select_one("a")
        )
        if not link_el:
            continue

        title = link_el.get_text(strip=True)
        href = link_el.get("href", "")

        if not title or not href:
            continue

        # Ensure full URL
        if href and not href.startswith("http"):
            href = f"https://{region}.craigslist.org{href}"

        budget_text = ""
        price_el = card.select_one("span.priceinfo") or card.select_one(".result-price")
        if price_el:
            budget_text = price_el.get_text(strip=True)
        budget = extract_budget(budget_text) if budget_text else None

        jobs.append({
            "title":      title,
            "desc":       "",  # Full description requires fetching the individual page
            "budget":     budget,
            "budget_text": budget_text or "Not specified",
            "link":       href,
            "is_hourly":  is_hourly_text(budget_text) or is_hourly_text(title),
            "source":     "Craigslist",
            "source_key": "craigslist",
            "channel":    "web_scraper",
            "company":    "",
        })

    print(f"  Craigslist Selenium: {len(jobs)} job(s) found for '{keyword}'")
    return jobs
