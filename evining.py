import requests
import pandas as pd
import numpy as np
import os
import sys
import re
from dotenv import load_dotenv
import gspread
from google.oauth2.service_account import Credentials
from dateutil import parser
from datetime import datetime

# Configure UTF-8 encoding for Windows console
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

# Load environment variables from .env file
load_dotenv()

# ==========================================
# HELPER FUNCTIONS
# ==========================================
def clean_html_and_format(text):
    """Remove HTML tags and format text for better readability"""
    if not text or text == "None":
        return text
    
    # Remove HTML tags
    text = re.sub(r'<[^>]+>', '', text)
    
    # Remove extra whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    
    # Add line breaks for long text (every 80 characters at word boundary)
    if len(text) > 80:
        words = text.split()
        lines = []
        current_line = []
        current_length = 0
        
        for word in words:
            if current_length + len(word) + 1 > 80:
                lines.append(' '.join(current_line))
                current_line = [word]
                current_length = len(word)
            else:
                current_line.append(word)
                current_length += len(word) + 1
        
        if current_line:
            lines.append(' '.join(current_line))
        
        text = '\n'.join(lines)
    
    return text

def format_datetime(datetime_str):
    """Convert ISO datetime to dd-mm-yyyy hh:mmAM/PM format"""
    if not datetime_str:
        return ""
    
    try:
        # Parse the ISO datetime string
        dt = parser.parse(datetime_str)
        # Format as dd-mm-yyyy hh:mmAM/PM
        return dt.strftime("%d-%m-%Y %I:%M%p")
    except:
        return datetime_str

# ==========================================
# 🔐 SECTION 1: AUTHENTICATION
# ==========================================
client_id = os.getenv("ZOHO_CLIENT_ID")
client_secret = os.getenv("ZOHO_CLIENT_SECRET")
refresh_token = os.getenv("ZOHO_REFRESH_TOKEN")
google_sheet_id = os.getenv("GOOGLE_SHEET_ID")
google_creds_file = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json")

# Validate that credentials are loaded
if not all([client_id, client_secret, refresh_token, google_sheet_id]):
    raise ValueError("Missing credentials! Please check your .env file.")

print("[*] Generating Evening Access Token...")
auth_url = "https://accounts.zoho.in/oauth/v2/token"
auth_params = {
    "grant_type": "refresh_token", 
    "client_id": client_id, 
    "client_secret": client_secret, 
    "refresh_token": refresh_token
}
access_token = requests.post(auth_url, data=auth_params).json().get("access_token")

if not access_token:
    raise Exception("Login Failed. Please check credentials.")
print("[SUCCESS] Login Successful!")
headers = {'Authorization': f'Zoho-oauthtoken {access_token}'}

# ==========================================
# 📥 SECTION 2: DOWNLOAD FRESH EVENING LEADS
# ==========================================
print("[*] Loading morning baseline from Google Sheets first...")

# First, load the morning baseline to get the Lead IDs
try:
    # Authenticate with Google Sheets
    scopes = [
        'https://www.googleapis.com/auth/spreadsheets',
        'https://www.googleapis.com/auth/drive'
    ]
    creds = Credentials.from_service_account_file(google_creds_file, scopes=scopes)
    gc = gspread.authorize(creds)
    
    # Open the spreadsheet and get Morning worksheet
    spreadsheet = gc.open_by_key(google_sheet_id)
    
    try:
        morning_worksheet = spreadsheet.worksheet("Morning")
        # Get all values from Morning sheet
        morning_data = morning_worksheet.get_all_values()
        
        if len(morning_data) < 2:
            raise ValueError("Morning sheet is empty! Please run morning.py first.")
        
        # Convert to DataFrame (first row is header)
        df_morning_baseline = pd.DataFrame(morning_data[1:], columns=morning_data[0])
        morning_lead_ids = df_morning_baseline["Lead_ID"].tolist()
        print(f"[SUCCESS] Loaded {len(morning_lead_ids)} lead IDs from Morning sheet")
        
    except gspread.exceptions.WorksheetNotFound:
        raise FileNotFoundError("[ERROR] 'Morning' sheet not found! Please run morning.py first.")

except FileNotFoundError as e:
    print(f"[ERROR] Google credentials file '{google_creds_file}' not found!")
    raise
except Exception as e:
    print(f"[ERROR] Error loading morning data from Google Sheets: {str(e)}")
    raise

# Now download ONLY those specific leads from Zoho CRM
print(f"[*] Downloading current data for {len(morning_lead_ids)} leads from morning...")
base_url = "https://www.zohoapis.in/crm/v2/Leads"
all_leads = []

# Download leads in batches (Zoho API allows searching by IDs)
batch_size = 50
for i in range(0, len(morning_lead_ids), batch_size):
    batch_ids = morning_lead_ids[i:i + batch_size]
    ids_param = ",".join(batch_ids)
    
    response = requests.get(f"{base_url}?ids={ids_param}", headers=headers)
    if response.status_code == 200:
        batch = response.json().get("data", [])
        if batch:
            all_leads.extend(batch)

print(f"[INFO] Downloaded current data for {len(all_leads)} leads")

# ==========================================
# 📝 SECTION 3: DOWNLOAD FRESH EVENING NOTES
# ==========================================
print("[*] Downloading Live Timeline Notes...")
notes_url = "https://www.zohoapis.in/crm/v2/Notes"
all_notes = []
page_number = 1
has_more = True

while has_more:
    response = requests.get(notes_url, headers=headers, params={'page': page_number, 'per_page': 200})
    if response.status_code == 200:
        batch = response.json().get("data", [])
        if batch:
            all_notes.extend(batch)
            page_number += 1
        else:
            has_more = False
    else:
        has_more = False

processed_notes = []
for note in all_notes:
    parent = note.get("Parent_Id")
    if isinstance(parent, dict) and note.get("$se_module") == "Leads":
        # Format note with metadata
        note_content = note.get("Note_Content", "")
        modified_time = note.get("Modified_Time", "")
        owner = note.get("Owner", {})
        owner_name = owner.get("name", "Unknown") if isinstance(owner, dict) else "Unknown"
        
        # Clean HTML tags from note content
        note_content = clean_html_and_format(note_content)
        
        # Format the datetime
        formatted_time = format_datetime(modified_time)
        
        # Create formatted note like: "Note content\nUPDATED\n21-02-2026 03:03PM\nby\nOwner Name"
        if note_content:
            formatted_note = f"{note_content}\nUPDATED\n{formatted_time}\nby\n{owner_name}"
        else:
            formatted_note = ""
        
        processed_notes.append({
            "Note_Lead_ID": parent.get("id"),
            "Note_Content": formatted_note
        })

# ==========================================
# 🎯 SECTION 4: COMBINE AND FLAG (PANDAS & NUMPY)
# ==========================================
if len(all_leads) > 0:
    # 1. Prepare Evening Leads Data
    df_evening_base = pd.DataFrame(all_leads)
    
    # Safely handle missing columns and clean HTML
    if "Lead_Status" not in df_evening_base.columns:
        df_evening_base["Lead_Status"] = "None"
    else:
        df_evening_base["Lead_Status"] = df_evening_base["Lead_Status"].fillna("None")
        
    if "Description" not in df_evening_base.columns:
        df_evening_base["Description"] = "None"
    else:
        df_evening_base["Description"] = df_evening_base["Description"].fillna("None")
        # Clean HTML tags and format description
        df_evening_base["Description"] = df_evening_base["Description"].apply(clean_html_and_format)
    
    if "Next_FollowUp" not in df_evening_base.columns:
        df_evening_base["Next_FollowUp"] = "None"
    else:
        df_evening_base["Next_FollowUp"] = df_evening_base["Next_FollowUp"].fillna("None")
        # Format Next_FollowUp from yyyy-mm-dd to dd-mm-yyyy
        def format_followup_date(date_str):
            if date_str and date_str != "None":
                try:
                    from datetime import datetime
                    dt = datetime.strptime(date_str, "%Y-%m-%d")
                    return dt.strftime("%d-%m-%Y")
                except:
                    return date_str
            return date_str
        df_evening_base["Next_FollowUp"] = df_evening_base["Next_FollowUp"].apply(format_followup_date)
    
    if "Edify_Course" not in df_evening_base.columns:
        df_evening_base["Edify_Course"] = "None"
    else:
        df_evening_base["Edify_Course"] = df_evening_base["Edify_Course"].fillna("None")
    
    if "Phone" not in df_evening_base.columns:
        df_evening_base["Phone"] = "None"
    else:
        df_evening_base["Phone"] = df_evening_base["Phone"].fillna("None")

    df_evening_base = df_evening_base.rename(columns={
        "id": "Evening_Lead_ID",
        "Lead_Status": "Current_Rating",
        "Description": "Current_Description",
        "Next_FollowUp": "Current_Next_FollowUp",
        "Edify_Course": "Current_Edify_Course",
        "Phone": "Current_Mobile"
    })[["Evening_Lead_ID", "Current_Rating", "Current_Description", "Current_Next_FollowUp", "Current_Edify_Course", "Current_Mobile"]]

    # 2. Attach Evening Notes
    if len(processed_notes) > 0:
        df_notes = pd.DataFrame(processed_notes)
        df_notes_combined = df_notes.groupby("Note_Lead_ID")["Note_Content"].apply(
            lambda x: "\n\n---\n\n".join(x.dropna().astype(str))
        ).reset_index(name="Current_Notes")
        
        df_evening = pd.merge(df_evening_base, df_notes_combined, left_on="Evening_Lead_ID", right_on="Note_Lead_ID", how="left")
        df_evening["Current_Notes"] = df_evening["Current_Notes"].fillna("No Notes")
        df_evening = df_evening.drop(columns=["Note_Lead_ID"])
    else:
        df_evening = df_evening_base.copy()
        df_evening["Current_Notes"] = "No Notes"

    # 3. Use the morning baseline we already loaded
    df_morning = df_morning_baseline.copy()
    
    # Ensure missing data is treated as text to avoid comparison errors
    df_morning["Morning_Rating"] = df_morning["Morning_Rating"].fillna("None")
    df_morning["Morning_Description"] = df_morning["Morning_Description"].fillna("None")
    df_morning["Morning_Notes"] = df_morning["Morning_Notes"].fillna("No Notes")
    df_morning["Morning_Next_FollowUp"] = df_morning["Morning_Next_FollowUp"].fillna("None")
    
    # Handle columns that might not exist in old morning data
    if "Edify_Course" not in df_morning.columns:
        df_morning["Edify_Course"] = "None"
    else:
        df_morning["Edify_Course"] = df_morning["Edify_Course"].fillna("None")
    
    if "Mobile" not in df_morning.columns:
        df_morning["Mobile"] = "None"
    else:
        df_morning["Mobile"] = df_morning["Mobile"].fillna("None")
    
    if "Morning_Timestamp" not in df_morning.columns:
        df_morning["Morning_Timestamp"] = "None"
    else:
        df_morning["Morning_Timestamp"] = df_morning["Morning_Timestamp"].fillna("None")

    # 🟢 THE FIX: Force both ID columns to be strings to prevent ValueError during merge
    df_morning["Lead_ID"] = df_morning["Lead_ID"].astype(str)
    df_evening["Evening_Lead_ID"] = df_evening["Evening_Lead_ID"].astype(str)

    # Left join Morning Baseline with Evening Data
    df_comparison = pd.merge(df_morning, df_evening, left_on="Lead_ID", right_on="Evening_Lead_ID", how="left")
    
    # Add evening timestamp
    df_comparison["Evening_Timestamp"] = datetime.now().strftime("%d-%m-%Y %I:%M%p")
    
    # Fill NaN for leads that might have disappeared by evening
    df_comparison["Current_Rating"] = df_comparison["Current_Rating"].fillna("None")
    df_comparison["Current_Description"] = df_comparison["Current_Description"].fillna("None")
    df_comparison["Current_Notes"] = df_comparison["Current_Notes"].fillna("No Notes")
    df_comparison["Current_Next_FollowUp"] = df_comparison["Current_Next_FollowUp"].fillna("None")
    df_comparison["Current_Edify_Course"] = df_comparison["Current_Edify_Course"].fillna("None")
    df_comparison["Current_Mobile"] = df_comparison["Current_Mobile"].fillna("None")

    # 4. 🟢 ENHANCED MANAGER'S AUDIT FLAG - TRACKS ALL CHANGES & NOTES
    def create_audit_summary(row):
        """Create detailed audit summary tracking ALL changes and note updates"""
        # Get all field values
        morning_rating = str(row["Morning_Rating"]).strip()
        current_rating = str(row["Current_Rating"]).strip()
        morning_desc = str(row["Morning_Description"]).strip()
        current_desc = str(row["Current_Description"]).strip()
        morning_notes = str(row["Morning_Notes"]).strip()
        current_notes = str(row["Current_Notes"]).strip()
        morning_followup = str(row.get("Morning_Next_FollowUp", "None")).strip()
        current_followup = str(row.get("Current_Next_FollowUp", "None")).strip()
        
        # Check if lead was deleted/not found in Zoho CRM
        if (current_rating in ["None", "nan"] and 
            current_desc in ["None", "nan", ""] and 
            current_notes in ["No Notes", "nan", ""]):
            if (morning_rating not in ["None", "nan"] or 
                morning_desc not in ["None", "nan", ""] or 
                morning_notes not in ["No Notes", "nan", ""]):
                return "🗑️ LEAD DELETED/CONVERTED\n⚠️ This lead was removed from Zoho CRM\n📋 Possible reasons:\n   • Converted to Deal\n   • Deleted by user\n   • Moved to another module"
        
        # Normalize empty values
        morning_desc = morning_desc if morning_desc and morning_desc != "None" and morning_desc != "nan" else ""
        current_desc = current_desc if current_desc and current_desc != "None" and current_desc != "nan" else ""
        morning_notes = morning_notes if morning_notes and morning_notes != "No Notes" and morning_notes != "nan" else ""
        current_notes = current_notes if current_notes and current_notes != "No Notes" and current_notes != "nan" else ""
        morning_followup = morning_followup if morning_followup and morning_followup != "None" and morning_followup != "nan" else ""
        current_followup = current_followup if current_followup and current_followup != "None" and current_followup != "nan" else ""
        
        # Track what changed
        rating_changed = morning_rating != current_rating
        desc_changed = morning_desc != current_desc
        followup_changed = morning_followup != current_followup
        notes_changed = morning_notes != current_notes
        
        # Count how many notes were added
        morning_note_count = morning_notes.count("UPDATED") if morning_notes else 0
        current_note_count = current_notes.count("UPDATED") if current_notes else 0
        notes_added = current_note_count > morning_note_count
        new_notes_count = current_note_count - morning_note_count if notes_added else 0
        
        # Build detailed audit report
        summary_parts = []
        changes_list = []
        violations = []
        
        # Track each change and whether notes were updated
        total_changes = 0
        
        # 1. Rating Change
        if rating_changed:
            total_changes += 1
            rating_hierarchy = {"Super Hot": 5, "Hot": 4, "Warm": 3, "Cold": 2, "None": 1}
            morning_level = rating_hierarchy.get(morning_rating, 0)
            current_level = rating_hierarchy.get(current_rating, 0)
            
            if current_level > morning_level:
                changes_list.append(f"📈 Rating UPGRADED: {morning_rating} → {current_rating}")
            elif current_level < morning_level:
                changes_list.append(f"📉 Rating DOWNGRADED: {morning_rating} → {current_rating}")
            else:
                changes_list.append(f"🔄 Rating CHANGED: {morning_rating} → {current_rating}")
            
            if not notes_added:
                violations.append("🚨 Rating changed WITHOUT new notes!")
        
        # 2. Description Change
        if desc_changed:
            total_changes += 1
            if not morning_desc and current_desc:
                changes_list.append("✍️ Description ADDED")
            elif morning_desc and not current_desc:
                changes_list.append("🗑️ Description REMOVED")
            else:
                changes_list.append("📝 Description UPDATED")
            
            if not notes_added:
                violations.append("🚨 Description changed WITHOUT new notes!")
        
        # 3. Follow-up Date Change
        if followup_changed:
            total_changes += 1
            if not morning_followup and current_followup:
                changes_list.append(f"📅 Follow-up Date SET: {current_followup}")
            elif morning_followup and not current_followup:
                changes_list.append("🗑️ Follow-up Date REMOVED")
            else:
                changes_list.append(f"📅 Follow-up Date CHANGED: {morning_followup} → {current_followup}")
            
            if not notes_added:
                violations.append("🚨 Follow-up date changed WITHOUT new notes!")
        
        # 4. Notes Update Status
        if notes_added:
            changes_list.append(f"✅ Notes UPDATED: Added {new_notes_count} new note(s)")
        elif notes_changed and not notes_added:
            changes_list.append("⚠️ Notes modified but count same")
        
        # Build final summary
        if total_changes == 0:
            summary_parts.append("😴 NO ACTIVITY - No changes detected")
        else:
            # Activity header
            if total_changes == 1:
                activity_level = "🟡 ACTIVITY DETECTED"
            elif total_changes == 2:
                activity_level = "🟠 MODERATE ACTIVITY"
            else:
                activity_level = "🟢 HIGH ACTIVITY"
            
            summary_parts.append(f"{activity_level} ({total_changes} change(s))")
            summary_parts.append("━━━━━━━━━━━━━━━━━━━━")
            
            # List all changes
            summary_parts.append("CHANGES MADE:")
            for change in changes_list:
                summary_parts.append(f"  • {change}")
            
            # Show violations
            if violations:
                summary_parts.append("")
                summary_parts.append("⚠️ POLICY VIOLATIONS:")
                for violation in violations:
                    summary_parts.append(f"  • {violation}")
                summary_parts.append("")
                summary_parts.append("❌ ACTION REQUIRED: Notes are MANDATORY for all updates!")
            else:
                if total_changes > 0 and notes_added:
                    summary_parts.append("")
                    summary_parts.append("✅ COMPLIANT: All changes properly documented")
        
        return "\n".join(summary_parts)
    
    # Apply the smart audit summary to each row
    df_comparison["Manager_Audit_Flag"] = df_comparison.apply(create_audit_summary, axis=1)

    # Select final columns
    final_columns = [
        "Lead_ID", "Lead_Name", "Mobile", "Lead_Owner", "Edify_Course", "Date", 
        "Morning_Timestamp", "Evening_Timestamp",
        "Morning_Rating", "Current_Rating", 
        "Morning_Next_FollowUp", "Current_Next_FollowUp",
        "Current_Description", "Current_Notes", "Manager_Audit_Flag"
    ]
    df_final_report = df_comparison[final_columns]

    # ==========================================
    # SECTION 5: UPLOAD TO GOOGLE SHEETS
    # ==========================================
    print("\n[*] Uploading evening audit to Google Sheets...")
    
    try:
        # Try to get or create "Evening" worksheet
        try:
            evening_worksheet = spreadsheet.worksheet("Evening")
            # Clear existing data
            evening_worksheet.clear()
            print("[SUCCESS] Cleared old data from 'Evening' sheet")
        except gspread.exceptions.WorksheetNotFound:
            evening_worksheet = spreadsheet.add_worksheet(title="Evening", rows=1000, cols=20)
            print("[SUCCESS] Created new 'Evening' sheet")
        
        # Upload data to Google Sheets
        evening_worksheet.update([df_final_report.columns.values.tolist()] + df_final_report.values.tolist())
        
        # Apply beautiful formatting
        print("[*] Applying beautiful formatting...")
        
        num_rows = len(df_final_report) + 1
        num_cols = len(df_final_report.columns)
        
        # Build all formatting requests in one batch
        requests_list = []
        
        # 1. Freeze header row
        requests_list.append({
            "updateSheetProperties": {
                "properties": {
                    "sheetId": evening_worksheet.id,
                    "gridProperties": {"frozenRowCount": 1}
                },
                "fields": "gridProperties.frozenRowCount"
            }
        })
        
        # 2. Format header row - Dark blue background, white bold text
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": evening_worksheet.id,
                    "startRowIndex": 0,
                    "endRowIndex": 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.1, "green": 0.3, "blue": 0.7},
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
        for i, col in enumerate(df_final_report.columns):
            if col in ["Current_Description", "Current_Notes"]:
                width = 300
            elif col == "Manager_Audit_Flag":
                width = 400  # Extra wide for audit flag
            elif col in ["Lead_Name", "Edify_Course"]:
                width = 150
            elif col in ["Mobile", "Morning_Timestamp", "Evening_Timestamp"]:
                width = 150
            elif col in ["Date", "Morning_Next_FollowUp", "Current_Next_FollowUp"]:
                width = 120
            else:
                width = 130
            
            requests_list.append({
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": evening_worksheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": i,
                        "endIndex": i + 1
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize"
                }
            })
        
        # 4. Color-code rows based on Current_Rating (IMPRESSIVE!)
        current_rating_col_idx = df_final_report.columns.get_loc("Current_Rating")
        audit_flag_col_idx = df_final_report.columns.get_loc("Manager_Audit_Flag")
        
        for row_num in range(1, num_rows):
            # Get the rating and audit flag for this row
            rating = df_final_report.iloc[row_num - 1]["Current_Rating"]
            audit_flag = df_final_report.iloc[row_num - 1]["Manager_Audit_Flag"]
            
            # Check if lead was deleted first
            if "LEAD DELETED" in str(audit_flag):
                # DARK GRAY for deleted leads - special case
                bg_color = {"red": 0.6, "green": 0.6, "blue": 0.6}
            # Set color based on rating - VIBRANT COLORS!
            elif rating in ["Cold", "None"]:
                # DARK RED for Cold/None leads - needs immediate attention!
                bg_color = {"red": 0.9, "green": 0.3, "blue": 0.3}
            elif rating == "Warm":
                # BRIGHT ORANGE for Warm leads - good progress
                bg_color = {"red": 1.0, "green": 0.7, "blue": 0.3}
            elif rating in ["Hot", "Super"]:
                # DARK GREEN for Hot/Super leads - excellent!
                bg_color = {"red": 0.4, "green": 0.85, "blue": 0.4}
            else:
                # Light gray for any other rating
                bg_color = {"red": 0.9, "green": 0.9, "blue": 0.9}
            
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": evening_worksheet.id,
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
        
        # 5. Center align Date, Rating, Mobile, Timestamp, and Next_FollowUp columns
        date_col_idx = df_final_report.columns.get_loc("Date")
        morning_rating_col_idx = df_final_report.columns.get_loc("Morning_Rating")
        current_rating_col_idx = df_final_report.columns.get_loc("Current_Rating")
        morning_followup_col_idx = df_final_report.columns.get_loc("Morning_Next_FollowUp")
        current_followup_col_idx = df_final_report.columns.get_loc("Current_Next_FollowUp")
        mobile_col_idx = df_final_report.columns.get_loc("Mobile")
        morning_timestamp_col_idx = df_final_report.columns.get_loc("Morning_Timestamp")
        evening_timestamp_col_idx = df_final_report.columns.get_loc("Evening_Timestamp")
        
        for col_idx in [date_col_idx, morning_rating_col_idx, current_rating_col_idx, morning_followup_col_idx, current_followup_col_idx, mobile_col_idx, morning_timestamp_col_idx, evening_timestamp_col_idx]:
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": evening_worksheet.id,
                        "startRowIndex": 1,
                        "endRowIndex": num_rows,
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
        
        # 6. Special formatting for Manager_Audit_Flag column - Light yellow with wrap
        audit_col_idx = df_final_report.columns.get_loc("Manager_Audit_Flag")
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": evening_worksheet.id,
                    "startRowIndex": 1,
                    "endRowIndex": num_rows,
                    "startColumnIndex": audit_col_idx,
                    "endColumnIndex": audit_col_idx + 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 1.0, "green": 0.98, "blue": 0.8},
                        "textFormat": {"fontSize": 10},
                        "verticalAlignment": "TOP",
                        "wrapStrategy": "WRAP"
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment,wrapStrategy)"
            }
        })
        
        # Apply all formatting in one batch
        spreadsheet.batch_update({"requests": requests_list})
        
        print(f"\n[SUCCESS] Evening audit uploaded to Google Sheets!")
        print(f"[LINK] View at: https://docs.google.com/spreadsheets/d/{google_sheet_id}")
        print(f"[INFO] Total leads processed: {len(df_final_report)}")
        print("[INFO] Beautiful formatting applied!")
        print("[INFO] Red flags highlighted in red, high activity in green!")
        print("-----------------------------------------------------")
        
        # Preview specific columns to check flags
        print(df_final_report[["Lead_Name", "Morning_Rating", "Current_Rating", "Manager_Audit_Flag"]].head(10))
        
    except FileNotFoundError:
        print(f"[ERROR] Google credentials file '{google_creds_file}' not found!")
        print("Cannot proceed without Google Sheets access.")
        raise
    except Exception as e:
        print(f"[ERROR] Error uploading to Google Sheets: {str(e)}")
        print("Cannot proceed without Google Sheets access.")
        raise

else:
    print("[WARNING] No leads found in the evening pull.")