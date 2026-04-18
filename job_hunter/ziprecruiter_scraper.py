# ============================================================
# JobScoutAI — ZipRecruiter Scraper (Selenium + ScraperAPI fallback)
#
# Primary: headless browser via job_hunter.browser (free).
# Fallback: ScraperAPI direct page fetch if no browser available.
# Extracts job URLs from embedded JSON-LD and enriches with
# salary/company data from the HTML cards.
#
# Entry point: scrape_ziprecruiter(keyword)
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
    from config.settings import JOB_LOCATION
except (ImportError, AttributeError):
    JOB_LOCATION = "Salt Lake City, UT"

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
    """Parse ZipRecruiter salary text into a numeric budget.

    Handles ranges like '$70K - $80K/yr' or '$32 - $39/hr'.
    Returns midpoint for ranges, single value otherwise, None if unparseable.
    """
    if not salary_text:
        return None
    # Expand K notation: $70K -> $70000
    expanded = re.sub(r"\$(\d+(?:\.\d+)?)K", lambda m: f"${float(m.group(1)) * 1000:.0f}", salary_text)
    matches = re.findall(r"\$[\d,]+(?:\.\d{2})?", expanded)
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


def _fetch_zip_page_selenium(driver, keyword, location):
    """Fetch a ZipRecruiter search results page using a headless browser.

    Returns (soup, error_message).  On success error_message is None.
    """
    from job_hunter.browser import fetch_page, save_debug_html

    url = (
        f"https://www.ziprecruiter.com/jobs-search"
        f"?search={keyword.replace(' ', '+')}"
        f"&location={location.replace(' ', '+')}"
    )
    html = fetch_page(driver, url, wait_selector="article.job_result, div.job_content", wait_seconds=10)
    if not html:
        html = fetch_page(driver, url, wait_seconds=5)
    if not html:
        return None, "browser returned empty page"

    soup = BeautifulSoup(html, "html.parser")
    # Check for job cards or JSON-LD (ZipRecruiter's reliable data source)
    has_cards = bool(soup.select("article.job_result, div.job_content, div.job_result_two_pane_v2"))
    has_ld = any(
        "itemListElement" in (s.string or "")
        for s in soup.select('script[type="application/ld+json"]')
    )
    if not has_cards and not has_ld:
        save_debug_html(html, "ziprecruiter")
        return None, "no job cards found (possible CAPTCHA — see data/debug_ziprecruiter_*.html)"

    return soup, None


def _fetch_zip_page(api_key, keyword, location):
    """Fetch a single ZipRecruiter search results page via ScraperAPI.

    Returns (soup, error_message).  On success error_message is None.
    """
    zip_url = (
        f"https://www.ziprecruiter.com/jobs-search"
        f"?search={keyword.replace(' ', '+')}"
        f"&location={location.replace(' ', '+')}"
    )
    api_url = (
        f"https://api.scraperapi.com"
        f"?api_key={api_key}"
        f"&url={quote(zip_url, safe='')}"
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
            print(f"    ZipRecruiter: ScraperAPI returned 500, retrying ({attempt + 1}/2)...")
            time.sleep(3)
            continue
        break

    return None, f"HTTP {last_status}"


def _extract_jobs_from_soup(soup):
    """Parse ZipRecruiter jobs using JSON-LD for URLs and HTML cards for details.

    ZipRecruiter embeds a JSON-LD ItemList with job titles and URLs. The HTML
    cards (div.job_result_two_pane_v2) are in the same order, providing company,
    location, and salary data.
    """
    jobs = []

    # ── Extract job URLs from JSON-LD ────────────────────────────
    ld_items = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and "itemListElement" in data:
            ld_items = data["itemListElement"]
            break

    # ── Extract details from HTML cards ──────────────────────────
    cards = soup.select("div.job_result_two_pane_v2")

    # Pair JSON-LD items with HTML cards by position
    count = max(len(ld_items), len(cards))
    for i in range(count):
        ld = ld_items[i] if i < len(ld_items) else {}
        card = cards[i] if i < len(cards) else None

        # Title — prefer JSON-LD (clean text), fall back to HTML
        title = (ld.get("name") or "").strip()
        if not title and card:
            title_el = card.select_one("h2")
            title = title_el.get_text(strip=True) if title_el else ""
        if not title:
            continue

        # URL from JSON-LD
        link = (ld.get("url") or "").strip()

        # Company, location, salary from HTML card
        company = ""
        loc = ""
        salary_text = ""
        snippet = ""

        if card:
            # Company: first p.text-body-sm.font-medium in the header area
            company_el = card.select_one("p.text-body-sm.font-medium")
            company = company_el.get_text(strip=True) if company_el else ""

            # Location and salary: p.text-body-md elements inside the info block
            info_block = card.select_one("div.flex.flex-col.mt-4")
            if info_block:
                ps = info_block.select("p.text-body-md")
                if ps:
                    loc = ps[0].get_text(strip=True)
                if len(ps) > 1:
                    salary_text = ps[1].get_text(strip=True)

            # Fallback: try any element with salary pattern
            if not salary_text:
                for el in card.select("p, span, div"):
                    txt = el.get_text(strip=True)
                    if re.search(r"\$\d+.*(/hr|/yr|per hour|per year|annually)", txt, re.I):
                        salary_text = txt
                        break

        is_hourly = bool(re.search(r"\b(per hour|an hour|/hr|/hour|hourly)\b", salary_text, re.I))

        jobs.append({
            "title":       title,
            "desc":        snippet,
            "budget":      _parse_salary(salary_text),
            "budget_text": salary_text or "Not specified",
            "link":        link,
            "is_hourly":   is_hourly,
            "source":      "ZipRecruiter",
            "source_key":  "ziprecruiter",
            "channel":     "scraperapi_direct",
            "company":     company,
            "location":    loc,
        })

    return jobs


def scrape_ziprecruiter(keyword):
    """Search ZipRecruiter for a single keyword.

    Tries a headless browser first (free), then falls back to ScraperAPI.
    Returns a list of standard job dicts. Never crashes the pipeline.
    """
    from job_hunter.browser import get_active_driver

    driver = get_active_driver()
    use_browser = driver is not None

    print(f"  Searching ZipRecruiter for: {keyword} [{'browser' if use_browser else 'ScraperAPI'}]")

    if use_browser:
        soup, err = _fetch_zip_page_selenium(driver, keyword, JOB_LOCATION)
        if err:
            print(f"    ZipRecruiter (browser): {err} — trying ScraperAPI fallback...")
            use_browser = False

    if not use_browser:
        api_key = _get_scraper_api_key()
        if not api_key:
            print("  ZipRecruiter: no browser and no ScraperAPI key — skipping.")
            print("  Install Firefox/Chrome or add a ScraperAPI key in Settings.")
            return []
        soup, err = _fetch_zip_page(api_key, keyword, JOB_LOCATION)
        if err:
            print(f"    ZipRecruiter: {err}")
            return []

    jobs = _extract_jobs_from_soup(soup)
    channel = "selenium" if use_browser else "scraperapi_direct"
    for j in jobs:
        j["channel"] = channel
    print(f"    ZipRecruiter: {len(jobs)} job(s) found for '{keyword}'")

    time.sleep(_POLITE_DELAY)
    return jobs
