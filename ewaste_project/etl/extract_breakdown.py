"""Extract device-type breakdown rows from the wide 'device summary / details' sheets."""
import re, openpyxl, json
from openpyxl.utils import get_column_letter as L
from extract_deliveries import SRC, cat_from_label, clean_org

# sheet: fy, header_row, org_col, first_dev_col, last_dev_col, total_col, cat_col
BREAKDOWN_SHEETS = {
    'device summary 22-23':           dict(fy='2022-23', hr=4, org=3, d0=4, d1=68, tot=69, cat=2),
    'device summary 23-24':           dict(fy='2023-24', hr=2, org=2, d0=4, d1=74, tot=3,  cat=1),
    'collection Details FY24-25':     dict(fy='2024-25', hr=2, org=3, d0=4, d1=74, tot=75, cat=2),
    'DEVICE COLLECTION DETAILS FY 25':dict(fy='2025-26', hr=1, org=3, d0=4, d1=152, tot=153, cat=2),
    'DEVICE COLLECTION DETAILS FY 26':dict(fy='2026-27', hr=1, org=3, d0=4, d1=158, tot=159, cat=2),
}

# data rows whose organization name cell was left blank in the source (identified by quantity during matching)
BLANK_ORG_DATA_ROWS = {('device summary 23-24', 7)}

def norm_header(h):
    return re.sub(r'\s+', ' ', str(h)).strip()

def extract_all():
    wb = openpyxl.load_workbook(SRC, data_only=True)
    rows, issues = [], []
    for name, cfg in BREAKDOWN_SHEETS.items():
        ws = wb[name]
        hdr = {c: norm_header(ws.cell(cfg['hr'], c).value) for c in range(cfg['d0'], cfg['d1'] + 1) if ws.cell(cfg['hr'], c).value not in (None, '')}
        # numeric cells under a column with no header (other than the total column) -> data quality issue
        for r in range(cfg['hr'] + 1, ws.max_row + 1):
            for c in range(cfg['d0'], cfg['d1'] + 1):
                v = ws.cell(r, c).value
                if c not in hdr and isinstance(v, (int, float)) and v != 0:
                    issues.append(dict(sheet=name, row=r, col=L(c), issue='numeric value under an unlabeled column', value=v))
        cat = None
        for r in range(cfg['hr'] + 1, ws.max_row + 1):
            org = ws.cell(r, cfg['org']).value
            lab = ws.cell(r, cfg['cat']).value
            if isinstance(lab, str) and cat_from_label(lab): cat = cat_from_label(lab)
            if org in (None, '') and (name, r) not in BLANK_ORG_DATA_ROWS: continue   # blank-name rows are subtotals, except the known cases
            o = str(org).strip() if org not in (None, '') else '(unnamed row)'
            if o.upper().startswith('TOTAL') or o.upper() == 'GRAND TOTAL': continue
            total = ws.cell(r, cfg['tot']).value
            total = int(total) if isinstance(total, (int, float)) else None
            items = []
            for c, h in hdr.items():
                v = ws.cell(r, c).value
                if isinstance(v, (int, float)) and v != 0:
                    items.append((h, int(v)) if float(v).is_integer() else (h, v))
            dsum = sum(v for _, v in items)
            if not items and not total: continue          # empty template rows (e.g. full list of state departments)
            rows.append(dict(fy=cfg['fy'], sheet=name, row=r, org_raw=clean_org(o), label_cat=cat, total_reported=total, items=items, device_sum=dsum))
        # FY26-27 sheet: header-less FC total column is fine (cfg tot=159)
    return rows, issues

if __name__ == '__main__':
    import collections
    rows, issues = extract_all()
    print(len(rows), 'breakdown rows;', len(issues), 'issues')
    for i in issues: print(i)
    by = collections.defaultdict(lambda: [0, 0, 0])
    for r in rows:
        b = by[r['fy']]; b[0] += 1; b[1] += (r['total_reported'] or 0); b[2] += r['device_sum']
    for k, v in sorted(by.items()): print(k, 'rows', v[0], 'sum TOTAL col', v[1], 'sum device cells', v[2])
    mism = [r for r in rows if r['total_reported'] != r['device_sum']]
    print(len(mism), 'rows where device cells != TOTAL column')
    for r in mism: print(r['fy'], r['org_raw'][:40], r['total_reported'], r['device_sum'])
    hs = collections.Counter(h for r in rows for h, _ in r['items'])
    print(len(hs), 'distinct raw device headers with data')
    json.dump(rows, open('breakdown.json', 'w'), indent=1)
