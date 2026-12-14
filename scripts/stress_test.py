"""DIMS Concurrency, 40001 Contention, and Idempotency Stress Test Suite."""

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

BASE_URL = os.getenv("DIMS_BASE_URL", "http://localhost:8080")
USERNAME = os.getenv("DIMS_USERNAME", "admin")
PASSWORD = os.getenv("DIMS_PASSWORD", "admin123")

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api_call(
    method: str,
    path: str,
    body: dict | None = None,
    token: str | None = None,
    idem_key: str | None = None,
) -> tuple[int, str | None, dict | list | str]:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}", data=data, headers=headers, method=method
    )
    try:
        with _OPENER.open(req, timeout=20) as resp:
            raw = resp.read().decode()
            served_by = resp.headers.get("X-Served-By") or resp.headers.get("x-served-by")
            return resp.status, served_by, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        served_by = exc.headers.get("X-Served-By") or exc.headers.get("x-served-by")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = raw
        return exc.code, served_by, parsed


def main() -> None:
    run_tag = uuid.uuid4().hex[:8].upper()
    print(f"=== DIMS Stress Test Suite (run={run_tag}, target={BASE_URL}) ===")

    st, _, login = api_call(
        "POST", "/auth/login", {"username": USERNAME, "password": PASSWORD}
    )
    assert st == 200, f"Login failed: {st} {login}"
    token = login["access_token"]

    st, _, branch = api_call(
        "POST",
        "/branches",
        {"code": f"ST-BR-{run_tag}", "name": f"Stress Branch {run_tag}"},
        token=token,
    )
    assert st == 201, f"Branch create failed: {st} {branch}"

    st, _, wh = api_call(
        "POST",
        "/warehouses",
        {
            "branch_id": branch["id"],
            "code": f"ST-WH-{run_tag}",
            "name": f"Stress Warehouse {run_tag}",
        },
        token=token,
    )
    assert st == 201, f"Warehouse create failed: {st} {wh}"
    wh_id = wh["id"]

    st, _, prod = api_call(
        "POST",
        "/products",
        {"category": "StressTest", "brand": "DIMS", "name": f"Stress Item {run_tag}"},
        token=token,
    )
    assert st == 201, f"Product create failed: {st} {prod}"
    prod_id = prod["id"]

    # -------------------------------------------------------------------------
    # Test 1A: Parallel Insertions (120 concurrent variants across 30 threads)
    # -------------------------------------------------------------------------
    n_inserts = 120
    print(f"\n[Test 1A] Parallel Insertions: {n_inserts} variants across 30 threads...")
    t0 = time.perf_counter()

    def _insert_variant(i: int) -> tuple[int, str | None, str | None]:
        st_v, pod, data = api_call(
            "POST",
            "/variants",
            {
                "product_id": prod_id,
                "sku": f"ST-{run_tag}-{i:04d}",
                "cost_price": "10.00",
                "sell_price": "19.99",
                "min_stock_level": 5,
            },
            token=token,
        )
        vid = data["id"] if isinstance(data, dict) and "id" in data else None
        return st_v, pod, vid

    with ThreadPoolExecutor(max_workers=30) as ex:
        results_1a = list(ex.map(_insert_variant, range(n_inserts)))

    dt_1a = time.perf_counter() - t0
    statuses_1a = Counter(r[0] for r in results_1a)
    pods_1a = Counter(r[1] for r in results_1a if r[1])
    variant_ids = [r[2] for r in results_1a if r[2]]
    print(
        f"  Results: statuses={dict(statuses_1a)}, elapsed={dt_1a:.2f}s "
        f"({n_inserts / dt_1a:.1f} req/s), FastAPI pods={dict(pods_1a)}"
    )
    assert statuses_1a[201] == n_inserts, f"Expected {n_inserts}x 201, got {statuses_1a}"
    hot_variant_id = variant_ids[0]

    # -------------------------------------------------------------------------
    # Test 1B: Hot-Row 40001 Contention (seed 20, 50 concurrent -1 deductions)
    # -------------------------------------------------------------------------
    print("\n[Test 1B] Hot-Row 40001 Contention: seed=20, 50 concurrent -1 deductions...")
    st, _, adj_init = api_call(
        "POST",
        "/inventory/adjust",
        {"warehouse_id": wh_id, "variant_id": hot_variant_id, "qty_delta": 20},
        token=token,
        idem_key=f"seed-{run_tag}",
    )
    assert st == 200 and adj_init["qty_on_hand"] == 20, (st, adj_init)

    n_buyers = 50
    barrier_1b = threading.Barrier(n_buyers)

    def _buy_one(i: int) -> tuple[int, str | None]:
        barrier_1b.wait()
        st_b, pod, _ = api_call(
            "POST",
            "/inventory/adjust",
            {"warehouse_id": wh_id, "variant_id": hot_variant_id, "qty_delta": -1},
            token=token,
            idem_key=f"buy-{run_tag}-{i}",
        )
        return st_b, pod

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=n_buyers) as ex:
        results_1b = list(ex.map(_buy_one, range(n_buyers)))
    dt_1b = time.perf_counter() - t0

    statuses_1b = Counter(r[0] for r in results_1b)
    pods_1b = Counter(r[1] for r in results_1b if r[1])
    st_inv, _, inv_after_1b = api_call(
        "GET", f"/inventory?warehouse_id={wh_id}&variant_id={hot_variant_id}", token=token
    )
    assert st_inv == 200 and len(inv_after_1b) == 1
    qty_after_1b = inv_after_1b[0]["qty_on_hand"]
    print(
        f"  Results: statuses={dict(statuses_1b)}, final_qty={qty_after_1b}, "
        f"elapsed={dt_1b:.2f}s, FastAPI pods={dict(pods_1b)}"
    )
    assert qty_after_1b >= 0, "Stock went negative!"
    assert qty_after_1b == 20 - statuses_1b[200], (qty_after_1b, statuses_1b)
    assert statuses_1b[200] == 20 and statuses_1b[409] == 30, statuses_1b

    # -------------------------------------------------------------------------
    # Test 1C: Concurrent Duplicate Idempotency (10 simultaneous +10, SAME key)
    # -------------------------------------------------------------------------
    print("\n[Test 1C] Concurrent Duplicate Idempotency: 10 threads, SAME key (+10)...")
    n_dups = 10
    shared_key = f"dup-{run_tag}"
    barrier_1c = threading.Barrier(n_dups)

    def _dup_adjust(_: int) -> tuple[int, str | None]:
        barrier_1c.wait()
        st_d, pod, _ = api_call(
            "POST",
            "/inventory/adjust",
            {"warehouse_id": wh_id, "variant_id": hot_variant_id, "qty_delta": 10},
            token=token,
            idem_key=shared_key,
        )
        return st_d, pod

    with ThreadPoolExecutor(max_workers=n_dups) as ex:
        results_1c = list(ex.map(_dup_adjust, range(n_dups)))

    statuses_1c = Counter(r[0] for r in results_1c)
    st_inv2, _, inv_after_1c = api_call(
        "GET", f"/inventory?warehouse_id={wh_id}&variant_id={hot_variant_id}", token=token
    )
    assert st_inv2 == 200
    qty_after_1c = inv_after_1c[0]["qty_on_hand"]
    print(
        f"  Results: statuses={dict(statuses_1c)}, qty_before={qty_after_1b}, qty_after={qty_after_1c}"
    )
    assert qty_after_1c == qty_after_1b + 10, (
        f"Expected +10 applied strictly once ({qty_after_1b + 10}), got {qty_after_1c}"
    )

    print("\n=== ALL 3 STRESS TESTS PASSED! ===")


if __name__ == "__main__":
    main()
