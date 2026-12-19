# E-waste Collections Kenya

**A cleaned, queryable database of 49,553 e-waste devices that 135 public organisations delivered to ICT Authority, FY2022-23 to FY2026-27, with a Streamlit dashboard and an analysis notebook.**

![Python](https://img.shields.io/badge/python-3.13-blue)
![Database](https://img.shields.io/badge/database-Supabase%20Postgres%20%7C%20SQLite-3ecf8e)
![Status](https://img.shields.io/badge/status-active-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**[Open the live dashboard →](https://ewaste-ict.streamlit.app/)**

| What | Why | Result |
| --- | --- | --- |
| Turns a 16-sheet Excel workbook of e-waste collections into a relational database, a website and a notebook. | Inconsistent names, mixed date formats and two disagreeing totals made the workbook hard to analyse. | One source of truth: 276 dated deliveries, 62 device types in 13 groups, every cleaning decision logged and totals reconciled to the printed summary. |

---

## Overview

Public organisations in Kenya hand over obsolete ICT equipment (computers, printers, UPS units, phones) to ICT Authority for disposal. Each delivery was tracked in a shared workbook, the *Grand Summary of Devices Collected*. One sheet per year recorded who delivered what and when. Over five years, the same organisation was spelled many different ways, device columns changed from year to year (65 columns in FY2022-23, 149 in FY2025-26), and dates appeared in mixed formats.

Tracking this properly matters because the numbers show which institutions are disposing of equipment responsibly, which have lapsed, and which device streams (toner, batteries, UPS units) need specialised handling.

This project:

1. **Extracts and cleans** the workbook with a Python ETL (`etl/`). It maps every organisation and device spelling to one canonical name, and repairs dates while keeping the original values.
2. **Stores** the result in a normalised schema: SQLite (`ewaste.db`), migrated to **Supabase Postgres** with a row-by-row verification.
3. **Serves** it through a Streamlit website (`app.py`) for viewing, searching, importing new deliveries and exporting, and through a command-line tool (`ewaste.py`) for corrections.
4. **Analyses** it in a Jupyter notebook (`ewaste_analysis.ipynb`): yearly trends, organisation mix, seasonality, device types and data quality.

For day-to-day use of the website and the command line, see the **[User guide](ewaste_project/USER_GUIDE.md)**. For the Postgres setup, rollback and deployment, see **[MIGRATION.md](ewaste_project/MIGRATION.md)**.

## Key insights

Figures are from the database as of the last recorded delivery (18 Dec 2026). FY2026-27 is still in progress.

- **49,553 devices from 135 organisations** in 276 deliveries over five fiscal years.
- **FY2024-25 was the peak year: 14,096 devices**, up 60% on FY2023-24 (8,812). FY2025-26 fell 25% to 10,527.
- **The number of organisations delivering rose from 38 to 67** between FY2022-23 and FY2025-26, even as total volume fell from its peak.
- **State Corporations supply 62% of all devices** (30,885). Their share of each year's total grew from 31% in FY2022-23 to 83% in FY2025-26.
- **Computers are the largest device group** (9,318 of the 40,614 non-consumable items). The top types are Desktop / CPU (6,971), UPS (6,510) and Monitor (6,079). About 82% of items are core devices and 18% are consumables such as toner and batteries (9,023), based on the device breakdowns.

![Devices collected per fiscal year, by organisation type](docs/images/devices_by_fy.png)
*Collections peaked at 14,096 devices in FY2024-25, driven by State Corporations, whose share rose from 31% to 83% of each year's total.*

## Data

**Source:** `Grand Summary of Devices Collected.xlsx` (the 19 December 2026 update of the original `Grand_Summary_of_Devices_Collected_1.xlsx`), an internal ICT Authority workbook with 16 sheets. It has six delivery-summary sheets (one row per dated delivery) and five device-breakdown sheets (one row per organisation per year, one column per device type). The workbook is not included in this repository. <!-- TODO: say whether the workbook can be shared and where -->

| | |
| --- | --- |
| **Time coverage** | FY2022-23 to FY2026-27 (Kenyan fiscal year, 1 July to 30 June). Dated deliveries run from 28 Jul 2023 to 18 Dec 2026. |
| **Granularity** | One row per dated delivery. The device-type breakdown is recorded per *collection* (one organisation's consignment in one fiscal year), not per delivery. |
| **Coverage** | 135 organisations in 6 categories: State Corporation, State Department, Public University, TVET, County Government, Private Sector. The source records no county or region. |
| **Size** | 5 fiscal years · 258 collections · 276 deliveries · 2,176 device-item rows · 62 device types in 13 groups |

### Data updates

| Date loaded | Workbook | What changed |
| --- | --- | --- |
| 26 Nov 2026 | `Grand_Summary_of_Devices_Collected_1.xlsx` | Initial load: 273 deliveries, 255 collections, 134 organisations, 47,955 devices. |
| 17 Dec 2026 | `Grand Summary of Devices Collected (3).xlsx` | All 273 earlier deliveries and 255 breakdowns were unchanged. One new delivery was added: Kenya Wildlife Service (KWS), 1,137 devices on 16 Dec 2026, with a full device breakdown. It is a new organisation, and its delivery added 22 new device spellings and 5 new device types (Mobile Phone, Two-Way Radio, Solar Panel / Controller, POS / Card Terminal, Assorted Printers / Scanners / Copiers). FY2026-27 rose to 6,145 devices from 15 organisations. |
| 19 Dec 2026 | `Grand Summary of Devices Collected.xlsx` | All 274 earlier deliveries and 256 breakdowns were unchanged. Two new deliveries were added, both with full device breakdowns: Kenya Medical Research Institute (KEMRI), 327 devices on 26 Nov 2026, and Public Procurement Regulatory Authority, 172 devices on 18 Dec 2026. Both organisations had delivered before. Two new device spellings were mapped to existing types (`IMAC` to Desktop / CPU, `EXTERNAL HARD DISK` to Hard Disk / Storage). FY2026-27 is now 6,644 devices from 16 organisations. Added through the database, so `audit_log` keeps all three loads. |

Each update is compared with the database before loading: deliveries and breakdowns are matched by their source cell, and only rows that are new are added. A rebuild from the newest workbook gives the same figures.

### Data dictionary

The two analysis views most queries need. Both exist in Postgres and SQLite.

**`v_deliveries`**: one row per dated delivery

| Column | Type | Description | Example |
| --- | --- | --- | --- |
| `delivery_id` | integer | Primary key of the delivery | `269` |
| `collection_id` | integer | The collection (organisation × fiscal year) it belongs to | `251` |
| `fiscal_year` | text | Kenyan fiscal year, July to June | `2026-27` |
| `delivery_date` | date | Cleaned delivery date; `NULL` for all of FY2022-23 | `2026-11-23` |
| `month` | text | `YYYY-MM` of the delivery date | `2026-11` |
| `fiscal_quarter` | text | Q1 = Jul to Sep … Q4 = Apr to Jun | `Q2` |
| `category` | text | Organisation type as recorded in that year's sheet | `State Corporation` |
| `organization` | text | Canonical organisation name | `ICT Authority` |
| `site` | text | Branch or site implied by the source spelling, if any | `NULL` |
| `quantity` | integer | Devices in this delivery | `59` |
| `date_as_recorded` | text | The date exactly as written in the workbook | `23rd NOVEMBER 2026` |
| `date_note` | text | How the date was cleaned, if it was | `NULL` |

**`v_items`**: one row per collection × device type

| Column | Type | Description | Example |
| --- | --- | --- | --- |
| `collection_id` | integer | Collection the count belongs to | `1` |
| `fiscal_year` | text | Fiscal year | `2022-23` |
| `category` | text | Organisation type | `State Department` |
| `organization` | text | Canonical organisation name | `State Department for Public Service and Human Capital Development` |
| `site` | text | Branch or site, if any | `NULL` |
| `device_group` | text | One of 13 groups | `Computers` |
| `device_type` | text | One of 62 canonical device types | `Desktop / CPU` |
| `is_consumable` | boolean (0/1 in SQLite) | Toner, batteries, media, cables: bulk items that distort unit counts | `false` |
| `quantity` | integer | Units of this type in the collection | `92` |

### Known limitations

- **Two totals disagree.** The dated delivery list sums to **49,591**; the printed Grand Summary sums to **49,553**. The +38 difference is in FY2023-24 (+36) and FY2024-25 (+2). The database stores the delivery list. The yearly, organisation-type and all-years totals on the dashboard and in this README follow the printed Grand Summary for completed years, and the delivery list for the year in progress.
- **FY2022-23 has no delivery dates**, so monthly and within-year analysis starts in FY2023-24.
- **Breakdowns don't always match deliveries.** In 16 of 258 collections, the device-type counts don't add up to the delivered quantity (for example Migori Teachers College +74, KenGen Upper Tana −49). Both figures are kept, so itemised totals (49,637) differ slightly from delivered totals.
- **No geography.** The workbook records organisations, not counties, so there is no regional breakdown.
- **Category is as recorded.** An organisation's type comes from each year's sheet. The few organisations recorded under two types are counted under each.

## Methodology

1. **Extract.** `etl/extract_deliveries.py` reads the six delivery-summary sheets (organisation, quantity, date). `etl/extract_breakdown.py` reads the five wide breakdown sheets, each with its own header row and column range.
2. **Standardise organisations.** `etl/org_rules.py` maps every raw spelling to a canonical organisation and optional site, using ordered regex rules on the lower-cased name. Every spelling is stored in `organization_aliases`, so new ones can be added without code changes.
3. **Standardise devices.** `etl/device_map.py` maps each raw column header to one of 62 device types in 13 groups. The mapping is stored in `device_aliases`. Seven types are flagged as consumables so they can be excluded from unit counts.
4. **Match.** `etl/match.py` pairs each breakdown row with its delivery rows within the same fiscal year, using token-based fuzzy matching with an abbreviation list (for example `kengen`, `ksg`, `kebs`). Each pair becomes a *collection* with one or more *deliveries*.
5. **Clean dates.** 12 FY2024-25 dates that Excel stored day/month-swapped were swapped back. One year typo (`27th March 2025` in FY2023-24) was read as 2024. Cells with several dates use the first. The original text is always kept in `date_as_recorded`.
6. **Log every judgement call.** 47 decisions are recorded in `data_quality_log` with severity, fiscal year and source cell.
7. **Reconcile.** The printed summary figures are stored verbatim in `reported_summary`, and `v_reconciliation` compares them with the database by year and organisation type. For FY2026-27 the two agree at 6,644.

**Assumptions:** the dated delivery list is the source of truth for quantities. A collection's fiscal year is the year of the sheet it appears in. New deliveries go into the fiscal year their date falls in.

## Architecture

```mermaid
flowchart LR
    A["Grand Summary workbook<br/>(.xlsx, 16 sheets)"] --> B["etl/<br/>extract · standardise · match<br/>(Python, openpyxl)"]
    B --> C[("ewaste.db<br/>SQLite")]
    C -->|"migrate_sqlite_to_postgres.py<br/>verify_migration.py"| D[("Supabase<br/>Postgres")]
    D --> E["db.py<br/>(SQLAlchemy)"]
    C -->|"rollback: USE_SQLITE=1"| E
    E --> F["app.py<br/>Streamlit website"]
    E --> G["ewaste.py<br/>command line"]
    C --> H["ewaste_analysis.ipynb<br/>Jupyter notebook"]
    I["Excel entry sheet<br/>(new deliveries)"] --> F
    I --> G
```

All app and CLI database access goes through `db.py`. Set `DATABASE_URL` to use Supabase, or `USE_SQLITE=1` to use the local file. The same SQL runs on both.

### Database schema

```mermaid
erDiagram
    fiscal_years   ||--o{ collections        : "contains"
    organizations  ||--o{ collections        : "delivers"
    org_categories ||--o{ collections        : "recorded as"
    org_categories ||--o{ organizations      : "default type"
    collections    ||--o{ deliveries         : "arrives in"
    collections    ||--o{ collection_items   : "itemised as"
    device_types   ||--o{ collection_items   : "counted in"
    device_groups  ||--o{ device_types       : "groups"
    organizations  ||--o{ organization_aliases : "spelled as"
    device_types   ||--o{ device_aliases     : "spelled as"
    fiscal_years   ||--o{ reported_summary   : "printed total"
    org_categories ||--o{ reported_summary   : "printed total"

    collections {
        int collection_id PK
        int fy_id FK
        int org_id FK
        int category_id FK
        int delivered_qty "kept = SUM(deliveries.quantity) by trigger"
        int breakdown_total_src
    }
    deliveries {
        int delivery_id PK
        int collection_id FK
        date delivery_date
        text date_as_recorded
        int quantity
    }
    collection_items {
        int collection_id PK, FK
        int device_type_id PK, FK
        int quantity
    }
```

There are also two governance tables. `audit_log` records every insert, update and delete through triggers; `data_quality_log` records the ETL's judgement calls. Nine analysis views are built on the tables: `v_fy_summary`, `v_fy_category`, `v_monthly`, `v_org_totals`, `v_device_fy`, `v_deliveries`, `v_items`, `v_collection_check`, `v_reconciliation`. Full definitions: [`pg_schema.sql`](ewaste_project/pg_schema.sql) (Postgres) and [`schema.sql`](ewaste_project/schema.sql) (SQLite). On Supabase, row level security is on for every table and the public API roles have no access.

## Project structure

```text
ewaste_project/                     repository root
├── README.md                       This file
├── docs/images/                    Charts shown in this README
├── .streamlit/config.toml          Streamlit settings for Community Cloud (runs from the root)
└── ewaste_project/
    ├── app.py                      Streamlit website: overview, charts, search, import, export
    ├── ewaste.py                   CLI: query, add, correct, delete, import/export Excel, checks
    ├── db.py                       Picks the database (Supabase or SQLite) and builds the engine
    ├── ewaste_analysis.ipynb       Analysis notebook (reads ewaste.db)
    ├── ewaste.db                   SQLite database: offline copy and rollback
    ├── schema.sql                  SQLite tables, triggers and views
    ├── pg_schema.sql               Postgres tables, views, triggers and row level security
    ├── migrate_sqlite_to_postgres.py   Copies ewaste.db into Supabase (all or nothing)
    ├── verify_migration.py         Compares SQLite and Supabase, value by value
    ├── set_database_url.py         Writes .env and tests the connection
    ├── .env.example                Template for DATABASE_URL
    ├── requirements.txt            Python dependencies
    ├── make_readme_charts.py       Draws the README charts into docs/images/
    ├── run_app.bat                 Double-click launcher for Windows
    ├── USER_GUIDE.md               How to use the website and the command line day to day
    ├── MIGRATION.md                Postgres setup, verification, rollback, deployment
    ├── .streamlit/config.toml      Streamlit settings for local runs
    └── etl/
        ├── build_db.py             Builds ewaste.db from the workbook
        ├── extract_deliveries.py   Reads the delivery-summary sheets
        ├── extract_breakdown.py    Reads the device-breakdown sheets
        ├── org_rules.py            Organisation name → canonical name and site
        ├── device_map.py           Column header → device type and group
        └── match.py                Pairs breakdown rows with deliveries
```

## Getting started

**Prerequisites:** Python 3.13 (other recent 3.x versions are untested), Git, and optionally a Supabase project.

```bash
git clone https://github.com/Josh-chief/ewaste_project.git
cd ewaste_project/ewaste_project
python -m pip install -r requirements.txt
```

### Configure the database

**Option A: local SQLite (quickest, no account needed).** Copy the template:

```bash
cp .env.example .env
```

Open `.env` and remove the `#` in front of `USE_SQLITE=1`. Everything then reads `ewaste.db`.

**Option B: Supabase Postgres.** In Supabase, open **Connect → Session pooler** and copy the connection string. Then run the helper. It writes `.env` and tests the connection without printing your password:

```bash
python set_database_url.py
```

For a new, empty Supabase project, load the data and check it:

```bash
python migrate_sqlite_to_postgres.py --dry-run   # checks everything, writes nothing
python migrate_sqlite_to_postgres.py             # creates the tables and copies the data in one transaction
python verify_migration.py                       # must end with "Everything matches."
```

`.env` is in `.gitignore`. Never commit it. When deploying to Streamlit Community Cloud, put `DATABASE_URL` in the app's **Settings → Secrets** instead.

### Run

```bash
python -m streamlit run app.py                     # website at http://localhost:8501
python -m jupyter notebook ewaste_analysis.ipynb   # analysis notebook
```

The notebook is saved with its charts already drawn; **Run All** redraws them from `ewaste.db`.

## Usage

### SQL

These queries run unchanged on Postgres and SQLite:

```sql
-- Devices, organisations and deliveries per fiscal year
SELECT * FROM v_fy_summary ORDER BY fiscal_year;

-- State Corporations' share of each year's devices
SELECT fiscal_year,
       ROUND(100.0 * SUM(CASE WHEN category = 'State Corporation' THEN devices_delivered ELSE 0 END)
             / SUM(devices_delivered), 1) AS state_corp_pct
FROM v_fy_category
GROUP BY fiscal_year
ORDER BY fiscal_year;

-- Top 10 device types, excluding consumables
SELECT device_type, SUM(quantity) AS units
FROM v_items
WHERE is_consumable = FALSE
GROUP BY device_type
ORDER BY units DESC
LIMIT 10;
```

From the command line, against whichever database `.env` selects:

```bash
python ewaste.py query "SELECT organization, devices_delivered FROM v_org_totals ORDER BY devices_delivered DESC LIMIT 10"
python ewaste.py summary --by category
```

### Python

Against the configured database (Supabase, or SQLite with `USE_SQLITE=1`):

```python
import pandas as pd
import db  # run from ewaste_project/ewaste_project

engine = db.get_engine()
print(db.describe(engine))
print(pd.read_sql("SELECT * FROM v_fy_summary ORDER BY fiscal_year", engine))
```

Against the local file only, with no `.env` needed:

```python
import sqlite3
import pandas as pd

con = sqlite3.connect("ewaste.db")
monthly = pd.read_sql("SELECT * FROM v_monthly", con)
print(monthly.tail(12))
```

### Adding new deliveries or a new year

Fiscal years are created automatically. Each delivery is filed under the fiscal year its date falls in.

**On the website:** open **Add a delivery**, download the blank entry sheet, fill in one row per delivery, upload it, review the check, then press **Import these deliveries**.

**From the command line:**

```bash
python ewaste.py template new_deliveries.xlsx
python ewaste.py import-xlsx new_deliveries.xlsx            # dry run: shows what would change
python ewaste.py import-xlsx new_deliveries.xlsx --commit   # applies it
```

A single delivery:

```bash
python ewaste.py add --date 2026-11-25 --org "ICT Authority" --qty 80 --item CPU=30 --item Monitors=30 --item UPS=20
```

New organisation or device spellings can be taught with `python ewaste.py alias org "<new spelling>" "<canonical name>"`.

## Results & visualisations

Drawn from the database by [`make_readme_charts.py`](ewaste_project/make_readme_charts.py).

![Devices per fiscal year by organisation type](docs/images/devices_by_fy.png)
*Volume peaked at 14,096 devices in FY2024-25 (+60% on the year before), then fell 25% in FY2025-26.*

![Organisation-type share of each year](docs/images/category_share.png)
*State Corporations went from 31% to 83% of each year's devices between FY2022-23 and FY2025-26.*

![Organisations delivering each year: new, returning, lapsed](docs/images/org_churn.png)
*The number of organisations delivering rose from 38 to 67 in three years, but each year 23 to 33 organisations that delivered the year before did not return.*

![Top device types](docs/images/top_devices.png)
*Desktop / CPU (6,971), UPS (6,510) and monitors (6,079) are the most-collected device types.*

![Average share of the year's devices by month](docs/images/seasonality.png)
*Deliveries bunch up at the end of the fiscal year: June alone brings 26% of a typical year's devices, and May and June together about 40%. September, October and December bring almost none.*

## Reproducibility & data quality checks

- **Rebuild from source.** Put the workbook next to `app.py` as `Grand Summary of Devices Collected.xlsx`, or set `EWASTE_SRC` to its path, then run `cd etl && python build_db.py ../ewaste.db`. This replaces the database and starts a fresh audit log. To bring in a newer copy of the workbook without losing history, add only the new rows (see *Data updates* below).
- **Integrity checks.** `python ewaste.py check` verifies that every collection has a delivery, dates fall inside their fiscal year, there are no duplicate deliveries, and more. It also lists breakdown-vs-delivered variances and the reconciliation to the printed summary. The same checks are on the website's **Checks & history** page.
- **Data-quality log.** `python ewaste.py quality` lists all 47 cleaning decisions, with the source cell for each.
- **Migration verification.** `verify_migration.py` compares SQLite and Postgres on row counts, the sum, min and max of every numeric, date and flag column, the full output of all nine views, and 20 random rows per table, field by field.
- **Audit trail.** Database triggers write every insert, update and delete to `audit_log`, with old and new values.
- **Charts regenerate from data.** `python make_readme_charts.py` redraws every chart in this README from `ewaste.db` (add `--live` to read Supabase instead). Re-run it after new deliveries and update the captions.
- **Derived totals can't drift.** Triggers keep `collections.delivered_qty` equal to the sum of its deliveries.

## Roadmap

- [x] Normalised SQLite database built from the workbook
- [x] Migration to Supabase Postgres, with value-level verification
- [x] Streamlit dashboard with Excel import, CSV and Excel export, and integrity checks
- [ ] Point the notebook at `db.py`, so it reads the live database instead of `ewaste.db`
- [ ] Forecasting: replace the current-year projection with a model fitted on monthly history <!-- TODO: confirm scope and method -->
- [ ] Sign-in for the website (it currently has no authentication)

## Contributing

Issues and pull requests are welcome. Before opening a PR:

1. Run `python ewaste.py check` and make sure it passes.
2. If you change the schema, update both `schema.sql` and `pg_schema.sql`, and confirm `verify_migration.py` still reports *Everything matches*.
3. Never commit `.env`, `.streamlit/secrets.toml` or database backups.

## License

The code is released under the [MIT License](LICENSE).

The license covers the code only. The e-waste collection records (the source workbook and the data in `ewaste.db`) belong to ICT Authority and are not covered by it. <!-- TODO: confirm the terms on which the data may be shared -->

## Author

**Joshua Ngumi** · [github.com/Josh-chief](https://github.com/Josh-chief)
<!-- TODO: add LinkedIn and/or a contact email -->
