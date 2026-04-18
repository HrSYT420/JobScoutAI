# ============================================================
# JobScoutAI — Shared helper functions for tracker blueprints
# ============================================================

import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta

from flask import Response, render_template, request, stream_with_context, url_for

from tracker.constants import (
    _ALL_PLATFORMS,
    _COMM_TYPES,
    _EMAIL_SOURCES_PATH_APP,
    _FILTER_CONFIG_PATH_APP,
    _JOB_TYPE_RULES_PATH_APP,
    _LAST_SCHEDULED_RUN_PATH,
    _NOTIF_CONFIG_PATH,
    _PROFILE_PATH_APP,
    _PROFILES_DIR_APP,
    _PROPOSAL_RULES_PATH_APP,
    _RATING_PROMPT_QUICKWIN_PATH_APP,
    _RATING_PROMPT_STANDARD_PATH_APP,
    _SCHEDULER_CONFIG_PATH,
    _SCRAPER_API_CONFIG_PATH,
    _SETTINGS_PY_PATH,
    _SOURCE_DISPLAY_NAMES,
    _TAG_OVERRIDES_PATH_APP,
)
from tracker.database import (
    get_all_applications,
    get_weighted_skip_tags,
)
from job_hunter.proposer import _load_latest_jobs  # noqa: F401 (used in routes)


# ── Navigation bar ───────────────────────────────────────────
# Kept for backward compatibility; templates now use components/nav.html include.

def _build_nav_bar(current_page):
    """Build the global nav bar HTML with the active page link highlighted.

    current_page must be one of: 'tracker', 'control', 'dashboard', 'settings'.
    Called inside Flask route handlers so url_for() is always available.
    """
    links = [
        ("tracker",   url_for("tracker.index"),         "&#8962; Tracker"),
        ("control",   url_for("control.control_page"),  "&#9654; Control"),
        ("dashboard", url_for("dashboard.dashboard"),   "&#128202; Dashboard"),
        ("settings",  url_for("settings.settings_page"), "&#9881; Settings"),
    ]
    faq_href = url_for("settings.settings_page") + "?tab=faq"
    items = ""
    for key, href, label in links:
        cls = ' class="gnav-active"' if key == current_page else ""
        items += f'  <a{cls} href="{href}">{label}</a>\n'
    return (
        '<style>\n'
        '  .gnav { background:var(--bg-secondary); border-bottom:1px solid var(--border);'
        ' padding:8px 24px; display:flex; gap:20px; align-items:center; font-size:13px; }\n'
        '  .gnav a { color:var(--text-muted); text-decoration:none; transition:color .15s; }\n'
        '  .gnav a:hover { color:var(--text); }\n'
        '  .gnav a.gnav-active { color:var(--accent); font-weight:600; }\n'
        '  .gnav-btn { background:none; border:none; cursor:pointer; font-size:13px;'
        ' font-family:inherit; color:var(--text-muted); padding:0; transition:color .15s; }\n'
        '  .gnav-btn:hover { color:var(--text); }\n'
        '  #theme-toggle { margin-left:auto; background:none; border:1px solid var(--border);'
        ' border-radius:20px; padding:4px 12px; cursor:pointer; font-size:12px;'
        ' color:var(--text-muted); white-space:nowrap; transition:background .2s, color .2s; }\n'
        '  #theme-toggle:hover { background:var(--btn-sec-hover); color:var(--text); }\n'
        '</style>\n'
        '<nav class="gnav">\n'
        + items +
        '  <button class="gnav-btn" onclick="openFaqModal()">&#63; FAQ</button>\n'
        '  <button id="theme-toggle" onclick="toggleTheme()">&#9788; Light mode</button>\n'
        '</nav>\n'
        '<script>\n'
        'if (typeof openFaqModal === \'undefined\') {\n'
        f'  function openFaqModal() {{ window.location.href = \'{faq_href}\'; }}\n'
        '}\n'
        '</script>\n'
    )


# ── Dashboard stat helpers ───────────────────────────────────

def _compute_stats(applications, today_str):
    """Compute dashboard counts from the full applications list.

    Returns a dict with total, followup_due, in_progress, and won counts.
    Draft applications are excluded from all counts.
    followup_due counts sent/replied rows where follow_up_date <= today.
    in_progress counts sent/replied/negotiating rows where follow_up_date is
    in the future or not set.
    """
    non_draft = [r for r in applications if r["status"] != "draft"]
    return {
        "total":        sum(1 for r in non_draft if r["status"] not in ("won", "lost", "no_response", "unavailable")),
        "followup_due": sum(
            1 for r in non_draft
            if r["status"] in ("sent", "replied")
            and r["follow_up_date"]
            and r["follow_up_date"] <= today_str
        ),
        "in_progress":  sum(
            1 for r in non_draft
            if r["status"] in ("sent", "replied", "negotiating")
            and (not r["follow_up_date"] or r["follow_up_date"] > today_str)
        ),
        "won":          sum(1 for r in non_draft if r["status"] == "won"),
    }


def _enrich_rows(rows, today_str):
    """Convert sqlite3.Row objects to dicts and attach computed deadline info.

    For won applications with an estimated_days value, calculates the deadline
    as date_sent + estimated_days and adds a deadline_info dict containing:
      - label      : the deadline date string or "not set"
      - colour     : "green" / "orange" / "red" based on days remaining, or None
      - days_left  : integer days remaining (negative = overdue), or None

    For non-won applications, deadline_info is None (display a dash).
    """
    today  = date.fromisoformat(today_str)
    result = []

    for r in rows:
        row = dict(r)

        if row["status"] == "won" and row.get("estimated_days") and row.get("date_sent"):
            try:
                sent     = date.fromisoformat(row["date_sent"])
                deadline = sent + timedelta(days=row["estimated_days"])
                days_left = (deadline - today).days

                if days_left < 0:
                    colour = "red"
                elif days_left <= 3:
                    colour = "orange"
                else:
                    colour = "green"

                row["deadline_info"] = {
                    "label":     str(deadline),
                    "colour":    colour,
                    "days_left": days_left,
                }
            except ValueError:
                row["deadline_info"] = {"label": "not set", "colour": None, "days_left": None}

        elif row["status"] == "won":
            row["deadline_info"] = {"label": "not set", "colour": None, "days_left": None}
        else:
            row["deadline_info"] = None  # not won — show dash

        # Compute how many days overdue the follow-up is (positive = overdue)
        if row.get("follow_up_date") and row["status"] in ("sent", "replied"):
            try:
                fup_date = date.fromisoformat(row["follow_up_date"])
                overdue  = (today - fup_date).days
                row["followup_overdue_days"] = overdue if overdue > 0 else 0
            except ValueError:
                row["followup_overdue_days"] = None
        else:
            row["followup_overdue_days"] = None

        result.append(row)

    return result


def _partition_applications(enriched_rows, today_str, latest_comm_types):
    """Split enriched application rows into four workflow buckets.

    Returns a dict with keys: followup_due, in_progress, followup_sent, closed.
    Draft rows are excluded from all buckets.

    Routing rules (evaluated in order):
      1. closed statuses (won/lost/no_response/unavailable) → closed
      2. sent/replied with follow_up_date <= today → followup_due
      3. sent/replied with latest comm type == "Follow-up" AND follow_up_date
         in future → followup_sent
      4. everything else non-draft → in_progress
    """
    closed_statuses = {"won", "lost", "no_response", "unavailable"}
    result = {"followup_due": [], "in_progress": [], "followup_sent": [], "closed": []}

    for row in enriched_rows:
        status = row["status"]

        if status == "draft":
            continue

        if status in closed_statuses:
            result["closed"].append(row)
            continue

        follow_up_date = row.get("follow_up_date")

        if status in ("sent", "replied") and follow_up_date and follow_up_date <= today_str:
            result["followup_due"].append(row)
            continue

        latest_comm = latest_comm_types.get(row["id"])
        if (
            status in ("sent", "replied")
            and latest_comm == "Follow-up"
            and follow_up_date
            and follow_up_date > today_str
        ):
            result["followup_sent"].append(row)
            continue

        result["in_progress"].append(row)

    return result


def _split_skipped(skipped, today_str):
    """Separate skipped jobs into two lists based on apply_later_date.

    Returns (apply_later_jobs, plain_skipped):
      apply_later_jobs — non-archived rows with apply_later_date in the future,
                         shown in the Apply Later section.
      plain_skipped    — everything else (no date, past date, or archived),
                         shown in the collapsed Skipped Jobs section.
    """
    apply_later = []
    plain       = []
    for s in skipped:
        if (
            not s["archived"]
            and s["apply_later_date"]
            and s["apply_later_date"] > today_str
        ):
            apply_later.append(s)
        else:
            plain.append(s)
    return apply_later, plain


def _skip_learning_stats(weighted_tags):
    """Compute summary stats for the skip tag learning display panel.

    Returns a dict with:
      total_events  — sum of all tag counts (total times any tag was applied)
      days_tracked  — days since the earliest first_used date across all tags
    """
    if not weighted_tags:
        return {"total_events": 0, "days_tracked": 0}

    total_events = sum(t["count"] for t in weighted_tags)
    first_dates  = [t["first_used"] for t in weighted_tags if t.get("first_used")]

    if first_dates:
        earliest     = min(first_dates)
        days_tracked = (date.today() - date.fromisoformat(earliest)).days
    else:
        days_tracked = 0

    return {"total_events": total_events, "days_tracked": max(days_tracked, 1)}


def _filter_new_jobs(available_jobs, all_applications, skipped_jobs=None, today_str=None):
    """Remove scraped jobs that already have a matching application or skipped-jobs row.

    Primary deduplication is by job_url — this correctly handles multiple jobs
    with identical titles from the same platform (different postings).
    Falls back to (title, platform) matching for jobs without URLs.
    Jobs in skipped_jobs whose apply_later_date has arrived are injected back
    at the top of the list as synthetic dicts with revisit=True and skip_id set.
    Jobs in skipped_jobs that are archived are excluded silently.
    Returns the filtered list with revisit jobs prepended.
    """
    existing_urls   = {r["job_url"] for r in all_applications if r["job_url"]}
    existing_titles = {(r["job_title"], r["platform"]) for r in all_applications}

    def _is_tracked(job):
        url = job.get("link", "")
        if url and url in existing_urls:
            return True
        if not url and (job["title"], job["source"]) in existing_titles:
            return True
        return False

    filtered = [j for j in available_jobs if not _is_tracked(j)]

    # URL-level dedup: keep the highest-scored job when the same URL appears multiple times
    seen_links: dict = {}   # url -> index in deduped_urls list
    deduped_urls = []
    no_url_jobs  = []
    for job in filtered:
        link = job.get("link", "")
        if not link:
            no_url_jobs.append(job)
            continue
        if link not in seen_links:
            seen_links[link] = len(deduped_urls)
            deduped_urls.append(job)
        else:
            idx = seen_links[link]
            if (job.get("score") or 0) > (deduped_urls[idx].get("score") or 0):
                deduped_urls[idx] = job
    filtered = deduped_urls + no_url_jobs

    if not skipped_jobs:
        return filtered

    today        = today_str or str(date.today())
    skipped_urls = set()
    skipped_titles = set()
    revisit_jobs = []

    for s in skipped_jobs:
        if s["archived"]:
            continue
        apply_later = s["apply_later_date"]
        skip_url    = s["job_url"] or ""

        if apply_later and apply_later <= today:
            revisit_jobs.append({
                "title":   s["job_title"],
                "source":  s["platform"],
                "budget":  s["budget"],
                "score":   s["ai_score"],
                "link":    skip_url,
                "revisit": True,
                "skip_id": s["id"],
            })
        else:
            if skip_url:
                skipped_urls.add(skip_url)
            else:
                skipped_titles.add((s["job_title"], s["platform"]))

    def _is_skipped(job):
        url = job.get("link", "")
        if url and url in skipped_urls:
            return True
        if not url and (job["title"], job["source"]) in skipped_titles:
            return True
        return False

    filtered = [j for j in filtered if not _is_skipped(j)]
    return revisit_jobs + filtered


# ── Form HTML ────────────────────────────────────────────────

_FORM_HTML = """
<form method="POST" action="{action}">
  <div class="form-grid">

    <div>
      <label>Platform</label>
      <select name="platform">
        {platform_options}
      </select>
    </div>

    <div>
      <label>Job Title</label>
      <input type="text" name="job_title" value="{job_title}" required>
    </div>

    <div>
      <label>Job URL</label>
      <input type="url" name="job_url" value="{job_url}" id="form-job-url"
             oninput="autoDetectPlatform(this.value)" onpaste="setTimeout(()=>autoDetectPlatform(this.value),0)">
    </div>

    <div>
      <label>Client Name</label>
      <input type="text" name="client_name" value="{client_name}">
    </div>

    <div>
      <label id="bid-label">Bid Amount ($)</label>
      <input type="number" step="0.01" name="bid_amount" value="{bid_amount}" id="bid-input">
      <small id="bid-hourly-hint" style="display:none;color:var(--text-muted)"></small>
    </div>

    <div>
      <label>Date Sent</label>
      <input type="date" name="date_sent" value="{date_sent}" required>
    </div>

    <div>
      <label>Status</label>
      <select name="status">
        {status_options}
      </select>
    </div>

    <div>
      <label>Job Type</label>
      <select name="job_type" id="form-job-type" onchange="updateJobTypeFields()">
        {job_type_options}
      </select>
    </div>

    <div>
      <label>Follow-up Date</label>
      <input type="date" name="follow_up_date" value="{follow_up_date}">
    </div>

    <div>
      <label>Client Complexity (1-10)</label>
      <input type="number" min="1" max="10" name="complexity_score" value="{complexity_score}">
    </div>

    <div id="estimated-days-field">
      <label>Estimated Days to Complete</label>
      <input type="number" min="1" max="90" name="estimated_days" value="{estimated_days}">
    </div>

    <div class="full-width">
      <label>Job Description <span style="font-weight:normal;font-size:11px">(optional — paste job posting text for AI proposal drafting)</span></label>
      <textarea name="job_description" style="min-height:80px">{job_description}</textarea>
    </div>

    <div class="full-width">
      <label>Notes</label>
      <textarea name="notes">{notes}</textarea>
    </div>

    <div class="full-width">
      <label>Proposal Sent</label>
      <textarea name="proposal_text" style="min-height:120px">{proposal_text}</textarea>
    </div>

  </div>

  <div class="form-actions">
    <button type="submit" class="btn btn-primary">{submit_label}</button>
    {cancel_btn}
  </div>
</form>
<script>
(function() {{
  var _URL_PLATFORMS = [
    ["linkedin.com",     "LinkedIn"],
    ["indeed.com",       "Indeed"],
    ["freelancer.com",   "Freelancer.com"],
    ["upwork.com",       "Upwork"],
    ["glassdoor.com",    "Glassdoor"],
    ["ziprecruiter.com", "ZipRecruiter"],
    ["craigslist.org",   "Craigslist"],
  ];
  window.autoDetectPlatform = function(url) {{
    if (!url) return;
    var sel = document.querySelector('[name="platform"]');
    if (!sel) return;
    var lower = url.toLowerCase();
    for (var i = 0; i < _URL_PLATFORMS.length; i++) {{
      if (lower.indexOf(_URL_PLATFORMS[i][0]) !== -1) {{
        for (var j = 0; j < sel.options.length; j++) {{
          if (sel.options[j].value === _URL_PLATFORMS[i][1]) {{
            sel.value = _URL_PLATFORMS[i][1];
            break;
          }}
        }}
        break;
      }}
    }}
  }};
}})();
</script>
"""


def _build_form_html(editing=None, today_str=""):
    """Build the form HTML string for either a new application or an edit.

    Keeps option-building logic out of the Jinja2 template.
    Returns a plain HTML string that the template injects with | safe.
    """
    platforms = _ALL_PLATFORMS
    statuses  = ["draft", "sent", "resume_sent", "replied", "negotiating", "won", "lost", "no_response", "unavailable"]

    e = editing  # shorthand

    platform_options = "\n".join(
        f'<option value="{p}"{"  selected" if e and e["platform"] == p else ""}>{p}</option>'
        for p in platforms
    )

    status_options = "\n".join(
        f'<option value="{s}"'
        + (" selected" if (e and e["status"] == s) or (not e and s == "sent") else "")
        + f">{s}</option>"
        for s in statuses
    )

    job_types = [("freelance", "Freelance"), ("fulltime", "Full-time"), ("parttime", "Part-time")]
    e_job_type = (dict(e).get("job_type") or "freelance") if e else "freelance"
    job_type_options = "\n".join(
        f'<option value="{v}"{"  selected" if e_job_type == v else ""}>{label}</option>'
        for v, label in job_types
    )

    cancel_btn = (
        f'<a href="/" class="btn btn-secondary">Cancel</a>'
        if e else ""
    )

    action = url_for("tracker.edit_application", app_id=e["id"]) if e else url_for("tracker.add_application_route")

    return _FORM_HTML.format(
        action            = action,
        platform_options  = platform_options,
        status_options    = status_options,
        job_type_options  = job_type_options,
        job_title         = (e["job_title"]  or "") if e else "",
        job_url           = (e["job_url"]    or "") if e else "",
        client_name       = (e["client_name"] or "") if e else "",
        bid_amount        = (e["bid_amount"] if e and e["bid_amount"] is not None else ""),
        date_sent         = (e["date_sent"]  or today_str) if e else today_str,
        follow_up_date    = (e["follow_up_date"] or "") if e else "",
        complexity_score  = (e["complexity_score"] or "") if e else "",
        notes             = (e["notes"] or "") if e else "",
        job_description   = "",
        estimated_days    = (e["estimated_days"] or "") if e else "",
        proposal_text     = (e["proposal_text"] or "") if e else "",
        submit_label      = "Save Changes" if e else "Add Application",
        cancel_btn        = cancel_btn,
    )


def _form_data_from_request():
    """Extract and return a clean dict of application fields from a POST request.

    If a job_description textarea was submitted (from the merged Add Application
    form), its content is prepended to the notes field for storage.
    """
    f = request.form

    notes     = f.get("notes", "").strip()
    job_desc  = f.get("job_description", "").strip()
    if job_desc:
        notes = f"[Job Description]\n{job_desc}\n\n{notes}".strip()

    return {
        "platform":        f.get("platform", "").strip(),
        "job_title":       f.get("job_title", "").strip(),
        "job_url":         f.get("job_url", "").strip(),
        "client_name":     f.get("client_name", "").strip(),
        "bid_amount":      float(f["bid_amount"]) if f.get("bid_amount") else None,
        "date_sent":       f.get("date_sent") or None,
        "status":          f.get("status", "sent"),
        "follow_up_date":  f.get("follow_up_date") or None,
        "complexity_score": int(f["complexity_score"]) if f.get("complexity_score") else None,
        "notes":           notes,
        "estimated_days":  int(f["estimated_days"]) if f.get("estimated_days") else None,
        "proposal_text":   f.get("proposal_text", "").strip() or None,
        "source":          None,
        "job_type":        f.get("job_type", "freelance"),
    }


# ── Analytics dashboard helpers ─────────────────────────────

def _compute_dashboard_data():
    """Compute all chart data for the /dashboard page.

    Reads from applications, communications, skip_tags tables plus the
    data/jobs_*.json daily result files. Returns a single dict with one
    key per chart; each value is either None (no data) or a chart-specific
    dict of labels/values ready for JSON serialisation into Chart.js.
    """
    apps  = [dict(r) for r in get_all_applications()]
    conn  = __import__("sqlite3").connect(os.path.join("data", "tracker.db"))
    conn.row_factory = __import__("sqlite3").Row

    # ── Chart 1: Proposals Over Time ──────────────────────────────────
    sent_counts = defaultdict(int)
    for a in apps:
        if a["status"] != "draft" and a.get("date_sent"):
            sent_counts[a["date_sent"]] += 1

    if sent_counts:
        sorted_dates = sorted(sent_counts)
        proposals_over_time = {
            "labels": sorted_dates,
            "data": [sent_counts[d] for d in sorted_dates],
        }
    else:
        proposals_over_time = None

    # ── Chart 2: Win Rate Trend (7-day rolling) ────────────────────────
    win_rate_trend = None
    non_draft = [a for a in apps if a["status"] != "draft" and a.get("date_sent")]
    if len(non_draft) >= 2:
        from datetime import datetime as _dt, timedelta as _td
        daily_sent = defaultdict(int)
        daily_won  = defaultdict(int)
        for a in non_draft:
            daily_sent[a["date_sent"]] += 1
            if a["status"] == "won":
                daily_won[a["date_sent"]] += 1

        all_dates  = sorted(daily_sent)
        first_date = _dt.strptime(all_dates[0], "%Y-%m-%d").date()
        last_date  = _dt.strptime(all_dates[-1], "%Y-%m-%d").date()

        labels, values = [], []
        cur = first_date
        while cur <= last_date:
            window_start = (cur - _td(days=6)).isoformat()
            window_end   = cur.isoformat()
            w_sent = sum(daily_sent[d] for d in daily_sent if window_start <= d <= window_end)
            w_won  = sum(daily_won[d]  for d in daily_won  if window_start <= d <= window_end)
            if w_sent > 0:
                labels.append(cur.isoformat())
                values.append(round(w_won / w_sent * 100, 1))
            cur += _td(days=1)

        if labels:
            win_rate_trend = {"labels": labels, "data": values}

    # ── Chart 3: Source A/B Performance ───────────────────────────────
    categories = ["Jobs Found", "Passed Filter", "Proposals Sent", "Replies", "Won"]
    web_counts   = [0, 0, 0, 0, 0]
    email_counts = [0, 0, 0, 0, 0]

    for a in non_draft:
        channel = (a.get("source") or "").lower()
        target  = web_counts if channel != "email_digest" else email_counts
        target[2] += 1  # proposals sent
        if a["status"] in ("replied", "negotiating", "won", "lost"):
            target[3] += 1
        if a["status"] == "won":
            target[4] += 1

    data_dir = "data"
    for path in sorted(glob.glob(os.path.join(data_dir, "jobs_*.json"))):
        try:
            jobs = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for j in jobs:
            channel = (j.get("channel") or j.get("source") or "").lower()
            target = web_counts if channel != "email_digest" else email_counts
            target[0] += 1
            target[1] += 1

    source_ab = None
    if any(web_counts) or any(email_counts):
        source_ab = {
            "categories": categories,
            "web":   web_counts,
            "email": email_counts,
        }

    # ── Chart 4: Skip Tag Frequency ───────────────────────────────────
    skip_rows = conn.execute(
        "SELECT tag, count FROM skip_tags ORDER BY count DESC LIMIT 15"
    ).fetchall()

    skip_tags = None
    if skip_rows:
        max_count = skip_rows[0]["count"] or 1
        labels, counts, colours = [], [], []
        for r in skip_rows:
            labels.append(r["tag"])
            counts.append(r["count"])
            intensity = int(80 + (r["count"] / max_count) * 150)
            colours.append(f"rgba({intensity},50,50,.8)")
        skip_tags = {"labels": labels, "counts": counts, "colours": colours}

    # ── Chart 5: Bid Distribution ─────────────────────────────────────
    buckets      = ["$0\u201350", "$50\u2013100", "$100\u2013200", "$200\u2013500", "$500\u20131000", "$1000+"]
    bucket_edges = [0, 50, 100, 200, 500, 1000, float("inf")]
    bid_counts   = [0] * 6

    for a in non_draft:
        bid = a.get("bid_amount")
        if bid is None:
            continue
        try:
            bid = float(bid)
        except (ValueError, TypeError):
            continue
        for i in range(len(bucket_edges) - 1):
            if bucket_edges[i] <= bid < bucket_edges[i + 1]:
                bid_counts[i] += 1
                break

    bid_buckets = None
    if any(bid_counts):
        bid_buckets = {"labels": buckets, "counts": bid_counts}

    # ── Chart 6: Response Times ───────────────────────────────────────
    response_times = None
    try:
        reply_rows = conn.execute("""
            SELECT a.date_sent, MIN(c.date) AS first_reply
            FROM   applications a
            JOIN   communications c ON c.application_id = a.id
            WHERE  a.status IN ('replied','negotiating','won','lost')
              AND  a.date_sent IS NOT NULL
              AND  c.type IN ('Email','Message','Reply')
            GROUP  BY a.id
        """).fetchall()

        if reply_rows:
            from datetime import datetime as _dt2
            gaps = []
            for r in reply_rows:
                try:
                    sent  = _dt2.strptime(r["date_sent"], "%Y-%m-%d").date()
                    reply = _dt2.strptime(r["first_reply"][:10], "%Y-%m-%d").date()
                    gap   = (reply - sent).days
                    if gap >= 0:
                        gaps.append(gap)
                except (ValueError, TypeError):
                    pass
            if gaps:
                response_times = {
                    "fastest": min(gaps),
                    "slowest": max(gaps),
                    "average": round(sum(gaps) / len(gaps), 1),
                }
    except Exception:
        pass

    # ── Chart 7: Daily Scraper Results ────────────────────────────────
    scraper_daily = None
    file_rows = {}
    for path in sorted(glob.glob(os.path.join(data_dir, "jobs_*.json"))):
        m = re.search(r"jobs_(\d{4}-\d{2}-\d{2})\.json$", path)
        if not m:
            continue
        date_str = m.group(1)
        try:
            jobs = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        total      = len(jobs)
        standard   = sum(1 for j in jobs if j.get("tier") == "standard"
                         and j.get("verdict") == "apply")
        quick_wins = sum(1 for j in jobs if j.get("tier") == "quick_win"
                         and j.get("verdict") == "quick_win")
        file_rows[date_str] = (total, standard, quick_wins)

    if file_rows:
        dates = sorted(file_rows)
        scraper_daily = {
            "labels":     dates,
            "total":      [file_rows[d][0] for d in dates],
            "standard":   [file_rows[d][1] for d in dates],
            "quick_wins": [file_rows[d][2] for d in dates],
        }

    # ── Charts 8 & 9: Skip Category + Skills Gap ──────────────────────
    agg_categories = {}
    agg_skills_gap = {}

    for path in sorted(glob.glob(os.path.join(data_dir, "skip_analysis_*.json"))):
        try:
            sa = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for cat, cnt in sa.get("categories", {}).items():
            agg_categories[cat] = agg_categories.get(cat, 0) + cnt
        for skill, cnt in sa.get("skills_gap", {}).items():
            agg_skills_gap[skill] = agg_skills_gap.get(skill, 0) + cnt

    skip_categories = None
    if agg_categories:
        sorted_cats = sorted(agg_categories.items(), key=lambda x: x[1], reverse=True)
        skip_categories = {
            "labels": [c for c, _ in sorted_cats],
            "counts": [n for _, n in sorted_cats],
        }

    skills_gap_chart = None
    if agg_skills_gap:
        top_gaps = sorted(agg_skills_gap.items(), key=lambda x: x[1], reverse=True)[:15]
        skills_gap_chart = {
            "labels": [s for s, _ in top_gaps],
            "counts": [n for _, n in top_gaps],
        }

    # ── Funnel Chart: Full Pipeline with Score Tiers ─────────────
    funnel = None
    total_scraped_f   = 0
    total_rated_5plus = 0
    total_rated_7plus = 0

    for path in sorted(glob.glob(os.path.join(data_dir, "jobs_*.json"))):
        try:
            jobs_f = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        total_scraped_f += len(jobs_f)
        for j in jobs_f:
            score = j.get("score") or 0
            if score >= 5:
                total_rated_5plus += 1
            if score >= 7:
                total_rated_7plus += 1

    f_applied = sum(1 for a in non_draft)
    f_replied = sum(1 for a in non_draft if a["status"] in ("replied", "negotiating", "won", "lost"))
    f_won     = sum(1 for a in non_draft if a["status"] == "won")

    if total_scraped_f > 0 or f_applied > 0:
        funnel = {
            "labels": ["Scraped", "Rated 5+", "Rated 7+", "Applied", "Replied", "Won"],
            "values": [total_scraped_f, total_rated_5plus, total_rated_7plus, f_applied, f_replied, f_won],
        }

    # ── Chart 10: Application Pipeline Funnel ────────────────────
    pipeline_funnel = None
    total_scraped  = sum(file_rows[d][0] for d in file_rows) if file_rows else 0
    total_filtered = total_scraped  # all jobs in result files passed keyword filter
    total_rated    = total_scraped  # all saved jobs have been rated
    total_available = sum(1 for a in apps if a["status"] == "draft")
    total_applied   = sum(1 for a in non_draft)
    total_replied   = sum(1 for a in non_draft if a["status"] in ("replied", "negotiating", "won", "lost"))
    total_interview = sum(1 for a in non_draft if a["status"] in ("negotiating", "won"))
    total_won       = sum(1 for a in non_draft if a["status"] == "won")

    funnel_labels = ["Scraped", "Rated", "Applied", "Replied", "Interview", "Won"]
    funnel_values = [total_scraped, total_rated, total_applied, total_replied, total_interview, total_won]
    if any(funnel_values):
        pipeline_funnel = {"labels": funnel_labels, "data": funnel_values}

    # ── Chart 11: Weekly Activity ──────────────────────────────
    weekly_activity = None
    if non_draft:
        from datetime import datetime as _dtw
        week_sent    = defaultdict(int)
        week_replied = defaultdict(int)
        for a in non_draft:
            ds = a.get("date_sent")
            if not ds:
                continue
            try:
                d_obj = _dtw.strptime(ds, "%Y-%m-%d").date()
                week_key = d_obj - timedelta(days=d_obj.weekday())
                week_sent[week_key.isoformat()] += 1
                if a["status"] in ("replied", "negotiating", "won", "lost"):
                    week_replied[week_key.isoformat()] += 1
            except (ValueError, TypeError):
                pass
        if week_sent:
            all_weeks = sorted(set(list(week_sent.keys()) + list(week_replied.keys())))
            weekly_activity = {
                "labels":  all_weeks,
                "sent":    [week_sent.get(w, 0) for w in all_weeks],
                "replied": [week_replied.get(w, 0) for w in all_weeks],
            }

    # ── Chart 12: Source ROI ───────────────────────────────────
    source_roi = None
    src_data = defaultdict(lambda: {"applied": 0, "replied": 0, "interview": 0, "won": 0, "bids": []})
    for a in non_draft:
        platform = a.get("platform") or "Unknown"
        src_data[platform]["applied"] += 1
        if a.get("bid_amount"):
            try:
                src_data[platform]["bids"].append(float(a["bid_amount"]))
            except (ValueError, TypeError):
                pass
        if a["status"] in ("replied", "negotiating", "won", "lost"):
            src_data[platform]["replied"] += 1
        if a["status"] in ("negotiating", "won"):
            src_data[platform]["interview"] += 1
        if a["status"] == "won":
            src_data[platform]["won"] += 1

    if src_data:
        roi_rows = []
        best_source = None
        best_rate   = -1
        for platform, d_item in sorted(src_data.items()):
            response_rate = round(d_item["replied"] / d_item["applied"] * 100) if d_item["applied"] else 0
            interview_rate = round(d_item["interview"] / d_item["applied"] * 100) if d_item["applied"] else 0
            avg_bid = round(sum(d_item["bids"]) / len(d_item["bids"])) if d_item["bids"] else None
            if response_rate > best_rate:
                best_rate = response_rate
                best_source = platform
            roi_rows.append({
                "platform":       platform,
                "applied":        d_item["applied"],
                "response_rate":  f"{response_rate}%",
                "interview_rate": f"{interview_rate}%",
                "avg_bid":        f"${avg_bid}" if avg_bid else "—",
            })
        source_roi = {"rows": roi_rows, "best_source": best_source}

    # ── Skills Demand Tracker (from jobs_*.json skills_needed field) ──
    skills_demand = None
    skills_by_date: dict = {}

    for path in sorted(glob.glob(os.path.join(data_dir, "jobs_*.json"))):
        m_sd = re.search(r"jobs_(\d{4}-\d{2}-\d{2})\.json$", path)
        if not m_sd:
            continue
        date_str_sd = m_sd.group(1)
        try:
            jobs_sd = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        day_skills: dict = {}
        for j in jobs_sd:
            skills_text = j.get("skills_needed", "")
            if not skills_text:
                continue
            for raw_skill in skills_text.split(","):
                skill = raw_skill.strip().lower()
                if len(skill) < 2 or len(skill) > 50:
                    continue
                # Normalise common variations
                skill = skill.replace("excel vba", "vba").replace("microsoft excel", "excel")
                day_skills[skill] = day_skills.get(skill, 0) + 1

        if day_skills:
            skills_by_date[date_str_sd] = day_skills

    if skills_by_date:
        total_skill_counts: dict = {}
        for day_skills in skills_by_date.values():
            for skill, count in day_skills.items():
                total_skill_counts[skill] = total_skill_counts.get(skill, 0) + count

        top_skills = sorted(total_skill_counts, key=total_skill_counts.get, reverse=True)[:10]  # type: ignore[arg-type]
        sd_dates   = sorted(skills_by_date.keys())
        _sd_colors = [
            "#4f8ef7", "#27ae60", "#e74c3c", "#f5c342", "#9b59b6",
            "#1abc9c", "#e67e22", "#3498db", "#e91e63", "#00bcd4",
        ]
        sd_datasets = []
        for i, skill in enumerate(top_skills):
            sd_datasets.append({
                "label":           skill.title(),
                "data":            [skills_by_date.get(d, {}).get(skill, 0) for d in sd_dates],
                "borderColor":     _sd_colors[i % len(_sd_colors)],
                "backgroundColor": "transparent",
                "tension":         0.3,
                "pointRadius":     2,
            })

        skills_demand = {
            "labels":     sd_dates,
            "datasets":   sd_datasets,
            "top_skills": [{"name": s.title(), "count": total_skill_counts[s]} for s in top_skills],
        }

    # ── Chart 13: Skills Demand Trend ──────────────────────────
    skills_demand_trend = None
    demand_by_date = defaultdict(lambda: defaultdict(int))
    for path_item in sorted(glob.glob(os.path.join(data_dir, "skip_analysis_*.json"))):
        m2 = re.search(r"skip_analysis_(\d{4}-\d{2}-\d{2})\.json$", path_item)
        if not m2:
            continue
        dstr = m2.group(1)
        try:
            sa2 = json.load(open(path_item, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        for skill, cnt in sa2.get("skills_gap", {}).items():
            demand_by_date[dstr][skill] += cnt

    if demand_by_date:
        all_skills_count = defaultdict(int)
        for dstr, skills in demand_by_date.items():
            for skill, cnt in skills.items():
                all_skills_count[skill] += cnt
        top5_skills = [s for s, _ in sorted(all_skills_count.items(), key=lambda x: x[1], reverse=True)[:5]]
        sorted_demand_dates = sorted(demand_by_date.keys())
        datasets = []
        demand_colors = ["#4f8ef7", "#27ae60", "#e67e22", "#9b59b6", "#e74c3c"]
        for i, skill in enumerate(top5_skills):
            datasets.append({
                "label": skill,
                "data": [demand_by_date[d].get(skill, 0) for d in sorted_demand_dates],
                "color": demand_colors[i % len(demand_colors)],
            })
        skills_demand_trend = {"labels": sorted_demand_dates, "datasets": datasets}

    # ── Chart 14: Profile Comparison ───────────────────────────
    profile_comparison = None
    log_path = os.path.join(data_dir, "scraper_log.json")
    try:
        with open(log_path, "r", encoding="utf-8") as fh:
            log_entries = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        log_entries = []

    if log_entries:
        prof_data = defaultdict(lambda: {"runs": 0, "jobs": 0, "scores": []})
        for entry in log_entries:
            for src in entry.get("sources", []):
                name = src.get("profile") or src.get("name", "Default")
                prof_data[name]["runs"] += 1
                prof_data[name]["jobs"] += src.get("raw", 0)
                std = src.get("standard", 0)
                qw  = src.get("quick_wins", 0)
                if std + qw > 0:
                    prof_data[name]["scores"].extend([7] * std + [5] * qw)

        if prof_data:
            prof_rows = []
            for name, d_item in sorted(prof_data.items()):
                avg_score = round(sum(d_item["scores"]) / len(d_item["scores"]), 1) if d_item["scores"] else 0
                jobs_per_run = round(d_item["jobs"] / d_item["runs"], 1) if d_item["runs"] else 0
                match_rate = round(len(d_item["scores"]) / d_item["jobs"] * 100) if d_item["jobs"] else 0
                prof_rows.append({
                    "name":         name,
                    "jobs_per_run": jobs_per_run,
                    "avg_score":    avg_score,
                    "match_rate":   f"{match_rate}%",
                })
            profile_comparison = {"rows": prof_rows}

    conn.close()
    return {
        "funnel":              funnel,
        "skills_demand":       skills_demand,
        "proposals_over_time": proposals_over_time,
        "win_rate_trend":      win_rate_trend,
        "source_ab":           source_ab,
        "skip_tags":           skip_tags,
        "bid_buckets":         bid_buckets,
        "response_times":      response_times,
        "scraper_daily":       scraper_daily,
        "skip_categories":     skip_categories,
        "skills_gap_chart":    skills_gap_chart,
        "pipeline_funnel":     pipeline_funnel,
        "weekly_activity":     weekly_activity,
        "source_roi":          source_roi,
        "skills_demand_trend": skills_demand_trend,
        "profile_comparison":  profile_comparison,
    }


# ── Settings helpers ─────────────────────────────────────────

def _load_json_config(path, defaults):
    """Read a JSON config file and merge with defaults for missing keys.

    When both defaults and the file contain a list (e.g. email_sources.json),
    the file value is returned as-is.  When both are dicts, the file is merged
    on top of defaults so missing keys fall back to the defaults value.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        if isinstance(defaults, dict):
            return {**defaults, **data}
        return data
    except (FileNotFoundError, json.JSONDecodeError):
        return list(defaults) if isinstance(defaults, list) else dict(defaults)


def _write_json_config(path, data):
    """Write a dict to a JSON config file, creating it if needed."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _load_scheduler_config():
    """Load scheduler settings from config/scheduler_config.json."""
    defaults = {
        "enabled":        False,
        "schedule_type":  "daily",
        "time":           "08:00",
        "interval_hours": 12,
        "run_on_startup": False,
    }
    return _load_json_config(_SCHEDULER_CONFIG_PATH, defaults)


def _run_scheduled_scrape():
    """Background job: run the full scraper pipeline as a subprocess.

    Uses the same Python interpreter and working directory as the tracker.
    Logs the last 5 lines of stdout and writes a timestamp to
    data/last_scheduled_run.txt so the Control Panel can show 'Last run'.
    """
    from datetime import datetime as _dt
    print("[Scheduler] Starting scheduled scraper run...")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "job_hunter.scraper"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
            timeout=600,
        )
        print(f"[Scheduler] Scraper finished (exit code {result.returncode})")
        if result.stdout:
            for line in result.stdout.strip().split("\n")[-5:]:
                print(f"[Scheduler]   {line}")
        if result.returncode != 0 and result.stderr:
            print(f"[Scheduler] Error: {result.stderr[-200:]}")
    except subprocess.TimeoutExpired:
        print("[Scheduler] Scraper timed out after 10 minutes")
    except Exception as exc:
        print(f"[Scheduler] Error running scraper: {exc}")
    finally:
        try:
            os.makedirs("data", exist_ok=True)
            with open(_LAST_SCHEDULED_RUN_PATH, "w", encoding="utf-8") as fh:
                fh.write(_dt.now().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:
            pass


def _setup_scheduler():
    """Configure APScheduler based on config/scheduler_config.json.

    Removes any existing 'scheduled_scrape' job, then adds a new one if
    enabled. Safe to call at startup and after config changes via the
    Settings UI — no app restart required.

    Imports scheduler lazily from tracker.scheduler to avoid circular imports.
    """
    from tracker.scheduler import scheduler
    cfg = _load_scheduler_config()

    try:
        scheduler.remove_job("scheduled_scrape")
    except Exception:
        pass

    if not cfg["enabled"]:
        print("[Scheduler] Disabled in config. Skipping.")
        return

    if cfg["schedule_type"] == "daily":
        try:
            hour, minute = str(cfg["time"]).split(":")
        except (ValueError, AttributeError):
            hour, minute = 8, 0
        scheduler.add_job(
            id="scheduled_scrape",
            func=_run_scheduled_scrape,
            trigger="cron",
            hour=int(hour),
            minute=int(minute),
        )
        print(f"[Scheduler] Daily scrape scheduled at {cfg['time']}")
    elif cfg["schedule_type"] == "interval":
        scheduler.add_job(
            id="scheduled_scrape",
            func=_run_scheduled_scrape,
            trigger="interval",
            hours=int(cfg["interval_hours"]),
        )
        print(f"[Scheduler] Interval scrape every {cfg['interval_hours']} hour(s)")

    if cfg.get("run_on_startup"):
        import threading as _threading
        print("[Scheduler] Running startup scrape in background thread...")
        t = _threading.Thread(target=_run_scheduled_scrape, daemon=True)
        t.start()


def _load_settings_fresh():
    """Load current values from config/settings.py via a fresh importlib import.

    Uses importlib.util so a cached module from startup does not shadow edits
    made through the Settings UI. Returns a dict of all known settings fields
    with safe fallbacks for any field that may be absent.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("_rtf_settings_fresh", _SETTINGS_PY_PATH)
    mod  = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {
        "KEYWORDS":           getattr(mod, "KEYWORDS",           []),
        "FILTER_TERMS":       getattr(mod, "FILTER_TERMS",       []),
        "MIN_BUDGET":         getattr(mod, "MIN_BUDGET",         200),
        "MAX_BUDGET":         getattr(mod, "MAX_BUDGET",         1500),
        "MIN_HOURLY_RATE":    getattr(mod, "MIN_HOURLY_RATE",    8),
        "HOURS_PER_WEEK":     getattr(mod, "HOURS_PER_WEEK",     14),
        "NOTIFICATION_EMAIL": getattr(mod, "NOTIFICATION_EMAIL", ""),
        "PLATFORMS":          getattr(mod, "PLATFORMS",          ["freelancer"]),
        "JOB_LOCATION":       getattr(mod, "JOB_LOCATION",       "Salt Lake City, UT"),
        "INCLUDE_REMOTE":     getattr(mod, "INCLUDE_REMOTE",     True),
        "SCRAPER_BROWSER":    getattr(mod, "SCRAPER_BROWSER",    "auto"),
        "FREELANCER_USERNAME": getattr(mod, "FREELANCER_USERNAME", ""),
        "PPH_USERNAME":        getattr(mod, "PPH_USERNAME",        ""),
        "AI_PROVIDER":         getattr(mod, "AI_PROVIDER",         "claude"),
        "OLLAMA_MODEL":        getattr(mod, "OLLAMA_MODEL",        "llama3"),
        "OLLAMA_URL":          getattr(mod, "OLLAMA_URL",          "http://localhost:11434"),
        "CRAIGSLIST_REGION":   getattr(mod, "CRAIGSLIST_REGION",   "saltlakecity"),
    }


def _write_settings_py(data):
    """Regenerate config/settings.py from a dict of editable field values.

    Preserves the file's header comment block and formatting conventions.
    Non-editable fields (FREELANCER_USERNAME, PPH_USERNAME) are read from
    the current file so they are not silently cleared.
    """
    import re as _re

    try:
        with open(_SETTINGS_PY_PATH, "r", encoding="utf-8") as f:
            current = f.read()
        fl_m  = _re.search(r'FREELANCER_USERNAME\s*=\s*"([^"]*)"', current)
        pph_m = _re.search(r'PPH_USERNAME\s*=\s*"([^"]*)"', current)
        fl_user  = fl_m.group(1)  if fl_m  else ""
        pph_user = pph_m.group(1) if pph_m else ""
    except FileNotFoundError:
        fl_user = pph_user = ""

    kw  = [k.strip() for k in data.get("keywords", [])     if k.strip()]
    ft  = [t.strip() for t in data.get("filter_terms", []) if t.strip()]
    pl  = data.get("platforms", ["freelancer"])

    kw_str = "[\n    " + ",\n    ".join(f'"{k}"' for k in kw) + ",\n]" if kw else "[]"
    ft_str = "[\n    " + ", ".join(f'"{t}"'      for t in ft) + ",\n]" if ft else "[]"
    pl_str = "[" + ", ".join(f'"{p}"' for p in pl) + "]"

    scraper_browser = data.get("scraper_browser", "auto")
    ai_provider     = data.get("ai_provider",  "claude")
    ollama_model    = data.get("ollama_model", "llama3")
    ollama_url      = data.get("ollama_url",   "http://localhost:11434")

    content = f'''# ============================================================
# JobScoutAI — Settings
#
# This is your control panel for the job hunting agent.
# Change these values to adjust what the agent looks for.
# ============================================================

# --- TIER 1: SEARCH KEYWORDS ---
# What the agent actually searches on the platforms.
# Keep this list short — these become real search requests.
KEYWORDS = {kw_str}

# --- TIER 2: FILTER TERMS ---
# After grabbing results, the agent checks if any of these
# words appear in the job title or description.
# A job scores higher the more of these it matches.
FILTER_TERMS = {ft_str}

# --- BUDGET FILTER ---
# Jobs outside this range (in USD) will be ignored
MIN_BUDGET = {data.get("min_budget", 200)}
MAX_BUDGET = {data.get("max_budget", 1500)}

# --- HOURLY RATE FILTER ---
# Minimum acceptable hourly rate (USD) for hourly jobs
MIN_HOURLY_RATE = {data.get("min_hourly_rate", 8)}

# --- YOUR AVAILABILITY ---
# Helps the AI decide if a job is realistic for you
HOURS_PER_WEEK = {data.get("hours_per_week", 14)}

# --- PLATFORMS TO SEARCH ---
PLATFORMS = {pl_str}

# --- JOB LOCATION ---
# Used by Indeed and Craigslist to target a specific city/area
JOB_LOCATION = "{data.get("job_location", "Salt Lake City, UT")}"

# --- REMOTE JOBS ---
# When True, JobSpy scrapers also run a second search with location="Remote"
INCLUDE_REMOTE = {data.get("include_remote", True)}

# --- YOUR CONTACT EMAIL ---
NOTIFICATION_EMAIL = "{data.get("notification_email", "")}"

# --- SCRAPING METHOD ---
# Controls which browser is used for Indeed, ZipRecruiter, and Upwork.
# Options:
#   "auto"        — tries Firefox first, then Chrome, then ScraperAPI
#   "firefox"     — use Firefox only (must be installed)
#   "chrome"      — use Chrome only (must be installed)
#   "scraperapi"  — skip browser entirely, use ScraperAPI (requires key)
SCRAPER_BROWSER = "{scraper_browser}"

# --- AI PROVIDER ---
# "claude" uses Anthropic API (requires ANTHROPIC_API_KEY in .env)
# "ollama" uses local Ollama — free, no API key (install from ollama.com)
AI_PROVIDER = "{ai_provider}"

# Ollama model to use when AI_PROVIDER = "ollama"
# Run `ollama list` to see installed models; pull one with `ollama pull llama3`
OLLAMA_MODEL = "{ollama_model}"

# Ollama API base URL — change only if you run Ollama on a different host/port
OLLAMA_URL = "{ollama_url}"

# --- CRAIGSLIST REGION ---
# Your local Craigslist subdomain (e.g. "saltlakecity", "newyork", "sfbay")
# Find yours at https://www.craigslist.org/about/sites
# Leave empty to auto-detect from JOB_LOCATION
CRAIGSLIST_REGION = "{data.get("craigslist_region", "saltlakecity")}"

# --- ACCOUNTS (fill in after registration) ---
FREELANCER_USERNAME = "{fl_user}"    # fill in after creating account
PPH_USERNAME = "{pph_user}"           # fill in after creating account
'''
    with open(_SETTINGS_PY_PATH, "w", encoding="utf-8") as f:
        f.write(content)


def _compute_source_stats(applications):
    """Compute per-platform performance from all non-draft applications.

    Returns a list of dicts sorted by platform name, each with:
    platform, total (applications), replied (replied/negotiating/won/lost), won.
    """
    stats = {}
    for row in applications:
        if row["status"] == "draft":
            continue
        platform = row["platform"] or "Unknown"
        if platform not in stats:
            stats[platform] = {"total": 0, "replied": 0, "won": 0}
        stats[platform]["total"] += 1
        if row["status"] in ("replied", "negotiating", "won", "lost"):
            stats[platform]["replied"] += 1
        if row["status"] == "won":
            stats[platform]["won"] += 1
    return [{"platform": k, **v} for k, v in sorted(stats.items())]


def _compute_proposal_stats(applications):
    """Compute aggregate proposal statistics from all non-draft applications."""
    non_draft = [r for r in applications if r["status"] != "draft"]
    if not non_draft:
        return {
            "total_sent": 0, "avg_bid": None,
            "most_common_platform": "—", "response_rate": "—", "win_rate": "—",
        }

    total    = len(non_draft)
    bids     = [r["bid_amount"] for r in non_draft if r["bid_amount"]]
    avg_bid  = round(sum(bids) / len(bids)) if bids else None

    platforms = {}
    for r in non_draft:
        p = r["platform"] or "Unknown"
        platforms[p] = platforms.get(p, 0) + 1
    most_common = max(platforms, key=platforms.get) if platforms else "—"

    replied = sum(1 for r in non_draft if r["status"] in ("replied", "negotiating", "won", "lost"))
    won     = sum(1 for r in non_draft if r["status"] == "won")

    return {
        "total_sent":           total,
        "avg_bid":              avg_bid,
        "most_common_platform": most_common,
        "response_rate":        f"{round(replied / total * 100)}%" if total else "—",
        "win_rate":             f"{round(won    / total * 100)}%" if total else "—",
    }


def _load_scraper_api_key():
    """Return the current ScraperAPI key from env or config/scraper_api.json."""
    key = os.getenv("SCRAPER_API_KEY", "")
    if not key:
        try:
            with open(_SCRAPER_API_CONFIG_PATH, "r", encoding="utf-8") as fh:
                key = json.load(fh).get("api_key", "")
        except Exception:
            pass
    return key


def _load_profiles():
    """Load all search profile JSON files from config/profiles/.

    Returns a list of profile dicts sorted by filename.  Each dict gains a
    '_key' field (filename without .json) used as the profile identifier.
    """
    profiles = []
    if not os.path.isdir(_PROFILES_DIR_APP):
        return profiles
    for fname in sorted(os.listdir(_PROFILES_DIR_APP)):
        if not fname.endswith(".json"):
            continue
        try:
            with open(os.path.join(_PROFILES_DIR_APP, fname), "r", encoding="utf-8") as fh:
                p = json.load(fh)
                p["_key"] = fname[:-5]   # strip .json
                profiles.append(p)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
    return profiles


def _render_settings(active_tab="scraper", saved=None, error=None):
    """Load all config data and render the Settings page.

    Centralises data loading so every settings route that redirects back
    to the page uses the same fresh data. active_tab controls which tab
    panel is shown on load.
    """
    from tracker.scheduler import scheduler

    settings     = _load_settings_fresh()
    filter_cfg   = _load_json_config(_FILTER_CONFIG_PATH_APP, {
        "standard_min_score": 7, "quick_win_min_score": 5,
        "quick_win_max_hours": 4, "quick_win_tier_enabled": True,
        "email_digest_enabled": True,
    })
    notif_cfg    = _load_json_config(_NOTIF_CONFIG_PATH, {
        "notification_email": "", "send_on_new_jobs": True,
        "send_on_followup_due": False, "send_on_nothing_new": False,
    })
    profile      = _load_json_config(_PROFILE_PATH_APP, {
        "primary_skills": [], "secondary_skills": [], "avoid": [],
        "proof_points": [], "max_hours_per_week": 14,
        "open_to_fulltime": True, "min_annual_salary": 55000,
        "accepted_job_types": ["freelance", "parttime", "fulltime"],
    })
    raw_overrides  = _load_json_config(_TAG_OVERRIDES_PATH_APP, {})
    weighted_tags  = get_weighted_skip_tags()
    all_apps       = get_all_applications()

    try:
        with open(_PROPOSAL_RULES_PATH_APP, "r", encoding="utf-8") as fh:
            proposal_rules_txt = fh.read()
    except FileNotFoundError:
        proposal_rules_txt = ""

    # Load rating prompt templates and their hardcoded defaults (for Reset buttons)
    from job_hunter.filter import _DEFAULT_STANDARD_PROMPT, _DEFAULT_QUICKWIN_PROMPT
    try:
        with open(_RATING_PROMPT_STANDARD_PATH_APP, "r", encoding="utf-8") as fh:
            rating_prompt_standard = fh.read()
    except FileNotFoundError:
        rating_prompt_standard = _DEFAULT_STANDARD_PROMPT

    try:
        with open(_RATING_PROMPT_QUICKWIN_PATH_APP, "r", encoding="utf-8") as fh:
            rating_prompt_quickwin = fh.read()
    except FileNotFoundError:
        rating_prompt_quickwin = _DEFAULT_QUICKWIN_PROMPT

    _OV_DEFAULTS = {
        "weight_override":  None,
        "temporary":        False,
        "expires":          None,
        "permanent_avoid":  False,
        "days":             7,
    }
    overrides = {}
    for t in weighted_tags:
        name = t["tag"]
        overrides[name] = {**_OV_DEFAULTS, **raw_overrides.get(name, {})}

    _unlocked        = profile.get("unlocked_skills", {})
    unlocked_primary = [s for s, v in _unlocked.items() if isinstance(v, dict) and v.get("level") == "primary"]
    unlocked_secondary = [s for s, v in _unlocked.items() if isinstance(v, dict) and v.get("level") == "secondary"]

    _jtr          = _load_json_config(_JOB_TYPE_RULES_PATH_APP, {
        "source_defaults":    {},
        "fulltime_keywords":  [],
        "parttime_keywords":  [],
        "freelance_keywords": [],
    })
    _src_defs     = _jtr.get("source_defaults", {})
    jtr_source_rows = [
        (key, _src_defs.get(key, "freelance"), display)
        for key, display in _SOURCE_DISPLAY_NAMES.items()
    ]
    jtr_fulltime_kw  = "\n".join(_jtr.get("fulltime_keywords",  []))
    jtr_parttime_kw  = "\n".join(_jtr.get("parttime_keywords",  []))
    jtr_freelance_kw = "\n".join(_jtr.get("freelance_keywords", []))

    email_sources = _load_json_config(_EMAIL_SOURCES_PATH_APP, [
        {
            "name": "Freelancer.com",
            "sender": "noreply@notifications.freelancer.com",
            "enabled": True,
            "parser": "freelancer",
            "fetch_pages": True,
        }
    ])

    scraper_api_key = _load_scraper_api_key()
    scraper_api_masked = (
        (scraper_api_key[:4] + "..." + scraper_api_key[-4:])
        if len(scraper_api_key) >= 8 else scraper_api_key
    )
    profiles = _load_profiles()

    # Detect installed browsers for the Settings UI status indicators.
    # Import lazily — selenium may not be installed, and detection launches
    # real browser processes (kept short by detect_browsers()).
    browser_detected = {"firefox": False, "chrome": False}
    try:
        from job_hunter.browser import detect_browsers
        browser_detected = detect_browsers()
    except Exception:
        pass

    _resume_content_path = os.path.join("config", "resume_content.txt")
    try:
        with open(_resume_content_path, "r", encoding="utf-8") as fh:
            resume_content = fh.read()
    except FileNotFoundError:
        resume_content = ""

    scheduler_cfg = _load_scheduler_config()
    sched_next_run = None
    try:
        job = scheduler.get_job("scheduled_scrape")
        if job and getattr(job, "next_run_time", None):
            sched_next_run = job.next_run_time.strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass

    api_keys = {
        "anthropic_api_key":       os.getenv("ANTHROPIC_API_KEY", ""),
        "scraper_api_key":         os.getenv("SCRAPER_API_KEY", ""),
        "gmail_client_secret_path": os.getenv("GMAIL_CLIENT_SECRET_PATH", "client_secret.json"),
        "notification_email":      os.getenv("NOTIFICATION_EMAIL", ""),
    }

    return render_template(
        "settings.html",
        settings             = settings,
        filter_cfg           = filter_cfg,
        notif_cfg            = notif_cfg,
        profile              = profile,
        overrides            = overrides,
        weighted_tags        = weighted_tags,
        proposal_rules_txt       = proposal_rules_txt,
        rating_prompt_standard         = rating_prompt_standard,
        rating_prompt_quickwin         = rating_prompt_quickwin,
        rating_prompt_standard_default = _DEFAULT_STANDARD_PROMPT,
        rating_prompt_quickwin_default = _DEFAULT_QUICKWIN_PROMPT,
        unlocked_primary         = unlocked_primary,
        unlocked_secondary   = unlocked_secondary,
        jtr_source_rows      = jtr_source_rows,
        jtr_fulltime_kw      = jtr_fulltime_kw,
        jtr_parttime_kw      = jtr_parttime_kw,
        jtr_freelance_kw     = jtr_freelance_kw,
        stats                = {
            "source":   _compute_source_stats(all_apps),
            "proposal": _compute_proposal_stats(all_apps),
        },
        active_tab         = active_tab,
        saved              = saved,
        error              = error,
        email_sources       = email_sources,
        scheduler_cfg       = scheduler_cfg,
        scheduler_next_run  = sched_next_run,
        scraper_api_key     = scraper_api_key,
        scraper_api_masked  = scraper_api_masked,
        browser_detected    = browser_detected,
        profiles            = profiles,
        resume_content      = resume_content,
        api_keys            = api_keys,
        current_page        = "settings",
    )


def _find_resume_for_job(job_title):
    """Check if a resume HTML file exists for a given job title.

    Searches data/resumes/ for files whose name contains the sanitized job title.
    Returns the most-recently-created matching filename, or None if not found.
    """
    import re as _re
    resumes_dir = os.path.join("data", "resumes")
    if not os.path.exists(resumes_dir):
        return None

    safe_title = _re.sub(r'[^a-zA-Z0-9_-]', '_', job_title[:50])

    for filename in sorted(os.listdir(resumes_dir), reverse=True):
        if safe_title in filename and filename.endswith(".html"):
            return filename

    return None


def _check_skill_fabrication(html):
    """Check if AI-generated resume HTML mentions skills not in the user's profile.

    Loads primary_skills and secondary_skills from profile.json, then scans the
    HTML for common tool/software names that don't appear in those lists.
    Returns a list of flagged tool names (may be empty).
    """
    profile = _load_json_config(_PROFILE_PATH_APP, {})
    all_known = set()
    for skill in profile.get("primary_skills", []) + profile.get("secondary_skills", []):
        all_known.add(skill.lower())
        for word in skill.lower().split():
            if len(word) > 2:
                all_known.add(word)
    # Also include learning_interest as known (they may appear as "eager to learn")
    for skill in profile.get("learning_interest", []):
        all_known.add(skill.lower())

    tools_to_check = [
        "QuickBooks", "Power BI", "Tableau", "SAP", "NetSuite",
        "Sage", "Xero", "Salesforce", "SharePoint", "Power Automate",
        "SQL Server", "PostgreSQL", "MongoDB", "AWS", "Azure",
        "Snowflake", "DOMO", "Looker", "Workday", "ADP",
        "Dynamics 365", "JIRA", "Confluence", "HubSpot",
        "Hadoop", "Spark", "Docker", "Kubernetes",
        "React", "Angular", "Vue", "Node.js", "Django",
        "TensorFlow", "PyTorch", "R Studio",
    ]

    html_lower = html.lower()
    warnings = []
    for tool in tools_to_check:
        if tool.lower() in html_lower and tool.lower() not in all_known:
            warnings.append(tool)
    return warnings


def _unlock_skills(app_id):
    """Add skills from a won application to config/profile.json.

    Reads the skills_needed field from the given application row.
    Each skill is normalised (stripped, lowercase) for deduplication, but
    stored in its original casing. Logic per skill:
      - Already in primary_skills (case-insensitive) → no change
      - Already in secondary_skills (case-insensitive) → promote to primary_skills
      - New skill → add to secondary_skills
    Maintains an 'unlocked_skills' dict in profile.json recording when and from
    which job each skill was first unlocked.
    Logs the changes as a 'Note' communication on the application timeline.
    Idempotent: running twice produces no duplicates.
    """
    from tracker.database import get_application, add_communication

    app = get_application(app_id)
    if not app:
        return

    skills_raw = dict(app).get("skills_needed") or ""
    if not skills_raw.strip():
        return

    new_skills = [s.strip() for s in skills_raw.split(",") if s.strip()]
    if not new_skills:
        return

    try:
        with open(_PROFILE_PATH_APP, "r", encoding="utf-8") as fh:
            profile = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        profile = {}

    primary   = profile.get("primary_skills", [])
    secondary = profile.get("secondary_skills", [])
    unlocked  = profile.get("unlocked_skills", {})

    primary_lower   = {s.lower() for s in primary}
    secondary_lower = {s.lower() for s in secondary}

    job_title    = dict(app).get("job_title", "")
    today_str    = str(date.today())
    added_secondary = []
    promoted        = []

    for skill in new_skills:
        key = skill.lower()
        if key in primary_lower:
            continue
        if key in secondary_lower:
            secondary = [s for s in secondary if s.lower() != key]
            primary.append(skill)
            primary_lower.add(key)
            secondary_lower.discard(key)
            promoted.append(skill)
            unlocked[skill] = {
                "date":  today_str,
                "job":   job_title,
                "level": "primary",
            }
        else:
            secondary.append(skill)
            secondary_lower.add(key)
            added_secondary.append(skill)
            if skill not in unlocked:
                unlocked[skill] = {
                    "date":  today_str,
                    "job":   job_title,
                    "level": "secondary",
                }

    if not added_secondary and not promoted:
        return

    profile["primary_skills"]   = primary
    profile["secondary_skills"] = secondary
    profile["unlocked_skills"]  = unlocked

    with open(_PROFILE_PATH_APP, "w", encoding="utf-8") as fh:
        json.dump(profile, fh, indent=2)

    lines = []
    if added_secondary:
        lines.append("Added to secondary skills: " + ", ".join(added_secondary))
    if promoted:
        lines.append("Promoted to primary skills: " + ", ".join(promoted))

    add_communication({
        "application_id": app_id,
        "type":    "Note",
        "subject": "Skills unlocked",
        "body":    "Won job triggered skill updates:\n" + "\n".join(f"- {l}" for l in lines),
    })

    print(f"  [skill unlock] app {app_id}: {'; '.join(lines)}")


def _get_available_jobs():
    """Load scraped jobs from the last 7 days of result files.

    Merges all data/jobs_YYYY-MM-DD.json files from the past 7 days,
    deduplicates by job URL (keeping the most recent version if a job
    appears in multiple files), and returns only jobs the AI marked as
    apply or quick_win, plus any manual entries (no verdict).

    Returns an empty list if no files exist or the scraper has not run.
    """
    data_dir = "data"
    cutoff = date.today() - timedelta(days=7)
    all_jobs = {}  # keyed by URL for dedup — later files overwrite earlier ones

    for path in sorted(glob.glob(os.path.join(data_dir, "jobs_*.json"))):
        m = re.search(r"jobs_(\d{4}-\d{2}-\d{2})\.json$", path)
        if not m:
            continue
        try:
            file_date = date.fromisoformat(m.group(1))
        except ValueError:
            continue
        if file_date < cutoff:
            continue

        try:
            jobs = json.load(open(path, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue

        for job in jobs:
            if job.get("verdict") not in ("apply", "quick_win", "manual", None):
                continue
            url = job.get("link", "")
            if url:
                all_jobs[url] = job

    return list(all_jobs.values())


def _stream_command(cmd_args):
    """Run a command as a subprocess and stream each output line as an SSE event.

    Uses iter(readline, "") instead of iterating process.stdout directly — the
    direct iteration buffers internally in Python and causes chunks rather than
    line-by-line delivery. readline() returns one line at a time immediately.

    Yields lines from stdout+stderr merged, sends a final [EXIT N] data event,
    then a synthetic 'done' event so the browser EventSource knows the stream ended.
    PYTHONUNBUFFERED=1 is injected into the environment so print() calls flush immediately.
    """
    def generate():
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        try:
            process = subprocess.Popen(
                cmd_args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=os.getcwd(),
                env=env,
            )
            for line in iter(process.stdout.readline, ""):
                yield f"data: {line.rstrip()}\n\n"
            process.wait()
            yield f"data: [EXIT {process.returncode}]\n\n"
        except Exception as exc:
            yield f"data: [ERROR] {exc}\n\n"
        yield "event: done\ndata: done\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":       "keep-alive",
        },
    )
