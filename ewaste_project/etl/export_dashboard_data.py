"""Export the analysis tables behind the e-waste trend dashboard.

Reads the SQLite database built from Grand_Summary_of_Devices_Collected_1.xlsx
(out/ewaste.db) and writes one JSON file per table into dash_data/ as
{"rows": [...], "meta": [...]}.  Re-run it after the database changes, then
re-upload the files.

Definitions
  units          devices delivered (collections.delivered_qty / deliveries.quantity)
  fiscal year    1 July - 30 June; FY2026-27 is partial (to the last delivery date)
  ytd_units      units delivered 1 July -> the same month/day as FY2026-27's last delivery
  device mix     uses the itemised device counts (collection_items), which differ
                 slightly from delivered units in FY2023-24 .. FY2025-26
  consumable     device types flagged is_consumable in the database (toner, batteries,
                 cables, media ...)
"""
import json, os, sqlite3, statistics, sys
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DB = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "out", "ewaste.db")
OUT = os.path.join(HERE, "dash_data")
os.makedirs(OUT, exist_ok=True)
CODE = open(__file__, encoding="utf-8").read()
META = [
    {"label": "export_dashboard_data.py", "value": CODE, "type": "code", "lang": "python"},
    {"label": "Input", "value": "ewaste.db, built from Grand_Summary_of_Devices_Collected_1.xlsx"},
]

con = sqlite3.connect(DB)
q = lambda sql: pd.read_sql(sql, con)

fys = q("select fy_id, label, start_date, end_date, is_complete from fiscal_years order by fy_id")
FY = list(fys["label"])
START = {r.label: date.fromisoformat(r.start_date) for r in fys.itertuples()}
deliv = q("select * from v_deliveries")
deliv["date"] = pd.to_datetime(deliv["delivery_date"])
coll = q("""select c.collection_id, fy.label fy, o.name org, cat.name category, c.delivered_qty units
            from collections c join fiscal_years fy on fy.fy_id=c.fy_id
            join organizations o on o.org_id=c.org_id join org_categories cat on cat.category_id=c.category_id""")
items = q("select fiscal_year fy, device_group, device_type, is_consumable, quantity from v_items")

last = deliv["date"].max()                      # cut-off of the partial year
cut_md = (last.month, last.day)


def write(name, rows):
    with open(os.path.join(OUT, name + ".json"), "w", encoding="utf-8") as f:
        json.dump({"rows": rows, "meta": META}, f, ensure_ascii=False, allow_nan=False)
    print(name, len(rows))


def clean(v):
    if pd.isna(v):
        return None
    return int(v) if float(v).is_integer() else round(float(v), 4)


# ---- fy_summary ----------------------------------------------------------
rows, seen = [], set()
for r in fys.itertuples():
    fy = r.label
    c = coll[coll.fy == fy]
    d = deliv[deliv.fy == fy] if "fy" in deliv else deliv[deliv.fiscal_year == fy]
    units = int(c.units.sum())
    orgs = set(c.org)
    top5 = int(c.sort_values("units", ascending=False).head(5).units.sum())
    top10_org = int(c.groupby("org").units.sum().sort_values(ascending=False).head(10).sum())
    it = items[items.fy == fy]
    cons = int(it[it.is_consumable == 1].quantity.sum())
    dd = d.dropna(subset=["date"])
    ytd = None
    if len(dd):
        lim = pd.Timestamp(year=START[fy].year + (1 if cut_md[0] < 7 else 0), month=cut_md[0], day=cut_md[1])
        ytd = int(dd[dd.date <= lim].quantity.sum())
    q4 = None
    if r.is_complete and len(dd):
        q4 = round(float(100 * dd[dd.date.dt.month.isin([4, 5, 6])].quantity.sum() / dd.quantity.sum()), 1)
    rows.append({
        "fy": fy, "label": "FY" + fy, "complete": bool(r.is_complete),
        "units": units, "deliveries": int(len(d)), "orgs": len(orgs),
        "new_orgs": None if not seen else len(orgs - seen),
        "returning_orgs": None if not seen else len(orgs & seen),
        "avg_delivery": round(units / len(d), 1), "median_delivery": float(statistics.median(d.quantity)),
        "top5_share_pct": round(100 * top5 / units, 1), "top10_org_share_pct": round(100 * top10_org / units, 1),
        "consumable_units": cons, "itemised_units": int(it.quantity.sum()),
        "consumable_share_pct": round(100 * cons / it.quantity.sum(), 1),
        "ytd_units": ytd, "q4_share_pct": q4,
        "as_of": last.date().isoformat() if not r.is_complete else None,
    })
    seen |= orgs
write("fy_summary", rows)

# ---- fy_category ---------------------------------------------------------
g = coll.groupby(["fy", "category"]).agg(units=("units", "sum"), orgs=("org", "nunique")).reset_index()
tot = g.groupby("fy").units.transform("sum")
g["share_pct"] = (100 * g.units / tot).round(1)
g["fy_total"] = tot
write("fy_category", [{k: clean(v) if not isinstance(v, str) else v for k, v in r.items()} for r in g.to_dict("records")])

# ---- fy_device_group (all vs excluding consumables) ----------------------
a = items.groupby(["fy", "device_group"]).quantity.sum().rename("units_all")
b = items[items.is_consumable == 0].groupby(["fy", "device_group"]).quantity.sum().rename("units_core")
m = pd.concat([a, b], axis=1).fillna(0).reset_index()
m["share_all_pct"] = (100 * m.units_all / m.groupby("fy").units_all.transform("sum")).round(1)
m["share_core_pct"] = (100 * m.units_core / m.groupby("fy").units_core.transform("sum")).round(1)
write("fy_device_group", [{k: clean(v) if not isinstance(v, str) else v for k, v in r.items()} for r in m.to_dict("records")])

# ---- fy_device_type ------------------------------------------------------
t = items.groupby(["fy", "device_type", "device_group", "is_consumable"]).quantity.sum().reset_index()
t = t[t.quantity > 0].rename(columns={"quantity": "units"})
write("fy_device_type", [{k: clean(v) if not isinstance(v, str) else v for k, v in r.items()} for r in t.to_dict("records")])

# ---- monthly (fiscal month 1 = July) --------------------------------------
MON = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
dd = deliv.dropna(subset=["date"]).copy()
dd["fm"] = (dd.date.dt.month + 5) % 12 + 1
rows = []
for fy in FY:
    x = dd[dd.fiscal_year == fy]
    if x.empty:
        continue
    complete = bool(fys[fys.label == fy].is_complete.iloc[0])
    for i, mn in enumerate(MON, 1):
        cal_m = (i + 5) % 12 + 1
        yr = START[fy].year + (1 if cal_m < 7 else 0)
        future = (not complete) and (pd.Timestamp(year=yr, month=cal_m, day=1) > last)
        s = x[x.fm == i]
        rows.append({"fy": fy, "fy_month": i, "month": mn, "units": None if future else int(s.quantity.sum()),
                     "deliveries": None if future else int(len(s)),
                     "partial": bool((not complete) and yr == last.year and cal_m == last.month)})
write("monthly", rows)

# ---- pace: cumulative units by day of fiscal year -------------------------
rows = []
for fy in FY:
    x = dd[dd.fiscal_year == fy].groupby("date").quantity.sum().sort_index()
    if x.empty:
        continue
    rows.append({"fy": fy, "date": START[fy].isoformat(), "day": 0, "units": 0, "cum_units": 0})
    cum = 0
    for dt, qy in x.items():
        cum += int(qy)
        rows.append({"fy": fy, "date": dt.date().isoformat(), "day": (dt.date() - START[fy]).days,
                     "units": int(qy), "cum_units": cum})
write("pace", rows)

# ---- top organisations ----------------------------------------------------
piv = coll.pivot_table(index=["org", "category"], columns="fy", values="units", aggfunc="sum", fill_value=0).reset_index()
piv["total"] = piv[FY].sum(axis=1)
piv["years_active"] = (piv[FY] > 0).sum(axis=1)
piv = piv.sort_values("total", ascending=False).head(15)
rows = []
for r in piv.itertuples(index=False):
    d = r._asdict()
    row = {"organization": r.org, "category": r.category, "total": int(r.total), "years_active": int(r.years_active)}
    for i, fy in enumerate(FY):
        row["fy" + fy.replace("-", "_")] = int(piv.iloc[len(rows)][fy])
    rows.append(row)
write("top_orgs", rows)

# ---- reconciliation: printed Grand Summary vs the delivery list -----------
rs = q("""select fy.label fy, sum(rs.quantity) printed_units from reported_summary rs
          join fiscal_years fy on fy.fy_id=rs.fy_id group by fy.fy_id order by fy.fy_id""")
du = coll.groupby("fy").units.sum()
rows = [{"fy": r.fy, "printed_units": int(r.printed_units), "delivery_list_units": int(du[r.fy]),
         "difference": int(du[r.fy] - r.printed_units)} for r in rs.itertuples()]
write("reconciliation", rows)
