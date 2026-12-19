"""Build ewaste.db from the Grand Summary workbook.  Run:  python3 build_db.py [out.db]"""
import sys, os, re, json, sqlite3, collections, datetime as dt
import openpyxl

import extract_deliveries as XD
import extract_breakdown as XB
import device_map as DM
import org_rules as OR
import match as M

OUT = sys.argv[1] if len(sys.argv) > 1 else 'out/ewaste.db'
HERE = os.path.dirname(os.path.abspath(__file__))

CONSUMABLE_TYPES = {'Toner / Cartridge', 'Battery / Dry Cell', 'UPS Battery', 'Laptop Battery', 'Optical / Magnetic Media',
                    'Banners / Ticket Rolls / Media', 'Cables & Power Strips'}
GROUP_ORDER = ['Computers', 'Computer Accessories', 'Displays & TVs', 'Printing & Imaging', 'Power', 'Networking', 'Servers & Storage',
               'Telecom', 'Audio-Visual', 'Office Equipment', 'Appliances', 'Cables & Accessories', 'Other']
FY_LIST = ['2022-23', '2023-24', '2024-25', '2025-26', '2026-27']


def akey(s):
    return re.sub(r'\s+', ' ', str(s).lower()).strip()


def parse_grand_summary(wb):
    ws = wb['Summary of Devices Collected ']
    fycols = {}
    for c in range(8, 18):
        v = ws.cell(4, c).value
        if isinstance(v, str) and 'FY' in v.upper():
            y = re.search(r'(20\d\d)\s*-\s*(20\d\d)', v)
            fycols[c] = f'{y.group(1)}-{y.group(2)[2:]}'
    rows = []
    for r in range(6, 12):
        cat = XD.cat_from_label(ws.cell(r, 7).value)
        for c, fy in fycols.items():
            q, n = ws.cell(r, c).value, ws.cell(r, c + 1).value
            rows.append((fy, cat, int(q) if isinstance(q, (int, float)) else None, int(n) if isinstance(n, (int, float)) else None))
    extras = {'grand_total_devices': ws.cell(17, 8).value, 'grand_total_orgs': ws.cell(18, 8).value,
              'stray_P13': ws.cell(13, 16).value, 'stray_P14': ws.cell(14, 16).value}
    return rows, extras


def main():
    os.makedirs(os.path.dirname(OUT) or '.', exist_ok=True)
    if os.path.exists(OUT): os.remove(OUT)
    wb = openpyxl.load_workbook(XD.SRC, data_only=True)

    dels = XD.extract_all(); bds, bd_issues = XB.extract_all()
    for i, d in enumerate(dels): d['idx'] = i
    gs_rows, gs_extra = parse_grand_summary(wb)

    con = sqlite3.connect(OUT); cur = con.cursor()
    schema = next(p for p in (os.path.join(HERE, 'schema.sql'), os.path.join(os.path.dirname(HERE), 'schema.sql')) if os.path.exists(p))
    cur.executescript(open(schema, encoding='utf-8').read())
    log = []   # (severity, topic, fy, detail, source_ref)

    # ---- reference data
    last_cur = max(dt.date.fromisoformat(d['date']) for d in dels if d['fy'] == FY_LIST[-1] and d['date'])
    for i, fy in enumerate(FY_LIST, 1):
        lo, hi = XD.fy_bounds(fy)
        cur.execute('INSERT INTO fiscal_years VALUES (?,?,?,?,?,?)', (i, fy, lo.isoformat(), hi.isoformat(), 0 if fy == FY_LIST[-1] else 1,
                    f'In progress: deliveries recorded up to {last_cur.day} {last_cur:%b %Y}' if fy == FY_LIST[-1] else ('No delivery dates were recorded for this year' if fy == '2022-23' else None)))
    fy_id = {fy: i for i, fy in enumerate(FY_LIST, 1)}
    for i, c in enumerate(XD.CATS, 1): cur.execute('INSERT INTO org_categories VALUES (?,?,?)', (i, c, i))
    cat_id = {c: i for i, c in enumerate(XD.CATS, 1)}

    for i, g in enumerate(GROUP_ORDER, 1): cur.execute('INSERT INTO device_groups VALUES (?,?,?)', (i, g, i))
    grp_id = {g: i for i, g in enumerate(GROUP_ORDER, 1)}
    types = {}
    for _, canon, grp in DM.RULES:
        if canon not in types: types[canon] = grp
    types['Other / Unmapped'] = 'Other'
    type_id = {}
    for i, (name, grp) in enumerate(sorted(types.items(), key=lambda x: (GROUP_ORDER.index(x[1]), x[0])), 1):
        cur.execute('INSERT INTO device_types VALUES (?,?,?,?)', (i, name, grp_id[grp], 1 if name in CONSUMABLE_TYPES else 0)); type_id[name] = i
    raw_headers = collections.Counter()
    for b in bds:
        for h, _ in b['items']: raw_headers[akey(h)] += 1
    for h in sorted(raw_headers):
        canon, _ = DM.map_header(h)
        cur.execute('INSERT INTO device_aliases VALUES (?,?)', (h, type_id[canon]))

    # ---- organizations
    for d in dels: d['canon'], d['site'] = OR.canon_org(d['org_raw'])
    for b in bds: b['canon'], b['site'] = OR.canon_org(b['org_raw'])
    miss = {d['org_raw'] for d in dels if d['canon'] is None}
    assert not miss, miss
    org_cats = collections.defaultdict(collections.Counter)
    for d in dels: org_cats[d['canon']][d['category']] += 1
    org_id = {}
    for i, name in enumerate(sorted(org_cats), 1):
        dc = org_cats[name].most_common(1)[0][0]
        cur.execute('INSERT INTO organizations VALUES (?,?,?,?)', (i, name, cat_id[dc], 'formerly National AIDS Control Council (renamed)' if 'NSDCC' in name else None)); org_id[name] = i
    seen_alias = {}
    for r in dels + [b for b in bds if b['canon']]:
        k = akey(r['org_raw'])
        if k not in seen_alias:
            seen_alias[k] = 1
            cur.execute('INSERT INTO organization_aliases VALUES (?,?,?)', (k, org_id[r['canon']], r['site']))

    # ---- match & load collections / deliveries / items
    n_coll = 0
    variance_rows = []
    for fy in FY_LIST:
        res, ub, ud = M.match_fy(fy, [d for d in dels if d['fy'] == fy], [b for b in bds if b['fy'] == fy])
        assert not ub and not ud, (fy, ub, ud)
        groups = [(b, ds, mode) for b, ds, mode in res]
        groups.sort(key=lambda g: min(d['idx'] for d in g[1]))
        for b, ds, mode in groups:
            ds = sorted(ds, key=lambda d: d['idx'])
            first = ds[0]
            cats = {d['category'] for d in ds}
            assert len(cats) == 1, (fy, [d['org_raw'] for d in ds], cats)
            site = next((d['site'] for d in ds if d['site']), None)
            note = None
            if mode.startswith('manual'): note = 'Breakdown linked manually - ' + mode[8:]
            cur.execute('INSERT INTO collections(fy_id,org_id,category_id,site,breakdown_total_src,notes,source_ref) VALUES (?,?,?,?,?,?,?)',
                        (fy_id[fy], org_id[first['canon']], cat_id[first['category']], site, b['total_reported'], note,
                         f"{b['sheet']}!{b['row']}"))
            cid = cur.lastrowid; n_coll += 1
            for d in ds:
                cur.execute('INSERT INTO deliveries(collection_id,delivery_date,date_as_recorded,date_note,quantity,source_ref) VALUES (?,?,?,?,?,?)',
                            (cid, d['date'], d['date_raw'], d['date_note'], d['qty'], f"{d['sheet']}!{d['row']}"))
            agg = collections.defaultdict(lambda: [0, []])
            for h, q in b['items']:
                canon, _ = DM.map_header(h)
                agg[canon][0] += q; agg[canon][1].append(h)
            for canon, (q, hs) in agg.items():
                cur.execute('INSERT INTO collection_items VALUES (?,?,?,?)', (cid, type_id[canon], q, ' + '.join(sorted(set(hs)))))
            dq = sum(d['qty'] for d in ds); iq = b['device_sum']
            if dq != iq or (b['total_reported'] is not None and b['total_reported'] != iq):
                variance_rows.append((fy, first['canon'], site, dq, iq, b['total_reported'], b['sheet'], b['row'], mode))
    con.commit()

    # ---- grand summary as printed
    for fy, cat, q, n in gs_rows:
        cur.execute('INSERT INTO reported_summary VALUES (?,?,?,?)', (fy_id[fy], cat_id[cat], q, n))

    # =================== data-quality log ===================
    L = lambda sev, topic, fy, detail, ref=None: log.append((sev, topic, fy, detail, ref))
    L('info', 'Source layout', None, "Loaded 12 of the 16 sheets: the 6 'delivery' sheets (organisation / quantity / date), 5 device-breakdown sheets, and the Summary sheet, "
      "which is kept as printed (table reported_summary) for reconciliation.")
    L('info', 'Source layout', None, "Not loaded as separate data: 'FY22-23' and 'FY23-24' (older vertical layouts of data already on the wide sheets; the FY22-23 one reads 'Total 3,119' for state departments vs 3,117 elsewhere), "
      "and 'device summary 24-25' / 'Device Summary FY24-25 Q3-Q4' (earlier halves of the year; the combined 'collection Details FY24-25' sheet was used because its total, 14,096, equals the Summary sheet).")
    # swaps / fixes
    for d in dels:
        if d['date_note'] and 'swapped' in d['date_note']:
            pass
    n_sw = sum(1 for d in dels if d['date_note'] and 'swapped' in d['date_note'])
    L('warning', 'Dates', '2024-25', f"{n_sw} delivery dates on sheet 'Device Collection FY24-25' were stored by Excel with day and month reversed (typed dd/mm, read as mm/dd; e.g. 2024-02-08 for 2 Aug 2024). "
      "They were swapped back; all 12 then fall between 10 Jul and 10 Sep 2024, consistent with the rows around them. The value as stored by Excel is kept in deliveries.date_as_recorded.", 'Device Collection FY24-25')
    for d in dels:
        if d['date_note'] and 'year corrected' in d['date_note']:
            L('warning', 'Dates', d['fy'], f"{d['org_raw']}: '{d['date_raw']}' lies outside FY{d['fy']}; treated as {d['date']} (typo in year).", f"{d['sheet']}!{d['row']}")
    n_multi = sum(1 for d in dels if d['date_note'] and 'multiple' in d['date_note'])
    L('info', 'Dates', None, f"{n_multi} deliveries list several dates in one cell (e.g. '1st,9th and 10th Aug 2023'). The first date is used as delivery_date; the full text is kept in date_as_recorded.")
    L('action', 'Dates', '2022-23', "No delivery dates exist for FY2022-23 (38 collection records), so monthly/quarterly trends start in FY2023-24. Add dates if the originals are available.")
    # linking
    for fy, org, site, dq, iq, tot, sheet, row, mode in variance_rows:
        sev = 'warning'
        if dq == iq and tot is not None and tot != iq:
            msg = f"{org}{' - ' + site if site else ''}: the device columns add up to {iq} but the sheet's own TOTAL column says {tot} (delivery list: {dq})."
        else:
            msg = f"{org}{' - ' + site if site else ''}: delivered {dq} per the delivery list but the device-type breakdown itemises {iq}" + (f" (breakdown sheet's TOTAL column: {tot})" if tot is not None and tot != iq else '') + f" - difference {iq - dq:+d}."
        L(sev, 'Breakdown vs delivery', fy, msg, f'{sheet}!{row}')
    for fy in FY_LIST:
        pass
    for b in bds:
        pass
    L('warning', 'Breakdown vs delivery', '2025-26', "Names look swapped between sheets: the breakdown sheet has KUCCPS=49 / KEBS=141 while the delivery list has KEBS=49 / KUCCPS=141. Linked on quantity; please confirm which organisation is right.", 'DEVICE COLLECTION DETAILS FY 25!41,43')
    L('warning', 'Breakdown vs delivery', '2023-24', "In 'device summary 23-24' the 2,021-unit row has no organisation name and the 289-unit row is labelled 'Ministry Of Energy'. By quantity they are Energy (2,021) and Interior & National Administration (289) as in the delivery list.", 'device summary 23-24!7-8')
    L('info', 'Breakdown vs delivery', '2024-25', "Many organisations delivered in several batches; the breakdown sheet itemises them as one row. These are stored as one collection with several dated deliveries.")
    # stray cells
    for i in bd_issues:
        L('info', 'Stray cell', '2026-27', f"Value {i['value']} sits under an unlabeled column ({i['col']}) in the totals area of '{i['sheet']}'; ignored.", f"{i['sheet']}!{i['row']}")
    p12 = sum((r[2] or 0) for r in gs_rows if r[0] == '2026-27')
    if gs_extra['stray_P14'] and (gs_extra['stray_P13'] or int(gs_extra['stray_P14']) != p12):   # P14 = P12 is just the total repeated
        p13, p14 = gs_extra['stray_P13'], int(gs_extra['stray_P14'])
        msg = f"Loose numbers sit under the FY2026-27 total ({p12:,}, cell P12) on the Summary sheet: "
        if isinstance(p13, (int, float)) and p12 + int(p13) == p14:
            msg += (f"P13 = {int(p13):,} and P14 = {p14:,}, i.e. P14 = P12 + P13. The {int(p13):,} has no organisation or date, so it may be devices "
                    "expected or received but not yet entered on the detail sheets. Neither number is used.")
        else:
            msg += f"P14 = {p14:,}. Not used."
        msg += " (In the workbook loaded on 26 Nov 2026, P14 read 5,260 against a column total of 5,008.)"
        L('warning', 'Grand Summary', '2026-27', msg, 'Summary of Devices Collected !P13:P14')
    # verify partial sheets == combined sheet (FY24-25)
    wb2 = openpyxl.load_workbook(XD.SRC, data_only=True)
    comb = {(akey(b['org_raw']), b['total_reported']): dict(b['items']) for b in bds if b['fy'] == '2024-25'}
    partial_cfg = {'device summary 24-25': dict(fy='2024-25', hr=2, org=3, d0=4, d1=48, tot=49, cat=2),
                   'Device Summary FY24-25 Q3-Q4': dict(fy='2024-25', hr=1, org=3, d0=4, d1=71, tot=72, cat=2)}
    saved = dict(XB.BREAKDOWN_SHEETS)
    XB.BREAKDOWN_SHEETS.clear(); XB.BREAKDOWN_SHEETS.update(partial_cfg)
    prow, _ = XB.extract_all()
    XB.BREAKDOWN_SHEETS.clear(); XB.BREAKDOWN_SHEETS.update(saved)
    def items_by_canon(items):
        a = collections.Counter()
        for h, q in items: a[DM.map_header(h)[0]] += q
        return a
    comb_c = collections.defaultdict(list)
    for b in bds:
        if b['fy'] == '2024-25': comb_c[(OR.canon_org(b['org_raw'])[0], OR.canon_org(b['org_raw'])[1], b['total_reported'])].append(items_by_canon(b['items']))
    same = diff = 0
    for p in prow:
        k = (OR.canon_org(p['org_raw'])[0], OR.canon_org(p['org_raw'])[1], p['total_reported'])
        ic = items_by_canon(p['items'])
        if k in comb_c and any(ic == x for x in comb_c[k]): same += 1
        else: diff += 1
    L('info', 'Source layout', '2024-25', f"Cross-check: of {len(prow)} rows on the two partial FY24-25 device sheets, {same} have exactly the same device counts as 'collection Details FY24-25'; the other {diff} differ in how devices are itemised or by a few units (e.g. KALRO 154 vs 153, KNSL 50 vs 48), or are split differently (KenTrade, KEPHIS). Only the combined sheet was loaded.")
    con.commit()

    # reconciliation vs Grand Summary
    for fy, cat, gq, gn in [(r[0], r[1], r[2], r[3]) for r in gs_rows]:
        dbq = cur.execute('SELECT COALESCE(SUM(delivered_qty),0), COUNT(DISTINCT org_id) FROM collections WHERE fy_id=? AND category_id=?', (fy_id[fy], cat_id[cat])).fetchone()
        if (gq or 0) != dbq[0]:
            L('warning', 'Grand Summary', fy, f"{cat}: Summary sheet says {gq if gq is not None else 'blank'} units, delivery list adds up to {dbq[0]} ({dbq[0] - (gq or 0):+d}).", 'Summary of Devices Collected ')
    for fy in FY_LIST:
        gt = sum((r[2] or 0) for r in gs_rows if r[0] == fy)
        dbt = cur.execute('SELECT COALESCE(SUM(delivered_qty),0) FROM collections WHERE fy_id=?', (fy_id[fy],)).fetchone()[0]
        bt = cur.execute('SELECT COALESCE(SUM(quantity),0) FROM collection_items ci JOIN collections c USING(collection_id) WHERE c.fy_id=?', (fy_id[fy],)).fetchone()[0]
        L('info', 'Reconciliation', fy, f"Total units - Grand Summary {gt:,} | delivery list (database) {dbt:,} | itemised by device type {bt:,}.")
    # org classification inconsistent across years
    oc = cur.execute("""SELECT o.name, GROUP_CONCAT(DISTINCT cat.name) FROM collections c JOIN organizations o USING(org_id) JOIN org_categories cat ON cat.category_id=c.category_id
                         GROUP BY o.org_id HAVING COUNT(DISTINCT c.category_id) > 1""").fetchall()
    for name, cats in oc:
        L('info', 'Classification', None, f"{name} is classified under more than one organisation type across years ({cats}). Category is stored as recorded per year.")
    L('info', 'Classification', None, "'The Judiciary' and its courts are listed under State Corporations in the source and kept that way.")
    L('warning', 'Grand Summary', None, "'No. Of Inst.' on the Summary sheet follows no single rule across years (e.g. FY2022-23 equals the number of delivery rows and FY2023-24 mostly does; FY2026-27 state corporations equal the number of collections; FY2024-25 matches neither rows nor distinct organisations). The database reports distinct organisations and deliveries separately.", 'Summary of Devices Collected ')
    L('info', 'Naming', None, "Spelling variants (e.g. 'KENGEN OLKARIA', 'KenGen Olkaria') are merged into one organisation; branches/sites are kept in collections.site. National AIDS Control Council and National Syndemic Diseases Control Council are treated as one organisation (renamed). 'Tana River Works Develpoment Agency' is treated as Tana Water Works Development Agency.")
    L('info', 'Devices', '2026-27', "Kenya Wildlife Service's 16 Dec 2026 delivery brought 22 device headers not seen before. Five new types were added: "
      "Mobile Phone and Two-Way Radio (Telecom), Solar Panel / Controller (Power), POS / Card Terminal (PDQ machines, card readers, validators; Office Equipment), "
      "and Assorted Printers / Scanners / Copiers (one mixed count of 154 that cannot be split, so it is not added to Printer). Judgement calls: 'ROUTERS/SWITCHES' (87) "
      "is one count and goes to Network Switch / Hub, as 'SERVERS/SWITCHES' did; radio-call and PDQ chargers, radio power supplies, DC-AC inverters and power meters go to "
      "Power Supply / Regulator; receipt printers and the electronic cash register go to ETR / Thermal Printer; satellite terminals go to Firewall / Other Network Device; "
      "electric fence energisers go to Biometric / Security / Sensor. 'WINKINK RADIOS' (27) is unclear and was read as two-way radios: please confirm.",
      'DEVICE COLLECTION DETAILS FY 26!34')
    L('info', 'Devices', '2026-27', "The 19 Dec 2026 workbook added two device headers: 'IMAC' (2 units, KEMRI) goes to Desktop / CPU because an iMac is an all-in-one desktop, "
      "and 'EXTERNAL HARD DISK' (1 unit, KEMRI) goes to Hard Disk / Storage.", 'DEVICE COLLECTION DETAILS FY 26!35')
    L('info', 'Devices', None, f"{len(raw_headers)} different column headers were mapped to {len(types) - 1} standard device types in 13 groups (see device_aliases). Toners/cartridges, batteries, media and cables are flagged is_consumable because bulk items distort unit counts. Telephone sets and IP phones are one type ('Telephone / IP Phone'): the FY2023-24 sheet only has an 'IP PHONE' column, so splitting them would fake a trend break (e.g. the 2,021-unit State Department for Energy delivery in 2023-24 includes 1,911 toner/cartridge units).")

    cur.executemany('INSERT INTO data_quality_log(severity,topic,fy_label,detail,source_ref) VALUES (?,?,?,?,?)', log)
    cur.execute('DELETE FROM audit_log')
    cur.execute("INSERT INTO audit_log(table_name,row_id,action,new_values) VALUES ('(initial load)',NULL,'INSERT',?)",
                (f'Loaded from workbook on {dt.date.today().isoformat()}: {n_coll} collections, {cur.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]} deliveries',))
    con.commit()
    print('collections', n_coll, 'deliveries', cur.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 'items', cur.execute('SELECT COUNT(*) FROM collection_items').fetchone()[0],
          'orgs', cur.execute('SELECT COUNT(*) FROM organizations').fetchone()[0], 'dq log', len(log))
    con.close()


if __name__ == '__main__':
    main()
