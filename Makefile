CLUSTER_NAME := dims
PYTHON ?= .venv/bin/python

.PHONY: venv up down load-infra-images migrate seed-admin run-api status

venv:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt

up:
	kind create cluster --name $(CLUSTER_NAME) --config k8s/kind-config.yaml
	$(MAKE) load-infra-images
	kubectl apply -f k8s/cockroachdb.yaml -f k8s/haproxy.yaml
	kubectl wait --for=condition=complete job/cockroachdb-init --timeout=180s
	kubectl wait --for=condition=ready pod -l app=cockroachdb --timeout=180s
	kubectl wait --for=condition=ready pod -l app=haproxy --timeout=120s

load-infra-images:
	@set -e; \
	TMP_DIR=$$(mktemp -d); \
	trap 'rm -rf "$$TMP_DIR"' EXIT; \
	docker save -o "$$TMP_DIR/crdb.tar" cockroachdb/cockroach:v23.1.17; \
	docker save -o "$$TMP_DIR/haproxy.tar" haproxy:2.9-alpine; \
	for node in $$(kind get nodes --name $(CLUSTER_NAME)); do \
		echo "Loading infra images into $$node..."; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/crdb.tar"; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/haproxy.tar"; \
	done

migrate:
	kubectl exec -i cockroachdb-0 -- /cockroach/cockroach sql --insecure --host=haproxy:26257 < migrations/001_initial_schema.sql

seed-admin:
	$(PYTHON) -m app.cli seed-admin

run-api:
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

status:
	kubectl get nodes -o wide
	@echo ""
	kubectl get pods -o wide
	@echo ""
	kubectl exec cockroachdb-0 -- /cockroach/cockroach node status --insecure

down:
	kind delete cluster --name $(CLUSTER_NAME)
