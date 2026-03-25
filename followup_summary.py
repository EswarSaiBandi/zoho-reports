import argparse
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import gspread
import pandas as pd
import requests
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials


if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")


load_dotenv()


ZOHO_AUTH_URL = "https://accounts.zoho.in/oauth/v2/token"
ZOHO_LEADS_URL = "https://www.zohoapis.in/crm/v2/Leads"

DEFAULT_STATUS_ORDER = [
    "New Lead",
    "Attempted",
    "Super Hot",
    "Hot",
    "Warm",
    "LukeWarm",
    "Corporate",
    "Registered",
    "Cold",
]
DEFAULT_COURSE_OWNER_FIELDS = [
    "Course_Owner",
    "Course Owner",
    "CourseOwner",
    "Course_owner",
]
DEFAULT_COURSE_FIELDS = [
    "Edify_Course",
    "Edify Course",
    "Course_Name",
]
DEFAULT_STATUS_FIELDS = [
    "Lead_Status",
    "Lead Status",
    "Status",
]
DEFAULT_FOLLOWUP_FIELDS = [
    "Next_FollowUp",
    "Next Follow Up",
    "Next_Follow_Up",
]


def parse_args():
    parser = argparse.ArgumentParser(
        description="Create today's next follow-up summary grouped by course owner and edify course."
    )
    parser.add_argument(
        "--date",
        default=datetime.now().strftime("%Y-%m-%d"),
        help="Target follow-up date in YYYY-MM-DD format. Default: today.",
    )
    parser.add_argument(
        "--worksheet",
        default="Next FollowUp Summary",
        help="Worksheet name for Google Sheets upload.",
    )
    parser.add_argument(
        "--csv",
        default="next_followup_summary.csv",
        help="Local CSV output file name.",
    )
    parser.add_argument(
        "--image",
        default="next_followup_summary.png",
        help="Local PNG image output file name.",
    )
    parser.add_argument(
        "--no-sheet",
        action="store_true",
        help="Skip Google Sheets upload and only save the CSV file.",
    )
    parser.add_argument(
        "--no-image",
        action="store_true",
        help="Skip PNG image generation.",
    )
    parser.add_argument(
        "--course-owner-field",
        default=",".join(DEFAULT_COURSE_OWNER_FIELDS),
        help="Comma-separated Zoho API field names to try for course owner.",
    )
    parser.add_argument(
        "--course-field",
        default=",".join(DEFAULT_COURSE_FIELDS),
        help="Comma-separated Zoho API field names to try for edify course.",
    )
    parser.add_argument(
        "--status-field",
        default=",".join(DEFAULT_STATUS_FIELDS),
        help="Comma-separated Zoho API field names to try for lead status.",
    )
    parser.add_argument(
        "--followup-field",
        default=",".join(DEFAULT_FOLLOWUP_FIELDS),
        help="Comma-separated Zoho API field names to try for next follow-up date.",
    )
    return parser.parse_args()


def split_candidates(value):
    return [item.strip() for item in value.split(",") if item.strip()]


def normalize_scalar(value):
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("name", "display_value", "actual_value", "value"):
            nested_value = value.get(key)
            if nested_value not in (None, ""):
                return str(nested_value).strip()
        return ""
    if isinstance(value, list):
        parts = [normalize_scalar(item) for item in value]
        parts = [item for item in parts if item]
        return ", ".join(parts)
    return str(value).strip()


def get_first_value(record, field_candidates, default=""):
    for field_name in field_candidates:
        if field_name in record:
            value = normalize_scalar(record.get(field_name))
            if value:
                return value
    return default


def normalize_followup_date(value):
    text = normalize_scalar(value)
    if not text:
        return ""

    if len(text) >= 10:
        possible_date = text[:10]
        try:
            return datetime.strptime(possible_date, "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            pass

    for fmt in ("%d-%m-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return text


def normalize_status(value):
    text = normalize_scalar(value)
    if not text:
        return "None"

    normalized = " ".join(text.replace("_", " ").split()).lower()
    mapping = {
        "new lead": "New Lead",
        "attempted": "Attempted",
        "super hot": "Super Hot",
        "hot": "Hot",
        "warm": "Warm",
        "lukewarm": "LukeWarm",
        "luke warm": "LukeWarm",
        "corporate": "Corporate",
        "registered": "Registered",
        "cold": "Cold",
        "none": "None",
    }
    return mapping.get(normalized, text)


def sort_owner(value):
    return (value == "-", value.lower())


def sort_course(value):
    return (value == "TBD", value.lower())


def safe_json(response, context):
    if response.status_code == 204 or not response.text.strip():
        return {}

    try:
        return response.json()
    except json.JSONDecodeError as exc:
        preview = response.text.strip()[:300]
        raise RuntimeError(
            f"{context} returned non-JSON content "
            f"(status {response.status_code}). Response preview: {preview}"
        ) from exc


def get_access_token():
    client_id = os.getenv("ZOHO_CLIENT_ID")
    client_secret = os.getenv("ZOHO_CLIENT_SECRET")
    refresh_token = os.getenv("ZOHO_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        raise ValueError("Missing Zoho credentials. Please check your .env file.")

    response = requests.post(
        ZOHO_AUTH_URL,
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        },
        timeout=30,
    )
    response.raise_for_status()

    access_token = safe_json(response, "Zoho token API").get("access_token")
    if not access_token:
        raise RuntimeError("Zoho access token was not returned.")

    return access_token


def fetch_all_leads(headers):
    all_leads = []
    page_number = 1

    while True:
        response = requests.get(
            ZOHO_LEADS_URL,
            headers=headers,
            params={"page": page_number, "per_page": 200},
            timeout=30,
        )
        response.raise_for_status()
        batch = safe_json(response, f"Zoho Leads API page {page_number}").get("data", [])
        if not batch:
            break

        all_leads.extend(batch)
        page_number += 1

    return all_leads


def build_summary_source(leads, args):
    course_owner_fields = split_candidates(args.course_owner_field)
    course_fields = split_candidates(args.course_field)
    status_fields = split_candidates(args.status_field)
    followup_fields = split_candidates(args.followup_field)

    summary_rows = []
    for lead in leads:
        followup_date = normalize_followup_date(
            get_first_value(lead, followup_fields, default="")
        )
        if followup_date != args.date:
            continue

        summary_rows.append(
            {
                "Course_Owner": get_first_value(lead, course_owner_fields, default="-") or "-",
                "Edify_Course": get_first_value(lead, course_fields, default="TBD") or "TBD",
                "Lead_Status": normalize_status(
                    get_first_value(lead, status_fields, default="None")
                ),
            }
        )

    return pd.DataFrame(summary_rows, columns=["Course_Owner", "Edify_Course", "Lead_Status"])


def get_status_columns(df):
    present_statuses = list(df["Lead_Status"].dropna().unique())
    extras = sorted(status for status in present_statuses if status not in DEFAULT_STATUS_ORDER)
    return DEFAULT_STATUS_ORDER + extras


def build_sheet_rows(df):
    status_columns = get_status_columns(df)
    grouped = (
        df.groupby(["Course_Owner", "Edify_Course", "Lead_Status"])
        .size()
        .unstack(fill_value=0)
        .reset_index()
    )
    grouped = grouped.reindex(
        columns=["Course_Owner", "Edify_Course"] + status_columns,
        fill_value=0,
    )
    grouped["Grand Total"] = grouped[status_columns].sum(axis=1)
    grouped = grouped.sort_values(
        by=["Course_Owner", "Edify_Course"],
        key=lambda col: col.map(sort_owner) if col.name == "Course_Owner" else col.map(sort_course),
        kind="stable",
    )

    rows = [
        ["Lead Status", ""] + status_columns + ["Grand Total"],
        ["Course Owner", "Edify Course"] + ["Record Count"] * len(status_columns) + ["Record Count"],
    ]
    subtotal_row_indexes = []

    owners = sorted(grouped["Course_Owner"].drop_duplicates().tolist(), key=sort_owner)
    for owner in owners:
        owner_rows = grouped[grouped["Course_Owner"] == owner].copy()
        owner_rows = owner_rows.sort_values(by="Edify_Course", key=lambda col: col.map(sort_course))

        first_row_for_owner = True
        for _, row in owner_rows.iterrows():
            current_counts = [int(row[status]) for status in status_columns]
            rows.append(
                [
                    owner if first_row_for_owner else "",
                    row["Edify_Course"],
                    *current_counts,
                    int(row["Grand Total"]),
                ]
            )
            first_row_for_owner = False

        owner_totals = owner_rows[status_columns].sum()
        rows.append(
            ["", ""]
            + [int(owner_totals[status]) for status in status_columns]
            + [int(owner_totals.sum())]
        )
        subtotal_row_indexes.append(len(rows) - 1)

    grand_totals = grouped[status_columns].sum()
    rows.append(
        ["Grand Total", ""]
        + [int(grand_totals[status]) for status in status_columns]
        + [int(grand_totals.sum())]
    )
    grand_total_row_index = len(rows) - 1

    return rows, subtotal_row_indexes, grand_total_row_index


def generate_summary_report(
    report_date,
    course_owner_field=",".join(DEFAULT_COURSE_OWNER_FIELDS),
    course_field=",".join(DEFAULT_COURSE_FIELDS),
    status_field=",".join(DEFAULT_STATUS_FIELDS),
    followup_field=",".join(DEFAULT_FOLLOWUP_FIELDS),
):
    args = argparse.Namespace(
        date=report_date,
        course_owner_field=course_owner_field,
        course_field=course_field,
        status_field=status_field,
        followup_field=followup_field,
    )

    access_token = get_access_token()
    headers = {"Authorization": f"Zoho-oauthtoken {access_token}"}
    all_leads = fetch_all_leads(headers)
    df_summary_source = build_summary_source(all_leads, args)

    warnings = []
    if not df_summary_source.empty:
        if (df_summary_source["Course_Owner"] == "-").all():
            warnings.append(
                "Course owner is blank for all rows. "
                "If the Zoho API name is different, change the course owner field setting."
            )
        if (df_summary_source["Edify_Course"] == "TBD").all():
            warnings.append(
                "Edify course is blank for all rows. "
                "If the Zoho API name is different, change the course field setting."
            )

    rows = []
    subtotal_row_indexes = []
    grand_total_row_index = None
    status_columns = DEFAULT_STATUS_ORDER.copy()
    if not df_summary_source.empty:
        status_columns = get_status_columns(df_summary_source)
        rows, subtotal_row_indexes, grand_total_row_index = build_sheet_rows(df_summary_source)

    return {
        "date": report_date,
        "all_leads_count": len(all_leads),
        "matched_leads_count": len(df_summary_source),
        "status_columns": status_columns,
        "rows": rows,
        "subtotal_row_indexes": subtotal_row_indexes,
        "grand_total_row_index": grand_total_row_index,
        "warnings": warnings,
    }


def save_csv(rows, file_name):
    output_path = Path(file_name).resolve()
    with output_path.open("w", newline="", encoding="utf-8-sig") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerows(rows)
    return output_path


def save_image(rows, file_name, subtotal_row_indexes, grand_total_row_index, report_date):
    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError(
            "matplotlib is required to generate the PNG report. "
            "Install it with: python -m pip install matplotlib"
        ) from exc

    output_path = Path(file_name).resolve()
    display_rows = [[str(cell) for cell in row] for row in rows]
    total_columns = len(display_rows[0])
    total_rows = len(display_rows)

    raw_widths = [1.8, 2.2] + [1.15] * (total_columns - 3) + [1.25]
    width_scale = sum(raw_widths)
    col_widths = [width / width_scale for width in raw_widths]

    figure_width = max(16, total_columns * 1.4)
    figure_height = max(4.5, total_rows * 0.52 + 1.2)
    fig, ax = plt.subplots(figsize=(figure_width, figure_height))
    ax.axis("off")

    formatted_date = datetime.strptime(report_date, "%Y-%m-%d").strftime("%d-%m-%Y")
    ax.set_title(
        f"Next Follow-up Summary - {formatted_date}",
        fontsize=15,
        fontweight="bold",
        pad=18,
    )

    table = ax.table(
        cellText=display_rows,
        loc="center",
        cellLoc="center",
        colWidths=col_widths,
    )
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.6)

    header_top_color = "#dbe5f1"
    header_second_color = "#f2f2f2"
    body_even_color = "#ffffff"
    body_odd_color = "#faf3ee"
    subtotal_color = "#fce4d6"
    grand_total_color = "#d9e2f3"
    border_color = "#7f8c8d"

    for (row_index, col_index), cell in table.get_celld().items():
        cell.set_edgecolor(border_color)
        cell.set_linewidth(0.8)

        if row_index == 0:
            cell.set_facecolor(header_top_color)
            cell.get_text().set_fontweight("bold")
        elif row_index == 1:
            cell.set_facecolor(header_second_color)
            cell.get_text().set_fontweight("bold")
        elif row_index == grand_total_row_index:
            cell.set_facecolor(grand_total_color)
            cell.get_text().set_fontweight("bold")
        elif row_index in subtotal_row_indexes:
            cell.set_facecolor(subtotal_color)
            cell.get_text().set_fontweight("bold")
        else:
            cell.set_facecolor(body_even_color if row_index % 2 else body_odd_color)

        if col_index in (0, 1):
            cell.get_text().set_ha("left")
            cell.PAD = 0.04
        else:
            cell.get_text().set_ha("center")

    fig.tight_layout()
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return output_path


def upload_to_google_sheets(rows, worksheet_name, subtotal_row_indexes, grand_total_row_index):
    google_sheet_id = os.getenv("GOOGLE_SHEET_ID")
    google_creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")

    if not google_sheet_id:
        print("[INFO] GOOGLE_SHEET_ID not found. Skipping Google Sheets upload.")
        return

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(google_creds_file, scopes=scopes)
    gc = gspread.authorize(creds)
    spreadsheet = gc.open_by_key(google_sheet_id)

    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
        worksheet.clear()
        print(f"[INFO] Cleared old data from worksheet '{worksheet_name}'.")
    except gspread.exceptions.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=1000, cols=20)
        print(f"[INFO] Created new worksheet '{worksheet_name}'.")

    worksheet.update(rows)

    requests_list = [
        {
            "updateSheetProperties": {
                "properties": {
                    "sheetId": worksheet.id,
                    "gridProperties": {"frozenRowCount": 2},
                },
                "fields": "gridProperties.frozenRowCount",
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 0,
                    "endRowIndex": 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.20, "green": 0.40, "blue": 0.80},
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                        },
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
        {
            "repeatCell": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 1,
                    "endRowIndex": 2,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.90, "green": 0.93, "blue": 0.98},
                        "textFormat": {"bold": True},
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
    ]

    total_columns = len(rows[0])
    column_widths = [150, 180] + [110] * (total_columns - 3) + [120]
    for index, width in enumerate(column_widths):
        requests_list.append(
            {
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": worksheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": index,
                        "endIndex": index + 1,
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            }
        )

    for row_index in subtotal_row_indexes:
        requests_list.append(
            {
                "repeatCell": {
                    "range": {
                        "sheetId": worksheet.id,
                        "startRowIndex": row_index,
                        "endRowIndex": row_index + 1,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "backgroundColor": {"red": 0.98, "green": 0.94, "blue": 0.88},
                            "textFormat": {"bold": True},
                        }
                    },
                    "fields": "userEnteredFormat(backgroundColor,textFormat)",
                }
            }
        )

    requests_list.append(
        {
            "repeatCell": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": grand_total_row_index,
                    "endRowIndex": grand_total_row_index + 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.85, "green": 0.89, "blue": 0.95},
                        "textFormat": {"bold": True},
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat)",
            }
        }
    )

    requests_list.append(
        {
            "repeatCell": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 2,
                    "endRowIndex": len(rows),
                    "startColumnIndex": 2,
                    "endColumnIndex": total_columns,
                },
                "cell": {
                    "userEnteredFormat": {
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat.horizontalAlignment",
            }
        }
    )

    spreadsheet.batch_update({"requests": requests_list})
    print(f"[SUCCESS] Uploaded summary to Google Sheets worksheet '{worksheet_name}'.")


def main():
    args = parse_args()

    print(f"[*] Creating next follow-up summary for {args.date}...")
    report = generate_summary_report(
        report_date=args.date,
        course_owner_field=args.course_owner_field,
        course_field=args.course_field,
        status_field=args.status_field,
        followup_field=args.followup_field,
    )

    print(f"[INFO] Downloaded {report['all_leads_count']} leads from Zoho CRM.")
    print(f"[INFO] Found {report['matched_leads_count']} leads for Next_FollowUp = {args.date}.")

    if not report["rows"]:
        print("[WARNING] No leads matched the selected follow-up date.")
        return

    for warning in report["warnings"]:
        print(f"[WARNING] {warning}")

    csv_path = save_csv(report["rows"], args.csv)
    print(f"[SUCCESS] CSV saved to {csv_path}")

    if not args.no_image:
        image_path = save_image(
            report["rows"],
            args.image,
            report["subtotal_row_indexes"],
            report["grand_total_row_index"],
            args.date,
        )
        print(f"[SUCCESS] PNG saved to {image_path}")

    if not args.no_sheet:
        upload_to_google_sheets(
            report["rows"],
            args.worksheet,
            report["subtotal_row_indexes"],
            report["grand_total_row_index"],
        )


if __name__ == "__main__":
    main()
