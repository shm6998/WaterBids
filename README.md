# WaterBid

Business development and compliance tools for water and environmental professionals, built on free public government data.

**Live app:** [waterbid.streamlit.app](https://waterbid.streamlit.app/?embed=true)

WaterBid helps small environmental consulting, engineering, and contracting firms:

- **Find work.** Search contract and grant notices from NYC City Record, SAM.gov, and Grants.gov, scored for environmental relevance.
- **Track bids.** Save notices to a watchlist with a bid status and notes, export deadlines to your calendar, and let a scheduled monitor alert you when an agency changes a deadline.
- **Size the market.** See who has won similar federal contracts and for how much (USAspending.gov).
- **Research facilities.** Look up a discharger's permit limits, reported DMR values, and violations (EPA ECHO), or a drinking water system's violation history (EPA SDWIS).
- **Screen SPCC applicability.** Total countable oil storage, apply exclusions, and check the federal thresholds and qualified-facility tiers (40 CFR Part 112).
- **Prepare DMR calculations.** Import lab results from CSV, then get monthly averages (arithmetic, daily, flow-weighted, and duration-weighted), limit comparisons, and mass loading, with PDF and CSV export.

> WaterBid provides preliminary decision support. It does not make regulatory determinations. The official notice, permit, or regulation always governs.

## Data sources

| Source | Used for | Key required |
| --- | --- | --- |
| [NYC Open Data, City Record](https://data.cityofnewyork.us/d/dg92-zbpx) | Municipal solicitations | No |
| [SAM.gov Opportunities API](https://open.gsa.gov/api/get-opportunities-public-api/) | Federal solicitations | Yes (free) |
| [Grants.gov search API](https://www.grants.gov/api) | Federal grants | No |
| [USAspending.gov API](https://api.usaspending.gov/) | Historical contract awards | No |
| [EPA ECHO](https://echo.epa.gov/tools/web-services) | NPDES facilities, limits, and DMR history | No |
| [EPA Envirofacts SDWIS](https://www.epa.gov/enviro/web-services) | Public water systems and violations | No |

## Getting started

Requires Python 3.11 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens at <http://localhost:8501>. On first run the notice database is empty. Open **Opportunities → Collect latest notices** to load data, or run the collector:

```bash
python -m scripts.collect            # NYC, SAM.gov, and Grants.gov
python -m scripts.collect nyc grants # selected sources only
```

### SAM.gov API key

Federal solicitations need a free SAM.gov API key. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and add your key, or set the `SAM_API_KEY` environment variable. Every other source works without a key.

### Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `SAM_API_KEY` | none | SAM.gov API key (environment variable or `secrets.toml`) |
| `WATERBID_DATA_DIR` | `./data` | Folder for the database and monitor lock |
| `WATERBID_DB` | `$WATERBID_DATA_DIR/waterbid_data.sqlite3` | SQLite database path |

## Deadline monitoring

The monitor runs once and exits, so schedule it:

```bash
python -m scripts.monitor
```

Each run refreshes every watchlisted notice from its source, compares the source deadline against the last verified baseline, and records any change as an event. It then delivers pending alerts (a Windows notification on Windows, a log entry elsewhere). Several safeguards keep the results reliable:

- A deadline is only verified from a record collected within the last 48 hours. Stale, missing, malformed, and future timestamps are skipped, never treated as changes.
- Each change event and its baseline update are written in a single transaction, and repeat runs do not duplicate events.
- An alert that fails to deliver stays queued and is retried on the next run.
- Every stage is recorded, and the Watchlist page shows the result of the last run.

**Windows Task Scheduler:** create a task that runs `python -m scripts.monitor` with *Start in* set to the project folder.
**cron:** `0 7 * * * cd /path/to/WaterBid && .venv/bin/python -m scripts.monitor`

## Deploying to Streamlit Community Cloud

1. Push this repository to GitHub. `.gitignore` already excludes `secrets.toml`, the `data/` folder, and `_archive/`.
2. At [share.streamlit.io](https://share.streamlit.io), create an app from the repository with `app.py` as the entry point.
3. Under **Settings → Secrets**, add `SAM_API_KEY = "…"`.

Community Cloud storage is temporary: the database resets whenever the app restarts, and scheduled jobs do not run there. The hosted app works well as a live search and lookup tool. Use **Collect latest notices** after each restart. For a persistent watchlist and automatic deadline alerts, run the monitor on a machine or server with persistent storage.

## Accounts and subscriptions (hosted mode)

On its own, WaterBid is a single-user app. Adding secrets turns on hosted mode for a public website:

- **Sign-in** with Google, Microsoft, or email and password, through Auth0 and Streamlit's built-in login.
- **Per-account data** in Postgres (Neon): each customer has a private watchlist and saved searches.
- **WaterBid Pro** ($3/month through Stripe): email alerts when a tracked deadline changes, and saved searches with a daily email of new matching opportunities.
- **A daily GitHub Actions job** (`.github/workflows/daily.yml`) collects notices, checks every account's deadlines, and sends the emails.

Step-by-step instructions: [docs/hosted-setup.md](docs/hosted-setup.md).

## Project layout

```
app.py                  Streamlit entry point and navigation
ui/                     One module per page
waterbid/
  sources/              API clients: nyc, sam, grants, usaspending, echo, sdwis
  validation.py         Parsing and validation shared by every source
  matching.py           Relevance scoring (keywords and NAICS)
  search.py             Normalize, validate, score, filter, deduplicate
  db.py                 Storage (SQLite locally, Postgres when hosted)
  accounts.py, billing.py  Sign-in accounts and Stripe subscriptions
  digest.py             Daily saved-search emails
  monitor.py            Watchlist deadline monitoring
  notifications.py      Alert delivery
  spcc.py, dmr.py       Regulatory screening and calculations
  reports.py            PDF reports
  ics.py                Calendar export of watchlist deadlines
scripts/                Command-line collector and monitor
tests/                  pytest suite
```

## Development

```bash
pip install -r requirements-dev.txt
pytest
ruff check .
```

The tests run offline. They cover the SPCC thresholds at their boundaries (54/55 and 1,320/1,321 gallons), the DMR averaging methods against worked examples, input validation, relevance scoring, response parsing for every source, monitor behavior with stale, future, and malformed timestamps, notification retries, and PDF generation.

## Limitations

- Coverage is limited to the sources above. Most state, municipal, and utility procurement portals are not included.
- Relevance is a transparent keyword and NAICS heuristic, not a judgment of fit.
- The monitor tracks deadline changes only, not amendments, cancellations, or changes to attachments.
- SPCC and DMR results depend on the information entered and do not apply state-specific rules or permit-specific conditions such as nondetect handling.
