# ============================================================
# JobScoutAI — Tracker blueprint routes
# Handles all tracker-facing routes: index, add, edit, delete,
# draft, skip, restore, archive, available jobs, detail page.
# ============================================================

import glob
import json
import os
import sqlite3
from datetime import date, timedelta

import anthropic
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from tracker.constants import _ALL_PLATFORMS, _COMM_TYPES, SOURCE_TAGS
from tracker.helpers import (
    _build_form_html,
    _compute_stats,
    _enrich_rows,
    _filter_new_jobs,
    _find_resume_for_job,
    _form_data_from_request,
    _get_available_jobs,
    _partition_applications,
    _skip_learning_stats,
    _split_skipped,
    _unlock_skills,
)
from tracker.database import (
    add_application,
    add_communication,
    add_skipped_job,
    archive_skipped_job,
    delete_application,
    get_all_applications,
    get_all_job_feedback,
    get_application,
    get_common_skip_tags,
    get_communications,
    get_latest_comm_type_per_application,
    get_skipped_jobs,
    get_weighted_skip_tags,
    restore_skipped_job,
    update_application,
    update_application_status,
    upsert_skip_tags,
)
from job_hunter.proposer import (
    _build_prompt,
    _load_latest_jobs,
    _load_past_proposals,
    _load_rules,
    _save_draft,
)

tracker_bp = Blueprint("tracker", __name__)

_BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _fetch_job_description_for_resume(url):
    """Attempt to fetch a job description from a URL for resume generation.

    Tries to extract readable text from the page. Returns empty string on
    failure — the user will need to paste the description manually.
    """
    import re as _re
    import requests

    try:
        resp = requests.get(url, headers={"User-Agent": _BROWSER_UA}, timeout=15)
        if resp.status_code != 200:
            return ""
    except Exception:
        return ""

    from bs4 import BeautifulSoup
    soup = BeautifulSoup(resp.text, "html.parser")

    # Remove script/style tags
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)
    # Collapse excessive whitespace
    text = _re.sub(r"\n{3,}", "\n\n", text)
    return text[:5000]


@tracker_bp.route("/")
def index():
    """Render the main page with dashboard, available jobs, add-form, and applications table."""
    rows               = get_all_applications()
    today_str          = str(date.today())
    enriched           = _enrich_rows(rows, today_str)
    latest_comm_types  = get_latest_comm_type_per_application()
    sections           = _partition_applications(enriched, today_str, latest_comm_types)
    skipped            = get_skipped_jobs()
    apply_later_jobs, skipped_list = _split_skipped(skipped, today_str)
    all_available_jobs = _get_available_jobs()
    available_jobs     = _filter_new_jobs(all_available_jobs, rows, skipped, today_str)
    weighted_tags      = get_weighted_skip_tags()

    resume_lookup = {
        row["id"]: _find_resume_for_job(row["job_title"])
        for row in sections["in_progress"]
        if row.get("job_title") and _find_resume_for_job(row["job_title"])
    }

    return render_template(
        "index.html",
        sections             = sections,
        available_jobs       = available_jobs,
        apply_later_jobs     = apply_later_jobs,
        skipped_jobs         = skipped_list,
        common_skip_tags     = get_common_skip_tags(),
        editing              = None,
        today                = today_str,
        stats                = _compute_stats(rows, today_str),
        form_html            = _build_form_html(editing=None, today_str=today_str),
        weighted_skip_tags   = weighted_tags,
        skip_learning_stats  = _skip_learning_stats(weighted_tags),
        source_tags          = SOURCE_TAGS,
        all_platforms        = _ALL_PLATFORMS,
        current_page         = "tracker",
        resume_lookup        = resume_lookup,
    )


@tracker_bp.route("/add", methods=["POST"])
def add_application_route():
    """Handle the new-application form submission and redirect to the index."""
    add_application(_form_data_from_request())
    return redirect(url_for("tracker.index"))


@tracker_bp.route("/edit/<int:app_id>", methods=["GET", "POST"])
def edit_application(app_id):
    """Show the edit form pre-filled with an existing application (GET),
    or save the updated data and redirect to the index (POST).
    """
    if request.method == "POST":
        prev        = get_application(app_id)
        prev_status = dict(prev).get("status", "") if prev else ""
        new_data    = _form_data_from_request()
        update_application(app_id, new_data)
        if new_data.get("status") == "won" and prev_status != "won":
            _unlock_skills(app_id)
        return redirect(url_for("tracker.index"))

    editing            = get_application(app_id)
    rows               = get_all_applications()
    today_str          = str(date.today())
    enriched           = _enrich_rows(rows, today_str)
    latest_comm_types  = get_latest_comm_type_per_application()
    sections           = _partition_applications(enriched, today_str, latest_comm_types)
    skipped            = get_skipped_jobs()
    apply_later_jobs, skipped_list = _split_skipped(skipped, today_str)
    all_available_jobs = _get_available_jobs()
    available_jobs     = _filter_new_jobs(all_available_jobs, rows, skipped, today_str)
    weighted_tags      = get_weighted_skip_tags()

    resume_lookup = {
        row["id"]: _find_resume_for_job(row["job_title"])
        for row in sections["in_progress"]
        if row.get("job_title") and _find_resume_for_job(row["job_title"])
    }

    return render_template(
        "index.html",
        sections             = sections,
        available_jobs       = available_jobs,
        apply_later_jobs     = apply_later_jobs,
        skipped_jobs         = skipped_list,
        common_skip_tags     = get_common_skip_tags(),
        editing              = editing,
        today                = today_str,
        stats                = _compute_stats(rows, today_str),
        form_html            = _build_form_html(editing=editing, today_str=today_str),
        weighted_skip_tags   = weighted_tags,
        skip_learning_stats  = _skip_learning_stats(weighted_tags),
        source_tags          = SOURCE_TAGS,
        all_platforms        = _ALL_PLATFORMS,
        current_page         = "tracker",
        resume_lookup        = resume_lookup,
    )


@tracker_bp.route("/draft", methods=["POST"])
def draft_proposal():
    """Generate a proposal draft for the job identified by job_url in the POST body.

    Receives job_url as a hidden form field (set by the Draft Proposal button).
    Looks the job up by URL in the latest jobs file — this avoids index-mismatch
    bugs that occur when the displayed list is filtered but the file is not.
    Loads past proposals as style examples, builds the Claude prompt, calls the
    API, saves the result as a new 'draft' application, then redirects to the
    edit page so the user can review and finalise the draft immediately.
    """
    job_url        = request.form.get("job_url", "").strip()
    job_title      = request.form.get("job_title", "").strip()
    available_jobs = _get_available_jobs()

    # Step 1: match by URL in the scraped jobs file (primary path).
    selected_job = next(
        (j for j in available_jobs if j.get("link") == job_url),
        None,
    )

    # Step 2: if URL didn't match and we have a URL, the job might be a revisit
    # (synthetic dict from skipped_jobs) — look it up in the database.
    if selected_job is None and job_url:
        db_path = os.path.join("data", "tracker.db")
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM skipped_jobs WHERE job_url = ? AND archived = 0 LIMIT 1",
                (job_url,)
            ).fetchone()
            conn.close()
            if row:
                selected_job = {
                    "title":   row["job_title"],
                    "desc":    row["notes"] or "",
                    "budget":  row["budget"],
                    "link":    row["job_url"],
                    "source":  row["platform"],
                    "channel": "",
                }
        except sqlite3.Error as e:
            print(f"  DB lookup for revisit job failed: {e}")

    # Step 3: if URL is empty, fall back to matching by title in the jobs file.
    if selected_job is None and not job_url and job_title:
        selected_job = next(
            (j for j in available_jobs if j.get("title") == job_title),
            None,
        )

    if selected_job is None:
        return "Job not found.", 404

    past_proposals = _load_past_proposals()
    rules          = _load_rules()
    prompt         = _build_prompt(selected_job, past_proposals, rules)

    try:
        client     = anthropic.Anthropic()
        response   = client.messages.create(
            model      = "claude-sonnet-4-6",
            max_tokens = 1000,
            messages   = [{"role": "user", "content": prompt}]
        )
        draft_text = response.content[0].text.strip()
    except anthropic.APIError as e:
        print(f"  Proposal API error: {e}")
        return redirect(url_for("tracker.index"))

    new_id = _save_draft(selected_job, draft_text)
    return redirect(url_for("tracker.edit_application", app_id=new_id))


@tracker_bp.route("/skip_job", methods=["POST"])
def skip_job_route():
    """Save a job to the skipped_jobs table and update skip tag counts.

    Job data (title, source, budget, score, url) is submitted as hidden
    fields populated by the modal's JS, so no file index lookup is needed.
    Increments skip_tags counts for all used tags.
    """
    f                = request.form
    reasons_list     = f.getlist("reasons")
    custom_tags      = f.get("custom_tags", "").strip()
    apply_later_date = f.get("apply_later_date") or None

    budget_raw = f.get("job_budget", "").strip()
    score_raw  = f.get("job_score", "").strip()

    all_tags = reasons_list + [t.strip() for t in custom_tags.split(",") if t.strip()]

    add_skipped_job({
        "job_title":        f.get("job_title", "").strip(),
        "platform":         f.get("job_platform", "").strip(),
        "source":           f.get("job_channel", "").strip() or None,
        "budget":           float(budget_raw) if budget_raw else None,
        "ai_score":         int(score_raw)    if score_raw  else None,
        "job_url":          f.get("job_url", "").strip(),
        "reasons":          ", ".join(reasons_list),
        "custom_tags":      custom_tags,
        "apply_later_date": apply_later_date,
        "notes":            f.get("notes", "").strip() or None,
    })
    upsert_skip_tags(all_tags)

    return redirect(url_for("tracker.index"))


@tracker_bp.route("/restore_job/<int:job_id>", methods=["POST"])
def restore_job_route(job_id):
    """Delete a skipped_jobs row, returning the job to the available pool."""
    restore_skipped_job(job_id)
    return redirect(url_for("tracker.index"))


@tracker_bp.route("/archive_job/<int:job_id>", methods=["POST"])
def archive_job_route(job_id):
    """Mark a skipped job as permanently archived so it no longer surfaces."""
    archive_skipped_job(job_id)
    return redirect(url_for("tracker.index"))


@tracker_bp.route("/delete_available_job", methods=["POST"])
def delete_available_job():
    """Remove a job from the latest jobs JSON file by URL match.

    Receives job_url as a hidden form field. Finds the most recent
    data/jobs_YYYY-MM-DD.json file, removes the matching entry in place,
    and writes the file back. The job will not reappear until the next
    scraper run produces a new jobs file.
    Returns 404 if the file or job cannot be found.
    """
    job_url = request.form.get("job_url", "").strip()
    if not job_url:
        return "No job URL provided.", 400

    files = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
    if not files:
        return "No jobs file found.", 404

    latest = files[-1]

    with open(latest, "r", encoding="utf-8") as f:
        jobs = json.load(f)

    updated = [j for j in jobs if j.get("link") != job_url]

    if len(updated) == len(jobs):
        return "Job not found in file.", 404

    with open(latest, "w", encoding="utf-8") as f:
        json.dump(updated, f, ensure_ascii=False, indent=2)

    return redirect(url_for("tracker.index"))


@tracker_bp.route("/add_manual_job", methods=["POST"])
def add_manual_job():
    """Append a manually entered job to the latest jobs JSON file (or create one).

    Accepts: title (required), link (required), source, budget, desc.
    The job is tagged with channel='manual', source_key='manual', tier='manual'
    so it appears in Available Jobs with its own source badge and can be drafted
    immediately without running the scraper.
    Redirects to the index page on success.
    """
    title  = request.form.get("title", "").strip()
    link   = request.form.get("link",  "").strip()
    source = request.form.get("source", "Other").strip()
    desc   = request.form.get("desc",   "").strip()

    if not title or not link:
        return "Title and URL are required.", 400

    budget = None
    raw_budget = request.form.get("budget", "").strip()
    if raw_budget:
        try:
            budget = float(raw_budget)
        except ValueError:
            pass

    job = {
        "title":       title,
        "desc":        desc,
        "budget":      budget,
        "budget_text": f"${budget:.0f}" if budget else "Not specified",
        "link":        link,
        "source":      source,
        "source_key":  "manual",
        "channel":     "manual",
        "is_hourly":   False,
        "score":       None,
        "reason":      "",
        "verdict":     "manual",
        "tier":        "manual",
    }

    os.makedirs("data", exist_ok=True)
    files  = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
    target = files[-1] if files else os.path.join("data", f"jobs_{date.today()}.json")

    if os.path.exists(target):
        with open(target, "r", encoding="utf-8") as f:
            jobs = json.load(f)
    else:
        jobs = []

    jobs.append(job)

    with open(target, "w", encoding="utf-8") as f:
        json.dump(jobs, f, ensure_ascii=False, indent=2)

    return redirect(url_for("tracker.index"))


@tracker_bp.route("/quick_apply", methods=["POST"])
def quick_apply():
    """Create a 'sent' application from the Available Jobs one-click Applied modal.

    Receives job_title, platform, job_url, job_type, bid_amount, notes from the
    quick-apply modal form. Creates the application with status='sent' and a
    follow-up date 3 days out, then removes the job from the latest jobs JSON
    file so it no longer appears in Available Jobs. Redirects to the index.
    """
    f       = request.form
    job_url = f.get("job_url", "").strip()
    today   = date.today()
    bid_raw = f.get("bid_amount", "").strip()

    data = {
        "platform":        f.get("platform", "").strip(),
        "job_title":       f.get("job_title", "").strip(),
        "job_url":         job_url,
        "client_name":     "",
        "bid_amount":      float(bid_raw) if bid_raw else None,
        "date_sent":       str(today),
        "status":          "sent",
        "follow_up_date":  str(today + timedelta(days=3)),
        "complexity_score": None,
        "notes":           f.get("notes", "").strip() or None,
        "estimated_days":  None,
        "proposal_text":   None,
        "source":          None,
        "job_type":        f.get("job_type", "freelance"),
    }

    add_application(data)

    # Remove job from latest jobs file (same logic as delete_available_job)
    if job_url:
        files = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
        if files:
            try:
                with open(files[-1], "r", encoding="utf-8") as fh:
                    jobs = json.load(fh)
                updated = [j for j in jobs if j.get("link") != job_url]
                if len(updated) < len(jobs):
                    with open(files[-1], "w", encoding="utf-8") as fh:
                        json.dump(updated, fh, ensure_ascii=False, indent=2)
            except (OSError, json.JSONDecodeError):
                pass

    return redirect(url_for("tracker.index"))


@tracker_bp.route("/apply_job", methods=["POST"])
def apply_job():
    """Create a new application from an Available Job and redirect to the Edit form.

    Pre-populates all fields from the scraped job data so the user only needs
    to review and save — no double-handling.  The job is also removed from the
    latest jobs JSON file so it no longer appears in Available Jobs.
    """
    import re

    job_url = request.form.get("job_url", "").strip()
    if not job_url:
        flash("No job URL provided.", "error")
        return redirect(url_for("tracker.index"))

    # Find the job in available jobs
    available_jobs = _get_available_jobs()
    job = next((j for j in available_jobs if j.get("link") == job_url), None)

    if job is None:
        flash("Job not found in available jobs.", "error")
        return redirect(url_for("tracker.index"))

    today = date.today()
    followup_date = str(today + timedelta(days=3))

    # Resolve bid amount — prefer numeric budget, fall back to parsing budget_text
    bid_amount = job.get("budget")
    if not bid_amount and job.get("budget_text"):
        raw = str(job["budget_text"]).replace(",", "")
        match = re.search(r"[\d.]+", raw)
        if match:
            try:
                bid_amount = float(match.group())
            except ValueError:
                bid_amount = None

    # Build a notes block from any rich scraper fields
    notes_parts = []
    if job.get("task_summary"):
        notes_parts.append(f"Summary: {job['task_summary']}")
    if job.get("red_flags"):
        notes_parts.append(f"Red flags: {job['red_flags']}")
    if job.get("reason"):
        notes_parts.append(f"AI assessment: {job['reason']}")
    notes = "\n".join(notes_parts) or None

    new_id = add_application({
        "platform":         job.get("source", "Unknown"),
        "job_title":        job.get("title", ""),
        "job_url":          job_url,
        "client_name":      job.get("company", ""),
        "bid_amount":       bid_amount,
        "date_sent":        str(today),
        "status":           "sent",
        "follow_up_date":   followup_date,
        "complexity_score": job.get("score"),
        "notes":            notes,
        "estimated_days":   None,
        "proposal_text":    None,
        "source":           job.get("channel", "web_scraper"),
        "job_type":         job.get("job_type", "freelance"),
    })

    # Remove job from the latest jobs JSON file
    files = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
    if files:
        try:
            with open(files[-1], "r", encoding="utf-8") as fh:
                jobs = json.load(fh)
            updated = [j for j in jobs if j.get("link") != job_url]
            if len(updated) < len(jobs):
                with open(files[-1], "w", encoding="utf-8") as fh:
                    json.dump(updated, fh, ensure_ascii=False, indent=2)
        except (OSError, json.JSONDecodeError):
            pass

    return redirect(url_for("tracker.edit_application", app_id=new_id))


import re as _re


def _categorize_reason(reason):
    """Derive a single skip tag string from an AI reason string.

    Used by both mass_skip_route and mass_skip_below_route to auto-tag
    skipped jobs based on the AI's skip reason text.
    """
    if not reason:
        return "auto-skipped"
    r = reason.lower()
    if any(w in r for w in ("budget", "low pay", "underpay")):
        return "low budget"
    if any(w in r for w in ("skill", "require", "experience", "expertise", "proficien")):
        return "skills mismatch"
    if _re.search(r"full.?time|permanent|salaried", r):
        return "full-time only"
    if _re.search(r"location|on.?site|office|local", r):
        return "location mismatch"
    if any(w in r for w in ("react", "angular", "vue", "mobile", "ios", "android")):
        return "wrong tech stack"
    if any(w in r for w in ("design", "ux", "ui ", "figma", "photoshop")):
        return "design heavy"
    if any(w in r for w in ("vague", "unclear", "brief")):
        return "vague brief"
    return "auto-skipped"


@tracker_bp.route("/mass_skip", methods=["POST"])
def mass_skip_route():
    """Skip multiple visible jobs at once with auto-detected category tags.

    Receives a JSON body with a 'jobs' list. Each item has: title, platform,
    budget, score, url, channel, reason. Parses the AI reason text to derive
    a skip tag category, saves each job to skipped_jobs, and increments
    skip_tag counts so the learning system is updated. Returns JSON with
    the count of jobs skipped.
    """
    payload      = request.get_json(silent=True) or {}
    jobs_to_skip = payload.get("jobs", [])

    skipped_count = 0
    all_tags      = []

    for job in jobs_to_skip:
        tag        = _categorize_reason(job.get("reason", ""))
        budget_raw = job.get("budget")
        score_raw  = job.get("score")
        all_tags.append(tag)

        add_skipped_job({
            "job_title":        (job.get("title") or "").strip(),
            "platform":         (job.get("platform") or "").strip(),
            "source":           job.get("channel") or None,
            "budget":           float(budget_raw) if budget_raw else None,
            "ai_score":         int(score_raw)    if score_raw  else None,
            "job_url":          (job.get("url") or "").strip(),
            "reasons":          tag,
            "custom_tags":      "",
            "apply_later_date": None,
            "notes":            None,
        })
        skipped_count += 1

    if all_tags:
        upsert_skip_tags(all_tags)

    return jsonify({"skipped_count": skipped_count})


@tracker_bp.route("/mass_skip_below", methods=["POST"])
def mass_skip_below_route():
    """Skip all AI-rated jobs scoring at or below max_score that were already marked 'skip'.

    Receives JSON body: { "max_score": int }
    Loads the latest jobs file, filters for verdict=="skip" and score <= max_score,
    saves each to skipped_jobs with auto-categorized tags.
    Safe: only touches jobs the AI already rejected — good matches are never affected.
    Returns JSON with skipped_count.
    """
    payload   = request.get_json(silent=True) or {}
    max_score = int(payload.get("max_score", 3))

    files = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
    if not files:
        return jsonify({"skipped_count": 0})

    try:
        with open(files[-1], encoding="utf-8") as fh:
            all_jobs = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return jsonify({"skipped_count": 0})

    to_skip = [
        j for j in all_jobs
        if j.get("verdict") == "skip" and (j.get("score") or 0) <= max_score
    ]

    skipped_count = 0
    all_tags      = []

    for job in to_skip:
        tag = _categorize_reason(job.get("reason", ""))
        all_tags.append(tag)
        add_skipped_job({
            "job_title":        (job.get("title")   or "").strip(),
            "platform":         (job.get("source")  or "").strip(),
            "source":           job.get("channel")  or None,
            "budget":           job.get("budget"),
            "ai_score":         job.get("score"),
            "job_url":          (job.get("link")    or "").strip(),
            "reasons":          tag,
            "custom_tags":      "",
            "apply_later_date": None,
            "notes":            None,
        })
        skipped_count += 1

    if all_tags:
        upsert_skip_tags(all_tags)

    return jsonify({"skipped_count": skipped_count})


@tracker_bp.route("/delete/<int:app_id>", methods=["POST"])
def delete_application_route(app_id):
    """Delete an application and all its communications, then redirect to the dashboard."""
    delete_application(app_id)
    return redirect(url_for("tracker.index"))


def _get_next_overdue_followup(exclude_id=None):
    """Return the first application with an overdue follow-up date, or None."""
    today_str = str(date.today())
    rows = get_all_applications()
    for row in rows:
        r = dict(row)
        if r["id"] == exclude_id:
            continue
        fu = r.get("follow_up_date")
        status = r.get("status", "")
        if fu and fu <= today_str and status in ("sent", "replied", "negotiating"):
            return r
    return None


@tracker_bp.route("/application/<int:app_id>", methods=["GET", "POST"])
def application_detail(app_id):
    """Show the detail page for a single application (GET), or log a
    new communication entry and redirect back to the detail page (POST).
    """
    if request.method == "POST":
        comm_type = request.form.get("type", "Other").strip()
        add_communication({
            "application_id":  app_id,
            "type":            comm_type,
            "subject":         request.form.get("subject", "").strip() or None,
            "body":            request.form.get("body", "").strip() or None,
            "job_fit_feedback": request.form.get("job_fit_feedback", "").strip() or None,
        })
        # Auto-set status to "lost" when a rejection is recorded
        if comm_type == "Rejection":
            update_application_status(app_id, "lost")
        # Update follow-up date if provided
        next_fu = request.form.get("next_followup_date", "").strip()
        if next_fu:
            from tracker.database import _get_connection
            conn = _get_connection()
            conn.execute("UPDATE applications SET follow_up_date = ? WHERE id = ?", (next_fu, app_id))
            conn.commit()
            conn.close()

        # Answer-all-followups flow: redirect to next overdue app
        if request.args.get("next_followup") == "true":
            next_app = _get_next_overdue_followup(exclude_id=app_id)
            if next_app:
                return redirect(url_for(
                    "tracker.application_detail",
                    app_id=next_app["id"],
                    next_followup="true",
                ))
            flash("All follow-ups complete!", "success")
        return redirect(url_for("tracker.index"))

    application = get_application(app_id)
    if application is None:
        return "Application not found.", 404

    communications = [dict(c) for c in get_communications(app_id)]

    return render_template(
        "detail.html",
        app            = dict(application),
        communications = communications,
        comm_types     = _COMM_TYPES,
        current_page   = "tracker",
    )


@tracker_bp.route("/rated-jobs")
def rated_jobs():
    """Show the Rated Jobs review page.

    Loads jobs from data/jobs_*.json files. Supports date selection via
    ?date= query param. Tracks reviewed dates in data/reviewed_dates.json.
    """
    import re as _re_rj

    pattern = os.path.join("data", "jobs_*.json")
    files   = sorted(glob.glob(pattern))

    # Build list of available dates with job counts
    available_dates = []
    for fp in files:
        m = _re_rj.search(r"jobs_(\d{4}-\d{2}-\d{2})\.json$", fp)
        if not m:
            continue
        d_str = m.group(1)
        try:
            with open(fp, encoding="utf-8") as fh:
                count = len(json.load(fh))
        except (OSError, json.JSONDecodeError):
            count = 0
        available_dates.append({"date": d_str, "count": count, "path": fp})

    # Select date from query param or default to latest
    selected_date = request.args.get("date", "").strip()
    selected_file = None
    if selected_date:
        selected_file = next(
            (d["path"] for d in available_dates if d["date"] == selected_date),
            None,
        )
    if not selected_file and available_dates:
        selected_file = available_dates[-1]["path"]
        selected_date = available_dates[-1]["date"]

    jobs      = []
    file_date = selected_date or None
    if selected_file:
        try:
            with open(selected_file, encoding="utf-8") as fh:
                jobs = json.load(fh)
        except (OSError, json.JSONDecodeError):
            jobs = []

    # Review tracking
    reviewed_path = os.path.join("data", "reviewed_dates.json")
    try:
        with open(reviewed_path, encoding="utf-8") as fh:
            reviewed_dates = json.load(fh)
    except (OSError, json.JSONDecodeError):
        reviewed_dates = {}

    last_reviewed   = reviewed_dates.get("last_reviewed")
    new_since_review = 0
    if last_reviewed and file_date:
        for d_info in available_dates:
            if d_info["date"] > last_reviewed:
                new_since_review += d_info["count"]

    # Summary stats
    total        = len(jobs)
    matches      = sum(1 for j in jobs if (j.get("score") or 0) >= 5)
    skipped      = sum(1 for j in jobs if j.get("verdict") == "skip")
    parse_errors = sum(1 for j in jobs if j.get("score") is None)

    # Collect unique sources for filter dropdown
    sources = sorted({j.get("source") or "Unknown" for j in jobs if j.get("source")})

    # Pre-load any saved feedback so buttons can be pre-highlighted
    feedback_map = get_all_job_feedback()

    return render_template(
        "rated_jobs.html",
        jobs              = jobs,
        file_date         = file_date,
        total             = total,
        matches           = matches,
        skipped           = skipped,
        parse_errors      = parse_errors,
        sources           = sources,
        feedback_map      = feedback_map,
        available_dates   = available_dates,
        selected_date     = selected_date,
        new_since_review  = new_since_review,
        last_reviewed     = last_reviewed,
        current_page      = "rated_jobs",
    )


@tracker_bp.route("/rated-jobs/mark-reviewed", methods=["POST"])
def mark_reviewed():
    """Save the current date as 'last reviewed' for Rated Jobs tracking."""
    reviewed_path = os.path.join("data", "reviewed_dates.json")
    try:
        with open(reviewed_path, encoding="utf-8") as fh:
            reviewed_dates = json.load(fh)
    except (OSError, json.JSONDecodeError):
        reviewed_dates = {}
    reviewed_dates["last_reviewed"] = str(date.today())
    os.makedirs("data", exist_ok=True)
    with open(reviewed_path, "w", encoding="utf-8") as fh:
        json.dump(reviewed_dates, fh, indent=2)
    return redirect(request.referrer or url_for("tracker.rated_jobs"))


@tracker_bp.route("/move_to_tracker", methods=["POST"])
def move_to_tracker():
    """Change a job's verdict from skip to apply in the jobs JSON file.

    Finds the job by URL in the specified date's jobs file (or latest),
    updates its verdict to 'apply', and redirects back to rated-jobs
    with a success flash message.
    """
    job_url       = request.form.get("job_url", "").strip()
    selected_date = request.form.get("date", "").strip()

    if not job_url:
        flash("No job URL provided.", "error")
        return redirect(url_for("tracker.rated_jobs"))

    # Find the right file
    files = sorted(glob.glob(os.path.join("data", "jobs_*.json")))
    target = None
    if selected_date:
        target = next(
            (f for f in files if selected_date in os.path.basename(f)),
            None,
        )
    if not target and files:
        target = files[-1]

    if not target:
        flash("No jobs file found.", "error")
        return redirect(url_for("tracker.rated_jobs"))

    try:
        with open(target, "r", encoding="utf-8") as fh:
            jobs = json.load(fh)
    except (OSError, json.JSONDecodeError):
        flash("Could not read jobs file.", "error")
        return redirect(url_for("tracker.rated_jobs"))

    found = False
    for job in jobs:
        if job.get("link") == job_url:
            job["verdict"] = "apply"
            found = True
            break

    if not found:
        flash("Job not found in file.", "error")
        return redirect(url_for("tracker.rated_jobs", date=selected_date))

    with open(target, "w", encoding="utf-8") as fh:
        json.dump(jobs, fh, ensure_ascii=False, indent=2)

    flash("Job moved to Available Jobs — it now appears on the main tracker.", "success")
    redirect_url = url_for("tracker.rated_jobs")
    if selected_date:
        redirect_url = url_for("tracker.rated_jobs", date=selected_date)
    return redirect(redirect_url)


@tracker_bp.route("/create_resume", methods=["POST"])
def create_resume():
    """Generate a tailored HTML resume for a specific job posting.

    Accepts form fields: job_title, job_description, company_name (optional),
    app_id (optional), job_url (optional fallback for description),
    back_url (optional, for the back button in the resume view).
    Calls resume_builder.build_tailored_resume(), saves the file, runs
    skill fabrication detection, and renders the preview page.
    """
    from job_hunter.resume_builder import build_tailored_resume
    from tracker.helpers import _check_skill_fabrication

    job_title       = request.form.get("job_title",       "").strip()
    job_description = request.form.get("job_description", "").strip()
    company_name    = request.form.get("company_name",    "").strip()
    app_id          = request.form.get("app_id",          "").strip()
    back_url        = request.form.get("back_url",        url_for("tracker.index"))
    job_url         = request.form.get("job_url",         "").strip()

    # Fallback 1: try to fetch description from job URL if missing
    if not job_description and job_url:
        job_description = _fetch_job_description_for_resume(job_url)

    # Fallback 2: look up job in the available jobs cache by URL
    # This handles scraped jobs (LinkedIn, Indeed, etc.) where description
    # is not stored in the form but IS available in the jobs JSON files.
    if not job_description and job_url:
        cached_jobs = _get_available_jobs()
        cached = next((j for j in cached_jobs if j.get("link") == job_url), None)
        if cached:
            parts = []
            if cached.get("full_desc"):
                parts.append(cached["full_desc"])
            elif cached.get("desc"):
                parts.append(cached["desc"])
            if cached.get("task_summary"):
                parts.append(f"Summary: {cached['task_summary']}")
            if cached.get("skills_needed"):
                parts.append(f"Skills required: {cached['skills_needed']}")
            if cached.get("reason"):
                parts.append(f"Role context: {cached['reason']}")
            if parts:
                job_description = "\n\n".join(parts)
            if not company_name and cached.get("company"):
                company_name = cached["company"]
            if not job_title and cached.get("title"):
                job_title = cached["title"]

    if not job_title or not job_description:
        return (
            "Job title and description are required. "
            "Paste the job description in the Notes field of the application, "
            "or ensure the job was scraped with a stored description.",
            400,
        )

    try:
        html, filename = build_tailored_resume(job_title, job_description, company_name)
    except RuntimeError as exc:
        return f"Resume generation failed: {exc}", 500

    warnings = _check_skill_fabrication(html)

    return render_template(
        "resume.html",
        job_title    = job_title,
        company_name = company_name,
        filename     = filename,
        warnings     = warnings,
        app_id       = app_id,
        back_url     = back_url,
        current_page = "tracker",
    )


@tracker_bp.route("/resume_view/<filename>")
def resume_view(filename):
    """Serve a generated resume HTML file for in-browser viewing.

    filename is validated to prevent path traversal — only filenames matching
    the expected pattern (alphanumeric, underscores, hyphens, .html) are served.
    """
    import re as _re2
    from flask import send_from_directory
    if not _re2.match(r'^[\w\-]+\.html$', filename):
        return "Invalid filename.", 400
    resume_dir = os.path.join(os.getcwd(), "data", "resumes")
    return send_from_directory(resume_dir, filename)


@tracker_bp.route("/resume_download/<filename>")
def resume_download(filename):
    """Download a generated resume HTML file.

    Sends with Content-Disposition: attachment so the browser saves it.
    """
    import re as _re2
    from flask import send_from_directory
    if not _re2.match(r'^[\w\-]+\.html$', filename):
        return "Invalid filename.", 400
    resume_dir = os.path.join(os.getcwd(), "data", "resumes")
    return send_from_directory(resume_dir, filename, as_attachment=True)


@tracker_bp.route("/resumes")
def resumes_index():
    """List all generated resumes from data/resumes/ folder."""
    import re as _re3

    resumes_dir = os.path.join("data", "resumes")
    resumes = []

    if os.path.exists(resumes_dir):
        for filename in sorted(os.listdir(resumes_dir), reverse=True):
            if not filename.endswith(".html"):
                continue
            filepath = os.path.join(resumes_dir, filename)

            match = _re3.match(r'resume_(\d{4}-\d{2}-\d{2})_(.+)\.html$', filename)
            if match:
                created_date = match.group(1)
                job_title    = match.group(2).replace("_", " ")
            else:
                created_date = ""
                job_title    = filename

            size_kb = round(os.path.getsize(filepath) / 1024, 1)
            resumes.append({
                "filename":  filename,
                "date":      created_date,
                "job_title": job_title,
                "size_kb":   size_kb,
            })

    return render_template("resumes.html", resumes=resumes, current_page="resumes")


@tracker_bp.route("/resume/delete/<filename>", methods=["POST"])
def delete_resume(filename):
    """Delete a resume HTML file and redirect to the resumes index."""
    import re as _re3

    if not _re3.match(r'^[\w\-]+\.html$', filename):
        return "Invalid filename.", 400

    filepath = os.path.join("data", "resumes", filename)
    if os.path.exists(filepath):
        os.remove(filepath)

    return redirect(url_for("tracker.resumes_index"))


@tracker_bp.route("/resume_save_edit/<filename>", methods=["POST"])
def resume_save_edit(filename):
    """Save user edits to an existing resume HTML file.

    Overwrites the file with the submitted HTML content and redirects
    back to the resume view so the iframe refreshes with the new content.
    """
    import re as _re2
    if not _re2.match(r'^[\w\-]+\.html$', filename):
        return "Invalid filename.", 400

    resume_dir = os.path.join(os.getcwd(), "data", "resumes")
    filepath   = os.path.join(resume_dir, filename)
    if not os.path.exists(filepath):
        return "Resume file not found.", 404

    html_content = request.form.get("resume_html", "")
    with open(filepath, "w", encoding="utf-8") as fh:
        fh.write(html_content)

    back_url = request.form.get("back_url", url_for("tracker.index"))
    from tracker.helpers import _check_skill_fabrication
    warnings = _check_skill_fabrication(html_content)

    return render_template(
        "resume.html",
        job_title    = "Edited Resume",
        company_name = "",
        filename     = filename,
        warnings     = warnings,
        app_id       = request.form.get("app_id", ""),
        back_url     = back_url,
        current_page = "tracker",
    )
