# ============================================================
# JobScoutAI — Background scraper thread manager
#
# Manages a single background scraper execution so the Flask
# UI stays responsive during long runs (40-50 minutes).
#
# Usage:
#   from job_hunter.background import start_scraper, get_state, is_running
#   start_scraper(profiles=["vba_freelance"], reprocess_days=0)
# ============================================================

import threading
from datetime import datetime

# ── Shared state (read by the UI to show status) ────────────
_state = {
    "running":          False,
    "started_at":       None,
    "finished_at":      None,
    "status":           "idle",   # idle | running | completed | cancelled | error
    "summary":          None,     # dict with run results (set after completion)
    "error":            None,     # error message if crashed
    "log_lines":        [],       # captured print output for SSE streaming
    "abort_requested":  False,
}
_lock = threading.Lock()


def get_state():
    """Return a shallow copy of the current scraper state."""
    with _lock:
        state = dict(_state)
        state["log_lines"] = list(_state["log_lines"])
        return state


def is_running():
    """Return True if a scraper run is currently in progress."""
    with _lock:
        return _state["running"]


def request_abort():
    """Set the abort flag. The scraper will stop after the current operation.

    Returns True if the request was accepted (scraper was running),
    False if the scraper is not currently running.
    """
    with _lock:
        if _state["running"]:
            _state["abort_requested"] = True
            _state["log_lines"].append({
                "time": datetime.now().isoformat(),
                "msg":  "\u26a0 Stop requested \u2014 finishing current operation...",
            })
            return True
        return False


def is_abort_requested():
    """Check if abort has been requested. Called by the scraper loop."""
    with _lock:
        return _state["abort_requested"]


def _capture_print(msg):
    """Append a log line to the shared state for SSE delivery."""
    with _lock:
        _state["log_lines"].append({
            "time": datetime.now().isoformat(),
            "msg":  str(msg),
        })


def start_scraper(profiles=None, reprocess_days=0):
    """Launch the scraper in a background daemon thread.

    Returns True if started, False if already running.
    profiles      : list of profile key strings, or None for all profiles
    reprocess_days: re-fetch URLs processed within the last N days
    """
    with _lock:
        if _state["running"]:
            return False
        _state["running"]         = True
        _state["started_at"]      = datetime.now().isoformat()
        _state["finished_at"]     = None
        _state["status"]          = "running"
        _state["summary"]         = None
        _state["error"]           = None
        _state["log_lines"]       = []
        _state["abort_requested"] = False

    thread = threading.Thread(
        target=_run_scraper,
        args=(profiles, reprocess_days),
        daemon=True,
    )
    thread.start()
    return True


def _run_scraper(profiles, reprocess_days):
    """Execute the scraper pipeline in the background thread.

    Monkey-patches builtins.print so all scraper output (including output
    from sub-modules like filter.py and notifier.py) is captured into
    _state["log_lines"] for SSE delivery.  Terminal output is preserved.
    """
    import builtins

    original_print = builtins.print

    def patched_print(*args, **kwargs):
        msg = " ".join(str(a) for a in args)
        _capture_print(msg)
        original_print(*args, **kwargs)

    builtins.print = patched_print
    try:
        from job_hunter.scraper import run_scraper
        run_scraper(reprocess_days=reprocess_days, profile_keys=profiles)
        with _lock:
            if _state["abort_requested"]:
                _state["status"] = "cancelled"
            else:
                _state["status"]  = "completed"
            _state["summary"] = {"completed": True}
    except Exception as exc:
        with _lock:
            _state["status"] = "error"
            _state["error"]  = str(exc)
    finally:
        builtins.print = original_print
        with _lock:
            _state["running"]     = False
            _state["finished_at"] = datetime.now().isoformat()
