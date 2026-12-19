# E-waste collections database

Records of the e-waste that organisations deliver to ICT Authority, built from `Grand_Summary_of_Devices_Collected_1.xlsx` and its December 2026 updates, the latest being `Grand Summary of Devices Collected.xlsx` (16 sheets, FY2022-23 to FY2026-27, deliveries to 18 Dec 2026).

There are three ways in:

- **The website** (`app.py`): for everyone. Look at the figures, search deliveries, add new ones from an Excel sheet, download exports.
- **The command line** (`ewaste.py`): for the person who maintains the data. Everything the website does, plus corrections and deletions.
- **The notebook** (`ewaste_analysis.ipynb`): the same charts as the website, for analysis in Jupyter.

The website and the command line read and write the online database on **Supabase (Postgres)**, set by `DATABASE_URL` in `.env`. `ewaste.db` is kept as the offline copy and the rollback: set `USE_SQLITE=1` to use it instead. The notebook still reads `ewaste.db`. See [MIGRATION.md](MIGRATION.md) for setup, verification, rollback and deployment.

| File | What it is |
| --- | --- |
| `ewaste.db` | The original SQLite database: the offline copy and rollback (`USE_SQLITE=1`). |
| `db.py` | Where the database is: builds the connection from `DATABASE_URL`, or uses `ewaste.db` with `USE_SQLITE=1`. |
| `.env` / `.env.example` | Your Supabase connection string (`.env`, never committed) and a template for it. `set_database_url.py` fills it in safely. |
| `pg_schema.sql` | The Postgres tables, views, triggers and row level security. |
| `migrate_sqlite_to_postgres.py`, `verify_migration.py` | Copy `ewaste.db` into Supabase, and check the copy matches. |
| `app.py` | The website. |
| `run_app.bat` | Double-click to start the website. |
| `.streamlit/config.toml` | Website settings: port 8501, upload limit, brand colours. |
| `ewaste.py` | Command-line tool to retrieve, add, update, delete, import and export. Python 3; Excel import/export also needs `openpyxl`. |
| `schema.sql` | Table, trigger and view definitions, for reference or to rebuild an empty database. |
| `ewaste_analysis.ipynb` | Jupyter notebook that reads `ewaste.db` and draws the trend charts. Saved with its charts already drawn. |
| `requirements.txt` | Python packages for the website and the notebook. |
| `etl/` | The scripts that built the database from the original workbook. |

Keep `ewaste.db`, `ewaste.py` and `app.py` in the same folder. All commands below run from that folder.

## The website

### Starting it

```shell
pip install -r requirements.txt       # once
python -m streamlit run app.py        # or double-click run_app.bat
```

It opens in your browser at <http://localhost:8501>. The window that opens must stay open: closing it stops the website.

Other people on the same network use the **Network URL** printed in that window (for example <http://192.168.100.2:8501>). Allow Python through Windows Firewall the first time you're asked. The address changes if this computer gets a new IP address, so check the window if a link stops working.

The site works on phones and tablets as well as computers, in light or dark mode (it follows each viewer's device setting).

**After changing `app.py`, restart the website** (close the window and start it again). It doesn't watch its own files for changes, because doing so made every visitor's first page load 2 to 3 seconds slower. Changes to the *data* never need a restart.

### Who can use it

There are **no passwords**. Anyone who can reach the address can view the data, import deliveries and download the whole database. That is fine on the office network. Don't open port 8501 on the router to reach it from the internet; use a VPN instead.

### The pages

The menu on the left (the `»` button on a phone) has seven pages. Below them, **At a glance** shows the all-years total, the current year so far and the date of the last delivery, and the footer shows when the database last changed.

**Overview**: the page the site opens on. It has figures and text only, no charts, so it appears in about a second:

- Total devices collected, and the share from each type of organisation (State Corporation, State Department, Public University and so on).
- Headline figures: the last full year, the current year compared with the same date last year, the number of organisations, the median delivery size, and the last delivery.
- **Data notes**: known gaps in the data that affect the figures (see *Things to know about the data* below).
- **Each fiscal year**: devices, organisations and deliveries per year.
- A link to the charts.

**Charts**: all the charts, on their own page so that only people who want them wait for them to draw (a few seconds):

- Devices each year by type of organisation. Switch between **Devices** and **Share of year** to see the mix without the effect of volume.
- Organisations each year: new, returning and lapsed. Next to it, **To follow up** lists organisations that delivered last year but not yet this year, largest first, with a CSV download.
- When in the year devices arrive (average share per month) and a projection for the current year.
- Like-for-like (1 July to the latest delivery date, each year), the running total through each year, and a month-by-month grid.
- What was collected (device groups or the top 15 device types, with or without consumables such as toner and cables), and the top 15 organisations. Each has its own fiscal-year picker.

Hover over a chart (or tap it on a phone) to see exact values. Every chart has a **Show table** link with the numbers behind it.

**Deliveries**: every delivery, newest first. Filter by fiscal year, organisation type, part of an organisation or site name, and date range. Click a row to see that collection's deliveries and device breakdown underneath. **Download as CSV** saves what the filters show.

**Organisations**: every organisation with its usual type, first and latest year, years active, total devices, and devices per fiscal year. Type in **Search** to narrow it down. Downloadable as CSV.

**Add a delivery**: how new deliveries get in. The website only adds; corrections and deletions are done with `ewaste.py` (see *Add and update* below).

1. Press **Prepare blank entry sheet** and download it. It has the same layout as the FY24-25 collection-details sheet and always has the current device types.
2. Fill in one row per delivery inside its category's block: organisation (typed; the usual spellings are recognised), delivery date and the count per device type. TOTAL adds them up; if only the total is known, type it over the TOTAL formula. A new organisation is created in the block's category.
3. Upload the sheet. It's checked straight away and the result is shown. Nothing is written yet.
4. If the check shows problems, fix them in the sheet and upload it again. If it's clean, press **Import these deliveries**.

Each delivery becomes a new collection in the fiscal year its date falls in. The figures across the site update immediately.

**Checks & history**: four tabs:

- **Integrity checks**: automatic tests of the data (every collection has a delivery, dates fall inside their fiscal year, no duplicate deliveries, and so on).
- **Change history**: every change made through the website or `ewaste.py`, newest first, with the old and new values.
- **Data-quality notes**: the judgement calls made when the original workbook was loaded.
- **Reconciliation**: the database totals compared with the printed Grand Summary, by year and organisation type.

**Export**:

- **Prepare Excel export**: a workbook with deliveries, device items and all the summary tables, for Excel or Power BI. It's made fresh from the current data each time.
- **Download ewaste.db**: a complete copy of the database.

### Backups

Before writing to the database the website copies it into a `backups/` folder next to `ewaste.db`. It makes a copy before every import, and otherwise at most once an hour. It keeps the latest 60. To undo a bad import, stop the website, copy the backup you want over `ewaste.db`, and start it again. Or remove the rows with `ewaste.py delete`.

### Changes made elsewhere

Changes made with `ewaste.py`, or by copying a new `ewaste.db` into place, show up the next time a page loads. There's no need to restart the website.

## The command line (`ewaste.py`)

### Retrieve

```shell
python ewaste.py summary                         # devices per fiscal year
python ewaste.py summary --by category           # or --by month
python ewaste.py deliveries --fy 2025-26 --org kengen
python ewaste.py orgs
python ewaste.py devices --fy 2025-26 --no-consumables
python ewaste.py show 120                        # one collection: deliveries and device breakdown
python ewaste.py query "SELECT * FROM v_fy_category"     # any read-only SELECT
python ewaste.py export-xlsx ewaste_export.xlsx  # the same workbook as the website's Export page
```

### Add and update

One delivery:

```shell
python ewaste.py add --date 2026-11-25 --org "ICT Authority" --qty 80 --item CPU=30 --item Monitors=30 --item UPS=20
```

Many deliveries: make a blank entry sheet, fill it in, then import it. This is the same sheet and the same checks as the website's Add page.

```shell
python ewaste.py template new_deliveries.xlsx
python ewaste.py import-xlsx new_deliveries.xlsx            # dry run: shows what would change
python ewaste.py import-xlsx new_deliveries.xlsx --commit   # applies it
```

Corrections:

```shell
python ewaste.py update-delivery 280 --qty 85
python ewaste.py update-collection 120 --category "State Corporation"
python ewaste.py set-item 120 --item Laptop=12              # 0 removes a device type
python ewaste.py delete delivery 280 --yes
python ewaste.py alias org "Kenya Power" "Kenya Power and Lighting Company"   # teach a new spelling (device or org)
python ewaste.py add-device-type "Smart Board" "Audio-Visual"                  # add a device type (--consumable if it is one)
```

Run `python ewaste.py <command> --help` for every option. The command line doesn't make backups, so copy `ewaste.db` before large changes.

### Check

```shell
python ewaste.py check      # integrity checks, breakdown-vs-delivered variances, reconciliation to the printed summary
python ewaste.py quality    # the data-quality log
```

## How the data is organised

- **collections**: one organisation's consignment in one fiscal year (the unit the device breakdown belongs to).
- **deliveries**: dated drop-offs that make up a collection. A collection's `delivered_qty` is kept equal to the sum of its deliveries automatically.
- **collection_items**: device-type counts for a collection (62 standard types in 13 groups, e.g. Desktop / CPU, Laptop, UPS, Monitor).
- **organizations** (135, each with a category such as State Corporation) and **organization_aliases**; **device_types** and **device_aliases**. Aliases map the many spellings in the workbook to one name, and you can teach the tool new ones.
- **audit_log** records every change, from the website or `ewaste.py`; **data_quality_log** records every judgement call made while loading the workbook.
- Fiscal years run 1 July to 30 June.

Ready-made views for analysis: `v_fy_summary`, `v_fy_category`, `v_monthly`, `v_org_totals`, `v_device_fy`, `v_deliveries`, `v_items`, `v_collection_check`, `v_reconciliation`.

## Things to know about the data

- **Two totals.** The dated delivery list adds up to 49,591 devices; the printed Grand Summary adds up to 49,553. The difference is in FY2023-24 (+36) and FY2024-25 (+2). The database follows the delivery list. The website's yearly and all-years totals follow the printed Grand Summary for completed years, and the database for the year in progress; `check` and the website's Reconciliation tab show the differences by organisation type.
- **FY2022-23 has no delivery dates**, so monthly and within-year views start in FY2023-24.
- **Date repairs.** 12 FY2024-25 dates that Excel stored with day and month swapped were swapped back, and one year typo ('27th March 2025' in FY2023-24) was read as 2024. Cells with several dates use the first date. The original value is kept in `deliveries.date_as_recorded`.
- **Breakdown vs delivered.** In 16 collections the device-type counts do not add up to the delivered quantity (for example Migori Teachers College +74, KenGen Upper Tana -49). Both figures are kept; `v_collection_check` lists them.
- The 17 Dec workbook had two loose figures under the FY2026-27 column of the printed Summary sheet (2,200 and 8,345). The 19 Dec workbook removed the 2,200, and the figure below the column now repeats its total, 6,644, which matches the database.

## The analysis notebook

`ewaste_analysis.ipynb` must sit in the same folder as `ewaste.db` and `ewaste.py`.

```shell
pip install -r requirements.txt
jupyter notebook ewaste_analysis.ipynb
```

(or open it in VS Code). It opens with the charts already drawn; *Run All* redraws everything from the current database.

## Rebuilding from the workbook

Put the workbook next to `app.py` as `Grand Summary of Devices Collected.xlsx`, or set the `EWASTE_SRC` environment variable to its path, then `cd etl && python build_db.py ../ewaste.db`. This replaces the database, so everything added or corrected since (through the website or `ewaste.py`) is lost.

When a newer copy of the workbook arrives, don't rebuild the live database. Compare it with the database first, and add only the new deliveries (website **Add a delivery**, or `ewaste.py add` / `import-xlsx`). That keeps the change history. If its device columns use new names, map them first: `ewaste.py alias device "<column name>" "<device type>"`, or `ewaste.py add-device-type` for something new. Add the same names to `etl/device_map.py` (and new organisations to `etl/org_rules.py`), so a rebuild gives the same result.

## Working with it in other tools

- **DB Browser for SQLite** (free) opens `ewaste.db` for point-and-click browsing and editing. Edits made there bypass the audit log.
- **Excel / Power BI**: use the workbook from the Export page, or connect through the SQLite ODBC driver and read the `v_` views.
