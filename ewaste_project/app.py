"""
E-waste collections - web app (Streamlit).

    python -m streamlit run app.py

Reads and writes the database through the same functions as ewaste.py, so the
validation, alias matching and audit trail are identical to the command line.

The site is open: anyone who can reach it can view, import and download.
The database is chosen by db.py: Supabase Postgres (DATABASE_URL in .env or Streamlit secrets),
or the local ewaste.db when USE_SQLITE=1.
"""
import argparse, contextlib, datetime as dt, glob, html, io, os, re, sys, tempfile
from types import SimpleNamespace

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ewaste as ew  # noqa: E402  (the command-line tool in the same folder)
import db  # noqa: E402  (where the database is: Supabase, or ewaste.db with USE_SQLITE=1)
from sqlalchemy import text  # noqa: E402

BACKUP_DIR = os.path.join(db.HERE, "backups")
KEEP_BACKUPS = 60

st.set_page_config(page_title="E-waste collections · ICT Authority", page_icon="♻️", layout="wide")

# ------------------------------------------------------------------ colours
# Fixed categorical order (validated for colour-blind separation); colour follows the entity.
# A theme fixed in config.toml wins; otherwise follow the viewer's browser setting.
DARK = (st.get_option("theme.base") or getattr(getattr(st.context, "theme", None), "type", None)) == "dark"
SERIES = (["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"] if DARK else
          ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"])
# Cards are a light grey wash over the page, so they work in either theme; SURFACE is the
# resulting card colour, used for the 2px gaps between chart marks.
SURFACE = "#16191e" if DARK else "#f6f6f6"
GRID = "#2a2f3a" if DARK else "#e3e3e3"
TEXT = "#fafafa" if DARK else "#31333f"         # Streamlit's own text colours
MUTED = "#9ea3ad" if DARK else "#5f6570"
OTHER = "#6b7079" if DARK else "#b4b8bf"       # "Smaller types" - neutral, never a series hue
PARTIAL = "#1757ac" if DARK else "#9dc8f7"
# sequential blue ramp: low values recede toward the surface, high values are strongest
BLUES = (["#1a2233", "#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#b6d5f8"] if DARK else
         ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"])
MON = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]


# ------------------------------------------------------------------ data access
@st.cache_data(show_spinner=False, ttl=30)
def _version():
    """Changes whenever the data does. Checked at most every 30 s, so other people's edits show up quickly."""
    return db.data_version()


@st.cache_data(show_spinner=False)
def _query(sql, params, version):
    with db.get_engine().connect() as con:
        return db.plain_frame(pd.read_sql_query(text(sql), con, params=dict(params)))


def Q(sql, **params):
    """Read-only query with :named parameters, cached until the data changes.
    Results look the same on both backends: dates as 'YYYY-MM-DD' text, flags as 0/1."""
    return _query(sql, tuple(sorted(params.items())), _version())


def names(sql):
    return Q(sql).iloc[:, 0].tolist()


def run_cli(fn, **kw):
    """Run an ewaste.py command; returns (ok, printed output). sys.exit() inside it becomes ok=False."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            fn(argparse.Namespace(db=None, **kw))          # None = the configured database (see db.py)
        return True, buf.getvalue().strip()
    except SystemExit as e:
        msg = e.code if isinstance(e.code, str) else ""
        return False, (buf.getvalue() + "\n" + msg).strip()
    finally:
        db.close_open()                                    # hand every connection back to the pool


def backup(reason, force=False):
    """Save a complete SQLite snapshot of the database into backups/ - at most once an hour unless
    force (imports and deletes). With Supabase this is an export of the Postgres data."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))
    if files and not force and dt.datetime.now().timestamp() - os.path.getmtime(files[-1]) < 3600:
        return
    path = os.path.join(BACKUP_DIR, f"ewaste_{dt.datetime.now():%Y%m%d_%H%M%S}_{reason}.db")
    db.snapshot_sqlite(path)
    for old in sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))[:-KEEP_BACKUPS]:
        os.remove(old)


@st.cache_data(show_spinner="Preparing the database file…")
def _snapshot(version):
    return db.snapshot_bytes()


def write(fn, reason, force_backup=False, **kw):
    backup(reason, force_backup)
    ok, out = run_cli(fn, **kw)
    st.cache_data.clear()
    return ok, out


def flash(ok, out):
    (st.success if ok else st.error)(out or ("Done." if ok else "Failed."))


# ------------------------------------------------------------------ chart helpers
APP_CSS = """<style>
/* ---------- no sideways movement. Streamlit scrolls the main panel (stMain), which may also scroll
   sideways: one element wider than a phone then lets the whole page be dragged left and right while the
   header stays put. Keep vertical scrolling; clip the horizontal axis, and let every block shrink. */
html, body {-webkit-text-size-adjust: 100%; text-size-adjust: 100%;}
[data-testid="stMain"] {overflow-x: hidden; overscroll-behavior-x: none;}
[data-testid="stMainBlockContainer"], [data-testid="stVerticalBlock"], [data-testid="stElementContainer"],
[data-testid="stMarkdownContainer"], [data-testid="stMarkdown"] {min-width: 0; max-width: 100%;}
[data-testid="stMarkdownContainer"] {overflow-wrap: break-word;}
/* code blocks (integrity checks, import check) wrap instead of scrolling sideways */
[data-testid="stCode"] pre, [data-testid="stCode"] code {white-space: pre-wrap !important; overflow-wrap: anywhere;}
/* ---------- readable type. Streamlit sizes everything in rem, so the root size scales the whole app;
   the rules after it lift the bits Streamlit draws smaller than body text. */
html {font-size: 18px !important;}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {font-size: .95rem !important;
  color: inherit !important; opacity: .78;}
[data-testid="stWidgetLabel"] p {font-size: 1rem !important; font-weight: 500;}
[data-baseweb="tab"] p {font-size: 1rem !important;}
[data-testid="stExpander"] summary p {font-size: 1rem !important;}
/* ---------- sidebar. Only widen it while it is open: forcing the width on a collapsed sidebar keeps its
   310px in the layout and squeezes the page into a strip on tablets. */
@media (min-width: 641px) {
  section[data-testid="stSidebar"][aria-expanded="true"] {width: 310px !important; min-width: 310px !important;}
}
[data-testid="stSidebarUserContent"] {padding-top: .25rem;}
[data-testid="stSidebarHeader"] {height: 2.75rem; min-height: 2.75rem;}
.sb-brand {display: flex; align-items: center; gap: 12px; padding: 0 6px 18px; margin-bottom: 4px;
  border-bottom: 1px solid rgba(128,128,128,.2);}
.sb-mark {flex: none; width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center; color: #fff;
  background: linear-gradient(140deg, #00b894, #008a6a); box-shadow: 0 6px 16px rgba(0,150,110,.28);}
.sb-mark span {font-family: "Material Symbols Rounded"; font-size: 26px; line-height: 1; font-weight: 400;}
.sb-name {font-size: 1.2rem; font-weight: 700; line-height: 1.15; letter-spacing: -.01em;}
.sb-tag {font-size: .9rem; opacity: .75;}
.sb-section {font-size: .8rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; opacity: .7;
  margin: 14px 12px 4px;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] {padding: .55rem .8rem; border-radius: 10px;
  gap: .75rem; min-height: 2.6rem; transition: background-color .15s ease;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover {background: rgba(128,128,128,.14);}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p {font-size: 1.05rem !important; font-weight: 500;}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"] {font-size: 1.35rem; opacity: .85;}
.st-key-nav_current [data-testid="stPageLink-NavLink"],
.st-key-nav_current [data-testid="stPageLink-NavLink"]:hover {
  background: rgba(0,168,136,.16) !important; box-shadow: inset 3px 0 0 #00a888;}
.st-key-nav_current [data-testid="stPageLink-NavLink"] p {font-weight: 650;}
.st-key-nav_current [data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"] {color: #00a888; opacity: 1;}
.sb-card {background: rgba(128,128,128,.07); border: 1px solid rgba(128,128,128,.2); border-radius: 12px;
  padding: 4px 14px; margin: 0 2px;}
.sb-row {display: flex; flex-direction: column; gap: 1px; padding: 10px 0;
  border-bottom: 1px solid rgba(128,128,128,.15);}
.sb-row:last-child {border-bottom: 0;}
.sb-k {font-size: .95rem; opacity: .8;}
.sb-v {font-size: 1.15rem; font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap;}
.sb-v small {font-size: .85rem; font-weight: 400; opacity: .75; margin-left: 4px;}
.sb-foot {font-size: .9rem; line-height: 1.6; opacity: .8; margin: 22px 6px 8px; padding-top: 14px;
  border-top: 1px solid rgba(128,128,128,.2);}
.sb-foot code {font-size: .85rem;}
.st-key-theme_sync_box {display: none;}

/* ---------- cards and figures */
div[class*="st-key-card_"] {background: rgba(128,128,128,.07); border: 1px solid rgba(128,128,128,.22);
  border-radius: 12px; padding: 18px 20px 12px;}
.ew-label {font-size: .95rem; opacity: .8; margin-bottom: 2px;}
.ew-hero {font-size: clamp(3rem, 7vw, 4.6rem); font-weight: 500; line-height: 1.05; letter-spacing: -.02em;
  font-variant-numeric: tabular-nums; margin: 6px 0 8px;}
.ew-sub {font-size: .95rem; line-height: 1.5; opacity: .8;}
.ew-head {margin: 0 0 1.1rem;}
.ew-kicker {font-size: .85rem; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; color: #00a888;
  margin-bottom: .35rem;}
h1.ew-h1 {font-size: clamp(1.9rem, 3.6vw, 2.75rem); font-weight: 700; line-height: 1.15; letter-spacing: -.02em;
  margin: 0; padding: 0;}
h1.ew-h1 .ew-accent {color: #00a888;}
h1.ew-h1, .ew-lede {overflow-wrap: anywhere;}
.ew-lede {font-size: 1.05rem; opacity: .78; margin: .5rem 0 0;}
.ew-title {font-size: 1.2rem; font-weight: 650; margin: 0 0 4px;}
.ew-tiles {display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 12px; margin: 2px 0 6px;}
.ew-tile {background: rgba(128,128,128,.07); border: 1px solid rgba(128,128,128,.22); border-radius: 12px; padding: 16px 18px;
  min-width: 0; overflow-wrap: anywhere;}
.ew-value {font-size: 2rem; font-weight: 500; line-height: 1.2; font-variant-numeric: tabular-nums; margin: 4px 0 6px;}
.ew-legend {display: grid; grid-template-columns: 12px 1fr auto; gap: 7px 10px; align-items: center; font-size: .95rem;}
.ew-sw {width: 12px; height: 12px; border-radius: 2px;}
.ew-pct {font-weight: 600; text-align: right; font-variant-numeric: tabular-nums;}
.ew-bar {display: flex; height: 14px; border-radius: 7px; overflow: hidden; margin: 2px 0 14px; gap: 2px;}
.ew-bar span {display: block; min-width: 3px;}
.ew-yt {width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; margin: 6px 0 10px;}
.ew-yt th {font-size: .85rem; font-weight: 600; opacity: .75; text-align: right; padding: 6px 8px;
  border-bottom: 1px solid rgba(128,128,128,.3);}
.ew-yt td {text-align: right; padding: 9px 8px; border-bottom: 1px solid rgba(128,128,128,.14); vertical-align: top;}
.ew-yt, .ew-yt tr, .ew-yt th, .ew-yt td {border-left: 0 !important; border-right: 0 !important; border-top: 0 !important;}
.ew-yt tr:last-child td {border-bottom: 0 !important;}
.ew-yt th:first-child, .ew-yt td:first-child {text-align: left; padding-left: 0; white-space: nowrap;}
.ew-yt th:last-child, .ew-yt td:last-child {padding-right: 0;}
.ew-yt td small {display: block; font-size: .8rem; opacity: .7;}
.ew-yt th:nth-child(2), .ew-yt td.dev {width: 42%; text-align: left;}
.ew-yt td.dev span {display: block; font-weight: 600;}
.ew-yt td.dev i {display: block; height: 6px; border-radius: 3px; margin-top: 5px; min-width: 2px;}
.ew-story {font-weight: 500; line-height: 1.55; margin: 6px 0 10px;}
.ew-split {font-size: .95rem; line-height: 1.5; margin-top: 10px; padding: 8px 12px; border-radius: 8px;
  background: rgba(0,168,136,.1); border-left: 3px solid #00a888;}
.st-key-card_notes {border-left: 4px solid #d28e05 !important;}
.ew-notes-h {display: flex; align-items: center; gap: 8px; font-weight: 650; font-size: 1.05rem; margin-bottom: 4px;}
.ew-notes-h span {font-family: "Material Symbols Rounded"; font-size: 1.3rem; color: #d28e05; font-weight: 400;}
.ew-notes {margin: 0 0 4px 1.1rem; padding: 0; font-size: .95rem; line-height: 1.55;}
.ew-notes li {margin: 2px 0;}
/* the monthly grid: months across on wider screens, months down on phones (see page_charts) */
.st-key-month_tall {display: none;}
/* latest deliveries (HTML list) */
[data-testid="stMarkdownContainer"] ul.ew-list {list-style: none; margin: 4px 0 8px; padding: 0;}
[data-testid="stMarkdownContainer"] ul.ew-list li {margin: 0; padding-left: 0;}
.ew-list li {display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 14px; align-items: baseline;
  padding: 10px 0; border-bottom: 1px solid rgba(128,128,128,.14);}
.ew-list li:last-child {border-bottom: 0;}
.ew-list .who {font-weight: 600; overflow-wrap: anywhere;}
.ew-list .qty {font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; white-space: nowrap;}
.ew-list .meta {grid-column: 1 / -1; font-size: .85rem; opacity: .72;}

/* ---------- columns stack by the room they have, not by screen width. Streamlit only stacks columns
   below a 640px screen, so on tablets, small laptops or beside an open sidebar, nested columns get
   crushed. Columns already wrap (flex-wrap); a minimum width makes them wrap onto their own line once
   they would be narrower than it. min(100%, ...) keeps a lone column from overflowing. */
[data-testid="stMain"] [data-testid="stColumn"] {min-width: min(100%, 16rem);}
/* rows of two cards or two charts: each needs ~410px to be readable */
div[class*="st-key-row_"] > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {min-width: min(100%, 23rem);}
/* donut + its legend: the legend needs room for "State Corporation 60.9%" on one line */
div[class*="st-key-pair_"] > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:first-child {min-width: min(100%, 8rem);}
div[class*="st-key-pair_"] > div > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {min-width: min(100%, 12.5rem);}
/* a donut stacked above its legend: keep it centred, not stretched across a wide card */
div[class*="st-key-pair_"] [data-testid="stPlotlyChart"] {max-width: 340px; margin: 0 auto;}

/* ---------- touch screens: there is no hover, and the chart toolbar sits over legends */
@media (hover: none), (max-width: 1100px) {
  .modebar-container {display: none !important;}
}

/* ---------- phones */
@media (max-width: 640px) {
  html {font-size: 17px !important;}
  [data-testid="stMainBlockContainer"] {padding: 3.25rem .85rem 3rem;}
  h1 {font-size: 1.8rem !important; padding-bottom: .25rem !important;}
  div[class*="st-key-card_"] {padding: 14px 12px 8px; border-radius: 10px;}
  .ew-hero {font-size: 3.1rem;}
  .ew-tiles {grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; grid-auto-flow: row dense;}
  .ew-tile {padding: 12px 12px 14px; border-radius: 10px;}
  .ew-tile.wide {grid-column: 1 / -1;}
  .st-key-month_wide {display: none;}
  .st-key-month_tall {display: block;}
  [data-testid="stMainBlockContainer"] {padding-left: .75rem !important; padding-right: .75rem !important;}
  .ew-value {font-size: 1.6rem;}
  .ew-label, .ew-sub {font-size: .9rem;}
  [data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] {min-height: 2.9rem;}
  .ew-legend {font-size: .9rem; gap: 6px 8px;}
  .ew-story {font-size: .95rem;}
  .ew-yt th, .ew-yt td {padding-left: 4px; padding-right: 4px; font-size: .9rem;}
  .ew-yt th {font-size: .75rem;}
}
/* ---------- tablets and laptops: Streamlit's 5rem side padding wastes room the charts need */
@media (min-width: 641px) and (max-width: 1440px) {
  [data-testid="stMainBlockContainer"] {padding-left: 1.5rem; padding-right: 1.5rem;}
}
@media (min-width: 641px) and (max-width: 1100px) {
  .ew-tiles {grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));}   /* 3 + 2, not 4 + 1 */
}
</style>"""


def html_block(s):
    st.markdown(s, unsafe_allow_html=True)


def card(key):
    """A rounded panel (styled by CSS through its key)."""
    return st.container(key="card_" + re.sub(r"\W+", "_", key.lower()))


def side_by_side(spec, key, **kw):
    """st.columns inside a keyed container, so CSS can stack the pair when it has under ~410px each."""
    with st.container(key="row_" + key):
        return st.columns(spec, **kw)


CHART_FONT = 15   # px; Plotly's default of 12 is hard to read
# No drag-to-zoom: on a touch screen it swallows the swipe, so a finger that lands on a chart can't
# scroll the page. Tap still shows the hover values.
PLOT_CONFIG = {"displaylogo": False, "scrollZoom": False, "doubleClick": False}


def style(fig, height=340, legend=True, bargap=0.3):
    fig.update_layout(height=height, margin=dict(l=4, r=4, t=8, b=4), bargap=bargap, barcornerradius=4,
                      font=dict(size=CHART_FONT), showlegend=legend, dragmode=False,
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None, font=dict(size=CHART_FONT)),
                      hoverlabel=dict(namelength=-1, font=dict(size=CHART_FONT)), xaxis_title=None, yaxis_title=None,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickformat=",", tickfont=dict(size=CHART_FONT - 1), fixedrange=True)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickformat=",", tickfont=dict(size=CHART_FONT - 1), fixedrange=True)
    return fig


def chart(title, fig, data=None, caption=None, key=None):
    with card(key or title):
        html_block(f'<p class="ew-title">{html.escape(title)}</p>')
        if caption:
            st.caption(caption)
        st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        if data is not None:
            with st.expander("Show table"):
                st.dataframe(data, hide_index=True, width="stretch")


def legend_html(rows, note=None):
    """rows: (name, colour, percent). Text stays in the text colour; the swatch carries identity."""
    cells = "".join(f'<span class="ew-sw" style="background:{c}"></span><span>{html.escape(n)}</span>'
                    f'<span class="ew-pct">{p:.1f}%</span>' for n, c, p in rows)
    extra = f'<div class="ew-sub" style="margin-top:12px">{html.escape(note)}</div>' if note else ""
    return f'<div style="padding-bottom:12px"><div class="ew-legend">{cells}</div>{extra}</div>'


def fold_small(s):
    """Sort by size; fold types under 1% into 'Smaller types' (when there are two or more of them)."""
    s = s[s > 0].sort_values(ascending=False)
    pct = 100 * s / s.sum()
    note = None
    small = s[pct < 1]
    if len(small) >= 2:
        note = "Smaller types: " + ", ".join(f"{k} {int(v):,}" for k, v in small.items())
        s = pd.concat([s[pct >= 1], pd.Series({"Smaller types": small.sum()})])
        pct = 100 * s / s.sum()
    return s, pct, note


def share_bar_html(s, cmap):
    """Shares as one stacked bar plus the legend: HTML only, so it shows instantly."""
    s, pct, note = fold_small(s)
    colors = [cmap.get(k, OTHER) for k in s.index]
    bar = "".join(f'<span style="width:{p:.2f}%;background:{c}" title="{html.escape(n)}: {p:.1f}%"></span>'
                  for n, c, p in zip(s.index, colors, pct))
    return f'<div class="ew-bar">{bar}</div>' + legend_html(zip(s.index, colors, pct), note)


def year_table(summ, last):
    """Devices, organisations and deliveries per fiscal year, with a bar for scale. HTML only."""
    top = max(int(summ.devices_delivered.max()), 1)
    body = ""
    for r in summ.itertuples():
        so_far = "" if r.is_complete else f"<small>so far, to {day_mon(last)}</small>"
        colour = SERIES[0] if r.is_complete else PARTIAL
        body += (f"<tr><td>FY{r.fiscal_year}{so_far}</td>"
                 f'<td class="dev"><span>{int(r.devices_delivered):,}</span>'
                 f'<i style="width:{100 * r.devices_delivered / top:.1f}%;background:{colour}"></i></td>'
                 f"<td>{int(r.organizations):,}</td><td>{int(r.deliveries):,}</td></tr>")
    with card("byyear"):
        html_block('<p class="ew-title">Each fiscal year</p><table class="ew-yt"><thead><tr><th>Year</th><th>Devices</th>'
                   f"<th>Organisations</th><th>Deliveries</th></tr></thead><tbody>{body}</tbody></table>")


def share_donut(s, cmap, center, sub, key, height=190):
    """Donut of devices by organisation type, with a legend beside it. Types under 1% fold into 'Smaller types'."""
    s, pct, note = fold_small(s)
    colors = [cmap.get(k, OTHER) for k in s.index]
    fig = go.Figure(go.Pie(labels=list(s.index), values=list(s.values), hole=0.7, sort=False, direction="clockwise",
                           marker=dict(colors=colors, line=dict(color=SURFACE, width=2)), textinfo="none",
                           hovertemplate="%{label}<br>%{value:,} devices · %{percent:.1%}<extra></extra>"))
    fig.update_layout(hoverlabel=dict(font=dict(size=CHART_FONT)))
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0), showlegend=False,
                      paper_bgcolor="rgba(0,0,0,0)",
                      annotations=[dict(text=center, x=0.5, y=0.56, showarrow=False, font=dict(size=24, color=TEXT)),
                                   dict(text=sub, x=0.5, y=0.41, showarrow=False, font=dict(size=14, color=MUTED))])
    with st.container(key="pair_" + key):      # CSS puts the legend under the donut when space is short
        a, b = st.columns([1, 1.4], vertical_alignment="center")
    a.plotly_chart(fig, width="stretch", config={**PLOT_CONFIG, "displayModeBar": False}, key=key)
    with b:
        html_block(legend_html(zip(s.index, colors, pct), note))


def category_colors():
    cats = names("SELECT name FROM org_categories ORDER BY sort_order")
    return cats, {c: SERIES[i % len(SERIES)] for i, c in enumerate(cats)}


def fy_cutoff(start, last):
    """Same month/day as `last`, inside the fiscal year that starts on `start`."""
    y = start.year + (1 if last.month < 7 else 0)
    day = min(last.day, 28) if last.month == 2 else last.day
    return pd.Timestamp(y, last.month, day)


def day_mon(t):
    return f"{t.day} {t:%b}"


def short_fy(f):
    """'2024-25' -> 'FY24-25'"""
    return f"FY{f[2:4]}-{f[-2:]}"


def plural(category):
    return {"Private Sector": "Private-sector organisations"}.get(category, category + "s")


def pct_change(v, base):
    return f"{100 * (v - base) / base:+.1f}%" if base else "n/a"


def num(x):
    return f"{x:,.0f}" if float(x).is_integer() else f"{x:,.1f}"


LARGE = 1000   # a single delivery this big is an outlier: most are under 100 devices


def data_notes():
    """Known gaps and differences in the data, shown on the overview rather than only on the Checks page."""
    notes = []
    for r in Q("SELECT fiscal_year, COUNT(*) n FROM v_deliveries WHERE delivery_date IS NULL GROUP BY 1").itertuples():
        notes.append(f"<b>FY{r.fiscal_year} has no delivery dates</b> ({r.n} deliveries), so it is left out of the "
                     "like-for-like, cumulative, monthly and seasonal views.")
    mm = Q("""SELECT COUNT(*) AS n, COALESCE(SUM(ABS(diff)), 0) AS a FROM (
                SELECT c.delivered_qty - SUM(ci.quantity) AS diff FROM collections c
                JOIN collection_items ci ON ci.collection_id = c.collection_id GROUP BY c.collection_id, c.delivered_qty
                HAVING c.delivered_qty - SUM(ci.quantity) <> 0) x""").iloc[0]
    if mm.n:
        notes.append(f"<b>{int(mm.n)} collections</b> have device breakdowns that don't add up to their delivered totals "
                     f"({int(mm.a):,} items in all), so device-type figures differ slightly from totals.")
    summ, _ = yearly_totals()
    shown, listed = int(summ.devices_delivered.sum()), int(summ.from_deliveries.sum())
    if shown != listed:
        notes.append(f"<b>Yearly totals follow the printed Grand Summary</b> ({shown:,} devices). The delivery lists add up to "
                     f"{listed:,}, so pages built from single deliveries can differ slightly.")
    multi = int(Q("SELECT COUNT(*) FROM (SELECT organization FROM v_deliveries GROUP BY organization HAVING COUNT(DISTINCT category) > 1) x").iloc[0, 0])
    if multi:
        notes.append(f"<b>{multi} organisations</b> are recorded under more than one organisation type, which shifts the type shares.")
    if not notes:
        return
    with card("notes"):
        html_block('<div class="ew-notes-h"><span class="material-symbols-rounded">info</span>Data notes</div><ul class="ew-notes">'
                   + "".join(f"<li>{n}</li>" for n in notes) + "</ul>")
        st.page_link(PAGES["Records"][0], label="See the details in Checks & history", icon=":material/arrow_forward:")


def latest_deliveries(n=6):
    """The most recent deliveries, so a new batch of records is visible on the overview straight away."""
    t = Q(f"""SELECT delivery_date, organization, site, category, quantity, fiscal_year FROM v_deliveries
              WHERE delivery_date IS NOT NULL ORDER BY delivery_date DESC, delivery_id DESC LIMIT {int(n)}""")
    if t.empty:
        return
    rows = ""
    for r in t.itertuples():
        who = r.organization + (f" ({r.site})" if isinstance(r.site, str) and r.site else "")
        when = pd.Timestamp(r.delivery_date)
        rows += (f'<li><span class="who">{html.escape(who)}</span><span class="qty">{int(r.quantity):,}</span>'
                 f'<span class="meta">{when.day} {when:%b %Y} · {html.escape(r.category)} · FY{r.fiscal_year}</span></li>')
    with card("latest"):
        html_block('<p class="ew-title">Latest deliveries</p><div class="ew-sub">Organisation and devices delivered, newest first</div>'
                   f'<ul class="ew-list">{rows}</ul>')
        st.page_link(PAGES["View"][2], label="All deliveries", icon=":material/arrow_forward:")


def org_flow(summ, last, row):
    """New, returning and lapsed organisations per fiscal year, plus who to follow up."""
    # one row per year and organisation: devices, last delivery, and the type recorded on that last delivery
    # (two deliveries on that same last day: the earlier-recorded one, as SQLite's MAX() picked before the migration)
    raw = Q("SELECT fiscal_year, organization, category, quantity, delivery_date FROM v_deliveries ORDER BY delivery_id")
    og = (raw.sort_values("delivery_date", ascending=False, na_position="last", kind="stable")
             .groupby(["fiscal_year", "organization"], as_index=False, sort=True)
             .agg(category=("category", "first"), q=("quantity", "sum"), last=("delivery_date", "max")))
    years = list(summ.fiscal_year)
    sets = {f: set(og[og.fiscal_year == f].organization) for f in years}
    rows, seen = [], set()
    for i, f in enumerate(years):
        s = sets[f]
        lapsed = sets[years[i - 1]] - s if i else set()
        rows.append({"fy": f, "Returning": len(s & seen), "New": len(s - seen), "Lapsed": -len(lapsed)})
        seen |= s
    fl = pd.DataFrame(rows)
    partial = {f: not row.loc[f, "is_complete"] for f in years}
    xl = {f: short_fy(f) + (f"<br>to {day_mon(last)}" if partial[f] else "") for f in years}
    fl["x"] = fl.fy.map(xl)

    c1, c2 = side_by_side([5, 4], "flow")
    with c1, card("flow"):
        html_block('<p class="ew-title">Organisations each year: new, returning and lapsed</p>')
        st.caption("Returning = delivered in an earlier year too. Lapsed = delivered the year before but not this year "
                   "(for the current year: not yet).")
        colors = {"Returning": BLUES[5], "New": BLUES[2], "Lapsed": OTHER}
        fig = go.Figure()
        for k in ["Returning", "New", "Lapsed"]:
            fig.add_bar(x=fl.x, y=fl[k], name=k, marker=dict(color=colors[k], line=dict(color=SURFACE, width=2)),
                        customdata=fl[k].abs(), hovertemplate=f"{k}: %{{customdata}} organisations<extra></extra>")
        fig.update_layout(barmode="relative", hovermode="x unified")
        style(fig, 360, bargap=0.45)
        fig.update_yaxes(zeroline=True, zerolinecolor=MUTED, zerolinewidth=1)
        # lapsed bars hang below zero, but they are still counts: label both sides as positive numbers
        reach = max(int((fl.Returning + fl.New).max()), int(-fl.Lapsed.min()), 1)
        mag = 10 ** max(len(str(reach // 4)) - 1, 0)             # a round step giving about 4 ticks a side
        step = next(m * mag for m in (1, 2, 5, 10) if reach / (m * mag) <= 4)
        ticks = range(-step * (-fl.Lapsed.min() // step + 1), step * (reach // step + 2), step)
        fig.update_yaxes(tickvals=list(ticks), ticktext=[f"{abs(t):,}" for t in ticks])
        st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        once = int((og.groupby("organization").fiscal_year.nunique() == 1).sum())
        n_all = og.organization.nunique()
        full = [f for f in years if not partial[f]]
        story = f"{once} of {n_all} organisations have delivered in only one year."
        if len(full) >= 2:
            a, b = full[-2], full[-1]
            story += f" {len(sets[a] & sets[b])} of the {len(sets[a])} that delivered in FY{a} came back in FY{b}."
            tot = og.groupby(["fiscal_year", "organization"]).q.sum()
            t5 = {f: 100 * tot[f].nlargest(5).sum() / tot[f].sum() for f in (years[0], b)}
            if years[0] != b:
                story += (f" The five biggest suppliers gave {t5[b]:.0f}% of FY{b} devices, down from {t5[years[0]]:.0f}% "
                          f"in FY{years[0]}: the base is broadening.")
        html_block(f'<div class="ew-story">{html.escape(story)}</div>')
        with st.expander("Show table"):
            st.dataframe(fl.assign(Lapsed=fl.Lapsed.abs(), fy="FY" + fl.fy)[["fy", "Returning", "New", "Lapsed"]]
                         .rename(columns={"fy": "Fiscal year"}), hide_index=True, width="stretch")

    with c2, card("follow"):
        # compare the current year with the last one; if the latest year is complete, compare the last two
        a, b = (years[-2], years[-1]) if len(years) > 1 else (None, None)
        if a is None:
            return
        gone = og[(og.fiscal_year == a) & og.organization.isin(sets[a] - sets[b])].sort_values("q", ascending=False)
        when = "yet " if partial[b] else ""
        html_block(f'<p class="ew-title">To follow up: delivered in FY{a}, not {when}in FY{b}</p>')
        st.caption(f"{len(gone)} organisations, {int(gone.q.sum()):,} devices between them in FY{a}. Largest first.")
        t = gone.rename(columns={"organization": "Organisation", "category": "Type", "q": f"Devices FY{a}",
                                 "last": "Last delivery"})[["Organisation", f"Devices FY{a}", "Last delivery", "Type"]]
        t["Last delivery"] = t["Last delivery"].fillna("")
        # the ten largest as a list that wraps on any screen; the full list in a table below
        rows = ""
        for r in t.head(10).itertuples(index=False):
            last_ = pd.Timestamp(r[2]) if r[2] else None
            rows += (f'<li><span class="who">{html.escape(r[0])}</span><span class="qty">{int(r[1]):,}</span>'
                     f'<span class="meta">{html.escape(r[3])}' + (f" · last delivery {last_.day} {last_:%b %Y}" if last_ is not None else "")
                     + "</span></li>")
        html_block(f'<ul class="ew-list">{rows}</ul>')
        with st.expander(f"All {len(t)} organisations" if len(t) > 10 else "Show table"):
            st.dataframe(t, hide_index=True, width="stretch", height=min(36 * len(t) + 40, 400),
                         column_config={"Organisation": st.column_config.TextColumn(width="medium"),
                                        f"Devices FY{a}": st.column_config.NumberColumn("Devices", format="localized", width="small")})
        st.download_button("Download list (CSV)", t.to_csv(index=False).encode("utf-8"), f"follow_up_FY{b}.csv", "text/csv")


def outlook(d, dated_fys, ytd, row, cur, last):
    """Seasonality (share of each year by month) and a simple projection for the year in progress."""
    done = [f for f in dated_fys if row.loc[f, "is_complete"]]
    if len(done) < 2:
        return
    dd = d[d.fiscal_year.isin(done)].copy()
    dd["fm"] = (dd.date.dt.month + 5) % 12 + 1
    sh = (dd.groupby(["fiscal_year", "fm"]).quantity.sum().unstack().reindex(columns=range(1, 13)).fillna(0))
    sh = 100 * sh.div(sh.sum(axis=1), axis=0)
    c1, c2 = side_by_side([5, 4], "season")
    with c1, card("season"):
        html_block('<p class="ew-title">When in the year devices arrive</p>')
        st.caption(f"Each month's share of the year's devices, FY{done[0]} to FY{done[-1]}. Bar = average; line = lowest to highest year.")
        mean, lo, hi = sh.mean(), sh.min(), sh.max()
        fig = go.Figure(go.Bar(x=MON, y=mean.values, marker=dict(color=SERIES[0]),
                               error_y=dict(type="data", symmetric=False, array=(hi - mean).values, arrayminus=(mean - lo).values,
                                            color=MUTED, thickness=1.5, width=4),
                               customdata=list(zip(lo.values, hi.values)),
                               hovertemplate="%{x}: %{y:.1f}% on average (%{customdata[0]:.0f} to %{customdata[1]:.0f}%)<extra></extra>"))
        style(fig, 320, legend=False, bargap=0.35)
        fig.update_yaxes(ticksuffix="%", tickformat=".0f")
        fig.update_xaxes(tickangle=0, tickfont=dict(size=CHART_FONT - 3))
        st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        q4 = sh[[10, 11, 12]].sum(axis=1)
        html_block(f'<div class="ew-story">April to June brought {q4.min():.0f} to {q4.max():.0f}% of each year\'s devices, '
                   f'and June alone up to {sh[12].max():.0f}%: plan collection and storage capacity for the year end.</div>')
        with st.expander("Show table"):
            st.dataframe(sh.round(1).set_axis(MON, axis=1).rename(index=lambda f: "FY" + f).reset_index()
                         .rename(columns={"fiscal_year": "Fiscal year"}), hide_index=True, width="stretch")

    with c2, card("outlook"):
        if cur not in row.index or row.loc[cur, "is_complete"]:
            return
        rest = {f: int(row.loc[f, "from_deliveries"]) - ytd[f] for f in done}
        mid = ytd[cur] + sum(rest.values()) / len(rest)
        lo_, hi_ = ytd[cur] + min(rest.values()), ytd[cur] + max(rest.values())
        html_block(f'<p class="ew-title">FY{cur} outlook</p>'
                   f'<div class="ew-label">If the rest of the year goes like the last {len(done)}</div>'
                   f'<div class="ew-value">about {round(mid, -2):,.0f}</div>'
                   f'<div class="ew-sub">likely range {round(lo_, -2):,.0f} to {round(hi_, -2):,.0f} devices</div>')
        html_block('<div class="ew-sub" style="margin-top:14px; padding-bottom:12px">'
                   f'So far: {ytd[cur]:,} by {day_mon(last)}. After {day_mon(last)}, past years received '
                   + ", ".join(f"{v:,} (FY{f})" for f, v in rest.items()) +
                   '. The projection adds that range to this year\'s total so far. It assumes no unusually large '
                   'deliveries, and can be off by a few thousand.</div>')


# ================================================================== pages: view
def yearly_totals():
    """Devices per fiscal year, and per year and organisation type, as the printed Grand Summary gives them.

    Complete years use the printed figures (reported_summary); the year in progress uses the database, so new
    deliveries count straight away. `from_deliveries` keeps the sum of the delivery list for within-year sums."""
    summ = Q("SELECT fiscal_year, is_complete, devices_delivered, organizations, deliveries FROM v_fy_summary ORDER BY fiscal_year")
    g = Q("SELECT fiscal_year, category, devices_delivered, organizations FROM v_fy_category")
    printed = Q("""SELECT r.fiscal_year, r.category, r.grand_summary_qty AS printed FROM v_reconciliation r
                   JOIN fiscal_years fy ON fy.label = r.fiscal_year
                   WHERE fy.is_complete = TRUE AND r.grand_summary_qty IS NOT NULL""")
    summ["from_deliveries"] = summ.devices_delivered
    if len(printed):
        g = g.merge(printed, on=["fiscal_year", "category"], how="left")
        g["devices_delivered"] = g.printed.fillna(g.devices_delivered).astype(int)
        g = g.drop(columns="printed")
        by_year = printed.groupby("fiscal_year").printed.sum()
        summ["devices_delivered"] = summ.fiscal_year.map(by_year).fillna(summ.devices_delivered).astype(int)
    return summ, g


def base():
    """Figures both the Overview and the Charts page need. The queries are cached, so this is quick."""
    fys = Q("SELECT label, start_date, is_complete FROM fiscal_years ORDER BY fy_id")
    summ, g = yearly_totals()
    if summ.empty:
        st.info("No collections in the database yet."); st.stop()
    d = Q("SELECT fiscal_year, delivery_date, organization, quantity FROM v_deliveries WHERE delivery_date IS NOT NULL")
    d["date"] = pd.to_datetime(d.delivery_date)
    last = d.date.max()
    start = {r.label: pd.Timestamp(r.start_date) for r in fys.itertuples()}
    cur = ew.fy_of(last.date().isoformat())
    dated_fys = [f for f in summ.fiscal_year if f in set(d.fiscal_year)]
    ytd = {f: int(d[(d.fiscal_year == f) & (d.date <= fy_cutoff(start[f], last))].quantity.sum()) for f in dated_fys}
    cats, cmap = category_colors()
    g["share"] = 100 * g.devices_delivered / g.groupby("fiscal_year").devices_delivered.transform("sum")
    full = summ[summ.is_complete == 1].fiscal_year.tolist()
    first, latest = summ.fiscal_year.iloc[0], summ.fiscal_year.iloc[-1]
    return SimpleNamespace(
        summ=summ, d=d, last=last, start=start, cur=cur, dated_fys=dated_fys, ytd=ytd,
        prev=dated_fys[dated_fys.index(cur) - 1] if cur in dated_fys and dated_fys.index(cur) > 0 else None,
        cut_label=f"1 Jul to {day_mon(last)}", cats=cats, cmap=cmap, g=g, row=summ.set_index("fiscal_year"),
        first=first, latest=latest, full=full,
        L=full[-1] if full else latest,                    # last full year (or the only year there is)
        total=int(summ.devices_delivered.sum()))


def page_overview():
    b = base()
    summ, d, last, start, cur, dated_fys, ytd, prev, cut_label = (b.summ, b.d, b.last, b.start, b.cur, b.dated_fys,
                                                                   b.ytd, b.prev, b.cut_label)
    cats, cmap, g, row, first, latest, full, L, total = b.cats, b.cmap, b.g, b.row, b.first, b.latest, b.full, b.L, b.total

    n_orgs = int(Q("SELECT COUNT(DISTINCT organization) FROM v_deliveries").iloc[0, 0])
    html_block('<div class="ew-head"><div class="ew-kicker">Overview</div>'
               '<h1 class="ew-h1">E-waste collections at <span class="ew-accent">ICT Authority</span></h1>'
               f'<p class="ew-lede">Devices delivered by {n_orgs:,} organisations since FY{summ.fiscal_year.iloc[0]} · '
               f'last delivery {last.day} {last:%b %Y}</p></div>')

    # ---- hero: all-years total and its mix
    with card("hero"):
        a, c = st.columns([1.3, 1], vertical_alignment="center")
        upto = "" if row.loc[latest, "is_complete"] else f" (to {day_mon(last)})"
        span = f"FY{first} to FY{latest}" if first != latest else f"FY{first}"
        # the delivered totals count a toner cartridge the same as a server; the itemised breakdowns can split them
        it = Q("SELECT SUM(quantity) n, SUM(CASE WHEN is_consumable = TRUE THEN quantity ELSE 0 END) c FROM v_items").iloc[0]
        split = ""
        if it.n and it.c:
            con_pct = round(100 * it.c / it.n)      # shares, not counts: the breakdowns don't add up exactly to the total
            split = (f'<div class="ew-split"><b>About {100 - con_pct}% core devices</b> and {con_pct}% consumables '
                     f'(toner, batteries, cables, media), based on the device breakdowns.</div>')
        a.markdown(f'<div class="ew-label">Devices collected, all years</div><div class="ew-hero">{total:,}</div>'
                   f'<div class="ew-sub">{len(summ)} fiscal years, {span}{upto} · {int(summ.deliveries.sum()):,} deliveries</div>{split}',
                   unsafe_allow_html=True)
        with c:   # plain HTML, not a chart: the overview opens without loading any charts
            html_block('<div class="ew-label" style="margin-bottom:8px">By type of organisation, all years</div>'
                       + share_bar_html(g.groupby("category").devices_delivered.sum(), cmap))

    # ---- headline tiles
    tiles = []
    if full:
        v = int(row.loc[L, "devices_delivered"])
        sub = f"FY{L}" + (f": {pct_change(v, int(row.loc[full[-2], 'devices_delivered']))} on FY{full[-2]}" if len(full) > 1 else "")
        tiles.append(("Last full year", f"{v:,}", sub))
    if cur in row.index and not row.loc[cur, "is_complete"]:
        v = int(row.loc[cur, "devices_delivered"])
        sub = (f"{pct_change(ytd.get(cur, v), ytd[prev])} on the {ytd[prev]:,} delivered by this date in FY{prev}"
               if prev else f"FY{cur}, to {day_mon(last)}")
        if prev:
            # a few very large deliveries can make a year-to-date % meaningless; say how much they carry
            big = d[(d.fiscal_year == cur) & (d.quantity >= LARGE)]
            if len(big):
                big_prev = d[(d.fiscal_year == prev) & (d.date <= fy_cutoff(start[prev], last)) & (d.quantity >= LARGE)].quantity.sum()
                ex_cur, ex_prev = ytd[cur] - int(big.quantity.sum()), ytd[prev] - int(big_prev)
                n = len(big)
                sub += (f". {'One delivery' if n == 1 else f'{n} deliveries'} of {LARGE:,}+ make{'s' if n == 1 else ''} up "
                        f"{100 * big.quantity.sum() / ytd[cur]:.0f}% of it; without {'it' if n == 1 else 'them'}: {pct_change(ex_cur, ex_prev)}")
        tiles.append(("Latest year so far", f"{v:,}", sub))
    orgs = row.organizations.astype(int)
    tiles.append(("Organisations", f"{orgs[L]:,}",
                  f"delivering in FY{L}" + (f", from {orgs[first]:,} in FY{first}" if first != L else "")))
    med = Q("SELECT fiscal_year, quantity FROM v_deliveries").groupby("fiscal_year").quantity.median()
    if L in med.index:
        tiles.append(("Median delivery", num(med[L]),
                      f"devices per delivery in FY{L}" + (f", from {num(med[first])} in FY{first}" if first != L and first in med.index else "")))
    ld = d[d.date == last]
    who = (f"{int(ld.quantity.sum()):,} devices from {ld.organization.iloc[0]}" if len(ld) == 1
           else f"{len(ld)} deliveries, {int(ld.quantity.sum()):,} devices")
    tiles.append(("Last delivery", day_mon(last), f"{last.year} · {who}"))
    # on a phone the tiles sit two to a row; one with a long explanation takes a whole row, and if that leaves
    # the half-width tiles an odd number, the last of them takes a whole row too, so no row has a gap
    wide = [len(s) > 70 for _, _, s in tiles]
    halves = [i for i, w in enumerate(wide) if not w]
    if len(halves) % 2:
        wide[halves[-1]] = True
    html_block('<div class="ew-tiles">' + "".join(
        f'<div class="ew-tile{" wide" if w else ""}"><div class="ew-label">{t}</div><div class="ew-value">{v}</div>'
        f'<div class="ew-sub">{html.escape(s)}</div></div>' for (t, v, s), w in zip(tiles, wide)) + "</div>")

    data_notes()
    year_table(summ, last)
    latest_deliveries()
    with card("more"):
        html_block('<p class="ew-title">Charts</p><div class="ew-sub" style="margin-bottom:6px">Trends by year and '
                   'organisation type, new and lapsed organisations, the yearly pattern and outlook, month by month, '
                   'device mix and the top organisations.</div>')
        st.page_link(PAGES["View"][1], label="Open the charts", icon=":material/bar_chart:")


def page_charts():
    b = base()
    summ, d, last, start, cur, dated_fys, ytd, prev, cut_label = (b.summ, b.d, b.last, b.start, b.cur, b.dated_fys,
                                                                   b.ytd, b.prev, b.cut_label)
    cats, cmap, g, row, first, latest, full, L, total = b.cats, b.cmap, b.g, b.row, b.first, b.latest, b.full, b.L, b.total
    html_block('<div class="ew-head"><div class="ew-kicker">Charts</div>'
               '<h1 class="ew-h1">Trends and breakdowns</h1>'
               f'<p class="ew-lede">Devices delivered, FY{first} to FY{latest} · last delivery {last.day} {last:%b %Y}</p></div>')
    theme_sync()      # only this page draws charts, so only it needs the chart colours checked

    # ---- devices each year, by organisation type
    with card("years"):
        html_block('<p class="ew-title">Devices delivered each year, by type of organisation</p>')
        st.caption("Each column is one fiscal year." + ("" if row.loc[latest, "is_complete"] else " The last column covers the year so far."))
        mode = st.segmented_control("Measure", ["Devices", "Share of year"], default="Devices",
                                    key="years_mode", label_visibility="collapsed") or "Devices"
        a, b = side_by_side([5, 4], "years", gap="large")
        with a:
            xl = {f: short_fy(f) + ("" if row.loc[f, "is_complete"] else f"<br>to {day_mon(last)}") for f in summ.fiscal_year}
            g["x"] = g.fiscal_year.map(xl)
            share = mode == "Share of year"
            fig = px.bar(g, x="x", y="share" if share else "devices_delivered", color="category",
                         category_orders={"category": cats, "x": list(xl.values())}, color_discrete_map=cmap,
                         custom_data=["devices_delivered", "share", "organizations"])
            fig.update_traces(marker_line_color=SURFACE, marker_line_width=2,
                              hovertemplate="%{fullData.name}: %{customdata[0]:,} devices · %{customdata[1]:.1f}%"
                                            " · %{customdata[2]} org.<extra></extra>")
            fig.update_layout(hovermode="x unified")
            style(fig, 420, bargap=0.55)
            if share:
                fig.update_yaxes(ticksuffix="%", range=[0, 100])
            else:
                top = int(summ.devices_delivered.max())
                fig.update_yaxes(range=[0, top * 1.12])
                for f in summ.fiscal_year:
                    fig.add_annotation(x=xl[f], y=int(row.loc[f, "devices_delivered"]), text=f"{int(row.loc[f, 'devices_delivered']):,}",
                                       showarrow=False, yshift=12, font=dict(size=14, color=TEXT))
            st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        with b:
            html_block(f'<div class="ew-sub" style="margin:8px 0 4px">Share of devices in FY{L}, by organisation type</div>')
            gl = g[g.fiscal_year == L].set_index("category").devices_delivered
            share_donut(gl, cmap, f"{int(gl.sum()):,}", f"FY{L}", key="donut_fy")
            sh = g.pivot_table(index="category", columns="fiscal_year", values="share", fill_value=0)
            if first != L:
                t = sh[L].sort_values(ascending=False).index[:2]
                story = (f"{plural(t[0])} supplied {sh.loc[t[0], first]:.1f}% of devices in FY{first} "
                         f"and {sh.loc[t[0], L]:.1f}% in FY{L}.")
                if len(t) > 1:
                    story += f" {plural(t[1])} went from {sh.loc[t[1], first]:.1f}% to {sh.loc[t[1], L]:.1f}% over the same years."
                html_block(f'<div class="ew-story">{html.escape(story)}</div>')
            html_block('<div class="ew-sub">Use <b>Share of year</b> to compare the mix without the effect of volume. '
                       "Tap or hover a column for each type's devices and share.</div>")
        with st.expander("Show table"):
            t = g.pivot_table(index="category", columns="fiscal_year", values="devices_delivered", fill_value=0)
            st.dataframe(t.reindex([c for c in cats if c in t.index]).rename(columns=lambda f: "FY" + f).reset_index(),
                         hide_index=True, width="stretch")

    org_flow(summ, last, row)
    outlook(d, dated_fys, ytd, row, cur, last)

    c1, c2 = side_by_side(2, "pace")
    # ---- like-for-like
    with c1:
        l = pd.DataFrame({"fy": dated_fys, "units": [ytd[f] for f in dated_fys]})
        l["label"] = "FY" + l.fy
        fig = px.bar(l, x="label", y="units", text="units", color_discrete_sequence=[SERIES[0]])
        fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                          marker_color=[PARTIAL if f == cur else SERIES[0] for f in l.fy],
                          hovertemplate="%{x}, " + cut_label + "<br>%{y:,} devices<extra></extra>")
        fig.update_yaxes(range=[0, l.units.max() * 1.15])
        done = [f for f in dated_fys if row.loc[f, "is_complete"]]
        shares = [100 * ytd[f] / row.loc[f, "from_deliveries"] for f in done]
        note = (f" Only {min(shares):.0f} to {max(shares):.0f}% of a full year had usually arrived by {day_mon(last)}, "
                "so early-year comparisons swing a lot." if shares else "")
        undated = [f for f in summ.fiscal_year if f not in dated_fys]
        note = (f"FY{', FY'.join(undated)} has no delivery dates, so it can't be compared within the year." if undated else "") + note
        chart(f"Like-for-like: {cut_label} each year", style(fig, 380, legend=False), l[["label", "units"]],
              caption=note.strip() or None, key="lfl")

    # ---- pace
    with c2:
        rows = []
        for f in dated_fys:
            x = d[d.fiscal_year == f].groupby("date").quantity.sum().sort_index().cumsum()
            rows.append({"fy": "FY" + f, "day": 0, "date": start[f], "cum": 0})
            rows += [{"fy": "FY" + f, "day": (t - start[f]).days, "date": t, "cum": int(v)} for t, v in x.items()]
        p = pd.DataFrame(rows)
        fig = px.line(p, x="day", y="cum", color="fy", line_shape="hv", custom_data=["date"],
                      color_discrete_sequence=SERIES)
        fig.update_traces(line_width=2, hovertemplate="%{customdata[0]|%d %b %Y}<br>%{y:,} devices so far<extra>%{fullData.name}</extra>")
        fig.update_xaxes(tickvals=[0, 31, 62, 92, 123, 153, 184, 215, 243, 274, 304, 335],
                         ticktext=[m if i % 2 == 0 else "" for i, m in enumerate(MON)], range=[0, 365],
                         ticks="outside", ticklen=4, tickcolor=GRID, tickangle=0)
        fig.update_layout(hovermode="x unified")
        if cur in start and not row.loc[cur, "is_complete"]:
            fig.add_vline(x=(last - start[cur]).days, line_dash="dot", line_color=MUTED, line_width=1.5,
                          annotation_text=f"Last delivery ({day_mon(last)})", annotation_position="top left",
                          annotation_font=dict(size=CHART_FONT - 2, color=MUTED))
        undated = [f for f in summ.fiscal_year if f not in dated_fys]
        chart("Cumulative devices through the fiscal year", style(fig, 380),
              p.assign(date=p.date.dt.date)[["fy", "date", "cum"]].rename(columns={"cum": "devices so far"}),
              caption=(f"FY{', FY'.join(undated)} isn't shown: it has no delivery dates. " if undated else "")
              + "Each step is a delivery day; steep steps are large deliveries.", key="cumulative")

    # ---- monthly heatmap
    d["fm"] = (d.date.dt.month + 5) % 12 + 1
    hm = d.groupby(["fiscal_year", "fm"]).quantity.sum().unstack().reindex(columns=range(1, 13)).fillna(0)
    for f in hm.index:
        if f == cur:
            for m in range(1, 13):
                cal = (m + 5) % 12 + 1
                if pd.Timestamp(start[f].year + (1 if cal < 7 else 0), cal, 1) > last:
                    hm.loc[f, m] = None
    hm = hm.iloc[::-1]
    # cap the colour scale so two or three huge months don't wash every other cell out; the cell numbers stay exact
    vals = hm.values[~pd.isna(hm.values)]
    cap = float(max(pd.Series(vals).quantile(0.9), 1)) if len(vals) else 1.0
    capped = bool(len(vals) and vals.max() > cap)
    common = dict(colorscale=BLUES, xgap=2, ygap=2, zmin=0, zmax=cap, texttemplate="%{z:,.0f}")
    # wider screens: one row per year, months across
    wide = go.Figure(go.Heatmap(z=hm.values, x=MON, y=["FY" + f for f in hm.index], textfont=dict(size=CHART_FONT - 1),
                                hovertemplate="%{y} %{x}: %{z:,.0f} devices<extra></extra>",
                                colorbar=dict(thickness=10, tickformat=","), **common))
    style(wide, 280, legend=False).update_xaxes(linecolor=SURFACE).update_yaxes(gridcolor=SURFACE)
    # phones: one column per year, months down, so every number has room without scrolling sideways
    tz = hm.iloc[::-1]
    tall = go.Figure(go.Heatmap(z=tz.values.T, x=[short_fy(f) for f in tz.index], y=MON, textfont=dict(size=CHART_FONT - 2),
                                hovertemplate="%{x} %{y}: %{z:,.0f} devices<extra></extra>",
                                colorbar=dict(orientation="h", thickness=8, len=1, y=-0.06, yanchor="top", tickformat=",", nticks=4),
                                **common))
    style(tall, 40 * 12 + 90, legend=False).update_xaxes(linecolor=SURFACE, side="top", tickangle=0)
    tall.update_yaxes(gridcolor=SURFACE, autorange="reversed")
    with card("month"):
        html_block('<p class="ew-title">Devices per month</p>')
        st.caption("Blank cells are months that haven't happened yet; 0 means a month with no deliveries."
                   + (f" Colours top out at {cap:,.0f} so a few very large months don't drown out the rest; every month "
                      f"at or above {cap:,.0f} gets the strongest shade." if capped else ""))
        with st.container(key="month_wide"):
            st.plotly_chart(wide, width="stretch", config=PLOT_CONFIG, key="month_wide_chart")
        with st.container(key="month_tall"):
            st.plotly_chart(tall, width="stretch", config=PLOT_CONFIG, key="month_tall_chart")
        with st.expander("Show table"):
            st.dataframe(hm.set_axis(MON, axis=1).reset_index(), hide_index=True, width="stretch")

    # ---- device mix and organisations
    c1, c2 = side_by_side(2, "mix")
    with c1, card("mix"):
        html_block('<p class="ew-title">What was collected</p>')
        a, b = st.columns([2, 3])
        fy_sel = a.selectbox("Fiscal year", ["All years"] + list(summ.fiscal_year[::-1]), key="mix_fy")
        core = b.toggle("Exclude consumables", value=True,
                        help="Consumables are toner and cartridges, batteries, cables and storage media.")
        w, params = ["1=1"], {}
        if fy_sel != "All years":
            w.append("fiscal_year = :fy"); params["fy"] = fy_sel
        if core:
            w.append("is_consumable = FALSE")
        by = b.radio("Show", ["Device group", "Device type (top 15)"], horizontal=True, label_visibility="collapsed")
        col = "device_group" if by == "Device group" else "device_type"
        m = Q(f"SELECT {col} AS name, SUM(quantity) AS devices FROM v_items WHERE {' AND '.join(w)} GROUP BY {col} ORDER BY devices DESC LIMIT 15", **params)
        m["share"] = 100 * m.devices / m.devices.sum() if len(m) else 0
        fig = px.bar(m[::-1], x="devices", y="name", orientation="h", text="devices", custom_data=["share"],
                     color_discrete_sequence=[SERIES[0]])
        fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                          hovertemplate="%{y}<br>%{x:,} devices (%{customdata[0]:.1f}%)<extra></extra>")
        style(fig, 440, legend=False).update_yaxes(showgrid=False)
        # every bar carries its value, so the axis numbers only crowd a narrow phone chart
        fig.update_xaxes(showgrid=True, gridcolor=GRID, showticklabels=False)
        if len(m):
            fig.update_xaxes(range=[0, m.devices.max() * 1.2])     # room for the value labels
        fig.update_layout(margin_r=48)      # ...and on a narrow phone chart, the margin takes the overflow
        st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        st.caption("Uses the itemised device counts, which differ slightly from delivered totals in a few collections.")
        with st.expander("Show table"):
            st.dataframe(m, hide_index=True, width="stretch")
    with c2, card("orgs"):
        html_block('<p class="ew-title">Top 15 organisations</p>')
        fy_o = st.selectbox("Fiscal year", ["All years"] + list(summ.fiscal_year[::-1]), key="org_fy")
        w, wp = ("", {}) if fy_o == "All years" else ("WHERE fiscal_year = :fy", {"fy": fy_o})
        # an organisation recorded under two types is shown under the one with more devices
        o = Q(f"""SELECT t.organization,
                         (SELECT category FROM v_deliveries x WHERE x.organization = t.organization {w.replace('WHERE', 'AND')}
                          GROUP BY category ORDER BY SUM(quantity) DESC, category LIMIT 1) AS category,
                         t.devices, t.deliveries, t.years
                  FROM (SELECT organization, SUM(quantity) AS devices, COUNT(*) AS deliveries,
                               COUNT(DISTINCT fiscal_year) AS years FROM v_deliveries {w}
                        GROUP BY organization) t ORDER BY t.devices DESC, t.organization LIMIT 15""", **wp)
        # long names would squeeze the bars on a phone; the full name stays in the tooltip and table
        o["label"] = [n if len(n) <= 26 else n[:24].rstrip() + "…" for n in o.organization]
        o.loc[o.label.duplicated(keep=False), "label"] = o.organization
        fig = px.bar(o[::-1], x="devices", y="label", color="category", orientation="h", text="devices",
                     color_discrete_map=cmap, category_orders={"category": cats},
                     custom_data=["organization", "deliveries", "years"])
        fig.update_traces(texttemplate="%{x:,}", textposition="outside", cliponaxis=False,
                          hovertemplate="%{customdata[0]}<br>%{x:,} devices · %{customdata[1]} deliveries"
                                        " · %{customdata[2]} year(s)<extra>%{fullData.name}</extra>")
        fig.update_yaxes(categoryorder="total ascending", showgrid=False)
        style(fig, 540).update_xaxes(showgrid=True, gridcolor=GRID, showticklabels=False)
        if len(o):
            fig.update_xaxes(range=[0, o.devices.max() * 1.2])
        fig.update_layout(margin_r=48)      # the longest bar's value label fits on a phone
        st.plotly_chart(fig, width="stretch", config=PLOT_CONFIG)
        if len(o):
            st.caption(f"These 15 gave {100 * o.devices.sum() / int(Q(f'SELECT SUM(quantity) FROM v_deliveries {w}', **wp).iloc[0, 0]):.0f}% "
                       f"of devices{'' if not w else ' in FY' + fy_o}. Tap or hover a bar for deliveries and years active.")
        with st.expander("Show table"):
            st.dataframe(o.drop(columns="label"), hide_index=True, width="stretch")


def show_collection(cid):
    c = Q("""SELECT c.collection_id, fy.label fy, o.name org, cat.name category, c.site, c.delivered_qty, c.notes, c.source_ref
             FROM collections c JOIN fiscal_years fy USING(fy_id) JOIN organizations o USING(org_id)
             JOIN org_categories cat ON cat.category_id = c.category_id WHERE c.collection_id = :cid""", cid=int(cid))
    if c.empty:
        st.warning(f"No collection {cid}."); return
    c = c.iloc[0]
    st.markdown(f"#### Collection {c.collection_id} · FY{c.fy}\n**{c.org}**" + (f" ({c.site})" if c.site else "") +
                f"  \n{c.category} · {int(c.delivered_qty):,} devices delivered · source `{c.source_ref}`" +
                (f"  \nNote: {c.notes}" if c.notes else ""))
    a, b = st.columns(2)
    a.markdown("Deliveries")
    a.dataframe(Q("SELECT delivery_id, delivery_date, date_as_recorded, quantity, date_note FROM deliveries WHERE collection_id = :cid ORDER BY delivery_date", cid=int(cid)),
                hide_index=True, width="stretch")
    items = Q("""SELECT t.name AS device_type, g.name AS device_group, ci.quantity FROM collection_items ci
                 JOIN device_types t USING(device_type_id) JOIN device_groups g ON g.group_id = t.group_id
                 WHERE ci.collection_id = :cid ORDER BY ci.quantity DESC""", cid=int(cid))
    b.markdown("Device breakdown")
    b.dataframe(items, hide_index=True, width="stretch")
    if len(items):
        s = int(items.quantity.sum())
        diff = s - int(c.delivered_qty)
        b.caption(f"Itemised {s:,} vs delivered {int(c.delivered_qty):,}" + ("" if not diff else f" (difference {diff:+,})"))


def page_deliveries():
    st.title("Deliveries")
    fys = names("SELECT label FROM fiscal_years ORDER BY fy_id DESC")
    cats, _ = category_colors()
    f = st.columns([2, 2, 3, 2])
    fy = f[0].multiselect("Fiscal year", fys)
    cat = f[1].multiselect("Organisation type", cats)
    org = f[2].text_input("Organisation or site contains")
    dates = f[3].date_input("Delivery date between", value=(), format="YYYY-MM-DD")
    w, p = ["1=1"], {}
    if fy:
        w.append(f"fiscal_year IN ({', '.join(f':fy{i}' for i in range(len(fy)))})"); p.update({f"fy{i}": v for i, v in enumerate(fy)})
    if cat:
        w.append(f"category IN ({', '.join(f':cat{i}' for i in range(len(cat)))})"); p.update({f"cat{i}": v for i, v in enumerate(cat)})
    if org:
        w.append("(lower(organization) LIKE :org OR lower(COALESCE(site, '')) LIKE :org)"); p["org"] = f"%{org.lower()}%"
    if len(dates) == 2:
        w.append("delivery_date BETWEEN :d0 AND :d1"); p.update(d0=dates[0], d1=dates[1])
    df = Q(f"""SELECT delivery_date, quantity, organization, site, category, fiscal_year, date_as_recorded, date_note, delivery_id, collection_id
               FROM v_deliveries WHERE {' AND '.join(w)} ORDER BY delivery_date IS NULL, delivery_date DESC, delivery_id DESC""", **p)
    st.caption(f"{len(df):,} deliver{'y' if len(df) == 1 else 'ies'} · {int(df.quantity.sum()):,} device{'' if df.quantity.sum() == 1 else 's'}")
    for c in ["delivery_date", "site", "date_as_recorded", "date_note"]:
        df[c] = df[c].fillna("")
    C = st.column_config
    ev = st.dataframe(df, hide_index=True, width="stretch", height=420, on_select="rerun", selection_mode="single-row",
                      column_config={"delivery_id": C.NumberColumn("Delivery", format="%d"),
                                     "collection_id": C.NumberColumn("Collection", format="%d"),
                                     "fiscal_year": "Fiscal year", "delivery_date": "Delivery date", "category": "Type",
                                     "organization": C.TextColumn("Organisation", width="medium"), "site": "Site",
                                     "quantity": C.NumberColumn("Devices", format="localized", width="small"),
                                     "date_as_recorded": "Date as written on paperwork", "date_note": "Date note"})
    st.download_button("Download as CSV", df.to_csv(index=False).encode("utf-8"), "deliveries.csv", "text/csv")
    sel = ev.selection.rows if ev and ev.selection else []
    if sel:
        show_collection(df.iloc[sel[0]].collection_id)
    else:
        st.caption("Tap or click a row to see that collection's deliveries and device breakdown.")


def page_orgs():
    st.title("Organisations")
    s = st.text_input("Search")
    df = Q("""SELECT o.name AS organization, t.devices_delivered, cat.name AS usual_category, t.first_fy, t.last_fy, t.years_active
              FROM v_org_totals t JOIN organizations o ON o.name = t.organization
              LEFT JOIN org_categories cat ON cat.category_id = o.default_category_id
              WHERE lower(o.name) LIKE :s ORDER BY t.devices_delivered DESC, o.org_id""", s=f"%{s.lower()}%")
    piv = Q("SELECT organization, fiscal_year, SUM(quantity) q FROM v_deliveries GROUP BY 1, 2")
    piv = piv.pivot_table(index="organization", columns="fiscal_year", values="q", fill_value=0)
    piv.columns = ["FY" + c for c in piv.columns]
    df = df.merge(piv, left_on="organization", right_index=True, how="left")
    st.caption(f"{len(df)} organisation{'' if len(df) == 1 else 's'}")
    C = st.column_config
    # the name column is capped so the device total stays on screen on a phone; the full name shows on tap
    cfg = {"organization": C.TextColumn("Organisation", width="medium"), "usual_category": "Usual type", "first_fy": "First year", "last_fy": "Latest year",
           "years_active": C.NumberColumn("Years active", format="%d"),
           "devices_delivered": C.NumberColumn("Devices, all years", format="localized")}
    cfg.update({c: C.NumberColumn(c, format="localized") for c in piv.columns})
    st.dataframe(df, hide_index=True, width="stretch", height=560, column_config=cfg)
    st.download_button("Download as CSV", df.to_csv(index=False).encode("utf-8"), "organisations.csv", "text/csv")


# ================================================================== pages: manage
def page_add():
    st.title("Add a delivery")
    st.caption("Deliveries are added from the Excel entry sheet, one row per delivery.")
    st.markdown("1. Download the blank entry sheet. Fill one row per delivery inside its category's block "
                "(organisation, delivery date, device counts).  \n"
                "2. Upload it here. It's checked first; nothing is written until you press **Import**.")
    if st.button("Prepare blank entry sheet"):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ewaste_entry_template.xlsx")
            ok, out = run_cli(ew.cmd_template, file=path)
            if ok:
                st.session_state["template"] = open(path, "rb").read()
            else:
                flash(False, out)
    if "template" in st.session_state:
        st.download_button("Download ewaste_entry_template.xlsx", st.session_state["template"], "ewaste_entry_template.xlsx")

    up = st.file_uploader("Filled-in entry sheet", type=["xlsx"])
    if not up:
        return
    tmpdir = os.path.join(tempfile.gettempdir(), "ewaste_uploads")
    os.makedirs(tmpdir, exist_ok=True)
    path = os.path.join(tmpdir, os.path.basename(up.name))     # file name is recorded as the source of each row
    with open(path, "wb") as f:
        f.write(up.getbuffer())
    ok, out = run_cli(ew.cmd_import, file=path, commit=False)
    st.markdown("**Check**")
    st.code(out or "(nothing to import)", language=None)
    if not ok:
        st.error("Fix the rows above in the spreadsheet and upload it again. Nothing was written.")
        return
    key = f"imported_{up.file_id}"
    if st.session_state.get(key):
        st.success(st.session_state[key]); return
    if st.button("Import these deliveries", type="primary"):
        ok, out = write(ew.cmd_import, "import", force_backup=True, file=path, commit=True)
        if ok:
            st.session_state[key] = out.splitlines()[-1]
            st.rerun()
        flash(False, out)


# ================================================================== pages: records
def page_checks():
    st.title("Checks & history")
    t1, t2, t3, t4 = st.tabs(["Integrity checks", "Change history", "Data-quality notes", "Reconciliation"])
    with t1:
        ok, out = run_cli(ew.cmd_check, limit=20)
        st.code(out, language=None)
    with t2:
        st.caption("Every change made through this site or ewaste.py.")
        st.dataframe(Q("SELECT audit_id, changed_at, table_name, row_id, action, old_values, new_values FROM audit_log ORDER BY audit_id DESC LIMIT 500"),
                     hide_index=True, width="stretch", height=520)
    with t3:
        st.caption("Judgement calls made while loading the original workbook.")
        st.dataframe(Q("SELECT issue_id, severity, topic, fy_label, detail FROM data_quality_log ORDER BY CASE severity WHEN 'action' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, issue_id"),
                     hide_index=True, width="stretch", height=520)
    with t4:
        st.caption("Database totals compared with the printed Grand Summary, per fiscal year and organisation type.")
        st.dataframe(Q("SELECT * FROM v_reconciliation ORDER BY fiscal_year, category"), hide_index=True, width="stretch", height=520)


def page_export():
    st.title("Export")
    st.markdown("**Excel workbook:** deliveries, device items and all summaries (for Excel or Power BI).")
    if st.button("Prepare Excel export"):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ewaste_export.xlsx")
            ok, out = run_cli(ew.cmd_export, file=path)
            if ok:
                st.session_state["export"] = open(path, "rb").read()
            else:
                flash(False, out)
    if "export" in st.session_state:
        st.download_button("Download ewaste_export.xlsx", st.session_state["export"], f"ewaste_export_{dt.date.today()}.xlsx")
    st.divider()
    st.markdown("**Database file:** a complete copy of the data as a SQLite file (`ewaste.db`), "
                "made fresh from the live database. Open it with DB Browser for SQLite, Python or Power BI.")
    st.download_button("Download ewaste.db", _snapshot(_version()), f"ewaste_{dt.date.today()}.db")
    b = sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))
    st.caption(f"Automatic backups: {len(b)} in `{BACKUP_DIR}`" + (f", latest {os.path.basename(b[-1])}" if b else ""))
    st.caption(f"Data source: {db.describe()}")


# ================================================================== app
try:
    _version()                    # also proves the database can be reached
except Exception as e:            # missing DATABASE_URL, wrong password, network down ...
    msg = str(e) if isinstance(e, db.ConfigError) else f"{type(e).__name__}: {getattr(e, 'orig', None) or 'see the terminal for details'}"
    st.error(f"Can't reach the database. {msg}")
    st.caption("Check DATABASE_URL in .env (or the app's Secrets), or set USE_SQLITE=1 to use the local ewaste.db.")
    st.stop()

PAGES = {
    "View": [st.Page(page_overview, title="Overview", icon=":material/space_dashboard:", default=True),
             st.Page(page_charts, title="Charts", icon=":material/bar_chart:", url_path="charts"),
             st.Page(page_deliveries, title="Deliveries", icon=":material/local_shipping:", url_path="deliveries"),
             st.Page(page_orgs, title="Organisations", icon=":material/apartment:", url_path="organisations")],
    "Manage": [st.Page(page_add, title="Add a delivery", icon=":material/add_circle:", url_path="add")],
    "Records": [st.Page(page_checks, title="Checks & history", icon=":material/fact_check:", url_path="checks"),
                st.Page(page_export, title="Export", icon=":material/download:", url_path="export")],
}
nav = st.navigation(PAGES, position="hidden")      # drawn by hand below, so it can carry the brand and status
html_block(APP_CSS)


def sidebar():
    html_block('<div class="sb-brand"><div class="sb-mark"><span class="material-symbols-rounded">recycling</span></div>'
               '<div><div class="sb-name">E-waste</div><div class="sb-tag">ICT Authority</div></div></div>')
    for section, pages in PAGES.items():
        html_block(f'<div class="sb-section">{section}</div>')
        with st.container(gap=None, key=f"nav_{section.lower()}"):
            for p in pages:
                if p.title == nav.title:     # the open page: its own container so CSS can highlight it
                    with st.container(key="nav_current"):
                        st.page_link(p, width="stretch")
                else:
                    st.page_link(p, width="stretch")

    summ, _ = yearly_totals()
    last = Q("SELECT MAX(delivery_date) FROM v_deliveries").iloc[0, 0]
    rows = []
    if len(summ):
        rows.append(("All years", f"{int(summ.devices_delivered.sum()):,}", "devices"))
        f = summ.iloc[-1]
        rows.append((short_fy(f.fiscal_year) + ("" if f.is_complete else " so far"), f"{int(f.devices_delivered):,}", "devices"))
    if last:
        t = pd.Timestamp(last)
        rows.append(("Last delivery", f"{t.day} {t:%b %Y}", ""))
    if rows:
        html_block('<div class="sb-section">At a glance</div><div class="sb-card">' + "".join(
            f'<div class="sb-row"><span class="sb-k">{k}</span><span class="sb-v">{v}<small>{u}</small></span></div>'
            for k, v, u in rows) + "</div>")

    if db.is_postgres(db.get_engine()):
        name, last_change = "Supabase", Q("SELECT MAX(changed_at) FROM audit_log").iloc[0, 0]
        updated = pd.Timestamp(last_change) if last_change else None
    else:
        name, updated = "ewaste.db", dt.datetime.fromtimestamp(os.path.getmtime(db.SQLITE_PATH))
    html_block(f'<div class="sb-foot"><div>Database <code>{html.escape(name)}</code>'
               + (f' · updated {updated.day} {updated:%b %Y}, {updated:%H:%M}' if updated is not None else '') + '</div></div>')


THEME_SCRIPT = """<script>
(() => {
  // Python picks chart colours from st.context.theme, which can be wrong on a session's first run or
  // straight after the viewer switches theme. Compare with the real page background; if they
  // disagree, press the hidden button once so the page reruns with the right colours.
  window.__ewPyDark = %s;
  const isDark = () => {
    const app = document.querySelector('[data-testid="stApp"]');
    const c = app && getComputedStyle(app).backgroundColor.match(/\\d+/g);
    return c ? 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] < 128 : null;
  };
  const check = () => {
    const dark = isDark();
    if (dark === null || dark === window.__ewPyDark || window.__ewBusy) return;
    const b = document.querySelector('.st-key-theme_sync button');
    if (!b) return;
    window.__ewBusy = true; window.__ewPyDark = dark; b.click();
    setTimeout(() => { window.__ewBusy = false; }, 1500);
  };
  setTimeout(check, 300);
  const app = document.querySelector('[data-testid="stApp"]');
  if (app && !window.__ewObs) {
    window.__ewObs = new MutationObserver(() => setTimeout(check, 300));
    window.__ewObs.observe(app, {attributes: true, attributeFilter: ['class']});
  }
})();
</script>"""


def theme_sync():
    if st.get_option("theme.base"):          # theme fixed in config: nothing to detect
        return
    with st.container(key="theme_sync_box"):
        if st.button("Refresh colours", key="theme_sync"):
            st.session_state["theme_syncs"] = st.session_state.get("theme_syncs", 0) + 1
        if st.session_state.get("theme_syncs", 0) < 4:   # never loop, whatever the browser reports
            st.html(THEME_SCRIPT % str(DARK).lower(), unsafe_allow_javascript=True)


with st.sidebar:
    sidebar()
nav.run()
