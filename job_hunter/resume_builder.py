# ============================================================
# JobScoutAI — AI Resume Builder
#
# Generates a tailored one-page HTML resume for a specific job
# posting using Claude Sonnet.  Source material comes from:
#   - config/resume_content.txt  (full bullet point library)
#   - config/profile.json        (skills, preferences)
#
# Entry point: build_tailored_resume(job_title, job_description, company_name="")
# Returns: (html_string, filename) or raises RuntimeError on failure
# ============================================================

import json
import os
import re
from datetime import datetime

import anthropic

_RESUME_CONTENT_PATH = os.path.join("config", "resume_content.txt")
_PROFILE_PATH        = os.path.join("config", "profile.json")
_OUTPUT_DIR          = os.path.join("data",   "resumes")
_MODEL               = "claude-sonnet-4-6"
_MAX_TOKENS          = 4000


# -- HTML template --------------------------------------------------------
# The AI fills in the content sections; layout is fixed for one-page print.

_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Resume – {candidate_name}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{
    font-family: Arial, Helvetica, sans-serif;
    font-size: 10.5pt;
    line-height: 1.35;
    color: #222;
    background: #fff;
  }}
  .page {{
    max-width: 8.5in;
    margin: 0 auto;
    padding: 0.5in;
  }}
  /* --- Header --- */
  .header {{ text-align: center; margin-bottom: 10px; }}
  .name {{
    font-size: 14pt;
    font-weight: bold;
    letter-spacing: 0.5px;
    color: #222;
    margin-bottom: 2px;
  }}
  .contact {{
    font-size: 9.5pt;
    color: #555;
  }}
  .contact span {{ margin: 0 4px; }}
  /* --- Sections --- */
  .section {{ margin-bottom: 8px; }}
  .section-title {{
    font-size: 10pt;
    font-weight: bold;
    text-transform: uppercase;
    color: #2B5797;
    letter-spacing: 0.8px;
    border-bottom: 1px solid #2B5797;
    padding-bottom: 2px;
    margin-bottom: 5px;
  }}
  /* --- Experience entries --- */
  .job {{ margin-bottom: 6px; }}
  .job-header {{ display: flex; justify-content: space-between; align-items: baseline; }}
  .job-title {{ font-weight: bold; font-size: 10.5pt; color: #222; }}
  .job-meta {{ font-size: 9.5pt; color: #666; }}
  .job-company {{ font-size: 9.5pt; color: #666; margin-bottom: 2px; }}
  ul.bullets {{
    list-style-type: disc;
    margin-left: 18px;
    margin-top: 2px;
  }}
  ul.bullets li {{
    margin-bottom: 1px;
    font-size: 10pt;
  }}
  /* --- Skills --- */
  .skills-line {{ margin-bottom: 2px; font-size: 10pt; }}
  .skills-line strong {{ color: #222; }}
  /* --- Education --- */
  .edu-line {{ font-size: 10pt; }}
  /* --- Print --- */
  @media print {{
    body {{ margin: 0; padding: 0; }}
    .page {{ max-width: 100%; padding: 0.5in; }}
    * {{ font-size: 10pt !important; }}
    .name {{ font-size: 14pt !important; }}
    .section-title {{ font-size: 10pt !important; }}
  }}
</style>
</head>
<body>
<div class="page">

<div class="header">
  <div class="name">{candidate_name}</div>
  <div class="contact">{location} <span>&bull;</span> {email} <span>&bull;</span> {phone}</div>
</div>

{body_html}

</div>
</body>
</html>"""


def _load_resume_content():
    """Load the base resume text from config/resume_content.txt."""
    try:
        with open(_RESUME_CONTENT_PATH, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except FileNotFoundError:
        return "(no resume_content.txt found — please create config/resume_content.txt)"


def _load_profile():
    """Load profile.json and return a dict, or empty dict on failure."""
    try:
        with open(_PROFILE_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _build_prompt(job_title, job_description, company_name, resume_content, profile):
    """Build the Claude prompt for tailored resume generation."""
    primary_skills   = ", ".join(profile.get("primary_skills",   []))
    secondary_skills = ", ".join(profile.get("secondary_skills", []))
    learning_interest = ", ".join(profile.get("learning_interest", []))

    company_line = f" at {company_name}" if company_name else ""

    learning_block = ""
    if learning_interest:
        learning_block = f"""
SKILLS THE CANDIDATE IS WILLING TO LEARN (mention as "eager to learn" ONLY, NEVER as current skills):
{learning_interest}
"""

    return f"""You are generating the BODY CONTENT of an HTML resume for a specific job application.

The header (name, contact info) and the HTML wrapper are already handled. You must return
ONLY the inner HTML sections described below. Do NOT include <!DOCTYPE>, <html>, <head>,
<body>, or any wrapper — just the section divs.

CRITICAL RULES — VIOLATION OF ANY RULE MAKES THE RESUME UNUSABLE:

1. NEVER list a tool or software the candidate hasn't used.
   If the job requires QuickBooks and the candidate hasn't used it: DO NOT WRITE
   "QuickBooks (familiar)" or "exposure to QuickBooks".
   Instead write NOTHING about QuickBooks. Omit it completely.

2. ONLY use skills, tools, and experience that appear in the RESUME CONTENT LIBRARY below
   or in the CANDIDATE PROFILE SKILLS lists.
   If it's not in the library or profile, it CANNOT appear on the resume.

3. If the job requires skills the candidate lacks, compensate by:
   - Emphasizing transferable skills that ARE in the profile
   - Adding "Comfortable learning new systems with a short ramp period" in the summary
   - NEVER inventing experience

4. Cross-check: every tool name mentioned in the resume MUST exist in the candidate's
   profile or content library. QuickBooks, Power BI, Tableau, SAP, Salesforce — if these
   aren't in the candidate's skills, they MUST NOT appear anywhere in the output.

TARGET POSITION: {job_title}{company_line}

JOB DESCRIPTION:
{job_description}

CANDIDATE PROFILE SKILLS:
Primary: {primary_skills}
Secondary: {secondary_skills}
{learning_block}
FULL RESUME CONTENT LIBRARY (select and tailor from this — this is the ONLY source of truth):
{resume_content}

STRICT FORMAT — return exactly these sections in this order:

1. PROFESSIONAL SUMMARY section:
<div class="section">
  <div class="section-title">Professional Summary</div>
  <p>2-3 sentences connecting the candidate's actual experience to this specific role.
     Mention the target role naturally. Do NOT start with "I" — write in third person implied
     (e.g. "Results-driven analyst with..." not "I am an analyst...").</p>
</div>

2. PROFESSIONAL EXPERIENCE section:
   Use every job listed in the EXPERIENCE section of the resume content library above,
   in the same order. Keep the exact job title, employer, location, and dates as written.
   For each job, select up to 4 bullets most relevant to THIS job and rephrase them
   to emphasize matching skills. Do NOT invent jobs or swap the order.

   Use this HTML structure for each job:
   <div class="job">
     <div class="job-header">
       <span class="job-title">Job Title</span>
       <span class="job-meta">Dates</span>
     </div>
     <div class="job-company">Company &bull; Location</div>
     <ul class="bullets">
       <li>Bullet point</li>
     </ul>
   </div>

   Wrap all jobs in: <div class="section"><div class="section-title">Professional Experience</div>...</div>

3. RELEVANT SKILLS section — 3-4 categories as plain text, comma-separated:
<div class="section">
  <div class="section-title">Relevant Skills</div>
  <div class="skills-line"><strong>Category:</strong> skill1, skill2, skill3</div>
  ...
</div>

   Categories should reflect what THIS job needs (e.g. "Financial Systems", "Data & Automation",
   "Analysis & Reporting", "Tools & Software"). If the job mentions specific tools the candidate
   has used, include them. NEVER include tools not in the profile.

4. EDUCATION section:
<div class="section">
  <div class="section-title">Education</div>
  <div class="edu-line">Bachelor of Arts in Economics &bull; University of Gdansk, Poland &bull; 2011</div>
</div>

ADDITIONAL RULES:
- NEVER fabricate experience, skills, or accomplishments. Only rephrase existing bullets.
- NEVER include a "Technical Projects" section unless the job explicitly emphasizes
  software development, programming, or automation engineering as primary duties.
- Must fit ONE printed page. Fewer bullets is better than overflow.
- Do NOT use any heading like "Applying for:" — that wastes space.
- Do NOT use skill tags, badges, or colored boxes — just plain text.
- Return ONLY the HTML div sections. No markdown, no code fences, no explanation."""


def build_tailored_resume(job_title, job_description, company_name=""):
    """Generate a tailored one-page HTML resume for a specific job posting.

    Calls Claude Sonnet with the base resume content and job details.
    Saves the output to data/resumes/ and returns (html_string, filename).

    Raises RuntimeError if the API call fails.
    """
    resume_content = _load_resume_content()
    profile        = _load_profile()
    prompt         = _build_prompt(job_title, job_description, company_name,
                                   resume_content, profile)

    client = anthropic.Anthropic()
    try:
        response = client.messages.create(
            model=_MODEL,
            max_tokens=_MAX_TOKENS,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as exc:
        raise RuntimeError(f"Claude API error: {exc}") from exc

    body_html = response.content[0].text.strip()

    # Strip accidental code fences if Claude wraps the HTML
    body_html = re.sub(r"^```(?:html)?\s*", "", body_html, flags=re.IGNORECASE)
    body_html = re.sub(r"\s*```$",          "", body_html)
    body_html = body_html.strip()

    # Assemble full HTML document using profile contact info
    html = _HTML_TEMPLATE.format(
        candidate_name=profile.get("contact_name", "").upper() or "CANDIDATE NAME",
        location=profile.get("contact_location", "") or "Location",
        email=profile.get("contact_email", "") or "email@example.com",
        phone=profile.get("contact_phone", "") or "",
        body_html=body_html,
    )

    # Save to disk
    os.makedirs(_OUTPUT_DIR, exist_ok=True)
    safe_title = re.sub(r"[^\w\s-]", "", job_title).strip().replace(" ", "_")[:40]
    timestamp  = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename   = f"resume_{safe_title}_{timestamp}.html"
    filepath   = os.path.join(_OUTPUT_DIR, filename)
    with open(filepath, "w", encoding="utf-8") as fh:
        fh.write(html)

    print(f"  [Resume] Saved to {filepath}")
    return html, filename
