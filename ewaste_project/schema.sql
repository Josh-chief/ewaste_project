-- =====================================================================
--  E-WASTE COLLECTION DATABASE  (SQLite)
--  Source: Grand Summary of Devices Collected (FY2022-23 .. FY2026-27)
-- =====================================================================
PRAGMA foreign_keys = ON;

-- ---------- Reference tables -----------------------------------------
CREATE TABLE fiscal_years (
    fy_id        INTEGER PRIMARY KEY,
    label        TEXT NOT NULL UNIQUE,            -- '2022-23'
    start_date   TEXT NOT NULL,                   -- 'YYYY-MM-DD'  (1 July)
    end_date     TEXT NOT NULL,                   -- 'YYYY-MM-DD'  (30 June)
    is_complete  INTEGER NOT NULL DEFAULT 1,      -- 0 = year still in progress
    notes        TEXT
);

CREATE TABLE org_categories (
    category_id  INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,            -- State Department, State Corporation, ...
    sort_order   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE organizations (
    org_id               INTEGER PRIMARY KEY,
    name                 TEXT NOT NULL UNIQUE,    -- canonical name
    default_category_id  INTEGER REFERENCES org_categories(category_id),
    notes                TEXT
);

-- every spelling of an organization seen in the source (lower-cased, whitespace-collapsed)
CREATE TABLE organization_aliases (
    alias   TEXT PRIMARY KEY,
    org_id  INTEGER NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE,
    site    TEXT                                  -- branch/site implied by the spelling, e.g. 'Mombasa'
);

CREATE TABLE device_groups (
    group_id    INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE device_types (
    device_type_id  INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,         -- canonical device type
    group_id        INTEGER NOT NULL REFERENCES device_groups(group_id),
    is_consumable   INTEGER NOT NULL DEFAULT 0    -- 1 = toners, batteries, media, cables ... (bulk items that distort unit counts)
);

-- every column header / spelling seen in the source -> canonical device type
CREATE TABLE device_aliases (
    alias           TEXT PRIMARY KEY,             -- lower-cased header text
    device_type_id  INTEGER NOT NULL REFERENCES device_types(device_type_id) ON DELETE CASCADE
);

-- ---------- Facts ----------------------------------------------------
-- One COLLECTION = one organization's consignment for which a device-type breakdown is recorded.
-- It can be delivered to the centre in one or several dated DELIVERIES.
CREATE TABLE collections (
    collection_id        INTEGER PRIMARY KEY,
    fy_id                INTEGER NOT NULL REFERENCES fiscal_years(fy_id),
    org_id               INTEGER NOT NULL REFERENCES organizations(org_id),
    category_id          INTEGER NOT NULL REFERENCES org_categories(category_id),  -- category AS RECORDED in that year's sheet
    site                 TEXT,                    -- branch / site / court, if any
    delivered_qty        INTEGER NOT NULL DEFAULT 0,  -- maintained by triggers = SUM(deliveries.quantity)
    breakdown_total_src  INTEGER,                 -- the TOTAL the source device sheet stated for this row (for audit)
    notes                TEXT,
    source_ref           TEXT                     -- 'sheet!row' of the origin
);
CREATE INDEX ix_collections_fy  ON collections(fy_id);
CREATE INDEX ix_collections_org ON collections(org_id);

CREATE TABLE deliveries (
    delivery_id       INTEGER PRIMARY KEY,
    collection_id     INTEGER NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    delivery_date     TEXT,                       -- ISO date; NULL when the source gave no date (all of FY2022-23)
    date_as_recorded  TEXT,                       -- exactly what the sheet said
    date_note         TEXT,                       -- how the date was cleaned / caveats
    quantity          INTEGER NOT NULL CHECK (quantity >= 0),
    source_ref        TEXT
);
CREATE INDEX ix_deliveries_date ON deliveries(delivery_date);
CREATE INDEX ix_deliveries_coll ON deliveries(collection_id);

CREATE TABLE collection_items (
    collection_id   INTEGER NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
    device_type_id  INTEGER NOT NULL REFERENCES device_types(device_type_id),
    quantity        INTEGER NOT NULL CHECK (quantity >= 0),
    source_labels   TEXT,                         -- original column headers merged into this line
    PRIMARY KEY (collection_id, device_type_id)
);

-- ---------- Reconciliation / governance -------------------------------
-- The figures printed on the 'Summary of Devices Collected' sheet, kept verbatim for comparison
CREATE TABLE reported_summary (
    fy_id        INTEGER NOT NULL REFERENCES fiscal_years(fy_id),
    category_id  INTEGER NOT NULL REFERENCES org_categories(category_id),
    quantity     INTEGER,
    no_of_inst   INTEGER,
    PRIMARY KEY (fy_id, category_id)
);

CREATE TABLE data_quality_log (
    issue_id    INTEGER PRIMARY KEY,
    severity    TEXT NOT NULL CHECK (severity IN ('info','warning','action')),
    topic       TEXT NOT NULL,
    fy_label    TEXT,
    detail      TEXT NOT NULL,
    source_ref  TEXT,
    resolved    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE audit_log (
    audit_id    INTEGER PRIMARY KEY,
    changed_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
    table_name  TEXT NOT NULL,
    row_id      INTEGER,
    action      TEXT NOT NULL,                    -- INSERT / UPDATE / DELETE
    old_values  TEXT,
    new_values  TEXT
);

-- ---------- Triggers: keep delivered_qty in sync + audit trail ---------
CREATE TRIGGER trg_deliv_ai AFTER INSERT ON deliveries BEGIN
    UPDATE collections SET delivered_qty = (SELECT COALESCE(SUM(quantity),0) FROM deliveries WHERE collection_id = NEW.collection_id) WHERE collection_id = NEW.collection_id;
    INSERT INTO audit_log(table_name,row_id,action,new_values) VALUES ('deliveries',NEW.delivery_id,'INSERT',
        json_object('collection_id',NEW.collection_id,'delivery_date',NEW.delivery_date,'quantity',NEW.quantity));
END;
CREATE TRIGGER trg_deliv_au AFTER UPDATE ON deliveries BEGIN
    UPDATE collections SET delivered_qty = (SELECT COALESCE(SUM(quantity),0) FROM deliveries WHERE collection_id = NEW.collection_id) WHERE collection_id = NEW.collection_id;
    UPDATE collections SET delivered_qty = (SELECT COALESCE(SUM(quantity),0) FROM deliveries WHERE collection_id = OLD.collection_id) WHERE collection_id = OLD.collection_id AND OLD.collection_id <> NEW.collection_id;
    INSERT INTO audit_log(table_name,row_id,action,old_values,new_values) VALUES ('deliveries',NEW.delivery_id,'UPDATE',
        json_object('collection_id',OLD.collection_id,'delivery_date',OLD.delivery_date,'quantity',OLD.quantity),
        json_object('collection_id',NEW.collection_id,'delivery_date',NEW.delivery_date,'quantity',NEW.quantity));
END;
CREATE TRIGGER trg_deliv_ad AFTER DELETE ON deliveries BEGIN
    UPDATE collections SET delivered_qty = (SELECT COALESCE(SUM(quantity),0) FROM deliveries WHERE collection_id = OLD.collection_id) WHERE collection_id = OLD.collection_id;
    INSERT INTO audit_log(table_name,row_id,action,old_values) VALUES ('deliveries',OLD.delivery_id,'DELETE',
        json_object('collection_id',OLD.collection_id,'delivery_date',OLD.delivery_date,'quantity',OLD.quantity));
END;
CREATE TRIGGER trg_items_ai AFTER INSERT ON collection_items BEGIN
    INSERT INTO audit_log(table_name,row_id,action,new_values) VALUES ('collection_items',NEW.collection_id,'INSERT',
        json_object('device_type',(SELECT name FROM device_types WHERE device_type_id=NEW.device_type_id),'quantity',NEW.quantity));
END;
CREATE TRIGGER trg_items_au AFTER UPDATE ON collection_items BEGIN
    INSERT INTO audit_log(table_name,row_id,action,old_values,new_values) VALUES ('collection_items',NEW.collection_id,'UPDATE',
        json_object('device_type',(SELECT name FROM device_types WHERE device_type_id=OLD.device_type_id),'quantity',OLD.quantity),
        json_object('device_type',(SELECT name FROM device_types WHERE device_type_id=NEW.device_type_id),'quantity',NEW.quantity));
END;
CREATE TRIGGER trg_items_ad AFTER DELETE ON collection_items BEGIN
    INSERT INTO audit_log(table_name,row_id,action,old_values) VALUES ('collection_items',OLD.collection_id,'DELETE',
        json_object('device_type',(SELECT name FROM device_types WHERE device_type_id=OLD.device_type_id),'quantity',OLD.quantity));
END;
CREATE TRIGGER trg_coll_au AFTER UPDATE ON collections
WHEN OLD.org_id <> NEW.org_id OR OLD.category_id <> NEW.category_id OR OLD.fy_id <> NEW.fy_id OR IFNULL(OLD.site,'') <> IFNULL(NEW.site,'') BEGIN
    INSERT INTO audit_log(table_name,row_id,action,old_values,new_values) VALUES ('collections',NEW.collection_id,'UPDATE',
        json_object('org_id',OLD.org_id,'category_id',OLD.category_id,'fy_id',OLD.fy_id,'site',OLD.site),
        json_object('org_id',NEW.org_id,'category_id',NEW.category_id,'fy_id',NEW.fy_id,'site',NEW.site));
END;
CREATE TRIGGER trg_coll_ad AFTER DELETE ON collections BEGIN
    INSERT INTO audit_log(table_name,row_id,action,old_values) VALUES ('collections',OLD.collection_id,'DELETE',
        json_object('org_id',OLD.org_id,'fy_id',OLD.fy_id,'delivered_qty',OLD.delivered_qty));
END;

-- ---------- Analysis views --------------------------------------------
-- Flat, one row per dated delivery: the main table to point Excel / Power BI / pandas at.
CREATE VIEW v_deliveries AS
SELECT d.delivery_id, c.collection_id, fy.label AS fiscal_year, d.delivery_date,
       CASE WHEN d.delivery_date IS NULL THEN NULL ELSE strftime('%Y-%m', d.delivery_date) END AS month,
       CASE WHEN d.delivery_date IS NULL THEN NULL ELSE
            'Q' || (((CAST(strftime('%m', d.delivery_date) AS INTEGER) + 5) % 12) / 3 + 1) END AS fiscal_quarter,
       cat.name AS category, o.name AS organization, c.site, d.quantity, d.date_as_recorded, d.date_note
FROM deliveries d
JOIN collections c    ON c.collection_id = d.collection_id
JOIN fiscal_years fy  ON fy.fy_id = c.fy_id
JOIN org_categories cat ON cat.category_id = c.category_id
JOIN organizations o  ON o.org_id = c.org_id;

CREATE VIEW v_items AS
SELECT ci.collection_id, fy.label AS fiscal_year, cat.name AS category, o.name AS organization, c.site,
       g.name AS device_group, t.name AS device_type, t.is_consumable, ci.quantity
FROM collection_items ci
JOIN collections c      ON c.collection_id = ci.collection_id
JOIN fiscal_years fy    ON fy.fy_id = c.fy_id
JOIN org_categories cat ON cat.category_id = c.category_id
JOIN organizations o    ON o.org_id = c.org_id
JOIN device_types t     ON t.device_type_id = ci.device_type_id
JOIN device_groups g    ON g.group_id = t.group_id;

CREATE VIEW v_fy_summary AS
SELECT fy.label AS fiscal_year, fy.is_complete,
       SUM(c.delivered_qty) AS devices_delivered,
       COUNT(DISTINCT c.org_id) AS organizations,
       (SELECT COUNT(*) FROM deliveries d JOIN collections c2 ON c2.collection_id=d.collection_id WHERE c2.fy_id = fy.fy_id) AS deliveries
FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id
GROUP BY fy.fy_id;

CREATE VIEW v_fy_category AS
SELECT fy.label AS fiscal_year, cat.name AS category, SUM(c.delivered_qty) AS devices_delivered,
       COUNT(DISTINCT c.org_id) AS organizations, COUNT(*) AS collections
FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id JOIN org_categories cat ON cat.category_id = c.category_id
GROUP BY fy.fy_id, cat.category_id;

CREATE VIEW v_monthly AS
SELECT strftime('%Y-%m', d.delivery_date) AS month, fy.label AS fiscal_year,
       SUM(d.quantity) AS devices_delivered, COUNT(*) AS deliveries
FROM deliveries d JOIN collections c ON c.collection_id = d.collection_id JOIN fiscal_years fy ON fy.fy_id = c.fy_id
WHERE d.delivery_date IS NOT NULL
GROUP BY month;

CREATE VIEW v_org_totals AS
SELECT o.name AS organization, MIN(fy.label) AS first_fy, MAX(fy.label) AS last_fy,
       COUNT(DISTINCT c.fy_id) AS years_active, SUM(c.delivered_qty) AS devices_delivered
FROM collections c JOIN organizations o ON o.org_id = c.org_id JOIN fiscal_years fy ON fy.fy_id = c.fy_id
GROUP BY o.org_id;

CREATE VIEW v_device_fy AS
SELECT fiscal_year, device_group, device_type, is_consumable, SUM(quantity) AS quantity FROM v_items
GROUP BY fiscal_year, device_type;

-- collection-level check: units delivered vs units itemised
CREATE VIEW v_collection_check AS
SELECT c.collection_id, fy.label AS fiscal_year, o.name AS organization, c.site, c.delivered_qty,
       COALESCE((SELECT SUM(quantity) FROM collection_items WHERE collection_id = c.collection_id),0) AS itemised_qty,
       COALESCE((SELECT SUM(quantity) FROM collection_items WHERE collection_id = c.collection_id),0) - c.delivered_qty AS variance,
       c.breakdown_total_src, c.notes
FROM collections c JOIN fiscal_years fy ON fy.fy_id = c.fy_id JOIN organizations o ON o.org_id = c.org_id;

-- database vs the printed Grand Summary sheet, per year x category
CREATE VIEW v_reconciliation AS
SELECT fy.label AS fiscal_year, cat.name AS category,
       rs.quantity AS grand_summary_qty,
       COALESCE((SELECT SUM(c.delivered_qty) FROM collections c WHERE c.fy_id = fy.fy_id AND c.category_id = cat.category_id),0) AS database_qty,
       COALESCE((SELECT SUM(c.delivered_qty) FROM collections c WHERE c.fy_id = fy.fy_id AND c.category_id = cat.category_id),0) - COALESCE(rs.quantity,0) AS difference
FROM fiscal_years fy CROSS JOIN org_categories cat
LEFT JOIN reported_summary rs ON rs.fy_id = fy.fy_id AND rs.category_id = cat.category_id
WHERE rs.quantity IS NOT NULL OR EXISTS (SELECT 1 FROM collections c WHERE c.fy_id = fy.fy_id AND c.category_id = cat.category_id);
