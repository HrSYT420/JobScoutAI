# ============================================================
# JobScoutAI — Proposal Drafter
#
# Drafts a proposal for a selected job using past proposals
# as a style reference. Reads past proposals from tracker.db,
# lets the user pick a target job from the latest scraped
# results, calls Claude to write the draft, then saves it
# to tracker.db as a new application with status "draft".
#
# Entry point:  run_proposer()
# Dependencies: ANTHROPIC_API_KEY in .env,
#               config/proposal_rules.txt,
#               data/tracker.db,
#               data/jobs_YYYY-MM-DD.json (latest)
# ============================================================

import glob
import json
import os
import sqlite3
from datetime import date

import anthropic
from dotenv import load_dotenv

load_dotenv()

_DB_PATH         = "data/tracker.db"
_DATA_DIR        = "data"
_RULES_PATH      = os.path.join(os.path.dirname(__file__), "..", "config", "proposal_rules.txt")
_PROFILE_PATH    = os.path.join(os.path.dirname(__file__), "..", "config", "profile.json")
_MODEL           = "claude-sonnet-4-6"
_MAX_TOKENS      = 1000
_TRACKER_URL     = "http://localhost:5001"


def _load_profile():
    """Load the user profile from config/profile.json.

    Returns a dict with user contact info and preferences. Returns an empty
    dict if the file is missing so callers can safely use .get() with defaults.
    """
    if not os.path.exists(_PROFILE_PATH):
        return {}
    with open(_PROFILE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_past_proposals():
    """Read all non-empty proposal_text values from tracker.db including their outcome status.

    Returns a list of dicts with keys: job_title, platform, proposal_text, status.
    Status values: won, lost, sent, replied, negotiating (never draft).
    Returns an empty list if the database does not exist or has no proposals.
    """
    if not os.path.exists(_DB_PATH):
        return []

    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row

    rows = conn.execute("""
        SELECT job_title, platform, proposal_text, status
        FROM   applications
        WHERE  proposal_text IS NOT NULL
          AND  TRIM(proposal_text) != ''
          AND  status != 'draft'
        ORDER  BY date_sent DESC
    """).fetchall()

    conn.close()
    return [dict(r) for r in rows]


def _get_proposal_performance():
    """Query tracker.db and return outcome stats for the proposal performance summary.

    Returns a dict with keys: total_sent, won, lost, win_rate (0.0–1.0),
    avg_winning_bid, avg_losing_bid, top_winning_platform, top_losing_platform.
    Returns None if the database does not exist or has fewer than 3 sent proposals.
    """
    if not os.path.exists(_DB_PATH):
        return None

    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row

    rows = conn.execute("""
        SELECT status, bid_amount, platform
        FROM   applications
        WHERE  status IN ('sent', 'replied', 'negotiating', 'won', 'lost')
    """).fetchall()
    conn.close()

    if len(rows) < 3:
        return None

    won_rows  = [r for r in rows if r["status"] == "won"]
    lost_rows = [r for r in rows if r["status"] == "lost"]

    def _avg_bid(group):
        """Return average bid_amount for a group of rows, ignoring nulls."""
        amounts = [r["bid_amount"] for r in group if r["bid_amount"] is not None]
        return round(sum(amounts) / len(amounts)) if amounts else None

    def _top_platform(group):
        """Return the most common platform in a group of rows."""
        if not group:
            return None
        counts = {}
        for r in group:
            p = r["platform"] or "Unknown"
            counts[p] = counts.get(p, 0) + 1
        return max(counts, key=counts.get)

    total_sent = len(rows)
    won_count  = len(won_rows)
    win_rate   = round(won_count / total_sent, 2) if total_sent > 0 else 0.0

    return {
        "total_sent":          total_sent,
        "won":                 won_count,
        "lost":                len(lost_rows),
        "win_rate":            win_rate,
        "avg_winning_bid":     _avg_bid(won_rows),
        "avg_losing_bid":      _avg_bid(lost_rows),
        "top_winning_platform": _top_platform(won_rows),
        "top_losing_platform": _top_platform(lost_rows),
    }


def _load_latest_jobs():
    """Find and load the most recently created jobs JSON file from data/.

    Cross-references tracker.db and removes any jobs whose title and platform
    already appear in the applications table with a status other than 'draft'.

    Returns a list of new (untracked) job dicts — may be empty if all jobs are
    already in the tracker.
    Raises FileNotFoundError if no jobs files exist in data/.
    """
    pattern = os.path.join(_DATA_DIR, "jobs_*.json")
    files   = sorted(glob.glob(pattern))

    if not files:
        raise FileNotFoundError(f"No jobs files found in {_DATA_DIR}/")

    latest = files[-1]
    print(f"  Loading jobs from: {latest}")

    with open(latest, "r", encoding="utf-8") as f:
        jobs = json.load(f)

    if os.path.exists(_DB_PATH):
        conn = sqlite3.connect(_DB_PATH)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT job_title, platform
            FROM   applications
            WHERE  status != 'draft'
        """).fetchall()
        conn.close()
        tracked = {(r["job_title"], r["platform"]) for r in rows}
        jobs = [j for j in jobs if (j["title"], j.get("source", "")) not in tracked]

    return jobs


def _load_rules():
    """Load the writing rules from config/proposal_rules.txt.

    Returns the file content as a plain string.
    Raises FileNotFoundError if the rules file is missing.
    """
    with open(_RULES_PATH, "r", encoding="utf-8") as f:
        return f.read().strip()


def _print_job_list(jobs):
    """Print a numbered list of jobs for the user to choose from."""
    print()
    for i, job in enumerate(jobs, start=1):
        budget_display = f"${job['budget']:.0f}" if job.get("budget") else "Budget not specified"
        platform = job.get("source") or "Unknown"
        print(f"  [{i}] {job['title']}")
        print(f"       {platform} | {budget_display}")
    print()


def _prompt_job_selection(jobs):
    """Ask the user to pick a job by number and return the selected job dict.

    Keeps prompting until a valid number is entered.
    """
    while True:
        try:
            raw   = input(f"Enter job number (1–{len(jobs)}): ").strip()
            index = int(raw) - 1
            if 0 <= index < len(jobs):
                return jobs[index]
            print(f"  Please enter a number between 1 and {len(jobs)}.")
        except ValueError:
            print("  Please enter a number.")


def _is_fulltime_job(job):
    """Return True if this job should be treated as a full-time application rather than a freelance proposal.

    Full-time jobs come from LinkedIn/Indeed sources or have job_type set to 'fulltime'.
    """
    source   = (job.get("source") or "").lower()
    job_type = (job.get("job_type") or "").lower()
    return job_type == "fulltime" or source in ("linkedin", "indeed")


def _build_fulltime_prompt(job, rules):
    """Build a cover letter prompt for full-time job applications.

    Full-time applications need a short, direct cover letter — not a freelance proposal.
    Rules from proposal_rules.txt are included but the cover letter format overrides
    freelance-specific guidance (no scope questions, no bid amounts, no timelines).
    Returns a plain string ready to send as the user message.
    """
    profile        = _load_profile()
    contact_name   = profile.get("contact_name", "the developer")
    budget_display = f"${job['budget']:.0f}/yr" if job.get("budget") else "Not specified"
    platform       = job.get("source") or "Unknown"

    return f"""You are writing a job application cover letter on behalf of a developer named {contact_name}.

===== MANDATORY WRITING RULES =====
Follow every rule below WITHOUT EXCEPTION. Breaking any rule makes the cover letter unusable.

{rules}

===== CRITICAL VIOLATIONS TO AVOID =====
- Do NOT use em dashes (\u2014) anywhere
- Do NOT use exclamation marks
- Do NOT ask scope questions (the job is already defined — no wireframe requests, no "before I start" lines)
- Do NOT include bid amounts, hourly rates, or timeline placeholders
- Do NOT use "One thing worth confirming before I start" or any variant
- Do NOT use rule of three (e.g. "fast, reliable, and affordable")
- Do NOT use "this or that / this not that" contrasting patterns

===== FORMAT RULES =====
- Keep it under 150 words
- State interest briefly, match 2-3 of the developer's skills to the job requirements
- Mention remote fit or availability if relevant
- Sign off as {contact_name}
- Tone: direct, confident, brief — no filler phrases

===== TARGET JOB =====

Title:       {job['title']}
Platform:    {platform}
Salary:      {budget_display}
Description: {job.get('desc', 'No description provided')}

===== TASK =====

Write a short cover letter for the job above. Output only the cover letter text.
No preamble, no commentary, no notes."""


def _build_prompt(job, past_proposals, rules):
    """Build the proposal drafting prompt for Claude.

    Rules are placed at the top so the AI reads them before anything else.
    Separates past proposals by outcome (won / neutral / lost) so Claude can
    study winning patterns and avoid unsuccessful ones. Appends a performance
    summary when enough outcome data is available (>= 3 sent proposals).
    Returns a plain string ready to send as the user message.

    For full-time jobs (LinkedIn/Indeed source or job_type == 'fulltime'),
    delegates to _build_fulltime_prompt() instead.
    """
    if _is_fulltime_job(job):
        return _build_fulltime_prompt(job, rules)

    won_proposals     = [p for p in past_proposals if p.get("status") == "won"]
    lost_proposals    = [p for p in past_proposals if p.get("status") == "lost"]
    neutral_proposals = [p for p in past_proposals
                         if p.get("status") not in ("won", "lost")]

    # ── Build proposal sections ──────────────────────────────
    sections = []

    if won_proposals:
        block = ""
        for i, p in enumerate(won_proposals, start=1):
            block += f"--- Winning Proposal {i} ({p['platform']} \u2014 {p['job_title']}) ---\n"
            block += p["proposal_text"].strip()
            block += "\n\n"
        sections.append(
            "===== WINNING PROPOSALS (study these closely \u2014 they got results) =====\n\n"
            + block.strip()
        )

    if neutral_proposals:
        # If there are no won proposals yet, treat all as equal style reference
        label = "PAST PROPOSALS" if won_proposals else "PAST PROPOSALS (style reference \u2014 outcomes unknown)"
        block = ""
        for i, p in enumerate(neutral_proposals, start=1):
            block += f"--- Past Proposal {i} ({p['platform']} \u2014 {p['job_title']}) ---\n"
            block += p["proposal_text"].strip()
            block += "\n\n"
        sections.append(f"===== {label} =====\n\n" + block.strip())
    elif not won_proposals:
        # No won and no neutral — fall back to lost proposals as style-only reference
        block = ""
        for i, p in enumerate(lost_proposals, start=1):
            block += f"--- Past Proposal {i} ({p['platform']} \u2014 {p['job_title']}) ---\n"
            block += p["proposal_text"].strip()
            block += "\n\n"
        sections.append("===== PAST PROPOSALS (style reference) =====\n\n" + block.strip())
        lost_proposals = []   # already used above, skip the "avoid" section

    if lost_proposals:
        block = ""
        for i, p in enumerate(lost_proposals, start=1):
            block += f"--- Unsuccessful Proposal {i} ({p['platform']} \u2014 {p['job_title']}) ---\n"
            block += p["proposal_text"].strip()
            block += "\n\n"
        sections.append(
            "===== UNSUCCESSFUL PROPOSALS (avoid these patterns) =====\n\n"
            + block.strip()
        )

    proposals_block = "\n\n".join(sections)

    # ── Build learning instructions ──────────────────────────
    if won_proposals and lost_proposals:
        learning_note = (
            "===== WHAT TO LEARN =====\n\n"
            "- Match the tone and structure of winning proposals above\n"
            "- Avoid patterns from unsuccessful ones (too generic, wrong scope, etc.)\n"
            "- Prioritise the winning proposals as the primary style template"
        )
    elif won_proposals:
        learning_note = (
            "===== WHAT TO LEARN =====\n\n"
            "- Match the tone and structure of winning proposals above\n"
            "- No unsuccessful proposals on record yet"
        )
    else:
        learning_note = (
            "===== WHAT TO LEARN =====\n\n"
            "- No winning proposals on record yet \u2014 use all past proposals as style reference\n"
            "- Focus on tone, sentence length, opening lines, and how questions are asked"
        )

    # ── Build performance summary ────────────────────────────
    perf       = _get_proposal_performance()
    perf_block = ""
    if perf:
        win_pct = round(perf["win_rate"] * 100)
        lines   = [
            f"Win rate: {win_pct}% ({perf['won']} won out of {perf['total_sent']} sent)",
        ]
        if perf["avg_winning_bid"] is not None:
            lines.append(f"Average winning bid: ${perf['avg_winning_bid']}")
        if perf["avg_losing_bid"] is not None:
            lines.append(f"Average losing bid: ${perf['avg_losing_bid']}")
        if perf["top_winning_platform"]:
            lines.append(f"Best performing platform: {perf['top_winning_platform']}")
        perf_block = "===== PERFORMANCE DATA =====\n\n" + "\n".join(lines)

    profile        = _load_profile()
    contact_name   = profile.get("contact_name", "the developer")
    budget_display = f"${job['budget']:.0f}" if job.get("budget") else "Not specified"
    platform       = job.get("source") or "Unknown"
    total_count    = len(past_proposals)

    return f"""You are drafting a freelance proposal on behalf of a developer named {contact_name}.

===== MANDATORY WRITING RULES =====
Follow every rule below WITHOUT EXCEPTION. Breaking any rule makes the proposal unusable.

{rules}

===== CRITICAL VIOLATIONS TO AVOID =====
- Do NOT use em dashes (\u2014) anywhere in the proposal
- Do NOT use exclamation marks
- Do NOT use "this or that / this not that" contrasting patterns (e.g. "numbers they can act on, not just numbers they can read")
- Do NOT use "One thing worth confirming before I start" \u2014 this phrase is BANNED
- Do NOT open with "From your posting, I understand that the workbook"
- Do NOT use rule of three (e.g. "fast, reliable, and affordable")

Instead use these scope question phrases:
- "A couple of details will help define the scope..."
- "A few things worth confirming before work begins..."

===== PAST PROPOSALS (match this style) =====

Below are {total_count} proposals the developer has sent in the past, grouped by outcome. Study them carefully.
Analyse the tone, sentence length, structure, how they open, how they describe their approach,
what questions they ask, and how they close.

{proposals_block}

{learning_note}
{"" if not perf_block else chr(10) + perf_block + chr(10)}
===== TARGET JOB =====

Title:       {job['title']}
Platform:    {platform}
Budget:      {budget_display}
Description: {job.get('desc', 'No description provided')}

===== TASK =====

Write a proposal for the target job above. Match the developer's style from the past proposals exactly.
Output only the proposal text. No preamble, no commentary, no notes after the proposal."""


def _save_draft(job, proposal_text):
    """Insert a new draft application row into tracker.db and return its id.

    Status is set to 'draft'. The proposal_text field holds the generated draft.
    """
    conn = sqlite3.connect(_DB_PATH)

    cursor = conn.execute("""
        INSERT INTO applications
            (platform, job_title, job_url, client_name, bid_amount,
             date_sent, status, proposal_text, source, skills_needed)
        VALUES
            (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
    """, (
        job.get("source", ""),
        job.get("title", ""),
        job.get("link", ""),
        "",
        job.get("budget"),
        str(date.today()),
        proposal_text,
        job.get("channel"),
        job.get("skills_needed"),
    ))

    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id


def run_proposer():
    """Main entry point — interactive proposal drafting pipeline.

    Steps:
      1. Load past proposals from tracker.db as style examples
      2. Load the latest scraped jobs from data/
      3. Show the job list and let the user pick one
      4. Send past proposals + target job + rules to Claude
      5. Print the generated draft
      6. Save to tracker.db as a new 'draft' application
      7. Print the tracker URL for the saved draft
    """
    print("\n=== JobScoutAI - Proposal Drafter ===\n")

    # ── Load style examples ──────────────────────────────────
    past_proposals = _load_past_proposals()

    if not past_proposals:
        print("  No past proposals found in tracker.db.")
        print("  Add at least one application with proposal text first.")
        return

    won_count  = sum(1 for p in past_proposals if p.get("status") == "won")
    lost_count = sum(1 for p in past_proposals if p.get("status") == "lost")
    print(f"  Found {len(past_proposals)} past proposal(s): "
          f"{won_count} won, {lost_count} lost, "
          f"{len(past_proposals) - won_count - lost_count} other.")

    # ── Load rules ───────────────────────────────────────────
    rules = _load_rules()

    # ── Load latest jobs ─────────────────────────────────────
    try:
        jobs = _load_latest_jobs()
    except FileNotFoundError as e:
        print(f"  Error: {e}")
        return

    if not jobs:
        print("  No new jobs to propose on.")
        print("  All jobs from the latest results are already in your tracker.")
        print()
        print("  Run python -m job_hunter.scraper to fetch fresh listings")
        print("  before drafting a new proposal.")
        return

    print(f"  Found {len(jobs)} new job(s) available to propose on.")

    # ── User selects a job ───────────────────────────────────
    _print_job_list(jobs)
    selected_job = _prompt_job_selection(jobs)

    print(f"\n  Drafting proposal for: {selected_job['title']}")
    print(f"  Calling Claude ({_MODEL})...\n")

    # ── Call Claude ──────────────────────────────────────────
    client = anthropic.Anthropic()
    prompt = _build_prompt(selected_job, past_proposals, rules)

    try:
        response = client.messages.create(
            model      = _MODEL,
            max_tokens = _MAX_TOKENS,
            messages   = [{"role": "user", "content": prompt}]
        )
        draft_text = response.content[0].text.strip()
    except anthropic.APIError as e:
        print(f"  API error: {e}")
        return

    # ── Print the draft ──────────────────────────────────────
    print("=" * 60)
    print(draft_text)
    print("=" * 60)

    # ── Save to tracker.db ───────────────────────────────────
    new_id = _save_draft(selected_job, draft_text)

    print(f"\n  Draft saved to tracker.db (id={new_id}, status=draft).")
    print(f"  View and edit at: {_TRACKER_URL}/application/{new_id}")


if __name__ == "__main__":
    run_proposer()
