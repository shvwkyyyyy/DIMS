# DIMS — Distributed Inventory Management System

[![CockroachDB](https://img.shields.io/badge/Database-CockroachDB%20v23.1-6933FF?logo=cockroachlabs&logoColor=white)](https://www.cockroachlabs.com/)
[![Kubernetes](https://img.shields.io/badge/Orchestration-Kubernetes%20(kind)-326CE5?logo=kubernetes&logoColor=white)](https://kind.sigs.k8s.io/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI%20%2B%20SQLAlchemy%202.0-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![HAProxy](https://img.shields.io/badge/Load%20Balancer-HAProxy%202.9-005571)](https://www.haproxy.org/)

**DIMS (Distributed Inventory Management System)** is a multi-branch, multi-warehouse inventory management application built on **CockroachDB v23.1**, **Kubernetes (`kind`)**, **HAProxy**, **FastAPI**, and **Nginx**.

It is designed as a **modular monolith** where both the **REST API** and **CLI** call the exact same business services and `SERIALIZABLE` database transactions, demonstrating how real applications handle distributed SQL consistency, `SQLSTATE 40001` serialization retries, idempotent writes, and automatic node failover.

---

## Table of Contents

1. [Project Overview & Architecture](#1-project-overview--architecture)
2. [Key Distributed Database Design Decisions](#2-key-distributed-database-design-decisions)
3. [Repository Structure](#3-repository-structure)
4. [Installation & Setup Guide](#4-installation--setup-guide)
5. [Quick API Walkthrough](#5-quick-api-walkthrough)
6. [Testing Fault Tolerance & Measured Benchmark Results](#6-testing-fault-tolerance--measured-benchmark-results)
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
                                   │ HTTP (localhost:8080 → NodePort 30080)
                                   ▼
                        ┌──────────────────────┐
                        │   Nginx (tier=app)   │  Layer 7 HTTP Reverse Proxy
                        │    (dims-worker5)    │  (`Connection: close` round-robin)
                        └──────────┬───────────┘
                   ┌───────────────┼───────────────┐
                   ▼               ▼               ▼
             ┌──────────┐    ┌──────────┐    ┌──────────┐
             │ FastAPI  │    │ FastAPI  │    │ FastAPI  │  3× Stateless Pods
             │ worker4  │    │ worker5  │    │ worker6  │  (`tier=app`, sync `def` pool)
             └────┬─────┘    └────┬─────┘    └────┬─────┘
                  └───────────────┼───────────────┘
                                  │ SQL / TCP (port 26257)
                                  ▼
                    ┌───────────────────────────┐
                    │   HAProxy (2 Replicas)    │  TCP Load Balancer + /health?ready=1
                    │  (dims-worker4 & worker6) │  + dynamic K8s DNS (`resolvers k8s`)
                    └──────┬──────┬──────┬──────┘
                           │      │      │
          ┌────────────────┘      │      └────────────────┐
          ▼                       ▼                       ▼
┌──────────────────┐    ┌──────────────────┐    ┌──────────────────┐
│  cockroachdb-0   │    │  cockroachdb-1   │    │  cockroachdb-2   │
│  (dims-worker)   │◄──►│  (dims-worker2)  │◄──►│  (dims-worker3)  │
│  tier=db (PVC)   │    │  tier=db (PVC)   │    │  tier=db (PVC)   │
└──────────────────┘    └──────────────────┘    └──────────────────┘
       3-Node CockroachDB v23.1 StatefulSet (Raft Quorum = 2/3)
```

### Why Each Layer Exists

- **Dedicated Kubernetes Node Pools (`6 Workers + 1 Control Plane`):**
  - **DB Pool (`dims-worker`, `dims-worker2`, `dims-worker3`):** Labeled `tier=db` and tainted with `dedicated=db:NoSchedule` so *only* CockroachDB pods (and `cockroachdb-init`) can schedule here — isolating database Raft heartbeats and disk I/O from noisy API load spikes.
  - **App/Proxy Pool (`dims-worker4`, `dims-worker5`, `dims-worker6`):** Labeled `tier=app`, running the 3 FastAPI pods (1 per worker via strict `podAntiAffinity`), 2 HAProxy pods, and Nginx.
- **CockroachDB v23.1 (`StatefulSet`, 3 Replicas):** Splits data into 64 MiB **Ranges** replicated 3 ways via **Raft consensus**. With 3 nodes, any write needs a **quorum of 2**, so the cluster survives a node crash with zero lost commits. Each pod owns a PersistentVolumeClaim (`datadir`). When a pod dies, Kubernetes automatically spins up a replacement and reattaches its disk.
- **HAProxy (`Deployment`, 2 Replicas):** Eliminates the database proxy single point of failure. Polls `/health?ready=1` on port `8080` every 2 seconds and stops routing new SQL connections to unhealthy nodes. Uses `resolvers k8s` (`hold valid 10s`) to dynamically re-resolve Pod IPs when Kubernetes replaces a deleted CockroachDB pod.
- **FastAPI (`Deployment`, 3 Replicas, plain `def` endpoints):** Stateless application tier with `JWT_SECRET` mounted from a Kubernetes `Secret` (`dims-app-secret`), `POD_NAME` injected via the Downward API into `X-Served-By` headers, and `RollingUpdate` configured with `maxSurge: 0, maxUnavailable: 1` so rollouts replace pods cleanly across the 3 `tier=app` workers. Database routes use synchronous **`def`** (not `async def`) so blocking SQLAlchemy calls and retry backoff sleeps run in FastAPI's threadpool without freezing the event loop.
- **Nginx (`Deployment`, `tier=app`, `NodePort 30080 → localhost:8080`):** Layer 7 HTTP entry point fronting the 3 FastAPI pods. Sets `proxy_set_header Connection "close"` on the internal Nginx → FastAPI hop so `kube-proxy` distributes every HTTP request evenly across all 3 FastAPI pods instead of pinning Keep-Alive connections to one pod.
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
│   ├── kind-config.yaml        # 1 control-plane + 3 tier=db workers + 3 tier=app workers
│   ├── cockroachdb.yaml        # 3-node StatefulSet + taints/tolerations + Anti-Affinity + PVCs
│   ├── haproxy.yaml            # 2-replica HAProxy Deployment (tier=app) + k8s DNS resolver
│   ├── fastapi.yaml            # 3-replica FastAPI Deployment (tier=app) + K8s Secret + Anti-Affinity
│   └── nginx.yaml              # Nginx Layer-7 HTTP proxy (tier=app) -> NodePort 30080 (localhost:8080)
├── migrations/
│   └── 001_initial_schema.sql  # Source-of-truth CockroachDB v23.1 schema (15 core tables)
├── scripts/
│   ├── stress_test.py          # Parallel inserts, 40001 hot-row contention, duplicate idempotency
│   └── locustfile.py           # Locust mixed read/write load test & failover workload
├── .dockerignore
├── .env.example                # Environment variables template
├── .gitignore
├── Dockerfile                  # Python 3.12-slim image for FastAPI pods
├── Makefile                    # 1-command cluster, build, deploy, migration, and test helpers
├── README.md
├── requirements.txt            # Production runtime dependencies
└── requirements-dev.txt        # Load-testing dev dependencies (locust)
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
.venv/bin/pip install -r requirements-dev.txt
```

### Step 2: Pull Base Images & Start the 7-Node Kubernetes Cluster
```bash
docker pull cockroachdb/cockroach:v23.1.17
docker pull haproxy:2.9-alpine
docker pull nginx:alpine
make up
```
> **Note:** `make up` creates a 7-node `kind` cluster (`1 control-plane + 3 tier=db + 3 tier=app`), taints the `tier=db` nodes (`dedicated=db:NoSchedule`), imports CockroachDB/HAProxy images into their respective `kind` nodes via `ctr`, and waits until all pods are `Ready`.

### Step 3: Apply the Database Schema & Seed Initial Admin
```bash
make migrate
make seed-admin
```
*(Default seeded admin credentials: `admin` / `admin123` — CLI-only bootstrap so no unauthenticated `/bootstrap` route is exposed over HTTP.)*

### Step 4: Build & Deploy the 3× FastAPI Pods + Nginx
```bash
make deploy-app
make status
```
Verify in the output of `make status` that:
- `cockroachdb-0`, `cockroachdb-1`, and `cockroachdb-2` run exclusively on `dims-worker`, `dims-worker2`, and `dims-worker3` (`tier=db`).
- The 3 `fastapi` pods run 1-per-node across `dims-worker4`, `dims-worker5`, and `dims-worker6` (`tier=app`), alongside the 2 `haproxy` pods and `nginx`.
- `cockroach node status` reports all 3 nodes with `is_available = true` and `is_live = true`.

### Step 5: Open Dashboards & API Docs
- **API Entry Point (Nginx → 3× FastAPI):** `http://localhost:8080`
- **Swagger / OpenAPI Docs:** `http://localhost:8080/docs`
- **CockroachDB DB Console:** `http://localhost:8081` (ranges, Raft replicas, per-node SQL QPS)
- **HAProxy Stats Dashboard:** `http://localhost:8404` (live green/red backend node status)
- **HAProxy SQL Port (host):** `localhost:26257`

*(Optional for local API dev outside Kubernetes: `make run-api` starts a single Uvicorn instance on `http://localhost:8000`.)*

---

## 5. Quick API Walkthrough

```bash
# 1. Health check (watch X-Served-By rotate across all 3 FastAPI pods!)
curl -i -s http://localhost:8080/health

# 2. Authenticate and store JWT token
TOKEN=$(curl -s -X POST http://localhost:8080/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin123"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['access_token'])")

# 3. Create Branch, Warehouse, Product, and Variant
BRANCH_ID=$(curl -s -X POST http://localhost:8080/branches \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"code":"BR-CAI","name":"Cairo Main Branch"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

WH_ID=$(curl -s -X POST http://localhost:8080/warehouses \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"branch_id\":\"$BRANCH_ID\",\"code\":\"WH-CAI-1\",\"name\":\"Cairo Central Warehouse\"}" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

PROD_ID=$(curl -s -X POST http://localhost:8080/products \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"category":"Electronics","brand":"Acme","name":"Wireless Scanner"}' \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

VAR_ID=$(curl -s -X POST http://localhost:8080/variants \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"product_id\":\"$PROD_ID\",\"sku\":\"SCN-001\",\"cost_price\":\"50.00\",\"sell_price\":\"85.00\",\"min_stock_level\":10}" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")

# 4. Idempotent stock adjustment (+50 sent twice with the same Idempotency-Key -> stays 50!)
curl -s -X POST http://localhost:8080/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: init-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":50}"

curl -s -X POST http://localhost:8080/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: init-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":50}"

# 5. Negative stock is rejected atomically (returns 409 InsufficientStockError)
curl -i -s -X POST http://localhost:8080/inventory/adjust \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: bad-stock-001" \
  -d "{\"warehouse_id\":\"$WH_ID\",\"variant_id\":\"$VAR_ID\",\"qty_delta\":-999}"
```

---

## 6. Testing Fault Tolerance & Measured Benchmark Results

### Running the Test Suite
```bash
# 1. Concurrency, 40001 hot-row contention, and duplicate idempotency suite
make test-stress

# 2. 30-second Locust load test (30 concurrent users across Nginx -> 3x FastAPI -> CockroachDB)
make test-load

# 3. Live node-kill & self-healing test (run in a second terminal during `make test-load`)
kubectl delete pod cockroachdb-2
```

### Measured Results (Verified Against Live 7-Node `kind` Cluster)

#### 1. Concurrency, `40001` Contention & Idempotency (`scripts/stress_test.py`)
| Test | Workload | Result | FastAPI Pod Distribution |
|---|---|---|---|
| **1A. Parallel Insertions** | 120 variants across 30 threads | **`120/120` `201`** in `0.44s` (**273.9 req/s**) | 38 / 49 / 33 across all 3 pods |
| **1B. `40001` Hot-Row Contention** | Seed `20`, 50 concurrent `-1` deductions | **`20` `200` + `30` `409`**, final stock = **`0`** (`0.82s`) | 22 / 15 / 13 across all 3 pods |
| **1C. Duplicate Idempotency** | 10 simultaneous `+10` with **same** `Idempotency-Key` | **`10/10` `200`**, stock increased by **`+10` once** | Clean `SERIALIZABLE` retry handling |

- FastAPI pod logs confirmed real **`SQLSTATE 40001`** serialization conflicts were caught and transparently retried across all 3 pods (`Retryable DB error on attempt 1/9 (sqlstate=40001)...` → `Transaction succeeded after 1 retry attempt(s).`).

#### 2. Sustained Mixed Load Test (`scripts/locustfile.py`, 30 Users, 30s)
- **Total Requests:** `5,801` | **Failures:** **`0 (0.00%)`** | **Throughput:** **`194.30 req/s`**
- **Latency:** `p50 = 10 ms` | `p95 = 42 ms` | `p99 = 55 ms` | `max = 94 ms`
- **Cluster Distribution:** Raft leaseholders for `dims` tables were spread across all 3 CockroachDB nodes (**Node 1: `7`, Node 2: `2`, Node 3: `6`**).

#### 3. Live Node-Kill & Self-Healing Failover (50s Locust, 20 Users, `kubectl delete pod cockroachdb-2` at `t=10s`)
- **Total Requests:** `5,579` | **Failures:** **`0 (0.00%)`** | **Throughput:** **`111.89 req/s`**
- **Latency:** `p50 = 8 ms` | `p95 = 35 ms` | `p99 = 49 ms` *(single `31,084 ms` tail spike during pod drain/lease transfer before transparent retry)*
- **Recovery Observed:**
  - Kubernetes `StatefulSet` recreated `cockroachdb-2` on `dims-worker3` with a new Pod IP (`10.244.4.3 → 10.244.4.4`), reattaching its PVC and rejoining the cluster in **~5 seconds**.
  - HAProxy (`resolvers k8s`) automatically detected the new IP and returned `crdb2` to `UP`.
  - FastAPI logs captured automatic dropped-socket recovery: `Retryable DB error on attempt 1/9 (connection_lost:OperationalError(idempotent=True))...` → `Transaction succeeded after 1 retry attempt(s).`

To tear down the entire cluster cleanly when finished:
```bash
make down
```

---

## 7. Roadmap & Current Progress

- [x] **Infrastructure:** 7-node `kind` cluster (`1 control-plane + 3 tier=db + 3 tier=app`), 3-node CockroachDB v23.1 `StatefulSet` with taints/anti-affinity & PVCs, 2-replica HAProxy, and `Makefile` automation.
- [x] **Distributed Schema:** 15-table core schema with UUIDv4 PKs, composite `inventory_balances` PK, hash-sharded indexes, and Row-Level TTL on `idempotency_keys`.
- [x] **Reliability Layer:** SQLAlchemy 2.0 + `psycopg` v3 pool (`pool_pre_ping`, `pool_recycle=300`) + 3-branch `run_transaction()` + `execute_idempotent()`.
- [x] **Phase 4A (Implemented & Verified):** Auth/RBAC (`bcrypt` + JWT), Branches & Warehouses, Products & Variants, Inventory adjustments, movements & low-stock alerts, and `seed-admin` CLI.
- [x] **Phase 5 (Deployed & Verified):** `Dockerfile` + 3× FastAPI Pods (with K8s `Secret` + `maxSurge: 0, maxUnavailable: 1`) + Nginx HTTP Load Balancer on `localhost:8080`.
- [x] **Phase 6 (Executed & Verified):** Concurrent insertion, `40001` hot-row contention, duplicate idempotency, Locust load testing, and live node-kill self-healing tests.
- [ ] **Phase 4B (Optional Extension):** Sales (`POST /sales` with sorted `FOR UPDATE` locking), Purchasing (`suppliers`, `purchase-orders`, partial `receive`), Multi-Warehouse Stock Transfers, Summary Reports (`?stale=true` follower reads), and full Typer CLI.

---

## 8. Production Hardening Notes

For local Kubernetes development and coursework demonstration, CockroachDB runs with `--insecure` and plain HTTP inside `kind`. Before deploying to production:
- Enable CockroachDB node-to-node and client TLS (`--certs-dir`) with Kubernetes Secrets.
- Create a dedicated least-privilege database user instead of `root`.
- Rotate `JWT_SECRET` in `k8s/fastapi.yaml` (or externalize via sealed secrets) and terminate HTTPS TLS at Nginx/Ingress.

---

## 9. Documentation & Contributors

- **Requirements Specification:** [`docs/DDB_FR & NFR.pdf`](docs/DDB_FR%20%26%20NFR.pdf)
- **Full System ERD (PDF):** [`docs/DDB ERD.pdf`](docs/DDB%20ERD.pdf)
- **ERD Source & Constraints:** [`docs/dims_erd.md`](docs/dims_erd.md) / [`docs/dims_erd.mmd`](docs/dims_erd.mmd)

### Contributors
* **[@shvwkyyyyy](https://github.com/shvwkyyyyy)** — Database Design & Distributed Architecture
* **[@OsamaElsa3dny](https://github.com/OsamaElsa3dny)** — Kubernetes Architecture, FastAPI Implementation, Reliability & Load Testing
