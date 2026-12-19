"""
make_readme_charts.py - draws the five charts shown in the repository README into ../docs/images/.

    python make_readme_charts.py              # reads ewaste.db (the figures quoted in the README)
    python make_readme_charts.py --live       # reads the configured database instead (Supabase, via db.py)

Re-run it after new deliveries are imported, then update the numbers in the README captions.
"""
import argparse
import os
import sqlite3

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.path.dirname(HERE), "docs", "images")

# ---- palette (validated categorical order; colour follows the organisation type, never its rank)
SURFACE, GRID, TEXT, TEXT_2 = "#ffffff", "#e6e6e6", "#191919", "#666666"
BLUE, ORANGE, AQUA, GRAY = "#257de0", "#f47230", "#00b894", "#a3a3a3"
CAT_COLORS = {"State Corporation": BLUE, "State Department": ORANGE, "Public University": AQUA, "Other": GRAY}
CAT_ORDER = list(CAT_COLORS)                       # bottom to top in stacks
OTHER = {"TVET", "County Government", "Private Sector"}
FISCAL_MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "font.size": 11, "text.color": TEXT, "axes.labelcolor": TEXT_2,
    "xtick.color": TEXT_2, "ytick.color": TEXT_2, "axes.edgecolor": GRID,
    "axes.titlesize": 14, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 14,
})
thousands = FuncFormatter(lambda v, _: f"{v:,.0f}")


def read(engine_or_con, sql):
    return pd.read_sql(sql, engine_or_con)


def connect(live):
    if live:
        import db
        return db.get_engine()
    return sqlite3.connect("file:" + os.path.join(HERE, "ewaste.db") + "?mode=ro", uri=True)


def style(ax, grid_axis="y"):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.grid(axis=grid_axis, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)


def fy_labels(fys, partial):
    """'2026-27' -> 'FY2026-27\\n(to 18 Dec)' for the year still in progress."""
    return [f"FY{fy}" + (f"\n(to {partial[1]})" if fy == partial[0] else "") for fy in fys]


def legend_top(ax, handles_labels, ncol):
    h, l = handles_labels
    ax.legend(h, l, ncol=ncol, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.02), handlelength=1, fontsize=10)


def save(fig, name):
    path = os.path.join(OUT, name)
    fig.savefig(path, dpi=200, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)
    print("wrote", os.path.relpath(path, os.path.dirname(HERE)))


def by_category(con):
    """Devices per year and type on the dashboard's basis: the printed Grand Summary for complete years,
    the delivery list for the year in progress (same rule as yearly_totals() in app.py)."""
    df = read(con, """SELECT r.fiscal_year, r.category,
                             CASE WHEN fy.is_complete = TRUE AND r.grand_summary_qty IS NOT NULL
                                  THEN r.grand_summary_qty ELSE r.database_qty END AS devices_delivered
                      FROM v_reconciliation r JOIN fiscal_years fy ON fy.label = r.fiscal_year""")
    df["cat"] = df["category"].where(~df["category"].isin(OTHER), "Other")
    return df.pivot_table(index="fiscal_year", columns="cat", values="devices_delivered", aggfunc="sum",
                          fill_value=0).reindex(columns=CAT_ORDER, fill_value=0).sort_index()


def stacked(ax, table, labels, fmt_inside=None):
    bottom = pd.Series(0.0, index=table.index)
    x = range(len(table))
    for cat in CAT_ORDER:
        vals = table[cat]
        bars = ax.bar(x, vals, bottom=bottom, width=0.62, color=CAT_COLORS[cat], label=cat,
                      edgecolor=SURFACE, linewidth=1.5)                       # surface gap between segments
        if fmt_inside and cat == "State Corporation":     # label the segment the story is about
            for b, v in zip(bars, vals):
                if b.get_height() > 0.08 * ax.get_ylim()[1]:
                    ax.text(b.get_x() + b.get_width() / 2, b.get_y() + b.get_height() / 2, fmt_inside_text(v, fmt_inside),
                            ha="center", va="center", color="white", fontsize=10, fontweight="bold")
        bottom += vals
    ax.set_xticks(list(x), labels)
    return bottom


def fmt_inside_text(v, kind):
    return f"{v:.0%}" if kind == "pct" else f"{v:,.0f}"


# ---------------------------------------------------------------- charts
def chart_devices_by_fy(con, partial):
    t = by_category(con)
    fig, ax = plt.subplots(figsize=(9, 5))
    style(ax)
    totals = stacked(ax, t, fy_labels(t.index, partial))
    for i, v in enumerate(totals):
        ax.text(i, v + totals.max() * 0.015, f"{v:,.0f}", ha="center", va="bottom", fontsize=11, fontweight="bold", color=TEXT)
    ax.set_ylim(0, totals.max() * 1.12)
    ax.yaxis.set_major_formatter(thousands)
    ax.set_title("Devices collected per fiscal year, by organisation type", pad=42)
    legend_top(ax, ax.get_legend_handles_labels(), ncol=4)
    save(fig, "devices_by_fy.png")


def chart_category_share(con, partial):
    t = by_category(con)
    share = t.div(t.sum(axis=1), axis=0)
    fig, ax = plt.subplots(figsize=(9, 5))
    style(ax)
    ax.set_ylim(0, 1)
    stacked(ax, share, fy_labels(share.index, partial), fmt_inside="pct")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.set_title("Share of each year's devices, by organisation type", pad=42)
    legend_top(ax, ax.get_legend_handles_labels(), ncol=4)
    save(fig, "category_share.png")


def chart_org_churn(con, partial):
    rows = read(con, """SELECT DISTINCT fy.label AS fiscal_year, c.org_id
                        FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id
                        WHERE c.delivered_qty > 0""")
    fys = sorted(rows["fiscal_year"].unique())
    orgs = {fy: set(rows.loc[rows["fiscal_year"] == fy, "org_id"]) for fy in fys}
    seen, data = set(), []
    for i, fy in enumerate(fys):
        cur = orgs[fy]
        prev = orgs[fys[i - 1]] if i else set()
        lapsed = len(prev - cur) if fy != partial[0] else 0   # in the year still in progress, "not yet" isn't "lapsed"
        data.append(dict(fy=fy, returning=len(cur & seen), new=len(cur - seen), lapsed=lapsed))
        seen |= cur
    d = pd.DataFrame(data).set_index("fy")

    fig, ax = plt.subplots(figsize=(9, 5.4))
    style(ax)
    x = list(range(len(d)))
    ax.bar(x, d["returning"], width=0.62, color=BLUE, label="Returning (delivered in an earlier year)", edgecolor=SURFACE, linewidth=1.5)
    ax.bar(x, d["new"], bottom=d["returning"], width=0.62, color=AQUA, label="New (first delivery)", edgecolor=SURFACE, linewidth=1.5)
    ax.bar(x, -d["lapsed"], width=0.62, color=ORANGE, label="Lapsed (delivered last year, not this year)", edgecolor=SURFACE, linewidth=1.5)
    ax.axhline(0, color=TEXT_2, linewidth=0.8)
    active = d["returning"] + d["new"]
    for i in x:
        ax.text(i, active.iloc[i] + 1.5, f"{active.iloc[i]}", ha="center", va="bottom", fontsize=11, fontweight="bold")
        if d["lapsed"].iloc[i]:
            ax.text(i, -d["lapsed"].iloc[i] - 1.5, f"−{d['lapsed'].iloc[i]}", ha="center", va="top", fontsize=10, color=TEXT_2)
        elif d.index[i] == partial[0]:
            ax.text(i, -1.5, "year in\nprogress", ha="center", va="top", fontsize=9, color=TEXT_2)
    ax.set_xticks(x, fy_labels(d.index, partial))
    ax.set_ylim(-d["lapsed"].max() - 12, active.max() * 1.15)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{abs(v):.0f}"))
    ax.set_ylabel("Organisations")
    ax.set_title("Organisations delivering each year", pad=56)
    legend_top(ax, ax.get_legend_handles_labels(), ncol=2)
    save(fig, "org_churn.png")
    return d


def chart_top_devices(con):
    d = read(con, """SELECT device_type, SUM(quantity) AS units FROM v_items
                     WHERE is_consumable = 0 GROUP BY device_type ORDER BY units DESC LIMIT 10""")
    d = d.iloc[::-1]
    fig, ax = plt.subplots(figsize=(9, 5.2))
    style(ax, grid_axis="x")
    ax.spines["bottom"].set_visible(False)
    bars = ax.barh(d["device_type"], d["units"], height=0.62, color=BLUE)
    for b, v in zip(bars, d["units"]):
        ax.text(v + d["units"].max() * 0.01, b.get_y() + b.get_height() / 2, f"{v:,.0f}", va="center", fontsize=10)
    ax.set_xlim(0, d["units"].max() * 1.12)
    ax.xaxis.set_major_formatter(thousands)
    ax.tick_params(axis="y", labelcolor=TEXT)
    ax.set_title("Top 10 device types, all years (excl. consumables)")
    save(fig, "top_devices.png")


def chart_seasonality(con):
    m = read(con, "SELECT month, fiscal_year, devices_delivered FROM v_monthly")
    full = read(con, "SELECT fiscal_year FROM v_fy_summary WHERE is_complete = 1")["fiscal_year"]
    m = m[m["fiscal_year"].isin(full) & m["month"].notna()].copy()
    years = sorted(m["fiscal_year"].unique())
    m["fm"] = m["month"].str[5:7].astype(int).map(lambda k: (k - 7) % 12)            # Jul = 0 ... Jun = 11
    share = (m.pivot_table(index="fm", columns="fiscal_year", values="devices_delivered", aggfunc="sum")
              .reindex(range(12)).fillna(0))
    share = share / share.sum()
    avg = share.mean(axis=1)

    fig, ax = plt.subplots(figsize=(9, 4.8))
    style(ax)
    bars = ax.bar(range(12), avg, width=0.62, color=BLUE)
    for b, v in zip(bars, avg):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.004, "0%" if v == 0 else "<1%" if v < 0.005 else f"{v:.0%}", ha="center", va="bottom", fontsize=9, color=TEXT_2)
    ax.set_xticks(range(12), FISCAL_MONTHS)
    ax.set_ylim(0, avg.max() * 1.18)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0%}"))
    ax.set_title("Average share of a year's devices, by month")
    ax.set_xlabel(f"Average of FY{years[0]} to FY{years[-1]}, the complete years with delivery dates", labelpad=10)
    save(fig, "seasonality.png")
    return avg, years


def main():
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--live", action="store_true", help="read the configured database (db.py) instead of ewaste.db")
    a = p.parse_args()
    os.makedirs(OUT, exist_ok=True)
    con = connect(a.live)

    last = read(con, "SELECT MAX(delivery_date) AS d FROM deliveries")["d"].iloc[0]
    cur = read(con, "SELECT fiscal_year FROM v_fy_summary WHERE is_complete = 0")["fiscal_year"]
    partial = (cur.iloc[0] if len(cur) else None, pd.Timestamp(last).strftime("%-d %b") if os.name != "nt"
               else pd.Timestamp(last).strftime("%#d %b"))

    chart_devices_by_fy(con, partial)
    chart_category_share(con, partial)
    churn = chart_org_churn(con, partial)
    chart_top_devices(con)
    avg, years = chart_seasonality(con)

    print("\norganisations per year:\n", churn.to_string())
    print("\naverage monthly share:", ", ".join(f"{m} {v:.1%}" for m, v in zip(FISCAL_MONTHS, avg)))


if __name__ == "__main__":
    main()
