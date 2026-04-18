# ============================================================
# JobScoutAI — Upwork Scraper (RSS-first)
#
# Priority order:
#   1. RSS feed  — free, no credits, no auth required
#   2. Selenium  — headless browser fallback (if RSS returns 0)
#   3. ScraperAPI with render=true — paid fallback (if Selenium unavailable)
#
# The RSS feed at upwork.com/ab/feed/jobs/rss is public and
# requires no API key or authentication.  Selenium and ScraperAPI
# are kept as fallbacks in case Upwork restricts the feed.
#
# Entry point: scrape_upwork(keyword)
# Dependencies: feedparser, selenium, webdriver-manager, requests,
#               beautifulsoup4, config/settings.py
# ============================================================

import json
import os
import re
import time
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

try:
    import feedparser
except ImportError:
    feedparser = None

_POLITE_DELAY = 3  # seconds between keyword requests

_UPWORK_RSS_URL = (
    "https://www.upwork.com/ab/feed/jobs/rss"
    "?q={query}&sort=recency&paging=0%3B50"
)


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


def _parse_budget(text):
    """Extract a numeric budget from an Upwork budget string.

    Handles fixed-price like '$500' and ranges like '$25 - $50/hr'.
    Returns midpoint for ranges, single value otherwise, None if unparseable.
    """
    if not text:
        return None
    matches = re.findall(r"\$[\d,]+(?:\.\d{2})?", text)
    numbers = []
    for m in matches:
        try:
            numbers.append(float(m.replace("$", "").replace(",", "")))
        except ValueError:
            pass
    if len(numbers) >= 2:
        return (numbers[0] + numbers[1]) / 2
    elif numbers:
        return numbers[0]
    return None


def _fetch_upwork_page_selenium(driver, keyword):
    """Fetch an Upwork search results page using a headless browser.

    Upwork is a React SPA — waits up to 15 seconds for job tiles to render.
    Returns (soup, error_message).  On success error_message is None.
    """
    from job_hunter.browser import fetch_page, save_debug_html

    url = (
        f"https://www.upwork.com/nx/search/jobs/"
        f"?q={keyword.replace(' ', '+')}"
        f"&sort=recency"
    )
    # Upwork SPA needs more time to hydrate than most sites
    html = fetch_page(
        driver, url,
        wait_selector="article[data-test='JobTile'], section.air3-card-section",
        wait_seconds=15,
    )
    if not html:
        html = fetch_page(driver, url, wait_seconds=8)
    if not html:
        return None, "browser returned empty page"

    soup = BeautifulSoup(html, "html.parser")
    tiles = (
        soup.select("article[data-test='JobTile']")
        or soup.select("section.air3-card-section")
        or soup.select("div[data-test='job-tile-list'] > div")
        or soup.select("article.job-tile")
    )
    if not tiles:
        save_debug_html(html, "upwork")
        return None, "no job tiles found (possible anti-bot block — see data/debug_upwork_*.html)"

    return soup, None


def _fetch_upwork_page(api_key, keyword):
    """Fetch a single Upwork search results page via ScraperAPI (render=true).

    Returns (soup, error_message).  On success error_message is None.
    """
    upwork_url = (
        f"https://www.upwork.com/nx/search/jobs/"
        f"?q={keyword.replace(' ', '+')}"
        f"&sort=recency"
    )
    api_url = (
        f"https://api.scraperapi.com"
        f"?api_key={api_key}"
        f"&url={quote(upwork_url, safe='')}"
        f"&render=true"
    )

    # ScraperAPI can return transient 500s — retry up to 2 times
    last_status = None
    for attempt in range(3):
        try:
            resp = requests.get(api_url, timeout=60)
        except requests.Timeout:
            return None, "request timed out (60s)"
        except Exception as exc:
            return None, str(exc)

        last_status = resp.status_code
        if resp.status_code == 200:
            return BeautifulSoup(resp.text, "html.parser"), None
        if resp.status_code == 403:
            return None, "ScraperAPI credits exhausted or blocked"
        if resp.status_code == 429:
            return None, "ScraperAPI rate limited — try again later"
        if resp.status_code == 500 and attempt < 2:
            print(f"    Upwork: ScraperAPI returned 500, retrying ({attempt + 1}/2)...")
            time.sleep(3)
            continue
        break

    return None, f"HTTP {last_status}"


def _extract_jobs_from_soup(soup):
    """Parse Upwork job tiles from a BeautifulSoup object.

    Tries multiple CSS selector strategies since Upwork changes
    its markup periodically.  Returns a list of job dicts.
    """
    jobs = []

    # Strategy 1: modern Upwork job tiles
    tiles = soup.select("article[data-test='JobTile']")

    # Strategy 2: air3 card sections
    if not tiles:
        tiles = soup.select("section.air3-card-section")

    # Strategy 3: job tile list items
    if not tiles:
        tiles = soup.select("div[data-test='job-tile-list'] > div")

    # Strategy 4: any article in the results
    if not tiles:
        tiles = soup.select("article.job-tile")

    for tile in tiles:
        # Title
        title_el = (
            tile.select_one("h2 a")
            or tile.select_one("a.job-title-link")
            or tile.select_one("a[data-test='job-tile-title-link']")
            or tile.select_one("h3 a")
        )
        title = title_el.get_text(strip=True) if title_el else ""
        if not title:
            continue

        # Job URL
        link = ""
        if title_el and title_el.get("href"):
            href = title_el["href"]
            link = f"https://www.upwork.com{href}" if href.startswith("/") else href

        # Description
        desc_el = (
            tile.select_one("p[data-test='JobDescription']")
            or tile.select_one("span[data-test='job-description-text']")
            or tile.select_one("span.js-description-text")
            or tile.select_one("p.mb-0")
        )
        desc = desc_el.get_text(strip=True) if desc_el else ""

        # Budget
        budget_el = (
            tile.select_one("span[data-test='budget']")
            or tile.select_one("strong[data-test='budget']")
            or tile.select_one("strong.js-budget")
            or tile.select_one("span[data-test='is-fixed-price']")
        )
        budget_text = budget_el.get_text(strip=True) if budget_el else ""

        # Hourly rate (separate element on Upwork)
        if not budget_text:
            hourly_el = (
                tile.select_one("span[data-test='hourly-rate']")
                or tile.select_one("strong[data-test='hourly-rate']")
            )
            if hourly_el:
                budget_text = hourly_el.get_text(strip=True)

        is_hourly = bool(re.search(r"\b(per hour|/hr|/hour|hourly)\b", budget_text, re.I))

        # Skills
        skills = []
        for skill_el in tile.select("span[data-test='token'] span, a[data-test='attr-item']"):
            s = skill_el.get_text(strip=True)
            if s:
                skills.append(s)

        jobs.append({
            "title":       title,
            "desc":        desc,
            "budget":      _parse_budget(budget_text),
            "budget_text": budget_text or "Not specified",
            "link":        link,
            "is_hourly":   is_hourly,
            "source":      "Upwork",
            "source_key":  "upwork",
            "channel":     "scraperapi_direct",
            "skills":      ", ".join(skills),
        })

    return jobs


# ── RSS fallback (kept for when ScraperAPI key is not available) ──

def _parse_rss_budget(summary_html):
    """Extract a budget string from the RSS item summary HTML."""
    if not summary_html:
        return None
    patterns = [
        r"Budget:\s*\$[\d,]+",
        r"Hourly Range:\s*\$[\d,.]+-\$[\d,.]+/hr",
        r"Hourly Range:\s*\$[\d,.]+/hr",
    ]
    for pat in patterns:
        m = re.search(pat, summary_html, re.IGNORECASE)
        if m:
            return m.group(0)
    return None


def _parse_rss_skills(summary_html):
    """Extract the skills list from the RSS item summary HTML."""
    if not summary_html:
        return ""
    m = re.search(r"Skills?:\s*([^\n<]+)", summary_html, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _clean_html(raw):
    """Strip HTML tags from a string and collapse whitespace."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", text).strip()


def _scrape_upwork_rss(keyword):
    """Fetch Upwork public RSS feed for a keyword.  Returns a list of job dicts.

    The Upwork RSS feed is public and requires no authentication.
    Returns an empty list (never crashes) if the feed is unavailable.
    """
    if feedparser is None:
        print("  [Upwork] feedparser not installed — skipping RSS.")
        return []

    from urllib.parse import quote_plus
    url = _UPWORK_RSS_URL.format(query=quote_plus(keyword))
    print(f"  [Upwork] Fetching RSS: {url}")

    try:
        feed = feedparser.parse(url)
    except Exception as exc:
        print(f"  [Upwork] Feed fetch error: {exc}")
        return []

    if feed.bozo and not feed.entries:
        print(f"  [Upwork] Feed parse error: {feed.bozo_exception}")
        return []

    jobs = []
    for entry in feed.entries:
        title       = entry.get("title", "").strip()
        link        = entry.get("link", "").strip()
        summary_raw = entry.get("summary", "")
        budget_str  = _parse_rss_budget(summary_raw)
        skills_str  = _parse_rss_skills(summary_raw)
        description = _clean_html(summary_raw)
        is_hourly   = bool(budget_str and "/hr" in budget_str.lower())

        jobs.append({
            "title":       title,
            "link":        link,
            "desc":        description,
            "budget":      _parse_budget(budget_str or ""),
            "budget_text": budget_str or "Not specified",
            "skills":      skills_str,
            "source":      "Upwork",
            "source_key":  "upwork",
            "is_hourly":   is_hourly,
            "channel":     "rss_feed",
        })

    print(f"  [Upwork] RSS: {len(jobs)} jobs fetched for '{keyword}'")
    return jobs


# ── Main entry point ─────────────────────────────────────────

def scrape_upwork(keyword):
    """Search Upwork for a single keyword.

    Priority: RSS feed (free) → Selenium browser → ScraperAPI.
    Returns a list of standard job dicts. Never crashes the pipeline.
    """
    # ── 1. RSS feed (free, no credits burned) ────────────────
    jobs = _scrape_upwork_rss(keyword)
    if jobs:
        time.sleep(_POLITE_DELAY)
        return jobs

    print(f"    Upwork: RSS returned 0 jobs for '{keyword}' — trying browser fallback...")

    # ── 2. Selenium headless browser (free fallback) ──────────
    from job_hunter.browser import get_active_driver
    driver = get_active_driver()

    if driver is not None:
        print(f"  Searching Upwork for: {keyword} [browser]")
        soup, err = _fetch_upwork_page_selenium(driver, keyword)
        if not err:
            jobs = _extract_jobs_from_soup(soup)
            for j in jobs:
                j["channel"] = "selenium"
            print(f"    Upwork: {len(jobs)} job(s) found for '{keyword}' [browser]")
            if jobs:
                time.sleep(_POLITE_DELAY)
                return jobs
            print(f"    Upwork: 0 jobs via browser — trying ScraperAPI fallback...")
        else:
            print(f"    Upwork (browser): {err} — trying ScraperAPI fallback...")

    # ── 3. ScraperAPI (paid last resort) ─────────────────────
    api_key = _get_scraper_api_key()
    if api_key:
        print(f"  Searching Upwork for: {keyword} [ScraperAPI]")
        soup, err = _fetch_upwork_page(api_key, keyword)
        if not err:
            jobs = _extract_jobs_from_soup(soup)
            for j in jobs:
                j["channel"] = "scraperapi_direct"
            print(f"    Upwork: {len(jobs)} job(s) found for '{keyword}' [ScraperAPI]")
            if jobs:
                time.sleep(_POLITE_DELAY)
                return jobs
            print(f"    Upwork: 0 jobs via ScraperAPI either — giving up for '{keyword}'")
        else:
            print(f"    Upwork (ScraperAPI): {err}")
    elif driver is None:
        print("  Upwork: RSS returned 0 results, no browser, no ScraperAPI key — giving up.")

    time.sleep(_POLITE_DELAY)
    return []
