# DIMS — Entity Relationship Diagram (ERD)

This document defines the Entity Relationship Diagram for **DIMS (Distributed Inventory Management System)** targeting **CockroachDB v23.1**, derived from [DDB_FR & NFR.pdf](./DDB_FR%20%26%20NFR.pdf).

> **Tip:** The standalone Mermaid source is also saved in [dims_erd.mmd](./dims_erd.mmd) if you want to paste it directly into [mermaid.live](https://mermaid.live) or render it with `mmdc`.

---

## Full ERD (Mermaid)

```mermaid
erDiagram
    %% =========================================================
    %% FR-01: Users, Roles & Permissions
    %% =========================================================
    users {
        uuid id PK
        varchar username UK
        varchar email UK
        varchar password_hash
        varchar full_name
        boolean is_active
        timestamp created_at
        timestamp updated_at
    }

    roles {
        uuid id PK
        varchar name UK
        text description
    }

    permissions {
        uuid id PK
        varchar code UK
        text description
    }

    role_permissions {
        uuid role_id PK,FK
        uuid permission_id PK,FK
    }

    user_branch_roles {
        uuid id PK
        uuid user_id FK
        uuid branch_id FK "nullable for global admin"
        uuid role_id FK
        timestamp created_at
    }

    %% =========================================================
    %% FR-03: Companies, Branches, Warehouses & Locations
    %% =========================================================
    companies {
        uuid id PK
        varchar name
        varchar tax_id UK
        varchar currency
        timestamp created_at
    }

    branches {
        uuid id PK
        uuid company_id FK
        varchar code UK
        varchar name
        text address
        boolean is_active
        timestamp created_at
    }

    warehouses {
        uuid id PK
        uuid branch_id FK
        varchar code UK
        varchar name
        boolean is_active
        timestamp created_at
    }

    storage_locations {
        uuid id PK
        uuid warehouse_id FK
        varchar code
        text description
        boolean is_active
    }

    %% =========================================================
    %% FR-02: Products, Variants & Discounts
    %% =========================================================
    categories {
        uuid id PK
        uuid parent_id FK "nullable"
        varchar name
    }

    brands {
        uuid id PK
        varchar name UK
    }

    products {
        uuid id PK
        uuid category_id FK
        uuid brand_id FK
        varchar name
        text description
        boolean track_batches
        boolean is_archived
        timestamp created_at
        timestamp updated_at
    }

    product_variants {
        uuid id PK
        uuid product_id FK
        varchar sku UK
        varchar barcode UK "nullable partial unique"
        jsonb attributes
        decimal cost_price
        decimal sell_price
        int min_stock_level
        int reorder_point
        boolean is_archived
        timestamp created_at
    }

    discounts {
        uuid id PK
        varchar name
        varchar discount_type "PERCENT or FIXED"
        decimal value
        timestamp starts_at
        timestamp ends_at
        boolean is_active
    }

    product_discounts {
        uuid variant_id PK,FK
        uuid discount_id PK,FK
    }

    %% =========================================================
    %% FR-04: Inventory, Batches, Reservations & Stock Counts
    %% =========================================================
    batches {
        uuid id PK
        uuid variant_id FK
        varchar batch_number
        date manufactured_at
        date expires_at
        timestamp created_at
    }

    inventory_balances {
        uuid id PK
        uuid warehouse_id FK
        uuid location_id FK "nullable"
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int qty_on_hand "CHECK >= 0"
        int qty_reserved "CHECK >= 0 and <= qty_on_hand"
        timestamp updated_at
    }

    stock_movements {
        uuid id PK
        uuid warehouse_id FK
        uuid location_id FK "nullable"
        uuid variant_id FK
        uuid batch_id FK "nullable"
        varchar movement_type "IN, OUT, ADJUSTMENT, TRANSFER_OUT, TRANSFER_IN, RETURN"
        int qty_delta
        decimal unit_cost
        varchar reference_type
        uuid reference_id
        uuid created_by FK
        timestamp created_at
    }

    stock_reservations {
        uuid id PK
        uuid warehouse_id FK
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int quantity
        varchar status "ACTIVE, COMMITTED, RELEASED, EXPIRED"
        varchar reference_type
        uuid reference_id
        timestamp expires_at
        timestamp created_at
    }

    stock_counts {
        uuid id PK
        uuid warehouse_id FK
        varchar status "DRAFT, IN_PROGRESS, RECONCILED"
        uuid created_by FK
        timestamp reconciled_at
        timestamp created_at
    }

    stock_count_items {
        uuid id PK
        uuid stock_count_id FK
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int expected_qty
        int counted_qty
        int variance_qty
    }

    %% =========================================================
    %% FR-05: Sales, Returns & Refunds
    %% =========================================================
    sales {
        uuid id PK
        uuid branch_id FK
        uuid warehouse_id FK
        uuid cashier_id FK
        varchar invoice_number UK
        varchar status "COMPLETED, PARTIALLY_RETURNED, RETURNED, VOID"
        decimal subtotal
        decimal discount_total
        decimal tax_total
        decimal grand_total
        timestamp created_at
    }

    sale_items {
        uuid id PK
        uuid sale_id FK
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int quantity
        decimal unit_price
        decimal unit_cost_snapshot
        decimal discount_amount
        decimal line_total
    }

    sale_returns {
        uuid id PK
        uuid sale_id FK
        uuid processed_by FK
        text reason
        decimal refund_amount
        varchar status
        timestamp created_at
    }

    sale_return_items {
        uuid id PK
        uuid sale_return_id FK
        uuid sale_item_id FK
        uuid restock_warehouse_id FK
        int quantity
        decimal refund_line_amount
    }

    %% =========================================================
    %% FR-06: Purchasing & Suppliers
    %% =========================================================
    suppliers {
        uuid id PK
        varchar name
        varchar email
        varchar phone
        text address
        boolean is_active
        timestamp created_at
    }

    purchase_orders {
        uuid id PK
        uuid supplier_id FK
        uuid warehouse_id FK
        uuid created_by FK
        varchar po_number UK
        varchar status "DRAFT, ORDERED, PARTIALLY_RECEIVED, RECEIVED, CANCELLED"
        decimal total_amount
        timestamp ordered_at
        timestamp expected_at
    }

    purchase_order_items {
        uuid id PK
        uuid po_id FK
        uuid variant_id FK
        int qty_ordered
        int qty_received
        decimal unit_cost
    }

    goods_receipts {
        uuid id PK
        uuid po_id FK
        uuid warehouse_id FK
        uuid received_by FK
        timestamp received_at
        text notes
    }

    goods_receipt_items {
        uuid id PK
        uuid goods_receipt_id FK
        uuid po_item_id FK
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int qty_received
        decimal unit_cost
    }

    %% =========================================================
    %% FR-07: Stock Transfers
    %% =========================================================
    stock_transfers {
        uuid id PK
        uuid source_warehouse_id FK
        uuid dest_warehouse_id FK
        uuid requested_by FK
        uuid approved_by FK "nullable"
        varchar status "REQUESTED, APPROVED, DISPATCHED, PARTIALLY_RECEIVED, COMPLETED, CANCELLED"
        timestamp created_at
        timestamp updated_at
    }

    stock_transfer_items {
        uuid id PK
        uuid transfer_id FK
        uuid variant_id FK
        uuid batch_id FK "nullable"
        int qty_requested
        int qty_dispatched
        int qty_received
    }

    transfer_receipts {
        uuid id PK
        uuid transfer_id FK
        uuid received_by FK
        timestamp received_at
        text notes
    }

    transfer_receipt_items {
        uuid id PK
        uuid transfer_receipt_id FK
        uuid transfer_item_id FK
        int qty_received
    }

    %% =========================================================
    %% FR-08: Finance
    %% =========================================================
    expenses {
        uuid id PK
        uuid branch_id FK
        varchar category
        text description
        decimal amount
        date expense_date
        uuid recorded_by FK
        timestamp created_at
    }

    payments {
        uuid id PK
        uuid branch_id FK
        varchar reference_type "SALE, REFUND, PURCHASE_ORDER, EXPENSE"
        uuid reference_id
        varchar direction "IN or OUT"
        varchar method "CASH, CARD, BANK_TRANSFER"
        decimal amount
        timestamp paid_at
        uuid recorded_by FK
    }

    %% =========================================================
    %% FR-09 & FR-10: Alerts, Audit & Idempotency
    %% =========================================================
    alerts {
        uuid id PK
        varchar alert_type "LOW_STOCK, EXPIRING_BATCH, PENDING_TRANSFER, PENDING_PO"
        uuid warehouse_id FK
        uuid variant_id FK "nullable"
        uuid batch_id FK "nullable"
        varchar status "OPEN, ACKNOWLEDGED, RESOLVED"
        text message
        timestamp created_at
        timestamp resolved_at
    }

    audit_logs {
        uuid id PK
        uuid user_id FK
        uuid branch_id FK "nullable"
        varchar action
        varchar entity_type
        uuid entity_id
        jsonb old_values
        jsonb new_values
        timestamp created_at
    }

    idempotency_keys {
        varchar key PK
        varchar operation
        varchar request_hash
        int response_status
        jsonb response_body
        timestamp created_at
        timestamp expires_at
    }

    %% =========================================================
    %% RELATIONSHIPS
    %% =========================================================

    roles ||--o{ role_permissions : "grants"
    permissions ||--o{ role_permissions : "assigned to"
    users ||--o{ user_branch_roles : "has"
    roles ||--o{ user_branch_roles : "defines"
    branches |o--o{ user_branch_roles : "scopes"

    companies ||--o{ branches : "owns"
    branches ||--o{ warehouses : "contains"
    warehouses ||--o{ storage_locations : "organizes"

    categories |o--o{ categories : "parent of"
    categories ||--o{ products : "categorizes"
    brands ||--o{ products : "brands"
    products ||--|{ product_variants : "has"
    product_variants ||--o{ product_discounts : "eligible for"
    discounts ||--o{ product_discounts : "applies to"

    product_variants ||--o{ batches : "tracked in"
    warehouses ||--o{ inventory_balances : "stores"
    storage_locations |o--o{ inventory_balances : "locates"
    product_variants ||--o{ inventory_balances : "stocked as"
    batches |o--o{ inventory_balances : "grouped by"

    warehouses ||--o{ stock_movements : "records"
    storage_locations |o--o{ stock_movements : "at"
    product_variants ||--o{ stock_movements : "moves"
    batches |o--o{ stock_movements : "batch"
    users ||--o{ stock_movements : "performed by"

    warehouses ||--o{ stock_reservations : "reserves in"
    product_variants ||--o{ stock_reservations : "reserved"
    batches |o--o{ stock_reservations : "reserved batch"

    warehouses ||--o{ stock_counts : "audited via"
    users ||--o{ stock_counts : "created by"
    stock_counts ||--|{ stock_count_items : "includes"
    product_variants ||--o{ stock_count_items : "counted"
    batches |o--o{ stock_count_items : "counted batch"

    branches ||--o{ sales : "makes"
    warehouses ||--o{ sales : "fulfills"
    users ||--o{ sales : "cashier"
    sales ||--|{ sale_items : "contains"
    product_variants ||--o{ sale_items : "sold"
    batches |o--o{ sale_items : "from batch"

    sales ||--o{ sale_returns : "has"
    users ||--o{ sale_returns : "processed by"
    sale_returns ||--|{ sale_return_items : "contains"
    sale_items ||--o{ sale_return_items : "returned from"
    warehouses ||--o{ sale_return_items : "restocked to"

    suppliers ||--o{ purchase_orders : "supplies"
    warehouses ||--o{ purchase_orders : "destination"
    users ||--o{ purchase_orders : "created by"
    purchase_orders ||--|{ purchase_order_items : "lines"
    product_variants ||--o{ purchase_order_items : "ordered"

    purchase_orders ||--o{ goods_receipts : "received via"
    warehouses ||--o{ goods_receipts : "received at"
    users ||--o{ goods_receipts : "received by"
    goods_receipts ||--|{ goods_receipt_items : "lines"
    purchase_order_items ||--o{ goods_receipt_items : "fulfills"
    product_variants ||--o{ goods_receipt_items : "variant"
    batches |o--o{ goods_receipt_items : "assigned batch"

    warehouses ||--o{ stock_transfers : "source"
    warehouses ||--o{ stock_transfers : "destination"
    users ||--o{ stock_transfers : "requested by"
    users |o--o{ stock_transfers : "approved by"
    stock_transfers ||--|{ stock_transfer_items : "items"
    product_variants ||--o{ stock_transfer_items : "transferred"
    batches |o--o{ stock_transfer_items : "transferred batch"

    stock_transfers ||--o{ transfer_receipts : "partial receipts"
    users ||--o{ transfer_receipts : "received by"
    transfer_receipts ||--|{ transfer_receipt_items : "lines"
    stock_transfer_items ||--o{ transfer_receipt_items : "receives"

    branches ||--o{ expenses : "incurs"
    users ||--o{ expenses : "recorded by"
    branches ||--o{ payments : "processes"
    users ||--o{ payments : "recorded by"

    warehouses ||--o{ alerts : "triggers"
    product_variants |o--o{ alerts : "about"
    batches |o--o{ alerts : "expiring"
    users ||--o{ audit_logs : "acted"
    branches |o--o{ audit_logs : "in branch"
```

---

## CockroachDB v23.1 Key Schema Constraints

- **Distributed Primary Keys**: All entity PKs use `UUID DEFAULT gen_random_uuid()` to spread writes across the 4-node cluster and avoid single-range hotspots.
- **No Negative Stock (FR-04)**: `inventory_balances` enforces `CHECK (qty_on_hand >= 0 AND qty_reserved >= 0 AND qty_on_hand >= qty_reserved)`.
- **Unique Constraints**:
  - `product_variants.sku`: `UNIQUE`
  - `product_variants.barcode`: partial unique index `WHERE barcode IS NOT NULL`
  - `inventory_balances`: unique on `(warehouse_id, location_id, variant_id, batch_id) NULLS NOT DISTINCT` (or sentinel UUIDs) to prevent duplicate balance rows under concurrent writes.
- **Idempotency (FR-10)**: `idempotency_keys` is checked and written inside the **same `SERIALIZABLE` transaction** as critical writes (sales, goods receipts, stock transfers).
- **Polymorphic References**: `stock_movements`, `stock_reservations`, `payments`, and `audit_logs` use `(reference_type, reference_id)` / `(entity_type, entity_id)` so one ledger table serves sales, returns, purchases, transfers, and adjustments cleanly.
