# ============================================================
# JobScoutAI — Application Tracker Web UI
#
# Minimal entry point: registers Flask Blueprints and starts
# the APScheduler. All route logic lives in tracker/routes/.
#
# Entry point:  python -m tracker.app
# Dependencies: Flask, Flask-APScheduler, tracker/database.py
# ============================================================

import os
from datetime import date

from dotenv import load_dotenv
from flask import Flask, render_template_string

from tracker.database import init_db, get_all_applications
from tracker.scheduler import scheduler
from tracker.helpers import _setup_scheduler, _compute_stats, _compute_dashboard_data, _get_available_jobs

from tracker.routes.tracker_routes  import tracker_bp
from tracker.routes.settings_routes import settings_bp
from tracker.routes.control_routes  import control_bp
from tracker.routes.dashboard_routes import dashboard_bp
from tracker.routes.api_routes       import api_bp

load_dotenv()

app = Flask(__name__, template_folder="templates")
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "rtf-tracker-session-key")

# ── Register blueprints ──────────────────────────────────────
app.register_blueprint(tracker_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(control_bp)
app.register_blueprint(dashboard_bp)
app.register_blueprint(api_bp)

# ── APScheduler ──────────────────────────────────────────────
scheduler.init_app(app)

# ─────────────────────────────────────────────────────────────
# Demo showcase page — mobile-optimised read-only summary
# ─────────────────────────────────────────────────────────────
_DEMO_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>JobScoutAI — Demo</title>
  {% if dashboard.scraper_daily %}
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
  {% endif %}
  <style>
    :root {
      --bg:           #0f1117;
      --card:         #1e2130;
      --card2:        #252840;
      --border:       #2e3250;
      --text:         #e8eaf6;
      --text-muted:   #8b8fa8;
      --accent:       #5c7cfa;
      --green:        #27ae60;
      --orange:       #e67e22;
      --red:          #e74c3c;
      --yellow:       #f5c342;
    }
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
      font-size: 14px;
      line-height: 1.5;
      padding: 16px 12px 40px;
      max-width: 420px;
      margin: 0 auto;
    }

    /* ── Header ── */
    .demo-header { text-align: center; padding: 24px 0 20px; }
    .demo-header h1 { font-size: 22px; font-weight: 700; color: var(--text); }
    .demo-header .sub { font-size: 12px; color: var(--text-muted); margin-top: 4px; }
    .demo-header .demo-date { font-size: 11px; color: var(--text-muted); margin-top: 8px; }

    /* ── Section headings ── */
    .section-label {
      font-size: 10px;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: .1em;
      margin: 24px 0 10px;
    }

    /* ── Hero stat grid ── */
    .hero-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    .hero-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px 14px;
      text-align: center;
      min-height: 44px;
    }
    .hero-val {
      font-size: 36px;
      font-weight: 700;
      line-height: 1;
    }
    .hero-val.blue   { color: var(--accent); }
    .hero-val.orange { color: var(--orange); }
    .hero-val.red    { color: var(--red); }
    .hero-val.green  { color: var(--green); }
    .hero-label {
      font-size: 11px;
      color: var(--text-muted);
      margin-top: 6px;
    }

    /* ── Pipeline steps ── */
    .pipeline {
      position: relative;
      padding-left: 20px;
    }
    .pipeline::before {
      content: '';
      position: absolute;
      left: 7px;
      top: 12px;
      bottom: 12px;
      width: 2px;
      background: var(--border);
    }
    .step-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 10px;
      position: relative;
      opacity: 0;
      transform: translateY(12px);
      animation: fadeInUp 0.35s ease forwards;
    }
    .step-card:nth-child(1) { border-left: 3px solid #5c7cfa; animation-delay: 0.05s; }
    .step-card:nth-child(2) { border-left: 3px solid #9b59b6; animation-delay: 0.15s; }
    .step-card:nth-child(3) { border-left: 3px solid #27ae60; animation-delay: 0.25s; }
    .step-card:nth-child(4) { border-left: 3px solid #e67e22; animation-delay: 0.35s; }
    .step-card:last-child   { margin-bottom: 0; }
    .step-title { font-size: 13px; font-weight: 600; color: var(--text); }
    .step-desc  { font-size: 12px; color: var(--text-muted); margin-top: 2px; }
    @keyframes fadeInUp {
      to { opacity: 1; transform: translateY(0); }
    }

    /* ── Job cards ── */
    .job-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 8px;
      min-height: 44px;
    }
    .job-card:last-child { margin-bottom: 0; }
    .job-title {
      font-size: 13px;
      font-weight: 600;
      color: var(--text);
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }
    .job-meta { display: flex; gap: 6px; align-items: center; margin-top: 6px; flex-wrap: wrap; }
    .pill {
      font-size: 10px;
      padding: 2px 8px;
      border-radius: 10px;
      background: var(--card2);
      color: var(--text-muted);
      border: 1px solid var(--border);
    }
    .score-badge {
      font-size: 11px;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 10px;
    }
    .score-high  { background: rgba(39,174,96,.2);  color: #27ae60; }
    .score-mid   { background: rgba(245,195,66,.15); color: #f5c342; }
    .score-low   { background: rgba(231,76,60,.15);  color: #e74c3c; }
    .empty-state { font-size: 13px; color: var(--text-muted); padding: 16px 0; text-align: center; }

    /* ── Chart ── */
    .chart-wrap {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 14px;
    }
    .chart-wrap canvas { max-height: 180px; }

    /* ── Scraper control ── */
    .ctrl-card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px 14px;
    }
    .ctrl-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .run-btn {
      background: var(--accent);
      color: #fff;
      border: none;
      border-radius: 6px;
      padding: 10px 20px;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      min-height: 44px;
      transition: opacity .15s;
      flex: 1;
    }
    .run-btn:disabled { opacity: .5; cursor: not-allowed; }
    .status-badge {
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 10px;
      white-space: nowrap;
    }
    .status-idle      { background: var(--card2); color: var(--text-muted); }
    .status-running   { background: rgba(92,124,250,.2); color: var(--accent); }
    .status-completed { background: rgba(39,174,96,.2); color: #27ae60; }
    .status-error     { background: rgba(231,76,60,.15); color: #e74c3c; }
    .dots::after {
      content: '...';
      animation: dotPulse 1.2s steps(3, end) infinite;
    }
    @keyframes dotPulse {
      0%   { content: '.'; }
      33%  { content: '..'; }
      66%  { content: '...'; }
    }

    /* ── Tech stack footer ── */
    .tech-row {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
      padding-bottom: 4px;
      scrollbar-width: none;
    }
    .tech-row::-webkit-scrollbar { display: none; }
    .tech-pill {
      font-size: 11px;
      padding: 4px 10px;
      border-radius: 10px;
      background: var(--card2);
      color: var(--text-muted);
      border: 1px solid var(--border);
      white-space: nowrap;
      flex-shrink: 0;
    }
    .footer-credit {
      font-size: 11px;
      color: var(--text-muted);
      text-align: center;
      margin-top: 12px;
    }
  </style>
</head>
<body>

<!-- ── Header ── -->
<div class="demo-header">
  <h1>JobScoutAI</h1>
  <div class="sub">AI-Powered Job Hunting Agent</div>
  <div class="demo-date">{{ today }}</div>
</div>

<!-- ── Hero Stats ── -->
<div class="section-label">Live Stats</div>
<div class="hero-grid">
  <div class="hero-card">
    <div class="hero-val blue">{{ stats.total }}</div>
    <div class="hero-label">Total Sent</div>
  </div>
  <div class="hero-card">
    <div class="hero-val orange">{{ stats.in_progress }}</div>
    <div class="hero-label">In Progress</div>
  </div>
  <div class="hero-card">
    <div class="hero-val red">{{ stats.followup_due }}</div>
    <div class="hero-label">Follow-ups Due</div>
  </div>
  <div class="hero-card">
    <div class="hero-val green">{{ stats.won }}</div>
    <div class="hero-label">Won</div>
  </div>
</div>

<!-- ── Pipeline ── -->
<div class="section-label">The Pipeline</div>
<div class="pipeline">
  <div class="step-card">
    <div class="step-title">&#128269; Scrape</div>
    <div class="step-desc">6 job boards scanned automatically</div>
  </div>
  <div class="step-card">
    <div class="step-title">&#129504; AI Filter</div>
    <div class="step-desc">Claude rates each job 1&ndash;10 against my skills</div>
  </div>
  <div class="step-card">
    <div class="step-title">&#9993; Notify</div>
    <div class="step-desc">Daily briefing email with top matches</div>
  </div>
  <div class="step-card">
    <div class="step-title">&#128202; Track</div>
    <div class="step-desc">CRM tracks proposals, follow-ups, wins</div>
  </div>
</div>

<!-- ── Latest AI-Rated Jobs ── -->
<div class="section-label">Latest AI-Rated Jobs</div>
{% if available_jobs %}
  {% for job in available_jobs[:5] %}
  <div class="job-card">
    <div class="job-title">{{ job.title or "Untitled" }}</div>
    <div class="job-meta">
      {% if job.source %}<span class="pill">{{ job.source }}</span>{% endif %}
      {% if job.score is not none %}
        {% if job.score >= 8 %}
          <span class="score-badge score-high">&#9733; {{ job.score }}</span>
        {% elif job.score >= 6 %}
          <span class="score-badge score-mid">&#9733; {{ job.score }}</span>
        {% else %}
          <span class="score-badge score-low">&#9733; {{ job.score }}</span>
        {% endif %}
      {% endif %}
      {% if job.budget %}
        <span class="pill">${{ "%.0f"|format(job.budget) }}{% if job.is_hourly %}/hr{% endif %}</span>
      {% elif job.budget_text and job.budget_text != "Not specified" %}
        <span class="pill">{{ job.budget_text }}</span>
      {% endif %}
    </div>
  </div>
  {% endfor %}
{% else %}
  <div class="empty-state">No jobs scraped yet.</div>
{% endif %}

<!-- ── Scraper Activity Chart ── -->
<div class="section-label">Scraper Activity</div>
{% if dashboard.scraper_daily %}
<div class="chart-wrap">
  <canvas id="scraperChart"></canvas>
</div>
<script>
(function() {
  var d = {{ dashboard.scraper_daily | tojson }};
  new Chart(document.getElementById("scraperChart"), {
    type: "line",
    data: {
      labels: d.labels,
      datasets: [
        { label: "Total", data: d.total, borderColor: "#8b8fa8", backgroundColor: "transparent",
          borderWidth: 1.5, pointRadius: 2, tension: 0.3 },
        { label: "Standard (7+)", data: d.standard, borderColor: "#5c7cfa", backgroundColor: "transparent",
          borderWidth: 2, pointRadius: 2, tension: 0.3 },
        { label: "Quick Wins", data: d.quick_wins, borderColor: "#27ae60", backgroundColor: "transparent",
          borderWidth: 2, pointRadius: 2, tension: 0.3 },
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: true,
      plugins: {
        legend: { labels: { color: "#8b8fa8", font: { size: 10 }, boxWidth: 12, padding: 8 } }
      },
      scales: {
        x: { ticks: { color: "#8b8fa8", font: { size: 10 }, maxRotation: 45 },
             grid: { color: "#2e3250" } },
        y: { ticks: { color: "#8b8fa8", font: { size: 10 } },
             grid: { color: "#2e3250" }, beginAtZero: true }
      }
    }
  });
})();
</script>
{% else %}
<div class="empty-state">No scraper activity data yet.</div>
{% endif %}

<!-- ── Scraper Control ── -->
<div class="section-label">Scraper Control</div>
<div class="ctrl-card">
  <div class="ctrl-row">
    <button class="run-btn" id="runBtn" onclick="startScraper()">&#9654; Run Scraper</button>
    <span class="status-badge status-idle" id="scraperStatus">Idle</span>
  </div>
</div>
<script>
var _pollTimer = null;

function _setStatus(status, label) {
  var el = document.getElementById("scraperStatus");
  el.className = "status-badge status-" + status;
  if (status === "running") {
    el.innerHTML = label + '<span class="dots"></span>';
  } else {
    el.textContent = label;
  }
  document.getElementById("runBtn").disabled = (status === "running");
}

function _poll() {
  fetch("/api/scraper/status")
    .then(function(r) { return r.json(); })
    .then(function(s) {
      if (s.running) {
        _setStatus("running", "Running");
        if (!_pollTimer) { _pollTimer = setInterval(_poll, 5000); }
      } else if (s.status === "completed") {
        _setStatus("completed", "Completed");
        clearInterval(_pollTimer); _pollTimer = null;
      } else if (s.status === "error") {
        _setStatus("error", "Error");
        clearInterval(_pollTimer); _pollTimer = null;
      } else {
        _setStatus("idle", "Idle");
        clearInterval(_pollTimer); _pollTimer = null;
      }
    })
    .catch(function() {});
}

function startScraper() {
  fetch("/api/scraper/start", { method: "POST" })
    .then(function(r) {
      if (r.status === 409) {
        _setStatus("running", "Running");
        if (!_pollTimer) { _pollTimer = setInterval(_poll, 5000); }
        return;
      }
      if (!r.ok) {
        return r.json().then(function(b) { _setStatus("error", "Error: " + (b.error || r.status)); });
      }
      _setStatus("running", "Running");
      if (!_pollTimer) { _pollTimer = setInterval(_poll, 5000); }
    })
    .catch(function(err) { _setStatus("error", "Error"); });
}

// Check on page load if already running
_poll();
</script>

<!-- ── Skills in Demand ── -->
{% if dashboard.skills_demand %}
<div class="section-label">Top Skills in Demand</div>
<div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:4px">
  {% for s in dashboard.skills_demand.top_skills %}
  <span style="padding:4px 12px; border-radius:12px; font-size:11px; background:#1e2130; border:1px solid #2e3250; color:#8b8fa8; white-space:nowrap">
    {{ s.name }} <strong style="color:#5c7cfa">{{ s.count }}</strong>
  </span>
  {% endfor %}
</div>
<p style="font-size:11px; color:var(--text-muted); margin-top:6px; margin-bottom:0">From {{ dashboard.skills_demand.labels | length }} scraper run{% if dashboard.skills_demand.labels | length != 1 %}s{% endif %}</p>
{% endif %}

<!-- ── Tech Stack ── -->
<div class="section-label">Tech Stack</div>
<div class="tech-row">
  <span class="tech-pill">Python</span>
  <span class="tech-pill">Flask</span>
  <span class="tech-pill">SQLite</span>
  <span class="tech-pill">Selenium</span>
  <span class="tech-pill">Claude AI</span>
  <span class="tech-pill">BeautifulSoup</span>
  <span class="tech-pill">Chart.js</span>
  <span class="tech-pill">ScraperAPI</span>
</div>
<div class="footer-credit">Built with JobScoutAI</div>

</body>
</html>"""


@app.route("/demo")
def demo():
    """Mobile-optimized demo showcase — read-only summary."""
    rows = get_all_applications()
    today_str = str(date.today())
    stats = _compute_stats(rows, today_str)
    dashboard = _compute_dashboard_data()
    available_jobs = _get_available_jobs()
    return render_template_string(
        _DEMO_TEMPLATE,
        stats=stats,
        dashboard=dashboard,
        available_jobs=available_jobs,
        today=today_str,
    )


# ── Entry point ──────────────────────────────────────────────
if __name__ == "__main__":
    init_db()
    if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        scheduler.start()
        _setup_scheduler()
    print("Application tracker running at http://localhost:5001")
    app.run(host="0.0.0.0", port=5001, debug=False)
