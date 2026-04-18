# ============================================================
# JobScoutAI — Settings blueprint routes
# ============================================================

import json
import os

from flask import Blueprint, redirect, render_template, request, url_for

from tracker.constants import (
    _EMAIL_SOURCES_PATH_APP,
    _FILTER_CONFIG_PATH_APP,
    _JOB_TYPE_RULES_PATH_APP,
    _NOTIF_CONFIG_PATH,
    _PROFILE_PATH_APP,
    _PROFILES_DIR_APP,
    _PROPOSAL_RULES_PATH_APP,
    _RATING_PROMPT_QUICKWIN_PATH_APP,
    _RATING_PROMPT_STANDARD_PATH_APP,
    _RESUME_CONTENT_PATH_APP,
    _SCHEDULER_CONFIG_PATH,
    _SCRAPER_API_CONFIG_PATH,
    _SOURCE_DISPLAY_NAMES,
    _TAG_OVERRIDES_PATH_APP,
)
from tracker.helpers import (
    _load_json_config,
    _render_settings,
    _setup_scheduler,
    _write_json_config,
    _write_settings_py,
)

settings_bp = Blueprint("settings", __name__)


@settings_bp.route("/settings")
def settings_page():
    """Render the Settings page, restoring the last active tab from query param."""
    tab   = request.args.get("tab",   "scraper")
    saved = request.args.get("saved", None)
    error = request.args.get("error", None)
    return _render_settings(active_tab=tab, saved=saved, error=error)


@settings_bp.route("/settings/scraper", methods=["POST"])
def settings_scraper_save():
    """Save Scraper tab fields and write back to config/settings.py."""
    f = request.form
    keywords     = [k for k in f.get("keywords",     "").splitlines() if k.strip()]
    filter_terms = [t for t in f.get("filter_terms", "").splitlines() if t.strip()]
    platforms    = []
    if f.get("platform_freelancer"):
        platforms.append("freelancer")
    if f.get("platform_indeed"):
        platforms.append("indeed")
    if f.get("platform_craigslist"):
        platforms.append("craigslist")
    if f.get("platform_linkedin"):
        platforms.append("linkedin")
    if f.get("platform_ziprecruiter"):
        platforms.append("ziprecruiter")
    if f.get("platform_pph"):
        platforms.append("peopleperhour")
    if f.get("platform_upwork"):
        platforms.append("upwork")
    if f.get("platform_google_jobs"):
        platforms.append("google_jobs")

    hours_per_week = int(f.get("hours_per_week", 14))

    # Save ScraperAPI key if provided
    scraper_api_key = f.get("scraper_api_key", "").strip()
    if scraper_api_key:
        try:
            import os as _os
            _os.makedirs("config", exist_ok=True)
            _write_json_config(_SCRAPER_API_CONFIG_PATH, {"api_key": scraper_api_key})
        except Exception:
            pass

    scraper_browser = f.get("scraper_browser", "auto").strip()
    if scraper_browser not in ("auto", "undetected", "firefox", "chrome", "scraperapi"):
        scraper_browser = "auto"

    # Propagate browser preference to env so browser.py picks it up immediately
    import os as _os
    _os.environ["SCRAPER_BROWSER"] = scraper_browser

    try:
        # Preserve AI provider settings when writing the Scraper tab
        from tracker.helpers import _load_settings_fresh as _lsf
        _cur = _lsf()
        _write_settings_py({
            "keywords":           keywords,
            "filter_terms":       filter_terms,
            "min_budget":         int(f.get("min_budget",      200)),
            "max_budget":         int(f.get("max_budget",      1500)),
            "min_hourly_rate":    int(f.get("min_hourly_rate", 8)),
            "hours_per_week":     hours_per_week,
            "notification_email": f.get("notification_email", "").strip(),
            "platforms":          platforms,
            "job_location":       f.get("job_location", "Salt Lake City, UT").strip(),
            "include_remote":     bool(f.get("include_remote")),
            "scraper_browser":    scraper_browser,
            "ai_provider":        _cur.get("AI_PROVIDER",  "claude"),
            "ollama_model":       _cur.get("OLLAMA_MODEL", "llama3"),
            "ollama_url":         _cur.get("OLLAMA_URL",   "http://localhost:11434"),
            "craigslist_region":  f.get("craigslist_region", "").strip() or _cur.get("CRAIGSLIST_REGION", "saltlakecity"),
        })

        # Keep profile.json max_hours_per_week in sync with settings.py
        try:
            with open(_PROFILE_PATH_APP, "r", encoding="utf-8") as fh:
                profile = json.load(fh)
        except (FileNotFoundError, json.JSONDecodeError):
            profile = {}
        profile["max_hours_per_week"] = hours_per_week
        _write_json_config(_PROFILE_PATH_APP, profile)

        # Keep email_digest_enabled in filter_config.json in sync with Scraper tab
        filter_cfg = _load_json_config(_FILTER_CONFIG_PATH_APP, {
            "standard_min_score": 7, "quick_win_min_score": 5,
            "quick_win_max_hours": 4, "quick_win_tier_enabled": True,
            "email_digest_enabled": True,
        })
        filter_cfg["email_digest_enabled"] = bool(f.get("email_digest_enabled"))
        _write_json_config(_FILTER_CONFIG_PATH_APP, filter_cfg)

        return redirect(url_for("settings.settings_page") + "?tab=scraper&saved=Scraper")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=scraper&error={exc}")


@settings_bp.route("/settings/filter", methods=["POST"])
def settings_filter_save():
    """Save AI Filter tab fields to filter_config.json and settings.py (AI provider)."""
    from tracker.helpers import _load_settings_fresh

    f = request.form
    try:
        _write_json_config(_FILTER_CONFIG_PATH_APP, {
            "standard_min_score":     int(f.get("standard_min_score",  7)),
            "quick_win_min_score":    int(f.get("quick_win_min_score", 5)),
            "quick_win_max_hours":    int(f.get("quick_win_max_hours", 4)),
            "quick_win_tier_enabled": bool(f.get("quick_win_tier_enabled")),
            "email_digest_enabled":   bool(f.get("email_digest_enabled")),
        })

        # Persist AI provider settings to settings.py alongside existing values
        current = _load_settings_fresh()
        ai_provider  = f.get("ai_provider",  "claude").strip()
        ollama_model = f.get("ollama_model", current.get("OLLAMA_MODEL", "llama3")).strip()
        ollama_url   = f.get("ollama_url",   current.get("OLLAMA_URL",   "http://localhost:11434")).strip()
        if ai_provider not in ("claude", "ollama"):
            ai_provider = "claude"

        _write_settings_py({
            "keywords":           current["KEYWORDS"],
            "filter_terms":       current["FILTER_TERMS"],
            "min_budget":         current["MIN_BUDGET"],
            "max_budget":         current["MAX_BUDGET"],
            "min_hourly_rate":    current["MIN_HOURLY_RATE"],
            "hours_per_week":     current["HOURS_PER_WEEK"],
            "notification_email": current["NOTIFICATION_EMAIL"],
            "platforms":          current["PLATFORMS"],
            "job_location":       current["JOB_LOCATION"],
            "include_remote":     current["INCLUDE_REMOTE"],
            "scraper_browser":    current["SCRAPER_BROWSER"],
            "ai_provider":        ai_provider,
            "ollama_model":       ollama_model,
            "ollama_url":         ollama_url,
        })

        return redirect(url_for("settings.settings_page") + "?tab=filter&saved=AI+Filter")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=filter&error={exc}")


@settings_bp.route("/settings/job_type_rules", methods=["POST"])
def settings_job_type_rules_save():
    """Save Job Type Rules section to config/job_type_rules.json."""
    f = request.form
    try:
        source_defaults = {}
        for key in _SOURCE_DISPLAY_NAMES:
            val = f.get(f"source_default_{key}")
            if val in ("freelance", "parttime", "fulltime"):
                source_defaults[key] = val

        rules = {
            "source_defaults":    source_defaults,
            "fulltime_keywords":  [kw.strip() for kw in f.get("fulltime_keywords",  "").splitlines() if kw.strip()],
            "parttime_keywords":  [kw.strip() for kw in f.get("parttime_keywords",  "").splitlines() if kw.strip()],
            "freelance_keywords": [kw.strip() for kw in f.get("freelance_keywords", "").splitlines() if kw.strip()],
        }
        _write_json_config(_JOB_TYPE_RULES_PATH_APP, rules)
        return redirect(url_for("settings.settings_page") + "?tab=filter&saved=Job+Type+Rules")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=filter&error={exc}")


@settings_bp.route("/settings/profile", methods=["POST"])
def settings_profile_save():
    """Save Profile tab fields to config/profile.json."""
    f = request.form

    def _lines(field):
        return [v.strip() for v in f.get(field, "").splitlines() if v.strip()]

    try:
        with open(_PROFILE_PATH_APP, "r", encoding="utf-8") as fh:
            current = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        current = {}

    accepted_job_types = []
    if f.get("accepted_freelance"): accepted_job_types.append("freelance")
    if f.get("accepted_parttime"):  accepted_job_types.append("parttime")
    if f.get("accepted_fulltime"):  accepted_job_types.append("fulltime")

    try:
        min_annual_salary = int(f.get("min_annual_salary", 55000))
    except (ValueError, TypeError):
        min_annual_salary = 55000

    current.update({
        "primary_skills":     _lines("primary_skills"),
        "secondary_skills":   _lines("secondary_skills"),
        "avoid":              _lines("avoid"),
        "ignore_skills":      _lines("ignore_skills"),
        "proof_points":       _lines("proof_points"),
        "open_to_fulltime":   bool(f.get("open_to_fulltime")),
        "min_annual_salary":  min_annual_salary,
        "accepted_job_types": accepted_job_types,
    })

    try:
        _write_json_config(_PROFILE_PATH_APP, current)
        return redirect(url_for("settings.settings_page") + "?tab=profile&saved=Profile")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=profile&error={exc}")


@settings_bp.route("/settings/notifications", methods=["POST"])
def settings_notifications_save():
    """Save Notifications tab fields to config/notification_config.json."""
    f = request.form
    try:
        _write_json_config(_NOTIF_CONFIG_PATH, {
            "notification_email":   f.get("notification_email", "").strip(),
            "send_on_new_jobs":     bool(f.get("send_on_new_jobs")),
            "send_on_followup_due": bool(f.get("send_on_followup_due")),
            "send_on_nothing_new":  bool(f.get("send_on_nothing_new")),
        })
        return redirect(url_for("settings.settings_page") + "?tab=notifs&saved=Notification")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=notifs&error={exc}")


@settings_bp.route("/settings/overrides", methods=["POST"])
def settings_overrides_save():
    """Save Overrides tab to config/tag_overrides.json.

    Processes parallel-array form fields (tag_name_N, tag_weight_N, etc.).
    Tags with tag_reset_N checked are removed from the overrides file.
    Tags with permanent_avoid checked are also added to profile.json avoid list.
    """
    from datetime import date, timedelta

    f         = request.form
    tag_count = int(f.get("tag_count", 0))
    overrides = {}
    avoid_additions = []

    for i in range(tag_count):
        name = f.get(f"tag_name_{i}", "").strip()
        if not name:
            continue

        # "Reset" clears the override for this tag
        if f.get(f"tag_reset_{i}") == "1":
            continue

        weight_raw = f.get(f"tag_weight_{i}", "")
        temp       = f.get(f"tag_temp_{i}") == "1"
        days_raw   = f.get(f"tag_days_{i}", "")
        avoid      = f.get(f"tag_avoid_{i}") == "1"

        weight_override = int(weight_raw) / 100 if weight_raw != "" else None

        expires = None
        if temp and days_raw:
            try:
                expires = (date.today() + timedelta(days=int(days_raw))).isoformat()
            except (ValueError, TypeError):
                expires = None

        overrides[name] = {
            "weight_override":  weight_override,
            "temporary":        temp,
            "expires":          expires,
            "permanent_avoid":  avoid,
            "days":             int(days_raw) if days_raw else 7,
        }

        if avoid:
            avoid_additions.append(name)

    try:
        _write_json_config(_TAG_OVERRIDES_PATH_APP, overrides)

        # Add permanent avoid tags to profile.json
        if avoid_additions:
            try:
                with open(_PROFILE_PATH_APP, "r", encoding="utf-8") as fh:
                    profile = json.load(fh)
                existing = set(profile.get("avoid", []))
                for tag in avoid_additions:
                    existing.add(tag)
                profile["avoid"] = sorted(existing)
                _write_json_config(_PROFILE_PATH_APP, profile)
            except (FileNotFoundError, json.JSONDecodeError):
                pass

        return redirect(url_for("settings.settings_page") + "?tab=overrides&saved=Overrides")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=overrides&error={exc}")


@settings_bp.route("/settings/proposal_rules", methods=["POST"])
def settings_proposal_rules_save():
    """Save Proposal Rules tab — write textarea content to config/proposal_rules.txt."""
    rules_text = request.form.get("proposal_rules_txt", "")
    try:
        with open(_PROPOSAL_RULES_PATH_APP, "w", encoding="utf-8") as fh:
            fh.write(rules_text)
        return redirect(url_for("settings.settings_page") + "?tab=proposal_rules&saved=Proposal+Rules")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=proposal_rules&error={exc}")


@settings_bp.route("/settings/rating_prompts", methods=["POST"])
def settings_rating_prompts_save():
    """Save AI Rating Prompts section — write both prompt templates to config files."""
    standard_txt = request.form.get("rating_prompt_standard", "")
    quickwin_txt = request.form.get("rating_prompt_quickwin",  "")
    try:
        with open(_RATING_PROMPT_STANDARD_PATH_APP, "w", encoding="utf-8") as fh:
            fh.write(standard_txt)
        with open(_RATING_PROMPT_QUICKWIN_PATH_APP, "w", encoding="utf-8") as fh:
            fh.write(quickwin_txt)
        return redirect(url_for("settings.settings_page") + "?tab=filter&saved=Rating+Prompts")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=filter&error={exc}")


@settings_bp.route("/settings/scheduler", methods=["POST"])
def settings_scheduler_save():
    """Save Scheduler tab to config/scheduler_config.json and re-apply immediately."""
    f = request.form
    cfg = {
        "enabled":        bool(f.get("enabled")),
        "schedule_type":  f.get("schedule_type", "daily"),
        "time":           f.get("sched_time", "08:00"),
        "interval_hours": int(f.get("interval_hours") or 12),
        "run_on_startup": bool(f.get("run_on_startup")),
    }
    try:
        _write_json_config(_SCHEDULER_CONFIG_PATH, cfg)
        _setup_scheduler()
        return redirect(url_for("settings.settings_page") + "?tab=scheduler&saved=Scheduler")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=scheduler&error={exc}")


@settings_bp.route("/settings/profiles/save", methods=["POST"])
def settings_profile_save_item():
    """Create or update a search profile JSON file in config/profiles/.

    Form fields: profile_key (filename without .json), name, icon, enabled,
    keywords (one per line), filter_terms (one per line), primary_skills (one per line),
    secondary_skills (one per line), avoid (one per line), proof_points (one per line),
    min_budget, max_budget, hours_per_week, min_annual_salary, open_to_fulltime.
    """
    import os as _os
    import re as _re

    f = request.form

    def _lines(field):
        return [v.strip() for v in f.get(field, "").splitlines() if v.strip()]

    raw_key = f.get("profile_key", "").strip()
    if not raw_key:
        return redirect(url_for("settings.settings_page") + "?tab=profiles&error=Profile+key+required")

    # Sanitise key to safe filename characters
    safe_key = _re.sub(r"[^\w\-]", "_", raw_key).lower()

    profile_data = {
        "name":             f.get("name", safe_key).strip(),
        "icon":             f.get("icon", "").strip(),
        "enabled":          bool(f.get("enabled")),
        "keywords":         _lines("keywords"),
        "filter_terms":     _lines("filter_terms"),
        "primary_skills":   _lines("primary_skills"),
        "secondary_skills": _lines("secondary_skills"),
        "avoid":            _lines("avoid"),
        "proof_points":     _lines("proof_points"),
        "min_budget":       int(f.get("min_budget") or 200),
        "max_budget":       int(f.get("max_budget") or 1500),
        "hours_per_week":   int(f.get("hours_per_week") or 14),
        "min_annual_salary": int(f.get("min_annual_salary") or 0),
        "open_to_fulltime": bool(f.get("open_to_fulltime")),
    }

    try:
        _os.makedirs(_PROFILES_DIR_APP, exist_ok=True)
        path = _os.path.join(_PROFILES_DIR_APP, f"{safe_key}.json")
        _write_json_config(path, profile_data)
        return redirect(url_for("settings.settings_page") + f"?tab=profiles&saved={profile_data['name']}")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=profiles&error={exc}")


@settings_bp.route("/settings/profiles/delete", methods=["POST"])
def settings_profile_delete():
    """Delete a search profile JSON file from config/profiles/."""
    import os as _os
    import re as _re

    key = _re.sub(r"[^\w\-]", "_", request.form.get("profile_key", "").strip()).lower()
    if not key:
        return redirect(url_for("settings.settings_page") + "?tab=profiles&error=No+key+given")
    path = _os.path.join(_PROFILES_DIR_APP, f"{key}.json")
    try:
        _os.remove(path)
        return redirect(url_for("settings.settings_page") + "?tab=profiles&saved=Profile+deleted")
    except FileNotFoundError:
        return redirect(url_for("settings.settings_page") + "?tab=profiles&error=Profile+not+found")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=profiles&error={exc}")


@settings_bp.route("/settings/email_sources", methods=["POST"])
def settings_email_sources_save():
    """Save Email Digest Sources to config/email_sources.json.

    Reads parallel-array form fields: email_src_name_N, email_src_sender_N,
    email_src_parser_N, email_src_enabled_N, plus email_src_count.
    """
    f     = request.form
    count = int(f.get("email_src_count", 0))
    sources = []
    for i in range(count):
        name   = f.get(f"email_src_name_{i}",   "").strip()
        sender = f.get(f"email_src_sender_{i}", "").strip()
        parser = f.get(f"email_src_parser_{i}", "freelancer").strip()
        enabled = bool(f.get(f"email_src_enabled_{i}"))
        if name and sender:
            sources.append({
                "name":        name,
                "sender":      sender,
                "enabled":     enabled,
                "parser":      parser,
                "fetch_pages": parser == "freelancer",
            })
    try:
        _write_json_config(_EMAIL_SOURCES_PATH_APP, sources)
        return redirect(url_for("settings.settings_page") + "?tab=scraper&saved=Email+Sources")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=scraper&error={exc}")


@settings_bp.route("/settings/resume_content", methods=["POST"])
def settings_resume_content_save():
    """Save Resume tab — contact info to profile.json, content to resume_content.txt,
    and learning_interest list to profile.json."""
    f = request.form

    # Update contact info and learning_interest in profile.json
    try:
        with open(_PROFILE_PATH_APP, "r", encoding="utf-8") as fh:
            profile = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        profile = {}

    profile["contact_name"]     = f.get("contact_name", "").strip()
    profile["contact_email"]    = f.get("contact_email", "").strip()
    profile["contact_phone"]    = f.get("contact_phone", "").strip()
    profile["contact_location"] = f.get("contact_location", "").strip()
    profile["learning_interest"] = [
        s.strip() for s in f.get("learning_interest", "").splitlines() if s.strip()
    ]

    try:
        _write_json_config(_PROFILE_PATH_APP, profile)

        resume_text = f.get("resume_content_txt", "")
        with open(_RESUME_CONTENT_PATH_APP, "w", encoding="utf-8") as fh:
            fh.write(resume_text)

        return redirect(url_for("settings.settings_page") + "?tab=resume&saved=Resume+Content")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=resume&error={exc}")


@settings_bp.route("/settings/api_keys", methods=["POST"])
def settings_api_keys_save():
    """Save API keys to the .env file without overwriting unrelated keys.

    Only updates keys whose form fields are non-empty — empty submission
    preserves the existing value so accidental clears don't wipe real keys.
    Calls load_dotenv(override=True) so changes take effect immediately.
    """
    f        = request.form
    env_path = os.path.join(os.getcwd(), ".env")

    # Read existing .env into a dict (preserve all keys, including unknown ones)
    existing = {}
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if "=" in stripped and not stripped.startswith("#"):
                    key, _, value = stripped.partition("=")
                    existing[key.strip()] = value.strip()

    # Update only fields that were submitted with a non-empty value
    updates = {
        "ANTHROPIC_API_KEY":        f.get("anthropic_api_key", "").strip(),
        "SCRAPER_API_KEY":          f.get("scraper_api_key", "").strip(),
        "GMAIL_CLIENT_SECRET_PATH": f.get("gmail_client_secret_path", "").strip(),
        "NOTIFICATION_EMAIL":       f.get("notification_email_env", "").strip(),
    }
    for env_key, value in updates.items():
        if value:
            existing[env_key] = value

    try:
        with open(env_path, "w", encoding="utf-8") as fh:
            for key, value in existing.items():
                fh.write(f"{key}={value}\n")

        from dotenv import load_dotenv
        load_dotenv(dotenv_path=env_path, override=True)

        return redirect(url_for("settings.settings_page") + "?tab=api_keys&saved=API+Keys")
    except Exception as exc:
        return redirect(url_for("settings.settings_page") + f"?tab=api_keys&error={exc}")
