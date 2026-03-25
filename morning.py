import requests
import pandas as pd
from datetime import datetime
import os
import sys
import re
from dotenv import load_dotenv
import gspread
from google.oauth2.service_account import Credentials
from dateutil import parser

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

print("[*] Generating Access Token...")
auth_url = "https://accounts.zoho.in/oauth/v2/token"
auth_params = {
    "grant_type": "refresh_token", 
    "client_id": client_id, 
    "client_secret": client_secret, 
    "refresh_token": refresh_token
}
access_token = requests.post(auth_url, data=auth_params).json().get("access_token")

if not access_token:
    raise Exception("Login Failed. Please check your credentials.")
print("[SUCCESS] Login Successful!")
headers = {'Authorization': f'Zoho-oauthtoken {access_token}'}

# ==========================================
# 📥 SECTION 2: DOWNLOAD LEADS
# ==========================================
print("[*] Downloading Follow-up Leads...")
base_url = "https://www.zohoapis.in/crm/v2/Leads"
all_leads_raw = []
page_number = 1
has_more = True

# Download all leads first (no filter in API call)
while has_more:
    response = requests.get(base_url, headers=headers, params={'page': page_number, 'per_page': 200})
    if response.status_code == 200:
        batch = response.json().get("data", [])
        if batch:
            all_leads_raw.extend(batch)
            page_number += 1
        else:
            has_more = False
    else:
        has_more = False

# Filter for follow-up leads (Next_FollowUp = today)
today = datetime.now().strftime("%Y-%m-%d")
all_leads = [lead for lead in all_leads_raw if lead.get("Next_FollowUp") == today]

print(f"[INFO] Total leads downloaded: {len(all_leads_raw)}")
print(f"[INFO] Follow-up leads for today ({today}): {len(all_leads)}")

# ==========================================
# 📝 SECTION 3: DOWNLOAD THE "NOTES" TIMELINE
# ==========================================
print("[*] Downloading Timeline Notes...")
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

# Extract the Lead ID from each note safely with formatting
processed_notes = []
for note in all_notes:
    parent = note.get("Parent_Id")
    # We only want notes that belong to Leads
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
# 🎯 SECTION 4: COMBINE AND SELECT COLUMNS (PANDAS)
# ==========================================
if len(all_leads) > 0:
    # 1. Convert Leads to Pandas DataFrame
    df_leads = pd.DataFrame(all_leads)
    
    # 2. Safely handle missing columns and clean HTML
    if "Lead_Status" not in df_leads.columns:
        df_leads["Lead_Status"] = "None"
    else:
        df_leads["Lead_Status"] = df_leads["Lead_Status"].fillna("None")
        
    if "Description" not in df_leads.columns:
        df_leads["Description"] = "None"
    else:
        df_leads["Description"] = df_leads["Description"].fillna("None")
        # Clean HTML tags and format description
        df_leads["Description"] = df_leads["Description"].apply(clean_html_and_format)
    
    if "Next_FollowUp" not in df_leads.columns:
        df_leads["Next_FollowUp"] = "None"
    else:
        df_leads["Next_FollowUp"] = df_leads["Next_FollowUp"].fillna("None")
        # Format Next_FollowUp from yyyy-mm-dd to dd-mm-yyyy
        def format_followup_date(date_str):
            if date_str and date_str != "None":
                try:
                    dt = datetime.strptime(date_str, "%Y-%m-%d")
                    return dt.strftime("%d-%m-%Y")
                except:
                    return date_str
            return date_str
        df_leads["Next_FollowUp"] = df_leads["Next_FollowUp"].apply(format_followup_date)
    
    if "Edify_Course" not in df_leads.columns:
        df_leads["Edify_Course"] = "None"
    else:
        df_leads["Edify_Course"] = df_leads["Edify_Course"].fillna("None")
    
    if "Phone" not in df_leads.columns:
        df_leads["Phone"] = "None"
    else:
        df_leads["Phone"] = df_leads["Phone"].fillna("None")
    
    # 3. Extract nested JSON data (Equivalent to Spark's get_json_object)
    def extract_owner_name(owner_data):
        if isinstance(owner_data, dict):
            return owner_data.get("name", "Unknown")
        return "Unknown"
    
    df_leads["Lead_Owner"] = df_leads["Owner"].apply(extract_owner_name)
    df_leads["Date"] = datetime.now().strftime("%d-%m-%Y")
    df_leads["Timestamp"] = datetime.now().strftime("%d-%m-%Y %I:%M%p")

    # 4. Rename and select specific columns
    df_morning = df_leads.rename(columns={
        "id": "Lead_ID",
        "Full_Name": "Lead_Name",
        "Lead_Status": "Morning_Rating",
        "Description": "Morning_Description",
        "Next_FollowUp": "Morning_Next_FollowUp",
        "Edify_Course": "Edify_Course",
        "Phone": "Mobile",
        "Timestamp": "Morning_Timestamp"
    })[["Lead_ID", "Lead_Name", "Mobile", "Lead_Owner", "Edify_Course", "Date", "Morning_Timestamp", "Morning_Rating", "Morning_Description", "Morning_Next_FollowUp"]]

    # 5. Process and Join Notes
    if len(processed_notes) > 0:
        df_notes = pd.DataFrame(processed_notes)
        
        # Group by Lead ID and concatenate strings with line breaks
        df_notes_combined = df_notes.groupby("Note_Lead_ID")["Note_Content"].apply(
            lambda x: "\n\n---\n\n".join(x.dropna().astype(str))
        ).reset_index(name="Morning_Notes")
        
        # Left Join the notes onto the leads
        df_final = pd.merge(df_morning, df_notes_combined, left_on="Lead_ID", right_on="Note_Lead_ID", how="left")
        
        # Fill missing notes with default text and drop the extra ID column
        df_final["Morning_Notes"] = df_final["Morning_Notes"].fillna("No Notes")
        df_final = df_final.drop(columns=["Note_Lead_ID"])
    else:
        # If no notes exist at all
        df_final = df_morning.copy()
        df_final["Morning_Notes"] = "No Notes"

    # ==========================================
    # SECTION 5: UPLOAD TO GOOGLE SHEETS
    # ==========================================
    print("\n[*] Uploading to Google Sheets...")
    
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
        
        # Try to get or create "Morning" worksheet
        try:
            worksheet = spreadsheet.worksheet("Morning")
            # Clear existing data
            worksheet.clear()
            print("✅ Cleared old data from 'Morning' sheet")
        except gspread.exceptions.WorksheetNotFound:
            worksheet = spreadsheet.add_worksheet(title="Morning", rows=1000, cols=20)
            print("✅ Created new 'Morning' sheet")
        
        # Upload data to Google Sheets
        worksheet.update([df_final.columns.values.tolist()] + df_final.values.tolist())
        
        # Apply beautiful formatting
        print("[*] Applying beautiful formatting...")
        
        num_rows = len(df_final) + 1
        num_cols = len(df_final.columns)
        
        # Build all formatting requests in one batch
        requests_list = []
        
        # 1. Freeze header row
        requests_list.append({
            "updateSheetProperties": {
                "properties": {
                    "sheetId": worksheet.id,
                    "gridProperties": {"frozenRowCount": 1}
                },
                "fields": "gridProperties.frozenRowCount"
            }
        })
        
        # 2. Format header row (row 1) - Blue background, white bold text
        requests_list.append({
            "repeatCell": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 0,
                    "endRowIndex": 1
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.2, "green": 0.4, "blue": 0.8},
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
        for i, col in enumerate(df_final.columns):
            if col in ["Morning_Description", "Morning_Notes"]:
                width = 300
            elif col in ["Lead_Name", "Edify_Course"]:
                width = 150
            elif col in ["Mobile", "Morning_Timestamp"]:
                width = 150
            elif col in ["Date", "Morning_Next_FollowUp"]:
                width = 120
            else:
                width = 130
            
            requests_list.append({
                "updateDimensionProperties": {
                    "range": {
                        "sheetId": worksheet.id,
                        "dimension": "COLUMNS",
                        "startIndex": i,
                        "endIndex": i + 1
                    },
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize"
                }
            })
        
        # 4. Zebra striping - alternate row colors
        for row_num in range(1, num_rows):
            if row_num % 2 == 0:
                bg_color = {"red": 0.95, "green": 0.95, "blue": 0.95}  # Light gray
            else:
                bg_color = {"red": 1.0, "green": 1.0, "blue": 1.0}  # White
            
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": worksheet.id,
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
        date_col_idx = df_final.columns.get_loc("Date")
        rating_col_idx = df_final.columns.get_loc("Morning_Rating")
        next_followup_col_idx = df_final.columns.get_loc("Morning_Next_FollowUp")
        mobile_col_idx = df_final.columns.get_loc("Mobile")
        timestamp_col_idx = df_final.columns.get_loc("Morning_Timestamp")
        
        for col_idx in [date_col_idx, rating_col_idx, next_followup_col_idx, mobile_col_idx, timestamp_col_idx]:
            requests_list.append({
                "repeatCell": {
                    "range": {
                        "sheetId": worksheet.id,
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
        
        # Apply all formatting in one batch
        spreadsheet.batch_update({"requests": requests_list})
        
        print(f"\n[SUCCESS] Morning data uploaded to Google Sheets!")
        print(f"[LINK] View at: https://docs.google.com/spreadsheets/d/{google_sheet_id}")
        print(f"[INFO] Total leads uploaded: {len(df_final)}")
        print("[INFO] Beautiful formatting applied!")
        print("-----------------------------------------------------")
        
        # Preview strictly the requested columns
        print(df_final[["Lead_Name", "Morning_Description", "Morning_Notes"]].head(10))
        
    except FileNotFoundError:
        print(f"[ERROR] Google credentials file '{google_creds_file}' not found!")
        print("Cannot proceed without Google Sheets access.")
        raise
    except Exception as e:
        print(f"[ERROR] Error uploading to Google Sheets: {str(e)}")
        print("Cannot proceed without Google Sheets access.")
        raise

else:
    print("[WARNING] No leads found.")