CLUSTER_NAME := dims
PYTHON ?= .venv/bin/python

.PHONY: venv up down load-infra-images deploy-app migrate seed-admin run-api test-stress test-load status

venv:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt

up:
	kind create cluster --name $(CLUSTER_NAME) --config k8s/kind-config.yaml
	kubectl taint nodes -l tier=db dedicated=db:NoSchedule --overwrite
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
	for node in $$(kubectl get nodes -l tier=db -o jsonpath='{.items[*].metadata.name}'); do \
		echo "Loading CockroachDB image into DB node $$node..."; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/crdb.tar"; \
	done; \
	for node in $$(kubectl get nodes -l tier=app -o jsonpath='{.items[*].metadata.name}'); do \
		echo "Loading HAProxy image into App node $$node..."; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/haproxy.tar"; \
	done

deploy-app:
	docker build -t dims-api:local .
	@set -e; \
	TMP_DIR=$$(mktemp -d); \
	trap 'rm -rf "$$TMP_DIR"' EXIT; \
	docker save -o "$$TMP_DIR/api.tar" dims-api:local; \
	docker save -o "$$TMP_DIR/nginx.tar" nginx:alpine; \
	for node in $$(kubectl get nodes -l tier=app -o jsonpath='{.items[*].metadata.name}'); do \
		echo "Loading FastAPI & Nginx images into App node $$node..."; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/api.tar"; \
		docker exec -i "$$node" ctr --namespace=k8s.io images import - < "$$TMP_DIR/nginx.tar"; \
	done
	kubectl apply -f k8s/fastapi.yaml -f k8s/nginx.yaml
	kubectl rollout restart deployment/fastapi
	kubectl rollout status deployment/fastapi --timeout=120s
	kubectl rollout status deployment/nginx --timeout=60s

migrate:
	kubectl exec -i cockroachdb-0 -- /cockroach/cockroach sql --insecure --host=haproxy:26257 < migrations/001_initial_schema.sql

seed-admin:
	$(PYTHON) -m app.cli seed-admin

run-api:
	$(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

test-stress:
	$(PYTHON) scripts/stress_test.py

test-load:
	NO_PROXY=localhost,127.0.0.1 $$(dirname $(PYTHON))/locust -f scripts/locustfile.py --host=http://localhost:8080 --headless -u 30 -r 10 -t 30s

status:
	kubectl get nodes -L tier -o wide
	@echo ""
	kubectl get pods -o wide
	@echo ""
	kubectl exec cockroachdb-0 -- /cockroach/cockroach node status --insecure

down:
	kind delete cluster --name $(CLUSTER_NAME)
