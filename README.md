# DIMS — Distributed Inventory Management System

[![CockroachDB](https://img.shields.io/badge/Database-CockroachDB%20v23.1-6933FF?logo=cockroachlabs&logoColor=white)](https://www.cockroachlabs.com/)
[![Kubernetes](https://img.shields.io/badge/Orchestration-Kubernetes%20(kind)-326CE5?logo=kubernetes&logoColor=white)](https://kind.sigs.k8s.io/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI%20%2B%20SQLAlchemy%202.0-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![HAProxy](https://img.shields.io/badge/Load%20Balancer-HAProxy%202.9-005571)](https://www.haproxy.org/)

**DIMS (Distributed Inventory Management System)** is a multi-branch, multi-warehouse inventory management application built on **CockroachDB v23.1**, **Kubernetes (`kind`)**, **HAProxy**, and **FastAPI**.

It is designed as a **modular monolith** where both the **REST API** and **CLI** call the exact same business services and `SERIALIZABLE` database transactions, demonstrating how real applications handle distributed SQL consistency, `SQLSTATE 40001` serialization retries, idempotent writes, and automatic node failover.

---

## Table of Contents

1. [Project Overview & Architecture](#1-project-overview--architecture)
2. [Key Distributed Database Design Decisions](#2-key-distributed-database-design-decisions)
3. [Repository Structure](#3-repository-structure)
4. [Installation & Setup Guide](#4-installation--setup-guide)
5. [Quick API Walkthrough](#5-quick-api-walkthrough)
6. [Testing Fault Tolerance & Self-Healing](#6-testing-fault-tolerance--self-healing)
7. [Roadmap & Current Progress](#7-roadmap--current-progress)
8. [Production Hardening Notes](#8-production-hardening-notes)
9. [Documentation & Contributors](#9-documentation--contributors)

---

## 1. Project Overview & Architecture

```text
                        ┌──────────────────────┐
                        │    Client / Locust   │
                        │    & Typer CLI       │
                        └──────────┬───────────┘
                                   │ HTTP (port 8080)
                                   ▼
                        ┌──────────────────────┐
                        │        Nginx         │  HTTP Load Balancer
                        └──────────┬───────────┘
                   ┌───────────────┼───────────────┐
                   ▼               ▼               ▼
             ┌──────────┐    ┌──────────┐    ┌──────────┐
             │ FastAPI  │    │ FastAPI  │    │ FastAPI  │  3× Stateless Pods
             │  Pod 1   │    │  Pod 2   │    │  Pod 3   │  (sync `def` threadpool + retries)
             └────┬─────┘    └────┬─────┘    └────┬─────┘
                  └───────────────┼───────────────┘
                                  │ SQL / TCP (port 26257)
                                  ▼
                    ┌───────────────────────────┐
                    │   HAProxy (2 Replicas)    │  TCP Load Balancer + /health?ready=1
                    │  (dims-worker & worker2)  │  + dynamic K8s DNS (`resolvers k8s`)
                    └──────┬──────┬──────┬──────┘
                           │      │      │
          ┌────────────────┘      │      └────────────────┐
          ▼                       ▼                       ▼
┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│  cockroachdb-0   │    │  cockroachdb-1   │    │  cockroachdb-2   │
│  (dims-worker)   │◄──►│  (dims-worker3)  │◄──►│  (dims-worker2)  │
│    PVC Storage   │    │    PVC Storage   │    │    PVC Storage   │
└──────────────────┘    └──────────────────┘    └──────────────────┘
       3-Node CockroachDB v23.1 StatefulSet (Raft Quorum = 2/3)
```

### Why Each Layer Exists

- **CockroachDB v23.1 (`StatefulSet`, 3 Replicas):** Splits data into 64 MiB **Ranges** replicated 3 ways via **Raft consensus**. With 3 nodes, any write needs a **quorum of 2**, so the cluster survives a node crash with zero lost commits. Required `podAntiAffinity` guarantees each database pod runs on a separate Kubernetes worker node (`dims-worker`, `dims-worker2`, `dims-worker3`), each with its own PersistentVolumeClaim (`datadir`). When a pod dies, Kubernetes automatically spins up a replacement and reattaches its disk.
- **HAProxy (`Deployment`, 2 Replicas):** Eliminates the database proxy single point of failure. Polls `/health?ready=1` on port `8080` every 2 seconds and stops routing new SQL connections to unhealthy nodes. Uses `resolvers k8s` (`hold valid 10s`) to dynamically re-resolve Pod IPs when Kubernetes replaces a deleted CockroachDB pod.
- **FastAPI (`app/`, plain `def` endpoints):** Stateless application tier with `X-Served-By: <POD_NAME>` headers on every response. Database routes use synchronous **`def`** (not `async def`) so blocking SQLAlchemy calls and retry backoff sleeps run in FastAPI's threadpool without freezing the event loop.
- **Modular Monolith (`app/services/`):** Both the FastAPI routers (`app/api/`) and the Typer CLI (`app/cli.py`) invoke the exact same service layer so business rules and transactions are never duplicated.

---

## 2. Key Distributed Database Design Decisions

### A. Distributed Schema (`migrations/001_initial_schema.sql`)
1. **Random UUIDv4 Primary Keys (`gen_random_uuid()`):** Eliminates sequential `SERIAL` write hotspots by scattering inserts evenly across all 3 CockroachDB nodes.
2. **Composite PK `(warehouse_id, variant_id)` on `inventory_balances`:** Since every stock lookup and deduction queries `(warehouse_id, variant_id)`, making this pair the primary key avoids a 2-hop secondary index lookup on the hottest table. Enforces `CHECK (qty_on_hand >= 0 AND qty_reserved >= 0 AND qty_on_hand >= qty_reserved)` at the database level.
3. **Atomic Stock Upsert (`ON CONFLICT DO UPDATE`):** Stock increments/adjustments in `app/services/inventory_service.py` execute in one atomic statement to prevent `23505` insert races, catching `23514` (`CHECK` violation) and returning a clean `409 Conflict`.
4. **Hash-Sharded Timestamp Indexes (`USING HASH WITH (bucket_count = 6)`):** Applied on `stock_movements(created_at DESC)` and `sales(created_at DESC)` (6 buckets = 2× our 3 nodes) so monotonic timestamps do not create single-range write hotspots.
5. **Partial Unique Index on Barcodes:** `UNIQUE (barcode) WHERE barcode IS NOT NULL` allows multiple unbarcoded variants while still preventing duplicate real barcodes.
6. **CockroachDB Row-Level TTL & HLC Clocks:** `idempotency_keys` uses `WITH (ttl_expiration_expression = 'expires_at', ttl_job_cron = '@hourly')` for automatic distributed cleanup, and ORM `updated_at` columns rely on CockroachDB's Hybrid Logical Clock (`func.now()`) rather than pod local clocks.

### B. Transaction Retry, Idempotency & Failover (`app/db/transactions.py`)
`run_transaction(fn, idempotent=...)` classifies database failures into 3 strict branches:

| Failure Type | Example | Behavior |
|---|---|---|
| **Serialization Conflict** | `SQLSTATE 40001` | **Always retried** (guaranteed rolled back by CockroachDB) using exponential backoff + random jitter on a **fresh** SQLAlchemy `Session`. |
| **Ambiguous Commit / Node Crash** | `SQLSTATE 40003`, `57P01`, or TCP socket drop (`sqlstate=None`) | **Retried ONLY when `idempotent=True`** (reads or writes protected by `idempotency_keys`). Prevents double-applying non-idempotent writes if a node died right after committing. |
| **Permanent SQL Errors** | `28P01` (auth), `3D000` (missing DB), `23514` (`CHECK`) | **Fails immediately** with zero wasted retries. |

`execute_idempotent()` checks and writes `idempotency_keys` (key, SHA-256 `request_hash`, HTTP status, JSON response) **inside the exact same `SERIALIZABLE` transaction** as the business write.

---

## 3. Repository Structure

```text
DIMS/
├── app/
│   ├── api/                    # Thin FastAPI routers (plain `def` endpoints + auth deps)
│   │   ├── auth.py             # /auth/login, /auth/users, /auth/me
│   │   ├── catalog.py          # /products, /variants
│   │   ├── deps.py             # Bearer JWT + role guard + Idempotency-Key header
│   │   ├── inventory.py        # /inventory, /inventory/low-stock, /movements, /adjust
│   │   └── locations.py        # /branches, /warehouses
│   ├── db/
│   │   ├── models.py           # Lean SQLAlchemy 2.0 ORM models (15 tables, HLC timestamps)
│   │   ├── pool.py             # psycopg3 engine (pool_pre_ping=True, pool_recycle=300)
│   │   └── transactions.py     # run_transaction() retry/failover + execute_idempotent()
│   ├── domain/
│   │   ├── exceptions.py       # Domain exceptions mapped to HTTP 400/401/403/404/409/503
│   │   └── schemas.py          # Pydantic v2 request/response schemas
│   ├── services/               # Shared business logic (used by both API and CLI)
│   │   ├── auth_service.py
│   │   ├── catalog_service.py
│   │   ├── inventory_service.py
│   │   └── location_service.py
│   ├── cli.py                  # Typer CLI (shares app/services/)
│   ├── config.py               # pydantic-settings configuration
│   └── main.py                 # FastAPI entrypoint (/health, /docs, X-Served-By header)
├── docs/
│   ├── DDB ERD.pdf             # Full system ERD diagram (PDF)
│   ├── DDB_FR & NFR.pdf        # Functional & Non-Functional Requirements
│   ├── dims_erd.md             # Mermaid ERD documentation + CockroachDB constraints
│   └── dims_erd.mmd            # Standalone Mermaid ERD source
├── k8s/
│   ├── kind-config.yaml        # 1 control-plane + 3 worker nodes + host port mappings
│   ├── cockroachdb.yaml        # 3-node StatefulSet + Anti-Affinity + PVCs + Init Job
│   └── haproxy.yaml            # 2-replica HAProxy Deployment + k8s DNS resolver + Stats UI
├── migrations/
│   └── 001_initial_schema.sql  # Source-of-truth CockroachDB v23.1 schema (15 core tables)
├── scripts/                    # Load & fault-tolerance test scripts (upcoming)
├── .env.example                # Environment variables template
├── .gitignore
├── Makefile                    # 1-command cluster, venv, migration, and API helpers
├── README.md
└── requirements.txt
```

---

## 4. Installation & Setup Guide

### Prerequisites
- **Docker** (running daemon)
- **`kind`** (Kubernetes in Docker)
- **`kubectl`**
- **Python 3.12+** (`python3-venv`)
- **`make`**

### Step 1: Clone & Set Up Python Environment
```bash
git clone https://github.com/shvwkyyyyy/DIMS.git
cd DIMS
cp .env.example .env
make venv
```

### Step 2: Pull Base Images & Start the 4-Node Kubernetes Cluster
```bash
docker pull cockroachdb/cockroach:v23.1.17
docker pull haproxy:2.9-alpine
make up
```
> **Note:** `make up` creates a 4-node `kind` cluster (`1 control-plane + 3 workers`), imports the pulled Docker images directly into each `kind` node's `containerd` store via `ctr` (so `kind` doesn't need outbound proxy access to Docker Hub), deploys the 3-node CockroachDB `StatefulSet` + 2 HAProxy replicas, and waits until all pods are `Ready`.

### Step 3: Apply the Database Schema & Check Cluster Health
```bash
make migrate
make status
```
Verify in the output of `make status` that:
- `cockroachdb-0`, `cockroachdb-1`, and `cockroachdb-2` are scheduled on **3 different worker nodes** (`dims-worker`, `dims-worker2`, `dims-worker3`).
- Both `haproxy` pods are `Running` across separate workers.
- `cockroach node status` reports all 3 nodes with `is_available = true` and `is_live = true`.

### Step 4: Seed Initial Admin & Run the FastAPI Server
```bash
make seed-admin
make run-api
```
*(Default seeded admin credentials: `admin` / `admin123` — CLI-only bootstrap so no unauthenticated `/bootstrap` route is exposed over HTTP.)*

### Step 5: Open Dashboards & API Docs
- **Swagger / OpenAPI Docs:** `http://localhost:8000/docs`
- **CockroachDB DB Console:** `http://localhost:8081` (ranges, Raft replicas, per-node SQL QPS)
- **HAProxy Stats Dashboard:** `http://localhost:8404` (live green/red backend node status)
- **HAProxy SQL Port (host):** `localhost:26257`

---

## 5. Quick API Walkthrough

```bash
# 1. Health check (returns serving pod + connected CockroachDB node_id)
curl -s http://localhost:8000/health

# 2. Authenticate and store JWT token
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

# 3. Create Branch, Warehouse, Product, and Variant
BRANCH_ID=$(curl -s -X POST http://localhost:8000/branches \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"code":"BR-CAI","name":"Cairo Main Branch"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

WH_ID=$(curl -s -X POST http://localhost:8000/warehouses \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"branch_id\":\"$BRANCH_ID\",\"code\":\"WH-CAI-1\",\"name\":\"Cairo Central Warehouse\"}" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

PROD_ID=$(curl -s -X POST http://localhost:8000/products \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"category":"Electronics","brand":"Acme","name":"Wireless Scanner"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

VAR_ID=$(curl -s -X POST http://localhost:8000/variants \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"product_id\":\"$PROD_ID\",\"sku\":\"SCN-001\",\"cost_price\":\"50.00\",\"sell_price\":\"85.00\",\"min_stock_level\":10}" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

# 4. Idempotent stock adjustment (+50 sent twice with the same Idempotency-Key -> stays 50!)
curl -s -X POST http://localhost:8000/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: init-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":50}"

curl -s -X POST http://localhost:8000/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: init-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":50}"

# 5. Negative stock is rejected atomically (returns 409 InsufficientStockError)
curl -i -s -X POST http://localhost:8000/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: bad-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":-999}"
```

---

## 6. Testing Fault Tolerance & Self-Healing

### Test 1: Automatic Kubernetes Pod Replacement (Self-Healing)
While sending requests to the API, delete one CockroachDB pod:
```bash
kubectl delete pod cockroachdb-2
```
1. **HAProxy (`http://localhost:8404`)** marks `crdb2` **DOWN** within ~4 seconds and routes traffic to `cockroachdb-0` and `cockroachdb-1` (2/3 Raft quorum intact).
2. **`run_transaction()`** recovers any dropped in-flight connection for idempotent requests seamlessly.
3. **Kubernetes `StatefulSet`** spins up a fresh `cockroachdb-2` on `dims-worker2`, reattaches its PVC, catches up via Raft, and HAProxy puts it back in rotation automatically (`resolvers k8s`).

### Test 2: Sustained Node Outage (60+ Seconds)
To demonstrate uninterrupted operation while a node remains offline:
```bash
kubectl scale statefulset cockroachdb --replicas=2
# ...run reads/writes while 1 node is down...
kubectl scale statefulset cockroachdb --replicas=3
```

To tear down the entire cluster cleanly when finished:
```bash
make down
```

---

## 7. Roadmap & Current Progress

- [x] **Infrastructure:** 4-node `kind` cluster (`1 control-plane + 3 workers`), 3-node CockroachDB v23.1 `StatefulSet` with anti-affinity & PVCs, 2-replica HAProxy, and `Makefile` automation.
- [x] **Distributed Schema:** 15-table core schema with UUIDv4 PKs, composite `inventory_balances` PK, hash-sharded indexes, and Row-Level TTL on `idempotency_keys`.
- [x] **Reliability Layer:** SQLAlchemy 2.0 + `psycopg` v3 pool (`pool_pre_ping`, `pool_recycle=300`) + 3-branch `run_transaction()` + `execute_idempotent()`.
- [x] **Phase 4A (Implemented & Verified):** Auth/RBAC (`bcrypt` + JWT), Branches & Warehouses, Products & Variants, Inventory adjustments, movements & low-stock alerts, and `seed-admin` CLI.
- [ ] **Phase 4B:** Sales (`POST /sales` with sorted `FOR UPDATE` locking), Purchasing (`suppliers`, `purchase-orders`, partial `receive`), Multi-Warehouse Stock Transfers, Summary Reports (`?stale=true` follower reads), and full Typer CLI.
- [ ] **Phase 5:** `Dockerfile` + 3× FastAPI Pods (with K8s `Secret` for `JWT_SECRET`) + Nginx HTTP Load Balancer on `localhost:8080`.
- [ ] **Phase 6:** Locust load testing (RPS, p50/p95/p99 latency), hot-row `40001` contention test, concurrent insertion test, and node-kill stress test report.

---

## 8. Production Hardening Notes

For local Kubernetes development and coursework demonstration, CockroachDB runs with `--insecure` and plain HTTP inside `kind`. Before deploying to production:
- Enable CockroachDB node-to-node and client TLS (`--certs-dir`) with Kubernetes Secrets.
- Create a dedicated least-privilege database user instead of `root`.
- Store `JWT_SECRET` in a Kubernetes `Secret` and terminate HTTPS TLS at Nginx/Ingress.

---

## 9. Documentation & Contributors

- **Requirements Specification:** [`docs/DDB_FR & NFR.pdf`](docs/DDB_FR%20%26%20NFR.pdf)
- **Full System ERD (PDF):** [`docs/DDB ERD.pdf`](docs/DDB%20ERD.pdf)
- **ERD Source & Constraints:** [`docs/dims_erd.md`](docs/dims_erd.md) / [`docs/dims_erd.mmd`](docs/dims_erd.mmd)

### Contributors
* **[@shvwkyyyyy](https://github.com/shvwkyyyyy)** — Database Design & Distributed Architecture
