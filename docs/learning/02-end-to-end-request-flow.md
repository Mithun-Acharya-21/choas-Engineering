# 02 — End-to-End Request Flows & Sequence Diagrams

**Target Audience:** SREs, Backend Engineers, and Systems Architects tracing the live execution paths of ChaosEngine AI.  
**Auditor Classification:** Grounded code-level verification distinguishing real implementations from simulations and architectural gaps.

---

## Flow A: Create a Kubernetes Sandbox

### Description
A user navigates to the Sandboxes screen in the React UI, chooses an environment name and resource tier, and clicks **"Provision Sandbox"**.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor User as User (React UI)
    participant UI as sandboxService.ts
    participant Router as api/v1/sandboxes.py
    participant Auth as domains/auth/dependencies.py
    participant Svc as domains/sandbox/service.py
    participant Safety as domains/sandbox/safety.py
    participant Builder as domains/sandbox/k8s_builder.py
    participant K8sClient as domains/sandbox/k8s_client.py
    participant K8sAPI as Live Kubernetes API Server

    User->>UI: Click "Create Sandbox"
    UI->>Router: POST /api/v1/sandboxes (Bearer JWT)
    Router->>Auth: Depends(get_current_user)
    Auth-->>Router: AuthContext(user_id, tenant_id)
    Router->>Svc: create_sandbox(request, tenant_id)
    Svc->>Safety: validate_sandbox_namespace("sandbox-...")
    Safety-->>Svc: OK (Passed regex)
    Svc->>Svc: Record sandbox (status=PENDING)
    Svc->>Svc: asyncio.create_task(_provision_workflow(id))
    Svc-->>Router: Return Sandbox object (PENDING)
    Router-->>UI: HTTP 201 Created (< 10ms)
    
    Note over Svc,K8sAPI: Asynchronous Background Task Executes
    Svc->>Builder: build_namespace(), build_resource_quota(), build_limit_range(), build_network_policy(), build_service_deployment()
    Builder-->>Svc: 15 K8s Manifest Dictionaries
    Svc->>K8sClient: apply_namespace(), apply_deployments()
    alt Cluster Connected
        K8sClient->>K8sAPI: POST /api/v1/namespaces, etc.
        K8sAPI-->>K8sClient: 201 Created
    else Offline Fallback
        K8sClient-->>Svc: {"status": "offline_fallback"}
    end
    Svc->>Svc: sandbox.status = READY (Synthetic status assigned)
```

### Reality Breakdown for Flow A
1. **Frontend Dispatch:** `src/services/api/sandboxService.ts` issues `POST /api/v1/sandboxes`. [REAL]
2. **FastAPI Routing & Auth:** `backend/app/api/v1/sandboxes.py` validates JWT and tenant ID. [REAL]
3. **Safety Validation:** `safety.py:validate_sandbox_namespace` enforces `sandbox-` prefix. [REAL]
4. **Asynchronous Hand-off:** `service.py:create_sandbox` invokes `asyncio.create_task(self._provision_workflow)` returning HTTP 201 immediately. [REAL]
5. **Manifest Generation:** `k8s_builder.py` compiles 15 valid K8s manifests in ~0.08ms. [REAL]
6. **Kubernetes API Calls:** Handled by `k8s_client.py`. If a real cluster is present, manifests are applied. If no cluster is present, it uses `offline_fallback`. [REAL / FALLBACK]
7. **Readiness Probe Polling:** **[MISSING / SIMULATED]**. The backend never polls pod readiness via Kubernetes `watch` APIs. It assigns synthetic ready status immediately upon manifest submission.

---

## Flow B: Inject a Network Fault (Chaos Experiment)

### Description
The user configures an experiment to inject 500ms of latency into `payment-service`.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor User as User (React UI)
    participant UI as chaosService.ts
    participant Router as FastAPI Backend (/experiments)
    participant ExpSvc as Experiment Domain
    participant ToxiClient as Toxiproxy HTTP Client (:8474)
    participant ToxiPod as Toxiproxy Sidecar Container
    participant AppPod as Application Container (Payment)

    User->>UI: Click "Start Experiment"
    UI->>Router: POST /experiments/exp-123/run
    Note over Router: ⚠️ BREAKPOINT 1: Router Missing!
    Router--xUI: HTTP 404 Not Found (Endpoint does not exist in FastAPI)

    Note over ExpSvc,AppPod: INTENDED ARCHITECTURE (NOT CURRENTLY IMPLEMENTED)
    ExpSvc-->>ToxiClient: create_toxic(type="latency", latency=500ms)
    ToxiClient-->>ToxiPod: POST http://<pod-ip>:8474/proxies/app/toxics
    ToxiPod-->>ToxiPod: Enable socket delay on port 8080
    AppPod-->>AppPod: Traffic delayed before reaching application
```

### Reality Breakdown for Flow B
- **Frontend Contract:** `src/services/api/chaosService.ts` expects endpoints `/experiments`, `/experiments/{id}/run`, and `/experiments/{id}/stop`.
- **Backend Inspection:** `backend/app/main.py` has **no mounted `/experiments` router**.
- **Toxiproxy Client:** There is **no Python client** communicating with port 8474 of Toxiproxy.
- **Sidecar Manifest:** `K8sManifestBuilder` successfully injects the Toxiproxy sidecar into the Deployment manifest, but the runtime control plane to drive the proxy dynamically is **NOT IMPLEMENTED**.
- **How it functions today:** The frontend and telemetry domains use an optional `?experiment_id=...` parameter in telemetry queries, which instructs the synthetic telemetry generator to inject simulated latency math into returned graphs.

---

## Flow C: Collect Observability Data (Metrics & Traces)

### Description
The platform queries performance metrics and distributed trace spans across services to observe experiment impact.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor User as User (React Dashboard)
    participant UI as telemetryService.ts
    participant Router as api/v1/telemetry.py
    participant Engine as domains/observability/engine.py
    participant OTel as OpenTelemetry Collector
    participant Jaeger as Jaeger / Prometheus TSDB

    User->>UI: Open "Observability View"
    UI->>Router: GET /api/v1/telemetry/sandboxes/{id}/traces?limit=10
    Router->>Engine: get_distributed_traces(sandbox_id, service_name, limit)
    
    Note over Engine,Jaeger: REALITY: In-Memory Synthetic Generation
    Engine->>Engine: Generate synthetic DistributedTrace & TraceSpan objects
    Engine->>Engine: Calculate synthetic durations based on active_experiment flag
    Engine-->>Router: List[DistributedTrace]
    Router-->>UI: JSON Response with Trace Trees
    
    Note over OTel,Jaeger: INTENDED PRODUCTION PIPELINE (Documented in k8s/observability/)
    Note over OTel,Jaeger: Manifests exist, but Python backend does not query Prometheus/Jaeger directly
```

### Reality Breakdown for Flow C
- **Collector Manifests:** `k8s/observability/otel-collector-config.yaml` and `docker-compose.observability.yml` specify real OTLP pipelines. [DOCUMENTED / INFRA READY]
- **Backend Data Source:** `backend/app/domains/observability/engine.py` does not issue HTTP requests to Prometheus (`:9090`) or Jaeger (`:16686`). It generates synthetic telemetry in Python memory using statistical distributions. [SIMULATED]
- **Data Models:** `DistributedTrace`, `TraceSpan`, and `ServiceMetricPoint` are strictly compliant with OpenTelemetry standards. [REAL]

---

## Flow D: Detect an Incident (SLO Burn-Rate Triage)

### Description
The system inspects telemetry to detect SLO violations and error budget depletion.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    participant Poller as Background Sweep / API Call
    participant Router as api/v1/incidents.py
    participant IncSvc as domains/incident/service.py
    participant ObsSvc as domains/observability/engine.py
    participant Detector as domains/incident/detection.py

    Poller->>Router: POST /api/v1/incidents/detect?sandbox_id=...
    Router->>IncSvc: detect_incidents_for_sandbox(sandbox_id)
    IncSvc->>ObsSvc: get_service_metrics(sandbox_id)
    ObsSvc-->>IncSvc: Timeseries metrics (P95, P99, error rates)
    
    loop For Each Service
        IncSvc->>Detector: evaluate_slo_burn(metrics, slo_target=0.99)
        Detector->>Detector: Calculate 5m short-window burn rate
        Detector->>Detector: Calculate 1h long-window burn rate
        alt Multi-Window Burn Rate Exceeded
            Detector-->>IncSvc: BurnRateResult(is_breached=True, severity="CRITICAL")
            IncSvc->>IncSvc: Create Incident & package EvidencePackage
        end
    end
    
    IncSvc-->>Router: List[Incident]
```

### Reality Breakdown for Flow D
- **Multi-Window Burn Rate Algorithm:** Implemented in `incident/detection.py:120-210`. Uses standard Google SRE multi-window burn rate math (5m and 1h windows). [REAL]
- **Evidence Packaging:** `incident/service.py` bundles metric points, trace IDs, and log anomalies into an `IncidentEvidencePackage`. [REAL]
- **Data Source:** Telemetry fed into the detector comes from `ObservabilityService` (synthetic generator). [SIMULATED INPUT]

---

## Flow E: Deterministic Root Cause Analysis (RCA)

### Description
The incident is analyzed by the deterministic RCA engine to identify which service caused the outage.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor User as User / On-Call SRE
    participant Router as api/v1/rca.py
    participant RCASvc as domains/rca/service.py
    participant IncSvc as domains/incident/service.py
    participant ObsSvc as domains/observability/engine.py
    participant RCAEngine as domains/rca/engine.py
    participant Graph as domains/rca/graph.py

    User->>Router: POST /api/v1/rca/incidents/{incident_id}/analyze
    Router->>RCASvc: run_rca_for_incident(incident_id)
    RCASvc->>IncSvc: get_incident(incident_id)
    RCASvc->>ObsSvc: get_distributed_traces(sandbox_id)
    RCASvc->>ObsSvc: get_structured_logs(sandbox_id)
    
    RCASvc->>RCAEngine: analyze(incident, topology, traces, logs, experiment)
    RCAEngine->>Graph: build_graph(), calculate_centrality()
    
    loop For Every Service in Topology
        RCAEngine->>RCAEngine: Compute S_topo (Graph Centrality & Depth)
        RCAEngine->>RCAEngine: Compute S_telemetry (P95/P99 latency deviation)
        RCAEngine->>RCAEngine: Compute S_experiment (Fault target correlation)
        RCAEngine->>RCAEngine: Compute S_logs (Error spike ratio)
        RCAEngine->>RCAEngine: Total = w1*S_topo + w2*S_telemetry + w3*S_exp + w4*S_logs
    end
    
    RCAEngine->>RCAEngine: Rank candidates by Total Score descending
    RCAEngine-->>RCASvc: RCAResult(candidates=[TopCandidate, ...])
    RCASvc-->>Router: RCAResult JSON
```

### Reality Breakdown for Flow E
- **Graph Traversal & Analysis:** Implemented in `rca/graph.py`. Computes reachability and propagation depth. [REAL]
- **Scoring Equation:** Implemented in `rca/engine.py`. Strictly deterministic and mathematically provable. [REAL]
- **Provenance Tracking:** Every candidate score includes explicit references to supporting evidence (traces, metrics, logs). [REAL]

---

## Flow F: Generate an AI Incident Postmortem

### Description
The platform invokes an LLM to generate an incident postmortem and produces a downloadable PDF report.

### Mermaid Sequence Diagram
```mermaid
sequenceDiagram
    autonumber
    actor User as User (React UI)
    participant Router as api/v1/postmortems.py
    participant PostSvc as domains/postmortem/service.py
    participant RCASvc as domains/rca/service.py
    participant LLMClient as domains/postmortem/llm_client.py
    participant Provider as Groq Cloud API (LLaMA 3.3) / OpenAI / Mock
    participant PDF as ReportLab PDF Engine

    User->>Router: POST /api/v1/postmortems/generate (incident_id)
    Router->>PostSvc: generate_postmortem(incident_id)
    PostSvc->>RCASvc: get_rca_result(incident_id)
    RCASvc-->>PostSvc: Deterministic RCAResult
    
    PostSvc->>LLMClient: generate_postmortem_content(evidence_context)
    LLMClient->>LLMClient: Construct grounded prompt with strict JSON schema
    LLMClient->>Provider: POST https://api.groq.com/openai/v1/chat/completions
    Provider-->>LLMClient: Raw JSON response
    LLMClient->>LLMClient: Validate response fields & verify service names against topology
    LLMClient-->>PostSvc: Validated Postmortem Content
    
    PostSvc->>PostSvc: Persist Postmortem Record
    PostSvc-->>Router: Postmortem JSON
    
    opt Export PDF
        User->>Router: GET /api/v1/postmortems/{id}/export/pdf
        Router->>PostSvc: export_pdf(postmortem_id)
        PostSvc->>PDF: Render tables, charts, and executive summary
        PDF-->>Router: Binary PDF Stream
        Router-->>User: Download "incident-postmortem.pdf"
    end
```

### Reality Breakdown for Flow F
- **Deterministic RCA Dependency:** Postmortem synthesis cannot run without deterministic RCA results as input. [REAL]
- **Prompt Safety & Evidence Grounding:** `llm_client.py` strictly verifies that the LLM does not invent service names outside the topology. [REAL]
- **Multi-Provider Support:** Supports `groq`, `openai`, and a built-in deterministic `mock` provider. [REAL]
- **PDF Generation:** Implemented using `reportlab`, generating publication-quality PDF documents. [REAL]
