"""Cache-clearing utility for the JobScoutAI job hunter."""
# ============================================================
# JobScoutAI — Cache Cleaner
#
# Resets the job hunting cache so the next scraper run
# treats all jobs as new:
#   - Overwrites data/seen_jobs.json with an empty list
#   - Deletes all data/jobs_YYYY-MM-DD.json result files
#
# Note: data/seen_urls.json is NOT cleared by this script.
# seen_urls.json is the date-aware URL dedup store — clearing
# it would cause all recently seen URLs to be re-fetched.
# To reprocess recent URLs without clearing everything use:
#   python -m job_hunter.scraper --reprocess N
#
# Entry point:  python -m scripts.clear_cache
# Dependencies: none (standard library only)
# ============================================================

import glob
import json
import os

_SEEN_JOBS_PATH = "data/seen_jobs.json"
_JOBS_PATTERN   = "data/jobs_*.json"


def _confirm():
    """Prompt the user to confirm before proceeding.

    Returns True if the user enters 'y', False otherwise.
    """
    prompt = "This will clear cached job results and seen_jobs history. Continue? (y/n): "
    answer = input(prompt).strip().lower()
    return answer == "y"


def run_clear_cache():
    """Clear seen_jobs.json and all dated jobs result files.

    Writes an empty list to seen_jobs.json and deletes every
    file matching data/jobs_*.json. Prints a confirmation line
    for each action taken.

    data/seen_urls.json is intentionally preserved — it is the
    date-aware URL dedup store. Use --reprocess instead:
      python -m job_hunter.scraper --reprocess N
    """
    if not _confirm():
        print("Cancelled.")
        return

    # ── Reset seen_jobs.json ─────────────────────────────────
    os.makedirs("data", exist_ok=True)
    with open(_SEEN_JOBS_PATH, "w", encoding="utf-8") as f:
        json.dump([], f)
    print(f"  Cleared: {_SEEN_JOBS_PATH}")

    # ── Delete dated jobs files ──────────────────────────────
    jobs_files = sorted(glob.glob(_JOBS_PATTERN))

    if not jobs_files:
        print("  No jobs_*.json files found — nothing to delete.")
    else:
        for path in jobs_files:
            os.remove(path)
            print(f"  Deleted: {path}")

    print(f"\nDone. Removed {len(jobs_files)} result file(s) and reset seen_jobs history.")
    print()
    print("  Note: seen_urls.json was NOT cleared (date-aware URL dedup store).")
    print("  To reprocess recent URLs use:")
    print("    python -m job_hunter.scraper --reprocess N")


if __name__ == "__main__":
    run_clear_cache()
