# Moving the e-waste database to Supabase

The website (`app.py`) and the command-line tool (`ewaste.py`) now read and write a **Supabase Postgres** database instead of the local `ewaste.db` file. `ewaste.db` is untouched and stays as the offline copy and the way back.

All commands are for **PowerShell**, run from the `ewaste_project` folder.

## What changed

| | Before | Now |
| --- | --- | --- |
| Where the data lives | `ewaste.db` (SQLite file) | Supabase Postgres, from `DATABASE_URL` |
| How code reaches it | `sqlite3` in `app.py` and `ewaste.py` | Everything goes through **`db.py`** (SQLAlchemy). SQL uses named parameters (`:name`). |
| **Download ewaste.db** (Export page) | copied the file | builds a fresh SQLite file from the live data. It has the same tables, views and triggers as before, and opens in the same tools. |
| **Automatic backups** | copied the file into `backups\` | saves the same kind of SQLite snapshot into `backups\` (`ewaste_<date>_<time>_<reason>.db`). The rules are unchanged: at most once an hour, always before an import or delete, and the newest 60 are kept. The backup counter still counts them. |
| Rollback | Not available | `USE_SQLITE=1` switches everything back to `ewaste.db`. |

### The Postgres database

- **Tables:** the same 13 tables, columns, primary keys, foreign keys (with the same `ON DELETE CASCADE`), unique constraints, checks and indexes. See `pg_schema.sql`.
- **Type changes:**
  - Dates are `DATE` and `audit_log.changed_at` is `TIMESTAMPTZ`, shown in Kenya time.
  - The flags `is_complete`, `is_consumable` and `resolved` are `BOOLEAN`.
  - `audit_log.old_values` and `new_values` stay text, because one of them is a free-text note from the first load.
- **IDs:** they continue from the highest copied ID, so new rows don't collide with old ones.
- **Views:** the 9 views are rewritten for Postgres and return the same results.
- **Triggers:** the triggers that keep `delivered_qty` up to date and write the audit trail work as before.
- **Row level security:** on for every table, with no policies, and the public API roles (`anon` and `authenticated`) have no access. So nothing is reachable through Supabase's public REST API or its anon key. The app connects directly with the connection string, as the database owner.

### Small behaviour notes

- **Searches still ignore upper/lower case.** Postgres `LIKE` cares about case, so both sides are lower-cased.
- **Top 15 organisations chart:** an organisation recorded under two types now takes the type with more devices. Ties in the ranking are broken alphabetically.
- **New changes from other people** show up within 30 seconds.

## Setting up (once)

1. Install the packages:

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. **Create `.env` with the helper.** It writes `.env` and tests the connection. The password is never shown or printed.
   - Copy your **database** password in Supabase. If you don't know it, go to **Project Settings → Database → Reset database password**, and wait about 2 minutes after a reset.
   - Run:

   ```powershell
   python set_database_url.py dgaoomwqxyozgavwrlkv aws-0-eu-west-1.pooler.supabase.com
   ```

   - Press **Enter** at the prompt to use the clipboard.
   - It should end with **"Connected. Postgres …"**.
   - The two arguments are this project's ref and its Session pooler host. For a different project, run `python set_database_url.py` with no arguments and paste the Session pooler URI from **Connect → Direct → Method: Session pooler**.

   `.env` is in `.gitignore`. Never commit it or paste it anywhere.

## Running the migration and the check

```powershell
python migrate_sqlite_to_postgres.py --dry-run   # reads ewaste.db, checks every value converts, checks Supabase; writes nothing
python migrate_sqlite_to_postgres.py             # creates the tables and copies the data (one transaction: all or nothing)
python verify_migration.py                       # compares SQLite and Supabase; must end with "Everything matches."
```

- **If the tables already exist,** the migration refuses to run. `--replace` drops **only** the e-waste tables, views and trigger functions, then copies everything again, and it asks you to type `REPLACE` first. Only do this if you mean to throw away changes made in Supabase since the last copy.
- **What `verify_migration.py` compares:**
  - row counts
  - SUM, MIN and MAX of every number, date and flag column
  - devices per fiscal year and per year × organisation type
  - the full output of all 9 views
  - 20 random rows per table, field by field

  It exits with an error if anything differs.

## Running the app

```powershell
python -m streamlit run app.py        # or double-click run_app.bat
```

The **Export** page shows "Data source: Supabase Postgres (…)" so you can always see which database is in use.

## Rolling back to ewaste.db

```powershell
$env:USE_SQLITE = "1"
python -m streamlit run app.py
```

- **To make it permanent:** add `USE_SQLITE=1` to `.env`.
- **Undo:** `Remove-Item Env:USE_SQLITE`, or delete the line from `.env`.
- **Changes made in Supabase after the migration are not in `ewaste.db`.** To keep them, download **ewaste.db** from the Export page first, or take the newest file in `backups\`. Then replace `ewaste.db` with it, after keeping a copy of the old one.
- **A pristine copy from before the migration** is in `pre_migration_backup\`.

## Deploying (Streamlit Community Cloud)

1. **Push the repository to GitHub.** `.env`, `.streamlit/secrets.toml` and `pre_migration_backup/` are ignored, so they won't be pushed.
2. **Create the app.** On share.streamlit.io, choose **New app**, pick the repository, and set the main file path to `ewaste_project/app.py`.
3. **Add the connection string.** Open **Advanced settings → Secrets** and paste:

   ```toml
   DATABASE_URL = "postgresql://postgres.YOUR_PROJECT_REF:YOUR_PASSWORD@aws-0-YOUR_REGION.pooler.supabase.com:5432/postgres"
   ```

   Use the Session pooler string. `db.py` reads it from `st.secrets` when there's no environment variable.
4. **Deploy.**

**Note on backups when deployed:** Community Cloud's disk is temporary. Files in `backups\` disappear when the app restarts. For lasting backups on a deployed app, use **Download ewaste.db** regularly, or rely on Supabase's own daily backups (on paid plans).

### Connection limits

The Session pooler allows a limited number of connections. The app keeps at most 5: a pool of 3, plus 2 extra when busy.

## Files

| File | Purpose |
| --- | --- |
| `db.py` | The one place that decides where the database is. It provides the engine, the snapshot used for download and backups, and the value conversion. |
| `pg_schema.sql` | The Postgres schema. `@tables` runs before the copy; `@post` (views, triggers and RLS) runs after it. |
| `migrate_sqlite_to_postgres.py` | Copies `ewaste.db` into Supabase. Flags: `--dry-run`, `--replace` and `--batch N`. |
| `verify_migration.py` | Compares the two databases. Flags: `--sample N` and `--seed N`. |
| `.env.example` | Template for `.env`. |
| `set_database_url.py` | Writes `DATABASE_URL` into `.env` (password hidden, URL-encoded) and tests the connection. |
| `schema.sql` | The SQLite schema. It's still used to build the downloadable `ewaste.db` and the backups. |
