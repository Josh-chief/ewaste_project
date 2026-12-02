"""
db.py - the one place that knows where the e-waste database lives.

    Supabase Postgres (default)  DATABASE_URL from the environment, from .env next to this file,
                                 or from Streamlit secrets (st.secrets["DATABASE_URL"]) when deployed.
    Local SQLite (rollback)      USE_SQLITE=1  ->  ewaste.db next to this file (or $EWASTE_DB).

Everything else (app.py, ewaste.py, the migration and verification scripts) gets its engine from here.
SQL written for both backends uses SQLAlchemy named parameters (:name), COALESCE, TRUE/FALSE,
ON CONFLICT and RETURNING - all of which SQLite 3.35+ and Postgres understand.

The connection string is never printed: describe() reports only the backend and host.
"""
import datetime as dt
import decimal
import json
import os
import sqlite3
import tempfile
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url

HERE = os.path.dirname(os.path.abspath(__file__))
SQLITE_PATH = os.environ.get("EWASTE_DB") or os.path.join(HERE, "ewaste.db")
SQLITE_SCHEMA = os.path.join(HERE, "schema.sql")
EAT = dt.timezone(dt.timedelta(hours=3), "EAT")      # Kenya time (no daylight saving); how audit times are shown

# every table, parents before children (foreign-key order)
TABLES = ["fiscal_years", "org_categories", "organizations", "organization_aliases", "device_groups", "device_types",
          "device_aliases", "collections", "deliveries", "collection_items", "reported_summary", "data_quality_log",
          "audit_log"]
VIEWS = ["v_deliveries", "v_items", "v_fy_summary", "v_fy_category", "v_monthly", "v_org_totals", "v_device_fy",
         "v_collection_check", "v_reconciliation"]


class ConfigError(RuntimeError):
    pass


# ------------------------------------------------------------------ configuration
def _load_dotenv():
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for p in (os.path.join(HERE, ".env"), os.path.join(os.path.dirname(HERE), ".env")):
        if os.path.exists(p):
            load_dotenv(p, override=False)        # a real environment variable wins over .env


_load_dotenv()


def use_sqlite():
    return os.environ.get("USE_SQLITE", "").strip().lower() in ("1", "true", "yes")


def database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    secrets_note = ""
    if not url:
        try:                                       # Streamlit Community Cloud: Settings -> Secrets
            import streamlit as st
            url = str(st.secrets.get("DATABASE_URL", "")).strip()
            if not url:                            # say which keys were found (names only, never values)
                keys = ", ".join(sorted(st.secrets.keys())) or "none"
                secrets_note = f" (Streamlit secrets were read; keys found: {keys})"
        except Exception as e:                     # e.g. the Secrets box isn't valid TOML
            url = ""
            secrets_note = f" (Streamlit secrets could not be read: {type(e).__name__}: {e})"
    if not url:
        raise ConfigError("DATABASE_URL is not set. Put it in .env (see .env.example) or in Streamlit secrets, "
                          "or set USE_SQLITE=1 to use the local ewaste.db." + secrets_note)
    if "YOUR_" in url or "[YOUR-PASSWORD]" in url:
        raise ConfigError("DATABASE_URL still has the placeholder from .env.example. Replace it with your Supabase "
                          "Session pooler connection string (Supabase -> Connect -> Session pooler), including your password.")
    # accept the plain form Supabase shows and use the psycopg 3 driver
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache(maxsize=None)
def _pg_engine(url):
    eng = create_engine(url, pool_size=3, max_overflow=2, pool_pre_ping=True, pool_recycle=300,
                        connect_args={"connect_timeout": 15, "application_name": "ewaste-app"})

    @event.listens_for(eng, "connect")
    def _session_setup(dbapi_con, _):
        with dbapi_con.cursor() as cur:
            cur.execute("SET TIME ZONE 'Africa/Nairobi'")   # timestamps come back in Kenya time
        dbapi_con.commit()
    return eng


# SQLite stores dates as ISO text, exactly as ewaste.db always has (explicit: Python 3.12+ deprecates the implicit adapter)
sqlite3.register_adapter(dt.date, lambda d: d.isoformat())
sqlite3.register_adapter(dt.datetime, lambda d: d.strftime("%Y-%m-%d %H:%M:%S"))


@lru_cache(maxsize=None)
def _sqlite_engine(path, readonly=False):
    uri = Path(os.path.abspath(path)).as_uri() + ("?mode=ro" if readonly else "")
    eng = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False))

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_con, _):
        dbapi_con.execute("PRAGMA foreign_keys = ON")
    eng.ew_path = path
    return eng


def sqlite_engine(path=None, readonly=False):
    path = os.path.abspath(path or SQLITE_PATH)
    if not os.path.exists(path):
        raise ConfigError(f"Database not found: {path}")
    return _sqlite_engine(path, readonly)


def get_engine(sqlite_path=None):
    """The engine to use. An explicit sqlite_path (ewaste.py --db FILE) always means that SQLite file."""
    if sqlite_path or use_sqlite():
        return sqlite_engine(sqlite_path)
    return _pg_engine(database_url())


def pg_engine():
    """Postgres engine regardless of USE_SQLITE (for the migration and verification scripts)."""
    return _pg_engine(database_url())


def is_postgres(engine):
    return engine.dialect.name == "postgresql"


def describe(engine=None):
    engine = engine or get_engine()
    if is_postgres(engine):
        return f"Supabase Postgres ({make_url(engine.url).host})"
    return f"local SQLite ({os.path.basename(getattr(engine, 'ew_path', SQLITE_PATH))})"


def data_version(engine=None):
    """Cheap value that changes whenever data changes (SQLite: file time; Postgres: latest audit entry)."""
    engine = engine or get_engine()
    if not is_postgres(engine):
        return os.path.getmtime(getattr(engine, "ew_path", SQLITE_PATH))
    with engine.connect() as con:
        return tuple(con.execute(text("SELECT COALESCE(MAX(audit_id), 0), (SELECT COUNT(*) FROM deliveries) FROM audit_log")).one())


# ------------------------------------------------------------------ simple connection (used by ewaste.py)
class Row(tuple):
    """A result row usable as row[0], row['name'] and dict(row) - the way sqlite3.Row was used."""
    def __new__(cls, keys, values):
        r = super().__new__(cls, values); r._keys = keys; return r

    def __getitem__(self, k):
        return super().__getitem__(self._keys.index(k) if isinstance(k, str) else k)

    def keys(self):
        return list(self._keys)


class Result:
    def __init__(self, res):
        self._keys = list(res.keys()) if res.returns_rows else []
        self._rows = [Row(self._keys, [plain(v) for v in r]) for r in res] if res.returns_rows else []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


_open = []          # connections handed out, so a long-running app can close any a command left open


class Connection:
    """One transaction on the configured database. SQL uses :named parameters and must suit both backends."""
    def __init__(self, engine, readonly=False):
        self.engine, self.postgres = engine, is_postgres(engine)
        self._con = engine.connect()
        if readonly and self.postgres:
            self._con.execute(text("SET TRANSACTION READ ONLY"))
        _open.append(self)

    def execute(self, sql, params=None):
        return Result(self._con.execute(text(sql), params or {}))

    def commit(self):
        self._con.commit()

    def close(self):
        if self._con is not None:
            self._con.close()             # anything not committed is rolled back
            self._con = None
        if self in _open:
            _open.remove(self)

    def __del__(self):
        try: self.close()
        except Exception: pass


def connect(sqlite_path=None, readonly=False):
    eng = sqlite_engine(sqlite_path, readonly=True) if (readonly and (sqlite_path or use_sqlite())) else get_engine(sqlite_path)
    return Connection(eng, readonly)


def close_open():
    for c in list(_open):
        c.close()


# ------------------------------------------------------------------ values
def plain(v):
    """Postgres values -> the plain types SQLite returns (ISO-date text, 0/1, int/float, JSON text)."""
    if v is None or isinstance(v, (str, int, float)) and not isinstance(v, bool):
        return v
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(EAT).replace(tzinfo=None)
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return v


def plain_frame(df):
    """Apply plain() to the object/bool columns of a DataFrame (Postgres results look like SQLite's)."""
    import pandas as pd
    for c in df.columns:
        s = df[c]
        if isinstance(s.dtype, pd.DatetimeTZDtype):
            df[c] = s.dt.tz_convert(EAT).dt.strftime("%Y-%m-%d %H:%M:%S")
        elif s.dtype == bool:
            df[c] = s.astype(int)
        elif s.dtype == object:
            conv = s.map(plain)
            if conv.map(lambda x: isinstance(x, (int, float)) or x is None).all() and conv.notna().any():
                conv = pd.to_numeric(conv)
            df[c] = conv
    return df


# ------------------------------------------------------------------ SQLite snapshot (download + backups)
def _schema_parts():
    sql = open(SQLITE_SCHEMA, encoding="utf-8").read()
    i, j = sql.index("-- ---------- Triggers"), sql.index("-- ---------- Analysis views")
    return sql[:i], sql[i:j], sql[j:]         # tables, triggers, views


def snapshot_sqlite(path, engine=None):
    """Write a complete, standalone ewaste.db-style SQLite file to `path` from the current database."""
    engine = engine or get_engine()
    if os.path.exists(path):
        os.remove(path)
    if not is_postgres(engine):                  # SQLite: a consistent online copy
        src, dst = engine.raw_connection(), sqlite3.connect(path)
        try:
            with dst:
                src.driver_connection.backup(dst)
        finally:
            src.close(); dst.close()
        return path
    tables, triggers, views = _schema_parts()
    out = sqlite3.connect(path)
    try:
        out.executescript(tables)
        with engine.connect() as con:
            con.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))   # one consistent picture
            for t in TABLES:
                res = con.execute(text(f'SELECT * FROM "{t}"'))
                cols = list(res.keys())
                rows = [tuple(plain(v) for v in r) for r in res]
                if rows:
                    out.executemany(f'INSERT INTO "{t}" ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})', rows)
        out.commit()
        out.executescript(triggers + views)        # triggers after the data, as in the original build
        out.commit()
    finally:
        out.close()
    return path


def snapshot_bytes(engine=None):
    with tempfile.TemporaryDirectory() as tmp:
        p = snapshot_sqlite(os.path.join(tmp, "ewaste.db"), engine)
        with open(p, "rb") as f:
            return f.read()
