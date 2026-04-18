# ============================================================
# JobScoutAI — Email Notifier
#
# Builds and sends a daily briefing email in one of three
# states based on what's new and what needs action:
#
#   STATE 1 — New jobs found (subject shows new count)
#   STATE 2 — No new jobs but follow-ups are due
#   STATE 3 — Nothing to action today
#
# The email body has two sections:
#   Section 1 — "New Opportunities"  (scraped jobs NOT in tracker)
#   Section 2 — "Applications in Progress" (sent/replied rows)
#
# Entry point:  send_notification()
# Dependencies: config/settings.py, tracker/database.py,
#               GMAIL_CLIENT_SECRET_PATH in .env
# ============================================================

import glob
import json
import os
import sqlite3
from datetime import date, timedelta

from dotenv import load_dotenv
from simplegmail import Gmail

from config.settings import NOTIFICATION_EMAIL

load_dotenv()

_CLIENT_SECRET_PATH = os.getenv("GMAIL_CLIENT_SECRET_PATH", "client_secret.json")
_DB_PATH            = "data/tracker.db"


# ── Data loaders ─────────────────────────────────────────────

def _load_latest_jobs():
    """Find and load the most recently dated jobs JSON file from data/.

    Returns a list of job dicts, or an empty list if no file exists.
    """
    files = sorted(glob.glob("data/jobs_*.json"))

    if not files:
        return []

    with open(files[-1], "r", encoding="utf-8") as f:
        return json.load(f)


def _load_latest_skip_analysis():
    """Find and load the most recently dated skip_analysis JSON file from data/.

    Returns a skip_summary dict, or None if no file exists.
    """
    files = sorted(glob.glob("data/skip_analysis_*.json"))

    if not files:
        return None

    try:
        with open(files[-1], "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def _load_in_progress_applications(today_str):
    """Query tracker.db for applications with status 'sent' or 'replied'.

    Returns a list of plain dicts, each enriched with:
      - days_since_sent      : integer days elapsed since date_sent
      - days_until_followup  : integer days until follow_up_date (negative = past)
      - followup_due         : True if follow_up_date <= today or is null/missing

    Returns an empty list if the database file does not exist yet.
    """
    if not os.path.exists(_DB_PATH):
        return []

    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row

    rows = conn.execute("""
        SELECT job_title, job_url, platform, bid_amount,
               date_sent, follow_up_date
        FROM   applications
        WHERE  status IN ('sent', 'replied')
        ORDER  BY date_sent DESC
    """).fetchall()

    conn.close()

    today   = date.fromisoformat(today_str)
    result  = []

    for r in rows:
        row = dict(r)

        if row.get("date_sent"):
            try:
                sent = date.fromisoformat(row["date_sent"])
                row["days_since_sent"] = (today - sent).days
            except ValueError:
                row["days_since_sent"] = None
        else:
            row["days_since_sent"] = None

        fup = row.get("follow_up_date")

        if fup:
            try:
                fup_date = date.fromisoformat(fup)
                row["days_until_followup"] = (fup_date - today).days
                row["followup_due"]        = fup_date <= today
            except ValueError:
                row["days_until_followup"] = None
                row["followup_due"]        = False
        else:
            row["days_until_followup"] = None
            row["followup_due"]        = False

        result.append(row)

    return result


def _split_new_jobs(all_jobs, in_progress):
    """Return only the scraped jobs that do NOT already exist in the tracker.

    Deduplication is by (title, source) vs (job_title, platform).
    Jobs with a tracker entry in any status are excluded so the email
    only surfaces genuinely new opportunities.
    """
    if not os.path.exists(_DB_PATH):
        return list(all_jobs)

    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row

    existing_rows = conn.execute(
        "SELECT job_title, platform FROM applications"
    ).fetchall()

    conn.close()

    existing = {(r["job_title"], r["platform"]) for r in existing_rows}
    return [j for j in all_jobs if (j["title"], j["source"]) not in existing]


# ── HTML builders ─────────────────────────────────────────────

_CELL = "padding: 10px 8px; border-bottom: 1px solid #e0e0e0; vertical-align: top;"
_TH   = "padding: 10px 8px; border-bottom: 2px solid #ccc; background: #f5f5f5; text-align: left;"


_SOURCE_LABEL = {
    "web_scraper":  ("Web",   "#1a73e8", "#e8f0fe"),
    "email_digest": ("Email", "#d35400", "#fef3e2"),
}


def _job_rows_html(jobs):
    """Build the <tbody> rows HTML for a list of jobs.

    Each row includes task_summary and red_flags (when present) below the title.
    Returns a plain HTML string of <tr> elements.
    """
    rows = ""
    for job in jobs:
        budget        = f"${job['budget']:.0f}" if job.get("budget") is not None else "—"
        channel       = job.get("channel", "")
        label, fg, bg = _SOURCE_LABEL.get(channel, ("", "#888", "#f5f5f5"))
        source_badge  = (
            f'<span style="display:inline-block;padding:1px 7px;border-radius:9px;'
            f'font-size:11px;font-weight:bold;background:{bg};color:{fg};">{label}</span>'
            if label else ""
        )
        task_summary = job.get("task_summary") or ""
        red_flags    = job.get("red_flags") or ""
        summary_line = (
            f'<br><span style="font-size: 12px; color: #666;">{task_summary}</span>'
            if task_summary else ""
        )
        flags_line = (
            f'<br><span style="font-size: 12px; color: #e65c00;">&#9888; {red_flags}</span>'
            if red_flags else ""
        )
        rows += f"""
        <tr>
          <td style="{_CELL}">
            <a href="{job['link']}" style="font-weight: bold; color: #1a73e8; text-decoration: none;">
              {job['title']}
            </a>
            {summary_line}{flags_line}<br>
            <span style="font-size: 12px; color: #888;">{job['source']}</span>
            {source_badge}
          </td>
          <td style="{_CELL}">{budget}</td>
          <td style="{_CELL}; text-align: center;">{job.get('score', '—')}/10</td>
          <td style="{_CELL}; color: #444;">{job.get('reason', '')}</td>
        </tr>"""
    return rows


def _build_new_jobs_section(new_jobs):
    """Build the HTML block for Section 1 — New Opportunities.

    Jobs are grouped by channel (Email Digest first, then Web) with a small
    sub-heading label between groups. Returns an HTML string containing the
    section heading, optional group labels, and a table per group.
    """
    email_jobs = [j for j in new_jobs if j.get("channel") == "email_digest"]
    web_jobs   = [j for j in new_jobs if j.get("channel") == "web_scraper"]
    other_jobs = [j for j in new_jobs if j.get("channel") not in ("email_digest", "web_scraper")]

    table_html = f"""
    <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
      <thead>
        <tr>
          <th style="{_TH}">Job</th>
          <th style="{_TH}">Budget</th>
          <th style="{_TH}">Score</th>
          <th style="{_TH}">AI Reason</th>
        </tr>
      </thead>
      <tbody>"""

    groups = [
        (email_jobs, "Email Digest", "#d35400"),
        (web_jobs,   "Web Scraper",  "#1a73e8"),
        (other_jobs, "Other",        "#888"),
    ]

    has_multiple_sources = sum(1 for grp, _, _ in groups if grp) > 1

    for group, label, colour in groups:
        if not group:
            continue
        if has_multiple_sources:
            table_html += f"""
      <tr>
        <td colspan="4" style="padding: 8px 8px 4px; font-size: 11px; font-weight: bold;
            text-transform: uppercase; letter-spacing: .06em; color: {colour};
            border-bottom: 1px solid #e0e0e0;">{label} ({len(group)})</td>
      </tr>"""
        table_html += _job_rows_html(group)

    table_html += "\n      </tbody>\n    </table>"

    return f"""
    <h3 style="margin: 28px 0 8px; color: #1a73e8;">
      New Opportunities ({len(new_jobs)})
    </h3>{table_html}"""


def _build_in_progress_section(in_progress):
    """Build the HTML block for Section 2 — Applications in Progress.

    Rows where follow-up is due (follow_up_date <= today or not set)
    are highlighted in red with a FOLLOW-UP DUE badge.
    Returns an HTML string containing the section heading and table.
    """
    rows_html = ""

    for app in in_progress:
        bid     = f"${app['bid_amount']:.0f}" if app.get("bid_amount") is not None else "—"
        d_sent  = app.get("date_sent")  or "—"
        days_s  = f"{app['days_since_sent']}d ago" if app.get("days_since_sent") is not None else "—"

        fup_date = app.get("follow_up_date") or "—"

        if app["followup_due"]:
            days_f_raw = app.get("days_until_followup")
            if days_f_raw is not None and days_f_raw < 0:
                days_f = f"{abs(days_f_raw)}d overdue"
            else:
                days_f = "today"
            fup_cell  = f'<span style="color: #c62828; font-weight: bold;">{fup_date} — FOLLOW-UP DUE ({days_f})</span>'
            row_style = "background: #fff3f3;"
        else:
            days_u    = app.get("days_until_followup")
            days_f    = f"in {days_u}d" if days_u is not None else "—"
            fup_cell  = f'{fup_date} <span style="color: #888; font-size: 12px;">({days_f})</span>'
            row_style = ""

        title_html = (
            f'<a href="{app["job_url"]}" style="color: #1a73e8; text-decoration: none;">'
            f'{app["job_title"]}</a>'
            if app.get("job_url")
            else app.get("job_title", "—")
        )

        rows_html += f"""
        <tr style="{row_style}">
          <td style="{_CELL}">{title_html}<br>
            <span style="font-size: 12px; color: #888;">{app.get('platform', '—')}</span>
          </td>
          <td style="{_CELL}">{bid}</td>
          <td style="{_CELL}">{d_sent}<br>
            <span style="font-size: 12px; color: #888;">{days_s}</span>
          </td>
          <td style="{_CELL}">{fup_cell}</td>
        </tr>"""

    return f"""
    <h3 style="margin: 28px 0 8px; color: #555;">
      Applications in Progress ({len(in_progress)})
    </h3>
    <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
      <thead>
        <tr>
          <th style="{_TH}">Job</th>
          <th style="{_TH}">Bid</th>
          <th style="{_TH}">Sent</th>
          <th style="{_TH}">Follow-up</th>
        </tr>
      </thead>
      <tbody>{rows_html}</tbody>
    </table>"""


def _quick_win_rows_html(jobs):
    """Build the <tbody> rows HTML for the Quick Wins table.

    Mirrors _job_rows_html() but adds an Estimated Hours column populated
    from the estimated_hours field set by the quick-win rating prompt.
    Also includes task_summary and red_flags (when present) below the title.
    Returns a plain HTML string of <tr> elements.
    """
    rows = ""
    for job in jobs:
        budget        = f"${job['budget']:.0f}" if job.get("budget") is not None else "—"
        channel       = job.get("channel", "")
        label, fg, bg = _SOURCE_LABEL.get(channel, ("", "#888", "#f5f5f5"))
        source_badge  = (
            f'<span style="display:inline-block;padding:1px 7px;border-radius:9px;'
            f'font-size:11px;font-weight:bold;background:{bg};color:{fg};">{label}</span>'
            if label else ""
        )
        hours        = job.get("estimated_hours")
        hours_str    = f"~{hours}h" if hours is not None else "—"
        task_summary = job.get("task_summary") or ""
        red_flags    = job.get("red_flags") or ""
        summary_line = (
            f'<br><span style="font-size: 12px; color: #666;">{task_summary}</span>'
            if task_summary else ""
        )
        flags_line = (
            f'<br><span style="font-size: 12px; color: #e65c00;">&#9888; {red_flags}</span>'
            if red_flags else ""
        )
        rows += f"""
        <tr>
          <td style="{_CELL}">
            <a href="{job['link']}" style="font-weight: bold; color: #0d9488; text-decoration: none;">
              {job['title']}
            </a>
            {summary_line}{flags_line}<br>
            <span style="font-size: 12px; color: #888;">{job['source']}</span>
            {source_badge}
          </td>
          <td style="{_CELL}">{budget}</td>
          <td style="{_CELL}; text-align: center;">{job.get('score', '—')}/10</td>
          <td style="{_CELL}; text-align: center;">{hours_str}</td>
          <td style="{_CELL}; color: #444;">{job.get('reason', '')}</td>
        </tr>"""
    return rows


def _build_quick_wins_section(quick_win_jobs):
    """Build the HTML block for Section 3 — Quick Wins.

    Small or hourly-rate jobs rated 6+ by the quick-win prompt.
    Includes an Estimated Hours column from Claude's response.
    Uses a teal header to distinguish from the standard opportunities section.
    Returns an HTML string with the section heading and table.
    """
    table_html = f"""
    <table style="width: 100%; border-collapse: collapse; font-size: 14px;">
      <thead>
        <tr>
          <th style="{_TH}">Job</th>
          <th style="{_TH}">Budget / Rate</th>
          <th style="{_TH}">Score</th>
          <th style="{_TH}">Est. Hours</th>
          <th style="{_TH}">AI Reason</th>
        </tr>
      </thead>
      <tbody>
        {_quick_win_rows_html(quick_win_jobs)}
      </tbody>
    </table>"""

    return f"""
    <h3 style="margin: 28px 0 4px; color: #0d9488;">
      Quick Wins ({len(quick_win_jobs)})
    </h3>
    <p style="margin: 0 0 8px; font-size: 13px; color: #0d9488;">
      Fast turnaround, portfolio builders
    </p>{table_html}"""


def _build_skip_summary_section(skip_analysis):
    """Build the HTML block for the Skip Intelligence section of the email.

    Renders two tables:
      1. Skip Reason Breakdown — why jobs were rejected today
      2. Skills the Market Wants — top skills from rejected jobs not in the user's profile

    Returns an empty string if skip_analysis is None or has no data.
    """
    if not skip_analysis:
        return ""

    categories = skip_analysis.get("categories", {})
    skills_gap = skip_analysis.get("skills_gap", {})
    total_rated   = skip_analysis.get("total_rated", 0)
    total_skipped = skip_analysis.get("total_skipped", 0)

    if not categories and not skills_gap:
        return ""

    html = f"""
    <hr style="border:none;border-top:1px solid #e0e0e0;margin:28px 0 20px;">
    <h3 style="color:#e67e22;margin:0 0 4px;">Skip Reason Breakdown</h3>
    <p style="color:#888;font-size:13px;margin:0 0 10px;">
      {total_skipped} of {total_rated} rated jobs didn't make the cut today
    </p>"""

    if categories:
        sorted_cats = sorted(categories.items(), key=lambda x: x[1], reverse=True)
        rows = "".join(
            f'<tr><td style="{_CELL}">{cat}</td>'
            f'<td style="{_CELL};text-align:center;font-weight:bold;">{count}</td></tr>'
            for cat, count in sorted_cats
        )
        html += f"""
    <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:20px;">
      <thead>
        <tr>
          <th style="{_TH}">Reason</th>
          <th style="{_TH}">Count</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>"""

    if skills_gap:
        top_gaps = sorted(skills_gap.items(), key=lambda x: x[1], reverse=True)[:10]
        gap_rows = "".join(
            f'<tr><td style="{_CELL}">{skill}</td>'
            f'<td style="{_CELL};text-align:center;font-weight:bold;">{count}</td></tr>'
            for skill, count in top_gaps
        )
        top3 = ", ".join(s for s, _ in top_gaps[:3])
        html += f"""
    <h3 style="color:#3498db;margin:20px 0 4px;">Skills the Market Wants</h3>
    <p style="color:#888;font-size:13px;margin:0 0 10px;">
      Top skills from rejected jobs that aren't in your profile — consider adding these
    </p>
    <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:12px;">
      <thead>
        <tr>
          <th style="{_TH}">Skill</th>
          <th style="{_TH}">Appearances</th>
        </tr>
      </thead>
      <tbody>{gap_rows}</tbody>
    </table>
    <p style="font-size:13px;color:#555;margin:8px 0 0;">
      <strong>Consider expanding your skills in:</strong> {top3}
    </p>"""

    return html


def _build_html(state, new_jobs, in_progress, today_str, skip_analysis=None):
    """Assemble the full HTML email body for the given state.

    STATE 1 — shows all sections (standard new jobs, quick wins, in-progress)
    STATE 2 — shows only the in-progress / follow-up section
    STATE 3 — shows a brief 'nothing to action' message
    """
    followup_due_count = sum(1 for a in in_progress if a["followup_due"])

    skip_section = _build_skip_summary_section(skip_analysis)

    if state == 1:
        # Filter to actionable jobs only — skipped/unrated jobs are saved to the
        # results file for analysis but should not appear in the daily email
        standard_jobs  = [j for j in new_jobs if j.get("verdict") == "apply"]
        quick_win_jobs = [j for j in new_jobs if j.get("verdict") == "quick_win"]

        parts = []
        if standard_jobs:
            parts.append(f"{len(standard_jobs)} new job(s)")
        if quick_win_jobs:
            parts.append(f"{len(quick_win_jobs)} quick win(s)")
        subtitle = " + ".join(parts) if parts else f"{len(new_jobs)} job(s) to review"

        sections_html = ""
        if standard_jobs:
            sections_html += _build_new_jobs_section(standard_jobs)
        if quick_win_jobs:
            sections_html += _build_quick_wins_section(quick_win_jobs)
        if in_progress:
            sections_html += _build_in_progress_section(in_progress)
        sections_html += skip_section

    elif state == 2:
        subtitle      = f"No new jobs — {followup_due_count} follow-up(s) due"
        sections_html = _build_in_progress_section(in_progress) + skip_section

    else:
        subtitle      = "No new jobs and no follow-ups due today"
        sections_html = f"""
        <p style="color: #666; margin: 24px 0;">
          No new matches today. Here's what the market looked like:
        </p>
        <p style="margin: 8px 0;">
          <a href="http://localhost:5001" style="color: #1a73e8;">
            Open the Tracker dashboard
          </a>
        </p>""" + skip_section

    return f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #333; max-width: 900px; margin: 0 auto; padding: 24px;">

      <h2 style="color: #1a73e8; margin-bottom: 4px;">JobScoutAI — Daily Briefing</h2>
      <p style="color: #666; margin-top: 0;">{today_str} &nbsp;|&nbsp; {subtitle}</p>
      <hr style="border: none; border-top: 1px solid #e0e0e0; margin: 16px 0;">

      {sections_html}

      <p style="margin-top: 32px; font-size: 12px; color: #aaa;">
        Sent by JobScoutAI &nbsp;|&nbsp; python -m job_hunter.scraper
        &nbsp;|&nbsp;
        <a href="http://localhost:5001" style="color: #aaa;">Tracker dashboard</a>
      </p>

    </body>
    </html>"""


def _build_subject(state, new_jobs, followup_due_count, today_str):
    """Return the appropriate email subject line for the given state.

    In state 1, distinguishes between standard jobs and quick wins in
    the subject so the counts are visible in the email client preview.
    """
    if state == 1:
        standard_count  = sum(1 for j in new_jobs if j.get("verdict") != "quick_win")
        quick_win_count = sum(1 for j in new_jobs if j.get("verdict") == "quick_win")
        parts = []
        if standard_count:
            parts.append(f"{standard_count} new job(s)")
        if quick_win_count:
            parts.append(f"{quick_win_count} quick win(s)")
        label = " + ".join(parts) if parts else f"{len(new_jobs)} job(s)"
        return f"JobScoutAI — {label} found ({today_str})"
    elif state == 2:
        return f"JobScoutAI — No new jobs, {followup_due_count} follow-up(s) due ({today_str})"
    else:
        return f"JobScoutAI — Nothing new today ({today_str})"


# ── Entry point ──────────────────────────────────────────────

def send_notification():
    """Build and send the daily briefing email via Gmail.

    Loads today's scraped results and the tracker database to produce
    a context-aware email in one of three states:
      1 — New jobs found (may also show in-progress applications)
      2 — No new jobs but follow-ups are due
      3 — Nothing to action today

    Prints a confirmation line when the email is sent.
    """
    today_str     = str(date.today())
    all_jobs      = _load_latest_jobs()
    in_progress   = _load_in_progress_applications(today_str)
    new_jobs      = _split_new_jobs(all_jobs, in_progress)
    skip_analysis = _load_latest_skip_analysis()
    # Only count actionable jobs (apply/quick_win) for state determination.
    # Skipped/unrated jobs are saved to the file for analysis but do not trigger state 1.
    actionable_jobs = [j for j in new_jobs if j.get("verdict") in ("apply", "quick_win")]

    followup_due_count = sum(1 for a in in_progress if a["followup_due"])

    if actionable_jobs:
        state = 1
    elif followup_due_count > 0:
        state = 2
    else:
        state = 3

    subject  = _build_subject(state, new_jobs, followup_due_count, today_str)
    body     = _build_html(state, new_jobs, in_progress, today_str, skip_analysis)
    plain    = f"JobScoutAI daily briefing ({today_str}). Open in an HTML-capable client to view."

    gmail  = Gmail(client_secret_file=_CLIENT_SECRET_PATH)
    params = {
        "to":        NOTIFICATION_EMAIL,
        "sender":    NOTIFICATION_EMAIL,
        "subject":   subject,
        "msg_html":  body,
        "msg_plain": plain,
        "signature": False,
    }

    gmail.send_message(**params)
    print(f"  Email sent: {subject}")
