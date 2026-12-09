# DIMS — Distributed Inventory Management System

[![CockroachDB](https://img.shields.io/badge/Database-CockroachDB-6933FF?logo=cockroachlabs&logoColor=white)](https://www.cockroachlabs.com/)
[![Docker](https://img.shields.io/badge/Container-Docker-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![SQL](https://img.shields.io/badge/Language-PostgreSQL%20Compatible-336791?logo=postgresql&logoColor=white)](https://www.postgresql.org/)

**DIMS** is a **Distributed Commercial Store Inventory Management System** powered by **CockroachDB**. Designed for multi-branch retail and warehouse operations, it provides strong ACID consistency, real-time stock tracking, batch/expiry management, and high availability across distributed nodes.

---

## Key Features

* **Multi-Branch & Multi-Warehouse Architecture:** Supports multiple companies, branches, warehouses, and granular storage locations.
* **Strong Consistency (ACID):** Uses CockroachDB's serializable isolation to prevent race conditions (e.g., overselling during concurrent checkouts) and enforces stock integrity constraints (`qty_on_hand >= 0`, `qty_reserved <= qty_on_hand`).
* **Full Stock Lifecycle & Traceability:** Tracks every inventory change via `stock_movements`, supports `stock_reservations` with expiration, batch/lot tracking (`batches`), and physical `stock_counts` reconciliation.
* **End-to-End Retail Operations:** Covers Point-of-Sale (`sales`, `sale_returns`), procurement (`purchase_orders`, `goods_receipts`), and inter-warehouse `stock_transfers` with partial receipt support.
* **Enterprise Reliability & Security:** Includes branch-scoped RBAC (`users`, `roles`, `permissions`), immutable `audit_logs`, automated `alerts` (low stock, expiring batches), and `idempotency_keys` for safe retries in distributed environments.
* **Fault Tolerance & Horizontal Scalability:** Replicates data across a multi-node CockroachDB cluster using Raft consensus, ensuring zero downtime during node failures.

---

## Database Schema & Modules

The database design consists of **35+ normalized tables** organized into 9 core domains:

| Domain | Core Tables | Description |
| :--- | :--- | :--- |
| **Auth & RBAC** | `users`, `roles`, `permissions`, `role_permissions`, `user_branch_roles` | Role-based access control scoped per branch or global admin. |
| **Organization** | `companies`, `branches`, `warehouses`, `storage_locations` | Physical and logical hierarchy of stores and storage bins. |
| **Catalog & Pricing** | `categories`, `brands`, `products`, `product_variants`, `discounts`, `product_discounts` | Product definitions, SKU/barcode variants (`jsonb` attributes), and promotional discounts. |
| **Inventory Control** | `batches`, `inventory_balances`, `stock_movements`, `stock_reservations`, `stock_counts`, `stock_count_items` | Real-time stock balances, reservations, batch expiry tracking, and stock auditing. |
| **Sales & Returns** | `sales`, `sale_items`, `sale_returns`, `sale_return_items` | Cashier invoicing, cost snapshots, refunds, and restocking workflows. |
| **Procurement** | `suppliers`, `purchase_orders`, `purchase_order_items`, `goods_receipts`, `goods_receipt_items` | Supplier management, PO lifecycle, and warehouse goods receiving. |
| **Transfers** | `stock_transfers`, `stock_transfer_items`, `transfer_receipts`, `transfer_receipt_items` | Inter-warehouse stock movement with approval and partial receipt tracking. |
| **Financials** | `payments`, `expenses` | Cash/card/bank inflows & outflows linked to sales, refunds, POs, and branch expenses. |
| **System & Ops** | `alerts`, `audit_logs`, `idempotency_keys` | Operational alerts, change history (`old_values`/`new_values`), and idempotent API execution. |

### Entity Relationship Diagram (ERD)
> You can view the full schema diagram in [`docs/DDB_ERD.pdf`](docs/DDB_ERD.pdf).
<!-- Tip: Export your PDF as PNG and uncomment the line below to display it directly in GitHub -->
<!-- ![DIMS ERD](docs/erd.png) -->

---

## Repository Structure

```text
DIMS/
├── docs/
│   ├── DDB_ERD.pdf                 # Entity Relationship Diagram
│   └── architecture.md             # Cluster topology, replication, and partitioning notes
├── docker/
│   ├── docker-compose.yml          # Multi-node CockroachDB cluster setup
│   └── init-cluster.sh             # Cluster initialization script
├── sql/
│   ├── 01_schema.sql               # DDL: Tables, PKs, FKs, Constraints, and Indexes
│   ├── 02_partitioning.sql         # Zone configurations / Geo-partitioning (if applicable)
│   ├── 03_seed.sql                 # Sample seed data for testing
│   └── 04_queries.sql              # Core transactional queries & analytical reports
├── scripts/
│   └── fault_tolerance_test.sh     # High-availability & node-failure simulation
├── .env.example                    # Environment variables template
├── .gitignore
└── README.md
```

---

## Getting Started

### Prerequisites
* [Docker](https://www.docker.com/) & Docker Compose
* Git

### 1. Clone the Repository
```bash
git clone https://github.com/shvwkyyyyy/DIMS.git
cd DIMS
```

### 2. Spin Up the CockroachDB Cluster
```bash
docker compose -f docker/docker-compose.yml up -d
```

### 3. Initialize the Cluster & Load the Schema
```bash
# Initialize the cluster (first time only)
docker exec -it roach1 ./cockroach init --insecure

# Run schema and seed scripts
docker exec -i roach1 ./cockroach sql --insecure < sql/01_schema.sql
docker exec -i roach1 ./cockroach sql --insecure < sql/03_seed.sql
```

### 4. Access the CockroachDB Admin UI
Open your browser and navigate to:
* **DB Console:** `http://localhost:8080`

---

## Testing Fault Tolerance

To verify high availability in a 3-node cluster:
1. Stop one node:
   ```bash
   docker stop roach2
   ```
2. Run read/write queries against `roach1` or `roach3` — the cluster continues serving requests without data loss.
3. Bring the node back online:
   ```bash
   docker start roach2
   ```
   The node automatically rejoins the cluster and catches up on missed Raft logs.

---

## Contributors
* **[@shvwkyyyyy](https://github.com/shvwkyyyyy)** — Database Design & Distributed Architecture