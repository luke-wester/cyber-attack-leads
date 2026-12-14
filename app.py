import hmac
import io
import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
from flask import Flask, redirect, render_template_string, request, send_file, url_for

from config import APP_PASSWORD, missing_required_keys
from modules.article_parser import (
    extract_company_from_article,
    generate_email_draft,
    score_breach_severity,
    summarize_breach,
)
from modules.contact_finder import find_ciso_linkedin
from modules.news_search import search_breach_articles

app = Flask(__name__)
EXECUTOR = ThreadPoolExecutor(max_workers=1)
JOBS = {}

RECENCY_MAP = {
    "Past 24 hours": "qdr:d",
    "Past 3 days": "cdr:1,2",
    "Past week": "qdr:w",
    "Past 2 weeks": "cdr:1,14",
    "Past month": "qdr:m",
    "Past 90 days": "cdr:1,90",
}

JOB_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  {% if status in ["queued", "running"] %}<meta http-equiv="refresh" content="4">{% endif %}
  <title>Cyber Attack Leads</title>
  <style>
    body { margin: 0; font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; color: #17202a; background: white; }
    main { width: min(760px, calc(100vw - 32px)); margin: 0 auto; padding: 56px 0; }
    h1 { margin: 0 0 10px; font-size: clamp(2rem, 5vw, 3.25rem); line-height: 1; }
    p { color: #667085; line-height: 1.55; }
    .panel { margin-top: 26px; padding: 18px; border: 1px solid #d7dde5; border-radius: 8px; background: #f6f8fb; }
    .bar { height: 8px; overflow: hidden; background: #d7dde5; border-radius: 999px; }
    .bar span { display: block; height: 100%; width: 38%; background: #0f766e; border-radius: inherit; animation: slide 1.2s infinite ease-in-out; }
    a, button { color: #075985; }
    @keyframes slide { 0% { transform: translateX(-100%); } 100% { transform: translateX(260%); } }
  </style>
</head>
<body>
  <main>
    <h1>Cyber Attack Leads</h1>
    <div class="panel">
      {% if status in ["queued", "running"] %}
        <div class="bar"><span></span></div>
        <p><strong>{{ status|title }}.</strong> Generating leads in the background. This page refreshes automatically.</p>
      {% elif status == "missing" %}
        <p>This job is no longer available. Start a new lead list.</p>
        <p><a href="/">Back to generator</a></p>
      {% endif %}
    </div>
  </main>
</body>
</html>
"""

PAGE_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Cyber Attack Leads</title>
  <style>
    :root {
      color-scheme: light;
      --ink: #17202a;
      --muted: #667085;
      --line: #d7dde5;
      --surface: #f6f8fb;
      --accent: #0f766e;
      --accent-dark: #115e59;
      --danger: #b42318;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--ink);
      background: #ffffff;
    }
    main {
      width: min(1120px, calc(100vw - 32px));
      margin: 0 auto;
      padding: 42px 0 56px;
    }
    header {
      display: flex;
      justify-content: space-between;
      gap: 24px;
      align-items: end;
      padding-bottom: 24px;
      border-bottom: 1px solid var(--line);
    }
    h1 { margin: 0 0 8px; font-size: clamp(2rem, 4vw, 3.5rem); line-height: 1; }
    p { margin: 0; color: var(--muted); line-height: 1.55; }
    form.controls {
      display: flex;
      flex-wrap: wrap;
      gap: 16px;
      align-items: end;
      padding: 24px 0;
    }
    label { display: grid; gap: 7px; font-weight: 700; font-size: 0.92rem; }
    select, input {
      min-width: 180px;
      min-height: 42px;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 9px 11px;
      font: inherit;
      background: white;
    }
    button, .download-link {
      min-height: 42px;
      border: 0;
      border-radius: 6px;
      padding: 10px 14px;
      font: inherit;
      font-weight: 800;
      color: white;
      background: var(--accent);
      cursor: pointer;
      text-decoration: none;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }
    button:hover, .download-link:hover { background: var(--accent-dark); }
    .alert {
      margin-top: 20px;
      padding: 14px 16px;
      border-radius: 6px;
      border: 1px solid #f1c8c4;
      color: var(--danger);
      background: #fff4f2;
      font-weight: 700;
    }
    .summary {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: center;
      padding: 18px 0;
      border-top: 1px solid var(--line);
    }
    .table-wrap { overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; }
    table { width: 100%; border-collapse: collapse; min-width: 900px; }
    th, td { padding: 11px 12px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
    th { background: var(--surface); font-size: 0.84rem; text-transform: uppercase; letter-spacing: 0.04em; }
    td { font-size: 0.92rem; }
    tr:last-child td { border-bottom: 0; }
    a { color: #075985; }
    .empty { padding: 24px; background: var(--surface); border-radius: 8px; color: var(--muted); }
    .busy { display: none; margin: 0 0 20px; color: var(--muted); font-weight: 700; }
    body.is-submitting .busy { display: block; }
    body.is-submitting button[type="submit"] { opacity: 0.7; cursor: progress; }
    @media (max-width: 720px) {
      header, .summary { display: grid; align-items: start; }
      form.controls { display: grid; }
      select, input, button { width: 100%; }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1>Cyber Attack Leads</h1>
        <p>Pick a target number of leads. The app scans recent cybersecurity attacks and provides company and contact information.</p>
      </div>
    </header>

    {% if error %}
      <div class="alert">{{ error }}</div>
    {% endif %}

    <form class="controls" method="post" action="/generate" onsubmit="document.body.classList.add('is-submitting'); this.querySelector('button[type=submit]').disabled = true;">
      <label>
        Time range
        <select name="recency">
          {% for label in recency_labels %}
            <option value="{{ label }}" {% if label == selected_recency %}selected{% endif %}>{{ label }}</option>
          {% endfor %}
        </select>
      </label>
      <label>
        Target lead count
        <input name="target_lead_count" type="number" min="1" max="25" value="{{ target_lead_count }}">
      </label>
      {% if password_required %}
      <label>
        Access password
        <input name="password" type="password" autocomplete="current-password" required>
      </label>
      {% endif %}
      <button type="submit">Generate lead list</button>
    </form>
    <p class="busy">Generating leads. The app may scan extra articles to hit your target.</p>

    {% if rows is not none %}
      <section class="summary">
        <p>{{ rows|length }} of {{ target_lead_count }} target lead{{ '' if target_lead_count == 1 else 's' }} generated.</p>
        {% if csv_text %}
          <form method="post" action="/download">
            <textarea name="csv_text" hidden>{{ csv_text }}</textarea>
            <button type="submit">Download CSV</button>
          </form>
        {% endif %}
      </section>

      {% if rows %}
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Article Title</th>
                <th>Publishing Outlet</th>
                <th>Publishing Date</th>
                <th>Company Mentioned</th>
                <th>CISO LinkedIn</th>
                <th>Severity Score</th>
                <th>Article Summary</th>
              </tr>
            </thead>
            <tbody>
              {% for row in rows %}
                <tr>
                  <td><a href="{{ row.article }}" target="_blank" rel="noreferrer">{{ row.article_title }}</a></td>
                  <td>{{ row.source }}</td>
                  <td>{{ row.date }}</td>
                  <td>{{ row.company }}</td>
                  <td>
                    {% if row.linkedin %}
                      <a href="{{ row.linkedin }}" target="_blank" rel="noreferrer">{{ row.name }}</a>
                    {% else %}
                      {{ row.name }}
                    {% endif %}
                  </td>
                  <td>{{ row.severity_score }}</td>
                  <td>{{ row.breach_summary }}</td>
                </tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      {% else %}
        <div class="empty">No leads found. Try a broader time range or fewer article filters.</div>
      {% endif %}
    {% endif %}
  </main>
</body>
</html>
"""


def clamp_target_lead_count(raw_value):
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        return 5
    return max(1, min(value, 25))


def generate_leads(recency_label, target_lead_count):
    scan_limit = min(max(target_lead_count * 4, 10), 50)
    articles = search_breach_articles(
        tbs=RECENCY_MAP.get(recency_label, RECENCY_MAP["Past 24 hours"]),
        num_results=scan_limit,
    )
    output = []

    for article in articles:
        url = article["url"]
        article_title = article.get("title", "Untitled article")
        source = article.get("source", "Unknown")
        date = article.get("date", "Unknown")

        company, full_text = extract_company_from_article(url)
        if not company or not full_text:
            continue

        breach_summary = summarize_breach(full_text)
        severity_score = score_breach_severity(breach_summary)
        people = find_ciso_linkedin(company)
        if not people:
            people = [{
                "name": "No matching CISO found",
                "title": "Security contact not found",
                "linkedin": "",
                "email": "Unknown",
                "contact_missing": True,
            }]

        for person in people[:1]:
            if person.get("contact_missing"):
                email_draft = "No verified CISO contact was found for this company."
            else:
                email_draft = generate_email_draft(
                    name=person.get("name", "there"),
                    title=person.get("title", ""),
                    company=company,
                    breach_summary=breach_summary,
                    source=source,
                    date=date,
                )
            person.update({
                "article_title": article_title,
                "company": company,
                "article": url,
                "source": source,
                "date": date,
                "summary": full_text[:300],
                "breach_summary": breach_summary,
                "severity_score": severity_score,
                "fortune_500": "TBD",
                "email_draft": email_draft,
            })
            output.append(person)
            if len(output) >= target_lead_count:
                return output

    return output


def rows_to_csv(rows):
    if not rows:
        return ""
    df = pd.DataFrame(rows)
    df.drop_duplicates(subset=["company", "name", "linkedin"], inplace=True)
    df.sort_values(by=["severity_score"], ascending=False, inplace=True)
    return df.to_csv(index=False)


def render_page(error=None, rows=None, csv_text="", selected_recency="Past 24 hours", target_lead_count=5):
    return render_template_string(
        PAGE_TEMPLATE,
        error=error,
        rows=rows,
        csv_text=csv_text,
        selected_recency=selected_recency,
        target_lead_count=target_lead_count,
        recency_labels=list(RECENCY_MAP.keys()),
        password_required=bool(APP_PASSWORD),
    )


@app.get("/")
def index():
    return render_page()


def run_job(job_id, recency_label, target_lead_count):
    JOBS[job_id]["status"] = "running"
    try:
        rows = generate_leads(recency_label, target_lead_count)
        JOBS[job_id].update({
            "status": "complete",
            "rows": rows,
            "csv_text": rows_to_csv(rows),
        })
    except Exception as exc:
        app.logger.exception("Lead generation failed")
        JOBS[job_id].update({
            "status": "error",
            "error": str(exc),
        })


@app.get("/generate")
def generate_get():
    return redirect(url_for("index"), code=303)


@app.post("/generate")
def generate():
    missing_keys = missing_required_keys()
    recency_label = request.form.get("recency", "Past 24 hours")
    target_lead_count = clamp_target_lead_count(request.form.get("target_lead_count"))

    if APP_PASSWORD and not hmac.compare_digest(request.form.get("password", ""), APP_PASSWORD):
        return render_page(
            error="Wrong access password. Ask Luke for access.",
            selected_recency=recency_label,
            target_lead_count=target_lead_count,
        ), 401

    if missing_keys:
        return render_page(
            error="Missing required environment variables: " + ", ".join(missing_keys),
            selected_recency=recency_label,
            target_lead_count=target_lead_count,
        ), 500

    job_id = uuid.uuid4().hex
    JOBS[job_id] = {
        "status": "queued",
        "rows": [],
        "csv_text": "",
        "error": "",
        "selected_recency": recency_label,
        "target_lead_count": target_lead_count,
    }
    EXECUTOR.submit(run_job, job_id, recency_label, target_lead_count)
    return redirect(url_for("job_status", job_id=job_id), code=303)


@app.get("/jobs/<job_id>")
def job_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return render_template_string(JOB_TEMPLATE, status="missing"), 404

    if job["status"] in {"queued", "running"}:
        return render_template_string(JOB_TEMPLATE, status=job["status"])

    if job["status"] == "error":
        return render_page(
            error="Lead generation failed: " + job.get("error", "Unknown error"),
            selected_recency=job.get("selected_recency", "Past 24 hours"),
            target_lead_count=job.get("target_lead_count", 5),
        ), 500

    return render_page(
        rows=job.get("rows", []),
        csv_text=job.get("csv_text", ""),
        selected_recency=job.get("selected_recency", "Past 24 hours"),
        target_lead_count=job.get("target_lead_count", 5),
    )


@app.post("/download")
def download():
    csv_text = request.form.get("csv_text", "")
    buffer = io.BytesIO(csv_text.encode("utf-8"))
    return send_file(
        buffer,
        mimetype="text/csv",
        as_attachment=True,
        download_name="cyber-attack-leads.csv",
    )


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)
