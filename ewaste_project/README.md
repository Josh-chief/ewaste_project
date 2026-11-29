# E-waste collections database

Built from `Grand_Summary_of_Devices_Collected_1.xlsx` (16 sheets, FY2022-23 to FY2026-27, deliveries to 23 Nov 2026).

| File | What it is |
|---|---|
| `ewaste.db` | The database (SQLite, one file). Back this file up. |
| `ewaste.py` | Command-line tool to retrieve, add, update, delete, import and export. Python 3 only; Excel import/export also needs `openpyxl`. |
| `app.py`, `run_app.bat`, `.streamlit/` | The web app (see *The web app* below). |
| `schema.sql` | Table, trigger and view definitions, for reference or to rebuild an empty database. |
| `ewaste_entry_template.xlsx` | Blank Excel sheet for entering new deliveries in bulk (one row per delivery, one column per device type). |
| `ewaste_export.xlsx` | Snapshot of the main tables and summaries, for Excel or Power BI. |
| `ewaste_analysis.ipynb` | Jupyter notebook that reads `ewaste.db` and draws the trend charts (yearly totals, like-for-like comparison, organisation-type donuts, pace, monthly heatmap, device mix, organisations, reconciliation). Saved with its charts already drawn. |
| `requirements.txt` | Packages the notebook needs. |
| `etl/` | The scripts that built the database from the workbook, and that export the dashboard tables. |

Keep `ewaste.db` and `ewaste.py` in the same folder. All commands below run from that folder.

## How the data is organised

- **collections**: one organisation's consignment in one fiscal year (the unit the device breakdown belongs to).
- **deliveries**: dated drop-offs that make up a collection. A collection's `delivered_qty` is kept equal to the sum of its deliveries automatically.
- **collection_items**: device-type counts for a collection (57 standard types in 13 groups, e.g. Desktop / CPU, Laptop, UPS, Monitor).
- **organizations** (134, each with a category such as State Corporation) and **organization_aliases**; **device_types** and **device_aliases**. Aliases map the many spellings in the workbook to one name, and you can teach the tool new ones.
- **audit_log** records every change made through `ewaste.py`; **data_quality_log** records every judgement call made while loading the workbook.
- Fiscal years run 1 July to 30 June.

Ready-made views for analysis: `v_fy_summary`, `v_fy_category`, `v_monthly`, `v_org_totals`, `v_device_fy`, `v_deliveries`, `v_items`, `v_collection_check`, `v_reconciliation`.

## Retrieve

```
python3 ewaste.py summary                         # devices per fiscal year
python3 ewaste.py summary --by category           # or --by month
python3 ewaste.py deliveries --fy 2025-26 --org kengen
python3 ewaste.py orgs
python3 ewaste.py devices --fy 2025-26 --no-consumables
python3 ewaste.py show 120                        # one collection: deliveries and device breakdown
python3 ewaste.py query "SELECT * FROM v_fy_category"     # any read-only SELECT
python3 ewaste.py export-xlsx ewaste_export.xlsx
```

## Add and update

One delivery:

```
python3 ewaste.py add --date 2026-11-25 --org "ICT Authority" --qty 80 --item CPU=30 --item Monitors=30 --item UPS=20
```

Many deliveries: fill `ewaste_entry_template.xlsx`, then

```
python3 ewaste.py import-xlsx new_deliveries.xlsx            # dry run: shows what would change
python3 ewaste.py import-xlsx new_deliveries.xlsx --commit   # applies it
```

Corrections:

```
python3 ewaste.py update-delivery 280 --qty 85
python3 ewaste.py update-collection 120 --category "State Corporation"
python3 ewaste.py set-item 120 --item Laptop=12              # 0 removes a device type
python3 ewaste.py delete delivery 280 --yes
python3 ewaste.py alias org "Kenya Power" "Kenya Power and Lighting Company"   # teach a new spelling (device or org)
python3 ewaste.py add-device-type "Smart Board" "Audio-Visual"                  # add a device type (--consumable if it is one)
```

Run `python3 ewaste.py <command> --help` for every option. Copy `ewaste.db` before large imports.

## Check

```
python3 ewaste.py check      # integrity checks, breakdown-vs-delivered variances, reconciliation to the printed summary
python3 ewaste.py quality    # the data-quality log
```

## Things to know about the data

- **Two totals.** The dated delivery list adds up to 47,955 devices; the printed Grand Summary adds up to 47,917. The difference is in FY2023-24 (+36) and FY2024-25 (+2). The database follows the delivery list; `check` shows the category-level differences.
- **FY2022-23 has no delivery dates**, so monthly and within-year views start in FY2023-24.
- **Date repairs.** 12 FY2024-25 dates that Excel stored with day and month swapped were swapped back, and one year typo ('27th March 2025' in FY2023-24) was read as 2024. Cells with several dates use the first date. The original value is kept in `deliveries.date_as_recorded`.
- **Breakdown vs delivered.** In 16 collections the device-type counts do not add up to the delivered quantity (for example Migori Teachers College +74, KenGen Upper Tana -49). Both figures are kept; `v_collection_check` lists them.
- A stray figure of 5,260 in the printed Summary sheet disagrees with that column's total of 5,008; the database uses 5,008.

## Rebuild or refresh

- Rebuild from the workbook: edit `SRC` at the top of `etl/extract_deliveries.py` and `etl/extract_breakdown.py`, then `cd etl && python3 build_db.py ../ewaste.db`. This replaces the database, so changes made through `ewaste.py` are lost.
- Dashboard tables: `python3 etl/export_dashboard_data.py ewaste.db` writes the JSON files the trend dashboard reads, into `etl/dash_data/`.

## The web app

`app.py` is a website on top of the same database: an overview dashboard, searchable deliveries and organisations, a page to add deliveries from the Excel entry sheet, the checks and change history, and Excel export. It uses the same functions as `ewaste.py`, so every change is validated the same way and recorded in `audit_log`.

```
pip install -r requirements.txt
python -m streamlit run app.py        # or double-click run_app.bat
```

It opens at http://localhost:8501. Other people on the same network open the **Network URL** it prints (for example http://192.168.100.2:8501). Allow Python through Windows Firewall when asked. The site works only while that window is open on this computer.

- **Passwords.** Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and set `edit_password` (for the Manage pages and the database download) and, if you want, `view_password` (for the whole site). Without them anyone who can reach the address can view and edit. Restart the app after changing them.
- **Backups.** Before changes the app copies the database into `backups/`: before every import, and otherwise at most once an hour. It keeps the latest 60.
- **Don't expose it to the internet directly.** It is meant for the office network. To reach it from outside, put it behind a VPN or a login service rather than opening the port on the router.

## The analysis notebook

`ewaste_analysis.ipynb` must sit in the same folder as `ewaste.db` and `ewaste.py`.

```
pip install -r requirements.txt
jupyter notebook ewaste_analysis.ipynb
```

(or open it in VS Code). It opens with the charts already drawn; *Run All* redraws everything from the current database, so add deliveries with `ewaste.py` (the last section of the notebook has a helper for that) and re-run it to refresh the charts.

## Working with it in other tools

- **DB Browser for SQLite** (free) opens `ewaste.db` for point-and-click browsing and editing. Edits made there bypass the audit log.
- **Excel / Power BI**: use `ewaste_export.xlsx`, or connect through the SQLite ODBC driver and read the `v_` views.
