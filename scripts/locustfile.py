"""Locust load test for DIMS (Nginx -> 3x FastAPI -> 2x HAProxy -> 3x CockroachDB)."""

import json
import os
import random
import urllib.error
import urllib.request
import uuid

from locust import HttpUser, between, events, task

USERNAME = os.getenv("DIMS_USERNAME", "admin")
PASSWORD = os.getenv("DIMS_PASSWORD", "admin123")

STATE: dict = {
    "token": None,
    "warehouse_ids": [],
    "variant_ids": [],
}


def _host_api(
    base_url: str,
    method: str,
    path: str,
    body: dict | None = None,
    token: str | None = None,
    idem_key: str | None = None,
) -> tuple[int, dict | list]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if idem_key:
        headers["Idempotency-Key"] = idem_key
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", data=data, headers=headers, method=method
    )
    try:
        with opener.open(req, timeout=15) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        return exc.code, json.loads(raw) if raw else {}


@events.test_start.add_listener
def setup_load_data(environment, **kwargs) -> None:
    host = environment.host or "http://localhost:8080"
    st, login = _host_api(
        host, "POST", "/auth/login", {"username": USERNAME, "password": PASSWORD}
    )
    if st != 200:
        raise RuntimeError(f"Locust setup login failed: {st} {login}")
    token = login["access_token"]
    STATE["token"] = token

    run_tag = uuid.uuid4().hex[:6].upper()
    st, branch = _host_api(
        host,
        "POST",
        "/branches",
        {"code": f"LD-BR-{run_tag}", "name": f"Load Branch {run_tag}"},
        token=token,
    )
    if st != 201:
        raise RuntimeError(f"Branch setup failed: {st} {branch}")

    wh_ids = []
    for i in range(3):
        st, wh = _host_api(
            host,
            "POST",
            "/warehouses",
            {
                "branch_id": branch["id"],
                "code": f"LD-WH-{run_tag}-{i}",
                "name": f"Load WH {run_tag}-{i}",
            },
            token=token,
        )
        if st == 201:
            wh_ids.append(wh["id"])

    st, prod = _host_api(
        host,
        "POST",
        "/products",
        {"category": "LoadTest", "brand": "DIMS", "name": f"Load Product {run_tag}"},
        token=token,
    )
    if st != 201:
        raise RuntimeError(f"Product setup failed: {st} {prod}")

    var_ids = []
    for i in range(10):
        st, var = _host_api(
            host,
            "POST",
            "/variants",
            {
                "product_id": prod["id"],
                "sku": f"LD-{run_tag}-{i:02d}",
                "cost_price": "15.00",
                "sell_price": "29.99",
                "min_stock_level": 10,
            },
            token=token,
        )
        if st == 201:
            var_ids.append(var["id"])

    # Seed stock across all 3 warehouses x 10 variants
    for wid in wh_ids:
        for vid in var_ids:
            _host_api(
                host,
                "POST",
                "/inventory/adjust",
                {"warehouse_id": wid, "variant_id": vid, "qty_delta": 100},
                token=token,
                idem_key=f"ld-seed-{wid}-{vid}",
            )

    STATE["warehouse_ids"] = wh_ids
    STATE["variant_ids"] = var_ids


class DIMSUser(HttpUser):
    wait_time = between(0.05, 0.2)

    def on_start(self) -> None:
        self.client.trust_env = False
        self.headers = {"Authorization": f"Bearer {STATE['token']}"}

    @task(3)
    def list_products(self) -> None:
        self.client.get("/products?limit=20", headers=self.headers, name="/products")

    @task(3)
    def list_inventory(self) -> None:
        wid = random.choice(STATE["warehouse_ids"])
        self.client.get(
            f"/inventory?warehouse_id={wid}&limit=20",
            headers=self.headers,
            name="/inventory",
        )

    @task(2)
    def list_movements(self) -> None:
        wid = random.choice(STATE["warehouse_ids"])
        self.client.get(
            f"/inventory/movements?warehouse_id={wid}&limit=20",
            headers=self.headers,
            name="/inventory/movements",
        )

    @task(2)
    def adjust_inventory(self) -> None:
        wid = random.choice(STATE["warehouse_ids"])
        vid = random.choice(STATE["variant_ids"])
        headers = {**self.headers, "Idempotency-Key": str(uuid.uuid4())}
        self.client.post(
            "/inventory/adjust",
            json={"warehouse_id": wid, "variant_id": vid, "qty_delta": 1},
            headers=headers,
            name="/inventory/adjust",
        )

    @task(1)
    def health(self) -> None:
        self.client.get("/health", name="/health")
