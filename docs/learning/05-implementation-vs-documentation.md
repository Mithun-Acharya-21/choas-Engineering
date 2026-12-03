# 05 — Implementation vs. Documentation Reality Audit

**Target Audience:** SREs, Systems Auditors, and Interview Candidates requiring 100% technical truth regarding what works, what is simulated, and what is missing.  
**Auditor Classification:** Grounded code inspection distinguishing production code from architecture docs.

---

## 1. The 20-Capability Architecture Audit Matrix

| # | Capability | Documentation Says | Actual Source Code | Test Evidence | Runtime Verification | Status |
| :- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Real PostgreSQL Persistence** | Multi-tenant schema with foreign keys and ACID transactions (`docs/05_database_design.md`) | In-memory Python dictionaries (`self.sandboxes = {}`, `self.topologies = {}`) in service classes | Unit tests run against in-memory state | No active PostgreSQL client connection in `backend/app/` | **DOCUMENTED ONLY** |
| **2** | **Redis Integration** | Redis caching for tokens, topologies, and rate limits (`docs/07_technology_decisions.md`) | No Redis client imported or configured in `backend/app/` | N/A | No active Redis connection | **DOCUMENTED ONLY** |
| **3** | **Celery Workers** | Asynchronous task execution and background chaos runners | Uses native `asyncio.create_task` inside FastAPI process | Tested via async unit tests | Celery broker/worker not connected | **DOCUMENTED ONLY** |
| **4** | **Celery Beat** | Periodic scheduled telemetry sweeps and sandbox reconcilers | Native Python asyncio loops or manual API triggers | N/A | No Celery Beat daemon running | **DOCUMENTED ONLY** |
| **5** | **Real K8s Provisioning** | Full namespace, quota, policy, deployment provisioning (`docs/03_sandbox_provisioning.md`) | `K8sManifestBuilder` generates 15 K8s manifests; `K8sClientWrapper` connects if kubeconfig exists | Unit tests verify manifests; offline fallback passes | Blocked when local cluster is disconnected | **PARTIALLY IMPLEMENTED (Manifest Verified / Cluster Blocked)** |
| **6** | **Actual Toxiproxy Client** | Dynamic HTTP client talks to port 8474 to create toxics (`docs/03_sandbox_provisioning.md`) | No Toxiproxy REST client class in `backend/app/` | N/A | No outbound HTTP calls to port 8474 | **NOT IMPLEMENTED** |
| **7** | **Traffic via Toxiproxy** | All inter-service traffic routes through Toxiproxy port 8080 | ClusterIP Service manifest maps targetPort 8080 (the proxy); requires live cluster | Manifest tests verify Service targetPort | Verified in manifest; unverified on wire without cluster | **PARTIALLY IMPLEMENTED (Manifest Verified)** |
| **8** | **Real Latency Injection** | Live TCP socket delay injected via Toxiproxy | In-memory math simulation in `observability/engine.py` | Unit tests verify simulated latency | Live packet delay not injected | **PARTIALLY IMPLEMENTED (Simulated)** |
| **9** | **Connection-Failure Injection** | Connection resets, timeouts, and TCP closes on wire | Handled via simulated error status codes in telemetry engine | Unit tests pass | Live socket termination not executed | **PARTIALLY IMPLEMENTED (Simulated)** |
| **10**| **OTel Instrumentation** | Microservices export spans via OTel SDK (`docs/distributed_tracing.md`) | Manifest configs exist in `k8s/observability/`; mock services generate traces | N/A | Microservices rely on simulated OTel data | **DOCUMENTED ONLY** |
| **11**| **OTLP Collector Ingestion** | Collector receives traces on port 4317 and forwards to Jaeger | Manifests exist in `k8s/observability/otel-collector-config.yaml` | N/A | Collector running in Docker Compose, not queried by app | **INFRASTRUCTURE VERIFIED (Manifest Ready)** |
| **12**| **Jaeger Trace Storage** | Distributed traces stored in Jaeger memory/Elasticsearch | In-memory Python models in `backend/app/domains/observability/engine.py` | Unit tests verify in-memory traces | No Jaeger REST API querying | **DOCUMENTED ONLY** |
| **13**| **Trace Querying** | UI queries distributed traces to display span trees | `api/v1/telemetry.py` serves traces from `ObservabilityService` generator | `test_telemetry_api.py` passes | Querying works against synthetic generator | **IMPLEMENTED (Against Synthetic Engine)** |
| **14**| **Experiment Trace Correlation** | Traces tagged with `experiment_id` and correlated across phases | `ExperimentTelemetryCorrelation` model joins baseline, active, and recovery windows | `test_telemetry_engine.py` passes | Trace trees correlate with experiment ID parameter | **IMPLEMENTED (On Synthetic Telemetry)** |
| **15**| **Real Prometheus Metrics** | Scrapes `/metrics` from pods on port 8080/8081 | `ObservabilityService.get_service_metrics` computes synthetic sinusoidal series | `test_telemetry_engine.py` passes | No PromQL queries issued to Prometheus | **PARTIALLY IMPLEMENTED (Simulated)** |
| **16**| **Log Aggregation** | Loki aggregates structured JSON logs from pods | In-memory log generator in `observability/engine.py` | Unit tests pass | No Loki HTTP API client queries | **PARTIALLY IMPLEMENTED (Simulated)** |
| **17**| **Incident Detection** | Multi-window burn-rate triage evaluates SLO violations | `IncidentDetector` in `incident/detection.py` implements complete Google SRE math | `test_incident_detection.py` passes | Algorithm fully functional on input telemetry | **IMPLEMENTED & UNIT TESTED** |
| **18**| **RCA Engine** | Deterministic 4-term scoring equation and dependency traversal | `DeterministicRCAEngine` in `rca/engine.py` and `rca/graph.py` | `test_rca_engine.py` passes (100% deterministic) | Mathematical scoring verified on evidence bundles | **IMPLEMENTED & UNIT TESTED** |
| **19**| **LLM Postmortem Synthesis** | AI drafts postmortems with strict evidence grounding | `LLMClientWrapper` supports Groq Cloud (LLaMA 3.3), OpenAI, and Mock | `test_postmortem_ai.py` passes | Verified working with Mock and live Groq API | **IMPLEMENTED & INTEGRATION TESTED** |
| **20**| **K8s Readiness Measurement**| Backend polls pod readiness probes before marking `READY` | Backend assigns synthetic `K8sWorkloadStatus(replicas_ready=1)` immediately | N/A | Does not stream pod readiness from K8s API | **NOT IMPLEMENTED** |

---

## 2. Status Label Definitions

- **IMPLEMENTED & UNIT TESTED:** The code is completely written, functional, and passes comprehensive unit tests in the repository.
- **INTEGRATION TESTED:** Tested against external service boundaries (e.g. Groq Cloud API or mock servers).
- **INFRASTRUCTURE VERIFIED (Manifest Ready):** Kubernetes YAML and Docker Compose files are fully authored and architecturally correct, but the Python backend does not yet query them dynamically.
- **PARTIALLY IMPLEMENTED (Simulated):** Core data structures, API contracts, and mathematical models are built, but runtime data is generated in memory rather than scraped from live wire sockets.
- **DOCUMENTED ONLY:** Feature is described in architecture documents (`docs/`), but source code in `backend/app/` does not implement it yet.
- **NOT IMPLEMENTED:** Expected functional connection (such as Toxiproxy REST client or K8s readiness probe polling) is missing from the codebase.
- **BLOCKED:** Cannot execute against live infrastructure due to environmental constraints (e.g. Docker Desktop daemon offline, remote cluster disconnected).
