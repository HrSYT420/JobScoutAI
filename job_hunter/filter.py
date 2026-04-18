# ============================================================
# JobScoutAI — AI Job Rater
#
# Takes the filtered jobs list from scraper.py and rates each
# one using the Claude API against our profile in profile.json.
#
# Entry point:  rate_jobs(jobs)
# Dependencies: config/profile.json, ANTHROPIC_API_KEY in .env
# ============================================================

import json
import os
import re

from dotenv import load_dotenv

from config.settings import MIN_BUDGET
from job_hunter.ai_client import get_ai_response, get_provider_label

load_dotenv()

_PROFILE_PATH             = os.path.join(os.path.dirname(__file__), "..", "config", "profile.json")
_FILTER_CONFIG_PATH       = os.path.join(os.path.dirname(__file__), "..", "config", "filter_config.json")
_TAG_OVERRIDES_PATH       = os.path.join(os.path.dirname(__file__), "..", "config", "tag_overrides.json")
_JOB_TYPE_RULES_PATH      = os.path.join(os.path.dirname(__file__), "..", "config", "job_type_rules.json")
_STANDARD_PROMPT_PATH     = os.path.join(os.path.dirname(__file__), "..", "config", "rating_prompt_standard.txt")
_QUICKWIN_PROMPT_PATH     = os.path.join(os.path.dirname(__file__), "..", "config", "rating_prompt_quickwin.txt")
_MODEL               = "claude-haiku-4-5-20251001"
_MAX_TOKENS          = 400
_QUICK_WIN_THRESHOLD = 5

# Hardcoded fallbacks used when the config files are missing.
# These must produce the same output as the config files after placeholder substitution.
_DEFAULT_STANDARD_PROMPT = """\
You are evaluating a job posting for a developer with the following profile:

Primary skills: {primary_skills}
Secondary skills: {secondary_skills}
Topics to avoid: {avoid_list}
Proof points: {proof_points}
{availability_line}

Job title: {job_title}
Budget: {job_budget}
Description: {job_description}
{skip_section}
Score this job on how well it matches the developer's SKILLS, not budget.

Scoring guide:
- 8-10: Core skill match (Excel VBA, data cleanup, spreadsheet automation, template building)
- 6-7: Partial match (needs Excel skills plus something the developer could learn quickly)
- 4-5: Tangential match (data entry, simple formatting \u2014 doable but below skill level)
- 1-3: Wrong fit (web design, mobile apps, AI/ML, marketing, topics in the avoid list)

IMPORTANT scoring rules:
- Do NOT penalize for low budget. A $20 Excel cleanup is still a 8/10 skill match.
- Do NOT penalize for being "too simple." Simple Excel tasks are GOOD \u2014 fast wins build portfolio.
- DO penalize for topics in the avoid list (score 1-3).
- DO penalize if the job requires skills not in primary or secondary skills (score 3-5).
- Budget is informational only \u2014 the developer decides if the pay is worth it, not the AI.
{time_note}
- For full-time positions: if salary is listed and below the user's minimum, reduce score by 2. If not listed, score on skills alone.
- REMINDER: the scoring guide examples (Excel VBA, spreadsheet automation) apply to freelance projects. For full-time roles, use them as a guide to skill overlap only \u2014 do NOT require the role to be a discrete project.

Respond with ONLY a raw JSON object. No markdown, no backticks, no explanation, no text before or after.
Exactly these six fields: score, reason, verdict, task_summary, red_flags, skills_needed.
Example of the expected format:
{{"score": 8, "reason": "Core Excel VBA match", "verdict": "apply", "task_summary": "Build an automated monthly report in Excel using VBA macros.", "red_flags": null, "skills_needed": "Excel VBA, macros, formatting"}}

When verdict is "skip", the reason MUST start with one of these category prefixes:
- "Mobile/Android/iOS required: " — job needs mobile app development
- "Java/Enterprise required: " — job needs Java, Spring, enterprise backend
- "Frontend/React/Angular required: " — job needs frontend framework expertise
- "Cloud/DevOps required: " — job needs AWS, Azure, Docker, Kubernetes, CI/CD
- "AI/ML required: " — job needs machine learning, deep learning, data science
- "UX/Design required: " — job primarily needs design skills
- "Embedded/Hardware required: " — job needs firmware, IoT, embedded systems
- "Language mismatch: " — job is in a language the candidate doesn't speak
- "Management/Lead role: " — job requires people management experience
- "Too senior: " — job requires 10+ years or architect-level experience
- "Budget too low: " — budget doesn't justify the work
- "Platform restriction: " — preferred bidder, membership required, etc.
- "Marketing/SEO/Content: " — marketing, social media, content writing
- "Sales/Lead generation: " — sales, cold calling, lead gen, telemarketing
- "Wrong fit: " — truly doesn't fit any category above
NEVER use "Outside skillset" as a category. Always pick the most specific prefix.

Rules:
- score 10 = perfect skill match, 1 = completely wrong fit
- verdict must be "apply" if score >= {scoring_threshold}, otherwise "skip"
- task_summary: one sentence, plain English, what the freelancer will actually DO
- red_flags: one sentence describing scope creep risks, ambiguous requirements, or client red flags \u2014 or null if none
- skills_needed: comma-separated list of specific skills required by this job
- Output nothing except the JSON object"""

_DEFAULT_QUICKWIN_PROMPT = """\
Rate this job 1-10 as a {work_frame} for an Excel VBA specialist. Score HIGH (7-10) if: simple formatting, minor fixes, small data entry, basic corrections, completable in under 4 hours, no complex logic required. Score LOW (1-5) if: complex multi-step logic, multi-user system, UX design required, domain expertise needed, ambiguous scope.

Job title: {job_title}
Budget: {job_budget}
Description: {job_description}
{skip_section}
Respond with ONLY a raw JSON object. No markdown, no backticks, no explanation, no text before or after.
Return JSON with exactly these seven fields: score, reason, verdict, estimated_hours, task_summary, red_flags, skills_needed.
Example: {{"score": 7, "reason": "Simple formatting fix", "verdict": "quick_win", "estimated_hours": 2, "task_summary": "Hide rows based on a status column and tidy workbook layout.", "red_flags": null, "skills_needed": "Excel formatting, row hide/show"}}

When verdict is "skip", the reason MUST start with one of these category prefixes:
- "Mobile/Android/iOS required: ", "Java/Enterprise required: ", "Frontend/React/Angular required: "
- "Cloud/DevOps required: ", "AI/ML required: ", "UX/Design required: "
- "Embedded/Hardware required: ", "Language mismatch: ", "Management/Lead role: "
- "Too senior: ", "Budget too low: ", "Platform restriction: "
- "Marketing/SEO/Content: ", "Sales/Lead generation: ", "Wrong fit: "
NEVER use "Outside skillset". Always pick the most specific prefix.

Rules:
{type_note}- score 10 = perfect quick win, 1 = wrong fit or too complex
- verdict must be "quick_win" if score >= {scoring_threshold}, otherwise "skip"
- estimated_hours should be a realistic integer (e.g. 1, 2, 4)
- task_summary: one sentence, plain English, what the freelancer will actually DO
- red_flags: one sentence describing scope creep risks, ambiguous requirements, or client red flags \u2014 or null if none
- skills_needed: comma-separated list of specific skills required by this job
- Output nothing except the JSON object"""

# Markers checked in budget_text, title, desc to detect hourly-rate postings.
# Short marker "hr" is checked in budget_text only to avoid false positives.
_HOURLY_MARKERS       = ("/hr", "per hour", "/hour", "p/h")
_HOURLY_MARKERS_BUDGET = ("hr",)


class _SafeFormat(dict):
    """dict subclass used with str.format_map() that returns the original placeholder
    for any key that is not present, instead of raising KeyError.

    Example: "Hello {name}!".format_map(_SafeFormat({})) → "Hello {name}!"
    This lets the user include unknown placeholders in a custom prompt without
    crashing the scraper.
    """

    def __missing__(self, key):
        """Return the original {key} placeholder for any missing key."""
        return "{" + key + "}"


def _load_rating_prompt(prompt_type="standard"):
    """Load a rating prompt template from a config file.

    prompt_type: "standard" or "quickwin".
    Falls back to the hardcoded default constant if the file is missing or unreadable.
    Returns the raw template string (not yet substituted).
    """
    path    = _STANDARD_PROMPT_PATH if prompt_type == "standard" else _QUICKWIN_PROMPT_PATH
    default = _DEFAULT_STANDARD_PROMPT if prompt_type == "standard" else _DEFAULT_QUICKWIN_PROMPT
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except (FileNotFoundError, OSError):
        return default


def _load_profile():
    """Load the freelancer profile from config/profile.json and return it as a dict."""
    with open(_PROFILE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_filter_config():
    """Load AI filter configuration from config/filter_config.json.

    Returns a dict with threshold and toggle values. Falls back to hardcoded
    defaults if the file does not exist or cannot be parsed, so the scraper
    runs correctly even before the Settings UI has been used.
    """
    defaults = {
        "standard_min_score":    7,
        "quick_win_min_score":   _QUICK_WIN_THRESHOLD,
        "quick_win_max_hours":   4,
        "quick_win_tier_enabled": True,
        "email_digest_enabled":   True,
    }
    try:
        with open(_FILTER_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return {**defaults, **cfg}
    except (FileNotFoundError, json.JSONDecodeError):
        return defaults


def _load_tag_overrides():
    """Load manual tag weight overrides from config/tag_overrides.json.

    Returns a dict keyed by tag name. Each value is a dict with optional keys:
      weight_override  : float 0.0–1.0, replaces the calculated weight
      temporary        : bool, whether this override expires
      expires          : ISO date string after which the override is ignored
      permanent_avoid  : bool, tag has been added to profile avoid list

    Returns an empty dict if the file does not exist or cannot be parsed.
    """
    try:
        with open(_TAG_OVERRIDES_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _load_weighted_skip_tags():
    """Load skip preference tags from tracker.db and apply any manual overrides.

    Imports get_weighted_skip_tags() at call time to avoid a hard dependency on
    the tracker package (the scraper can run without it). After loading from DB,
    applies weight overrides from config/tag_overrides.json, skipping any that
    have expired. Returns only tags with effective weight > 0.1.
    Returns an empty list if the database is unavailable or no tags qualify.
    """
    try:
        from tracker.database import get_weighted_skip_tags
        tags      = get_weighted_skip_tags()
        overrides = _load_tag_overrides()

        if overrides:
            from datetime import date as _date
            today = _date.today().isoformat()
            for t in tags:
                override = overrides.get(t["tag"])
                if not override:
                    continue
                # Skip expired temporary overrides
                if override.get("expires") and override["expires"] < today:
                    continue
                if override.get("weight_override") is not None:
                    t["weight"] = float(override["weight_override"])

        return [t for t in tags if t["weight"] > 0.1]
    except Exception:
        return []


def _is_hourly_job(job):
    """Return True if the job appears to be an hourly-rate posting.

    Checks budget_text (the raw budget string from the listing) for all
    markers including the short 'hr'. Falls back to title and description
    for the unambiguous multi-character markers only.
    """
    budget_text = (job.get("budget_text") or "").lower()
    if any(m in budget_text for m in _HOURLY_MARKERS + _HOURLY_MARKERS_BUDGET):
        return True
    for field in ("title", "desc"):
        text = (job.get(field) or "").lower()
        if any(m in text for m in _HOURLY_MARKERS):
            return True
    return False


def _is_quick_win_candidate(job):
    """Return True if a job should be rated as a Tier 2 quick win.

    Criteria: the job is an hourly-rate posting OR has a known fixed budget
    below MIN_BUDGET. Jobs with no extractable budget and no hourly marker
    are treated as Tier 1 (benefit of the doubt).
    """
    if _is_hourly_job(job):
        return True
    budget = job.get("budget")
    return budget is not None and budget < MIN_BUDGET


def _load_job_type_rules():
    """Load job type detection rules from config/job_type_rules.json.

    Returns a dict with keys: source_defaults, fulltime_keywords,
    parttime_keywords, freelance_keywords. Falls back to hardcoded
    defaults if the file does not exist or cannot be parsed.
    """
    defaults = {
        "source_defaults": {
            "freelancer": "freelance", "peopleperhour": "freelance",
            "linkedin":   "fulltime",  "indeed":        "fulltime",
        },
        "fulltime_keywords":  ["full-time", "full time", "permanent"],
        "parttime_keywords":  ["part-time", "part time"],
        "freelance_keywords": ["contract",  "freelance", "gig"],
    }
    try:
        with open(_JOB_TYPE_RULES_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        return {**defaults, **loaded}
    except (FileNotFoundError, json.JSONDecodeError):
        return defaults


def _detect_job_type(job):
    """Detect whether a job is freelance, part-time, or full-time.

    Loads rules from config/job_type_rules.json so detection logic can be
    tuned from the Settings UI without touching Python code.

    Strategy (in priority order):
      1. Part-time keywords in title+desc → "parttime"
      2. Freelance keywords in title+desc → "freelance"
      3. Full-time keywords in title+desc → "fulltime"
      4. Source default from source_defaults map (matched by substring)
      5. Ultimate fallback → "freelance"

    Keywords are matched case-insensitively. source_key is checked first,
    then source, so jobs always carry at least one matchable field.

    Returns: "fulltime", "parttime", or "freelance"
    """
    rules      = _load_job_type_rules()
    title      = (job.get("title")      or "").lower()
    desc       = (job.get("desc")       or "").lower()
    source_key = (job.get("source_key") or job.get("source") or "").lower()
    combined   = title + " " + desc

    # Priority order:
    # 1. Part-time keywords  — unambiguous, always wins
    # 2. Full-time keywords  — "full-time", "permanent", "salaried" — fairly unambiguous
    # 3. Source default      — strong prior: linkedin/indeed → fulltime before checking
    #                          ambiguous words like "contract" in the description
    # 4. Freelance keywords  — "contract", "gig" etc. — ambiguous; only fires when
    #                          the source doesn't already tell us the job type
    # 5. Ultimate fallback   — "freelance"

    for kw in rules.get("parttime_keywords", []):
        if kw in combined:
            return "parttime"

    for kw in rules.get("fulltime_keywords", []):
        if kw in combined:
            return "fulltime"

    for key, default_type in rules.get("source_defaults", {}).items():
        if key in source_key:
            return default_type

    for kw in rules.get("freelance_keywords", []):
        if kw in combined:
            return "freelance"

    return "freelance"


def _build_prompt(job, profile, skip_tags=None, threshold=5):
    """Build the rating prompt for a single job, embedding job details and our profile.

    skip_tags: optional list of {tag, weight} dicts loaded from the skip tag learning
    system. When provided, they are included in the prompt so Claude can factor in
    the user's historical skip preferences.
    threshold: minimum score for an "apply" verdict, passed through to the prompt.

    Returns a plain string ready to send to Claude as the user message.
    """
    # ── Job type detection ─────────────────────────────────────
    job_type         = _detect_job_type(job)
    open_to_fulltime = profile.get("open_to_fulltime", True)

    if job_type == "fulltime" and not open_to_fulltime:
        # User not open to full-time: signal caller to auto-skip without API call
        return None

    skip_section = ""
    if skip_tags:
        tag_lines    = "\n".join(f"- {t['tag']} (weight {t['weight']:.2f})" for t in skip_tags)
        skip_section = (
            f"\nThe user has historically skipped jobs with these characteristics "
            f"(higher weight = stronger preference to avoid):\n{tag_lines}\n"
            f"Factor these into your score. Jobs matching high-weight tags should score lower.\n"
        )

    # ── Availability and salary lines ──────────────────────────
    if job_type == "fulltime":
        min_salary   = profile.get("min_annual_salary", 55000)
        min_hourly   = min_salary / 2080
        avail_line   = (
            f"The developer is open to full-time employment. "
            f"Minimum acceptable salary: ${min_salary:,}/year (${min_hourly:.0f}/hr)."
        )
        time_rule    = (
            "- CRITICAL: This is a FULL-TIME EMPLOYMENT opportunity, not a freelance project. "
            "Do NOT say 'this is not a freelance project' or 'this is not a discrete VBA project' — "
            "that is IRRELEVANT for full-time roles. Do NOT penalize for it being employment. "
            "Score 1-3 ONLY if the actual job skills (accounting, ERP, data) do NOT overlap with "
            "the developer's profile. Score 6-10 if there is genuine skill overlap."
        )

        # Build salary context if budget info is available
        salary_context = ""
        budget = job.get("budget")
        if budget:
            if _is_hourly_job(job):
                annual_est = budget * 2080
                rel = "meets" if annual_est >= min_salary else "is below"
                salary_context = (
                    f"\nListed rate: ${budget:.0f}/hr (~${annual_est:,.0f}/year). "
                    f"User minimum: ${min_salary:,}/year. Rate {rel} the user's minimum."
                )
            else:
                rel = "meets" if budget >= min_salary else "is below"
                salary_context = (
                    f"\nListed salary: ${budget:,.0f}/year. "
                    f"User minimum: ${min_salary:,}/year. Salary {rel} the user's minimum."
                )
    elif job_type == "parttime":
        avail_line     = (
            f"Availability: {profile.get('max_hours_per_week', 14)} hours per week. "
            f"Part-time roles are acceptable."
        )
        time_rule      = "- This is a part-time role. Do NOT penalize for being part-time. Rate purely on skill match."
        salary_context = ""
    else:
        avail_line     = f"Availability: {profile.get('max_hours_per_week', 14)} hours per week (freelance)"
        time_rule      = ""
        salary_context = ""

    budget_display = (
        (f"${job['budget']}/hr" if _is_hourly_job(job) else f"${job['budget']}")
        if job.get("budget") is not None else "Not specified"
    )

    template = _load_rating_prompt("standard")
    vals = _SafeFormat({
        "primary_skills":    ", ".join(profile["primary_skills"]),
        "secondary_skills":  ", ".join(profile["secondary_skills"]),
        "avoid_list":        ", ".join(profile["avoid"]),
        "proof_points":      "; ".join(profile["proof_points"]),
        "availability_line": avail_line,
        "time_note":         time_rule,
        "job_title":         job["title"],
        "job_budget":        f"{budget_display}{salary_context}",
        "job_description":   job.get("desc") or "No description provided",
        "skip_section":      skip_section,
        "scoring_threshold": threshold,
    })
    return template.format_map(vals)


def rate_job(job, profile, skip_tags=None, threshold=7):
    """Send a single job to the configured AI provider for rating.

    skip_tags : optional list of weighted skip preference dicts to include in the prompt.
    threshold : minimum score for an "apply" verdict (default 7, configurable).
    Returns a dict with keys: score (int), reason (str), verdict (str).
    Returns None if the API call fails or the response cannot be parsed.
    """
    prompt = _build_prompt(job, profile, skip_tags, threshold=threshold)

    # _build_prompt returns None when user is not open to the detected job type
    if prompt is None:
        return {
            "score":   0,
            "reason":  "Full-time position — user not open to full-time",
            "verdict": "skip",
        }

    raw_text = ""
    try:
        raw_text = get_ai_response(prompt, max_tokens=_MAX_TOKENS)

        # Strip markdown code fences in case the model wrapped the JSON
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
            raw_text = re.sub(r"\s*```$", "", raw_text)
            raw_text = raw_text.strip()

        rating = json.loads(raw_text)

        # Enforce verdict rule in case the model drifted
        if rating["score"] >= threshold:
            rating["verdict"] = "apply"
        else:
            rating["verdict"] = "skip"

        return rating

    except json.JSONDecodeError:
        print(f"  Could not parse AI response for: {job['title']}")
        print(f"  Raw response was: {raw_text!r}")
        return None
    except Exception as e:
        print(f"  Rating error for '{job['title'][:50]}': {e}")
        return None


def _build_quick_win_prompt(job, skip_tags=None, threshold=_QUICK_WIN_THRESHOLD):
    """Build the quick-win rating prompt for a small or hourly-rate job.

    Uses a task-simplicity scoring frame rather than a skill-match frame.
    skip_tags : optional list of {tag, weight} dicts from the skip tag learning system.
    threshold : minimum score for a "quick_win" verdict (default _QUICK_WIN_THRESHOLD).

    Returns a plain string ready to send to Claude as the user message.
    """
    if job.get("budget") is not None:
        budget_str = f"${job['budget']:.0f}/hr" if _is_hourly_job(job) else f"${job['budget']:.0f}"
    else:
        budget_str = "Not specified"
    skip_section = ""
    if skip_tags:
        tag_lines    = "\n".join(f"- {t['tag']} (weight {t['weight']:.2f})" for t in skip_tags)
        skip_section = (
            f"\nThe user has historically skipped jobs with these characteristics "
            f"(higher weight = stronger preference to avoid):\n{tag_lines}\n"
            f"Factor these into your score. Jobs matching high-weight tags should score lower.\n"
        )

    job_type     = _detect_job_type(job)
    job["job_type"] = job_type
    if job_type == "parttime":
        work_frame   = "part-time work opportunity"
        type_note    = "- This is a part-time role. Do NOT penalize for being part-time.\n"
    elif job_type == "fulltime":
        work_frame   = "full-time work opportunity"
        type_note    = "- This is a full-time role. Do NOT penalize for not being freelance.\n"
    else:
        work_frame   = "quick-win freelance opportunity"
        type_note    = ""

    template = _load_rating_prompt("quickwin")
    vals = _SafeFormat({
        "work_frame":        work_frame,
        "job_title":         job["title"],
        "job_budget":        budget_str,
        "job_description":   job.get("desc") or "No description provided",
        "skip_section":      skip_section,
        "type_note":         type_note,
        "scoring_threshold": threshold,
    })
    return template.format_map(vals)


def rate_job_quick_win(job, attempt_num=0, skip_tags=None, threshold=_QUICK_WIN_THRESHOLD):
    """Send a single small/hourly job to the configured AI provider for quick-win rating.

    attempt_num : when <= 3, the raw AI response is printed for debugging.
    skip_tags   : optional list of weighted skip preference dicts to include in the prompt.
    threshold   : minimum score for a "quick_win" verdict (default _QUICK_WIN_THRESHOLD).

    Returns a dict with keys: score (int), reason (str), verdict (str),
    estimated_hours (int or None).
    Returns None if the API call fails or the response cannot be parsed.
    """
    prompt = _build_quick_win_prompt(job, skip_tags, threshold=threshold)

    raw_text = ""
    try:
        raw_text = get_ai_response(prompt, max_tokens=_MAX_TOKENS)

        # Strip markdown code fences in case the model wrapped the JSON
        if raw_text.startswith("```"):
            raw_text = re.sub(r"^```(?:json)?\s*", "", raw_text)
            raw_text = re.sub(r"\s*```$", "", raw_text)
            raw_text = raw_text.strip()

        if attempt_num <= 3:
            print(f"  [DEBUG quick-win #{attempt_num}] raw response: {raw_text!r}")

        rating = json.loads(raw_text)

        # Enforce verdict rule in case the model drifted
        if rating["score"] >= threshold:
            rating["verdict"] = "quick_win"
        else:
            rating["verdict"] = "skip"

        # Normalise estimated_hours to int if present
        hours = rating.get("estimated_hours")
        if hours is not None:
            try:
                rating["estimated_hours"] = int(hours)
            except (ValueError, TypeError):
                rating["estimated_hours"] = None

        return rating

    except json.JSONDecodeError:
        print(f"  Could not parse AI response for: {job['title']}")
        print(f"  Raw response was: {raw_text!r}")
        return None
    except Exception as e:
        print(f"  Rating error for '{job['title'][:50]}': {e}")
        return None


def rate_jobs(jobs):
    """Rate all keyword-filtered jobs using a two-tier system.

    Tier 1 — Standard: jobs with budget >= MIN_BUDGET and not hourly.
      Scored with the skill-match prompt.
      Threshold: configurable (default 5). Sets verdict='apply', tier='standard'.

    Tier 2 — Quick Win: jobs with budget < MIN_BUDGET or hourly rate.
      Scored with the task-simplicity prompt.
      Threshold: configurable (default 4). Sets verdict='quick_win', tier='quick_win'.
      Also sets estimated_hours from Claude's response.

    ALL rated jobs (including skipped) are returned in all_rated so they can be
    saved to the daily results file for analysis. Only jobs meeting the threshold
    are included in passing.

    Returns a tuple of (all_rated, passing, parse_errors).
    all_rated is sorted by score descending; passing is a subset of all_rated.
    """
    profile   = _load_profile()
    skip_tags = _load_weighted_skip_tags()
    cfg       = _load_filter_config()
    _provider = get_provider_label()

    std_threshold = cfg.get("standard_min_score",  5)
    qw_threshold  = cfg.get("quick_win_min_score",  _QUICK_WIN_THRESHOLD)
    qw_enabled    = cfg.get("quick_win_tier_enabled", True)

    if skip_tags:
        print(f"  Skip learning: {len(skip_tags)} preference tag(s) loaded into rating context.")

    tier1_jobs = [j for j in jobs if not _is_quick_win_candidate(j)]
    tier2_jobs = [j for j in jobs if _is_quick_win_candidate(j)] if qw_enabled else []
    # When quick win tier is disabled, fold tier-2 candidates into tier-1
    if not qw_enabled:
        tier1_jobs = jobs

    all_rated    = []
    passing      = []
    parse_errors = 0

    # ── Tier 1: standard profile-match rating ─────────────────
    if tier1_jobs:
        print(f"\nRating {len(tier1_jobs)} standard job(s) ({_provider})...")
        for i, job in enumerate(tier1_jobs, start=1):
            job_type = _detect_job_type(job)
            job["job_type"] = job_type
            print(f"  [{i}/{len(tier1_jobs)}] [{job_type.upper()[:2]}] {job['title'][:58]}")

            rating = rate_job(job, profile, skip_tags=skip_tags, threshold=std_threshold)

            if rating is None:
                parse_errors += 1
                continue

            job["score"]         = rating["score"]
            job["reason"]        = rating["reason"]
            job["verdict"]       = rating["verdict"]
            job["tier"]          = "fulltime_skip" if rating["verdict"] == "skip" and job_type == "fulltime" and rating["score"] == 0 else "standard"
            job["task_summary"]  = rating.get("task_summary")
            job["red_flags"]     = rating.get("red_flags")
            job["skills_needed"] = rating.get("skills_needed")

            all_rated.append(job)
            if rating["verdict"] == "apply":
                passing.append(job)

        t1_pass = sum(1 for j in passing if j.get("tier") == "standard")
        print(f"Standard jobs to apply for: {t1_pass}")

    # ── Tier 2: quick-win simplicity rating ───────────────────
    if tier2_jobs:
        print(f"\nRating {len(tier2_jobs)} quick-win candidate(s) ({_provider})...")
        for i, job in enumerate(tier2_jobs, start=1):
            job["job_type"] = _detect_job_type(job)
            print(f"  [{i}/{len(tier2_jobs)}] {job['title'][:60]}")

            rating = rate_job_quick_win(job, attempt_num=i, skip_tags=skip_tags, threshold=qw_threshold)

            if rating is None:
                parse_errors += 1
                continue

            job["score"]           = rating["score"]
            job["reason"]          = rating["reason"]
            job["verdict"]         = rating["verdict"]
            job["tier"]            = "quick_win"
            job["estimated_hours"] = rating.get("estimated_hours")
            job["task_summary"]    = rating.get("task_summary")
            job["red_flags"]       = rating.get("red_flags")
            job["skills_needed"]   = rating.get("skills_needed")

            all_rated.append(job)
            if rating["verdict"] == "quick_win":
                passing.append(job)

        t2_pass = sum(1 for j in passing if j.get("tier") == "quick_win")
        print(f"Quick wins found: {t2_pass}")

    # ── Skip reason summary ────────────────────────────────────
    primary_skills   = [s.lower() for s in profile.get("primary_skills",   [])]
    secondary_skills = [s.lower() for s in profile.get("secondary_skills", [])]
    all_known_skills = primary_skills + secondary_skills
    ignore_skills    = [s.lower() for s in profile.get("ignore_skills",    [])]

    skip_summary = {
        "categories":    {},
        "skills_gap":    {},
        "total_rated":   len(all_rated),
        "total_skipped": 0,
    }

    for job in all_rated:
        if job.get("verdict") not in ("skip", "unrated"):
            continue

        skip_summary["total_skipped"] += 1
        reason = (job.get("reason") or "Unknown")

        # Try to extract the category prefix from Claude's structured reason
        _KNOWN_CATEGORIES = [
            "Mobile/Android/iOS required",
            "Java/Enterprise required",
            "Frontend/React/Angular required",
            "Cloud/DevOps required",
            "AI/ML required",
            "UX/Design required",
            "Embedded/Hardware required",
            "Language mismatch",
            "Management/Lead role",
            "Too senior",
            "Budget too low",
            "Platform restriction",
            "Marketing/SEO/Content",
            "Sales/Lead generation",
            "Wrong fit",
        ]
        category = None
        for cat in _KNOWN_CATEGORIES:
            if reason.lower().startswith(cat.lower()):
                category = cat
                break

        # Fallback: keyword matching for older or non-conforming reasons
        if not category:
            reason_lower = reason.lower()
            if any(w in reason_lower for w in ["mobile", "android", "ios", "swift", "kotlin", "flutter"]):
                category = "Mobile/Android/iOS required"
            elif any(w in reason_lower for w in ["java", "spring", "enterprise", ".net", "c#"]):
                category = "Java/Enterprise required"
            elif any(w in reason_lower for w in ["react", "angular", "vue", "frontend", "front-end", "node", "full stack", "full-stack"]):
                category = "Frontend/React/Angular required"
            elif any(w in reason_lower for w in ["cloud", "aws", "azure", "devops", "docker", "kubernetes", "ci/cd"]):
                category = "Cloud/DevOps required"
            elif any(w in reason_lower for w in ["ai", "machine learning", "ml", "deep learning", "llm", "neural"]):
                category = "AI/ML required"
            elif any(w in reason_lower for w in ["ux", "design", "figma", "ui design", "css"]):
                category = "UX/Design required"
            elif any(w in reason_lower for w in ["embedded", "firmware", "iot", "hardware", "arduino"]):
                category = "Embedded/Hardware required"
            elif any(w in reason_lower for w in ["language mismatch", "non-english", "spanish", "french", "german"]):
                category = "Language mismatch"
            elif any(w in reason_lower for w in ["management", "lead role", "team lead", "manager"]):
                category = "Management/Lead role"
            elif any(w in reason_lower for w in ["senior", "architect", "10+ years", "principal"]):
                category = "Too senior"
            elif any(w in reason_lower for w in ["budget", "low pay", "underpaid", "low budget"]):
                category = "Budget too low"
            elif any(w in reason_lower for w in ["preferred", "membership", "platform restriction"]):
                category = "Platform restriction"
            elif any(w in reason_lower for w in ["marketing", "seo", "social media", "content", "branding", "copywriting"]):
                category = "Marketing/SEO/Content"
            elif any(w in reason_lower for w in ["sales", "cold call", "lead gen", "telemarket"]):
                category = "Sales/Lead generation"
            else:
                category = "Other"

        skip_summary["categories"][category] = skip_summary["categories"].get(category, 0) + 1

        # Track skills from rejected jobs that aren't in the user's profile
        skills_str = job.get("skills_needed") or ""
        for skill in [s.strip() for s in skills_str.split(",") if s.strip()]:
            skill_lower = skill.lower()
            if skill_lower in ignore_skills or any(ign in skill_lower for ign in ignore_skills):
                continue
            if not any(skill_lower in known for known in all_known_skills):
                skip_summary["skills_gap"][skill] = skip_summary["skills_gap"].get(skill, 0) + 1

    if skip_summary["categories"]:
        print(f"\n  Skip reason breakdown ({skip_summary['total_skipped']} of {skip_summary['total_rated']} rated):")
        for cat, count in sorted(skip_summary["categories"].items(), key=lambda x: x[1], reverse=True):
            print(f"    {count:3d} - {cat}")

    if skip_summary["skills_gap"]:
        top_gaps = sorted(skip_summary["skills_gap"].items(), key=lambda x: x[1], reverse=True)[:10]
        print(f"\n  Top skills the market wants (not in your profile):")
        for skill, count in top_gaps:
            print(f"    {count:3d} - {skill}")

    all_rated.sort(key=lambda j: j.get("score") or 0, reverse=True)
    passing.sort(key=lambda j: j["score"], reverse=True)
    return all_rated, passing, parse_errors, skip_summary
