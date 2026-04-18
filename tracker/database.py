# ============================================================
# JobScoutAI — Application Tracker Database
#
# SQLite setup and all queries for the applications table.
# The database file is created automatically on first use.
#
# Entry points: init_db(), get_all_applications(),
#               get_application(id), add_application(data),
#               update_application(id, data), delete_application(id),
#               get_communications(application_id), add_communication(data),
#               get_latest_comm_type_per_application()
# Dependencies: none (sqlite3 is in the standard library)
# ============================================================

import sqlite3
from datetime import datetime

_DB_PATH = "data/tracker.db"


def _get_connection():
    """Open and return a connection to the SQLite database.

    Sets row_factory so rows are returned as dict-like objects.
    """
    conn = sqlite3.connect(_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create the applications table and apply any pending column migrations.

    Safe to call on every startup. Uses CREATE TABLE IF NOT EXISTS for the
    base schema, then attempts each ALTER TABLE addition individually so
    existing databases gain new columns without losing data.
    """
    conn = _get_connection()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            platform          TEXT,
            job_title         TEXT,
            job_url           TEXT,
            client_name       TEXT,
            bid_amount        REAL,
            date_sent         DATE,
            status            TEXT DEFAULT 'sent',
            follow_up_date    DATE,
            complexity_score  INTEGER,
            notes             TEXT,
            created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Add new columns to existing databases — ALTER TABLE has no IF NOT EXISTS
    # in SQLite, so we catch the OperationalError if the column already exists.
    for migration in [
        "ALTER TABLE applications ADD COLUMN proposal_text  TEXT",
        "ALTER TABLE applications ADD COLUMN estimated_days INTEGER",
        "ALTER TABLE applications ADD COLUMN source         TEXT",
        "ALTER TABLE applications ADD COLUMN skills_needed  TEXT",
        "ALTER TABLE applications ADD COLUMN job_type       TEXT DEFAULT 'freelance'",
        "ALTER TABLE skipped_jobs ADD COLUMN source         TEXT",
        "ALTER TABLE skip_tags    ADD COLUMN first_used     DATE",
        "ALTER TABLE skip_tags    ADD COLUMN last_used      DATE",
        "ALTER TABLE communications ADD COLUMN job_fit_feedback TEXT",
    ]:
        try:
            conn.execute(migration)
        except sqlite3.OperationalError:
            pass  # column already exists

    conn.execute("""
        CREATE TABLE IF NOT EXISTS communications (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id    INTEGER NOT NULL REFERENCES applications(id),
            date              TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            type              TEXT,
            subject           TEXT,
            body              TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS skipped_jobs (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            job_title        TEXT,
            platform         TEXT,
            budget           REAL,
            ai_score         INTEGER,
            job_url          TEXT,
            skipped_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reasons          TEXT,
            custom_tags      TEXT,
            apply_later_date DATE,
            notes            TEXT,
            archived         INTEGER DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS skip_tags (
            id    INTEGER PRIMARY KEY AUTOINCREMENT,
            tag   TEXT UNIQUE,
            count INTEGER DEFAULT 1
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS job_feedback (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            job_url    TEXT,
            job_title  TEXT,
            ai_score   INTEGER,
            feedback   TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS scraper_runs (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date         TEXT NOT NULL,
            run_time         TEXT NOT NULL,
            duration_seconds REAL,
            profiles         TEXT,
            sources          TEXT,
            total_found      INTEGER DEFAULT 0,
            total_filtered   INTEGER DEFAULT 0,
            total_rated      INTEGER DEFAULT 0,
            total_matches    INTEGER DEFAULT 0,
            total_skipped    INTEGER DEFAULT 0,
            total_errors     INTEGER DEFAULT 0,
            error_details    TEXT,
            source_details   TEXT,
            email_details    TEXT,
            skip_categories  TEXT,
            summary          TEXT,
            result_file      TEXT,
            created_at       TEXT DEFAULT (datetime('now'))
        )
    """)

    conn.commit()
    conn.close()


def get_all_applications():
    """Return all applications sorted by date_sent descending.

    Each row is returned as a sqlite3.Row (accessible by column name).
    """
    conn = _get_connection()
    rows = conn.execute(
        "SELECT * FROM applications ORDER BY date_sent DESC, id DESC"
    ).fetchall()
    conn.close()
    return rows


def get_application(app_id):
    """Return a single application by id, or None if not found."""
    conn  = _get_connection()
    row   = conn.execute(
        "SELECT * FROM applications WHERE id = ?", (app_id,)
    ).fetchone()
    conn.close()
    return row


def add_application(data):
    """Insert a new application row from a dict of field values.

    Returns the id of the newly created row.
    """
    conn = _get_connection()

    data.setdefault("source", None)
    data.setdefault("job_type", "freelance")

    cursor = conn.execute("""
        INSERT INTO applications
            (platform, job_title, job_url, client_name, bid_amount,
             date_sent, status, follow_up_date, complexity_score, notes,
             proposal_text, estimated_days, source, job_type)
        VALUES
            (:platform, :job_title, :job_url, :client_name, :bid_amount,
             :date_sent, :status, :follow_up_date, :complexity_score, :notes,
             :proposal_text, :estimated_days, :source, :job_type)
    """, data)

    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id


def update_application(app_id, data):
    """Update an existing application row by id from a dict of field values."""
    data["updated_at"] = datetime.now().isoformat()
    data["id"]         = app_id

    conn = _get_connection()

    data.setdefault("job_type", "freelance")

    conn.execute("""
        UPDATE applications SET
            platform         = :platform,
            job_title        = :job_title,
            job_url          = :job_url,
            client_name      = :client_name,
            bid_amount       = :bid_amount,
            date_sent        = :date_sent,
            status           = :status,
            follow_up_date   = :follow_up_date,
            complexity_score = :complexity_score,
            notes            = :notes,
            proposal_text    = :proposal_text,
            estimated_days   = :estimated_days,
            updated_at       = :updated_at,
            job_type         = :job_type
        WHERE id = :id
    """, data)

    conn.commit()
    conn.close()


def delete_application(app_id):
    """Delete an application and all its communications by application id.

    Removes the communications rows first to satisfy the foreign key reference,
    then removes the application row itself.
    """
    conn = _get_connection()
    conn.execute("DELETE FROM communications WHERE application_id = ?", (app_id,))
    conn.execute("DELETE FROM applications WHERE id = ?", (app_id,))
    conn.commit()
    conn.close()


def get_communications(application_id):
    """Return all communications for a given application, newest first.

    Each row is returned as a sqlite3.Row (accessible by column name).
    """
    conn = _get_connection()
    rows = conn.execute(
        "SELECT * FROM communications WHERE application_id = ? ORDER BY date DESC",
        (application_id,)
    ).fetchall()
    conn.close()
    return rows


def add_communication(data):
    """Insert a new communication row from a dict of field values.

    Returns the id of the newly created row.
    Expected keys: application_id, type, subject, body.
    Optional key: job_fit_feedback (stored when type == "Rejection").
    The date column defaults to CURRENT_TIMESTAMP if not supplied.
    """
    conn = _get_connection()
    data.setdefault("job_fit_feedback", None)

    cursor = conn.execute("""
        INSERT INTO communications (application_id, type, subject, body, job_fit_feedback)
        VALUES (:application_id, :type, :subject, :body, :job_fit_feedback)
    """, data)

    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id


def update_application_status(app_id, status):
    """Update only the status field of an application by id.

    Used for auto-transitions such as setting status to 'lost' when a
    Rejection communication is logged on the detail page.
    """
    conn = _get_connection()
    conn.execute(
        "UPDATE applications SET status = ?, updated_at = ? WHERE id = ?",
        (status, datetime.now().isoformat(), app_id),
    )
    conn.commit()
    conn.close()


def get_latest_comm_type_per_application():
    """Return a dict mapping each application_id to its most recent communication type.

    Uses MAX(id) as a proxy for the most recent row, which is correct since ids
    are autoincrement. Applications with no communications are not included.
    """
    conn = _get_connection()

    rows = conn.execute("""
        SELECT application_id, type
        FROM   communications
        WHERE  id IN (
            SELECT MAX(id)
            FROM   communications
            GROUP  BY application_id
        )
    """).fetchall()

    conn.close()
    return {r["application_id"]: r["type"] for r in rows}


def add_skipped_job(data):
    """Insert a new skipped_jobs row from a dict of field values.

    Expected keys: job_title, platform, budget, ai_score, job_url,
    reasons, custom_tags, apply_later_date, notes.
    Returns the id of the newly created row.
    """
    conn   = _get_connection()
    data.setdefault("source", None)

    cursor = conn.execute("""
        INSERT INTO skipped_jobs
            (job_title, platform, budget, ai_score, job_url,
             reasons, custom_tags, apply_later_date, notes, source)
        VALUES
            (:job_title, :platform, :budget, :ai_score, :job_url,
             :reasons, :custom_tags, :apply_later_date, :notes, :source)
    """, data)
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id


def get_skipped_jobs():
    """Return all skipped job rows, non-archived first then archived, newest first within each group.

    Each row is returned as a sqlite3.Row (accessible by column name).
    """
    conn = _get_connection()
    rows = conn.execute("""
        SELECT * FROM skipped_jobs
        ORDER BY archived ASC, skipped_at DESC
    """).fetchall()
    conn.close()
    return rows


def restore_skipped_job(job_id):
    """Delete a skipped_jobs row, returning the job to the available pool."""
    conn = _get_connection()
    conn.execute("DELETE FROM skipped_jobs WHERE id = ?", (job_id,))
    conn.commit()
    conn.close()


def archive_skipped_job(job_id):
    """Mark a skipped job as permanently archived (archived = 1)."""
    conn = _get_connection()
    conn.execute("UPDATE skipped_jobs SET archived = 1 WHERE id = ?", (job_id,))
    conn.commit()
    conn.close()


def upsert_skip_tags(tags):
    """Insert new tags into skip_tags and increment count for existing ones.

    Accepts a list of tag strings. Empty strings are ignored.
    Sets first_used on new tags and updates last_used on every call.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    conn  = _get_connection()
    for tag in tags:
        tag = tag.strip()
        if not tag:
            continue
        conn.execute(
            """INSERT INTO skip_tags (tag, count, first_used, last_used)
               VALUES (?, 1, ?, ?)
               ON CONFLICT(tag) DO UPDATE SET
                   count     = count + 1,
                   last_used = ?""",
            (tag, today, today, today),
        )
    conn.commit()
    conn.close()


def get_common_skip_tags():
    """Return a list of tag strings whose usage count is 3 or more.

    Used to pre-populate the skip modal with frequently used tags.
    """
    conn  = _get_connection()
    rows  = conn.execute(
        "SELECT tag FROM skip_tags WHERE count >= 3 ORDER BY count DESC"
    ).fetchall()
    conn.close()
    return [r["tag"] for r in rows]


def get_weighted_skip_tags():
    """Return all skip tags with a computed relative weight, sorted by weight descending.

    Weight formula: count / max(days_since_first_use, 1)
    Normalized to the 0.0 – 1.0 scale so the top tag always reads 1.0.

    A high weight means the tag was used frequently AND recently (relative to how long
    it has been tracked), making it a stronger signal of user preference.

    Returns a list of dicts: {tag, count, weight, first_used, last_used}.
    Returns an empty list if no tags exist.
    """
    conn = _get_connection()
    rows = conn.execute("SELECT * FROM skip_tags ORDER BY count DESC").fetchall()
    conn.close()

    if not rows:
        return []

    today   = datetime.now().date()
    results = []

    for r in rows:
        first_used = r["first_used"]
        if first_used:
            try:
                delta = (today - datetime.strptime(first_used, "%Y-%m-%d").date()).days
                days  = max(delta, 1)
            except ValueError:
                days = 1
        else:
            days = 1

        results.append({
            "tag":        r["tag"],
            "count":      r["count"],
            "weight_raw": r["count"] / days,
            "first_used": r["first_used"],
            "last_used":  r["last_used"],
        })

    max_weight = max(r["weight_raw"] for r in results)
    for r in results:
        r["weight"] = round(r["weight_raw"] / max_weight, 2) if max_weight > 0 else 0.0
        del r["weight_raw"]

    results.sort(key=lambda r: r["weight"], reverse=True)
    return results


def get_proposal_performance():
    """Return outcome stats for all non-draft applications with a proposal.

    Queries the applications table and aggregates by status to produce metrics
    useful for the proposal learning loop and the analytics dashboard.

    Returns a dict with keys:
        total_sent         — int: rows with status in sent/replied/negotiating/won/lost
        won                — int: rows with status == 'won'
        lost               — int: rows with status == 'lost'
        no_response        — int: rows with status == 'sent'
        win_rate           — float 0.0–1.0 (won / total_sent)
        avg_winning_bid    — float or None: average bid_amount of won rows
        avg_losing_bid     — float or None: average bid_amount of lost rows
        winning_platforms  — list[str]: platforms of won applications, sorted by frequency desc
        losing_platforms   — list[str]: platforms of lost applications, sorted by frequency desc

    Returns None if the database does not exist or fewer than 3 sent rows exist.
    """
    import os
    if not os.path.exists(_DB_PATH):
        return None

    conn = _get_connection()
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
        return round(sum(amounts) / len(amounts), 2) if amounts else None

    def _platform_list(group):
        """Return platforms sorted by frequency descending."""
        counts = {}
        for r in group:
            p = r["platform"] or "Unknown"
            counts[p] = counts.get(p, 0) + 1
        return sorted(counts, key=counts.get, reverse=True)

    total_sent = len(rows)
    won_count  = len(won_rows)

    return {
        "total_sent":        total_sent,
        "won":               won_count,
        "lost":              len(lost_rows),
        "no_response":       sum(1 for r in rows if r["status"] == "sent"),
        "win_rate":          round(won_count / total_sent, 4) if total_sent > 0 else 0.0,
        "avg_winning_bid":   _avg_bid(won_rows),
        "avg_losing_bid":    _avg_bid(lost_rows),
        "winning_platforms": _platform_list(won_rows),
        "losing_platforms":  _platform_list(lost_rows),
    }


def add_job_feedback(data):
    """Insert or replace a feedback row for a rated job.

    If the user clicks the same button twice (or changes from up to down),
    the existing row for that job_url is replaced with the new feedback.
    data keys: job_url, job_title, ai_score, feedback ("up" or "down").
    """
    conn = _get_connection()
    conn.execute(
        "DELETE FROM job_feedback WHERE job_url = ?",
        (data.get("job_url", ""),),
    )
    conn.execute(
        """INSERT INTO job_feedback (job_url, job_title, ai_score, feedback)
           VALUES (:job_url, :job_title, :ai_score, :feedback)""",
        data,
    )
    conn.commit()
    conn.close()


def remove_job_feedback(job_url):
    """Delete all feedback rows for the given job URL (used when toggling off)."""
    conn = _get_connection()
    conn.execute("DELETE FROM job_feedback WHERE job_url = ?", (job_url,))
    conn.commit()
    conn.close()


def get_all_job_feedback():
    """Return a dict mapping job_url -> feedback ("up" or "down") for all rated jobs.

    Used on the Rated Jobs page to pre-highlight feedback buttons.
    """
    conn = _get_connection()
    rows = conn.execute(
        "SELECT job_url, feedback FROM job_feedback"
    ).fetchall()
    conn.close()
    return {r["job_url"]: r["feedback"] for r in rows}


# ── Scraper Runs ─────────────────────────────────────────────

def save_scraper_run(data):
    """Insert a new scraper run record from a dict of field values.

    Expected keys: run_date, run_time, duration_seconds, profiles, sources,
    total_found, total_filtered, total_rated, total_matches, total_skipped,
    total_errors, error_details, source_details, email_details,
    skip_categories, summary, result_file.
    JSON-serializable values (error_details, source_details, etc.) should
    already be JSON strings.
    Returns the id of the newly created row.
    """
    conn = _get_connection()
    cursor = conn.execute("""
        INSERT INTO scraper_runs
            (run_date, run_time, duration_seconds, profiles, sources,
             total_found, total_filtered, total_rated, total_matches,
             total_skipped, total_errors, error_details, source_details,
             email_details, skip_categories, summary, result_file)
        VALUES
            (:run_date, :run_time, :duration_seconds, :profiles, :sources,
             :total_found, :total_filtered, :total_rated, :total_matches,
             :total_skipped, :total_errors, :error_details, :source_details,
             :email_details, :skip_categories, :summary, :result_file)
    """, data)
    conn.commit()
    new_id = cursor.lastrowid
    conn.close()
    return new_id


def get_scraper_runs(limit=20):
    """Return the last N scraper run records, newest first.

    Each row is returned as a sqlite3.Row (accessible by column name).
    """
    conn = _get_connection()
    rows = conn.execute(
        "SELECT * FROM scraper_runs ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return rows


def get_scraper_run(run_id):
    """Return a single scraper run by id, or None if not found."""
    conn = _get_connection()
    row = conn.execute(
        "SELECT * FROM scraper_runs WHERE id = ?", (run_id,)
    ).fetchone()
    conn.close()
    return row


def import_scraper_log_json(log_path):
    """Import entries from the legacy scraper_log.json into the scraper_runs table.

    Reads all entries from the JSON file, inserts any that don't already exist
    (checked by matching run_date + run_time), then returns the count imported.
    Safe to call multiple times — duplicates are skipped.
    """
    import json as _json
    import os as _os

    if not _os.path.exists(log_path):
        return 0

    try:
        with open(log_path, "r", encoding="utf-8") as fh:
            entries = _json.load(fh)
    except (_json.JSONDecodeError, OSError):
        return 0

    if not entries:
        return 0

    conn = _get_connection()
    imported = 0

    for entry in entries:
        timestamp = entry.get("timestamp", "")
        run_date = entry.get("date", timestamp[:10] if len(timestamp) >= 10 else "")
        run_time = timestamp[11:16] if len(timestamp) >= 16 else ""

        # Skip if already imported (match on date + time)
        existing = conn.execute(
            "SELECT id FROM scraper_runs WHERE run_date = ? AND run_time = ?",
            (run_date, run_time),
        ).fetchone()
        if existing:
            continue

        sources = entry.get("sources", [])
        sources_str = ", ".join(
            s["name"] for s in sources if isinstance(s, dict) and s.get("name")
        )
        total_found = sum(s.get("raw", 0) for s in sources if isinstance(s, dict))
        total_filtered = sum(s.get("filtered", 0) for s in sources if isinstance(s, dict))
        total_matches = sum(
            s.get("standard", 0) + s.get("quick_wins", 0)
            for s in sources if isinstance(s, dict)
        )
        total_errors = sum(s.get("parse_errors", 0) for s in sources if isinstance(s, dict))

        email = entry.get("email") or {}
        total_found += email.get("extracted", 0)
        total_filtered += email.get("filtered", 0)
        total_matches += email.get("standard", 0) + email.get("quick_wins", 0)

        conn.execute("""
            INSERT INTO scraper_runs
                (run_date, run_time, duration_seconds, profiles, sources,
                 total_found, total_filtered, total_rated, total_matches,
                 total_skipped, total_errors, error_details, source_details,
                 email_details, skip_categories, result_file)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            run_date,
            run_time,
            entry.get("duration_seconds"),
            None,
            sources_str,
            total_found,
            total_filtered,
            entry.get("total_rated", 0),
            total_matches,
            0,
            total_errors,
            _json.dumps(entry.get("errors", [])),
            _json.dumps(sources),
            _json.dumps(email),
            _json.dumps(entry.get("skip_categories", {})),
            entry.get("result_file"),
        ))
        imported += 1

    conn.commit()
    conn.close()
    return imported
