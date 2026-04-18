# ============================================================
# JobScoutAI — Shared APScheduler instance
#
# Imported by both tracker/app.py and tracker/helpers.py to
# avoid circular imports.
# ============================================================

from flask_apscheduler import APScheduler

scheduler = APScheduler()
