import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import gspread
from flask import Flask, render_template_string, request, send_from_directory, url_for
from google.oauth2.service_account import Credentials

from followup_summary import generate_summary_report, save_csv, save_image


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "web_reports"
OUTPUT_DIR.mkdir(exist_ok=True)
SCRIPT_TIMEOUT_SECONDS = 300
SHEET_REPORT_CONFIGS = [
    ("Morning", "Morning Baseline Report"),
    ("Evening", "Evening Audit Report"),
    ("Report", "Transition Summary Report"),
]
MORNING_PASSWORD = "Edify@2026"

app = Flask(__name__)


PAGE_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Follow-up Report</title>
    <style>
        :root {
            --bg: #f5f7fb;
            --card: #ffffff;
            --line: #d7dce5;
            --text: #1f2937;
            --muted: #667085;
            --primary: #2563eb;
            --header: #dbe5f1;
            --subheader: #f3f4f6;
            --subtotal: #fce4d6;
            --grand: #d9e2f3;
            --warning: #fff7d6;
            --error: #fde2e2;
            --success: #dcfce7;
        }

        * { box-sizing: border-box; }
        body {
            margin: 0;
            font-family: Arial, sans-serif;
            background: var(--bg);
            color: var(--text);
        }

        .page {
            max-width: 1400px;
            margin: 0 auto;
            padding: 24px;
        }

        .hero {
            background: linear-gradient(135deg, #1d4ed8, #2563eb);
            color: #fff;
            border-radius: 18px;
            padding: 24px;
            box-shadow: 0 10px 30px rgba(37, 99, 235, 0.18);
        }

        .hero h1 {
            margin: 0 0 8px;
            font-size: 28px;
        }

        .hero p {
            margin: 0;
            font-size: 15px;
            opacity: 0.92;
        }

        .controls, .panel {
            background: var(--card);
            border: 1px solid var(--line);
            border-radius: 16px;
            padding: 18px;
            margin-top: 18px;
            box-shadow: 0 8px 24px rgba(15, 23, 42, 0.05);
        }

        .form-row {
            display: flex;
            gap: 12px;
            align-items: end;
            flex-wrap: wrap;
        }

        .button-row {
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
            margin-top: 14px;
        }

        .field {
            display: flex;
            flex-direction: column;
            gap: 8px;
            min-width: 220px;
        }

        label {
            font-weight: 700;
            font-size: 14px;
        }

        input[type="date"] {
            padding: 12px 14px;
            border-radius: 10px;
            border: 1px solid var(--line);
            font-size: 15px;
            background: #fff;
        }

        button, .button-link {
            border: 0;
            background: var(--primary);
            color: #fff;
            padding: 12px 16px;
            border-radius: 10px;
            font-size: 14px;
            font-weight: 700;
            text-decoration: none;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            justify-content: center;
        }

        .button-link.secondary {
            background: #0f766e;
        }

        .button-link.ghost {
            background: #475467;
        }

        .button-link.warning,
        button.warning {
            background: #b45309;
        }

        .button-link.dark,
        button.dark {
            background: #334155;
        }

        .stats {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 12px;
            margin-top: 18px;
        }

        .stat {
            background: var(--card);
            border: 1px solid var(--line);
            border-radius: 14px;
            padding: 16px;
        }

        .stat .label {
            color: var(--muted);
            font-size: 13px;
            margin-bottom: 8px;
        }

        .stat .value {
            font-size: 28px;
            font-weight: 700;
        }

        .message {
            border-radius: 12px;
            padding: 14px 16px;
            margin-top: 14px;
            font-size: 14px;
        }

        .message.warning {
            background: var(--warning);
            border: 1px solid #ead48a;
        }

        .message.error {
            background: var(--error);
            border: 1px solid #efb1b1;
        }

        .message.success {
            background: var(--success);
            border: 1px solid #86d19d;
        }

        .actions {
            display: flex;
            gap: 10px;
            flex-wrap: wrap;
            margin-top: 16px;
        }

        .table-wrap {
            overflow: auto;
            border: 1px solid var(--line);
            border-radius: 14px;
            background: #fff;
        }

        table {
            width: 100%;
            border-collapse: collapse;
            min-width: 1100px;
        }

        th, td {
            border: 1px solid var(--line);
            padding: 10px 12px;
            font-size: 14px;
        }

        thead th {
            position: sticky;
            top: 0;
            z-index: 1;
        }

        thead tr:first-child th {
            background: var(--header);
        }

        thead tr:nth-child(2) th {
            background: var(--subheader);
        }

        tbody tr:nth-child(odd) td {
            background: #fff;
        }

        tbody tr:nth-child(even) td {
            background: #fcf6f2;
        }

        tbody tr.subtotal td {
            background: var(--subtotal);
            font-weight: 700;
        }

        tbody tr.grand-total td {
            background: var(--grand);
            font-weight: 700;
        }

        th:first-child, th:nth-child(2), td:first-child, td:nth-child(2) {
            text-align: left;
        }

        td {
            text-align: center;
        }

        .preview-image {
            max-width: 100%;
            display: block;
            border: 1px solid var(--line);
            border-radius: 14px;
            background: #fff;
        }

        .footer-note {
            margin-top: 12px;
            color: var(--muted);
            font-size: 13px;
        }

        .log-box {
            margin-top: 16px;
            background: #0f172a;
            color: #e2e8f0;
            border-radius: 14px;
            padding: 16px;
            overflow: auto;
            font-size: 13px;
            line-height: 1.5;
            white-space: pre-wrap;
        }

        .section-title {
            margin: 0 0 8px;
            font-size: 20px;
        }

        .report-section {
            margin-top: 18px;
            padding-top: 18px;
            border-top: 1px solid var(--line);
        }

        .report-section:first-of-type {
            margin-top: 0;
            padding-top: 0;
            border-top: 0;
        }

        .report-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            flex-wrap: wrap;
            margin-bottom: 12px;
        }

        .report-meta {
            color: var(--muted);
            font-size: 13px;
        }
    </style>
</head>
<body>
    <div class="page">
        <section class="hero">
            <h1>Next Follow-up Report</h1>
            <p>Choose a follow-up date and instantly view the Zoho report grouped by Course Owner and Edify Course.</p>
        </section>

        <section class="controls">
            <form method="get" class="form-row">
                <div class="field">
                    <label for="date">Follow-up Date</label>
                    <input id="date" name="date" type="date" value="{{ selected_date }}" required>
                </div>
                <button type="submit">Generate Report</button>
            </form>

            {% if error %}
                <div class="message error">{{ error }}</div>
            {% endif %}

            {% if report and report.warnings %}
                {% for warning in report.warnings %}
                    <div class="message warning">{{ warning }}</div>
                {% endfor %}
            {% endif %}
        </section>

        <section class="panel">
            <h2 class="section-title">Daily Operations</h2>
            <div class="footer-note" style="margin-top: 0;">
                Run the existing baseline and audit scripts directly from the interface. Morning should be run before Evening.
            </div>
            <form method="post">
                <input type="hidden" name="date" value="{{ selected_date }}">
                <div class="button-row">
                    <button type="submit" name="action" value="morning">Run Morning Report</button>
                    <button
                        id="evening_button"
                        type="submit"
                        name="action"
                        value="evening"
                        class="warning"
                        {% if not last_morning_timestamp %}disabled{% endif %}
                        title="{% if not last_morning_timestamp %}Run Morning first to enable Evening{% else %}Confirm Morning timestamp to enable{% endif %}"
                        style="{% if not last_morning_timestamp %}opacity: 0.55; cursor: not-allowed;{% endif %}"
                    >Run Evening Report</button>
                    <button type="submit" name="action" value="transition" class="dark">Run Transition Report</button>
                </div>

                <div style="margin-top: 14px; display: flex; gap: 16px; flex-wrap: wrap;">
                    <div style="min-width: 260px; flex: 1;">
                        <label for="morning_password">Morning Password (required)</label>
                        <input
                            id="morning_password"
                            type="password"
                            name="morning_password"
                            placeholder="Enter password"
                            style="margin-top: 6px; width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid var(--line); font-size: 15px; background: #fff;"
                        >
                        <div class="footer-note">Password is not shown back in the UI.</div>
                    </div>

                    <div style="min-width: 320px; flex: 1;">
                        <label>Evening Confirmation (required)</label>
                        <div class="footer-note" style="margin-top: 6px;">
                            Morning must be generated at:
                        </div>
                        <input
                            type="text"
                            value="{{ last_morning_timestamp if last_morning_timestamp else 'Not found (run Morning first)' }}"
                            readonly
                            style="margin-top: 6px; width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid var(--line); font-size: 15px; background: #fff; color: #111827;"
                        >
                        <input
                            type="hidden"
                            name="morning_timestamp_expected"
                            value="{{ last_morning_timestamp if last_morning_timestamp else '' }}"
                        >
                        <div style="margin-top: 10px;">
                            <label style="font-weight: 600;">
                                <input
                                    id="morning_confirm"
                                    type="checkbox"
                                    name="morning_confirm"
                                    {% if last_morning_timestamp %}{% else %}disabled{% endif %}
                                >
                                I confirm Morning was generated at the time shown above
                            </label>
                        </div>
                    </div>
                </div>
            </form>

            {% if job_result %}
                <div class="message {% if job_result.success %}success{% else %}error{% endif %}">
                    {{ job_result.message }}
                </div>
                <div class="log-box">{{ job_result.output }}</div>
            {% endif %}
        </section>

        {% if report %}
            <section class="stats">
                <div class="stat">
                    <div class="label">Selected Date</div>
                    <div class="value">{{ display_date }}</div>
                </div>
                <div class="stat">
                    <div class="label">Leads Downloaded</div>
                    <div class="value">{{ report.all_leads_count }}</div>
                </div>
                <div class="stat">
                    <div class="label">Matching Follow-ups</div>
                    <div class="value">{{ report.matched_leads_count }}</div>
                </div>
                <div class="stat">
                    <div class="label">Status Columns</div>
                    <div class="value">{{ report.status_columns|length }}</div>
                </div>
            </section>

            {% if report.rows %}
                <section class="panel">
                    <div class="actions">
                        <a class="button-link" href="{{ csv_url }}">Download CSV</a>
                        <a class="button-link secondary" href="{{ image_download_url }}">Download PNG</a>
                        <a class="button-link ghost" href="{{ image_view_url }}" target="_blank">Open PNG Preview</a>
                    </div>

                    <div class="table-wrap" style="margin-top: 16px;">
                        <table>
                            <thead>
                                <tr>
                                    {% for cell in report.rows[0] %}
                                        <th>{{ cell }}</th>
                                    {% endfor %}
                                </tr>
                                <tr>
                                    {% for cell in report.rows[1] %}
                                        <th>{{ cell }}</th>
                                    {% endfor %}
                                </tr>
                            </thead>
                            <tbody>
                                {% for row in report.rows[2:] %}
                                    {% set row_index = loop.index0 + 2 %}
                                    <tr class="{% if row_index == report.grand_total_row_index %}grand-total{% elif row_index in report.subtotal_row_indexes %}subtotal{% endif %}">
                                        {% for cell in row %}
                                            <td>{{ cell }}</td>
                                        {% endfor %}
                                    </tr>
                                {% endfor %}
                            </tbody>
                        </table>
                    </div>
                    <div class="footer-note">The table and downloads use the same Python grouping logic as your current standalone report script.</div>
                </section>

                <section class="panel">
                    <h2 style="margin-top: 0;">PNG Preview</h2>
                    <img class="preview-image" src="{{ image_view_url }}" alt="Generated report preview">
                </section>
            {% else %}
                <section class="panel">
                    <div class="message warning" style="margin-top: 0;">No leads matched the selected follow-up date.</div>
                </section>
            {% endif %}
        {% endif %}

        <section class="panel">
            <h2 class="section-title">Generated Daily Reports</h2>
            <div class="footer-note" style="margin-top: 0;">
                These sections load the latest Google Sheet outputs created by the Morning, Evening, and Transition scripts.
            </div>

            {% if sheet_error %}
                <div class="message error">{{ sheet_error }}</div>
            {% endif %}

            {% if sheet_reports %}
                {% for sheet in sheet_reports %}
                    <div class="report-section">
                        <div class="report-header">
                            <div>
                                <h3 style="margin: 0;">{{ sheet.title }}</h3>
                                <div class="report-meta">
                                    Worksheet: {{ sheet.worksheet_name }} | Rows: {{ sheet.row_count }} | Columns: {{ sheet.column_count }}
                                </div>
                            </div>
                            {% if sheet.csv_url %}
                                <a class="button-link dark" href="{{ sheet.csv_url }}">Download CSV</a>
                            {% endif %}
                        </div>

                        {% if sheet.rows %}
                            <div class="table-wrap">
                                <table>
                                    <thead>
                                        <tr>
                                            {% for cell in sheet.rows[0] %}
                                                <th>{{ cell }}</th>
                                            {% endfor %}
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {% for row in sheet.rows[1:] %}
                                            <tr>
                                                {% for cell in row %}
                                                    <td>{{ cell }}</td>
                                                {% endfor %}
                                            </tr>
                                        {% endfor %}
                                    </tbody>
                                </table>
                            </div>
                        {% else %}
                            <div class="message warning" style="margin-top: 0;">No data found in this worksheet yet.</div>
                        {% endif %}
                    </div>
                {% endfor %}
            {% else %}
                <div class="message warning">No generated reports are available yet. Run Morning, Evening, or Transition first.</div>
            {% endif %}
        </section>
    </div>
</body>
<script>
  (function () {
    const confirmBox = document.getElementById("morning_confirm");
    const eveningBtn = document.getElementById("evening_button");
    if (!eveningBtn) return;

    function setEnabled(enabled) {
      eveningBtn.disabled = !enabled;
      eveningBtn.style.opacity = enabled ? "1" : "0.55";
      eveningBtn.style.cursor = enabled ? "pointer" : "not-allowed";
    }

    // If checkbox doesn't exist / is disabled, keep Evening disabled
    if (!confirmBox || confirmBox.disabled) {
      setEnabled(false);
      return;
    }

    // Initialize
    setEnabled(confirmBox.checked);
    confirmBox.addEventListener("change", function () {
      setEnabled(confirmBox.checked);
    });
  })();
</script>
</html>
"""


def build_file_name(prefix, report_date, suffix):
    safe_date = report_date.replace("-", "")
    return f"{prefix}_{safe_date}.{suffix}"


def get_google_spreadsheet():
    google_sheet_id = os.getenv("GOOGLE_SHEET_ID")
    google_creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")

    if not google_sheet_id:
        raise ValueError("GOOGLE_SHEET_ID is missing in the .env file.")

    creds_path = Path(google_creds_file)
    if not creds_path.is_absolute():
        creds_path = BASE_DIR / creds_path

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(str(creds_path), scopes=scopes)
    gc = gspread.authorize(creds)
    return gc.open_by_key(google_sheet_id)


def load_sheet_reports():
    spreadsheet = get_google_spreadsheet()
    reports = []

    for worksheet_name, title in SHEET_REPORT_CONFIGS:
        try:
            worksheet = spreadsheet.worksheet(worksheet_name)
        except gspread.exceptions.WorksheetNotFound:
            continue

        rows = worksheet.get_all_values()
        if not rows:
            rows = []

        csv_name = f"{worksheet_name.lower()}_report.csv"
        csv_url = None
        if rows:
            save_csv(rows, OUTPUT_DIR / csv_name)
            csv_url = url_for("download_file", filename=csv_name)

        column_count = max((len(row) for row in rows), default=0)
        row_count = max(len(rows) - 1, 0)

        reports.append(
            {
                "worksheet_name": worksheet_name,
                "title": title,
                "rows": rows,
                "row_count": row_count,
                "column_count": column_count,
                "csv_url": csv_url,
            }
        )

    return reports


def get_last_morning_timestamp():
    """
    Reads the latest Morning generation timestamp from the 'Morning' worksheet.
    morning.py writes a 'Morning_Timestamp' column to every row, so we can extract one unique value.
    """
    spreadsheet = get_google_spreadsheet()
    worksheet = spreadsheet.worksheet("Morning")
    rows = worksheet.get_all_values()
    if not rows or len(rows) < 2:
        return None

    header = rows[0]
    if "Morning_Timestamp" not in header:
        return None

    idx = header.index("Morning_Timestamp")
    raw_values = []
    for r in rows[1:]:
        if len(r) > idx and r[idx]:
            raw_values.append(r[idx])

    if not raw_values:
        return None

    # Values are formatted like: dd-mm-yyyy hh:mmAM/PM
    parsed = []
    for v in raw_values:
        try:
            dt = datetime.strptime(v, "%d-%m-%Y %I:%M%p")
            parsed.append((dt, v))
        except ValueError:
            continue

    if parsed:
        return max(parsed, key=lambda x: x[0])[1]

    # Fallback: return the first value
    return raw_values[0]


def run_script(script_name, label):
    command = [sys.executable, script_name]
    completed = subprocess.run(
        command,
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        timeout=SCRIPT_TIMEOUT_SECONDS,
        encoding="utf-8",
        errors="replace",
    )

    output_parts = []
    if completed.stdout.strip():
        output_parts.append(completed.stdout.strip())
    if completed.stderr.strip():
        output_parts.append(completed.stderr.strip())
    output = "\n\n".join(output_parts) if output_parts else "No output was produced."

    return {
        "success": completed.returncode == 0,
        "message": (
            f"{label} completed successfully."
            if completed.returncode == 0
            else f"{label} failed with exit code {completed.returncode}."
        ),
        "output": output,
    }


def run_named_job(action):
    jobs = {
        "morning": ("morning.py", "Morning report"),
        "evening": ("evining.py", "Evening report"),
        "transition": ("report.py", "Transition report"),
    }
    script_name, label = jobs[action]
    try:
        return run_script(script_name, label)
    except subprocess.TimeoutExpired as exc:
        output_parts = []
        if exc.stdout:
            output_parts.append(str(exc.stdout).strip())
        if exc.stderr:
            output_parts.append(str(exc.stderr).strip())
        output = "\n\n".join(part for part in output_parts if part) or "Script timed out."
        return {
            "success": False,
            "message": f"{label} timed out after {SCRIPT_TIMEOUT_SECONDS} seconds.",
            "output": output,
        }


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        selected_date = request.form.get("date") or datetime.now().strftime("%Y-%m-%d")
        action = request.form.get("action", "").strip()
    else:
        selected_date = request.args.get("date") or datetime.now().strftime("%Y-%m-%d")
        action = ""

    try:
        display_date = datetime.strptime(selected_date, "%Y-%m-%d").strftime("%d-%m-%Y")
    except ValueError:
        display_date = selected_date
        selected_date = datetime.now().strftime("%Y-%m-%d")

    report = None
    error = None
    job_result = None
    sheet_reports = []
    sheet_error = None
    last_morning_timestamp = None
    csv_url = None
    image_view_url = None
    image_download_url = None

    try:
        last_morning_timestamp = get_last_morning_timestamp()
    except Exception:
        # If this fails, we still show the reports section and allow the user to proceed
        # based on their existing setup.
        last_morning_timestamp = None

    try:
        if action:
            if action == "morning":
                password = request.form.get("morning_password", "")
                if password != MORNING_PASSWORD:
                    job_result = {
                        "success": False,
                        "message": "Incorrect password for Morning report. Please enter the correct password.",
                        "output": "",
                    }
                else:
                    job_result = run_named_job(action)

            elif action == "evening":
                confirm = request.form.get("morning_confirm", "") == "on"
                expected_ts = request.form.get("morning_timestamp_expected", "")
                detected_ts = last_morning_timestamp

                if not detected_ts:
                    job_result = {
                        "success": False,
                        "message": "Morning timestamp not found in Google Sheets. Please run Morning report first.",
                        "output": "",
                    }
                elif not confirm or not expected_ts or expected_ts != detected_ts:
                    job_result = {
                        "success": False,
                        "message": f"Please confirm Morning was generated at: {detected_ts}. "
                                   "Tick the confirmation box and submit again.",
                        "output": "",
                    }
                else:
                    job_result = run_named_job(action)

            else:
                job_result = run_named_job(action)

        report = generate_summary_report(selected_date)

        if report["rows"]:
            csv_name = build_file_name("next_followup_summary", selected_date, "csv")
            image_name = build_file_name("next_followup_summary", selected_date, "png")

            save_csv(report["rows"], OUTPUT_DIR / csv_name)
            save_image(
                report["rows"],
                OUTPUT_DIR / image_name,
                report["subtotal_row_indexes"],
                report["grand_total_row_index"],
                selected_date,
            )

            csv_url = url_for("download_file", filename=csv_name)
            image_view_url = url_for("preview_file", filename=image_name)
            image_download_url = url_for("download_file", filename=image_name)
    except KeyError:
        error = "Unknown action requested."
    except Exception as exc:
        error = str(exc)

    try:
        sheet_reports = load_sheet_reports()
    except Exception as exc:
        sheet_error = str(exc)

    return render_template_string(
        PAGE_TEMPLATE,
        selected_date=selected_date,
        display_date=display_date,
        report=report,
        error=error,
        job_result=job_result,
        sheet_reports=sheet_reports,
        sheet_error=sheet_error,
        last_morning_timestamp=last_morning_timestamp,
        csv_url=csv_url,
        image_view_url=image_view_url,
        image_download_url=image_download_url,
    )


@app.route("/downloads/<path:filename>")
def download_file(filename):
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=True)


@app.route("/preview/<path:filename>")
def preview_file(filename):
    return send_from_directory(OUTPUT_DIR, filename, as_attachment=False)


if __name__ == "__main__":
    app.run(debug=False, use_reloader=False, port=5000)
