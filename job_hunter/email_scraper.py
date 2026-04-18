# ============================================================
# JobScoutAI — Gmail Digest Scraper (modular)
#
# Connects to Gmail, finds job digest emails from any
# configured email source (Freelancer.com, Indeed, etc.),
# parses each with a source-specific parser, deduplicates,
# optionally enriches with full page fetches, then runs the
# standard AI rating pipeline.
#
# Entry point:  scrape_email_digest()
# Sources:      config/email_sources.json
# Dependencies: config/settings.py, GMAIL_CLIENT_SECRET_PATH
#               in .env, gmail-token.json (auto-created)
# ============================================================

import json
import os
import re

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from job_hunter.scraper import (
    _is_url_seen,
    _polite_wait,
    extract_budget,
    filter_jobs,
    is_hourly_text,
)

load_dotenv()

_CLIENT_SECRET_PATH = os.getenv("GMAIL_CLIENT_SECRET_PATH", "client_secret.json")
_EMAIL_SOURCES_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "email_sources.json")
_HEADERS            = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

# Fallback used when email_sources.json is missing.
_FALLBACK_SOURCES = [
    {
        "name":        "Freelancer.com",
        "sender":      "noreply@notifications.freelancer.com",
        "enabled":     True,
        "parser":      "freelancer",
        "fetch_pages": True,
    }
]


# ── Config loading ────────────────────────────────────────────

def _load_email_sources():
    """Load email source definitions from config/email_sources.json.

    Returns a list of source dicts. Falls back to a single Freelancer
    source if the file is missing or unreadable.
    """
    try:
        with open(_EMAIL_SOURCES_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return _FALLBACK_SOURCES


# ── Gmail helpers ─────────────────────────────────────────────

def _get_emails_from_source(gmail, sender):
    """Search Gmail for recent emails from a specific sender address.

    Strategy (tried in order):
      1. Unread emails from sender in the last 7 days.
      2. All emails (read + unread) from sender in the last 7 days.

    Emails are never marked as read. seen_urls.json handles deduplication.
    Returns a list of simplegmail Message objects (may be empty).
    """
    query_unread = f"from:{sender} is:unread newer_than:7d"
    try:
        messages = gmail.get_messages(query=query_unread)
    except Exception as exc:
        print(f"    Gmail search error (unread): {exc}")
        return []

    if messages:
        print(f"    Found {len(messages)} unread email(s) from {sender}.")
        return messages

    print(f"    No unread found — scanning all emails from {sender} in last 7 days.")
    query_all = f"from:{sender} newer_than:7d"
    try:
        messages = gmail.get_messages(query=query_all)
    except Exception as exc:
        print(f"    Gmail search error (all): {exc}")
        return []

    if not messages:
        print(f"    No emails found from {sender} in the last 7 days.")
    else:
        print(f"    Found {len(messages)} email(s) to scan.")
    return messages or []


# ── Freelancer email parser ───────────────────────────────────

def _clean_url(href):
    """Strip tracking parameters from a Freelancer project URL."""
    return href.split("?")[0].rstrip("/")


def _extract_budget_from_container(container):
    """Scan a BeautifulSoup element for a budget/currency string."""
    for text_node in container.find_all(string=re.compile(r"[\$\u20b9\xa3\u20ac]\d")):
        candidate = text_node.strip()
        if candidate:
            return candidate
    return ""


def _parse_freelancer_email_html(html_body):
    """Extract job listings from a single Freelancer digest email HTML body.

    Two-pass strategy:
      Pass 1 — Scan every /projects/ anchor, build a dict keyed by clean URL.
               "See more" links are preferred as they link directly to the job.
      Pass 2 — For each unique URL walk up the DOM to find the job card, then
               pull title, snippet, and budget from that container.

    Returns a list of raw job dicts (not yet deduped or rated).
    """
    soup          = BeautifulSoup(html_body, "html.parser")
    jobs          = []
    url_to_anchor = {}

    for link_el in soup.find_all("a", href=re.compile(r"freelancer\.com/projects/")):
        href      = link_el.get("href", "")
        clean_url = _clean_url(href)
        if not clean_url:
            continue
        is_see_more = link_el.get_text(strip=True).lower() == "see more"
        if clean_url not in url_to_anchor or is_see_more:
            url_to_anchor[clean_url] = link_el

    for clean_url, anchor_el in url_to_anchor.items():
        container = anchor_el
        for _ in range(6):
            parent = container.parent
            if parent is None:
                break
            block_children = parent.find_all(["td", "div", "p", "span"], recursive=False)
            if len(block_children) >= 2:
                container = parent
                break
            container = parent

        anchor_text = anchor_el.get_text(strip=True)
        if anchor_text.lower() == "see more" or len(anchor_text) < 6:
            heading = container.find(["h1", "h2", "h3", "h4", "strong", "b"])
            title   = heading.get_text(strip=True) if heading else ""
            if not title:
                for a in container.find_all("a", href=re.compile(r"freelancer\.com/projects/")):
                    t = a.get_text(strip=True)
                    if t.lower() not in ("see more", "bid now", "view", "view project", "apply", ""):
                        title = t
                        break
        else:
            title = anchor_text

        if not title:
            continue

        snippet = ""
        for el in container.find_all(["p", "div", "span", "td"], limit=12):
            text = el.get_text(strip=True)
            if len(text) > 50 and text.strip() != title.strip():
                snippet = text[:500]
                break

        budget_text = _extract_budget_from_container(container)

        jobs.append({
            "title":       title,
            "desc":        snippet,
            "budget":      extract_budget(budget_text),
            "budget_text": budget_text,
            "is_hourly":   is_hourly_text(budget_text),
            "link":        clean_url,
            "source":      "Freelancer.com",
            "source_key":  "email_digest",
            "channel":     "email_digest",
        })

    return jobs


def _parse_freelancer_emails(messages):
    """Parse all Freelancer digest emails and return combined raw job list."""
    raw_jobs = []
    for msg in messages:
        html_body = getattr(msg, "html", None) or ""
        if not html_body:
            print(
                f"    Email has no HTML body \u2014 skipping: "
                f"{getattr(msg, 'subject', '(no subject)')[:60]}"
            )
            continue
        extracted = _parse_freelancer_email_html(html_body)
        print(
            f"    Extracted {len(extracted)} job(s) from: "
            f"{getattr(msg, 'subject', '(no subject)')[:60]}"
        )
        raw_jobs.extend(extracted)
    return raw_jobs


# ── Indeed email parser ───────────────────────────────────────

def _parse_indeed_email_text(plain_text):
    """Extract job listings from an Indeed job alert plain-text email.

    Indeed emails list jobs separated by blank lines. Each job block follows
    the pattern:
      Title
      Company - Location
      $XX,XXX - $XX,XXX a year      (optional salary line)
      Easily apply                  (optional)
      Short description text...
      https://www.indeed.com/...

    Blocks that contain an Indeed URL are treated as job listings. Lines
    accumulated between URL blocks are carried over as context for the
    next job if needed.
    """
    jobs          = []
    blocks        = re.split(r"\n\s*\n", plain_text.strip())
    pending_lines = []

    for block in blocks:
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        if not lines:
            continue

        indeed_urls = [
            l for l in lines
            if re.match(r"https?://", l) and "indeed.com" in l
        ]

        if not indeed_urls:
            pending_lines.extend(lines)
            continue

        all_lines     = pending_lines + lines
        pending_lines = []

        url           = indeed_urls[0]
        non_url_lines = [l for l in all_lines if not re.match(r"https?://", l)]

        if not non_url_lines:
            continue

        _skip_starts = (
            "view all", "jobs for you", "new jobs", "unsubscribe",
            "privacy", "indeed,", "\xa9", "dear ", "hi ", "hello ",
        )
        title = None
        for line in non_url_lines:
            if (
                not any(line.lower().startswith(s) for s in _skip_starts)
                and len(line) >= 5
            ):
                title = line
                break

        if not title:
            continue

        other_lines = [l for l in non_url_lines if l != title]
        company_loc = other_lines[0] if other_lines else ""
        company     = ""
        location    = ""
        if " - " in company_loc:
            parts   = company_loc.split(" - ", 1)
            company = parts[0].strip()
            location = parts[1].strip()
        else:
            company = company_loc

        salary_line = ""
        for line in non_url_lines:
            if re.search(r"\$[\d,]+", line) and any(
                w in line.lower() for w in ("year", "hour", "week", "month")
            ):
                salary_line = line
                break

        budget    = None
        is_hourly = False
        if salary_line:
            raw_nums = re.findall(r"[\d,]+(?:\.\d+)?", salary_line.replace("$", ""))
            valid    = []
            for n in raw_nums:
                try:
                    valid.append(float(n.replace(",", "")))
                except ValueError:
                    pass
            if valid:
                budget    = sum(valid[:2]) / len(valid[:2])
                is_hourly = any(
                    w in salary_line.lower() for w in ("hour", "/hr", "hourly")
                )

        skip_set = {
            title.lower(),
            company_loc.lower(),
            (salary_line or "").lower(),
            "easily apply",
        }
        desc_parts = [
            l for l in non_url_lines
            if l.lower() not in skip_set and len(l) > 25
        ]
        desc = " ".join(desc_parts[:4])

        jobs.append({
            "title":       title,
            "desc":        desc,
            "budget":      budget,
            "budget_text": salary_line or "Not specified",
            "is_hourly":   is_hourly,
            "link":        url,
            "source":      "Indeed",
            "source_key":  "indeed",
            "channel":     "email_digest",
        })

    return jobs


def _parse_indeed_emails(messages):
    """Parse all Indeed job alert emails and return combined raw job list."""
    raw_jobs = []
    for msg in messages:
        plain_body = getattr(msg, "plain", None) or ""
        if not plain_body:
            html_body  = getattr(msg, "html", None) or ""
            plain_body = re.sub(r"<[^>]+>", " ", html_body)

        if not plain_body.strip():
            print(
                f"    Indeed email has no text body \u2014 skipping: "
                f"{getattr(msg, 'subject', '(no subject)')[:60]}"
            )
            continue

        extracted = _parse_indeed_email_text(plain_body)
        print(
            f"    Extracted {len(extracted)} Indeed job(s) from: "
            f"{getattr(msg, 'subject', '(no subject)')[:60]}"
        )
        raw_jobs.extend(extracted)
    return raw_jobs


# ── Page enrichment (Freelancer only) ────────────────────────

def _fetch_job_details(url):
    """Fetch the full Freelancer project page and extract enriched fields.

    Returns a dict with keys: full_desc, budget_text, skills.
    Returns an empty dict if the request fails.
    """
    try:
        response = requests.get(url, headers=_HEADERS, timeout=12)
        if response.status_code != 200:
            print(f"    Page fetch failed (status {response.status_code}): {url}")
            return {}
    except requests.RequestException as e:
        print(f"    Page fetch error: {e}")
        return {}

    soup = BeautifulSoup(response.text, "html.parser")

    desc_el = (
        soup.select_one(".PageProjectViewLogout-detail-info")
        or soup.select_one(".project-description")
        or soup.select_one("[data-testid='description']")
        or soup.select_one(".ProjectDescription-text")
        or soup.select_one(".ProjectViewDetails-description")
    )
    full_desc = desc_el.get_text(strip=True) if desc_el else ""

    budget_el = (
        soup.select_one(".PageProjectViewLogout-header-amount")
        or soup.select_one(".project-header-value")
        or soup.select_one(".NativeElement-badge-amount")
        or soup.select_one(".ProjectHeader-price")
    )
    budget_text = budget_el.get_text(strip=True) if budget_el else ""

    skill_els = (
        soup.select(".PageProjectViewLogout-detail-skills a")
        or soup.select(".project-skills a")
        or soup.select(".ProjectSkills a")
    )
    skills = [s.get_text(strip=True) for s in skill_els if s.get_text(strip=True)]

    return {"full_desc": full_desc, "budget_text": budget_text, "skills": skills}


# ── Entry point ───────────────────────────────────────────────

def scrape_email_digest(seen_urls, reprocess_days=0):
    """Search Gmail for job digest emails from all enabled sources.

    Loops through each enabled source in config/email_sources.json.
    Parsers are source-specific (freelancer, indeed). Freelancer jobs are
    enriched with a full page fetch; others rely on email content alone.

    seen_urls     : dict {url: "YYYY-MM-DD"} from seen_urls.json. Read-only.
    reprocess_days: when > 0, recently-seen URLs are re-fetched.

    Returns (all_rated, stats) with the same stats keys as the original.
    """
    from job_hunter.filter import rate_jobs

    _zero_stats = {
        "emails_scanned": 0, "extracted": 0, "new": 0, "filtered": 0,
        "standard": 0, "quick_wins": 0, "parse_errors": 0,
        "url_skipped": 0, "url_reprocessed": 0, "processed_urls": [],
        "skip_summary": {
            "categories": {}, "skills_gap": {}, "total_rated": 0, "total_skipped": 0
        },
    }

    # ── Connect to Gmail ──────────────────────────────────────
    try:
        from simplegmail import Gmail
        gmail = Gmail(client_secret_file=_CLIENT_SECRET_PATH)
    except Exception as exc:
        print(f"  Gmail connection failed: {exc}")
        return [], _zero_stats

    sources      = _load_email_sources()
    all_raw_jobs = []
    total_emails = 0
    fetch_page_links = set()   # links that need Freelancer page enrichment

    # ── Collect raw jobs from all enabled sources ─────────────
    for source in sources:
        if not source.get("enabled"):
            continue

        print(f"\n  -- Email source: {source['name']} --")
        messages      = _get_emails_from_source(gmail, source["sender"])
        total_emails += len(messages)

        if not messages:
            continue

        parser = source.get("parser", "generic")
        if parser == "freelancer":
            raw = _parse_freelancer_emails(messages)
        elif parser == "indeed":
            raw = _parse_indeed_emails(messages)
        else:
            print(f"    Unknown parser '{parser}' \u2014 skipping source.")
            continue

        if source.get("fetch_pages"):
            for job in raw:
                fetch_page_links.add(job["link"])

        all_raw_jobs.extend(raw)
        print(
            f"    {source['name']}: {len(raw)} job(s) extracted "
            f"from {len(messages)} email(s)."
        )

    # ── Deduplicate against seen_urls ─────────────────────────
    url_skipped     = 0
    url_reprocessed = 0
    new_jobs        = []

    for job in all_raw_jobs:
        url = job["link"]
        if _is_url_seen(url, seen_urls, 0):
            if reprocess_days > 0 and not _is_url_seen(url, seen_urls, reprocess_days):
                url_reprocessed += 1
                new_jobs.append(job)
            else:
                url_skipped += 1
        else:
            new_jobs.append(job)

    print(
        f"\n  Email digest total: {len(all_raw_jobs)} extracted, "
        f"{len(new_jobs)} new after URL dedup "
        f"({url_skipped} skipped, {url_reprocessed} reprocessed)."
    )

    if not new_jobs:
        return [], {
            **_zero_stats,
            "emails_scanned":  total_emails,
            "extracted":       len(all_raw_jobs),
            "url_skipped":     url_skipped,
            "url_reprocessed": url_reprocessed,
        }

    # ── Enrich Freelancer jobs with full page details ─────────
    fl_jobs    = [j for j in new_jobs if j["link"] in fetch_page_links]
    other_jobs = [j for j in new_jobs if j["link"] not in fetch_page_links]

    consecutive_failures = 0
    _MAX_CONSECUTIVE_FAILURES = 5
    for i, job in enumerate(fl_jobs):
        print(f"  Fetching full page [{i + 1}/{len(fl_jobs)}]: {job['title'][:55]}")
        try:
            details = _fetch_job_details(job["link"])
        except Exception as exc:
            print(f"  Page fetch failed for {job['title'][:55]}: {exc}. Skipping.")
            consecutive_failures += 1
            if consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                print(
                    f"  {_MAX_CONSECUTIVE_FAILURES} consecutive page fetches failed — "
                    f"stopping enrichment, using {i + 1 - consecutive_failures} "
                    f"already collected."
                )
                break
            continue
        consecutive_failures = 0
        if details.get("full_desc"):
            job["desc"] = details["full_desc"]
        if details.get("budget_text"):
            job["budget_text"] = details["budget_text"]
            job["budget"]      = extract_budget(details["budget_text"])
            job["is_hourly"]   = is_hourly_text(details["budget_text"])
        elif not job.get("is_hourly"):
            job["is_hourly"] = is_hourly_text(job.get("budget_text", ""))
        if details.get("skills"):
            job["skills"] = details["skills"]
        if i < len(fl_jobs) - 1:
            _polite_wait()

    new_jobs       = fl_jobs + other_jobs
    processed_urls = [job["link"] for job in new_jobs]

    # ── Keyword filter → two-tier AI rating ──────────────────
    filtered = filter_jobs(new_jobs)

    if filtered:
        all_rated, passing, parse_errors, skip_summary = rate_jobs(filtered)
        email_standard   = sum(1 for j in passing if j.get("tier") == "standard")
        email_quick_wins = sum(1 for j in passing if j.get("tier") == "quick_win")
        if parse_errors:
            print(f"  Email digest: {parse_errors} AI parse error(s).")
        print(
            f"  Email digest: {email_standard} standard, "
            f"{email_quick_wins} quick win(s)."
        )
    else:
        print("  Email digest: no jobs passed keyword filter.")
        all_rated        = []
        parse_errors     = 0
        email_standard   = 0
        email_quick_wins = 0
        skip_summary     = {
            "categories": {}, "skills_gap": {}, "total_rated": 0, "total_skipped": 0
        }

    return all_rated, {
        "emails_scanned":  total_emails,
        "extracted":       len(all_raw_jobs),
        "new":             len(new_jobs),
        "filtered":        len(filtered) if filtered else 0,
        "standard":        email_standard,
        "quick_wins":      email_quick_wins,
        "parse_errors":    parse_errors,
        "url_skipped":     url_skipped,
        "url_reprocessed": url_reprocessed,
        "processed_urls":  processed_urls,
        "skip_summary":    skip_summary,
    }
