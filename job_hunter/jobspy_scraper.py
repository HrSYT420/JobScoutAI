# ============================================================
# JobScoutAI — JobSpy Wrapper
#
# Wraps the python-jobspy library to provide one scrape function
# per supported site.  All functions return lists of job dicts
# in the same standard format as scrape_freelancer().
#
# Supported sites: Indeed, LinkedIn, Glassdoor, ZipRecruiter,
#                  Google Jobs
#
# Entry points: scrape_indeed(keyword), scrape_linkedin(keyword),
#               scrape_glassdoor(keyword), scrape_ziprecruiter(keyword),
#               scrape_google_jobs(keyword)
# Dependencies: python-jobspy (pip install python-jobspy),
#               config/settings.py (JOB_LOCATION)
# ============================================================

import json
import os

try:
    from config.settings import JOB_LOCATION, INCLUDE_REMOTE
except (ImportError, AttributeError):
    JOB_LOCATION     = "Salt Lake City, UT"
    INCLUDE_REMOTE   = True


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


def _get_proxy():
    """Return a ScraperAPI proxy URL string if a key is configured, else None."""
    key = _get_scraper_api_key()
    if key:
        return f"http://scraperapi:{key}@proxy-server.scraperapi.com:8001"
    return None


def _jobspy_to_standard(df, source_name, source_key):
    """Convert a JobSpy DataFrame to our standard list of job dicts.

    Handles salary ranges (min_amount / max_amount) and computes the midpoint
    as budget.  Detects hourly jobs from the 'interval' column value 'hourly'.
    Returns an empty list if df is None or empty.
    """
    if df is None or df.empty:
        return []

    jobs = []
    for _, row in df.iterrows():
        min_amt  = row.get("min_amount")
        max_amt  = row.get("max_amount")
        interval = str(row.get("interval", "") or "").lower()
        is_hourly = interval == "hourly"

        budget      = None
        budget_text = "Not specified"

        try:
            if min_amt and max_amt:
                budget      = (float(min_amt) + float(max_amt)) / 2
                budget_text = f"${float(min_amt):,.0f} – ${float(max_amt):,.0f} {interval}".strip()
            elif min_amt:
                budget      = float(min_amt)
                budget_text = f"From ${float(min_amt):,.0f} {interval}".strip()
            elif max_amt:
                budget      = float(max_amt)
                budget_text = f"Up to ${float(max_amt):,.0f} {interval}".strip()
        except (ValueError, TypeError):
            pass

        title = str(row.get("title", "") or "").strip()
        if not title:
            continue

        jobs.append({
            "title":       title,
            "desc":        str(row.get("description", "") or ""),
            "budget":      budget,
            "budget_text": budget_text,
            "link":        str(row.get("job_url", "") or ""),
            "is_hourly":   is_hourly,
            "source":      source_name,
            "source_key":  source_key,
            "channel":     "web_scraper",
            "company":     str(row.get("company", "") or ""),
            "city":        str(row.get("city", "") or ""),
            "state":       str(row.get("state", "") or ""),
        })

    return jobs


def _scrape_via_jobspy(site_name, keyword, source_name, source_key, results_wanted=20):
    """Shared JobSpy wrapper for a single site and keyword.

    When INCLUDE_REMOTE is True, runs a second search with location="Remote"
    and merges both result sets, deduplicating by job URL.
    Catches all exceptions so a single site failure never crashes the pipeline.
    Returns a list of standard job dicts, empty on any error.
    """
    from jobspy import scrape_jobs

    print(f"  Searching {source_name} for: {keyword}")
    jobs      = []
    seen_urls = set()
    proxy     = _get_proxy()
    proxies   = [proxy] if proxy else None

    def _fetch(location, is_remote=False):
        try:
            try:
                df = scrape_jobs(
                    site_name=[site_name],
                    search_term=keyword,
                    location=location,
                    results_wanted=results_wanted,
                    is_remote=is_remote,
                    proxies=proxies,
                )
            except TypeError as te:
                if "proxies" in str(te):
                    print(f"    {source_name}: proxies not supported, retrying without...")
                    df = scrape_jobs(
                        site_name=[site_name],
                        search_term=keyword,
                        location=location,
                        results_wanted=results_wanted,
                        is_remote=is_remote,
                    )
                else:
                    raise
            return _jobspy_to_standard(df, source_name, source_key)
        except Exception as exc:
            err = str(exc).lower()
            if "403" in err and not proxy:
                print(
                    f"  {source_name}: blocked (403). "
                    "Add ScraperAPI key in Settings to unlock."
                )
            elif "403" in err:
                print(f"  {source_name}: blocked even with proxy — site may have changed anti-bot measures.")
            else:
                print(f"  {source_name} scraper error ({location}): {exc}")
            return []

    for job in _fetch(JOB_LOCATION):
        url = job.get("link", "")
        if url not in seen_urls:
            seen_urls.add(url)
            jobs.append(job)

    if INCLUDE_REMOTE:
        print(f"  Also searching remote positions...")
        for job in _fetch("", is_remote=True):
            url = job.get("link", "")
            if url not in seen_urls:
                seen_urls.add(url)
                jobs.append(job)

    print(f"  {source_name}: {len(jobs)} job(s) found.")
    return jobs


def scrape_indeed(keyword):
    """Search Indeed via JobSpy for jobs matching keyword in JOB_LOCATION."""
    return _scrape_via_jobspy("indeed", keyword, "Indeed", "indeed")


def scrape_linkedin(keyword):
    """Search LinkedIn via JobSpy for jobs matching keyword in JOB_LOCATION."""
    return _scrape_via_jobspy("linkedin", keyword, "LinkedIn", "linkedin", results_wanted=20)


def scrape_glassdoor(keyword):
    """Search Glassdoor via JobSpy for jobs matching keyword in JOB_LOCATION."""
    return _scrape_via_jobspy("glassdoor", keyword, "Glassdoor", "glassdoor")


def scrape_ziprecruiter(keyword):
    """Search ZipRecruiter via JobSpy for jobs matching keyword in JOB_LOCATION."""
    return _scrape_via_jobspy("zip_recruiter", keyword, "ZipRecruiter", "ziprecruiter")


def scrape_google_jobs(keyword):
    """Search Google Jobs via JobSpy for jobs matching keyword in JOB_LOCATION."""
    return _scrape_via_jobspy("google", keyword, "Google Jobs", "google_jobs")
