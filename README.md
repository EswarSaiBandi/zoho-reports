# Zoho CRM Lead Tracking System

Automated system to track Zoho CRM lead changes and detect suspicious rating updates.

## 🚀 Quick Start

### Daily Usage

**Morning (Start of Day):**
```bash
python morning.py
```

**Evening (End of Day):**
```bash
python evining.py
```

## 📊 Google Sheet

All data is saved to: https://docs.google.com/spreadsheets/d/1CCAlU20eItaKrYuWzevZP7G0HojeRxa9A0bPRAjY9jc/edit?usp=sharing

- **Morning Tab**: Baseline snapshot
- **Evening Tab**: Comparison with audit flags

## 🎯 Audit Flags

| Flag | Meaning |
|------|---------|
| `[FLAG]` | Rating changed without description/notes update (needs review) |
| `[VALID]` | Rating changed with proper documentation |
| `[NO CHANGE]` | No rating change |

## ⚙️ Setup (One-time)

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure credentials:**
   - Edit `.env` file with your Zoho and Google credentials
   - Ensure `credentials.json` is in the project folder

3. **Grant Google Sheets access:**
   - Open your Google Sheet
   - Share with: `slack-sheets-bot@slack-hourly-reports.iam.gserviceaccount.com`
   - Permission: Editor

## 📁 Files

- `morning.py` - Morning baseline script
- `evining.py` - Evening comparison script
- `.env` - Credentials (never commit!)
- `credentials.json` - Google service account (never commit!)
- `requirements.txt` - Python dependencies

## 🔐 Security

Never commit `.env` or `credentials.json` to version control. These files are protected by `.gitignore`.

## ℹ️ Notes

- Internet connection required
- Run `morning.py` before `evining.py` each day
- All data stored in Google Sheets (no local CSV files)
