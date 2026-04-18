# ============================================================
# JobScoutAI — Control Panel blueprint routes
# ============================================================

import glob
import json
import os
import sys

import anthropic
from flask import Blueprint, Response, jsonify, render_template, request, stream_with_context

from job_hunter.proposer import (
    _build_prompt,
    _load_latest_jobs,
    _load_past_proposals,
    _load_rules,
    _save_draft,
)
from tracker.helpers import _stream_command

control_bp = Blueprint("control", __name__)


@control_bp.route("/control")
def control_page():
    """Render the Control Panel page with scraper, cache, and proposer tools."""
    from job_hunter.scraper import _load_all_profiles
    profiles = _load_all_profiles()
    return render_template("control.html", current_page="control", profiles=profiles)


@control_bp.route("/control/scraper/run")
def control_scraper_run():
    """SSE endpoint: run the scraper pipeline as a subprocess and stream output.

    Optional query param: reprocess=N (int) — re-fetches URLs from the last N days.
    """
    cmd = [sys.executable, "-m", "job_hunter.scraper"]
    reprocess = request.args.get("reprocess", "").strip()
    if reprocess:
        try:
            days = int(reprocess)
            if days > 0:
                cmd += ["--reprocess", str(days)]
        except ValueError:
            pass
    profile = request.args.get("profile", "").strip()
    if profile:
        # Deduplicate profile keys to prevent running a profile twice
        seen_keys = set()
        unique_keys = []
        for k in profile.split(","):
            k = k.strip()
            if k and k not in seen_keys:
                seen_keys.add(k)
                unique_keys.append(k)
        if unique_keys:
            cmd += ["--profile", ",".join(unique_keys)]
    return _stream_command(cmd)


@control_bp.route("/control/cache/clear", methods=["POST"])
def control_cache_clear():
    """Clear seen_jobs.json and delete all jobs_*.json result files.

    Does NOT touch seen_urls.json or tracker.db.
    Returns JSON with status, message, and files_deleted count.
    """
    seen_jobs_path = os.path.join("data", "seen_jobs.json")
    try:
        with open(seen_jobs_path, "w", encoding="utf-8") as fh:
            json.dump([], fh)
    except OSError:
        pass   # file may not exist yet — that's fine

    pattern = os.path.join("data", "jobs_*.json")
    deleted = glob.glob(pattern)
    for fp in deleted:
        try:
            os.remove(fp)
        except OSError:
            pass

    return jsonify({
        "status":        "ok",
        "message":       f"Cleared seen_jobs.json and deleted {len(deleted)} result file(s).",
        "files_deleted": len(deleted),
    })


@control_bp.route("/control/proposer/jobs")
def control_proposer_jobs():
    """Return the list of available (untracked) jobs from the latest scraped results.

    Uses _load_latest_jobs() which cross-references tracker.db to exclude jobs
    already tracked with any status other than 'draft'.
    Returns JSON: {jobs: [...], error: null} or {jobs: [], error: "message"}.
    """
    try:
        jobs = _load_latest_jobs()
    except FileNotFoundError as exc:
        return jsonify({"jobs": [], "error": str(exc)})
    job_list = [
        {
            "title":  j.get("title", ""),
            "source": j.get("source", ""),
            "budget": j.get("budget"),
            "score":  j.get("score"),
            "link":   j.get("link", ""),
            "tier":   j.get("tier", ""),
        }
        for j in jobs
    ]
    return jsonify({"jobs": job_list, "error": None})


@control_bp.route("/control/proposer/draft")
def control_proposer_draft():
    """SSE endpoint: draft a proposal for the job identified by job_url.

    Streams progress messages to the browser, saves the draft to tracker.db,
    and fires a custom 'draft_saved' SSE event with the new application id.
    Query param: job_url (str) — must match a job in the latest jobs file.
    """
    job_url = request.args.get("job_url", "").strip()

    def generate():
        yield "data: Loading past proposals...\n\n"
        past_proposals = _load_past_proposals()
        yield f"data: Found {len(past_proposals)} past proposal(s) as style reference.\n\n"

        yield "data: Loading writing rules...\n\n"
        try:
            rules = _load_rules()
        except FileNotFoundError as exc:
            yield f"data: ERROR: {exc}\n\n"
            yield "event: done\ndata: done\n\n"
            return

        yield "data: Finding job in latest results...\n\n"
        try:
            jobs = _load_latest_jobs()
        except FileNotFoundError as exc:
            yield f"data: ERROR: {exc}\n\n"
            yield "event: done\ndata: done\n\n"
            return

        selected_job = next((j for j in jobs if j.get("link") == job_url), None)
        if selected_job is None:
            yield f"data: ERROR: Job not found for URL: {job_url}\n\n"
            yield "event: done\ndata: done\n\n"
            return

        yield f"data: Job selected: {selected_job['title']}\n\n"
        yield f"data: Calling Claude API (claude-sonnet-4-6)...\n\n"

        try:
            client    = anthropic.Anthropic()
            prompt    = _build_prompt(selected_job, past_proposals, rules)
            response  = client.messages.create(
                model      = "claude-sonnet-4-6",
                max_tokens = 1000,
                messages   = [{"role": "user", "content": prompt}],
            )
            draft_text = response.content[0].text.strip()
        except anthropic.APIError as exc:
            yield f"data: ERROR: Claude API error: {exc}\n\n"
            yield "event: done\ndata: done\n\n"
            return

        yield "data: Saving draft to tracker...\n\n"
        new_id = _save_draft(selected_job, draft_text)
        yield f"data: Draft saved (id={new_id})\n\n"
        yield f"data: Review at: http://localhost:5001/edit/{new_id}\n\n"
        yield f"event: draft_saved\ndata: {new_id}\n\n"
        yield "event: done\ndata: done\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
