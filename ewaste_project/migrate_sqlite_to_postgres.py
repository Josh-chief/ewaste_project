#!/usr/bin/env python3
"""
migrate_sqlite_to_postgres.py - copy ewaste.db (SQLite) into the Supabase Postgres database.

    python migrate_sqlite_to_postgres.py --dry-run     # check everything, change nothing
    python migrate_sqlite_to_postgres.py               # create the tables and copy the data
    python migrate_sqlite_to_postgres.py --replace     # drop the e-waste tables/views first (asks you to type REPLACE)

What it does, in ONE transaction (any error rolls everything back):
  1. creates the tables from pg_schema.sql (@tables), in foreign-key order
  2. copies every table in batches, keeping the original primary key values
       dates '2024-05-09' -> DATE, 0/1 flags -> BOOLEAN, audit times -> TIMESTAMPTZ (Kenya time)
       text is copied exactly as it is: empty strings stay empty strings, NULL stays NULL, spaces are kept
  3. creates the views, triggers and row level security from pg_schema.sql (@post)
  4. moves every identity sequence past the highest copied id, so new rows don't collide

ewaste.db is opened read-only. DATABASE_URL comes from .env (never printed).
"""
import argparse
import datetime as dt
import json
import os

import sqlite3
import sys

import pandas as pd
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

import db

HERE = os.path.dirname(os.path.abspath(__file__))
PG_SCHEMA = os.path.join(HERE, "pg_schema.sql")

# how SQLite values become Postgres values
DATE_COLS = {"fiscal_years": ["start_date", "end_date"], "deliveries": ["delivery_date"]}
BOOL_COLS = {"fiscal_years": ["is_complete"], "device_types": ["is_consumable"], "data_quality_log": ["resolved"]}
TIMESTAMP_COLS = {"audit_log": ["changed_at"]}               # stored as Kenya local time in SQLite
JSON_COLS = {}                                            # audit old/new_values stay TEXT (one row is a free-text note)
IDENTITY = {"fiscal_years": "fy_id", "org_categories": "category_id", "organizations": "org_id", "device_groups": "group_id",
            "device_types": "device_type_id", "collections": "collection_id", "deliveries": "delivery_id",
            "data_quality_log": "issue_id", "audit_log": "audit_id"}
FUNCTIONS = ["ew_deliveries_trg()", "ew_items_trg()", "ew_collections_trg()"]


def schema_sections():
    sql = open(PG_SCHEMA, encoding="utf-8").read()
    i, j = sql.index("-- @tables"), sql.index("-- @post")
    return sql[i:j], sql[j:]


# ------------------------------------------------------------------ read + convert (SQLite side)
def read_sqlite(path):
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        out = {}
        for t in db.TABLES:
            info = con.execute(f'PRAGMA table_info("{t}")').fetchall()
            pk = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]]
            df = pd.read_sql_query(f'SELECT * FROM "{t}" ORDER BY {", ".join(pk)}', con)
            out[t] = (df, {r[1]: (r[2] or "").upper() for r in info})
        return out
    finally:
        con.close()


def convert(table, df, decl):
    """DataFrame from SQLite -> list of dicts of Postgres-ready Python values. Raises ValueError on bad data."""
    problems = []
    dates, bools, stamps, jsons = (DATE_COLS.get(table, []), BOOL_COLS.get(table, []),
                                   TIMESTAMP_COLS.get(table, []), JSON_COLS.get(table, []))

    def conv(col, v, rownum):
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return None
        try:
            if col in dates:
                return dt.date.fromisoformat(str(v))
            if col in bools:
                if int(v) not in (0, 1):
                    raise ValueError(f"not 0/1: {v!r}")
                return bool(int(v))
            if col in stamps:
                return dt.datetime.strptime(str(v), "%Y-%m-%d %H:%M:%S").replace(tzinfo=db.EAT)
            if col in jsons:
                json.loads(v)                       # must be valid JSON; sent as text and cast to jsonb
                return str(v)
            if decl[col] == "INTEGER":
                if float(v) != int(float(v)):
                    raise ValueError(f"not a whole number: {v!r}")
                return int(v)
            return str(v)                           # TEXT: exactly as stored
        except (ValueError, TypeError) as e:
            problems.append(f"{table}.{col} row {rownum}: {e}")
            return None

    cols = list(df.columns)
    recs = [{c: conv(c, v, n) for c, v in zip(cols, row)} for n, row in enumerate(df.itertuples(index=False, name=None), 1)]
    if problems:
        raise ValueError("\n".join(problems[:20]))
    return recs


def conversion_report(data):
    rows = []
    for t, (df, decl) in data.items():
        notes = []
        for c in DATE_COLS.get(t, []): notes.append(f"{c}: text->DATE")
        for c in BOOL_COLS.get(t, []): notes.append(f"{c}: 0/1->BOOLEAN")
        for c in TIMESTAMP_COLS.get(t, []): notes.append(f"{c}: text->TIMESTAMPTZ (EAT)")
        for c in JSON_COLS.get(t, []): notes.append(f"{c}: text->JSONB")
        empties = {c: int((df[c] == "").sum()) for c in df.columns if df[c].dtype == object and (df[c] == "").any()}
        if empties: notes.append("empty strings kept: " + ", ".join(f"{c}={n}" for c, n in empties.items()))
        rows.append((t, len(df), "; ".join(notes) or "-"))
    w = max(len(r[0]) for r in rows)
    print(f"{'table':<{w}}  {'rows':>6}  conversions")
    print(f"{'-' * w}  {'-' * 6}  {'-' * 11}")
    for t, n, note in rows:
        print(f"{t:<{w}}  {n:>6,}  {note}")


# ------------------------------------------------------------------ Postgres side
def existing_objects(con):
    names = db.TABLES + db.VIEWS
    rows = con.execute(text("SELECT table_name, table_type FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_name = ANY(:n)"), {"n": names}).all()
    return {r[0]: r[1] for r in rows}


def drop_all(raw_cur):
    for v in reversed(db.VIEWS):
        raw_cur.execute(f"DROP VIEW IF EXISTS public.{v}")
    for t in reversed(db.TABLES):
        raw_cur.execute(f"DROP TABLE IF EXISTS public.{t}")          # no CASCADE: never takes anything else with it
    for f in FUNCTIONS:
        raw_cur.execute(f"DROP FUNCTION IF EXISTS public.{f}")


def insert_table(con, table, recs, batch):
    if not recs:
        return 0
    cols = list(recs[0])
    vals = [f"CAST(:{c} AS jsonb)" if c in JSON_COLS.get(table, []) else f":{c}" for c in cols]
    stmt = text(f'INSERT INTO public."{table}" ({", ".join(cols)}) VALUES ({", ".join(vals)})')
    for i in range(0, len(recs), batch):
        con.execute(stmt, recs[i:i + batch])
    return len(recs)


def reset_sequences(con):
    out = {}
    for t, col in IDENTITY.items():
        nxt = con.execute(text(f"SELECT setval(pg_get_serial_sequence('public.{t}', '{col}'), "
                               f"COALESCE(MAX({col}), 0) + 1, false) FROM public.{t}")).scalar()
        out[t] = nxt
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="read and check everything; write nothing")
    p.add_argument("--replace", action="store_true", help="drop the existing e-waste tables/views in Postgres first")
    p.add_argument("--yes", action="store_true", help="with --replace: don't ask for the typed confirmation")
    p.add_argument("--sqlite", default=db.SQLITE_PATH, help="source SQLite file (default: ewaste.db)")
    p.add_argument("--batch", type=int, default=500, help="rows per insert batch")
    a = p.parse_args()

    print(f"Source: {a.sqlite} (read-only)")
    data = read_sqlite(a.sqlite)
    conversion_report(data)
    try:
        converted = {t: convert(t, df, decl) for t, (df, decl) in data.items()}
    except ValueError as e:
        sys.exit(f"\nData that can't be converted - nothing was written:\n{e}")
    print(f"\nAll {sum(len(r) for r in converted.values()):,} rows convert cleanly.")

    try:
        engine = db.pg_engine()
    except db.ConfigError as e:
        if a.dry_run:
            print(f"\n(Postgres not checked: {e})\nDry run finished - nothing was written."); return
        sys.exit(str(e))
    print(f"Target: {db.describe(engine)}")

    try:
        with engine.connect() as con:
            version = con.execute(text("SHOW server_version")).scalar()
            found = existing_objects(con)
    except OperationalError as e:            # wrong host/password, network down - say so plainly (never prints the URL)
        sys.exit(f"Can't connect to Supabase: {str(e.orig).strip().splitlines()[0]}\n"
                 "Check DATABASE_URL in .env (Session pooler string, with your password).")
    print(f"Postgres {version}. Existing e-waste objects in public: {', '.join(sorted(found)) or 'none'}")

    if found and not a.replace:
        sys.exit("\nRefusing to continue: these tables/views already exist. Re-run with --replace to drop and recreate them "
                 "(only the e-waste tables, views and trigger functions are dropped).")
    if a.dry_run:
        print("\nDry run finished - nothing was written." + (" A real run would DROP and recreate the objects above." if found else ""))
        return
    if found and not a.yes:
        ans = input(f"\nThis DROPS {len(found)} existing table(s)/view(s) in Supabase and recreates them from ewaste.db.\n"
                    "Type REPLACE to continue: ")
        if ans.strip() != "REPLACE":
            sys.exit("Cancelled - nothing was changed.")

    tables_sql, post_sql = schema_sections()
    with engine.begin() as con:                                     # one transaction: all or nothing
        raw = con.connection.driver_connection.cursor()
        if found:
            drop_all(raw); print("Dropped the old e-waste objects.")
        raw.execute(tables_sql); print("Created tables.")
        for t in db.TABLES:
            n = insert_table(con, t, converted[t], a.batch)
            print(f"  copied {t:<22} {n:>6,} rows")
        raw.execute(post_sql); print("Created views, triggers and row level security.")
        seq = reset_sequences(con)
        print("Sequences: " + ", ".join(f"{t} next id {n}" for t, n in seq.items()))
    print("\nMigration committed. Now run:  python verify_migration.py")


if __name__ == "__main__":
    main()
