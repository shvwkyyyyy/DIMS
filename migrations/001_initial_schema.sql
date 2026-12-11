-- =============================================================================
-- DIMS (Distributed Inventory Management System) — Core Schema (Phase 1)
-- Target: CockroachDB v23.1 (3-node cluster on Kubernetes)
--
-- Distributed Design Principles Applied:
--   1. Random UUIDv4 PKs (gen_random_uuid()) on all entities to avoid write hotspots.
--   2. Hash-sharded indexes (bucket_count = 6, 2x node count) on monotonic timestamps
--      for high-write append-only tables (stock_movements, sales).
--   3. Strict CHECK constraints (e.g., non-negative stock) enforced at DB level.
--   4. Atomic idempotency_keys table written in the same SERIALIZABLE transaction.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS dims;
SET DATABASE = dims;

-- =============================================================================
-- 1. LOCATIONS: Branches & Warehouses (FR-03)
-- =============================================================================
CREATE TABLE IF NOT EXISTS branches (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(120) NOT NULL,
    address     TEXT,
    is_active   BOOL NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS warehouses (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id   UUID NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
    code        VARCHAR(32) NOT NULL UNIQUE,
    name        VARCHAR(120) NOT NULL,
    is_active   BOOL NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_warehouses_branch (branch_id)
);

-- =============================================================================
-- 2. USERS & RBAC (FR-01)
-- =============================================================================
CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    username        VARCHAR(64) NOT NULL UNIQUE,
    email           VARCHAR(160) NOT NULL UNIQUE,
    password_hash   VARCHAR(255) NOT NULL,
    full_name       VARCHAR(120) NOT NULL,
    role            VARCHAR(32) NOT NULL CHECK (role IN ('ADMIN', 'MANAGER', 'CASHIER', 'WAREHOUSE_STAFF')),
    branch_id       UUID REFERENCES branches(id) ON DELETE SET NULL,
    is_active       BOOL NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_users_branch (branch_id)
);

-- =============================================================================
-- 3. CATALOG: Products & Variants (FR-02)
-- =============================================================================
CREATE TABLE IF NOT EXISTS products (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    category    VARCHAR(80) NOT NULL,
    brand       VARCHAR(80) NOT NULL,
    name        VARCHAR(160) NOT NULL,
    description TEXT,
    is_archived BOOL NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_products_category_brand (category, brand)
);

CREATE TABLE IF NOT EXISTS product_variants (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id      UUID NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    sku             VARCHAR(64) NOT NULL UNIQUE,
    barcode         VARCHAR(64),
    attributes      JSONB NOT NULL DEFAULT '{}'::JSONB,
    cost_price      DECIMAL(12, 2) NOT NULL CHECK (cost_price >= 0),
    sell_price      DECIMAL(12, 2) NOT NULL CHECK (sell_price >= 0),
    min_stock_level INT NOT NULL DEFAULT 0 CHECK (min_stock_level >= 0),
    is_archived     BOOL NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_variants_product (product_id)
);

-- Partial unique index: allows multiple NULL barcodes, prevents duplicate real barcodes
CREATE UNIQUE INDEX IF NOT EXISTS uq_product_variants_barcode
    ON product_variants (barcode)
    WHERE barcode IS NOT NULL;

-- =============================================================================
-- 4. INVENTORY & MOVEMENT LEDGER (FR-04)
-- =============================================================================
CREATE TABLE IF NOT EXISTS inventory_balances (
    warehouse_id UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    variant_id   UUID NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
    qty_on_hand  INT NOT NULL DEFAULT 0 CHECK (qty_on_hand >= 0),
    qty_reserved INT NOT NULL DEFAULT 0 CHECK (qty_reserved >= 0),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (warehouse_id, variant_id),
    CONSTRAINT chk_inventory_reserved_le_on_hand CHECK (qty_on_hand >= qty_reserved),
    INDEX idx_inventory_variant (variant_id)
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    warehouse_id   UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    variant_id     UUID NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
    movement_type  VARCHAR(24) NOT NULL CHECK (
        movement_type IN ('IN', 'OUT', 'ADJUSTMENT', 'TRANSFER_OUT', 'TRANSFER_IN', 'RETURN')
    ),
    qty_delta      INT NOT NULL CHECK (qty_delta != 0),
    unit_cost      DECIMAL(12, 2) CHECK (unit_cost IS NULL OR unit_cost >= 0),
    reference_type VARCHAR(32) NOT NULL,
    reference_id   UUID NOT NULL,
    created_by     UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_movements_warehouse_variant (warehouse_id, variant_id, created_at DESC),
    INDEX idx_movements_reference (reference_type, reference_id)
);

-- Hash-sharded index on monotonic created_at to prevent single-range write hotspots
CREATE INDEX IF NOT EXISTS idx_stock_movements_created_at_sharded
    ON stock_movements (created_at DESC)
    USING HASH WITH (bucket_count = 6);

-- =============================================================================
-- 5. SALES (FR-05)
-- =============================================================================
CREATE TABLE IF NOT EXISTS sales (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    branch_id      UUID NOT NULL REFERENCES branches(id) ON DELETE RESTRICT,
    warehouse_id   UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    cashier_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    invoice_number VARCHAR(64) NOT NULL UNIQUE,
    status         VARCHAR(24) NOT NULL DEFAULT 'COMPLETED' CHECK (status IN ('COMPLETED', 'VOID')),
    subtotal       DECIMAL(12, 2) NOT NULL CHECK (subtotal >= 0),
    discount_total DECIMAL(12, 2) NOT NULL DEFAULT 0 CHECK (discount_total >= 0),
    tax_total      DECIMAL(12, 2) NOT NULL DEFAULT 0 CHECK (tax_total >= 0),
    grand_total    DECIMAL(12, 2) NOT NULL CHECK (grand_total >= 0),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_sales_branch_created (branch_id, created_at DESC)
);

-- Hash-sharded index on monotonic created_at across 6 buckets (2x 3 nodes)
CREATE INDEX IF NOT EXISTS idx_sales_created_at_sharded
    ON sales (created_at DESC)
    USING HASH WITH (bucket_count = 6);

CREATE TABLE IF NOT EXISTS sale_items (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sale_id            UUID NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    variant_id         UUID NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
    quantity           INT NOT NULL CHECK (quantity > 0),
    unit_price         DECIMAL(12, 2) NOT NULL CHECK (unit_price >= 0),
    unit_cost_snapshot DECIMAL(12, 2) NOT NULL CHECK (unit_cost_snapshot >= 0),
    line_total         DECIMAL(12, 2) NOT NULL CHECK (line_total >= 0),
    INDEX idx_sale_items_sale (sale_id),
    INDEX idx_sale_items_variant (variant_id)
);

-- =============================================================================
-- 6. PURCHASING & SUPPLIERS (FR-06)
-- =============================================================================
CREATE TABLE IF NOT EXISTS suppliers (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name       VARCHAR(160) NOT NULL,
    email      VARCHAR(160),
    phone      VARCHAR(40),
    address    TEXT,
    is_active  BOOL NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_id  UUID NOT NULL REFERENCES suppliers(id) ON DELETE RESTRICT,
    warehouse_id UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    created_by   UUID REFERENCES users(id) ON DELETE SET NULL,
    po_number    VARCHAR(64) NOT NULL UNIQUE,
    status       VARCHAR(24) NOT NULL DEFAULT 'ORDERED' CHECK (
        status IN ('DRAFT', 'ORDERED', 'PARTIALLY_RECEIVED', 'RECEIVED', 'CANCELLED')
    ),
    total_amount DECIMAL(12, 2) NOT NULL DEFAULT 0 CHECK (total_amount >= 0),
    ordered_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    INDEX idx_po_warehouse_status (warehouse_id, status),
    INDEX idx_po_supplier (supplier_id)
);

CREATE TABLE IF NOT EXISTS purchase_order_items (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    po_id        UUID NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    variant_id   UUID NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
    qty_ordered  INT NOT NULL CHECK (qty_ordered > 0),
    qty_received INT NOT NULL DEFAULT 0 CHECK (qty_received >= 0),
    unit_cost    DECIMAL(12, 2) NOT NULL CHECK (unit_cost >= 0),
    CONSTRAINT chk_po_received_le_ordered CHECK (qty_received <= qty_ordered),
    INDEX idx_po_items_po (po_id)
);

-- =============================================================================
-- 7. STOCK TRANSFERS BETWEEN WAREHOUSES (FR-07)
-- =============================================================================
CREATE TABLE IF NOT EXISTS stock_transfers (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source_warehouse_id UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    dest_warehouse_id   UUID NOT NULL REFERENCES warehouses(id) ON DELETE RESTRICT,
    requested_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    approved_by         UUID REFERENCES users(id) ON DELETE SET NULL,
    status              VARCHAR(24) NOT NULL DEFAULT 'REQUESTED' CHECK (
        status IN ('REQUESTED', 'APPROVED', 'DISPATCHED', 'COMPLETED', 'CANCELLED')
    ),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_transfer_diff_warehouses CHECK (source_warehouse_id != dest_warehouse_id),
    INDEX idx_transfers_source (source_warehouse_id, status),
    INDEX idx_transfers_dest (dest_warehouse_id, status)
);

CREATE TABLE IF NOT EXISTS stock_transfer_items (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    transfer_id    UUID NOT NULL REFERENCES stock_transfers(id) ON DELETE CASCADE,
    variant_id     UUID NOT NULL REFERENCES product_variants(id) ON DELETE RESTRICT,
    qty_requested  INT NOT NULL CHECK (qty_requested > 0),
    qty_dispatched INT NOT NULL DEFAULT 0 CHECK (qty_dispatched >= 0),
    qty_received   INT NOT NULL DEFAULT 0 CHECK (qty_received >= 0),
    CONSTRAINT chk_transfer_dispatched_le_requested CHECK (qty_dispatched <= qty_requested),
    CONSTRAINT chk_transfer_received_le_dispatched CHECK (qty_received <= qty_dispatched),
    INDEX idx_transfer_items_transfer (transfer_id)
);

-- =============================================================================
-- 8. IDEMPOTENCY KEYS (FR-10)
-- =============================================================================
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key             VARCHAR(128) PRIMARY KEY,
    operation       VARCHAR(64) NOT NULL,
    request_hash    VARCHAR(64) NOT NULL,
    response_status INT NOT NULL,
    response_body   JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '24 hours')
) WITH (ttl_expiration_expression = 'expires_at', ttl_job_cron = '@hourly');
