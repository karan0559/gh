-- InsightPilot: NovaRetail sales database schema
-- Dates stored as ISO text (YYYY-MM-DD). Currency is INR.

-- Default journal mode on purpose: WAL makes read-only opens create -wal and -shm files.
PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------------
-- Reference tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS regions (
    region_id   INTEGER PRIMARY KEY,
    region_name TEXT    NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS channels (
    channel_id   INTEGER PRIMARY KEY,
    channel_name TEXT    NOT NULL UNIQUE
);

-- ---------------------------------------------------------------------------
-- Dimension tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS customers (
    customer_id   TEXT    PRIMARY KEY,  -- CU-R001 … retail, CU-B001 … b2b
    customer_name TEXT    NOT NULL,     -- PII
    email         TEXT    NOT NULL,     -- PII
    phone         TEXT    NOT NULL,     -- PII
    segment       TEXT    NOT NULL CHECK (segment IN ('retail', 'b2b')),
    region_id     INTEGER NOT NULL REFERENCES regions (region_id)
);

CREATE TABLE IF NOT EXISTS products (
    product_id   TEXT    PRIMARY KEY,  -- P-01 … P-30
    product_name TEXT    NOT NULL,
    category     TEXT    NOT NULL,
    unit_price   REAL    NOT NULL CHECK (unit_price > 0),
    unit_cost    REAL    NOT NULL CHECK (unit_cost > 0)
);

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id   TEXT    PRIMARY KEY,  -- C-01 … C-04
    campaign_name TEXT    NOT NULL,
    region_id     INTEGER REFERENCES regions (region_id),  -- NULL = all regions
    category      TEXT,                                     -- NULL = all categories
    discount_pct  REAL    NOT NULL CHECK (discount_pct >= 0),
    start_date    TEXT    NOT NULL,
    end_date      TEXT    NOT NULL
);

-- ---------------------------------------------------------------------------
-- Fact tables
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS orders (
    order_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    order_ref       TEXT    NOT NULL,    -- business key; duplicates exist
    customer_id     TEXT    NOT NULL REFERENCES customers (customer_id),
    region_id       INTEGER REFERENCES regions (region_id),  -- NULL = unassigned
    channel_id      INTEGER NOT NULL REFERENCES channels (channel_id),
    order_date      TEXT    NOT NULL,    -- YYYY-MM-DD
    status          TEXT    NOT NULL CHECK (status IN ('completed', 'cancelled')),
    revenue         REAL    NOT NULL,    -- GROSS revenue
    discount_amount REAL    NOT NULL DEFAULT 0.0,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS order_items (
    item_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     INTEGER NOT NULL REFERENCES orders (order_id),
    product_id   TEXT    NOT NULL REFERENCES products (product_id),
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    unit_price   REAL    NOT NULL,
    discount_pct REAL    NOT NULL DEFAULT 0.0,
    line_gross   REAL    NOT NULL,
    line_discount REAL   NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS returns (
    return_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id      INTEGER NOT NULL REFERENCES orders (order_id),
    product_id    TEXT    NOT NULL REFERENCES products (product_id),
    return_date   TEXT    NOT NULL,   -- YYYY-MM-DD
    refund_amount REAL    NOT NULL CHECK (refund_amount >= 0),
    reason        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS inventory_weekly (
    product_id    TEXT    NOT NULL REFERENCES products (product_id),
    region_id     INTEGER NOT NULL REFERENCES regions (region_id),
    week_start    TEXT    NOT NULL,   -- Monday, YYYY-MM-DD
    stock_on_hand INTEGER NOT NULL CHECK (stock_on_hand >= 0),
    PRIMARY KEY (product_id, region_id, week_start)
);

-- ---------------------------------------------------------------------------
-- Metadata table (used by get_schema and the PII guard)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS column_metadata (
    table_name  TEXT NOT NULL,
    column_name TEXT NOT NULL,
    is_pii      INTEGER NOT NULL DEFAULT 0 CHECK (is_pii IN (0, 1)),
    PRIMARY KEY (table_name, column_name)
);

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_orders_date       ON orders (order_date);
CREATE INDEX IF NOT EXISTS idx_orders_region     ON orders (region_id);
CREATE INDEX IF NOT EXISTS idx_orders_customer   ON orders (customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_ref        ON orders (order_ref);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items (order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_prod  ON order_items (product_id);
CREATE INDEX IF NOT EXISTS idx_returns_order     ON returns (order_id);
CREATE INDEX IF NOT EXISTS idx_returns_prod      ON returns (product_id);
CREATE INDEX IF NOT EXISTS idx_inventory_prod    ON inventory_weekly (product_id);
CREATE INDEX IF NOT EXISTS idx_inventory_region  ON inventory_weekly (region_id);
