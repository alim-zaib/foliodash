# Foliodash

**Trading 212 + Google Sheets Personal Finance Tracker**

A local-first Python CLI that pulls your Trading 212 portfolio data, stores it in SQLite, computes monthly investment rollups, and pushes everything into a Google Spreadsheet — where it lives alongside your manual budget, pension tracking, and bank spending.

> **Note**: This project is personalised to how I track and view my finances (UK tax brackets, student loan Plan 2, pension tracking, specific budget categories). You're welcome to fork and adapt it, but it's built around my workflow rather than being a general-purpose tool.

---

## Quick Start

```bash
# 1. Clone and enter
git clone https://github.com/alim-zaib/foliodash.git
cd foliodash

# 2. Create virtual environment
python -m venv .venv
source .venv/bin/activate   # Linux/macOS
# .venv\Scripts\activate    # Windows

# 3. Install
pip install -e ".[dev]"

# 4. Configure
cp .env.example .env
# Edit .env with your API key, Sheet ID, and service account path

# 5. Run
foliodash run-all
```

---

## Prerequisites

- **Python 3.11+**
- **Git**
- A **Trading 212** account with API access enabled
- A **Google Cloud** project with the Sheets API enabled
- A **Google Service Account** JSON key file

---

## Setup Guide

### Step 1: Trading 212 API Key

1. Log into [Trading 212](https://www.trading212.com/).
2. Go to **Settings → API (beta)**.
3. Generate a new API key.
4. **Important**: Select **read-only** permissions. Do not enable trading.
5. **Recommended**: Restrict the key to your machine's public IP address.
6. Copy the key into your `.env` file as `T212_API_KEY`.

> **Security note**: The demo environment (`T212_ENV=demo`) uses a separate API key from live. Start with demo to verify everything works before switching to live.

### Step 2: Google Service Account

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create a new project (or use an existing one).
3. Enable the **Google Sheets API** and **Google Drive API**:
   - Navigate to **APIs & Services → Library**.
   - Search for each API and click **Enable**.
4. Create a **Service Account**:
   - Go to **APIs & Services → Credentials**.
   - Click **Create Credentials → Service Account**.
   - Give it a name (e.g., `foliodash-sheets`).
   - No roles needed (it accesses sheets, not GCP resources).
   - Click **Done**.
5. Create a **JSON key**:
   - Click into the service account.
   - Go to **Keys → Add Key → Create new key → JSON**.
   - Save the downloaded file somewhere safe (e.g., `~/.config/foliodash/service-account.json`).
   - **Never commit this file to git.**
6. Set `GOOGLE_SERVICE_ACCOUNT_JSON` in `.env` to the path of this file.

### Step 3: Google Spreadsheet

1. Create a new Google Spreadsheet (or use an existing one).
2. Copy the **Spreadsheet ID** from the URL:
   ```
   https://docs.google.com/spreadsheets/d/SPREADSHEET_ID_HERE/edit
   ```
3. Set `SHEET_ID` in `.env`.
4. **Share the spreadsheet** with the service account email (found in the JSON key file under `client_email`) — give it **Editor** access.

### Step 4: Configuration

Copy the example and fill in your values:

```bash
cp .env.example .env
```

```ini
# .env
T212_ENV=demo                    # demo or live
T212_API_KEY=your-api-key-here

DB_PATH=data/t212.sqlite
TIMEZONE=Europe/London

SHEET_ID=your-spreadsheet-id
GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json
```

---

## Usage

### Commands

| Command | What it does |
|---|---|
| `foliodash sync` | Fetch data from Trading 212 API → store in SQLite |
| `foliodash rollup` | Recompute monthly rollup table from stored data |
| `foliodash sheets-push` | Push all tabs to Google Sheets |
| `foliodash sheets-push-data` | Push only T212 data tabs |
| `foliodash sheets-push-personal` | Push only personal tabs (Budget, Overview) |
| `foliodash sheets-push-personal --force` | Recreate personal tabs (updates formulas/formatting, preserves your inputs) |
| `foliodash run-all` | Run sync → rollup → export → sheets-push in sequence |
| `foliodash export` | Write CSV files to the exports/ directory |
| `foliodash import-spending <pdf>` | Import spending transactions from a bank statement PDF |

### Common Options

```bash
foliodash sync --verbose          # Debug-level logging
foliodash sheets-push --dry-run   # Preview without writing
foliodash run-all --env-file path/to/other.env
```

---

## Google Sheet Tabs

### Data tabs (overwritten on each push)

| Tab | Contents |
|---|---|
| `T212` | Combined dashboard — portfolio overview, current holdings, and monthly summary in one tab |

### Personal tabs (created once, never overwritten unless `--force`)

| Tab | Purpose |
|---|---|
| `Budget` | UK tax calculator (2025/26 brackets), monthly budget by category, subscription tracker, pension value, and student loan tracking |
| `Overview` | Net worth summary — pulls investments from T212, pension from Budget, plus manual cash/savings inputs. Shows net worth both with and without liabilities |

Yellow-highlighted cells are for your manual input. When you run `--force`, these values are saved and restored automatically.

### Tabs you manage manually

| Tab | Purpose |
|---|---|
| `Spending_Transactions` | Paste your bank statement exports here |

---

## What's Personalised

If you fork this, you'll likely want to change:

- **Tax formulas** in `sheets_service.py` — hardcoded to UK 2025/26 income tax, NI, and student loan Plan 2 rates
- **Budget categories** — Rent, Bills, Groceries, Transport, Eating Out, Subscriptions, Shopping, Savings & Investments, Fun & Entertainment, Other
- **Currency** — displayed as GBP (£)
- **Timezone** — defaults to `Europe/London` (handles BST/GMT transitions)
- **Bank statement PDF parser** — built for a specific bank format in `spending_service.py`

---

## Monthly Rollup

The rollup table aggregates your investment activity by calendar month:

| Column | Meaning |
|---|---|
| `contributions` | Total deposited (positive) |
| `withdrawals` | Total withdrawn (positive = money left account) |
| `fees` | Total fees paid (positive = cost) |
| `dividends` | Total dividend income received |
| `month_end_total_value` | Portfolio total value at end of month |
| `net_contribution` | contributions − withdrawals − fees |

### Sign Convention

- **In the database**: deposits are positive, withdrawals and fees are negative.
- **In the rollup and sheets**: `withdrawals` and `fees` show the magnitude (positive), so `net_contribution` can be negative if you withdrew more than you deposited.
- **Spending tab**: income is positive, spending is negative.

---

## Scheduling (Windows Task Scheduler)

1. Open **Task Scheduler** (`taskschd.msc`).
2. Click **Create Basic Task**.
3. Set trigger to **Daily** at your preferred time (e.g., 8:00 AM).
4. Action: **Start a program**.
5. Program/script: `C:\path\to\foliodash\.venv\Scripts\foliodash.exe`
6. Arguments: `run-all`
7. Start in: `C:\path\to\foliodash`
8. Under **Settings**, enable "Run task as soon as possible after a scheduled start is missed".

For Linux/macOS, use cron:

```cron
0 8 * * * cd /path/to/foliodash && .venv/bin/foliodash run-all >> logs/foliodash.log 2>&1
```

---

## Security Notes

- **Read-only API key only.** Never enable trading permissions.
- **Restrict API key by IP** in your Trading 212 settings.
- **Never commit `.env` or service account JSON.** Both are in `.gitignore`.
- The app never stores your Trading 212 username or password.
- The Google Service Account only has access to spreadsheets you explicitly share with it.

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `401 Unauthorized` | Check your API key in `.env`. Ensure it's for the correct environment (demo/live). |
| `429 Too Many Requests` | The app handles this with automatic backoff. If persistent, wait a few minutes. |
| Google Sheets permission error | Ensure the spreadsheet is shared with the service account email as Editor. |
| Missing tabs in Google Sheets | Run `foliodash sheets-push` — it creates missing tabs automatically. |
| Stale data warning | Your last sync was >24h ago. Run `foliodash sync` first. |
| Wrong tax/NI calculations | Run `foliodash sheets-push-personal --force` to update formulas. |

---

## Development

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Run tests
pytest -v

# Lint and format
ruff check .
ruff format .
```

---

## Project Structure

```
foliodash/
├── src/foliodash/          # Main package
│   ├── cli.py              # CLI commands (typer)
│   ├── config.py           # Settings from .env
│   ├── http_client.py      # httpx + retry logic
│   ├── t212_api.py         # T212 API client
│   ├── db.py               # Database setup
│   ├── models.py           # SQLModel table definitions
│   └── services/
│       ├── sync_service.py     # T212 API → SQLite
│       ├── rollup_service.py   # Monthly aggregation
│       ├── export_service.py   # CSV export
│       ├── sheets_service.py   # Google Sheets push
│       └── spending_service.py # Bank PDF import
├── tests/                  # Test suite
├── data/                   # SQLite database (gitignored)
├── exports/                # CSV exports (gitignored)
├── .env.example            # Config template
└── pyproject.toml          # Project metadata + dependencies
```

---

## License

MIT
