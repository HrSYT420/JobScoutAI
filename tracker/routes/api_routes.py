# ============================================================
# JobScoutAI — API blueprint routes
# Handles JSON endpoints: chart drilldown, scheduler status.
# ============================================================

import json
import os
import re as _re
import sqlite3 as _sqlite3
import time

from flask import Blueprint, Response, jsonify, request, stream_with_context

from tracker.constants import _LAST_SCHEDULED_RUN_PATH
from tracker.database import add_job_feedback, remove_job_feedback
from tracker.helpers import _load_scheduler_config

api_bp = Blueprint("api", __name__)


def _open_db():
    """Open the tracker SQLite database and return the connection."""
    conn = _sqlite3.connect(os.path.join("data", "tracker.db"))
    conn.row_factory = _sqlite3.Row
    return conn


@api_bp.route("/api/scheduler-status")
def scheduler_status_api():
    """Return scheduler enabled state, next run time, and last run time as JSON."""
    from tracker.scheduler import scheduler

    cfg = _load_scheduler_config()

    job = None
    try:
        job = scheduler.get_job("scheduled_scrape")
    except Exception:
        pass

    next_run = None
    if job and getattr(job, "next_run_time", None):
        next_run = job.next_run_time.strftime("%Y-%m-%d %H:%M")

    last_run = None
    try:
        with open(_LAST_SCHEDULED_RUN_PATH, "r", encoding="utf-8") as fh:
            last_run = fh.read().strip()
    except FileNotFoundError:
        pass

    return jsonify({
        "enabled":  cfg["enabled"],
        "next_run": next_run,
        "last_run": last_run,
    })


@api_bp.route("/api/chart-drilldown")
def chart_drilldown():
    """Return drilldown row data for a clicked chart element.

    Query params:
      chart : one of "proposals", "bids", "skip_tags", "scraper_daily"
      value : the label that was clicked (date string, bucket label, or tag name)

    Returns JSON: { title, columns: [{key, label}, ...], rows: [...] }
    """
    chart = request.args.get("chart", "")
    value = request.args.get("value", "")

    if chart == "proposals":
        conn = _open_db()
        rows = conn.execute(
            "SELECT id, job_title, job_url, platform, bid_amount, status "
            "FROM applications WHERE date_sent = ? AND status != 'draft' "
            "ORDER BY id DESC",
            (value,),
        ).fetchall()
        conn.close()
        return jsonify({
            "title":   f"Proposals sent on {value}",
            "columns": [
                {"key": "job_title",  "label": "Job"},
                {"key": "platform",   "label": "Platform"},
                {"key": "bid_amount", "label": "Bid ($)"},
                {"key": "status",     "label": "Status"},
            ],
            "rows": [dict(r) for r in rows],
        })

    if chart == "bids":
        # Bucket labels use U+2013 en-dash, e.g. "$200\u2013500" or "$1000+"
        label = value.lstrip("$")
        parts = _re.split(r"[\u2013\-]", label, maxsplit=1)
        try:
            lo = float(parts[0].replace(",", "").rstrip("+"))
        except (ValueError, IndexError):
            return jsonify({"title": value, "columns": [], "rows": []})
        hi_raw = parts[1].strip("+") if len(parts) > 1 else ""
        try:
            hi = float("inf") if hi_raw == "" else float(hi_raw.replace(",", ""))
        except ValueError:
            hi = float("inf")

        conn = _open_db()
        if hi == float("inf"):
            rows = conn.execute(
                "SELECT id, job_title, job_url, platform, bid_amount, status "
                "FROM applications WHERE bid_amount >= ? AND status != 'draft' "
                "ORDER BY bid_amount DESC",
                (lo,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, job_title, job_url, platform, bid_amount, status "
                "FROM applications WHERE bid_amount >= ? AND bid_amount < ? "
                "AND status != 'draft' ORDER BY bid_amount DESC",
                (lo, hi),
            ).fetchall()
        conn.close()
        return jsonify({
            "title":   f"Proposals in bucket {value}",
            "columns": [
                {"key": "job_title",  "label": "Job"},
                {"key": "platform",   "label": "Platform"},
                {"key": "bid_amount", "label": "Bid ($)"},
                {"key": "status",     "label": "Status"},
            ],
            "rows": [dict(r) for r in rows],
        })

    if chart == "skip_tags":
        conn = _open_db()
        rows = conn.execute(
            "SELECT job_title, platform, budget, job_url, skipped_at, notes "
            "FROM skipped_jobs "
            "WHERE (reasons LIKE ? OR custom_tags LIKE ?) AND archived = 0 "
            "ORDER BY skipped_at DESC",
            (f"%{value}%", f"%{value}%"),
        ).fetchall()
        conn.close()
        return jsonify({
            "title":   f'Skipped jobs tagged \u201c{value}\u201d',
            "columns": [
                {"key": "job_title",  "label": "Job"},
                {"key": "platform",   "label": "Platform"},
                {"key": "budget",     "label": "Budget ($)"},
                {"key": "skipped_at", "label": "Skipped"},
                {"key": "notes",      "label": "Notes"},
            ],
            "rows": [dict(r) for r in rows],
        })

    if chart == "scraper_daily":
        path = os.path.join("data", f"jobs_{value}.json")
        try:
            with open(path, encoding="utf-8") as fh:
                jobs = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            jobs = []
        rows = [
            {
                "title":       j.get("title", ""),
                "link":        j.get("link", ""),
                "budget_text": j.get("budget_text", "") or j.get("budget", ""),
                "score":       j.get("score", ""),
                "tier":        j.get("tier", ""),
            }
            for j in jobs
        ]
        return jsonify({
            "title":   f"Jobs scraped on {value}",
            "columns": [
                {"key": "title",       "label": "Job"},
                {"key": "link",        "label": "Link"},
                {"key": "budget_text", "label": "Budget"},
                {"key": "score",       "label": "Score"},
                {"key": "tier",        "label": "Tier"},
            ],
            "rows": rows,
        })

    return jsonify({"error": "unknown chart"}), 400


@api_bp.route("/api/run-history")
def run_history():
    """Return the last 20 scraper run entries from the database as JSON.

    On first call, imports any legacy scraper_log.json entries into SQLite.
    Falls back to reading scraper_log.json directly if the database is unavailable.
    Returns {runs: []} if no data exists.
    """
    # Try SQLite first
    try:
        from tracker.database import get_scraper_runs, import_scraper_log_json

        # One-time migration: import legacy JSON entries into SQLite
        log_path = os.path.join("data", "scraper_log.json")
        if os.path.exists(log_path):
            imported = import_scraper_log_json(log_path)
            if imported > 0:
                print(f"  Imported {imported} legacy scraper_log.json entries into database")

        rows = get_scraper_runs(limit=20)
        result = []
        for row in rows:
            row_dict = dict(row)
            duration = row_dict.get("duration_seconds") or 0
            if duration:
                mins = int(duration // 60)
                secs = int(duration % 60)
                duration_str = f"{mins}m {secs}s" if mins else f"{secs}s"
            else:
                duration_str = "—"

            errors = []
            if row_dict.get("error_details"):
                try:
                    errors = json.loads(row_dict["error_details"])
                except (json.JSONDecodeError, TypeError):
                    pass

            result.append({
                "timestamp":    f"{row_dict.get('run_date', '')} {row_dict.get('run_time', '')}",
                "duration":     duration_str,
                "sources":      row_dict.get("sources") or "—",
                "found":        row_dict.get("total_found", 0),
                "filtered":     row_dict.get("total_filtered", 0),
                "matches":      row_dict.get("total_matches", 0),
                "parse_errors": row_dict.get("total_errors", 0),
                "errors":       errors,
            })
        return jsonify({"runs": result})

    except Exception:
        pass

    # Fallback: read from JSON file
    log_path = os.path.join("data", "scraper_log.json")
    try:
        with open(log_path, "r", encoding="utf-8") as fh:
            entries = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return jsonify({"runs": []})

    runs   = list(reversed(entries))[:20]
    result = []

    for run in runs:
        sources = run.get("sources", [])
        sources_str = ", ".join(
            s["name"] for s in sources if isinstance(s, dict) and s.get("name")
        )

        total_found   = sum(s.get("raw", 0) for s in sources if isinstance(s, dict))
        total_filtered = sum(s.get("filtered", 0) for s in sources if isinstance(s, dict))
        total_matches  = sum(
            s.get("standard", 0) + s.get("quick_wins", 0)
            for s in sources if isinstance(s, dict)
        )
        total_errors   = sum(s.get("parse_errors", 0) for s in sources if isinstance(s, dict))

        email = run.get("email") or {}
        total_found    += email.get("extracted", 0)
        total_filtered += email.get("filtered", 0)
        total_matches  += email.get("standard", 0) + email.get("quick_wins", 0)

        duration = run.get("duration_seconds", 0)
        if duration:
            mins = int(duration // 60)
            secs = int(duration % 60)
            duration_str = f"{mins}m {secs}s" if mins else f"{secs}s"
        else:
            duration_str = "—"

        result.append({
            "timestamp":    run.get("timestamp", "")[:16].replace("T", " "),
            "duration":     duration_str,
            "sources":      sources_str or "—",
            "found":        total_found,
            "filtered":     total_filtered,
            "matches":      total_matches,
            "parse_errors": total_errors,
            "errors":       run.get("errors", []),
        })

    return jsonify({"runs": result})


@api_bp.route("/api/test-scraper-key")
def test_scraper_key():
    """Test the configured ScraperAPI key and return credits/validity as JSON.

    Makes a lightweight request to the ScraperAPI account endpoint.
    Returns JSON: {valid: bool, credits_remaining: int|null, error: str|null}.
    """
    import requests as _req
    from job_hunter.google_jobs_scraper import _get_scraper_api_key

    key = _get_scraper_api_key()
    if not key:
        return jsonify({"valid": False, "credits_remaining": None, "error": "No API key configured"})

    try:
        resp = _req.get(
            "https://api.scraperapi.com/account",
            params={"api_key": key},
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json()
            return jsonify({
                "valid":             True,
                "credits_remaining": data.get("requestCount"),
                "credits_limit":     data.get("requestLimit"),
                "error":             None,
            })
        elif resp.status_code == 403:
            return jsonify({"valid": False, "credits_remaining": None, "error": "Invalid key"})
        else:
            return jsonify({"valid": False, "credits_remaining": None,
                            "error": f"HTTP {resp.status_code}"})
    except Exception as exc:
        return jsonify({"valid": False, "credits_remaining": None, "error": str(exc)})


@api_bp.route("/api/scraper-key-status")
def scraper_key_status():
    """Return whether a ScraperAPI key is currently configured (no validation).

    Used by the Settings UI to show/hide the 'configured' indicator instantly
    without making a network request.  Returns JSON: {configured: bool, masked: str}.
    """
    from job_hunter.google_jobs_scraper import _get_scraper_api_key

    key = _get_scraper_api_key()
    masked = (key[:4] + "..." + key[-4:]) if len(key) >= 8 else ("*" * len(key) if key else "")
    return jsonify({"configured": bool(key), "masked": masked})


@api_bp.route("/api/scraper/start", methods=["POST"])
def scraper_start():
    """Kick off a background scraper run and return immediately.

    Optional query params:
      profile   : comma-separated profile keys (e.g. "vba_freelance,coding")
      reprocess : int — re-fetch URLs from the last N days
    Returns JSON: {ok: true, status: "started"} or 409 if already running.
    """
    from job_hunter.background import start_scraper, is_running

    if is_running():
        return jsonify({"ok": False, "error": "Scraper is already running"}), 409

    reprocess_days = 0
    reprocess_param = request.args.get("reprocess", "").strip()
    if reprocess_param:
        try:
            reprocess_days = max(0, int(reprocess_param))
        except ValueError:
            pass

    profiles = None
    profile_param = request.args.get("profile", "").strip()
    if profile_param:
        seen = set()
        unique = []
        for k in profile_param.split(","):
            k = k.strip()
            if k and k not in seen:
                seen.add(k)
                unique.append(k)
        if unique:
            profiles = unique

    start_scraper(profiles=profiles, reprocess_days=reprocess_days)
    return jsonify({"ok": True, "status": "started"})


@api_bp.route("/api/scraper/stop", methods=["POST"])
def scraper_stop():
    """Request the background scraper to stop after the current operation.

    Sets the abort flag — the scraper finishes its current keyword search
    then exits cleanly, saving whatever results were collected.
    Returns 409 if the scraper is not running.
    """
    from job_hunter.background import request_abort
    if request_abort():
        return jsonify({"ok": True, "status": "stop_requested"})
    return jsonify({"ok": False, "error": "Scraper is not running"}), 409


@api_bp.route("/api/scraper/status")
def scraper_status():
    """Return the current background scraper state as JSON."""
    from job_hunter.background import get_state
    return jsonify(get_state())


@api_bp.route("/api/scraper/log")
def scraper_log():
    """SSE endpoint — stream new log lines from the background scraper run.

    Sends JSON-encoded objects: {"time": "...", "msg": "..."}.
    Sends {"msg": "__DONE__"} when the run finishes and closes the stream.
    """
    from job_hunter.background import get_state

    def generate():
        last_index = 0
        while True:
            state = get_state()
            lines = state["log_lines"]
            if len(lines) > last_index:
                for line in lines[last_index:]:
                    yield f"data: {json.dumps(line)}\n\n"
                last_index = len(lines)
            if not state["running"] and last_index >= len(lines):
                yield f"data: {json.dumps({'msg': '__DONE__', 'status': state['status']})}\n\n"
                break
            time.sleep(0.1)  # 100ms poll — fewer lines accumulate per cycle

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":    "no-cache",
            "X-Accel-Buffering": "no",
            "Connection":       "keep-alive",
        },
    )


@api_bp.route("/api/ollama/status")
def ollama_status():
    """Check whether Ollama is running locally and list available models.

    Returns JSON: {available: bool, models: [...], url: str}.
    Never raises — returns available=false on any error.
    """
    from job_hunter.ai_client import check_ollama_status
    return jsonify(check_ollama_status())


@api_bp.route("/api/job-feedback", methods=["POST"])
def job_feedback():
    """Save or toggle thumbs up/down feedback for a rated job.

    Accepts JSON body: {job_url, job_title, ai_score, feedback}.
    feedback must be "up" or "down". Sending the same feedback again
    (toggle off) deletes the existing row and returns {feedback: null}.
    Returns {feedback: "up"|"down"|null}.
    """
    body = request.get_json(silent=True) or {}
    job_url  = (body.get("job_url") or "").strip()
    feedback = (body.get("feedback") or "").strip()

    if feedback not in ("up", "down"):
        return jsonify({"error": "feedback must be 'up' or 'down'"}), 400

    # Check existing feedback for this URL
    conn = _sqlite3.connect(os.path.join("data", "tracker.db"))
    conn.row_factory = _sqlite3.Row
    existing = conn.execute(
        "SELECT feedback FROM job_feedback WHERE job_url = ?", (job_url,)
    ).fetchone()
    conn.close()

    if existing and existing["feedback"] == feedback:
        # Same button clicked again — toggle off
        remove_job_feedback(job_url)
        return jsonify({"feedback": None})

    add_job_feedback({
        "job_url":   job_url,
        "job_title": (body.get("job_title") or "").strip(),
        "ai_score":  body.get("ai_score"),
        "feedback":  feedback,
    })
    return jsonify({"feedback": feedback})
