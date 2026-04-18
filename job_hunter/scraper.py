# ============================================================
# JobScoutAI — Scraper
#
# Visits all enabled job platforms (Freelancer.com, Indeed,
# Craigslist) and grabs listings that match our keywords.
# Enabled platforms are controlled by PLATFORMS in settings.py.
#
# Entry point:  run_scraper()
# Dependencies: config/settings.py, job_hunter/sources.py
# ============================================================

import io
import json
import os
import random
import re
import sys
import time
from datetime import date, datetime, timedelta

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import requests
from bs4 import BeautifulSoup
from config.settings import KEYWORDS, FILTER_TERMS, MIN_BUDGET, MAX_BUDGET, PLATFORMS

_INR_TO_USD      = 84     # approximate conversion rate used for INR budget normalisation
_HOURLY_KEYWORDS = ("/hr", "per hour", "/hour", "p/h")
_PROFILES_DIR    = os.path.join("config", "profiles")


def is_hourly_text(text):
    """Return True if a budget string indicates an hourly-rate posting.

    Checks for the unambiguous multi-character markers only to avoid false
    positives on short words like 'hr' appearing in other contexts.
    """
    t = (text or "").lower()
    return any(m in t for m in _HOURLY_KEYWORDS)


def extract_budget(text):
    """Extract and normalise the budget from a raw budget string.

    For range budgets (e.g. '$250 - $750 USD' or '₹12,500 – ₹37,500 INR'),
    returns the midpoint of the two numbers as a more realistic estimate.
    For single-number budgets, returns that number as before.
    For INR budgets (containing the ₹ symbol or the word 'INR'), converts
    to USD using _INR_TO_USD (approx. 84 INR = 1 USD).
    Returns None if text is empty or no number can be parsed.
    """
    if not text or text == "Not specified":
        return None
    is_inr  = "₹" in text or "INR" in text.upper()
    matches = re.findall(r"[\d,]+(?:\.\d+)?", text)
    if not matches:
        return None
    numbers = [float(m.replace(",", "")) for m in matches if m.replace(",", "").strip()]
    value   = sum(numbers[:2]) / len(numbers[:2])   # midpoint if range, else single
    if is_inr:
        usd = round(value / _INR_TO_USD, 2)
        print(f"  [budget] INR detected: {value:.0f} INR -> ${usd} USD")
        return usd
    return value


_SEEN_JOBS_PATH  = "data/seen_jobs.json"
_SEEN_URLS_PATH  = "data/seen_urls.json"
_SEEN_URL_WINDOW = 7   # days — URLs older than this are eligible for reprocessing


def _polite_wait():
    """Sleep for a random 2–5 seconds between requests to avoid hammering servers."""
    delay = random.uniform(2, 5)
    print(f"  Waiting {delay:.1f} seconds before next request...")
    time.sleep(delay)


def _load_seen_links():
    """Load the set of already-processed job links from data/seen_jobs.json.

    Returns an empty set if the file does not exist yet.
    """
    if not os.path.exists(_SEEN_JOBS_PATH):
        return set()
    with open(_SEEN_JOBS_PATH, "r", encoding="utf-8") as f:
        return set(json.load(f))


def _save_seen_links(seen_links):
    """Persist the full set of seen job links back to data/seen_jobs.json.

    Creates the data/ folder if it does not exist yet.
    """
    os.makedirs("data", exist_ok=True)
    with open(_SEEN_JOBS_PATH, "w", encoding="utf-8") as f:
        json.dump(sorted(seen_links), f, indent=2, ensure_ascii=False)


def _load_seen_urls():
    """Load the URL→date map from data/seen_urls.json.

    Returns a dict mapping each URL string to the ISO date string on which
    it was last processed. Returns an empty dict if the file does not exist.
    """
    if not os.path.exists(_SEEN_URLS_PATH):
        return {}
    with open(_SEEN_URLS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_seen_urls(seen_urls):
    """Persist the URL→date map back to data/seen_urls.json.

    Creates the data/ folder if it does not exist yet.
    """
    os.makedirs("data", exist_ok=True)
    with open(_SEEN_URLS_PATH, "w", encoding="utf-8") as f:
        json.dump(seen_urls, f, indent=2, ensure_ascii=False, sort_keys=True)


def _is_url_seen(url, seen_urls, reprocess_days=0):
    """Return True if a URL should be skipped based on seen_urls.json.

    A URL is considered 'seen' (skip it) when it appears in seen_urls AND
    was last processed within _SEEN_URL_WINDOW days AND is NOT inside the
    reprocess window.

    reprocess_days > 0 treats URLs processed within that many days as unseen
    so they are picked up again. seen_urls.json is NOT modified for those
    entries — the original date is preserved.

    Returns False (treat as unseen) when:
      - URL is not in seen_urls
      - URL was processed more than _SEEN_URL_WINDOW days ago (stale)
      - reprocess_days > 0 and URL was processed within reprocess_days days
    """
    if url not in seen_urls:
        return False
    try:
        last_seen = date.fromisoformat(seen_urls[url])
    except (ValueError, TypeError):
        return False
    days_ago = (date.today() - last_seen).days
    if reprocess_days > 0 and days_ago <= reprocess_days:
        return False    # reprocess mode — treat as unseen
    return days_ago <= _SEEN_URL_WINDOW


def scrape_freelancer(keyword):
    """Search Freelancer.com for a single keyword and return job listings."""

    url = f"https://www.freelancer.com/jobs/{keyword.replace(' ', '-')}/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    print(f"  Searching Freelancer.com for: {keyword}")

    response = requests.get(url, headers=headers, timeout=10)

    if response.status_code != 200:
        print(f"  Could not reach Freelancer.com - status {response.status_code}")
        return []

    soup = BeautifulSoup(response.text, "html.parser")
    jobs = []

    for card in soup.select(".JobSearchCard-item"):
        title_el  = card.select_one(".JobSearchCard-primary-heading-link")
        desc_el   = card.select_one(".JobSearchCard-primary-description")
        budget_el = card.select_one(".JobSearchCard-primary-price")

        if not title_el:
            continue

        title       = title_el.get_text(strip=True)
        desc        = desc_el.get_text(strip=True) if desc_el else ""
        budget_text = budget_el.get_text(strip=True) if budget_el else "Not specified"
        budget      = extract_budget(budget_text)
        # Strip query parameters so URLs match the cleaned email-digest URLs in seen_urls.json
        link        = ("https://www.freelancer.com" + title_el["href"]).split("?")[0].rstrip("/")

        jobs.append({
            "title":       title,
            "desc":        desc,
            "budget":      budget,
            "budget_text": budget_text,
            "link":        link,
            "is_hourly":   is_hourly_text(budget_text),
            "source":      "Freelancer.com",
            "source_key":  "freelancer",
            "channel":     "web_scraper",
        })

    return jobs


def scrape_peopleperhour(keyword):
    """Search PeoplePerHour for a single keyword using their internal JSON API.

    Uses the v2 hourlies endpoint discovered via browser dev tools.
    Returns job listings in the same dict format as scrape_freelancer().
    """

    url    = "https://www.peopleperhour.com/v2/hourlies/listAll"
    params = {
        "app_id":               "23h2j27d",
        "app_key":              "48c4a5fb862168be0a029894f4eca210",
        "filter[search_term]":  keyword,
        "page[number]":         1,
        "page[size]":           24,
        "sort":                 "relevant",
    }

    print(f"  Searching PeoplePerHour for: {keyword}")

    response = requests.get(url, params=params, timeout=10)

    if response.status_code != 200:
        print(f"  Could not reach PeoplePerHour API - status {response.status_code}")
        return []

    jobs = []

    for item in response.json().get("data", []):
        attrs = item.get("attributes", {})

        title  = attrs.get("title", "").strip()
        desc   = attrs.get("description", "").strip()
        budget = attrs.get("price")
        link   = attrs.get("url", "")

        if not title:
            continue

        jobs.append({
            "title":   title,
            "desc":    desc,
            "budget":  float(budget) if budget is not None else None,
            "link":    link,
            "source":  "PeoplePerHour",
            "channel": "web_scraper",
        })

    return jobs


def _load_all_profiles():
    """Load all search profile JSON files from config/profiles/.

    Returns a list of profile dicts.  Each dict gains a '_key' field
    (filename without .json) used as the profile identifier in CLI and UI.
    Returns an empty list if the directory does not exist.
    """
    profiles = []
    if not os.path.isdir(_PROFILES_DIR):
        return profiles
    for fname in sorted(os.listdir(_PROFILES_DIR)):
        if not fname.endswith(".json"):
            continue
        try:
            with open(os.path.join(_PROFILES_DIR, fname), "r", encoding="utf-8") as fh:
                p = json.load(fh)
                p["_key"] = fname[:-5]
                profiles.append(p)
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            print(f"  [Profiles] Could not load {fname}: {exc}")
    return profiles


def filter_jobs(jobs, filter_terms=None):
    """Keep only jobs that match at least one term from filter_terms.

    If filter_terms is None, uses the global FILTER_TERMS from settings.
    Budget filtering is handled downstream by rate_jobs() in filter.py.
    """
    terms    = filter_terms if filter_terms is not None else FILTER_TERMS
    filtered = []

    for job in jobs:
        combined = (job["title"] + " " + job.get("desc", "")).lower()
        matches  = [term for term in terms if term.lower() in combined]

        if matches:
            job["matched_terms"] = matches
            filtered.append(job)

    return filtered


def save_results(jobs):
    """Save a list of AI-rated jobs to a dated JSON file in the data/ folder.

    The filename format is jobs_YYYY-MM-DD.json so each day's results are
    kept separately. The data/ folder is created if it does not yet exist.
    All fields present on each job dict are saved, including score, reason,
    and verdict added by rate_jobs() in job_hunter/filter.py.
    """
    os.makedirs("data", exist_ok=True)
    filename = f"data/jobs_{date.today()}.json"

    with open(filename, "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=2, ensure_ascii=False)

    print(f"Results saved to {filename}")
    return filename


def _save_raw_backup(jobs):
    """Save unrated scraped jobs to data/raw_backup.json as a safety net.

    Called before AI rating so that raw scraped data is never lost if the
    rating pipeline crashes. The file is overwritten on each run.
    """
    os.makedirs("data", exist_ok=True)
    with open("data/raw_backup.json", "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=2, ensure_ascii=False)
    print(f"  Raw backup saved ({len(jobs)} jobs) to data/raw_backup.json")


def run_scraper(reprocess_days=0, profile_keys=None):
    """Main entry point — searches all sources and returns AI-rated jobs.

    reprocess_days: when > 0, URLs last processed within this many days are
                    treated as unseen and re-fetched. Their seen_urls.json
                    entries are NOT overwritten (original date preserved).
                    Pass via: python -m job_hunter.scraper --reprocess N

    profile_keys: list of profile _key strings, or ["all"] to run all enabled
                  profiles, or None to use global settings from settings.py.
                  Each profile overrides KEYWORDS and FILTER_TERMS for its run.
                  Email digest always runs once regardless of profiles.

    Pipeline:
      1. Load seen_urls.json for date-aware URL deduplication
      2. Gmail digest — runs once (independent of profiles)
      3. Web scraper  — runs per active profile (or once with global settings)
      4. Deduplicate against seen_urls.json
      5. Keyword filter            (filter_jobs with profile-specific terms)
      6. Two-tier AI rating        (rate_jobs — Tier 1 standard / Tier 2 quick win)
      7. Persist all processed URLs to seen_urls.json
      8. Persist rated job links  to seen_jobs.json
      9. Save combined results to data/
      10. Send notification email
      11. Print summary
    """
    from job_hunter.email_scraper import scrape_email_digest
    from job_hunter.filter import rate_jobs

    # ── Resolve active profiles ───────────────────────────────
    all_profiles = _load_all_profiles()
    if profile_keys == ["all"]:
        active_profiles = [p for p in all_profiles if p.get("enabled", True)]
    elif profile_keys:
        active_profiles = [
            p for p in all_profiles
            if p.get("_key") in profile_keys or p.get("name") in profile_keys
        ]
    else:
        active_profiles = []

    # None sentinel = use global settings (no profiles configured or selected)
    if not active_profiles:
        active_profiles = [None]

    # ── Load URL dedup state ──────────────────────────────────
    seen_urls  = _load_seen_urls()
    start_time = time.time()

    # ── Auto-prune stale entries (>90 days) ───────────────────
    _prune_cutoff = (date.today() - timedelta(days=90)).isoformat()
    _before_count = len(seen_urls)
    seen_urls = {url: d for url, d in seen_urls.items() if d >= _prune_cutoff}
    _pruned = _before_count - len(seen_urls)
    if _pruned > 0:
        _save_seen_urls(seen_urls)
        print(f"  seen_urls.json: {_pruned} stale entries removed (>90 days)")
    else:
        print(f"  seen_urls.json: {len(seen_urls)} entries, none stale")

    # ── Archive old data files (>30 days) ───────────────────────
    _archive_cutoff = (date.today() - timedelta(days=30)).isoformat()
    _archive_dir    = os.path.join("data", "archive")
    _archived_count = 0
    _monthly_stats_path = os.path.join("data", "monthly_stats.json")

    try:
        _monthly_stats = json.load(open(_monthly_stats_path, encoding="utf-8")) if os.path.exists(_monthly_stats_path) else {}
    except (json.JSONDecodeError, OSError):
        _monthly_stats = {}

    if os.path.isdir("data"):
        for _af in os.listdir("data"):
            _af_path = os.path.join("data", _af)
            if not os.path.isfile(_af_path):
                continue

            # Match jobs_YYYY-MM-DD.json and skip_analysis_YYYY-MM-DD.json
            _date_match = re.match(r"(jobs|skip_analysis)_(\d{4}-\d{2}-\d{2})\.json$", _af)
            if not _date_match:
                continue

            _file_type = _date_match.group(1)
            _file_date = _date_match.group(2)

            if _file_date >= _archive_cutoff:
                continue  # too recent

            _month_key = _file_date[:7]  # e.g. "2026-03"
            if _month_key not in _monthly_stats:
                _monthly_stats[_month_key] = {
                    "total_scraped": 0, "total_matches": 0,
                    "sources": {}, "top_skills_gap": {},
                    "runs": 0,
                }

            # Aggregate stats from old files
            try:
                with open(_af_path, "r", encoding="utf-8") as _fh:
                    _old_data = json.load(_fh)

                if _file_type == "jobs" and isinstance(_old_data, list):
                    _monthly_stats[_month_key]["total_scraped"] += len(_old_data)
                    _monthly_stats[_month_key]["total_matches"] += sum(
                        1 for j in _old_data if j.get("verdict") in ("apply", "quick_win")
                    )
                    for j in _old_data:
                        src = j.get("source", "Unknown")
                        _monthly_stats[_month_key]["sources"][src] = \
                            _monthly_stats[_month_key]["sources"].get(src, 0) + 1
                    _monthly_stats[_month_key]["runs"] += 1

                elif _file_type == "skip_analysis" and isinstance(_old_data, dict):
                    for skill, cnt in _old_data.get("skills_gap", {}).items():
                        _monthly_stats[_month_key]["top_skills_gap"][skill] = \
                            _monthly_stats[_month_key]["top_skills_gap"].get(skill, 0) + cnt
            except (json.JSONDecodeError, OSError):
                pass

            # Move to archive
            os.makedirs(_archive_dir, exist_ok=True)
            try:
                os.rename(_af_path, os.path.join(_archive_dir, _af))
                _archived_count += 1
            except OSError:
                pass

    if _archived_count > 0:
        with open(_monthly_stats_path, "w", encoding="utf-8") as _fh:
            json.dump(_monthly_stats, _fh, indent=2, ensure_ascii=False)
        print(f"  Archived {_archived_count} old data files to data/archive/")
    else:
        print(f"  No data files older than 30 days to archive")

    # ── Email digest (self-contained pipeline, runs once) ─────
    print("\n== PHASE 1/4: Scraping job boards ==")
    print("\n-- Email digest ---------------------------------------------")
    email_rated, email_stats = scrape_email_digest(seen_urls, reprocess_days)

    # ── Web scraper (modular, loops over profiles) ────────────
    from job_hunter.sources import get_enabled_sources, load_scrape_fn
    from job_hunter.browser import get_driver, set_active_driver, close_driver

    print("\n-- Web scraper ----------------------------------------------")
    enabled_sources        = get_enabled_sources(PLATFORMS)

    # Start one shared browser session for the entire run.
    # Individual scrapers call get_active_driver() to reuse it.
    # Only create a browser if at least one Selenium-capable source is enabled.
    _selenium_sources = {"indeed", "ziprecruiter", "upwork", "craigslist"}
    _needs_browser    = any(s["key"] in _selenium_sources for s in enabled_sources)
    _browser_driver   = get_driver() if _needs_browser else None
    set_active_driver(_browser_driver)
    web_all                = []   # all rated jobs from web sources (saved to file)
    web_passing            = []   # passing jobs only (for summary counts)
    all_processed_web      = []
    source_stats           = []
    total_parse_errors_web = 0
    within_run_seen        = set()   # cross-source dedup within this run
    web_skip_summaries     = []      # skip_summary per source, merged after loop
    run_errors             = []      # collected error details for scraper_log.json

    # ── Keyword dedup across profiles ─────────────────────────
    # Collect all keywords per source to avoid searching the same keyword twice.
    # Maps (source_key, keyword) -> list of profile labels that want it.
    _kw_searched = {}  # (source_key, keyword_lower) -> True once searched

    # ── Clean up old search cache files (>3 days) ─────────────
    _cache_cutoff = (date.today() - timedelta(days=3)).isoformat().replace("-", "")
    for _cf in os.listdir("data") if os.path.isdir("data") else []:
        if _cf.startswith("search_cache_") and _cf.endswith(".json"):
            _cf_date = _cf.replace("search_cache_", "").replace(".json", "").replace("-", "")
            if _cf_date < _cache_cutoff:
                try:
                    os.remove(os.path.join("data", _cf))
                except OSError:
                    pass

    for profile_item in active_profiles:
        try:
            from job_hunter.background import is_abort_requested as _is_abort
            if _is_abort():
                print("  \u26a0 Scraper stopped by user request.")
                break
        except ImportError:
            pass

        if profile_item is not None:
            kw_active = profile_item.get("keywords", KEYWORDS) or KEYWORDS
            ft_active = profile_item.get("filter_terms", FILTER_TERMS) or FILTER_TERMS
            profile_label = profile_item.get("name", "")
            print(f"\n  Profile: {profile_item.get('icon', '')} {profile_label}")
        else:
            kw_active     = KEYWORDS
            ft_active     = FILTER_TERMS
            profile_label = ""

        for src_idx, source in enumerate(enabled_sources):
            try:
                from job_hunter.background import is_abort_requested as _is_abort
                if _is_abort():
                    print("  \u26a0 Scraper stopped by user request.")
                    break
            except ImportError:
                pass
            try:
                scrape_fn = load_scrape_fn(source)
            except (ImportError, AttributeError) as exc:
                print(f"  {source['name']}: could not load scraper — {exc}")
                print(f"  Skipping {source['name']} and continuing with other sources...")
                run_errors.append({
                    "source": source["name"], "error_type": "load_error",
                    "message": str(exc),
                })
                source_stats.append({
                    "name": source["name"], "raw": 0, "url_skipped": 0,
                    "new_count": 0, "filtered": 0, "standard": 0,
                    "quick_wins": 0, "parse_errors": 0, "status": "load_error",
                })
                continue

            source_raw = []
            source_ok  = True

            for i, keyword in enumerate(kw_active):
                try:
                    from job_hunter.background import is_abort_requested as _is_abort
                    if _is_abort():
                        print("  \u26a0 Scraper stopped by user request.")
                        break
                except ImportError:
                    pass
                _dedup_key = (source["key"], keyword.lower().strip())
                if _dedup_key in _kw_searched:
                    print(f"  {source['name']}: '{keyword}' already searched — skipping (credit saver)")
                    continue
                _kw_searched[_dedup_key] = True
                try:
                    source_raw += scrape_fn(keyword)
                except Exception as exc:
                    print(f"  {source['name']} error on keyword '{keyword}': {exc}")
                    print(f"  Continuing with remaining keywords...")
                    source_ok = False
                    run_errors.append({
                        "source": source["name"], "error_type": type(exc).__name__,
                        "message": f"keyword '{keyword}': {exc}",
                    })
                if i < len(kw_active) - 1:
                    _polite_wait()

            # Tag jobs with the active profile name (if running in profile mode)
            if profile_label:
                for _j in source_raw:
                    _j["profile"] = profile_label

            raw_count = len(source_raw)
            # Dedup source_raw by URL — same URL can appear across keyword searches
            _seen_raw = set()
            _deduped  = []
            for _j in source_raw:
                _link = _j.get("link", "").rstrip("/").split("?")[0]
                if _link and _link in _seen_raw:
                    continue
                if _link:
                    _seen_raw.add(_link)
                _deduped.append(_j)
            if len(_deduped) < raw_count:
                print(f"  URL dedup: {raw_count} → {len(_deduped)} unique "
                      f"({raw_count - len(_deduped)} duplicates removed)")
            source_raw = _deduped

            url_skipped = sum(
                1 for job in source_raw
                if _is_url_seen(job["link"], seen_urls, reprocess_days)
                or job["link"] in within_run_seen
            )
            new_jobs = [
                job for job in source_raw
                if not _is_url_seen(job["link"], seen_urls, reprocess_days)
                and job["link"] not in within_run_seen
            ]
            within_run_seen.update(job["link"] for job in source_raw)

            filtered_src = filter_jobs(new_jobs, ft_active)
            _save_raw_backup(source_raw)   # safety net before each source's rating pass

            try:
                all_src, passing_src, src_errs, src_skip_summary = rate_jobs(filtered_src)
            except Exception as exc:
                print(f"  AI rating crashed for {source['name']}: {exc}")
                print(f"  Falling back to unrated filtered jobs...")
                run_errors.append({
                    "source": source["name"], "error_type": "rating_crash",
                    "message": str(exc),
                })
                for j in filtered_src:
                    j.setdefault("score", 0)
                    j.setdefault("reason", "Rating failed")
                    j.setdefault("verdict", "unrated")
                    j.setdefault("tier", "unrated")
                all_src          = filtered_src
                passing_src      = []
                src_errs         = len(filtered_src)
                src_skip_summary = {
                    "categories": {}, "skills_gap": {},
                    "total_rated": 0, "total_skipped": 0,
                }

            standard_cnt = sum(1 for j in passing_src if j.get("tier") == "standard")
            qw_cnt       = sum(1 for j in passing_src if j.get("tier") == "quick_win")

            source_stats.append({
                "name":         source["name"],
                "raw":          raw_count,
                "url_skipped":  url_skipped,
                "new_count":    len(new_jobs),
                "filtered":     len(filtered_src),
                "standard":     standard_cnt,
                "quick_wins":   qw_cnt,
                "parse_errors": src_errs,
                "status":       "partial" if not source_ok else "ok",
                "profile":      profile_label,
            })

            web_all                += all_src
            web_passing            += passing_src
            all_processed_web      += [job["link"] for job in new_jobs]
            total_parse_errors_web += src_errs
            web_skip_summaries.append(src_skip_summary)

            if src_idx < len(enabled_sources) - 1:
                _polite_wait()

    # ── Close the shared browser session ─────────────────────
    close_driver(_browser_driver)

    _total_raw_web = sum(s["raw"] for s in source_stats)
    _total_passing = (
        email_stats["standard"] + email_stats["quick_wins"]
        + sum(s["standard"] + s["quick_wins"] for s in source_stats)
    )
    print(f"\n== PHASES 1-3 COMPLETE: {_total_raw_web} web jobs scraped, {_total_passing} matches found ==")

    # ── Merge results ─────────────────────────────────────────
    # email_rated contains all rated email jobs (including skipped); same for web_all
    all_rated = email_rated + web_all

    # ── Aggregate skip summaries and save analysis ────────────
    _empty_ss = {"categories": {}, "skills_gap": {}, "total_rated": 0, "total_skipped": 0}
    all_summaries = [email_stats.get("skip_summary", _empty_ss)] + web_skip_summaries
    combined_skip = {"categories": {}, "skills_gap": {}, "total_rated": 0, "total_skipped": 0}
    for ss in all_summaries:
        combined_skip["total_rated"]   += ss.get("total_rated", 0)
        combined_skip["total_skipped"] += ss.get("total_skipped", 0)
        for cat, cnt in ss.get("categories", {}).items():
            combined_skip["categories"][cat] = combined_skip["categories"].get(cat, 0) + cnt
        for skill, cnt in ss.get("skills_gap", {}).items():
            combined_skip["skills_gap"][skill] = combined_skip["skills_gap"].get(skill, 0) + cnt

    skip_analysis_path = f"data/skip_analysis_{date.today()}.json"
    try:
        os.makedirs("data", exist_ok=True)
        with open(skip_analysis_path, "w", encoding="utf-8") as f:
            json.dump(combined_skip, f, indent=2, ensure_ascii=False)
        print(f"  Skip analysis saved to {skip_analysis_path}")
    except Exception as e:
        print(f"  Could not save skip analysis: {e}")

    # ── Persist processed URLs to seen_urls.json ──────────────
    # Mark every URL we processed today. In reprocess mode, do NOT
    # overwrite the existing date for URLs within the reprocess window —
    # their original date is preserved so the window shrinks naturally.
    today_str     = str(date.today())
    all_processed = email_stats["processed_urls"] + all_processed_web

    for url in all_processed:
        if reprocess_days > 0 and url in seen_urls:
            try:
                days_ago = (date.today() - date.fromisoformat(seen_urls[url])).days
            except (ValueError, TypeError):
                days_ago = 999
            if days_ago <= reprocess_days:
                continue   # preserve original date
        seen_urls[url] = today_str

    _save_seen_urls(seen_urls)

    # Keep seen_jobs.json updated with rated job links (backward compat)
    seen_links = _load_seen_links()
    seen_links.update(job["link"] for job in all_rated)
    _save_seen_links(seen_links)

    try:
        from job_hunter.background import is_abort_requested as _is_abort
        if _is_abort():
            print("  \u26a0 Scraper stopped by user request — saving partial results.")
    except ImportError:
        pass

    print("\n== PHASE 4/4: Saving results and sending notification ==")
    try:
        filename = save_results(all_rated)
    except Exception as exc:
        print(f"  ERROR saving results: {exc}")
        filename = "data/(save failed)"

    total_web_standard  = sum(1 for j in web_passing if j.get("tier") == "standard")
    total_web_qw        = sum(1 for j in web_passing if j.get("tier") == "quick_win")
    total_standard      = email_stats["standard"]    + total_web_standard
    total_quick_wins    = email_stats["quick_wins"]  + total_web_qw
    total_parse_errors  = email_stats["parse_errors"] + total_parse_errors_web

    duration = time.time() - start_time
    _dur_min = int(duration // 60)
    _dur_sec = int(duration % 60)
    _dur_str = f"{_dur_min}m {_dur_sec}s"

    w = 42
    print(f"\n{'=' * w}")
    print(f"  JobScoutAI Job Hunt Summary")
    print(f"{'=' * w}")
    print(f"  {'Date:':<21} {date.today()}")
    print()
    print(f"  Source: Email Digest")
    print(f"  {'Emails scanned:':<21} {email_stats['emails_scanned']}")
    print(f"  {'Jobs extracted:':<21} {email_stats['extracted']}")
    print(f"  {'New URLs:':<21} {email_stats['new']}")
    print(f"  {'Skipped (seen):':<21} {email_stats['url_skipped']}")
    print(f"  {'After filter:':<21} {email_stats['filtered']}")
    print(f"  {'Standard (7+):':<21} {email_stats['standard']}")
    print(f"  {'Quick wins (6+):':<21} {email_stats['quick_wins']}")
    for ss in source_stats:
        print()
        print(f"  Source: {ss['name']}")
        print(f"  {'Searches run:':<21} {len(KEYWORDS)}")
        print(f"  {'Jobs found:':<21} {ss['raw']}")
        print(f"  {'New URLs:':<21} {ss['new_count']}")
        print(f"  {'Skipped (seen):':<21} {ss['url_skipped']}")
        print(f"  {'After filter:':<21} {ss['filtered']}")
        print(f"  {'Standard (7+):':<21} {ss['standard']}")
        print(f"  {'Quick wins (6+):':<21} {ss['quick_wins']}")
    print()
    print(f"  Combined Total")
    print(f"  {'Standard jobs:':<21} {total_standard}")
    print(f"  {'Quick wins:':<21} {total_quick_wins}")
    print(f"  {'Parse errors:':<21} {total_parse_errors}")
    print(f"  {'Results saved to:':<21} {filename}")
    print(f"  {'Total time:':<21} {_dur_str}")
    print(f"{'=' * w}")

    try:
        from job_hunter.notifier import send_notification
        send_notification()
    except Exception as exc:
        print(f"  Notification error (results still saved): {exc}")

    print(f"\n== PHASE 4/4 COMPLETE: Done in {_dur_str} ==")

    # ── Scraper run log ───────────────────────────────────────
    _email_details = {
        "emails_scanned": email_stats["emails_scanned"],
        "extracted":      email_stats["extracted"],
        "new":            email_stats["new"],
        "filtered":       email_stats["filtered"],
        "standard":       email_stats["standard"],
        "quick_wins":     email_stats["quick_wins"],
    }
    _profile_names = [
        p.get("name", p.get("_key", "")) for p in active_profiles if p is not None
    ]
    _source_names = [s["name"] for s in enabled_sources]

    # Primary: save to SQLite
    try:
        from tracker.database import save_scraper_run
        save_scraper_run({
            "run_date":         str(date.today()),
            "run_time":         datetime.now().strftime("%H:%M"),
            "duration_seconds": round(duration, 1),
            "profiles":         ", ".join(_profile_names) if _profile_names else None,
            "sources":          ", ".join(_source_names) if _source_names else None,
            "total_found":      sum(s["raw"] for s in source_stats) + email_stats.get("extracted", 0),
            "total_filtered":   sum(s["filtered"] for s in source_stats) + email_stats.get("filtered", 0),
            "total_rated":      len(all_rated),
            "total_matches":    total_standard + total_quick_wins,
            "total_skipped":    combined_skip.get("total_skipped", 0),
            "total_errors":     total_parse_errors,
            "error_details":    json.dumps(run_errors) if run_errors else None,
            "source_details":   json.dumps(source_stats),
            "email_details":    json.dumps(_email_details),
            "skip_categories":  json.dumps(combined_skip.get("categories", {})),
            "summary":          None,
            "result_file":      filename,
        })
        print(f"  Run logged to database (scraper_runs)")
    except Exception as db_err:
        print(f"  Could not log to database: {db_err}")

    # Fallback: also append to JSON log for backward compat
    log_entry = {
        "timestamp":        datetime.now().isoformat(),
        "date":             str(date.today()),
        "duration_seconds": round(duration, 1),
        "email":            _email_details,
        "sources":          source_stats,
        "total_rated":      len(all_rated),
        "total_standard":   total_standard,
        "total_quick_wins": total_quick_wins,
        "parse_errors":     total_parse_errors,
        "errors":           run_errors,
        "skip_categories":  combined_skip.get("categories", {}),
        "result_file":      filename,
    }
    log_path = "data/scraper_log.json"
    try:
        existing_log = json.load(open(log_path, encoding="utf-8")) if os.path.exists(log_path) else []
    except (json.JSONDecodeError, OSError):
        existing_log = []
    existing_log.append(log_entry)
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(existing_log, f, indent=2, ensure_ascii=False)

    return all_rated


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="JobScoutAI job scraper")
    parser.add_argument(
        "--reprocess", type=int, default=0, metavar="DAYS",
        help="Re-fetch URLs last seen within DAYS days (does not update their seen_urls date)"
    )
    parser.add_argument(
        "--profile", type=str, default="", metavar="KEYS",
        help="Comma-separated profile key(s) to run, or 'all' for all enabled profiles"
    )
    args = parser.parse_args()

    profile_keys = None
    if args.profile:
        profile_keys = [k.strip() for k in args.profile.split(",") if k.strip()]

    jobs = run_scraper(reprocess_days=args.reprocess, profile_keys=profile_keys)
    print("\n--- RESULTS ---")
    for job in jobs:
        print(f"\n{job['source']} | {job['title']}")
        budget_display = f"${job['budget']}" if job['budget'] is not None else "Not specified"
        print(f"Budget: {budget_display}")
        print(f"Matched: {job.get('matched_terms', [])}")
        print(f"Score:   {job['score']}/10 - {job['reason']}")
        print(f"Link: {job['link']}")
