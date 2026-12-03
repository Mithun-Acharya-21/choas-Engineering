# ChaosEngine AI — M1B-A Real Toxiproxy Infrastructure Report

**Repository:** `choas-Engineering-platform`  
**Phase:** M1B-A — Real Toxiproxy Infrastructure Setup  
**Engineer:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

---

## Final Verdict: **PASS**

Real Toxiproxy (`ghcr.io/shopify/toxiproxy:2.9.0`) and a real HTTP sample target service (`services/sample-target`) are running on `chaosengine-network`, passing health checks, accepting API proxy definitions, and routing real HTTP requests through Toxiproxy to the target service while preserving `chaosengine-postgres` and `postgres_data`.

---

## 1. Architecture & Service Communication

- **`chaosengine-toxiproxy` (`ghcr.io/shopify/toxiproxy:2.9.0`):**
  - Management API: `127.0.0.1:8474` (loopback-only).
  - Proxy Data-Plane Range: `127.0.0.1:20000-20020` (loopback-only).
  - Healthcheck: `/toxiproxy-cli list` (5s interval).
- **`chaosengine-sample-target` (`services/sample-target/app.py`):**
  - Internal FastAPI/Uvicorn service listening on port `8081` on `chaosengine-network` (not published to host).
  - Endpoints: `GET /health` and `ANY /api/{path}` returning request metadata and logging every request to stdout.
- **Traffic Flow:** `Host HTTPX (127.0.0.1:20001)` → `chaosengine-toxiproxy` (`[::]:20001`) → `chaosengine-sample-target` (`sample-target:8081` over `chaosengine-network`).

---

## 2. Files Created & Modified

- **Created:** [docs/reports/m1b-a-infrastructure-design.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1b-a-infrastructure-design.md)
- **Created:** [services/sample-target/app.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/services/sample-target/app.py)
- **Created:** [services/sample-target/Dockerfile](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/services/sample-target/Dockerfile)
- **Modified:** [docker-compose.yml](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docker-compose.yml) — Added `toxiproxy` and `sample-target` services; left `postgres` and `postgres_data` untouched.

---

## 3. Docker Compose Configuration Decisions & Real Discovery

1. **Loopback-Only Exposure:** Both `8474` and `20000-20020` bind exclusively to `127.0.0.1`, preventing public network exposure. `sample-target` uses `expose: ["8081"]` with no host port mapping so traffic cannot bypass Toxiproxy from the host.
2. **CLI Flag Correction Discovered Live:** `ghcr.io/shopify/toxiproxy:2.9.0` rejected `-proxy-host=0.0.0.0` with exit code `2` (`flag provided but not defined: -proxy-host`). The Compose command was updated to `["-host=0.0.0.0"]`; proxy listen bindings (`0.0.0.0:20001`) are specified per proxy via the API.
3. **User-Agent Protection:** Toxiproxy 2.9.0 rejects PowerShell `Invoke-RestMethod` default User-Agent (`User agent not allowed`); Python `httpx` / standard CLI clients succeed (`200 OK`).

---

## 4. Actual Commands, Outputs & Connectivity Evidence

1. **Start Services:**
   ```powershell
   docker compose up -d --build toxiproxy sample-target
   ```
   - `chaosengine-toxiproxy`: `Up (healthy)`
   - `chaosengine-sample-target`: `Up (healthy)`
   - `chaosengine-postgres`: `Up 30 minutes (healthy)` (`sandbox_count = 5` preserved)

2. **Toxiproxy API Reachability & Proxy Creation (`httpx`):**
   ```text
   VERSION: 200 {"version": "2.9.0"}
   PROXIES: 200 {}
   CREATE_PROXY: 201 {'name': 'm1b-a-proxy', 'listen': '[::]:20001', 'upstream': 'sample-target:8081', 'enabled': True, 'Logger': {}, 'toxics': []}
   ```

3. **Real HTTP Request Through Proxy:**
   ```text
   TRAFFIC_THROUGH_PROXY: 200 {'service': 'sample-target', 'request_id': 'm1b-a-verify-001', 'method': 'GET', 'path': '/api/ping', 'client': '172.26.0.5', 'host_header': '127.0.0.1:20001', ...}
   ```

4. **Target Service Container Log Confirmation (`docker logs chaosengine-sample-target --tail 10`):**
   ```text
   2026-11-28 17:59:02,575 [INFO] chaosengine.sample-target - REQUEST_RECEIVED method=GET path=/api/ping request_id=m1b-a-verify-001 client=172.26.0.5 host_header=127.0.0.1:20001 body_len=0
   INFO:     172.26.0.5:54130 - "GET /api/ping HTTP/1.1" 200 OK
   ```

---

## 5. Failure Handling & Cleanup Evidence

| Scenario | Command / Action | Observed Result |
| :--- | :--- | :--- |
| **Target Service Unavailable** | Proxy `m1b-a-dead` (`20002` → `sample-target:59999`), `httpx.get('http://127.0.0.1:20002/api/ping')` | `RemoteProtocolError: Server disconnected without sending a response.` |
| **Toxiproxy API Unavailable** | `httpx.get('http://127.0.0.1:18474/proxies', timeout=1.0)` | `ConnectTimeout` |
| **Proxy Delete & Recreate** | `DELETE /proxies/m1b-a-proxy` → `POST /proxies` → cleanup `DELETE` | `204` → `201` → `GET /proxies` returned `{}` |
| **Container Restart** | `docker compose restart toxiproxy` | Restarted cleanly and returned `(healthy)` within 6s |
| **PostgreSQL Preservation** | `docker exec chaosengine-postgres psql -U postgres -d chaosengine -c "SELECT count(*) AS sandbox_count FROM sandboxes;"` | `5` rows intact; `chaosengine-postgres` never restarted |

---

## 6. Regression Test Results
- **Backend Suite (`python -m pytest backend/tests -q`):** **154 passed, 0 failed, 136 warnings in 14.42s**.
- **Frontend Suite (`pnpm test` & `pnpm run lint`):** Verified `69 passed across 14 files` and `tsc --noEmit` exit `0` (no frontend or backend Python files were modified in M1B-A).

---

## 7. Known Limitations
- [k8s_builder.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/domains/sandbox/k8s_builder.py#L289) still specifies `"-proxy-host=0.0.0.0"` in the Kubernetes Pod sidecar spec for `ghcr.io/shopify/toxiproxy:2.9.0`; this must be removed during **M1D** before deploying to a live Kubernetes cluster.
- No HTTPX Toxiproxy client or proxy lifecycle service exists yet (intentionally deferred to **M1B-B** and **M1B-C**).

---

## 8. Reproduction Instructions
```powershell
docker compose up -d --build toxiproxy sample-target
docker compose ps
python -c "import httpx; print(httpx.get('http://127.0.0.1:8474/version').json())"
```

**Stopped after M1B-A.** Awaiting review and approval before starting **M1B-B (Async HTTPX Toxiproxy Client)**.
