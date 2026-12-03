# 01 — Source Code Map & Deep File-by-File Technical Guide

**Target Audience:** Engineers seeking an exhaustive, file-by-file understanding of the ChaosEngine AI codebase.  
**Repository Structure:** Monorepo with Python FastAPI Backend (`backend/`) and React/Vite/TypeScript Frontend (`src/`).

---

## 1. High-Level Architecture & Dependency Map

The ChaosEngine AI backend is designed around a **Domain-Driven Design (DDD)** modular structure:

```mermaid
graph TD
    Client[Browser / React Frontend] -->|HTTP / JSON| FastAPI[backend/app/main.py]
    
    FastAPI --> AuthMiddleware[domains/auth/dependencies.py]
    FastAPI --> API_Routers[backend/app/api/v1/]
    
    API_Routers --> Topologies[domains/topology/service.py]
    API_Routers --> Sandboxes[domains/sandbox/service.py]
    API_Routers --> Telemetry[domains/observability/engine.py]
    API_Routers --> Incidents[domains/incident/service.py]
    API_Routers --> RCA[domains/rca/service.py]
    API_Routers --> Postmortem[domains/postmortem/service.py]
    
    Sandboxes --> K8sBuilder[domains/sandbox/k8s_builder.py]
    Sandboxes --> K8sClient[domains/sandbox/k8s_client.py]
    Sandboxes --> Safety[domains/sandbox/safety.py]
    
    Topologies --> TopoValidator[domains/topology/validator.py]
    
    Incidents --> BurnRate[domains/incident/detection.py]
    Incidents --> Telemetry
    
    RCA --> RCAGraph[domains/rca/graph.py]
    RCA --> RCAEngine[domains/rca/engine.py]
    RCA --> Telemetry
    RCA --> Incidents
    
    Postmortem --> LLMClient[domains/postmortem/llm_client.py]
    Postmortem --> RCA
```

---

## 2. File-by-File Technical Deep Dive

---

### A. Application Entry & Core Configuration

#### 1. `backend/app/main.py`
- **1. What it does:** Initializes the FastAPI application instance, configures CORS middleware, defines the `/health` endpoint, and mounts all V1 API domain routers.
- **2. Why it exists:** Serves as the central WSGI/ASGI entry point executed by Uvicorn.
- **3. Important classes:** `app = FastAPI(...)`.
- **4. Important functions:** `health_check() -> dict`.
- **5. Input parameters:** Standard ASGI HTTP requests from clients/proxies.
- **6. Return values:** JSON responses, OpenAPI documentation at `/api/v1/docs`.
- **7. Dependencies:** `fastapi`, `fastapi.middleware.cors`, `backend.app.core.config.settings`, and API route modules.
- **8. Which files call it:** Uvicorn entry point (`uvicorn backend.app.main:app`).
- **9. What happens when it fails:** The entire backend server fails to start or crashes on startup.
- **10. Which tests cover it:** Tested implicitly by all FastAPI `TestClient` API tests.

#### 2. `backend/app/core/config.py`
- **1. What it does:** Declares and loads all application configuration settings (JWT secrets, K8s cluster targets, resource quotas, LLM provider settings, CORS origins) from `.env` or system environment variables.
- **2. Why it exists:** Provides a single, strongly-typed source of truth for runtime configuration using Pydantic Settings.
- **3. Important classes:** `Settings(BaseSettings)`.
- **4. Important functions:** Instantiates the singleton `settings = Settings()`.
- **5. Input parameters:** Environment variables read from disk or process environment.
- **6. Return values:** `Settings` object instance.
- **7. Dependencies:** `pydantic`, `pydantic_settings`.
- **8. Which files call it:** Called by nearly all domain services, security modules, and API routers.
- **9. What happens when it fails:** Throws `pydantic.ValidationError` on app startup if required environment variables have invalid types.
- **10. Which tests cover it:** Tested across unit and integration test fixtures in `conftest.py`.

#### 3. `backend/app/core/security.py`
- **1. What it does:** Generates and validates signed JSON Web Tokens (JWT) using HS256 encryption.
- **2. Why it exists:** Provides stateless cryptographic session handling and tenant authorization claims.
- **3. Important classes:** None (pure functional utility module).
- **4. Important functions:** `create_access_token(...) -> str`, `decode_access_token(...) -> dict`.
- **5. Input parameters:** User ID, Tenant ID, Role, Email, expiration time.
- **6. Return values:** Encoded JWT string or decoded payload dictionary.
- **7. Dependencies:** `pyjwt`, `datetime`, `backend.app.core.config.settings`.
- **8. Which files call it:** `backend/app/domains/auth/dependencies.py` and test suites.
- **9. What happens when it fails:** Throws `jwt.ExpiredSignatureError` or `jwt.InvalidTokenError`, returning HTTP 401 Unauthorized to users.
- **10. Which tests cover it:** `backend/tests/test_auth_service.py`.

---

### B. Authentication & Authorization Domain

#### 4. `backend/app/domains/auth/dependencies.py`
- **1. What it does:** FastAPI dependency injection handler that extracts the `Authorization: Bearer <token>` header, decodes the JWT, verifies the active tenant, and constructs an `AuthContext` object.
- **2. Why it exists:** Enforces zero-trust authentication and multi-tenant access control across all protected API routes.
- **3. Important classes:** `AuthContext(BaseModel)` (stores `user_id`, `tenant_id`, `role`, `email`, `tenant_slug`).
- **4. Important functions:** `get_current_user(...) -> AuthContext`, `require_role(allowed_roles: List[str])`.
- **5. Input parameters:** HTTP `Authorization` header and optional `X-Tenant-ID` header.
- **6. Return values:** Validated `AuthContext` instance.
- **7. Dependencies:** `fastapi.security.HTTPBearer`, `backend.app.core.security`.
- **8. Which files call it:** Injected via `Depends(get_current_user)` in all routers in `backend/app/api/v1/`.
- **9. What happens when it fails:** Halts request processing and returns HTTP 401 Unauthorized or HTTP 403 Forbidden.
- **10. Which tests cover it:** `backend/tests/test_auth_service.py`.

---

### C. Sandbox Domain (Kubernetes Provisioning)

#### 5. `backend/app/domains/sandbox/models.py`
- **1. What it does:** Defines Pydantic data schemas for sandbox lifecycle states, provisioning requests, workload statuses, and resource profiles.
- **2. Why it exists:** Establishes strong type contracts for sandbox API validation and state management.
- **3. Important classes:** `SandboxLifecycleState(str, Enum)`, `ResourceProfile(BaseModel)`, `K8sWorkloadStatus(BaseModel)`, `Sandbox(BaseModel)`.
- **4. Important functions:** Pydantic validation hooks.
- **5. Input parameters:** JSON request bodies from API callers.
- **6. Return values:** Validated domain data objects.
- **7. Dependencies:** `pydantic`, `uuid`, `datetime`, `enum`.
- **8. Which files call it:** `sandbox/service.py`, `sandbox/k8s_builder.py`, `api/v1/sandboxes.py`.
- **9. What happens when it fails:** Returns HTTP 422 Unprocessable Entity on schema validation mismatch.
- **10. Which tests cover it:** `backend/tests/test_sandbox_api.py`.

#### 6. `backend/app/domains/sandbox/safety.py`
- **1. What it does:** Implements platform security guardrails: enforces regex rules on namespace names to prevent attacking system namespaces, and validates container image repositories against an approved allowlist.
- **2. Why it exists:** Prevents malicious or erroneous multi-tenant users from deploying cryptominers, running privileged external images, or wiping `kube-system`.
- **3. Important classes:** `SandboxSafetyViolation(Exception)`.
- **4. Important functions:** `validate_sandbox_namespace(namespace: str)`, `validate_container_image(image: str)`.
- **5. Input parameters:** String namespace name, string container image name.
- **6. Return values:** `None` if valid; raises `SandboxSafetyViolation` if invalid.
- **7. Dependencies:** `re`.
- **8. Which files call it:** `sandbox/service.py`, `sandbox/k8s_builder.py`, `topology/validator.py`.
- **9. What happens when it fails:** Throws `SandboxSafetyViolation`, resulting in immediate HTTP 400 Bad Request.
- **10. Which tests cover it:** `backend/tests/test_safety.py`.

#### 7. `backend/app/domains/sandbox/k8s_builder.py`
- **1. What it does:** Pure functional compiler that generates raw Kubernetes YAML/dict specifications for Namespaces, ResourceQuotas, LimitRanges, NetworkPolicies, ServiceAccounts, Deployments (with Toxiproxy sidecars), and ClusterIP Services.
- **2. Why it exists:** Encapsulates zero-trust Kubernetes infrastructure-as-code generation without side effects.
- **3. Important classes:** `K8sManifestBuilder`.
- **4. Important functions:**
  - `build_namespace(namespace, tenant_id, sandbox_id, project_id) -> dict`
  - `build_resource_quota(namespace, profile) -> dict`
  - `build_limit_range(namespace) -> dict`
  - `build_network_policy(namespace, sandbox_id) -> dict`
  - `build_rbac_service_account(namespace) -> List[dict]`
  - `build_service_deployment(namespace, sandbox_id, service_name, image, replicas) -> dict`
  - `build_service_cluster_ip(namespace, service_name) -> dict`
- **5. Input parameters:** Tenant identifiers, service names, image tags, resource limits.
- **6. Return values:** Dictionaries formatted exactly to Kubernetes API JSON specs.
- **7. Dependencies:** `backend.app.domains.sandbox.safety`.
- **8. Which files call it:** `sandbox/service.py`.
- **9. What happens when it fails:** Raises `SandboxSafetyViolation` if safety checks fail.
- **10. Which tests cover it:** `backend/tests/test_k8s_builder.py`.

#### 8. `backend/app/domains/sandbox/k8s_client.py`
- **1. What it does:** Wraps the official Python Kubernetes client (`CoreV1Api`, `AppsV1Api`, `NetworkingV1Api`) with an automated offline fallback when no cluster is reachable.
- **2. Why it exists:** Decouples Kubernetes cluster communication from business logic and allows developers to run tests and demos without requiring a local Minikube/Kind cluster.
- **3. Important classes:** `K8sClientWrapper`.
- **4. Important functions:** `create_namespace(...)`, `apply_resource_quota(...)`, `apply_network_policy(...)`, `apply_deployment(...)`.
- **5. Input parameters:** Kubernetes manifest dictionaries.
- **6. Return values:** Kubernetes API response objects or offline fallback dictionaries (`{"status": "offline_fallback"}`).
- **7. Dependencies:** `kubernetes.client`, `kubernetes.config`.
- **8. Which files call it:** `sandbox/service.py`.
- **9. What happens when it fails:** Logs warnings and switches to offline fallback mode without crashing the app.
- **10. Which tests cover it:** `backend/tests/test_sandbox_service.py`.

#### 9. `backend/app/domains/sandbox/service.py`
- **1. What it does:** Orchestrates the lifecycle of sandboxes (`PENDING`, `PROVISIONING`, `READY`, `TERMINATING`, `TERMINATED`). Dispatches non-blocking asynchronous provisioning background tasks.
- **2. Why it exists:** Acts as the application-layer service coordinator for sandbox management.
- **3. Important classes:** `SandboxService`.
- **4. Important functions:** `create_sandbox(...)`, `_provision_workflow(...)`, `terminate_sandbox(...)`, `get_sandbox(...)`.
- **5. Input parameters:** `SandboxCreateRequest`, tenant ID, project ID.
- **6. Return values:** `Sandbox` domain model.
- **7. Dependencies:** `asyncio`, `sandbox/k8s_builder.py`, `sandbox/k8s_client.py`, `sandbox/models.py`.
- **8. Which files call it:** `backend/app/api/v1/sandboxes.py`.
- **9. What happens when it fails:** Sets `sandbox.status = SandboxLifecycleState.FAILED` with failure details.
- **10. Which tests cover it:** `backend/tests/test_sandbox_service.py`.

---

### D. Topology Domain (Service Graph & Validation)

#### 10. `backend/app/domains/topology/models.py`
- **1. What it does:** Defines schemas for microservice nodes (`TopologyNode`), network edges (`TopologyConnection`), and full topology graphs (`ServiceTopology`).
- **2. Why it exists:** Models the architecture of distributed services for the React Flow frontend editor.
- **3. Important classes:** `NodeType(str, Enum)`, `ProtocolType(str, Enum)`, `TopologyNode(BaseModel)`, `TopologyConnection(BaseModel)`, `ServiceTopology(BaseModel)`.
- **4. Input parameters:** Microservice definitions (name, image, port, CPU/RAM, dependencies).
- **5. Return values:** Validated topology graphs.
- **6. Dependencies:** `pydantic`, `uuid`, `enum`.
- **7. Which files call it:** `topology/service.py`, `topology/validator.py`, `api/v1/topologies.py`.
- **8. What happens when it fails:** Rejects invalid JSON schemas with HTTP 422.
- **9. Which tests cover it:** `backend/tests/test_topology_validator.py`.

#### 11. `backend/app/domains/topology/validator.py`
- **1. What it does:** Enforces graph theory invariants on microservice topologies: validates Directed Acyclic Graph (DAG) cycle absence via Depth-First Search (DFS), detects isolated/orphaned nodes, checks port ranges, and validates container image allowlists.
- **2. Why it exists:** Guarantees that users cannot submit invalid or dangerous topologies that would cause Kubernetes scheduling errors or circular distributed deadlocks.
- **3. Important classes:** `TopologyGraphValidator`.
- **4. Important functions:** `validate(topology) -> ValidationResult`, `_check_cycles(...)`.
- **5. Input parameters:** `ServiceTopology` object.
- **6. Return values:** `ValidationResult` (contains `is_valid: bool`, `errors: List[str]`, `warnings: List[str]`).
- **7. Dependencies:** `topology/models.py`, `sandbox/safety.py`.
- **8. Which files call it:** `topology/service.py`.
- **9. What happens when it fails:** Returns structured validation error messages identifying circular paths (e.g. `order -> payment -> order`).
- **10. Which tests cover it:** `backend/tests/test_topology_validator.py`.

#### 12. `backend/app/domains/topology/service.py`
- **1. What it does:** Handles CRUD operations, version incrementing, and persistence for service topologies.
- **2. Why it exists:** Manages topology state and tracks architectural revisions.
- **3. Important classes:** `TopologyService`.
- **4. Important functions:** `create_topology(...)`, `get_topology(...)`, `update_topology(...)`.
- **5. Dependencies:** `topology/models.py`, `topology/validator.py`.
- **6. Which files call it:** `backend/app/api/v1/topologies.py`.
- **7. Which tests cover it:** `backend/tests/test_topology_service.py`.

---

### E. Observability Domain (Telemetry & Distributed Tracing)

#### 13. `backend/app/domains/observability/models.py`
- **1. What it does:** Defines domain models for metric time-series points (`ServiceMetricPoint`), spans (`TraceSpan`), distributed traces (`DistributedTrace`), and structured log events (`StructuredLogEntry`).
- **2. Why it exists:** Implements strict data structures compliant with OpenTelemetry and W3C TraceContext standards.
- **3. Important classes:** `ServiceMetricPoint`, `TraceSpan`, `DistributedTrace`, `StructuredLogEntry`, `ExperimentTelemetryCorrelation`.
- **4. Dependencies:** `pydantic`, `datetime`, `uuid`.
- **5. Which files call it:** `observability/engine.py`, `incident/service.py`, `rca/service.py`.
- **6. Which tests cover it:** `backend/tests/test_telemetry_engine.py`.

#### 14. `backend/app/domains/observability/engine.py`
- **1. What it does:** Provides the query engine for telemetry. In the current implementation, it acts as a **synthetic telemetry generator** that produces realistic time-series metrics, distributed trace trees, and structured logs, dynamically injecting latency when an active experiment is detected.
- **2. Why it exists:** Emulates a combined Prometheus TSDB, Jaeger Tracing backend, and Loki Log store to power incident detection and RCA without requiring multi-gigabyte observability clusters in local development.
- **3. Important classes:** `ObservabilityService`.
- **4. Important functions:** `get_service_metrics(...)`, `get_distributed_traces(...)`, `get_structured_logs(...)`, `get_experiment_correlation(...)`.
- **5. Dependencies:** `random`, `math`, `datetime`, `uuid`.
- **6. Which files call it:** `api/v1/telemetry.py`, `incident/service.py`, `rca/service.py`.
- **7. Which tests cover it:** `backend/tests/test_telemetry_engine.py`.

---

### F. Incident Domain (SLO Burn-Rate Triage)

#### 15. `backend/app/domains/incident/detection.py`
- **1. What it does:** Implements multi-window burn-rate triage algorithms to detect Service Level Objective (SLO) degradations across 5-minute and 1-hour rolling evaluation windows.
- **2. Why it exists:** Eliminates noisy, flapping single-threshold alerts by requiring mathematical proof of sustained error budget consumption before triggering an incident.
- **3. Important classes:** `IncidentDetector`.
- **4. Important functions:** `evaluate_slo_burn(...)`, `calculate_burn_rate(...)`.
- **5. Dependencies:** `incident/models.py`.
- **6. Which files call it:** `incident/service.py`.
- **7. Which tests cover it:** `backend/tests/test_incident_detection.py`.

#### 16. `backend/app/domains/incident/service.py`
- **1. What it does:** Coordinates incident lifecycle management: runs detection sweeps across telemetry, creates `Incident` objects, packages evidence bundles (metrics, trace IDs, log summaries), and tracks resolution status (`DETECTED`, `TRIAGED`, `INVESTIGATING`, `RESOLVED`).
- **2. Why it exists:** Central coordinator for incident response and evidence aggregation.
- **3. Important classes:** `IncidentService`.
- **4. Important functions:** `detect_incidents_for_sandbox(...)`, `get_incident(...)`, `list_incidents(...)`.
- **5. Dependencies:** `incident/detection.py`, `observability/engine.py`, `incident/models.py`.
- **6. Which files call it:** `backend/app/api/v1/incidents.py`, `rca/service.py`.
- **7. Which tests cover it:** `backend/tests/test_incident_api.py`.

---

### G. Root Cause Analysis (RCA) Domain

#### 17. `backend/app/domains/rca/graph.py`
- **1. What it does:** Graph theory utility module that builds adjacency matrices from microservice topologies, calculates upstream/downstream dependency reachability, and determines topological centrality.
- **2. Why it exists:** Allows the RCA engine to trace fault propagation paths backward from victim services to root causes.
- **3. Important classes:** `DependencyGraphAnalyzer`.
- **4. Important functions:** `build_graph(...)`, `get_upstream_dependencies(...)`, `get_propagation_depth(...)`.
- **5. Dependencies:** `topology/models.py`.
- **6. Which files call it:** `rca/engine.py`.
- **7. Which tests cover it:** `backend/tests/test_rca_engine.py`.

#### 18. `backend/app/domains/rca/engine.py`
- **1. What it does:** The core deterministic calculation engine. Computes a normalized root cause score ($0.0$ to $1.0$) for every service in the topology using a 4-factor scoring equation:
  $$\text{Score} = w_{\text{topo}} \cdot S_{\text{topo}} + w_{\text{telemetry}} \cdot S_{\text{telemetry}} + w_{\text{experiment}} \cdot S_{\text{experiment}} + w_{\text{logs}} \cdot S_{\text{logs}}$$
- **2. Why it exists:** Replaces unreliable, non-deterministic AI guesses with reproducible, mathematically provable root-cause rankings.
- **3. Important classes:** `DeterministicRCAEngine`.
- **4. Important functions:** `analyze(...) -> RCAResult`, `_score_service(...)`.
- **5. Dependencies:** `rca/graph.py`, `rca/models.py`.
- **6. Which files call it:** `rca/service.py`.
- **7. Which tests cover it:** `backend/tests/test_rca_engine.py`.

#### 19. `backend/app/domains/rca/service.py`
- **1. What it does:** Orchestrates the RCA workflow: fetches incident evidence from `IncidentService`, retrieves telemetry from `ObservabilityService`, invokes `DeterministicRCAEngine`, and persists the RCA result.
- **2. Why it exists:** Exposes the RCA analysis pipeline to the REST API.
- **3. Important classes:** `RCAService`.
- **4. Important functions:** `run_rca_for_incident(...)`, `get_rca_result(...)`.
- **5. Dependencies:** `rca/engine.py`, `incident/service.py`, `observability/engine.py`.
- **6. Which files call it:** `backend/app/api/v1/rca.py`, `postmortem/service.py`.
- **7. Which tests cover it:** `backend/tests/test_rca_api.py`.

---

### H. Postmortem Domain (AI Synthesis & PDF Export)

#### 20. `backend/app/domains/postmortem/llm_client.py`
- **1. What it does:** Encapsulates communication with Large Language Model providers (Groq Cloud LLaMA 3.3, OpenAI, or a deterministic Mock fallback). Validates that LLM responses adhere to strict JSON schemas and do not hallucinate unsupported services.
- **2. Why it exists:** Isolates third-party AI APIs and enforces prompt safety and evidence grounding.
- **3. Important classes:** `LLMClientWrapper`.
- **4. Important functions:** `generate_postmortem_content(evidence_context) -> dict`.
- **5. Dependencies:** `httpx`, `backend.app.core.config.settings`.
- **6. Which files call it:** `postmortem/service.py`.
- **7. Which tests cover it:** `backend/tests/test_postmortem_ai.py`.

#### 21. `backend/app/domains/postmortem/service.py`
- **1. What it does:** Combines deterministic RCA findings with LLM-generated narrative postmortems. Provides export capabilities to produce downloadable executive PDF reports using ReportLab.
- **2. Why it exists:** Delivers the final user-facing value proposition: a comprehensive, publication-ready postmortem.
- **3. Important classes:** `PostmortemService`.
- **4. Important functions:** `generate_postmortem(...)`, `export_pdf(...)`.
- **5. Dependencies:** `reportlab`, `postmortem/llm_client.py`, `rca/service.py`, `incident/service.py`.
- **6. Which files call it:** `backend/app/api/v1/postmortems.py`.
- **7. Which tests cover it:** `backend/tests/test_postmortem_api.py`.
