import pandas as pd
import os
import sys
from dotenv import load_dotenv
import gspread
from google.oauth2.service_account import Credentials

# Configure UTF-8 encoding for Windows console
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

# Load environment variables from .env file
load_dotenv()

# ==========================================
# 🔐 SECTION 1: AUTHENTICATION
# ==========================================
google_sheet_id = os.getenv("GOOGLE_SHEET_ID")
google_creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")

if not google_sheet_id:
    raise ValueError("Missing GOOGLE_SHEET_ID in .env file!")

print("[*] Connecting to Google Sheets...")

try:
    # Authenticate with Google Sheets
    scopes = [
        'https://www.googleapis.com/auth/spreadsheets',
        'https://www.googleapis.com/auth/drive'
    ]
    creds = Credentials.from_service_account_file(google_creds_file, scopes=scopes)
    gc = gspread.authorize(creds)
    
    # Open the spreadsheet
    spreadsheet = gc.open_by_key(google_sheet_id)
    print("[SUCCESS] Connected to Google Sheets!")
    
except FileNotFoundError:
    print(f"[ERROR] Google credentials file '{google_creds_file}' not found!")
    raise
except Exception as e:
    print(f"[ERROR] Error connecting to Google Sheets: {str(e)}")
    raise

# ==========================================
# 📥 SECTION 2: LOAD MORNING AND EVENING DATA
# ==========================================
print("[*] Loading Morning and Evening data...")

try:
    # Load Morning sheet
    morning_worksheet = spreadsheet.worksheet("Morning")
    morning_data = morning_worksheet.get_all_values()
    
    if len(morning_data) < 2:
        raise ValueError("Morning sheet is empty! Please run morning.py first.")
    
    df_morning = pd.DataFrame(morning_data[1:], columns=morning_data[0])
    print(f"[SUCCESS] Loaded {len(df_morning)} leads from Morning sheet")
    
except gspread.exceptions.WorksheetNotFound:
    print("[ERROR] 'Morning' sheet not found! Please run morning.py first.")
    raise

try:
    # Load Evening sheet
    evening_worksheet = spreadsheet.worksheet("Evening")
    evening_data = evening_worksheet.get_all_values()
    
    if len(evening_data) < 2:
        raise ValueError("Evening sheet is empty! Please run evining.py first.")
    
    df_evening = pd.DataFrame(evening_data[1:], columns=evening_data[0])
    print(f"[SUCCESS] Loaded {len(df_evening)} leads from Evening sheet")
    
except gspread.exceptions.WorksheetNotFound:
    print("[ERROR] 'Evening' sheet not found! Please run evining.py first.")
    raise

# ==========================================
# 🎯 SECTION 3: CREATE TRANSITION ANALYSIS
# ==========================================
print("[*] Analyzing rating transitions...")

# Merge morning and evening data - LEFT JOIN to catch deleted leads
df_full = pd.merge(
    df_morning[["Lead_ID", "Lead_Name", "Morning_Rating", "Morning_Notes"]],
    df_evening[["Lead_ID", "Current_Rating"]],
    on="Lead_ID",
    how="left"
)

# Identify deleted leads (leads in morning but not in evening)
df_full["Is_Deleted"] = df_full["Current_Rating"].isna()

# Separate deleted and active leads
df_deleted = df_full[df_full["Is_Deleted"] == True].copy()
df_active = df_full[df_full["Is_Deleted"] == False].copy()

print(f"[INFO] Found {len(df_deleted)} deleted/converted leads")
print(f"[INFO] Found {len(df_active)} active leads")

# Analyze deleted leads
deleted_summary = []
if len(df_deleted) > 0:
    # Count deleted leads by their morning rating
    deleted_by_rating = df_deleted.groupby("Morning_Rating").size().reset_index(name="Count")
    
    for _, row in deleted_by_rating.iterrows():
        rating = row["Morning_Rating"]
        count = row["Count"]
        
        # Check how many had notes vs no notes
        deleted_in_rating = df_deleted[df_deleted["Morning_Rating"] == rating]
        with_notes = len(deleted_in_rating[deleted_in_rating["Morning_Notes"] != "No Notes"])
        without_notes = len(deleted_in_rating[deleted_in_rating["Morning_Notes"] == "No Notes"])
        
        deleted_summary.append({
            "Category": f"🗑️ DELETED: {rating}",
            "Total": int(count),
            "With_Notes": int(with_notes),
            "Without_Notes": int(without_notes)
        })

# Analyze active lead transitions
df_analysis = df_active[["Lead_ID", "Lead_Name", "Morning_Rating", "Current_Rating"]].copy()
df_analysis["Transition"] = df_analysis["Morning_Rating"] + " → " + df_analysis["Current_Rating"]

# Count transitions
transition_counts = df_analysis.groupby(["Morning_Rating", "Current_Rating"]).size().reset_index(name="Count")

# Create a pivot table (transition matrix)
transition_matrix = transition_counts.pivot(index="Morning_Rating", columns="Current_Rating", values="Count").fillna(0).astype(int)

# Get all unique ratings from the data and sort by hierarchy
all_ratings = sorted(set(df_analysis["Morning_Rating"].unique()) | set(df_analysis["Current_Rating"].unique()))

# Define proper rating hierarchy
rating_hierarchy = {
    "Super Hot": 5,
    "Hot": 4,
    "Warm": 3,
    "Cold": 2,
    "None": 1
}

# Sort ratings by hierarchy (highest to lowest)
existing_ratings = sorted(
    [r for r in all_ratings if r in rating_hierarchy],
    key=lambda x: rating_hierarchy.get(x, 0),
    reverse=True
)

# Add any unknown ratings at the end
unknown_ratings = sorted([r for r in all_ratings if r not in rating_hierarchy])
rating_order = existing_ratings + unknown_ratings

# Reorder matrix
existing_cols = [col for col in rating_order if col in transition_matrix.columns]
existing_rows = [row for row in rating_order if row in transition_matrix.index]

transition_matrix = transition_matrix.reindex(index=existing_rows, columns=existing_cols, fill_value=0)

# ==========================================
# 📊 SECTION 4: CREATE DETAILED REPORT
# ==========================================
print("[*] Creating detailed report...")

# Calculate summary statistics for each morning rating
report_data = []

for morning_rating in existing_rows:
    if morning_rating in transition_matrix.index:
        row_data = transition_matrix.loc[morning_rating]
        total = row_data.sum()
        
        # Build the breakdown string
        breakdown_parts = []
        for evening_rating in existing_cols:
            count = row_data[evening_rating]
            if count > 0:
                percentage = (count / total * 100) if total > 0 else 0
                breakdown_parts.append(f"{evening_rating}: {count} ({percentage:.1f}%)")
        
        breakdown = " | ".join(breakdown_parts)
        
        # Calculate unchanged count
        unchanged = row_data[morning_rating] if morning_rating in row_data.index else 0
        unchanged_pct = (unchanged / total * 100) if total > 0 else 0
        
        report_data.append({
            "Morning_Rating": morning_rating,
            "Total_Leads": int(total),
            "Unchanged": int(unchanged),
            "Unchanged_%": f"{unchanged_pct:.1f}%",
            "Evening_Breakdown": breakdown
        })

df_report = pd.DataFrame(report_data)

# Build the final report with three sections
print("[*] Building final report layout...")

# Section 1: Summary Report
summary_data = [df_report.columns.values.tolist()] + df_report.values.tolist()

# Section 2: Deleted Leads Summary and Details (always show)
summary_data.append([""] * len(df_report.columns))  # Empty row
summary_data.append(["━━━━━━━━━━━ DELETED/CONVERTED LEADS ━━━━━━━━━━━"] + [""] * (len(df_report.columns) - 1))
summary_data.append(["Leads removed from CRM between morning and evening"] + [""] * (len(df_report.columns) - 1))
summary_data.append([""] * len(df_report.columns))  # Empty row

# Deleted leads summary header
deleted_header = ["Category", "Total", "With Notes", "Without Notes", ""]
summary_data.append(deleted_header)

if len(deleted_summary) > 0:
    # Deleted leads summary data
    for item in deleted_summary:
        deleted_row = [item["Category"], item["Total"], item["With_Notes"], item["Without_Notes"], ""]
        summary_data.append(deleted_row)
    
    # Add detailed list of deleted leads
    summary_data.append([""] * len(df_report.columns))  # Empty row
    summary_data.append(["📋 DETAILED LIST OF DELETED LEADS:"] + [""] * (len(df_report.columns) - 1))
    summary_data.append([""] * len(df_report.columns))  # Empty row
    
    # Detailed deleted leads header
    detail_header = ["Lead ID", "Lead Name", "Morning Rating", "Had Notes?", ""]
    summary_data.append(detail_header)
    
    # Detailed deleted leads data
    for _, lead in df_deleted.iterrows():
        had_notes = "✅ Yes" if lead["Morning_Notes"] != "No Notes" else "❌ No"
        detail_row = [lead["Lead_ID"], lead["Lead_Name"], lead["Morning_Rating"], had_notes, ""]
        summary_data.append(detail_row)
else:
    # Show "No deleted leads" message
    summary_data.append(["✅ No leads were deleted or converted", "", "", "", ""])

# Section 3: Transition Matrix (separate structure)
# Add empty rows and title
summary_data.append([""] * len(df_report.columns))  # Empty row
summary_data.append(["━━━━━━━━━━━ TRANSITION MATRIX ━━━━━━━━━━━"] + [""] * (len(df_report.columns) - 1))
summary_data.append(["Shows how many leads moved from each morning rating to each evening rating"] + [""] * (len(df_report.columns) - 1))
summary_data.append([""] * len(df_report.columns))  # Empty row

# Matrix header
matrix_header = ["Morning → Evening"] + existing_cols
summary_data.append(matrix_header)

# Matrix data rows
for morning_rating in existing_rows:
    if morning_rating in transition_matrix.index:
        row_data = transition_matrix.loc[morning_rating]
        matrix_row = [morning_rating] + [int(row_data[col]) for col in existing_cols]
        summary_data.append(matrix_row)

# Convert to final format for upload
df_final_report = pd.DataFrame(summary_data)

# ==========================================
# 📤 SECTION 5: UPLOAD TO GOOGLE SHEETS
# ==========================================
print("\n[*] Uploading Report to Google Sheets...")

try:
    # Try to get or create "Report" worksheet
    try:
        report_worksheet = spreadsheet.worksheet("Report")
        report_worksheet.clear()
        print("[SUCCESS] Cleared old data from 'Report' sheet")
    except gspread.exceptions.WorksheetNotFound:
        report_worksheet = spreadsheet.add_worksheet(title="Report", rows=1000, cols=20)
        print("[SUCCESS] Created new 'Report' sheet")
    
    # Upload data (summary_data already includes headers)
    report_worksheet.update(summary_data)
    
    # Apply formatting
    print("[*] Applying beautiful formatting...")
    
    num_rows = len(summary_data)
    num_summary_rows = len(df_report) + 1  # +1 for header
    requests_list = []
    
    # 1. Freeze header row
    requests_list.append({
        "updateSheetProperties": {
            "properties": {
                "sheetId": report_worksheet.id,
                "gridProperties": {"frozenRowCount": 1}
            },
            "fields": "gridProperties.frozenRowCount"
        }
    })
    
    # 2. Format header row - Purple background
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": 0,
                "endRowIndex": 1
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": {"red": 0.5, "green": 0.2, "blue": 0.7},
                    "textFormat": {
                        "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                        "fontSize": 11,
                        "bold": True
                    },
                    "horizontalAlignment": "CENTER",
                    "verticalAlignment": "MIDDLE"
                }
            },
            "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)"
        }
    })
    
    # 3. Set column widths
    column_widths = [180, 120, 120, 120, 400]  # Default widths for summary columns (removed Status)
    
    for i in range(max(len(column_widths), len(existing_cols) + 1)):
        if i < len(column_widths):
            width = column_widths[i]
        else:
            width = 100  # For extra matrix columns
        
        requests_list.append({
            "updateDimensionProperties": {
                "range": {
                    "sheetId": report_worksheet.id,
                    "dimension": "COLUMNS",
                    "startIndex": i,
                    "endIndex": i + 1
                },
                "properties": {"pixelSize": width},
                "fields": "pixelSize"
            }
        })
    
    # 4. Calculate section positions
    current_row = num_summary_rows  # Start after summary
    
    # Deleted summary section (always present now)
    deleted_summary_start = current_row + 4  # +4 for empty, title, desc, empty
    if len(deleted_summary) > 0:
        deleted_summary_rows = len(deleted_summary) + 1  # +1 for header
        # Deleted details section
        deleted_details_start = deleted_summary_start + deleted_summary_rows + 3  # +3 for empty, title, empty
        deleted_details_rows = len(df_deleted) + 1  # +1 for header
        matrix_start_row = deleted_details_start + deleted_details_rows + 4  # +4 for empty, title, desc, empty
    else:
        deleted_summary_rows = 2  # header + "No deleted leads" message
        matrix_start_row = deleted_summary_start + deleted_summary_rows + 4  # +4 for empty, title, desc, empty
    
    # Light alternating colors for summary rows
    for row_num in range(1, num_summary_rows):
        if row_num % 2 == 0:
            bg_color = {"red": 0.95, "green": 0.95, "blue": 0.95}  # Light gray
        else:
            bg_color = {"red": 1.0, "green": 1.0, "blue": 1.0}  # White
        
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": report_worksheet.id,
                    "startRowIndex": row_num,
                    "endRowIndex": row_num + 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": bg_color
                    }
                },
                "fields": "userEnteredFormat.backgroundColor"
            }
        })
    
    # Color deleted summary section header (light red with bold)
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": deleted_summary_start,
                "endRowIndex": deleted_summary_start + 1
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": {"red": 1.0, "green": 0.8, "blue": 0.8},
                    "textFormat": {"bold": True}
                }
            },
            "fields": "userEnteredFormat(backgroundColor,textFormat)"
        }
    })
    
    # Color deleted summary data rows (light pink)
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": deleted_summary_start + 1,
                "endRowIndex": deleted_summary_start + deleted_summary_rows
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": {"red": 1.0, "green": 0.9, "blue": 0.9}
                }
            },
            "fields": "userEnteredFormat.backgroundColor"
        }
    })
    
    # Color deleted details section only if there are deleted leads
    if len(deleted_summary) > 0:
        # Color deleted details header (light red with bold)
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": report_worksheet.id,
                    "startRowIndex": deleted_details_start,
                    "endRowIndex": deleted_details_start + 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 1.0, "green": 0.85, "blue": 0.85},
                        "textFormat": {"bold": True}
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat)"
            }
        })
        
        # Color deleted details data rows (very light pink)
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": report_worksheet.id,
                    "startRowIndex": deleted_details_start + 1,
                    "endRowIndex": deleted_details_start + deleted_details_rows
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.95}
                    }
                },
                "fields": "userEnteredFormat.backgroundColor"
            }
        })
    
    # Color matrix header row (light gray)
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": matrix_start_row,
                "endRowIndex": matrix_start_row + 1
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": {"red": 0.85, "green": 0.85, "blue": 0.85},
                    "textFormat": {"bold": True}
                }
            },
            "fields": "userEnteredFormat(backgroundColor,textFormat)"
        }
    })
    
    # Color matrix data rows (light yellow)
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": matrix_start_row + 1,
                "endRowIndex": num_rows
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": {"red": 1.0, "green": 1.0, "blue": 0.9}
                }
            },
            "fields": "userEnteredFormat.backgroundColor"
        }
    })
    
    # 5. Center align numeric columns in summary section
    center_col_names = ["Total_Leads", "Unchanged", "Unchanged_%"]
    for col_name in center_col_names:
        if col_name in df_report.columns:
            col_idx = df_report.columns.get_loc(col_name)
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": report_worksheet.id,
                        "startRowIndex": 1,
                        "endRowIndex": num_summary_rows,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "horizontalAlignment": "CENTER"
                        }
                    },
                    "fields": "userEnteredFormat.horizontalAlignment"
                }
            })
    
    # 6. Center align deleted summary section
    for col_idx in [1, 2, 3]:  # Total, With Notes, Without Notes columns
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": report_worksheet.id,
                    "startRowIndex": deleted_summary_start,
                    "endRowIndex": deleted_summary_start + deleted_summary_rows,
                    "startColumnIndex": col_idx,
                    "endColumnIndex": col_idx + 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "horizontalAlignment": "CENTER"
                    }
                },
                "fields": "userEnteredFormat.horizontalAlignment"
            }
        })
    
    # Center align deleted details section (only if there are deleted leads)
    if len(deleted_summary) > 0:
        for col_idx in [2, 3]:  # Morning Rating and Had Notes columns
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": report_worksheet.id,
                        "startRowIndex": deleted_details_start,
                        "endRowIndex": deleted_details_start + deleted_details_rows,
                        "startColumnIndex": col_idx,
                        "endColumnIndex": col_idx + 1
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "horizontalAlignment": "CENTER"
                        }
                    },
                    "fields": "userEnteredFormat.horizontalAlignment"
                }
            })
    
    # 7. Center align all matrix cells (both headers and values)
    requests_list.append({
        "repeatCell": {
            "range": {
                "sheetId": report_worksheet.id,
                "startRowIndex": matrix_start_row,
                "endRowIndex": num_rows,
                "startColumnIndex": 0,
                "endColumnIndex": len(existing_cols) + 1
            },
            "cell": {
                "userEnteredFormat": {
                    "horizontalAlignment": "CENTER",
                    "verticalAlignment": "MIDDLE"
                }
            },
            "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment)"
        }
    })
    
    # Apply all formatting
    spreadsheet.batch_update({"requests": requests_list})
    
    print(f"\n[SUCCESS] Report uploaded to Google Sheets!")
    print(f"[LINK] View at: https://docs.google.com/spreadsheets/d/{google_sheet_id}")
    print("[INFO] Report shows rating transitions from Morning to Evening")
    print("-----------------------------------------------------")
    
    # Display the report summary
    print("\n📊 RATING TRANSITION SUMMARY:")
    print(df_report.to_string(index=False))
    
    if len(deleted_summary) > 0:
        print("\n🗑️ DELETED/CONVERTED LEADS SUMMARY:")
        df_deleted_summary = pd.DataFrame(deleted_summary)
        print(df_deleted_summary.to_string(index=False))
        print(f"\n⚠️ Total Deleted: {len(df_deleted)} leads")
        print(f"   - With Notes: {df_deleted[df_deleted['Morning_Notes'] != 'No Notes'].shape[0]}")
        print(f"   - Without Notes: {df_deleted[df_deleted['Morning_Notes'] == 'No Notes'].shape[0]}")
    
    print("\n📈 TRANSITION MATRIX:")
    print(transition_matrix.to_string())
    
except Exception as e:
    print(f"[ERROR] Error creating report: {str(e)}")
    raise

print("\n✅ Report generation complete!")
