"""
E-waste collections - web app (Streamlit).

    python -m streamlit run app.py

Reads and writes ewaste.db through the same functions as ewaste.py, so the
validation, alias matching and audit trail are identical to the command line.

Optional passwords (environment variables, or .streamlit/secrets.toml):
    EWASTE_VIEW_PASSWORD / view_password   - needed to open the site at all
    EWASTE_EDIT_PASSWORD / edit_password   - needed for the Manage pages
The database path follows ewaste.py: ewaste.db next to this file, or $EWASTE_DB.
"""
import argparse, contextlib, datetime as dt, glob, hmac, io, os, sqlite3, sys, tempfile
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ewaste as ew  # noqa: E402  (the command-line tool in the same folder)

DB = ew.DEFAULT_DB
BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(DB)), "backups")
KEEP_BACKUPS = 60

st.set_page_config(page_title="E-waste collections", page_icon="♻️", layout="wide")

# ------------------------------------------------------------------ colours
# Fixed categorical order (validated for colour-blind separation); colour follows the entity.
DARK = getattr(getattr(st.context, "theme", None), "type", None) == "dark"
SERIES = (["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"] if DARK else
          ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"])
SURFACE = "#0e1117" if DARK else "#ffffff"
GRID = "#2a2f3a" if DARK else "#e8e8e8"
PARTIAL = "#1757ac" if DARK else "#9dc8f7"
# sequential blue ramp: low values recede toward the surface, high values are strongest
BLUES = (["#1a2233", "#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#b6d5f8"] if DARK else
         ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"])
MON = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]


# ------------------------------------------------------------------ settings / access
def secret(name):
    v = os.environ.get("EWASTE_" + name.upper())
    if v:
        return v
    try:
        return st.secrets.get(name)
    except Exception:
        return None


def unlocked(key, prompt):
    """True when no password is configured for `key`, or the user has entered it this session."""
    pw = secret(key)
    if not pw or st.session_state.get(key + "_ok"):
        return True
    with st.form(key + "_form"):
        st.write(prompt)
        entered = st.text_input("Password", type="password")
        if st.form_submit_button("Unlock"):
            if hmac.compare_digest(entered.encode(), str(pw).encode()):
                st.session_state[key + "_ok"] = True
                st.rerun()
            st.error("Wrong password.")
    return False


# ------------------------------------------------------------------ data access
DB_URI = Path(os.path.abspath(DB)).as_uri() + "?mode=ro"


@st.cache_data(show_spinner=False)
def _query(sql, params, version):
    con = sqlite3.connect(DB_URI, uri=True)
    try:
        return pd.read_sql_query(sql, con, params=params)
    finally:
        con.close()


def Q(sql, *params):
    """Read-only query, cached until the database file changes."""
    return _query(sql, params, os.path.getmtime(DB))


def names(sql):
    return Q(sql).iloc[:, 0].tolist()


def run_cli(fn, **kw):
    """Run an ewaste.py command; returns (ok, printed output). sys.exit() inside it becomes ok=False."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            fn(argparse.Namespace(db=DB, **kw))
        return True, buf.getvalue().strip()
    except SystemExit as e:
        msg = e.code if isinstance(e.code, str) else ""
        return False, (buf.getvalue() + "\n" + msg).strip()


def backup(reason, force=False):
    """Copy the database into backups/ - at most once an hour unless force (imports and deletes)."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))
    if files and not force and dt.datetime.now().timestamp() - os.path.getmtime(files[-1]) < 3600:
        return
    path = os.path.join(BACKUP_DIR, f"ewaste_{dt.datetime.now():%Y%m%d_%H%M%S}_{reason}.db")
    src, dst = sqlite3.connect(DB), sqlite3.connect(path)
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    for old in sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))[:-KEEP_BACKUPS]:
        os.remove(old)


def write(fn, reason, force_backup=False, **kw):
    backup(reason, force_backup)
    ok, out = run_cli(fn, **kw)
    st.cache_data.clear()
    return ok, out


def flash(ok, out):
    (st.success if ok else st.error)(out or ("Done." if ok else "Failed."))


# ------------------------------------------------------------------ chart helpers
def style(fig, height=340, legend=True):
    fig.update_layout(height=height, margin=dict(l=4, r=4, t=8, b=4), bargap=0.3, barcornerradius=4,
                      showlegend=legend, legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
                      hoverlabel=dict(namelength=-1), xaxis_title=None, yaxis_title=None)
    fig.update_xaxes(showgrid=False, linecolor=GRID)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickformat=",")
    return fig


def chart(title, fig, data=None, caption=None):
    st.markdown(f"**{title}**")
    if caption:
        st.caption(caption)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})
    if data is not None:
        with st.expander("Show table"):
            st.dataframe(data, hide_index=True, width="stretch")


def category_colors():
    cats = names("SELECT name FROM org_categories ORDER BY sort_order")
    return cats, {c: SERIES[i % len(SERIES)] for i, c in enumerate(cats)}


def fy_cutoff(start, last):
    """Same month/day as `last`, inside the fiscal year that starts on `start`."""
    y = start.year + (1 if last.month < 7 else 0)
    day = min(last.day, 28) if last.month == 2 else last.day
    return pd.Timestamp(y, last.month, day)


# ================================================================== pages: view
def page_overview():
    st.title("E-waste collections")
    fys = Q("SELECT label, start_date, is_complete FROM fiscal_years ORDER BY fy_id")
    summ = Q("SELECT fiscal_year, is_complete, devices_delivered, organizations, deliveries FROM v_fy_summary ORDER BY fiscal_year")
    d = Q("SELECT fiscal_year, delivery_date, quantity FROM v_deliveries WHERE delivery_date IS NOT NULL")
    if summ.empty:
        st.info("No collections in the database yet."); return
    d["date"] = pd.to_datetime(d.delivery_date)
    last = d.date.max()
    start = {r.label: pd.Timestamp(r.start_date) for r in fys.itertuples()}
    cur = ew.fy_of(last.date().isoformat())
    dated_fys = [f for f in summ.fiscal_year if f in set(d.fiscal_year)]
    ytd = {f: int(d[(d.fiscal_year == f) & (d.date <= fy_cutoff(start[f], last))].quantity.sum()) for f in dated_fys}
    prev = dated_fys[dated_fys.index(cur) - 1] if cur in dated_fys and dated_fys.index(cur) > 0 else None
    cut_label = f"1 Jul – {last:%-d %b}" if os.name != "nt" else f"1 Jul – {last.day} {last:%b}"

    # ---- headline numbers
    row = summ.set_index("fiscal_year")
    k = st.columns(4)
    k[0].metric("Devices collected, all years", f"{int(summ.devices_delivered.sum()):,}",
                help=f"{len(summ)} fiscal years, {int(summ.deliveries.sum()):,} deliveries")
    if cur in row.index:
        delta = None if prev is None else ytd.get(cur, 0) - ytd[prev]
        k[1].metric(f"FY{cur} so far", f"{int(row.loc[cur, 'devices_delivered']):,}",
                    delta=None if delta is None else f"{delta:+,} vs same point FY{prev}",
                    help=f"Same point = {cut_label} of FY{prev}: {ytd.get(prev, 0):,} devices" if prev else None)
        k[2].metric(f"Organisations FY{cur}", int(row.loc[cur, "organizations"]),
                    help=f"FY{prev} full year: {int(row.loc[prev, 'organizations'])}" if prev else None)
    k[3].metric("Last delivery", f"{last.day} {last:%b %Y}")

    cats, cmap = category_colors()
    c1, c2 = st.columns(2)

    # ---- devices per fiscal year
    with c1:
        s = summ.assign(label="FY" + summ.fiscal_year,
                        status=summ.is_complete.map({1: "Complete year", 0: f"In progress (to {last.day} {last:%b})"}))
        fig = px.bar(s, x="label", y="devices_delivered", color="status", text="devices_delivered",
                     color_discrete_sequence=[SERIES[0], PARTIAL],
                     hover_data={"organizations": True, "deliveries": True, "status": False, "label": False})
        fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                          hovertemplate="%{x}<br>%{y:,} devices<br>%{customdata[0]} organisations · %{customdata[1]} deliveries<extra></extra>")
        chart("Devices collected per fiscal year", style(fig),
              s[["label", "devices_delivered", "organizations", "deliveries"]].rename(columns={"label": "Fiscal year"}))

    # ---- like-for-like
    with c2:
        l = pd.DataFrame({"fy": dated_fys, "units": [ytd[f] for f in dated_fys]})
        l["label"] = "FY" + l.fy
        fig = px.bar(l, x="label", y="units", text="units", color_discrete_sequence=[SERIES[0]])
        fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                          marker_color=[PARTIAL if f == cur else SERIES[0] for f in l.fy],
                          hovertemplate="%{x}, " + cut_label + "<br>%{y:,} devices<extra></extra>")
        chart(f"Like-for-like: {cut_label} each year", style(fig, legend=False), l[["label", "units"]],
              caption="FY2022-23 has no delivery dates, so it can't be compared within the year.")

    c1, c2 = st.columns(2)
    # ---- by organisation category
    with c1:
        g = Q("SELECT fiscal_year, category, devices_delivered, organizations FROM v_fy_category")
        g["label"] = "FY" + g.fiscal_year
        g["share"] = 100 * g.devices_delivered / g.groupby("fiscal_year").devices_delivered.transform("sum")
        fig = px.bar(g, x="label", y="devices_delivered", color="category", category_orders={"category": cats},
                     color_discrete_map=cmap, custom_data=["category", "share", "organizations"])
        fig.update_traces(marker_line_color=SURFACE, marker_line_width=2,
                          hovertemplate="%{x} · %{customdata[0]}<br>%{y:,} devices (%{customdata[1]:.1f}%)<br>%{customdata[2]} organisations<extra></extra>")
        chart("Devices by organisation type", style(fig, 380),
              g.pivot_table(index="category", columns="label", values="devices_delivered", fill_value=0).reset_index())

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
        fig.update_xaxes(tickvals=[0, 31, 62, 92, 123, 153, 184, 215, 243, 274, 304, 335], ticktext=MON, range=[0, 365])
        fig.update_layout(hovermode="x unified")
        chart("Cumulative devices through the fiscal year", style(fig, 380),
              p.assign(date=p.date.dt.date)[["fy", "date", "cum"]].rename(columns={"cum": "devices so far"}))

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
    fig = go.Heatmap(z=hm.values, x=MON, y=["FY" + f for f in hm.index], colorscale=BLUES, xgap=2, ygap=2,
                     texttemplate="%{z:,.0f}", hovertemplate="%{y} %{x}: %{z:,.0f} devices<extra></extra>",
                     colorbar=dict(thickness=10, tickformat=","))
    fig = go.Figure(fig)
    style(fig, 280, legend=False).update_xaxes(linecolor=SURFACE).update_yaxes(gridcolor=SURFACE)
    chart("Devices per month", fig, hm.set_axis(MON, axis=1).reset_index(),
          caption="Blank cells are months that haven't happened yet.")

    # ---- device mix and organisations
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**What was collected**")
        a, b = st.columns([2, 3])
        fy_sel = a.selectbox("Fiscal year", ["All years"] + list(summ.fiscal_year[::-1]), key="mix_fy")
        core = b.toggle("Exclude consumables (toner, batteries, cables, media)", value=True)
        w, params = ["1=1"], []
        if fy_sel != "All years":
            w.append("fiscal_year=?"); params.append(fy_sel)
        if core:
            w.append("is_consumable=0")
        by = b.radio("Show", ["Device group", "Device type (top 15)"], horizontal=True, label_visibility="collapsed")
        col = "device_group" if by == "Device group" else "device_type"
        m = Q(f"SELECT {col} AS name, SUM(quantity) AS devices FROM v_items WHERE {' AND '.join(w)} GROUP BY {col} ORDER BY devices DESC LIMIT 15", *params)
        m["share"] = 100 * m.devices / m.devices.sum() if len(m) else 0
        fig = px.bar(m[::-1], x="devices", y="name", orientation="h", text="devices", custom_data=["share"],
                     color_discrete_sequence=[SERIES[0]])
        fig.update_traces(texttemplate="%{text:,}", textposition="outside", cliponaxis=False,
                          hovertemplate="%{y}<br>%{x:,} devices (%{customdata[0]:.1f}%)<extra></extra>")
        st.plotly_chart(style(fig, 440, legend=False).update_xaxes(showgrid=True, gridcolor=GRID).update_yaxes(showgrid=False),
                        width="stretch", config={"displaylogo": False})
        st.caption("Uses the itemised device counts, which differ slightly from delivered totals in a few collections.")
        with st.expander("Show table"):
            st.dataframe(m, hide_index=True, width="stretch")
    with c2:
        st.markdown("**Top 15 organisations**")
        fy_o = st.selectbox("Fiscal year", ["All years"] + list(summ.fiscal_year[::-1]), key="org_fy")
        w = "" if fy_o == "All years" else "WHERE fiscal_year = ?"
        o = Q(f"""SELECT organization, category, SUM(quantity) AS devices FROM v_deliveries {w}
                  GROUP BY organization ORDER BY devices DESC LIMIT 15""", *([] if not w else [fy_o]))
        fig = px.bar(o[::-1], x="devices", y="organization", color="category", orientation="h",
                     color_discrete_map=cmap, category_orders={"category": cats})
        fig.update_traces(hovertemplate="%{y}<br>%{x:,} devices<extra>%{fullData.name}</extra>")
        fig.update_yaxes(categoryorder="total ascending", showgrid=False)
        st.plotly_chart(style(fig, 520).update_xaxes(showgrid=True, gridcolor=GRID),
                        width="stretch", config={"displaylogo": False})
        with st.expander("Show table"):
            st.dataframe(o, hide_index=True, width="stretch")


def show_collection(cid):
    c = Q("""SELECT c.collection_id, fy.label fy, o.name org, cat.name category, c.site, c.delivered_qty, c.notes, c.source_ref
             FROM collections c JOIN fiscal_years fy USING(fy_id) JOIN organizations o USING(org_id)
             JOIN org_categories cat ON cat.category_id = c.category_id WHERE collection_id = ?""", int(cid))
    if c.empty:
        st.warning(f"No collection {cid}."); return
    c = c.iloc[0]
    st.markdown(f"#### Collection {c.collection_id} · FY{c.fy}\n**{c.org}**" + (f" — {c.site}" if c.site else "") +
                f"  \n{c.category} · {int(c.delivered_qty):,} devices delivered · source `{c.source_ref}`" +
                (f"  \nNote: {c.notes}" if c.notes else ""))
    a, b = st.columns(2)
    a.markdown("Deliveries")
    a.dataframe(Q("SELECT delivery_id, delivery_date, date_as_recorded, quantity, date_note FROM deliveries WHERE collection_id=? ORDER BY delivery_date", int(cid)),
                hide_index=True, width="stretch")
    items = Q("""SELECT t.name AS device_type, g.name AS device_group, ci.quantity FROM collection_items ci
                 JOIN device_types t USING(device_type_id) JOIN device_groups g ON g.group_id = t.group_id
                 WHERE collection_id = ? ORDER BY ci.quantity DESC""", int(cid))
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
    w, p = ["1=1"], []
    if fy:
        w.append(f"fiscal_year IN ({','.join('?' * len(fy))})"); p += fy
    if cat:
        w.append(f"category IN ({','.join('?' * len(cat))})"); p += cat
    if org:
        w.append("(organization LIKE ? OR IFNULL(site,'') LIKE ?)"); p += [f"%{org}%"] * 2
    if len(dates) == 2:
        w.append("delivery_date BETWEEN ? AND ?"); p += [dates[0].isoformat(), dates[1].isoformat()]
    df = Q(f"""SELECT delivery_id, collection_id, fiscal_year, delivery_date, category, organization, site, quantity, date_as_recorded, date_note
               FROM v_deliveries WHERE {' AND '.join(w)} ORDER BY COALESCE(delivery_date,'0') DESC, delivery_id DESC""", *p)
    st.caption(f"{len(df):,} deliveries · {int(df.quantity.sum()):,} devices")
    ev = st.dataframe(df, hide_index=True, width="stretch", height=420, on_select="rerun", selection_mode="single-row",
                      column_config={"quantity": st.column_config.NumberColumn(format="localized")})
    st.download_button("Download as CSV", df.to_csv(index=False).encode("utf-8"), "deliveries.csv", "text/csv")
    sel = ev.selection.rows if ev and ev.selection else []
    if sel:
        show_collection(df.iloc[sel[0]].collection_id)
    else:
        st.caption("Click a row to see that collection's deliveries and device breakdown.")


def page_orgs():
    st.title("Organisations")
    s = st.text_input("Search")
    df = Q("""SELECT o.name AS organization, cat.name AS usual_category, t.first_fy, t.last_fy, t.years_active, t.devices_delivered
              FROM v_org_totals t JOIN organizations o ON o.name = t.organization
              LEFT JOIN org_categories cat ON cat.category_id = o.default_category_id
              WHERE o.name LIKE ? ORDER BY t.devices_delivered DESC""", f"%{s}%")
    piv = Q("SELECT organization, fiscal_year, SUM(quantity) q FROM v_deliveries GROUP BY 1, 2")
    piv = piv.pivot_table(index="organization", columns="fiscal_year", values="q", fill_value=0)
    piv.columns = ["FY" + c for c in piv.columns]
    df = df.merge(piv, left_on="organization", right_index=True, how="left")
    st.caption(f"{len(df)} organisations")
    st.dataframe(df, hide_index=True, width="stretch", height=560)
    st.download_button("Download as CSV", df.to_csv(index=False).encode("utf-8"), "organisations.csv", "text/csv")


# ================================================================== pages: manage
def edit_notice():
    if not secret("edit_password"):
        st.caption("Anyone who can open this site can edit. To require a password, set `edit_password` (see README).")


def page_add():
    st.title("Add a delivery")
    if not unlocked("edit_password", "Editing needs the edit password."):
        return
    edit_notice()
    if "add_msg" in st.session_state:
        flash(*st.session_state.pop("add_msg"))
    n = st.session_state.setdefault("add_n", 0)          # bump to reset the form after saving
    orgs = names("SELECT name FROM organizations ORDER BY name")
    cats = names("SELECT name FROM org_categories ORDER BY sort_order")
    devices = names("SELECT name FROM device_types ORDER BY name")
    NEW = "➕ New organisation…"

    a, b = st.columns(2)
    date = a.date_input("Delivery date", value=dt.date.today(), format="YYYY-MM-DD", key=f"d{n}")
    org = b.selectbox("Organisation", orgs + [NEW], index=None, placeholder="Type to search…", key=f"o{n}")
    new_name = None
    if org == NEW:
        new_name = b.text_input("New organisation name", key=f"on{n}")
    a, b, c = st.columns(3)
    usual = None
    if org and org != NEW:
        usual = Q("SELECT c.name FROM organizations o JOIN org_categories c ON c.category_id=o.default_category_id WHERE o.name=?", org)
        usual = usual.iloc[0, 0] if len(usual) else None
    cat = a.selectbox("Organisation type", cats, index=cats.index(usual) if usual in cats else None,
                      placeholder="Required for a new organisation", key=f"c{n}")
    site = b.text_input("Site / branch (optional)", key=f"s{n}")
    qty = c.number_input("Devices delivered (total)", min_value=0, step=1, value=0, key=f"q{n}")
    note = st.text_input("Note (optional)", key=f"n{n}")
    st.caption(f"Fiscal year: FY{ew.fy_of(date.isoformat())}")

    st.markdown("**Device breakdown** (optional — should add up to the total)")
    blank = pd.DataFrame({"Device type": pd.Series([None] * 4, dtype="object"), "Count": pd.Series([None] * 4, dtype="Int64")})
    items = st.data_editor(blank, num_rows="dynamic", width="stretch", hide_index=True, key=f"i{n}",
                           column_config={"Device type": st.column_config.SelectboxColumn(options=devices, width="large"),
                                          "Count": st.column_config.NumberColumn(min_value=0, step=1)})
    items = items.dropna()
    items = items[items["Count"] > 0]
    total = int(items["Count"].sum()) if len(items) else 0
    if len(items):
        (st.caption if total == qty else st.warning)(f"Breakdown adds up to {total:,}; total delivered is {int(qty):,}.")

    with st.expander("Add to an existing collection instead (advanced)"):
        st.caption("Use this when a consignment arrives in several drop-offs. Leave at 0 to start a new collection.")
        coll = st.number_input("Collection ID", min_value=0, step=1, value=0, key=f"col{n}")

    if st.button("Save delivery", type="primary"):
        problems = []
        if not org: problems.append("Choose an organisation.")
        if org == NEW and not (new_name or "").strip(): problems.append("Type the new organisation's name.")
        if org == NEW and not cat: problems.append("Choose the new organisation's type.")
        if qty <= 0: problems.append("Enter the number of devices delivered.")
        if problems:
            st.error(" ".join(problems)); return
        ok, out = write(ew.cmd_add, "add", date=date.isoformat(), org=new_name.strip() if org == NEW else org, qty=int(qty),
                        category=cat if (org == NEW or cat != usual) else None, site=site.strip() or None,
                        item=[f"{r['Device type']}={int(r['Count'])}" for _, r in items.iterrows()] or None,
                        note=note.strip() or None, new_org=org == NEW, collection=int(coll) or None)
        if ok:
            st.session_state["add_msg"] = (True, out)
            st.session_state["add_n"] = n + 1
            st.rerun()
        flash(False, out)


def page_import():
    st.title("Import deliveries from Excel")
    if not unlocked("edit_password", "Editing needs the edit password."):
        return
    edit_notice()
    st.markdown("1. Download the blank entry sheet and fill one row per delivery.  \n"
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


def page_correct():
    st.title("Correct or delete")
    if not unlocked("edit_password", "Editing needs the edit password."):
        return
    edit_notice()
    if "fix_msg" in st.session_state:
        flash(*st.session_state.pop("fix_msg"))

    def done(ok, out):
        if ok:
            st.session_state["fix_msg"] = (True, out); st.rerun()
        flash(False, out)

    t1, t2, t3, t4 = st.tabs(["Delivery", "Collection", "Delete", "Names & device types"])
    with t1:
        did = st.number_input("Delivery ID (see the Deliveries page)", min_value=1, step=1, value=None, key="fix_did")
        if did:
            r = Q("SELECT * FROM v_deliveries WHERE delivery_id=?", int(did))
            if r.empty:
                st.warning("No such delivery.")
            else:
                r = r.iloc[0]
                st.write(f"**{r.organization}** · FY{r.fiscal_year} · {r.delivery_date or 'no date'} · {int(r.quantity):,} devices · collection {r.collection_id}")
                with st.form("upd_delivery"):
                    a, b = st.columns(2)
                    q = a.number_input("Devices delivered", min_value=0, step=1, value=int(r.quantity))
                    d0 = dt.date.fromisoformat(r.delivery_date) if r.delivery_date else None
                    d = b.date_input("Delivery date", value=d0, format="YYYY-MM-DD")
                    note = st.text_input("Date note", value=r.date_note or "")
                    if st.form_submit_button("Save changes", type="primary"):
                        done(*write(ew.cmd_update_delivery, "update", delivery_id=int(did),
                                    qty=int(q) if q != r.quantity else None,
                                    date=d.isoformat() if d and d != d0 else None,
                                    note=note if note != (r.date_note or "") else None))
    with t2:
        cid = st.number_input("Collection ID", min_value=1, step=1, value=None, key="fix_cid")
        if cid:
            show_collection(cid)
            c = Q("""SELECT o.name org, cat.name category, c.site, c.notes FROM collections c JOIN organizations o USING(org_id)
                     JOIN org_categories cat ON cat.category_id=c.category_id WHERE collection_id=?""", int(cid))
            if len(c):
                c = c.iloc[0]
                orgs = names("SELECT name FROM organizations ORDER BY name")
                cats = names("SELECT name FROM org_categories ORDER BY sort_order")
                with st.form("upd_collection"):
                    st.markdown("**Organisation details**")
                    a, b = st.columns(2)
                    o = a.selectbox("Organisation", orgs, index=orgs.index(c.org))
                    k = b.selectbox("Organisation type (for this collection)", cats, index=cats.index(c.category))
                    s = a.text_input("Site / branch", value=c.site or "")
                    n = b.text_input("Note", value=c.notes or "")
                    if st.form_submit_button("Save details", type="primary"):
                        done(*write(ew.cmd_update_collection, "update", collection_id=int(cid),
                                    org=o if o != c.org else None, category=k if k != c.category else None,
                                    site=s if s != (c.site or "") else None, note=n if n != (c.notes or "") else None))
                st.markdown("**Device breakdown** — edit counts, add rows, or delete rows to remove a device type")
                cur = Q("""SELECT t.name AS "Device type", ci.quantity AS "Count" FROM collection_items ci
                           JOIN device_types t USING(device_type_id) WHERE collection_id=? ORDER BY ci.quantity DESC""", int(cid))
                devices = names("SELECT name FROM device_types ORDER BY name")
                new = st.data_editor(cur, num_rows="dynamic", hide_index=True, width="stretch", key=f"items_{cid}",
                                     column_config={"Device type": st.column_config.SelectboxColumn(options=devices, required=True),
                                                    "Count": st.column_config.NumberColumn(min_value=0, step=1, required=True)})
                if st.button("Save breakdown"):
                    old = dict(zip(cur["Device type"], cur["Count"]))
                    new = new.dropna()
                    newd = new.groupby("Device type")["Count"].sum().astype(int).to_dict()
                    changes = {t: 0 for t in old if t not in newd}
                    changes.update({t: v for t, v in newd.items() if old.get(t) != v})
                    if not changes:
                        st.info("No changes.")
                    else:
                        ok, out = write(ew.cmd_set_item, "update", collection_id=int(cid), item=[f"{t}={v}" for t, v in changes.items()])
                        done(ok, f"Updated {len(changes)} device type(s)." if ok else out)
    with t3:
        kind = st.radio("Delete a", ["delivery", "collection"], horizontal=True)
        st.caption("Deleting a collection also deletes its deliveries and device breakdown. A backup is made first.")
        i = st.number_input(f"{kind.title()} ID", min_value=1, step=1, value=None, key="del_id")
        if i:
            if kind == "delivery":
                r = Q("SELECT organization, fiscal_year, delivery_date, quantity FROM v_deliveries WHERE delivery_id=?", int(i))
            else:
                r = Q("""SELECT o.name organization, fy.label fiscal_year, c.delivered_qty quantity,
                         (SELECT COUNT(*) FROM deliveries WHERE collection_id=c.collection_id) deliveries
                         FROM collections c JOIN organizations o USING(org_id) JOIN fiscal_years fy USING(fy_id) WHERE collection_id=?""", int(i))
            if r.empty:
                st.warning(f"No such {kind}.")
            else:
                st.dataframe(r, hide_index=True)
                sure = st.checkbox(f"Yes, delete this {kind}")
                if st.button("Delete", type="primary", disabled=not sure):
                    done(*write(ew.cmd_delete, "delete", force_backup=True, kind=kind, id=int(i), yes=True))
    with t4:
        st.markdown("**Teach a new spelling**: map a name as it's written on paperwork to the standard one.")
        with st.form("alias"):
            a, b = st.columns(2)
            kind = a.radio("For", ["org", "device"], format_func={"org": "Organisation", "device": "Device type"}.get, horizontal=True)
            alias = b.text_input("Spelling as written")
            st.caption("Choose the organisation or the device type, matching the option above.")
            a, b = st.columns(2)
            target_org = a.selectbox("Standard organisation", names("SELECT name FROM organizations ORDER BY name"), index=None)
            target_dev = b.selectbox("Standard device type", names("SELECT name FROM device_types ORDER BY name"), index=None)
            site = st.text_input("Site implied by this spelling (organisations only, optional)")
            if st.form_submit_button("Save spelling"):
                target = target_org if kind == "org" else target_dev
                if not alias.strip() or not target:
                    st.error("Fill in the spelling and the standard name.")
                else:
                    done(*write(ew.cmd_alias, "update", kind=kind, alias=alias.strip(), target=target, site=site.strip() or None))
        st.markdown("**Add a device type**")
        with st.form("devtype"):
            a, b, c = st.columns([3, 3, 2])
            nm = a.text_input("Name")
            grp = b.selectbox("Group", names("SELECT name FROM device_groups ORDER BY sort_order"))
            cons = c.checkbox("Consumable", help="Toner, batteries, cables, media - excluded from 'core' device counts")
            if st.form_submit_button("Add device type"):
                if not nm.strip():
                    st.error("Enter a name.")
                else:
                    done(*write(ew.cmd_add_device_type, "update", name=nm.strip(), group=grp, consumable=cons))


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
        st.dataframe(Q("SELECT * FROM v_reconciliation"), hide_index=True, width="stretch", height=520)


def page_export():
    st.title("Export")
    st.markdown("**Excel workbook** — deliveries, device items and all summaries (for Excel or Power BI).")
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
    st.markdown("**Database file** — a complete copy of `ewaste.db`.")
    if unlocked("edit_password", "Downloading the whole database needs the edit password."):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "copy.db")
            src, dst = sqlite3.connect(DB_URI, uri=True), sqlite3.connect(path)
            with dst:
                src.backup(dst)
            src.close(); dst.close()
            data = open(path, "rb").read()
        st.download_button("Download ewaste.db", data, f"ewaste_{dt.date.today()}.db")
        b = sorted(glob.glob(os.path.join(BACKUP_DIR, "ewaste_*.db")))
        st.caption(f"Automatic backups: {len(b)} in `{BACKUP_DIR}`" + (f", latest {os.path.basename(b[-1])}" if b else ""))


# ================================================================== app
if not os.path.exists(DB):
    st.error(f"Database not found: {DB}"); st.stop()
if not unlocked("view_password", "This site needs a password."):
    st.stop()

nav = st.navigation({
    "View": [st.Page(page_overview, title="Overview", icon="📊", default=True),
             st.Page(page_deliveries, title="Deliveries", icon="🚚", url_path="deliveries"),
             st.Page(page_orgs, title="Organisations", icon="🏢", url_path="organisations")],
    "Manage": [st.Page(page_add, title="Add a delivery", icon="➕", url_path="add"),
               st.Page(page_import, title="Import from Excel", icon="📥", url_path="import"),
               st.Page(page_correct, title="Correct or delete", icon="✏️", url_path="correct")],
    "Records": [st.Page(page_checks, title="Checks & history", icon="✅", url_path="checks"),
                st.Page(page_export, title="Export", icon="📤", url_path="export")],
})
with st.sidebar:
    st.caption(f"Database: `{os.path.basename(DB)}` · updated {dt.datetime.fromtimestamp(os.path.getmtime(DB)):%d %b %Y %H:%M}")
nav.run()
