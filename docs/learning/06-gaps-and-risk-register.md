# 06 — Gaps & Risk Register with Phased Roadmap

**Target Audience:** Engineering Leads, SREs, and Platform Architects planning post-M0 implementation milestones.  
**Auditor Classification:** Grounded code inspection ranking architectural risks and engineering debt.

---

## 1. Risk Register & Gap Analysis

---

### Finding 1: In-Memory State Loss on Process Restart (Data Persistence)
- **Priority:** **CRITICAL**
- **Category:** Data Consistency & Reliability Risk
- **Evidence:** `backend/app/domains/sandbox/service.py:38` (`self.sandboxes: Dict[UUID, Sandbox] = {}`), `backend/app/domains/topology/service.py:27` (`self.topologies = {}`).
- **Affected Files:** `sandbox/service.py`, `topology/service.py`, `incident/service.py`, `rca/service.py`.
- **Impact:** Any restart, crash, or deployment of the FastAPI process completely wipes all active sandboxes, topology revisions, incident records, and postmortems from memory.
- **Reproduction:** Start backend, create a sandbox, kill the Uvicorn process, restart, and call `GET /api/v1/sandboxes`. The sandbox list returns empty.
- **Recommended Correction:** Implement SQLAlchemy ORM models mapped to PostgreSQL with Alembic migrations.
- **Dependencies:** None. Should be prioritized in Milestone M1.

---

### Finding 2: Missing `/experiments` API Router & Toxiproxy REST Client
- **Priority:** **CRITICAL**
- **Category:** Architectural Gap & Missing Integration
- **Evidence:** `src/services/api/chaosService.ts` issues calls to `/experiments`, but `backend/app/main.py` has no mounted `experiments` router. No `ToxiproxyClient` exists in `backend/app/`.
- **Affected Files:** `backend/app/main.py`, `backend/app/api/v1/`, `backend/app/domains/sandbox/k8s_builder.py`.
- **Impact:** Clicking "Run Experiment" in the frontend results in an HTTP 404 error. Wire network faults cannot be dynamically configured in running Toxiproxy sidecars.
- **Reproduction:** Call `POST http://localhost:8000/api/v1/experiments/123/run`. FastAPI returns HTTP 404 Not Found.
- **Recommended Correction:** 
  1. Create `backend/app/domains/experiment/toxiproxy_client.py` using `httpx.AsyncClient` to call `http://<pod-ip>:8474/proxies/{proxy}/toxics`.
  2. Implement `backend/app/domains/experiment/service.py` and mount `api/v1/experiments.py`.
- **Dependencies:** Requires reachable Toxiproxy pods in a live cluster or local port-forwarding.

---

### Finding 3: Premature Sandbox `READY` State (Readiness Probe Blindspot)
- **Priority:** **HIGH**
- **Category:** Reliability & Concurrency Risk
- **Evidence:** `backend/app/domains/sandbox/service.py:226-252` sets `sandbox.status = SandboxLifecycleState.READY` and hardcodes `replicas_ready=1` immediately after submitting manifests to the K8s API.
- **Affected Files:** `backend/app/domains/sandbox/service.py`, `backend/app/domains/sandbox/k8s_client.py`.
- **Impact:** The UI shows "Sandbox Ready" while Kubernetes is still pulling container images over the network. If an experiment or traffic is launched immediately, requests fail with connection refused errors.
- **Reproduction:** Deploy onto a cold Kubernetes node; the sandbox reports READY in 50ms while `kubectl get pods` shows `ContainerCreating` or `ImagePullBackOff`.
- **Recommended Correction:** Implement a readiness polling loop or Kubernetes Informer/Watch in `k8s_client.py` that waits until `Deployment.status.ready_replicas == Deployment.spec.replicas`.
- **Dependencies:** Live Kubernetes cluster connection.

---

### Finding 4: Disconnected Telemetry Pipeline (Synthetic vs. Real TSDB)
- **Priority:** **HIGH**
- **Category:** Observability Gap
- **Evidence:** `backend/app/domains/observability/engine.py:15-370` uses mathematical functions (`math.sin`, `random.gauss`) to generate metrics and traces instead of querying Prometheus or Jaeger.
- **Affected Files:** `backend/app/domains/observability/engine.py`, `backend/app/api/v1/telemetry.py`.
- **Impact:** The platform cannot observe real telemetry from custom microservices running in the cluster; incident detection evaluates synthetic data rather than actual socket degradation.
- **Recommended Correction:** Add `PrometheusClient` querying `/api/v1/query_range` and `JaegerClient` querying `/api/traces` to `ObservabilityService`.
- **Dependencies:** Prometheus and Jaeger deployed and reachable.

---

### Finding 5: Unmanaged Asynchronous Task Lifecycle (`asyncio.create_task`)
- **Priority:** **MEDIUM**
- **Category:** Reliability & Resource Cleanup Risk
- **Evidence:** `backend/app/domains/sandbox/service.py:158` uses raw fire-and-forget `asyncio.create_task`.
- **Affected Files:** `backend/app/domains/sandbox/service.py`.
- **Impact:** If unhandled exceptions occur during provisioning, they are not caught cleanly; task references are not tracked, meaning tasks cannot be gracefully cancelled during server shutdown.
- **Recommended Correction:** Maintain a task registry (`set[asyncio.Task]`) or transition long-running jobs to a durable background worker (Celery/ARQ).
- **Dependencies:** None.

---

## 2. Phased Implementation Roadmap (M1 Onwards)

```mermaid
timeline
    title ChaosEngine AI — Implementation Roadmap
    section M1 : Foundations
        PostgreSQL Persistence : SQLAlchemy + Alembic migrations
        Durable State : Replace in-memory dictionaries
    section M2 : Chaos Control Plane
        Toxiproxy Client : Async HTTP client for port 8474
        Experiments Router : /api/v1/experiments endpoints
        Pod Readiness Watcher : Real K8s readiness polling
    section M3 : Real Telemetry
        Prometheus PromQL Client : Scrape live pod metrics
        Jaeger Trace Scraper : Ingest real W3C trace trees
    section M4 : Closed-Loop Verification
        Live Wire Faults : End-to-end chaos to incident to RCA
        Automated Rollback : Toxic auto-deletion on timer expiry
```

### Milestone Breakdown

#### Milestone M1: Enterprise Persistence & State Durability
- Implement PostgreSQL schemas for `tenants`, `users`, `sandboxes`, `topologies`, `incidents`, and `postmortems`.
- Replace in-memory service dictionaries with SQLAlchemy AsyncSession repositories.
- Add database migration scripts using Alembic.

#### Milestone M2: Toxiproxy Control Plane & Experiment Lifecycle
- Build `ToxiproxyClient` in `backend/app/domains/experiment/toxiproxy_client.py`.
- Mount `/api/v1/experiments` router in `backend/app/main.py`.
- Implement live readiness probe polling in `SandboxService` using `kubernetes.watch.Watch`.
- Wire frontend `chaosService.ts` to backend experiment endpoints.

#### Milestone M3: Live Observability Ingestion
- Connect `ObservabilityService` to Prometheus PromQL HTTP API (`:9090`).
- Connect `ObservabilityService` to Jaeger Search API (`:16686`).
- Verify that live microservices forward the W3C `traceparent` header.

#### Milestone M4: Closed-Loop Live Chaos & Self-Healing
- Inject live latency via Toxiproxy and verify that real spans in Jaeger reflect increased duration.
- Validate that the incident detector triggers on real Prometheus metric deviations.
- Implement an automated safety dead-man's switch: toxics automatically expire after `duration_seconds` to prevent permanent outages.
