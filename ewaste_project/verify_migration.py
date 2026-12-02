#!/usr/bin/env python3
"""
verify_migration.py - compare ewaste.db (SQLite) with the Supabase Postgres copy. Read-only on both sides.

    python verify_migration.py            # prints a results table; exit code 0 = everything matches
    python verify_migration.py --sample 50

Checks: row counts; SUM/MIN/MAX of every numeric, date and flag column; devices per fiscal year and per
year x organisation type; the full output of every analysis view; and a random sample of rows per table
compared field by field. Postgres values are compared in SQLite's form (ISO-date text, 0/1, Kenya-time text).
"""
import argparse
import random
import sys

from sqlalchemy import text

import db


def fetch(engine, sql, **params):
    with engine.connect() as con:
        return [tuple(db.plain(v) for v in r) for r in con.execute(text(sql), params)]


def columns(sq):
    """table -> [(column, declared type, is_pk)] from SQLite."""
    out = {}
    with sq.connect() as con:
        for t in db.TABLES:
            out[t] = [(r[1], (r[2] or "").upper(), r[5]) for r in con.exec_driver_sql(f'PRAGMA table_info("{t}")')]
    return out


FLAGS = {"is_complete", "is_consumable", "resolved"}
DATES = {"start_date", "end_date", "delivery_date", "changed_at"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sample", type=int, default=20, help="random rows per table to compare field by field")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--sqlite", default=db.SQLITE_PATH)
    a = ap.parse_args()
    sq, pg = db.sqlite_engine(a.sqlite, readonly=True), db.pg_engine()
    print(f"SQLite: {a.sqlite}\nPostgres: {db.describe(pg)}\n")
    results, details = [], []

    def check(group, name, s, p, note=""):
        ok = s == p
        results.append((group, name, s, p, ok))
        if not ok and note:
            details.append(note)
        return ok

    def short(v):
        if isinstance(v, (list, tuple)) and len(v) == 1:
            v = v[0]
        s = f"{v:,}" if isinstance(v, int) else str(v)
        return s if len(s) <= 34 else s[:31] + "..."

    cols = columns(sq)

    # 1. row counts
    for t in db.TABLES:
        sql = f'SELECT COUNT(*) FROM "{t}"'
        check("rows", t, fetch(sq, sql)[0][0], fetch(pg, sql)[0][0])

    # 2. sums and min/max of numeric, date and flag columns
    for t, cs in cols.items():
        for c, typ, _ in cs:
            if c in FLAGS:
                sql = f'SELECT SUM(CASE WHEN {c} THEN 1 ELSE 0 END) FROM "{t}"'
                check("flags", f"{t}.{c} (true count)", fetch(sq, sql)[0], fetch(pg, sql)[0])
            elif c in DATES:
                sql = f'SELECT MIN({c}), MAX({c}), COUNT({c}) FROM "{t}"'
                check("dates", f"{t}.{c} min/max/n", fetch(sq, sql)[0], fetch(pg, sql)[0])
            elif typ == "INTEGER":
                sql = f'SELECT SUM({c}), MIN({c}), MAX({c}) FROM "{t}"'
                check("numbers", f"{t}.{c} sum/min/max", fetch(sq, sql)[0], fetch(pg, sql)[0])

    # 3. the main aggregates: devices per fiscal year and per year x organisation type
    per_fy = """SELECT fy.label, SUM(c.delivered_qty), (SELECT SUM(d.quantity) FROM deliveries d JOIN collections c2
                ON c2.collection_id = d.collection_id WHERE c2.fy_id = fy.fy_id) FROM collections c
                JOIN fiscal_years fy ON fy.fy_id = c.fy_id GROUP BY fy.fy_id, fy.label ORDER BY fy.label"""
    s, p = dict((r[0], r[1:]) for r in fetch(sq, per_fy)), dict((r[0], r[1:]) for r in fetch(pg, per_fy))
    for fy in sorted(set(s) | set(p)):
        check("per year", f"FY{fy} delivered / deliveries", s.get(fy), p.get(fy))
    per_cat = """SELECT fy.label, cat.name, SUM(c.delivered_qty) FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id
                 JOIN org_categories cat ON cat.category_id = c.category_id GROUP BY fy.label, cat.name ORDER BY 1, 2"""
    s, p = {r[:2]: r[2] for r in fetch(sq, per_cat)}, {r[:2]: r[2] for r in fetch(pg, per_cat)}
    for k in sorted(set(s) | set(p)):
        check("per year+type", f"FY{k[0]} {k[1]}", s.get(k), p.get(k))
    items = "SELECT fiscal_year, SUM(quantity) FROM v_items GROUP BY fiscal_year ORDER BY 1"
    s, p = dict(fetch(sq, items)), dict(fetch(pg, items))
    for fy in sorted(set(s) | set(p)):
        check("per year", f"FY{fy} itemised devices", s.get(fy), p.get(fy))

    # 4. every view, row for row (order-independent)
    for v in db.VIEWS:
        sql = f"SELECT * FROM {v}"
        s, p = sorted(fetch(sq, sql), key=repr), sorted(fetch(pg, sql), key=repr)
        diff = [r for r in s if r not in p][:3] + [r for r in p if r not in s][:3]
        check("views", f"{v} ({len(s)} rows)", len(s) if s == p else f"{len(s)} rows", len(p) if s == p else f"{len(p)} rows",
              f"{v}: first differing rows:\n    " + "\n    ".join(map(str, diff)))

    # 5. random rows, field by field
    rnd = random.Random(a.seed)
    for t, cs in cols.items():
        pk = [c for c, _, k in sorted(cs, key=lambda x: x[2]) if k]
        names = [c for c, _, _ in cs]
        keys = fetch(sq, f'SELECT {", ".join(pk)} FROM "{t}"')
        picked = rnd.sample(keys, min(a.sample, len(keys)))
        where = " AND ".join(f"{c} = :k{i}" for i, c in enumerate(pk))
        sql = f'SELECT {", ".join(names)} FROM "{t}" WHERE {where}'
        bad = []
        for key in picked:
            params = {f"k{i}": v for i, v in enumerate(key)}
            rs, rp = fetch(sq, sql, **params), fetch(pg, sql, **params)
            if len(rs) != 1 or len(rp) != 1:
                bad.append(f"{t} {dict(zip(pk, key))}: found {len(rs)} in SQLite, {len(rp)} in Postgres"); continue
            for c, vs, vp in zip(names, rs[0], rp[0]):
                if vs != vp:
                    bad.append(f"{t} {dict(zip(pk, key))} {c}: SQLite {vs!r} vs Postgres {vp!r}")
        check("sample", f"{t}: {len(picked)} random rows", f"{len(picked)} rows", f"{len(picked) - len(bad)} match" if bad else f"{len(picked)} rows",
              "\n".join(bad[:10]))

    # report
    w = [max(len(str(x)) for x in col) for col in zip(*[(g, n, short(s), short(p)) for g, n, s, p, _ in results],
                                                       ("check", "item", "SQLite", "Postgres"))]
    line = lambda *v: print("  ".join(str(x).ljust(n) for x, n in zip(v, w + [6])))
    line("check", "item", "SQLite", "Postgres", "result")
    line(*("-" * n for n in w), "------")
    for g, n, s, p, ok in results:
        line(g, n, short(s), short(p), "OK" if ok else "DIFF")
    bad = [r for r in results if not r[4]]
    print(f"\n{len(results) - len(bad)} of {len(results)} checks match.")
    if bad:
        print("\nMISMATCHES:")
        for d in details:
            print("  " + d)
        sys.exit(1)
    print("Everything matches.")


if __name__ == "__main__":
    main()
