# ============================================================
# JobScoutAI — Analytics Dashboard blueprint route
# ============================================================

from flask import Blueprint, render_template

from tracker.database import get_all_applications, get_weighted_skip_tags
from tracker.helpers import (
    _compute_dashboard_data,
    _compute_proposal_stats,
    _compute_source_stats,
)

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/dashboard")
def dashboard():
    """Render the analytics dashboard with Chart.js visualisations."""
    d        = _compute_dashboard_data()
    all_apps = get_all_applications()
    stats    = {
        "source":   _compute_source_stats(all_apps),
        "proposal": _compute_proposal_stats(all_apps),
    }
    weighted_tags = get_weighted_skip_tags()
    return render_template(
        "dashboard.html",
        d             = d,
        stats         = stats,
        weighted_tags = weighted_tags,
        current_page  = "dashboard",
    )
