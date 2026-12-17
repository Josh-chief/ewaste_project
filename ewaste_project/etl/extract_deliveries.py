"""Extract delivery-level records (org, quantity, date) from the six 'SUMMARY OF ICT EQUIPMENTS DELIVERED' sheets."""
import os, re, datetime as dt, openpyxl

# The source workbook: set EWASTE_SRC, or keep the latest copy next to app.py under this name.
SRC = os.environ.get('EWASTE_SRC') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                   'Grand Summary of Devices Collected (3).xlsx')

CATS = ['State Department', 'State Corporation', 'Public University', 'TVET', 'County Government', 'Private Sector']

def cat_from_label(label):
    s = re.sub(r'[^a-z ]', '', str(label).lower()).strip()
    if not s: return None
    if s.startswith('state department'): return 'State Department'
    if s.startswith('state corp'): return 'State Corporation'
    if 'universit' in s or s.startswith('unversity'): return 'Public University'
    if s.startswith('tvet'): return 'TVET'
    if s.startswith('count'): return 'County Government'
    if s.startswith('private'): return 'Private Sector'
    return None

# sheet -> (fiscal year, swap_day_month_for_datetime_cells)
DELIVERY_SHEETS = {
    'Device Collection FY 22-23':        ('2022-23', False),
    'Devices Collection FY23-24':        ('2023-24', False),
    'Device Collection FY24-25':         ('2024-25', True),   # Q1-Q2: dd/mm typed, Excel read as mm/dd
    'Device Colletion FY 24-25 Q3-Q4':   ('2024-25', False),
    'DEVICE COLLECTION SUMMARY FY25-':   ('2025-26', False),
    'COLLECTION SUMMARY FY 26-27':       ('2026-27', False),
}

MONTHS = {m: i for i, m in enumerate(['jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'], 1)}

def fy_bounds(fy):
    y = int(fy[:4]); return dt.date(y, 7, 1), dt.date(y + 1, 6, 30)

def infer_year(fy, month):
    y = int(fy[:4]); return y if month >= 7 else y + 1

def parse_text_date(s, fy):
    """Return (first_date, all_dates[list of date], explicit_year_found)"""
    t = re.sub(r'\s+', ' ', str(s).strip()).lower()
    t = re.sub(r'(\d)(st|nd|rd|th)', r'\1 ', t)           # 7thJune -> 7 June
    t = t.replace('&', ' and ').replace(',', ' ')
    # numeric dd/mm/yyyy
    m = re.fullmatch(r'(\d{1,2})/(\d{1,2})/(\d{4})', t)
    if m:
        d, mo, y = map(int, m.groups()); return dt.date(y, mo, d), [dt.date(y, mo, d)], True
    ym = re.search(r'(20\d\d)', t)
    year = int(ym.group(1)) if ym else None
    t2 = re.sub(r'20\d\d', ' ', t)
    t2 = re.sub(r'(\d)([a-z])', r'\1 \2', t2)
    toks = re.findall(r'\d{1,2}|[a-z]+', t2)
    # walk tokens collecting (day, month); day numbers pick up the next month name
    pending_days, dates = [], []
    for tk in toks:
        if tk.isdigit(): pending_days.append(int(tk))
        else:
            mo = MONTHS.get(tk[:3]) if tk[:3] in MONTHS else None
            if mo:
                for d in pending_days:
                    y = year or infer_year(fy, mo)
                    try: dates.append(dt.date(y, mo, d))
                    except ValueError: pass
                pending_days = []
    if not dates: return None, [], bool(ym)
    return dates[0], dates, bool(ym)

def parse_date(raw, fy, swap):
    """-> dict(date, all, note)"""
    if raw in (None, ''): return dict(date=None, all=[], note=None)
    note = None
    if isinstance(raw, (dt.datetime, dt.date)):
        d = raw.date() if isinstance(raw, dt.datetime) else raw
        if swap and d.day <= 12:
            d2 = dt.date(d.year, d.day, d.month); note = 'day/month swapped (Excel read dd/mm text as mm/dd)'; d = d2
        out = dict(date=d, all=[d], note=note)
    else:
        first, alld, _ = parse_text_date(raw, fy)
        out = dict(date=first, all=alld, note='multiple delivery dates in source' if len(alld) > 1 else None)
    # fiscal-year sanity check: fix obvious year typos
    lo, hi = fy_bounds(fy)
    d = out['date']
    if d and not (lo <= d <= hi):
        fixed = None
        for yy in (lo.year, hi.year):
            try: cand = dt.date(yy, d.month, d.day)
            except ValueError: continue
            if lo <= cand <= hi: fixed = cand; break
        if fixed:
            out['note'] = ((out['note'] + '; ') if out['note'] else '') + f'year corrected {d.isoformat()} -> {fixed.isoformat()} (outside FY{fy})'
            out['all'] = [fixed if x == d else x for x in out['all']]; out['date'] = fixed
        else:
            out['note'] = ((out['note'] + '; ') if out['note'] else '') + f'date outside FY{fy} window, not corrected'
    return out

def clean_org(s):
    s = re.sub(r'\s+', ' ', str(s)).strip()
    s = re.sub(r'^\d{1,2}\s*\.\s*', '', s)    # "1. Pwani University"
    return s.strip(' .')

def parse_sheet(ws, fy, swap):
    # locate header
    hr = org_c = qty_c = date_c = type_c = None
    for r in range(1, 15):
        for c in range(1, 15):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.strip().lower().startswith('organization name'):
                hr, org_c = r, c
    for c in range(1, 15):
        v = ws.cell(hr, c).value
        if isinstance(v, str):
            lv = v.strip().lower()
            if lv == 'quantity': qty_c = c
            elif lv.startswith('date of delivery'): date_c = c
            elif lv in ('type', 'types'): type_c = c
    recs, cat, pending_adv = [], None, False
    for r in range(hr + 1, ws.max_row + 1):
        org = ws.cell(r, org_c).value
        qty = ws.cell(r, qty_c).value
        raw_date = ws.cell(r, date_c).value if date_c else None
        label = ws.cell(r, type_c).value if type_c else None
        # sometimes the label is in the cell right after S/NO (type_c) or in org column (e.g. "4.0 TVET" header rows)
        lab_cat = cat_from_label(label) if label else None
        org_s = str(org).strip() if org not in (None, '') else ''
        if lab_cat is None and org_s and not isinstance(qty, (int, float)):
            lab_cat = cat_from_label(org_s)
        if lab_cat:
            cat = lab_cat; pending_adv = False
        low = org_s.lower()
        if low in ('total', 'grand total') or (not org_s and isinstance(qty, (int, float))):
            pending_adv = True if low == 'total' or (not org_s) else pending_adv
            continue
        if not org_s or not isinstance(qty, (int, float)):
            continue
        if cat_from_label(org_s) and not label and False: continue
        if not lab_cat and pending_adv and cat:
            cat = CATS[CATS.index(cat) + 1]; pending_adv = False
        pd_ = parse_date(raw_date, fy, swap)
        recs.append(dict(fy=fy, category=cat, org_raw=clean_org(org_s), qty=int(qty), date_raw=None if raw_date in (None, '') else (raw_date.date().isoformat() if hasattr(raw_date, 'date') else (raw_date.isoformat() if hasattr(raw_date, 'isoformat') else str(raw_date).strip())),
                         date=pd_['date'].isoformat() if pd_['date'] else None, all_dates=[x.isoformat() for x in pd_['all']], date_note=pd_['note'],
                         sheet=ws.title, row=r))
    return recs

def extract_all():
    wb = openpyxl.load_workbook(SRC, data_only=True)
    out = []
    for name, (fy, swap) in DELIVERY_SHEETS.items():
        out += parse_sheet(wb[name], fy, swap)
    return out

if __name__ == '__main__':
    import collections, json
    recs = extract_all()
    print(len(recs), 'delivery rows')
    tot = collections.defaultdict(int); cnt = collections.defaultdict(int)
    for r in recs: tot[(r['fy'], r['category'])] += r['qty']; cnt[(r['fy'], r['category'])] += 1
    for k in sorted(tot): print(k, tot[k], cnt[k])
    byfy = collections.defaultdict(int)
    for r in recs: byfy[r['fy']] += r['qty']
    print(dict(byfy))
    for r in recs:
        if r['date_note']: print(r['fy'], r['org_raw'][:40], r['date_raw'], '->', r['date'], '|', r['date_note'])
    json.dump(recs, open('/home/claude/ewaste_build/deliveries.json', 'w'), indent=1, default=str)
