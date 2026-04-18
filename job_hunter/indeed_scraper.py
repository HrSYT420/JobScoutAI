# ============================================================
# JobScoutAI — Indeed Scraper (Selenium + ScraperAPI fallback)
#
# Primary: headless browser via job_hunter.browser (free).
# Fallback: ScraperAPI direct page fetch if no browser available.
#
# Entry point: scrape_indeed(keyword)
# Dependencies: selenium, webdriver-manager, requests,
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
    from config.settings import JOB_LOCATION, INCLUDE_REMOTE
except (ImportError, AttributeError):
    JOB_LOCATION   = "Salt Lake City, UT"
    INCLUDE_REMOTE = True

_POLITE_DELAY = 2  # seconds between keyword requests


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
    """Parse Indeed salary text like '$70,000 - $80,000 a year' into a number.

    Returns midpoint for ranges, single value otherwise, None if unparseable.
    """
    if not salary_text:
        return None
    matches = re.findall(r"\$[\d,]+(?:\.\d{2})?", salary_text)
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


def _fetch_indeed_page_selenium(driver, keyword, location):
    """Fetch an Indeed search results page using a headless browser.

    Returns (soup, error_message).  On success error_message is None.
    """
    from job_hunter.browser import fetch_page, save_debug_html

    url = (
        f"https://www.indeed.com/jobs"
        f"?q={keyword.replace(' ', '+')}"
        f"&l={location.replace(' ', '+')}"
    )
    html = fetch_page(driver, url, wait_selector="div.job_seen_beacon", wait_seconds=10)
    if not html:
        # Try without a wait selector — page may still have loaded
        html = fetch_page(driver, url, wait_seconds=5)
    if not html:
        return None, "browser returned empty page"

    soup = BeautifulSoup(html, "html.parser")
    # Verify we got a real results page, not a CAPTCHA / login wall
    if not soup.select("div.job_seen_beacon, div[data-jk], div.slider_container"):
        save_debug_html(html, "indeed")
        return None, "no job cards found (possible CAPTCHA — see data/debug_indeed_*.html)"

    return soup, None


def _fetch_indeed_page(api_key, keyword, location):
    """Fetch a single Indeed search results page via ScraperAPI.

    Returns (soup, error_message).  On success error_message is None.
    On failure soup is None and error_message describes the issue.
    """
    indeed_url = (
        f"https://www.indeed.com/jobs"
        f"?q={keyword.replace(' ', '+')}"
        f"&l={location.replace(' ', '+')}"
    )
    api_url = (
        f"https://api.scraperapi.com"
        f"?api_key={api_key}"
        f"&url={quote(indeed_url, safe='')}"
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
            print(f"    Indeed: ScraperAPI returned 500, retrying ({attempt + 1}/2)...")
            time.sleep(3)
            continue
        break

    return None, f"HTTP {last_status}"


def _extract_jobs_from_soup(soup):
    """Parse Indeed job cards from a BeautifulSoup object.

    Tries multiple CSS selector strategies since Indeed changes
    its markup periodically.  Returns a list of job dicts.
    """
    jobs = []

    # Strategy 1: modern Indeed layout (2024+)
    cards = soup.select("div.job_seen_beacon")

    # Strategy 2: slider container layout
    if not cards:
        cards = soup.select("div.slider_container")

    # Strategy 3: result divs with data-jk attribute
    if not cards:
        cards = soup.select("div[data-jk]")

    # Strategy 4: tapItem links (mobile-style layout)
    if not cards:
        cards = soup.select("a.tapItem")

    for card in cards:
        # Title — try several selectors
        title_el = (
            card.select_one("h2.jobTitle a")
            or card.select_one("a.jcs-JobTitle")
            or card.select_one("h2.jobTitle span")
            or card.select_one("h2 a")
        )
        title = title_el.get_text(strip=True) if title_el else ""
        if not title:
            continue

        # Job URL
        link = ""
        link_el = (
            card.select_one("h2.jobTitle a")
            or card.select_one("a.jcs-JobTitle")
            or card.select_one("h2 a")
            or card.select_one("a[data-jk]")
        )
        if link_el and link_el.get("href"):
            href = link_el["href"]
            link = f"https://www.indeed.com{href}" if href.startswith("/") else href
        if not link:
            # Try data-jk attribute to build URL
            jk = card.get("data-jk") or ""
            if not jk and link_el:
                jk = link_el.get("data-jk", "")
            if jk:
                link = f"https://www.indeed.com/viewjob?jk={jk}"

        # Company
        company_el = (
            card.select_one("span[data-testid='company-name']")
            or card.select_one("span.companyName")
            or card.select_one("span.css-1h7lukg")
        )
        company = company_el.get_text(strip=True) if company_el else ""

        # Location
        location_el = (
            card.select_one("div[data-testid='text-location']")
            or card.select_one("div.companyLocation")
        )
        loc = location_el.get_text(strip=True) if location_el else ""

        # Salary
        salary_el = (
            card.select_one("div.salary-snippet-container")
            or card.select_one("div.metadata.salary-snippet-container")
            or card.select_one("div[data-testid='attribute_snippet_testid']")
            or card.select_one("span.estimated-salary")
        )
        salary = salary_el.get_text(strip=True) if salary_el else ""

        # Description snippet
        snippet_el = (
            card.select_one("div.job-snippet")
            or card.select_one("table.jobCardShelfContainer td")
            or card.select_one("div[class*='job-snippet']")
        )
        snippet = snippet_el.get_text(strip=True) if snippet_el else ""

        is_hourly = bool(re.search(r"\b(per hour|an hour|/hr|/hour|hourly)\b", salary, re.I))

        jobs.append({
            "title":       title,
            "desc":        snippet,
            "budget":      _parse_salary(salary),
            "budget_text": salary or "Not specified",
            "link":        link,
            "is_hourly":   is_hourly,
            "source":      "Indeed",
            "source_key":  "indeed",
            "channel":     "scraperapi_direct",
            "company":     company,
            "location":    loc,
        })

    return jobs


def scrape_indeed(keyword):
    """Search Indeed for a single keyword.

    Tries a headless browser first (free), then falls back to ScraperAPI.
    Returns a list of standard job dicts. Never crashes the pipeline.
    """
    from job_hunter.browser import get_active_driver

    driver = get_active_driver()
    use_browser = driver is not None

    print(f"  Searching Indeed for: {keyword} [{'browser' if use_browser else 'ScraperAPI'}]")

    if use_browser:
        # ── Selenium path ─────────────────────────────────────
        soup, err = _fetch_indeed_page_selenium(driver, keyword, JOB_LOCATION)
        if err:
            print(f"    Indeed (browser): {err} — trying ScraperAPI fallback...")
            use_browser = False  # fall through to ScraperAPI below

    if not use_browser:
        # ── ScraperAPI fallback ───────────────────────────────
        api_key = _get_scraper_api_key()
        if not api_key:
            print("  Indeed: no browser and no ScraperAPI key — skipping.")
            print("  Install Firefox/Chrome or add a ScraperAPI key in Settings.")
            return []
        soup, err = _fetch_indeed_page(api_key, keyword, JOB_LOCATION)
        if err:
            print(f"    Indeed: {err}")
            return []

    jobs = _extract_jobs_from_soup(soup)
    # Stamp channel on each job
    channel = "selenium" if use_browser else "scraperapi_direct"
    for j in jobs:
        j["channel"] = channel
    print(f"    Indeed: {len(jobs)} job(s) found for '{keyword}'")

    # Also search remote if enabled
    if INCLUDE_REMOTE:
        time.sleep(_POLITE_DELAY)
        print(f"    Also searching Indeed remote positions...")
        if use_browser:
            soup_remote, err_remote = _fetch_indeed_page_selenium(driver, keyword, "Remote")
        else:
            soup_remote, err_remote = _fetch_indeed_page(
                _get_scraper_api_key(), keyword, "Remote"
            )
        if err_remote:
            print(f"    Indeed remote: {err_remote}")
        else:
            remote_jobs = _extract_jobs_from_soup(soup_remote)
            for j in remote_jobs:
                j["channel"] = channel
            seen = {j["link"] for j in jobs if j.get("link")}
            for j in remote_jobs:
                if j.get("link") and j["link"] not in seen:
                    seen.add(j["link"])
                    jobs.append(j)
            print(f"    Indeed remote: {len(remote_jobs)} found, {len(jobs)} total after dedup")

    time.sleep(_POLITE_DELAY)
    return jobs
