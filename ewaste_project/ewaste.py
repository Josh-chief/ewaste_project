#!/usr/bin/env python3
"""
ewaste.py - retrieve, update and export the e-waste collection database.
The database is Supabase Postgres (DATABASE_URL in .env), or the local ewaste.db with USE_SQLITE=1 or --db FILE
(see db.py). Excel import/export additionally needs `openpyxl`.

  python ewaste.py summary                       # devices collected per fiscal year
  python ewaste.py summary --by category
  python ewaste.py deliveries --fy 2025-26 --org kengen
  python ewaste.py devices --fy 2025-26 --no-consumables
  python ewaste.py show 120                      # one collection with its deliveries + device breakdown
  python ewaste.py add --date 2026-11-25 --org "ICT Authority" --qty 80 --item CPU=30 --item Monitors=30 --item UPS=20
  python ewaste.py update-delivery 280 --qty 85
  python ewaste.py template                      # blank Excel entry sheet; fill it, then:
  python ewaste.py import-xlsx new_deliveries.xlsx            # dry run
  python ewaste.py import-xlsx new_deliveries.xlsx --commit   # apply
  python ewaste.py query "SELECT * FROM v_fy_summary"
  python ewaste.py check ; python ewaste.py quality
  python ewaste.py export-xlsx ewaste_export.xlsx
"""
import argparse, csv, datetime as dt, difflib, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import db  # noqa: E402  (database location and connections)

DEFAULT_DB = db.SQLITE_PATH       # the local SQLite file (used with USE_SQLITE=1 or --db)


def akey(s):
    return re.sub(r'\s+', ' ', str(s).lower()).strip()


def connect(path=None, readonly=False):
    """path = a SQLite file (--db); None = the configured database (Supabase, or ewaste.db with USE_SQLITE=1)."""
    try:
        return db.connect(path, readonly)
    except db.ConfigError as e:
        sys.exit(str(e))


# ------------------------------------------------------------------ printing
def show_rows(rows, csv_out=False, limit=None):
    if not rows:
        print('(no rows)'); return
    cols = rows[0].keys()
    data = [[('' if r[c] is None else r[c]) for c in cols] for r in rows]
    if csv_out:
        w = csv.writer(sys.stdout); w.writerow(cols); w.writerows(data); return
    shown = data if not limit else data[:limit]
    width = [min(60, max(len(str(c)), *(len(f'{v:,}' if isinstance(v, int) and not isinstance(v, bool) else str(v)) for v in (row[i] for row in shown)))) for i, c in enumerate(cols)]
    def fmt(v, w, num):
        s = f'{v:,}' if isinstance(v, int) and not isinstance(v, bool) else str(v)
        s = s if len(s) <= w else s[:w - 1] + '…'
        return s.rjust(w) if num else s.ljust(w)
    print('  '.join(str(c).ljust(w) for c, w in zip(cols, width)))
    print('  '.join('-' * w for w in width))
    for row in shown:
        print('  '.join(fmt(v, w, isinstance(v, (int, float))) for v, w in zip(row, width)))
    if limit and len(data) > limit:
        print(f'... {len(data) - limit} more rows (use --csv or --limit 0 to see all)')


# ------------------------------------------------------------------ lookups
def fy_of(date_iso):
    d = dt.date.fromisoformat(date_iso)
    y = d.year if d.month >= 7 else d.year - 1
    return f'{y}-{str(y + 1)[2:]}'


def parse_date(s):
    s = s.strip()
    for f in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%d %b %Y', '%d %B %Y'):
        try: return dt.datetime.strptime(s, f).date().isoformat()
        except ValueError: pass
    sys.exit(f"Cannot read date '{s}'. Use YYYY-MM-DD.")


def resolve_org(con, name, create_category=None):
    k = akey(name)
    r = con.execute('SELECT org_id, site FROM organization_aliases WHERE alias=:k', {'k': k}).fetchone()
    if r: return r['org_id'], r['site'], False
    r = con.execute('SELECT org_id FROM organizations WHERE lower(name)=:k', {'k': k}).fetchone()
    if r: return r['org_id'], None, False
    if create_category:
        cid = resolve_category(con, create_category)
        oid = con.execute('INSERT INTO organizations(name, default_category_id) VALUES (:n, :c) RETURNING org_id', {'n': name.strip(), 'c': cid}).fetchone()[0]
        con.execute('INSERT INTO organization_aliases(alias, org_id, site) VALUES (:k, :o, NULL) ON CONFLICT (alias) DO NOTHING', {'k': k, 'o': oid})
        return oid, None, True
    names = [r['name'] for r in con.execute('SELECT name FROM organizations')]
    close = difflib.get_close_matches(name, names, n=5, cutoff=0.5)
    sys.exit(f"Organization '{name}' not found." + (f" Did you mean: {'; '.join(close)}?" if close else '') +
             "\nUse the exact name above, or add --new-org with --category to create it.")


def resolve_category(con, name):
    r = con.execute('SELECT category_id FROM org_categories WHERE lower(name)=:k', {'k': akey(name)}).fetchone()
    if r: return r['category_id']
    names = [r['name'] for r in con.execute('SELECT name FROM org_categories ORDER BY sort_order')]
    sys.exit(f"Unknown category '{name}'. Choose one of: {', '.join(names)}")


def resolve_device(con, name):
    k = akey(name)
    r = con.execute('SELECT device_type_id FROM device_aliases WHERE alias=:k', {'k': k}).fetchone()
    if r: return r['device_type_id']
    r = con.execute('SELECT device_type_id FROM device_types WHERE lower(name)=:k', {'k': k}).fetchone()
    if r: return r['device_type_id']
    names = [r['name'] for r in con.execute('SELECT name FROM device_types')]
    close = difflib.get_close_matches(name, names, n=5, cutoff=0.4)
    sys.exit(f"Device type '{name}' not recognised." + (f" Did you mean: {'; '.join(close)}?" if close else '') +
             "\nList them with:  ewaste.py query \"SELECT name FROM device_types\"   or add a new one with  ewaste.py add-device-type")


def get_fy(con, label):
    r = con.execute('SELECT fy_id FROM fiscal_years WHERE label=:l', {'l': label}).fetchone()
    if r: return r['fy_id']
    y = int(label[:4])
    fid = con.execute('INSERT INTO fiscal_years(label,start_date,end_date,is_complete,notes) VALUES (:l,:s,:e,FALSE,:n) RETURNING fy_id',
                      {'l': label, 's': dt.date(y, 7, 1), 'e': dt.date(y + 1, 6, 30), 'n': 'added automatically'}).fetchone()[0]
    print(f'  (created fiscal year {label})')
    return fid


def parse_items(con, items):
    out = {}
    for it in items or []:
        if '=' not in it: sys.exit(f"Item '{it}' must look like  CPU=10")
        n, q = it.rsplit('=', 1)
        try: q = int(q)
        except ValueError: sys.exit(f"Quantity in '{it}' must be a whole number")
        did = resolve_device(con, n)
        out[did] = out.get(did, 0) + q
    return out


# ------------------------------------------------------------------ core writes
def new_collection(con, fy_label, org_id, cat_id, site, date_iso, qty, items, date_raw=None, note=None, source='ewaste.py'):
    fy_id = get_fy(con, fy_label)
    cid = con.execute('INSERT INTO collections(fy_id,org_id,category_id,site,notes,source_ref) VALUES (:f,:o,:c,:s,:n,:r) RETURNING collection_id',
                      {'f': fy_id, 'o': org_id, 'c': cat_id, 's': site, 'n': note, 'r': source}).fetchone()[0]
    did_ = con.execute('INSERT INTO deliveries(collection_id,delivery_date,date_as_recorded,quantity,source_ref) VALUES (:c,:d,:raw,:q,:r) RETURNING delivery_id',
                       {'c': cid, 'd': dt.date.fromisoformat(date_iso), 'raw': date_raw or date_iso, 'q': qty, 'r': source}).fetchone()[0]
    for did, q in items.items():
        if q: con.execute('INSERT INTO collection_items(collection_id,device_type_id,quantity) VALUES (:c,:t,:q)', {'c': cid, 't': did, 'q': q})
    return cid, did_


# ------------------------------------------------------------------ commands
def cmd_summary(a):
    con = connect(a.db, True)
    if a.by == 'category':
        rows = con.execute('SELECT fiscal_year, category, devices_delivered, organizations, collections FROM v_fy_category ORDER BY fiscal_year, devices_delivered DESC').fetchall()
    elif a.by == 'month':
        rows = con.execute('SELECT * FROM v_monthly ORDER BY month').fetchall()
    else:
        rows = con.execute("SELECT fiscal_year, devices_delivered, organizations, deliveries, CASE WHEN is_complete THEN 'complete' ELSE 'in progress' END AS status FROM v_fy_summary ORDER BY fiscal_year").fetchall()
        show_rows(rows, a.csv); tot = sum(r['devices_delivered'] for r in rows)
        if not a.csv: print(f'\nTotal devices delivered: {tot:,}')
        return
    show_rows(rows, a.csv, a.limit)


def like(text):
    """Case-insensitive 'contains' pattern (SQLite's LIKE ignores case, Postgres' doesn't, so both sides are lowered)."""
    return f'%{text.lower()}%'


def cmd_deliveries(a):
    con = connect(a.db, True)
    w, p = ['1=1'], {}
    if a.fy: w.append('fiscal_year = :fy'); p['fy'] = a.fy
    if a.org: w.append("(lower(organization) LIKE :org OR lower(COALESCE(site,'')) LIKE :org)"); p['org'] = like(a.org)
    if a.category: w.append('lower(category) LIKE :cat'); p['cat'] = like(a.category)
    if a.since: w.append('delivery_date >= :since'); p['since'] = dt.date.fromisoformat(parse_date(a.since))
    if a.until: w.append('delivery_date <= :until'); p['until'] = dt.date.fromisoformat(parse_date(a.until))
    rows = con.execute(f"SELECT delivery_id, collection_id, fiscal_year, delivery_date, category, organization, site, quantity FROM v_deliveries WHERE {' AND '.join(w)} "
                       "ORDER BY delivery_date IS NOT NULL, delivery_date, delivery_id", p).fetchall()
    show_rows(rows, a.csv, a.limit)
    if not a.csv and rows: print(f'\n{len(rows)} deliveries, {sum(r["quantity"] for r in rows):,} devices')


def cmd_orgs(a):
    con = connect(a.db, True)
    rows = con.execute('SELECT * FROM v_org_totals WHERE lower(organization) LIKE :s ORDER BY devices_delivered DESC', {'s': like(a.search or '')}).fetchall()
    show_rows(rows, a.csv, a.limit)


def cmd_devices(a):
    con = connect(a.db, True)
    w, p = ['1=1'], {}
    if a.fy: w.append('fiscal_year = :fy'); p['fy'] = a.fy
    if a.group: w.append('lower(device_group) LIKE :g'); p['g'] = like(a.group)
    if a.no_consumables: w.append('is_consumable = FALSE')
    col = 'device_group, device_type' if a.by == 'type' else 'device_group'
    if a.pivot:
        fys = [r[0] for r in con.execute('SELECT label FROM fiscal_years ORDER BY label') if re.fullmatch(r'\d{4}-\d{2}', r[0])]
        piv = ', '.join(f"SUM(CASE WHEN fiscal_year = '{f}' THEN quantity END) AS \"FY{f[2:]}\"" for f in fys)
        rows = con.execute(f"SELECT device_type, device_group, {piv}, SUM(quantity) AS total FROM v_items WHERE {' AND '.join(w)} "
                           "GROUP BY device_type, device_group ORDER BY total DESC", p).fetchall()
    else:
        rows = con.execute(f"SELECT {col}, SUM(quantity) AS quantity FROM v_items WHERE {' AND '.join(w)} GROUP BY {col} ORDER BY quantity DESC", p).fetchall()
    show_rows(rows, a.csv, a.limit)


def cmd_show(a):
    con = connect(a.db, True)
    c = con.execute("""SELECT c.*, fy.label AS fy, o.name AS org, cat.name AS cat FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id
                       JOIN organizations o ON o.org_id = c.org_id JOIN org_categories cat ON cat.category_id = c.category_id
                       WHERE c.collection_id = :id""", {'id': a.collection_id}).fetchone()
    if not c: sys.exit('No such collection')
    print(f"Collection {c['collection_id']}  FY{c['fy']}  {c['cat']}\n  {c['org']}" + (f"  [{c['site']}]" if c['site'] else '') +
          f"\n  delivered {c['delivered_qty']:,}   source: {c['source_ref']}" + (f"\n  note: {c['notes']}" if c['notes'] else ''))
    print('\nDeliveries'); show_rows(con.execute('SELECT delivery_id, delivery_date, date_as_recorded, quantity, date_note FROM deliveries WHERE collection_id = :id ORDER BY delivery_date', {'id': a.collection_id}).fetchall())
    items = con.execute('SELECT t.name AS device_type, g.name AS "group", ci.quantity, ci.source_labels FROM collection_items ci JOIN device_types t ON t.device_type_id = ci.device_type_id '
                        'JOIN device_groups g ON g.group_id = t.group_id WHERE ci.collection_id = :id ORDER BY ci.quantity DESC', {'id': a.collection_id}).fetchall()
    print('\nDevice breakdown'); show_rows(items)
    if items:
        s = sum(r['quantity'] for r in items)
        print(f"\nitemised {s:,} vs delivered {c['delivered_qty']:,}" + ('' if s == c['delivered_qty'] else f"  (difference {s - c['delivered_qty']:+,})"))


def usual_category(con, org_id):
    return con.execute('SELECT c.name FROM organizations o JOIN org_categories c ON c.category_id = o.default_category_id WHERE o.org_id = :o', {'o': org_id}).fetchone()[0]


def cmd_add(a):
    con = connect(a.db)
    date_iso = parse_date(a.date)
    org_id, alias_site, created = resolve_org(con, a.org, a.category if a.new_org else None)
    cat = a.category or usual_category(con, org_id)
    cat_id = resolve_category(con, cat)
    site = a.site or alias_site
    items = parse_items(con, a.item)
    if a.collection:
        r = con.execute('SELECT collection_id FROM collections WHERE collection_id = :c', {'c': a.collection}).fetchone()
        if not r: sys.exit('No such collection')
        did = con.execute('INSERT INTO deliveries(collection_id,delivery_date,date_as_recorded,quantity,source_ref) VALUES (:c,:d,:raw,:q,:r) RETURNING delivery_id',
                          {'c': a.collection, 'd': dt.date.fromisoformat(date_iso), 'raw': a.date, 'q': a.qty, 'r': 'ewaste.py'}).fetchone()[0]
        cid = a.collection
        for t, q in items.items():
            con.execute('INSERT INTO collection_items(collection_id,device_type_id,quantity) VALUES (:c,:t,:q) '
                        'ON CONFLICT (collection_id, device_type_id) DO UPDATE SET quantity = collection_items.quantity + excluded.quantity', {'c': cid, 't': t, 'q': q})
    else:
        cid, did = new_collection(con, fy_of(date_iso), org_id, cat_id, site, date_iso, a.qty, items, a.date, a.note)
    if items and sum(items.values()) != a.qty:
        print(f'  note: device items add up to {sum(items.values())} but delivery quantity is {a.qty}')
    con.commit()
    print(f'Added delivery {did} in collection {cid} (FY{fy_of(date_iso)}).' + ('  New organisation created.' if created else ''))


def cmd_update_delivery(a):
    con = connect(a.db)
    r = con.execute('SELECT * FROM deliveries WHERE delivery_id = :id', {'id': a.delivery_id}).fetchone()
    if not r: sys.exit('No such delivery')
    sets, p = [], {'id': a.delivery_id}
    if a.qty is not None: sets.append('quantity = :q'); p['q'] = a.qty
    if a.date: sets += ['delivery_date = :d', 'date_as_recorded = :raw']; p.update(d=dt.date.fromisoformat(parse_date(a.date)), raw=a.date)
    if a.note is not None: sets.append('date_note = :note'); p['note'] = a.note
    if not sets: sys.exit('Nothing to update (use --qty, --date or --note)')
    con.execute(f"UPDATE deliveries SET {', '.join(sets)} WHERE delivery_id = :id", p); con.commit()
    print(f'Updated delivery {a.delivery_id}.')


def cmd_update_collection(a):
    con = connect(a.db)
    r = con.execute('SELECT * FROM collections WHERE collection_id = :id', {'id': a.collection_id}).fetchone()
    if not r: sys.exit('No such collection')
    sets, p = [], {'id': a.collection_id}
    if a.org: oid, _, _ = resolve_org(con, a.org); sets.append('org_id = :o'); p['o'] = oid
    if a.category: sets.append('category_id = :c'); p['c'] = resolve_category(con, a.category)
    if a.site is not None: sets.append('site = :s'); p['s'] = a.site or None
    if a.note is not None: sets.append('notes = :n'); p['n'] = a.note
    if not sets: sys.exit('Nothing to update (use --org, --category, --site or --note)')
    con.execute(f"UPDATE collections SET {', '.join(sets)} WHERE collection_id = :id", p); con.commit()
    print(f'Updated collection {a.collection_id}.')


def cmd_set_item(a):
    con = connect(a.db)
    if not con.execute('SELECT 1 FROM collections WHERE collection_id = :id', {'id': a.collection_id}).fetchone(): sys.exit('No such collection')
    for t, q in parse_items(con, a.item).items():
        if q == 0: con.execute('DELETE FROM collection_items WHERE collection_id = :c AND device_type_id = :t', {'c': a.collection_id, 't': t})
        else: con.execute('INSERT INTO collection_items(collection_id,device_type_id,quantity) VALUES (:c,:t,:q) '
                          'ON CONFLICT (collection_id, device_type_id) DO UPDATE SET quantity = excluded.quantity', {'c': a.collection_id, 't': t, 'q': q})
    con.commit(); print('Done.'); cmd_show(argparse.Namespace(db=a.db, collection_id=a.collection_id))


def cmd_delete(a):
    con = connect(a.db)
    if a.kind == 'delivery':
        r = con.execute('SELECT collection_id, quantity, delivery_date FROM deliveries WHERE delivery_id = :id', {'id': a.id}).fetchone()
        if not r: sys.exit('No such delivery')
        what = f'delivery {a.id} ({r["delivery_date"]}, {r["quantity"]} devices)'
    else:
        r = con.execute('SELECT delivered_qty FROM collections WHERE collection_id = :id', {'id': a.id}).fetchone()
        if not r: sys.exit('No such collection')
        what = f'collection {a.id} and all its deliveries/items ({r["delivered_qty"]} devices)'
    if not a.yes: sys.exit(f'This would delete {what}. Re-run with --yes to confirm (the change is recorded in audit_log).')
    con.execute('DELETE FROM deliveries WHERE delivery_id = :id' if a.kind == 'delivery' else 'DELETE FROM collections WHERE collection_id = :id', {'id': a.id}); con.commit()
    print(f'Deleted {what}.')


def cmd_add_device_type(a):
    con = connect(a.db)
    g = con.execute('SELECT group_id FROM device_groups WHERE lower(name) = :g', {'g': akey(a.group)}).fetchone()
    if not g: sys.exit('Unknown group. Groups: ' + ', '.join(r[0] for r in con.execute('SELECT name FROM device_groups ORDER BY sort_order')))
    tid = con.execute('INSERT INTO device_types(name,group_id,is_consumable) VALUES (:n,:g,:c) RETURNING device_type_id',
                      {'n': a.name, 'g': g[0], 'c': bool(a.consumable)}).fetchone()[0]
    con.execute('INSERT INTO device_aliases(alias, device_type_id) VALUES (:a,:t) ON CONFLICT (alias) DO NOTHING', {'a': akey(a.name), 't': tid})
    con.commit(); print(f"Added device type '{a.name}'.")


def cmd_alias(a):
    con = connect(a.db)
    if a.kind == 'device':
        con.execute('INSERT INTO device_aliases(alias, device_type_id) VALUES (:a,:t) ON CONFLICT (alias) DO UPDATE SET device_type_id = excluded.device_type_id',
                    {'a': akey(a.alias), 't': resolve_device(con, a.target)})
    else:
        oid, _, _ = resolve_org(con, a.target)
        con.execute('INSERT INTO organization_aliases(alias, org_id, site) VALUES (:a,:o,:s) ON CONFLICT (alias) DO UPDATE SET org_id = excluded.org_id, site = excluded.site',
                    {'a': akey(a.alias), 'o': oid, 's': a.site})
    con.commit(); print('Alias saved.')


def cmd_query(a):
    from sqlalchemy.exc import SQLAlchemyError
    con = connect(a.db, True)
    sql = a.sql.strip().rstrip(';')
    allowed = r'(?is)^\s*(select|with)\b' if con.postgres else r'(?is)^\s*(select|with|pragma\s+table_info)\b'
    if not re.match(allowed, sql): sys.exit('query only runs SELECT statements (use the other commands to change data).')
    try: rows = con.execute(sql.replace(':', '\\:')).fetchall()      # a ':' in the SQL is literal text, not a parameter
    except SQLAlchemyError as e: sys.exit(f'SQL error: {getattr(e, "orig", e)}')
    show_rows(rows, a.csv, a.limit)


def cmd_quality(a):
    con = connect(a.db, True)
    w, p = ['1=1'], {}
    if a.severity: w.append('severity = :s'); p['s'] = a.severity
    if a.fy: w.append('fy_label = :fy'); p['fy'] = a.fy
    for r in con.execute(f"SELECT issue_id, severity, topic, fy_label, detail FROM data_quality_log WHERE {' AND '.join(w)} ORDER BY CASE severity WHEN 'action' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, issue_id", p):
        print(f"#{r['issue_id']:<3} [{r['severity']:<7}] {r['topic']}{' / FY' + r['fy_label'] if r['fy_label'] else ''}\n      {r['detail']}")


def cmd_check(a):
    con = connect(a.db, True); problems = 0
    def rep(title, rows):
        nonlocal problems
        print(f'{"OK " if not rows else "!! "} {title}' + ('' if not rows else f'  ({len(rows)})'))
        for r in rows[:15]: print('      ', dict(r)); problems += 1 if rows else 0
    rep('every collection has a delivery', con.execute('SELECT collection_id FROM collections WHERE collection_id NOT IN (SELECT collection_id FROM deliveries)').fetchall())
    rep('delivery dates fall inside their fiscal year', con.execute("""SELECT d.delivery_id, d.delivery_date, fy.label FROM deliveries d JOIN collections c ON c.collection_id = d.collection_id
                                                                      JOIN fiscal_years fy ON fy.fy_id = c.fy_id
                                                                      WHERE d.delivery_date IS NOT NULL AND d.delivery_date NOT BETWEEN fy.start_date AND fy.end_date""").fetchall())
    rep('delivered_qty equals sum of deliveries', con.execute('SELECT c.collection_id FROM collections c WHERE delivered_qty <> (SELECT COALESCE(SUM(quantity),0) FROM deliveries WHERE collection_id=c.collection_id)').fetchall())
    rep('dated deliveries are present after FY2022-23', con.execute("SELECT delivery_id FROM v_deliveries WHERE delivery_date IS NULL AND fiscal_year <> '2022-23'").fetchall())
    var = con.execute('SELECT fiscal_year, organization, site, delivered_qty, itemised_qty, variance FROM v_collection_check WHERE itemised_qty > 0 AND variance <> 0').fetchall()
    print(f'{"OK " if not var else "?? "} device breakdown equals delivered quantity' + ('' if not var else f'  ({len(var)} collections differ - known source issues, see `quality`)'))
    for r in var[:a.limit]: print('      ', dict(r))
    nobd = con.execute('SELECT COUNT(*) FROM collections c WHERE NOT EXISTS (SELECT 1 FROM collection_items WHERE collection_id=c.collection_id)').fetchone()[0]
    print(f'..  {nobd} collections have no device breakdown yet')
    rep('no duplicate deliveries (same org, date, quantity)', con.execute("""SELECT organization, delivery_date, quantity, COUNT(*) AS n FROM v_deliveries WHERE delivery_date IS NOT NULL
                                                                             GROUP BY organization, delivery_date, quantity HAVING COUNT(*) > 1""").fetchall())
    print('\nReconciliation to the printed Grand Summary (non-zero differences only):')
    show_rows(con.execute('SELECT * FROM v_reconciliation WHERE difference <> 0').fetchall())


def cmd_export(a):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    con = connect(a.db, True); wb = openpyxl.Workbook(); wb.remove(wb.active)
    sheets = [('Deliveries', 'SELECT delivery_id, collection_id, fiscal_year, delivery_date, month, fiscal_quarter, category, organization, site, quantity, date_as_recorded, date_note FROM v_deliveries ORDER BY delivery_date IS NOT NULL, delivery_date, delivery_id'),
              ('Device_Items', 'SELECT collection_id, fiscal_year, category, organization, site, device_group, device_type, is_consumable, quantity FROM v_items ORDER BY fiscal_year, organization'),
              ('FY_Summary', 'SELECT * FROM v_fy_summary'), ('FY_by_Category', 'SELECT * FROM v_fy_category'),
              ('Device_by_FY', 'SELECT * FROM v_device_fy ORDER BY device_group, device_type, fiscal_year'), ('Monthly', 'SELECT * FROM v_monthly ORDER BY month'),
              ('Organizations', 'SELECT * FROM v_org_totals ORDER BY devices_delivered DESC'), ('Reconciliation', 'SELECT * FROM v_reconciliation'),
              ('Data_Quality', 'SELECT issue_id, severity, topic, fy_label, detail, source_ref FROM data_quality_log ORDER BY issue_id')]
    for name, sql in sheets:
        ws = wb.create_sheet(name); rows = con.execute(sql).fetchall()
        if not rows: continue
        cols = rows[0].keys(); ws.append(list(cols))
        for r in rows: ws.append(list(r))
        for c in range(1, len(cols) + 1):
            h = ws.cell(1, c); h.font = Font(bold=True, color='FFFFFF'); h.fill = PatternFill('solid', fgColor='1F4E5F'); h.alignment = Alignment(vertical='center')
            ws.column_dimensions[get_column_letter(c)].width = min(60, max(10, max(len(str(ws.cell(i, c).value or '')) for i in range(1, min(ws.max_row, 80) + 1)) + 2))
        ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
    wb.save(a.file); print(f'Wrote {a.file}')


# The entry sheet copies the layout of the 'collection Details FY24-25' sheet in the Grand Summary workbook:
# a title row, a header row (S/No. | Category | Organization | devices ... | TOTAL), one block of rows per
# category with a grey TOTAL row under it, and a green TOTAL DEVICES row at the bottom.
# (label in column B, database category, blank rows in the block, colour of its TOTAL row)
TEMPLATE_SECTIONS = [('STATE DEPARTMENT', 'State Department', 9, '999999'),
                     ('STATE CORPORATION', 'State Corporation', 60, '999999'),
                     ('COUNTIES', 'County Government', 5, '666666'),
                     ('PUBLIC UNIVERSITIES', 'Public University', 5, '666666'),
                     ('TVET', 'TVET', 5, '666666'),
                     ('PRIVATE SECTOR', 'Private Sector', 6, '666666')]
# device column headings in the order the source sheet uses them
TEMPLATE_DEVICE_HEADERS = ['CPU', 'UPS', 'MONITORS', 'LAPTOP', 'WATER TONER', 'PRINTER', 'CATRIDGES', 'ROUTER', 'KEYBOARD', 'MOUSE', 'BLENDER',
                           'COMPAQ DRIVE', 'SCANNER', 'LAPTOP CHARGERS', 'HEADSET', 'TELEPHONE SETS', 'CONTROLLER', 'MICROWAVE', 'PROJECTOR',
                           'PHOTOCOPIER', 'FRIDGE', 'AIR CONDITIONER', 'SHREDDER', 'SWITCH BOARDS', 'FIREWALL', 'POWER STRIP', 'INTERNET DEVICES',
                           'SERVER', 'ASSORTED CABLES', 'SPEAKER', 'EARTH CABLE', 'PRINTER FINISHER', 'PATCH PANEL', 'VCR', 'FAN', 'MONEY COUNTER',
                           'DVD PLAYER', 'FAX MACHINE', 'CALCULATORS', 'BATTERY', 'POWER UNIT', 'SWITCH', 'STAPLERS', 'HUB', 'COOKER', 'DISPENSER',
                           'TONERS', 'PROJECTOR STAND', 'WIFI ACCESS POINT', 'PBX MACHINE', 'CABINET', 'TV', 'TYPEWRITER', 'HEATER', 'MOTHERBOARD',
                           'LAPTOP ADAPTORS', 'DIGITAL CONF SYSTEM', 'DECODER', 'MODEM', 'SERVER RAIL', 'BIOMERTIC HANDPUNCH', 'BLOWER',
                           'LAMP STANDS', 'CAMERA', 'MOUTH PIECES', 'BINDING MACHINE', 'TV DECODER']
TEMPLATE_FIXED = ['S/No.', 'Category', 'Organization', 'Delivery Date']


def device_type_of(con, name):
    k = akey(name)
    r = (con.execute('SELECT device_type_id FROM device_aliases WHERE alias = :k', {'k': k}).fetchone()
         or con.execute('SELECT device_type_id FROM device_types WHERE lower(name) = :k', {'k': k}).fetchone())
    return r[0] if r else None


def template_device_columns(con):
    # the source sheet's own headings (those the database recognises), then any device type they don't cover
    cols, covered = [], set()
    for h in TEMPLATE_DEVICE_HEADERS:
        t = device_type_of(con, h)
        if t is not None: cols.append(h); covered.add(t)
    for tid, name in con.execute("SELECT device_type_id, name FROM device_types WHERE name <> 'Other / Unmapped' ORDER BY name"):
        if tid not in covered: cols.append(name.upper())
    return cols


def section_category(label):
    k = akey(label)
    for lab, cat, _, _ in TEMPLATE_SECTIONS:
        if k in (akey(lab), akey(cat)): return cat
    return None


def cmd_template(a):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.utils import get_column_letter as L
    con = connect(a.db, True); wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'NewDeliveries'
    devs = template_device_columns(con)
    head = TEMPLATE_FIXED + devs + ['TOTAL']
    nf, d0 = len(TEMPLATE_FIXED), len(TEMPLATE_FIXED) + 1          # first device column
    d1, tc = d0 + len(devs) - 1, d0 + len(devs)                     # last device column, TOTAL column
    D0, D1 = L(d0), L(d1)
    thin = Side(style='thin'); box = Border(left=thin, right=thin, top=thin, bottom=thin)
    fill = lambda c: PatternFill('solid', fgColor=c)
    top_c, top_l = Alignment(horizontal='center', vertical='top'), Alignment(horizontal='left', vertical='top')

    def style(r, c, bold=False, colour=None, align=top_c, size=11):
        x = ws.cell(r, c); x.border = box; x.alignment = align; x.font = Font(bold=bold, size=size)
        if colour: x.fill = fill(colour)
        return x

    # row 1: title across the sheet; row 2: column headings
    ws.cell(1, 1, 'DEVICE COLLECTION'); ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=tc)
    for c in range(1, tc + 1): style(1, c)
    for c, h in enumerate(head, 1):
        style(2, c, True, '00FFFF' if c == tc else '3C78D8', top_l if c in (2, 3) else top_c).value = h

    r, subtotals, data_rows = 3, [], []
    for n, (label, _, rows, colour) in enumerate(TEMPLATE_SECTIONS, 1):
        first, last = r, r + rows - 1
        for rr in range(first, last + 1):
            for c in range(1, tc + 1): style(rr, c, bold=c in (2, 3, tc), align=top_l if c in (2, 3) else top_c)
            ws.cell(rr, nf).number_format = 'yyyy-mm-dd'
            ws.cell(rr, tc, f'=SUM({D0}{rr}:{D1}{rr})')
        ws.cell(first, 1, n); ws.cell(first, 2, label)
        if rows > 1:
            ws.merge_cells(start_row=first, start_column=1, end_row=last, end_column=1)
            ws.merge_cells(start_row=first, start_column=2, end_row=last, end_column=2)
        data_rows.append((first, last))
        r = last + 1                                                 # the block's TOTAL row
        for c in range(1, tc + 1): style(r, c, bold=True, colour=None if c == 1 else colour, size=14 if c == tc else 11)
        ws.cell(r, 2, 'TOTAL'); ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=nf)
        for c in range(d0, tc + 1): ws.cell(r, c, f'=SUM({L(c)}{first}:{L(c)}{last})')
        subtotals.append(r); r += 1
    for c in range(1, tc + 1): style(r, c, bold=True, colour='70AD47', size=14 if c in (1, tc) else 11)
    ws.cell(r, 1, 'TOTAL DEVICES'); ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=nf)
    for c in range(d0, tc + 1): ws.cell(r, c, '=' + '+'.join(f'{L(c)}{s}' for s in subtotals))

    ws.column_dimensions['A'].width = 7; ws.column_dimensions['B'].width = 19.71
    ws.column_dimensions['C'].width = 63.14; ws.column_dimensions[L(nf)].width = 13
    for c in range(d0, tc + 1): ws.column_dimensions[L(c)].width = max(9, min(24, len(head[c - 1]) + 3))
    ws.freeze_panes = ws.cell(3, d0).coordinate

    rng = lambda c: ' '.join(f'{c}{f}:{c}{l}' for f, l in data_rows)
    dvd = DataValidation(type='date', operator='greaterThan', formula1='36526', allow_blank=True, error='Enter a date, e.g. 2026-11-26'); ws.add_data_validation(dvd); dvd.sqref = rng(L(nf))
    dvn = DataValidation(type='whole', operator='greaterThanOrEqual', formula1='0', allow_blank=True, error='Enter a whole number of devices'); ws.add_data_validation(dvn)
    dvn.sqref = ' '.join(f'{D0}{f}:{D1}{l}' for f, l in data_rows)

    info = wb.create_sheet('Instructions')
    for line in ['E-WASTE DELIVERIES - ENTRY SHEET', '',
                 '1. Use the NewDeliveries sheet. Write each delivery on an empty row inside the block of its category',
                 '   (STATE DEPARTMENT, STATE CORPORATION, COUNTIES, PUBLIC UNIVERSITIES, TVET, PRIVATE SECTOR). One row per delivery.',
                 '   Need more rows? Insert them inside the block (not on the grey TOTAL row) so the totals and the category stay right.',
                 '2. Organization: type the name - the usual spellings are recognised. New names are created in the block\'s category.',
                 '3. Delivery Date: YYYY-MM-DD (or dd/mm/yyyy). The fiscal year is worked out from the date (July-June).',
                 '4. Type the number of each device under its column. TOTAL adds them up and is the quantity delivered.',
                 '   If you only know the total, type it over the TOTAL formula on that row.',
                 '5. Leave the grey TOTAL rows and the green TOTAL DEVICES row as they are.',
                 '6. Check first (dry run):   python3 ewaste.py import-xlsx <this file>',
                 '   Apply to the database:   python3 ewaste.py import-xlsx <this file> --commit']:
        info.append([line])
    info['A1'].font = Font(bold=True, size=14); info.column_dimensions['A'].width = 130
    wb.save(a.file); print(f'Wrote {a.file}  ({len(devs)} device columns)')


def find_section_header(ws):
    for r in range(1, min(ws.max_row, 10) + 1):
        if akey(ws.cell(r, 1).value or '') == 's/no.' and akey(ws.cell(r, 3).value or '') == 'organization':
            return r
    return None


def read_section_sheet(con, ws, hr):
    """Rows of the category-block entry sheet -> (row, date, org, category, site, qty, items, note, exists) plans + errors."""
    head = [str(c.value).strip() if c.value is not None else '' for c in ws[hr]]
    hk = [akey(h) for h in head]
    if 'delivery date' not in hk: sys.exit("The entry sheet has no 'Delivery Date' column - download a fresh blank sheet.")
    ci, di = hk.index('organization'), hk.index('delivery date')
    ti = hk.index('total') if 'total' in hk else None
    dev_cols, unknown = {}, []
    for i, h in enumerate(head):
        if i <= di or i == ti or not h: continue
        t = device_type_of(con, h)
        if t is None: unknown.append(h)
        else: dev_cols[i] = t
    if unknown: sys.exit(f"Device column(s) not recognised: {', '.join(unknown)}. Teach them with  ewaste.py alias device <heading> <device type>")
    plans, errors, cat = [], [], None
    for n, row in enumerate(ws.iter_rows(min_row=hr + 1, values_only=True), hr + 1):
        row = list(row) + [None] * (len(head) - len(row))
        a_, b_ = akey(row[0] or ''), akey(row[1] or '')
        if a_.startswith('total') or b_.startswith('total'): continue       # TOTAL rows and the TOTAL DEVICES row
        if b_:
            cat = section_category(b_)
            if not cat: errors.append(f"row {n}: unknown category '{row[1]}'"); continue
        org = str(row[ci]).strip() if row[ci] not in (None, '') else ''
        items = {}
        try:
            for i, t in dev_cols.items():
                v = row[i]
                if v not in (None, '', 0): items[t] = items.get(t, 0) + int(v)
        except (TypeError, ValueError): errors.append(f'row {n}: device counts must be whole numbers'); continue
        tot = row[ti] if ti is not None and isinstance(row[ti], (int, float)) else 0
        if not org and not items and not tot and row[di] in (None, ''): continue   # empty row
        try:
            if not org: raise ValueError('device counts or a date but no organization')
            d = row[di]
            if d in (None, ''): raise ValueError(f"'{org}' has no Delivery Date")
            d = d.date().isoformat() if hasattr(d, 'date') else parse_date(str(d))
            qty = int(tot) if tot else sum(items.values())
            if qty <= 0: raise ValueError(f"'{org}' has no device counts or TOTAL")
            if not cat: raise ValueError('row is above the first category block')
            exists = con.execute('SELECT 1 FROM organization_aliases WHERE alias = :k UNION SELECT 1 FROM organizations WHERE lower(name) = :k', {'k': akey(org)}).fetchone()
            plans.append((n, d, org, cat, None, qty, items, None, bool(exists)))
        except (ValueError, SystemExit) as e: errors.append(f'row {n}: {e}')
    return plans, errors


def cmd_import(a):
    import openpyxl
    con = connect(a.db); wb = openpyxl.load_workbook(a.file, data_only=True)
    ws = wb['NewDeliveries'] if 'NewDeliveries' in wb.sheetnames else wb.worksheets[0]
    hr = find_section_header(ws)
    if hr:
        plans, errors = read_section_sheet(con, ws, hr)
        import_plans(con, a, plans, errors); return
    head = [str(c.value).strip() if c.value is not None else '' for c in ws[1]]
    need = {'delivery_date', 'organization', 'quantity'}
    if not need <= set(head): sys.exit(f'Missing columns: {need - set(head)}')
    dev_cols = {i: h for i, h in enumerate(head) if h and h not in ('delivery_date', 'organization', 'category', 'site', 'quantity', 'notes')}
    plans, errors = [], []
    for n, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
        g = lambda k: row[head.index(k)] if k in head else None
        if all(v in (None, '') for v in row): continue
        if str(g('notes') or '').upper().startswith('EXAMPLE'): continue
        try:
            d = g('delivery_date'); d = d.date().isoformat() if hasattr(d, 'date') else parse_date(str(d))
            qty = int(g('quantity')); org = str(g('organization')).strip(); cat = (str(g('category')).strip() if g('category') else None)
            items = {}
            for i, h in dev_cols.items():
                v = row[i]
                if v not in (None, '', 0):
                    did = resolve_device(con, h); items[did] = items.get(did, 0) + int(v)
            exists = con.execute('SELECT 1 FROM organization_aliases WHERE alias = :k UNION SELECT 1 FROM organizations WHERE lower(name) = :k', {'k': akey(org)}).fetchone()
            if not exists and not cat: raise SystemExit(f"row {n}: new organisation '{org}' needs a category")
            plans.append((n, d, org, cat, g('site'), qty, items, g('notes'), bool(exists)))
        except SystemExit as e: errors.append(f'row {n}: {e}')
        except Exception as e: errors.append(f'row {n}: {e}')
    import_plans(con, a, plans, errors)


def import_plans(con, a, plans, errors):
    for n, d, org, cat, site, qty, items, note, exists in plans:
        s = sum(items.values()); flag = '' if not items or s == qty else f'  [!] items add to {s}, quantity {qty}'
        print(f"row {n}: {d} (FY{fy_of(d)})  {org}{'' if exists else '  (NEW organisation, ' + str(cat) + ')'}  qty {qty}  {len(items)} device types{flag}")
    for e in errors: print('ERROR', e)
    if errors: sys.exit(f'{len(errors)} problem(s) - nothing was written.')
    if not a.commit: print(f'\nDry run OK: {len(plans)} deliveries ready. Re-run with --commit to write them.'); return
    for n, d, org, cat, site, qty, items, note, exists in plans:
        oid, alias_site, _ = resolve_org(con, org, cat if not exists else None)
        cname = cat or usual_category(con, oid)
        new_collection(con, fy_of(d), oid, resolve_category(con, cname), (site or alias_site), d, qty, items, d, note, f'import:{os.path.basename(a.file)}!{n}')
    con.commit(); print(f'\nImported {len(plans)} deliveries.')


def main():
    p = argparse.ArgumentParser(description='E-waste collection database tool', formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument('--db', default=None, metavar='FILE', help='use this SQLite file instead of the configured database (default: Supabase, or ewaste.db with USE_SQLITE=1)')
    sub = p.add_subparsers(dest='cmd', required=True)
    def S(name, fn, help, csv_=True, limit=True):
        s = sub.add_parser(name, help=help); s.set_defaults(fn=fn)
        if csv_: s.add_argument('--csv', action='store_true', help='print as CSV')
        if limit: s.add_argument('--limit', type=int, default=60, help='max rows to print (0 = all)')
        return s
    s = S('summary', cmd_summary, 'totals per fiscal year / category / month'); s.add_argument('--by', choices=['year', 'category', 'month'], default='year')
    s = S('deliveries', cmd_deliveries, 'list deliveries'); [s.add_argument(f'--{x}') for x in ('fy', 'org', 'category', 'since', 'until')]
    s = S('orgs', cmd_orgs, 'organisations with totals'); s.add_argument('--search')
    s = S('devices', cmd_devices, 'device-type totals'); s.add_argument('--fy'); s.add_argument('--group'); s.add_argument('--by', choices=['type', 'group'], default='type')
    s.add_argument('--no-consumables', action='store_true', help='exclude toners, batteries, media, cables'); s.add_argument('--pivot', action='store_true', help='one column per fiscal year')
    s = S('show', cmd_show, 'show one collection', False, False); s.add_argument('collection_id', type=int)
    s = S('add', cmd_add, 'add a delivery (creates a collection unless --collection is given)', False, False)
    s.add_argument('--date', required=True); s.add_argument('--org', required=True); s.add_argument('--qty', required=True, type=int)
    s.add_argument('--category'); s.add_argument('--site'); s.add_argument('--item', action='append', help='"Device type=count" (repeatable)'); s.add_argument('--note')
    s.add_argument('--new-org', action='store_true', help='create the organisation if unknown (needs --category)'); s.add_argument('--collection', type=int, help='attach as another delivery of this collection')
    s = S('update-delivery', cmd_update_delivery, 'change a delivery date / quantity', False, False); s.add_argument('delivery_id', type=int); s.add_argument('--qty', type=int); s.add_argument('--date'); s.add_argument('--note')
    s = S('update-collection', cmd_update_collection, 'change organisation / category / site of a collection', False, False); s.add_argument('collection_id', type=int)
    s.add_argument('--org'); s.add_argument('--category'); s.add_argument('--site'); s.add_argument('--note')
    s = S('set-item', cmd_set_item, 'set device-type counts on a collection (0 removes)', False, False); s.add_argument('collection_id', type=int); s.add_argument('--item', action='append', required=True)
    s = S('delete', cmd_delete, 'delete a delivery or a whole collection', False, False); s.add_argument('kind', choices=['delivery', 'collection']); s.add_argument('id', type=int); s.add_argument('--yes', action='store_true')
    s = S('add-device-type', cmd_add_device_type, 'add a new standard device type', False, False); s.add_argument('name'); s.add_argument('group'); s.add_argument('--consumable', action='store_true')
    s = S('alias', cmd_alias, 'teach the database a new spelling', False, False); s.add_argument('kind', choices=['device', 'org']); s.add_argument('alias'); s.add_argument('target'); s.add_argument('--site')
    s = S('query', cmd_query, 'run a read-only SQL SELECT'); s.add_argument('sql')
    s = S('quality', cmd_quality, 'show the data-quality log', False, False); s.add_argument('--severity', choices=['action', 'warning', 'info']); s.add_argument('--fy')
    s = S('check', cmd_check, 'run integrity checks', False, True)
    s = S('export-xlsx', cmd_export, 'export key tables/views to Excel', False, False); s.add_argument('file')
    s = S('template', cmd_template, 'create a blank Excel entry sheet for new deliveries', False, False); s.add_argument('file', nargs='?', default='new_deliveries_template.xlsx')
    s = S('import-xlsx', cmd_import, 'load deliveries from the entry sheet', False, False); s.add_argument('file'); s.add_argument('--commit', action='store_true')
    a = p.parse_args()
    if getattr(a, 'limit', None) == 0: a.limit = None
    try:
        a.fn(a)
    finally:
        db.close_open()


if __name__ == '__main__':
    main()
