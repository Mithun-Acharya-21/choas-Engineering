# ChaosEngine AI — M1B-A Toxiproxy Infrastructure Design

**Repository:** `choas-Engineering-platform`  
**Phase:** M1B-A — Real Toxiproxy Infrastructure Setup  
**Date:** November 28, 2026  

---

## 1. Inspection Findings

- **`docker-compose.yml`:** Defines `postgres` (`postgres:16-alpine`, `chaosengine-postgres`, volume `postgres_data`) and `backend` (`backend/Dockerfile`, note: `backend/Dockerfile` does not yet exist) on bridge network `chaosengine-network`.
- **`docker-compose.observability.yml`:** Defines `otel-collector`, `prometheus`, `jaeger`, `loki`, `grafana`.
- **Kubernetes Sidecar Convention (`backend/app/domains/sandbox/k8s_builder.py`):**
  - Uses pinned image `ghcr.io/shopify/toxiproxy:2.9.0`.
  - Runs with args `["-host=0.0.0.0", "-proxy-host=0.0.0.0"]`.
  - Management API port: `8474`.
  - Data-plane proxy ingress: `8080` (in-pod) / configurable port range (`20000-20020`) for local Compose experiments.
- **Database Preservation:** `chaosengine-postgres` is currently running and healthy with `postgres_data` (`choas-engineering-platform_postgres_data`) containing M1A-R8/R9 data. All Compose additions must preserve `postgres` and `postgres_data` untouched.

---

## 2. Architecture & Service Communication

```text
Host / Control Plane (127.0.0.1)
  │
  ├── Toxiproxy Management API (127.0.0.1:8474 -> toxiproxy:8474)
  │     Creates/deletes proxies & injects toxics
  │
  └── Data-Plane Traffic (127.0.0.1:20000-20020 -> toxiproxy:20000-20020)
        │
        ▼ (Docker bridge network: chaosengine-network)
  [chaosengine-toxiproxy] (ghcr.io/shopify/toxiproxy:2.9.0)
        │
        ▼ upstream: sample-target:8081
  [chaosengine-sample-target] (Internal only, port 8081, not published to host)
```

### Design Decisions
1. **Loopback-Only Host Bindings:** Bind `127.0.0.1:8474:8474` and `127.0.0.1:20000-20020:20000-20020` so neither the Toxiproxy control plane nor data-plane ports are exposed on `0.0.0.0`.
2. **Internal-Only Target Service:** `sample-target` exposes port `8081` only on `chaosengine-network` (not published to the host), ensuring traffic from the host tests passes through Toxiproxy rather than bypassing it.
3. **Health Checks:**
   - `toxiproxy`: Native `/toxiproxy-cli list` healthcheck (zero external binary dependencies).
   - `sample-target`: Python stdlib HTTP check against `http://127.0.0.1:8081/health`.
4. **Target Service Capabilities (`services/sample-target/app.py`):**
   - `GET /health`: Predictable healthcheck returning `{"status": "ok", "service": "sample-target"}`.
   - `GET /api/ping`, `POST /api/echo`, `GET /api/work`: Returns identifiable JSON (`service`, `request_id`, `method`, `path`, `timestamp`) and logs every incoming request to stdout for traffic verification.
