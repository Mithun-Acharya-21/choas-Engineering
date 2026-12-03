# 03 — Complete Technology Stack & Architectural Guide

**Target Audience:** Engineers seeking an exhaustive breakdown of every tool, library, protocol, and infrastructure primitive in ChaosEngine AI.  
**Auditor Classification:** Grounded code inspection distinguishing installed packages from runtime-connected services.

---

## 1. Technology Status Overview: Installed vs. Runtime Connected

| Technology | Category | Declared In | Actual Code Usage | Runtime Status |
| :--- | :--- | :--- | :--- | :--- |
| **Python 3.11+ / 3.14** | Language | `requirements.txt` | Entire `backend/` directory | **Active & Verified** |
| **FastAPI** | Web Framework | `requirements.txt:1` | `backend/app/main.py`, `backend/app/api/v1/*.py` | **Active & Verified** |
| **Uvicorn** | ASGI Server | `requirements.txt:2` | ASGI server running `main:app` | **Active & Verified** |
| **Pydantic V2** | Data Validation | `requirements.txt:3` | All `models.py` across all domains | **Active & Verified** |
| **PyJWT** | Security | `requirements.txt:5` | `backend/app/core/security.py` | **Active & Verified** |
| **HTTPX** | HTTP Client | `requirements.txt:8` | `backend/app/domains/postmortem/llm_client.py` | **Active (LLM calls)** |
| **ReportLab** | PDF Generation | `requirements.txt:7` | `backend/app/domains/postmortem/service.py` | **Active & Verified** |
| **React 19 / Vite** | Frontend SPA | `package.json:24,27` | Entire `src/` directory | **Active & Verified** |
| **@xyflow/react** | Topology Canvas | `package.json:19` | `src/features/topology/` | **Active & Verified** |
| **TanStack Query** | State Management | `package.json:17` | `src/services/api/` data fetching | **Active & Verified** |
| **PostgreSQL** | Database | Docs & compose | In-memory dict stores in Python services | **Documented / Not Connected** |
| **Redis** | Cache / Broker | Docs & compose | None in `backend/app/` | **Documented / Not Connected** |
| **Celery / Beat** | Task Queue | Docs & compose | None in `backend/app/` (uses `asyncio.create_task`) | **Documented / Not Connected** |
| **Kubernetes Client**| Cloud Platform | Optional package | `backend/app/domains/sandbox/k8s_client.py` | **Connected if Kubeconfig exists; offline fallback if not** |
| **Toxiproxy** | Chaos Proxy | `k8s_builder.py` | Injected into Deployment manifest; no runtime Python client | **Manifest Verified / Runtime Missing** |
| **OpenTelemetry** | Observability | `k8s/observability` | Domain models in Python; manifest configs | **Manifest Verified / In-Memory Telemetry** |
| **Prometheus / Jaeger**| Metrics / Traces | `docker-compose.obs` | Manifest configs; no Python scraper client | **Manifest Verified / Simulated in Python** |
| **Groq / LLaMA 3.3** | AI Provider | `.env.example` | `backend/app/domains/postmortem/llm_client.py` | **Active when GROQ_API_KEY is supplied** |

---

## 2. In-Depth Technology Breakdown (8 Questions Per Tech)

---

### A. Backend Core

#### 1. Python & Asyncio
- **1. What is it?** A high-level dynamic programming language with native asynchronous event-loop concurrency (`async`/`await`).
- **2. Why is it used?** High developer productivity, exceptional data science and mathematical analysis libraries, and first-class async network I/O.
- **3. Which exact files use it?** Every `.py` file across `backend/`. Asyncio is specifically leveraged in `backend/app/domains/sandbox/service.py:158` (`asyncio.create_task`).
- **4. How does it communicate with other components?** Runs single-threaded non-blocking event loops managing concurrent HTTP requests, background tasks, and I/O sockets.
- **5. What problem would occur without it?** Synchronous Python would block the entire web server whenever an operation waits for Kubernetes manifest deployment or LLM API responses.
- **6. What are alternatives?** Go, Rust, Node.js (TypeScript).
- **7. Why might those alternatives be less appropriate?** Go and Rust have steeper learning curves for rapid prototyping and fewer integrated AI/ML evaluation libraries.
- **8. What are its limitations?** Python's Global Interpreter Lock (GIL) limits multi-core CPU bound operations (mitigated here by I/O-bound async tasks).

#### 2. FastAPI
- **1. What is it?** A modern, high-performance web framework for building APIs with Python based on standard Python type hints.
- **2. Why is it used?** Automatic OpenAPI/Swagger documentation generation, native async support, and tight integration with Pydantic for validation.
- **3. Which exact files use it?** `backend/app/main.py`, `backend/app/api/v1/*.py`, `backend/app/domains/auth/dependencies.py`.
- **4. How does it communicate with other components?** Translates incoming ASGI HTTP requests, executes dependency injection pipelines (`Depends`), and serializes Pydantic response models to JSON.
- **5. What problem would occur without it?** Writing raw WSGI/ASGI handlers would require hundreds of lines of manual JSON parsing, header parsing, and validation logic.
- **6. What are alternatives?** Flask, Django REST Framework, Tornado.
- **7. Why might those alternatives be less appropriate?** Flask and Django were historically synchronous and lack native, type-driven OpenAPI auto-documentation.
- **8. What are its limitations?** Requires ASGI servers (like Uvicorn) and careful dependency injection structuring.

#### 3. Pydantic (V2)
- **1. What is it?** Data validation and settings management library using Python type annotations.
- **2. Why is it used?** Guarantees that any payload entering the application conforms strictly to defined schemas before touching business logic.
- **3. Which exact files use it?** All `models.py` files (`sandbox/models.py`, `topology/models.py`, `incident/models.py`, etc.) and `core/config.py`.
- **4. How does it communicate with other components?** Automatically parses and validates request bodies in FastAPI route signatures.
- **5. What problem would occur without it?** Code would be riddled with defensive `if "field" not in data:` checks, and runtime `KeyError` crashes would be common.
- **6. What are alternatives?** Marshmallow, Cerberus, raw Python `dataclasses`.
- **7. Why might those alternatives be less appropriate?** Pydantic V2 is written in Rust (pydantic-core), making it 5–20x faster than pure-Python validators.
- **8. What are its limitations?** Strict typing can occasionally reject payloads with minor formatting variations unless custom validators are written.

---

### B. Infrastructure & Container Orchestration

#### 4. Kubernetes (Namespaces, ResourceQuotas, NetworkPolicies)
- **1. What is it?** An open-source container orchestration system for automating deployment, scaling, and management of containerized applications.
- **2. Why is it used?** Provides the actual multi-tenant sandbox execution layer.
- **3. Which exact files use it?** `backend/app/domains/sandbox/k8s_builder.py`, `k8s_client.py`.
- **4. How does it communicate with other components?** FastAPI communicates with the Kubernetes API server via HTTPS REST calls using `kubernetes` Python client.
- **5. What problem would occur without it?** Sandboxes would have to run as raw processes or Docker containers on a single host without CPU/memory limits or automated network isolation.
- **6. What are alternatives?** Docker Swarm, Nomad, AWS ECS.
- **7. Why might those alternatives be less appropriate?** Kubernetes is the de facto cloud-native industry standard; its declarative API enables fine-grained NetworkPolicies and ResourceQuotas.
- **8. What are its limitations?** High operational complexity, steep learning curve, and resource-heavy local development.

#### 5. NetworkPolicy (Default-Deny Isolation)
- **1. What is it?** A Kubernetes specification that controls traffic flow at the IP and port level (Layer 3/4) between pods and network endpoints.
- **2. Why is it used?** To enforce zero-trust multi-tenancy: pods in tenant A's sandbox cannot ping, port-scan, or send packets to tenant B's sandbox or the Kubernetes cluster control plane.
- **3. Which exact files use it?** `backend/app/domains/sandbox/k8s_builder.py:92-180`.
- **4. How does it communicate with other components?** Evaluated directly by the Kubernetes Container Network Interface (CNI) plugin (e.g., Calico, Cilium).
- **5. What problem would occur without it?** Kubernetes networking is flat by default; any pod can communicate with any other pod in the cluster across namespaces.
- **6. What are alternatives?** Service mesh mTLS (Istio/Linkerd), AWS Security Groups per pod.
- **7. Why might those alternatives be less appropriate?** NetworkPolicies are native to Kubernetes and require zero sidecar or control plane overhead.
- **8. What are its limitations?** Requires a CNI that supports NetworkPolicies (standard flannel does not enforce them; Calico/Cilium is required).

---

### C. Chaos Engineering & Proxies

#### 6. Toxiproxy
- **1. What is it?** A TCP proxy framework created by Shopify for simulating network conditions and chaotic failure scenarios.
- **2. Why is it used?** To inject latency, jitter, packet loss, and connection resets into live service communication without changing a single line of application source code.
- **3. Which exact files use it?** `backend/app/domains/sandbox/k8s_builder.py:283-300` (sidecar injection).
- **4. How does it communicate with other components?** Intercepts traffic on port 8080, applies configured "toxics", forwards to the application on port 8081, and exposes an HTTP control API on port 8474.
- **5. What problem would occur without it?** Engineers would have to hardcode artificial delays (`time.sleep()`) or error throws directly into their production microservices.
- **6. What are alternatives?** Chaos Mesh, LitmusChaos, Linux `tc` (traffic control) with `netem`.
- **7. Why might those alternatives be less appropriate?** `tc` and Chaos Mesh require elevated Linux kernel privileges (`CAP_NET_ADMIN` or root). Toxiproxy runs entirely in userspace as an unprivileged container.
- **8. What are its limitations?** Only proxies TCP connections explicitly routed through it; does not capture raw host socket traffic or UDP unless configured.

---

### D. Observability & Telemetry

#### 7. OpenTelemetry (OTel) & W3C TraceContext
- **1. What is it?** A vendor-neutral collection of APIs, SDKs, and tooling used to generate, collect, and export telemetry data (metrics, logs, and traces).
- **2. Why is it used?** Standardizes how distributed traces and metrics are modeled, ensuring ChaosEngine is compatible with industry standards.
- **3. Which exact files use it?** `backend/app/domains/observability/models.py`, `k8s/observability/otel-collector-config.yaml`.
- **4. How does it communicate with other components?** Microservices export spans over gRPC/HTTP using the OTLP protocol on port 4317 to the OpenTelemetry Collector.
- **5. What problem would occur without it?** Proprietary lock-in to specific APM vendors (Datadog, New Relic) and incompatible trace propagation headers.
- **6. What are alternatives?** OpenTracing (deprecated), Zipkin format.
- **7. Why might those alternatives be less appropriate?** OpenTelemetry is the official Cloud Native Computing Foundation (CNCF) standard succeeding OpenTracing and OpenCensus.
- **8. What are its limitations?** Distributed context propagation requires HTTP headers to be actively forwarded by every microservice in the call chain.

---

### E. AI & Large Language Models

#### 8. Groq Cloud / LLaMA 3.3
- **1. What is it?** An ultra-fast AI inference platform powered by Language Processing Units (LPUs) running open-source models like Meta's `llama-3.3-70b-versatile`.
- **2. Why is it used?** Generates comprehensive, natural language incident postmortems from structured RCA evidence in under 1 second.
- **3. Which exact files use it?** `backend/app/domains/postmortem/llm_client.py`.
- **4. How does it communicate with other components?** Communicates via HTTPS REST calls using `httpx` to `https://api.groq.com/openai/v1/chat/completions`.
- **5. What problem would occur without it?** Engineers would have to manually draft 5-page postmortems after every incident, slowing down knowledge sharing.
- **6. What are alternatives?** OpenAI (GPT-4o), Anthropic (Claude 3.5), Google Gemini.
- **7. Why might those alternatives be less appropriate?** Groq provides sub-second token generation at a fraction of the cost, making real-time UI generation snappy.
- **8. What are its limitations?** Requires an external API key and internet connectivity; risk of non-deterministic output if prompts are not strictly constrained.

---

### F. Frontend & UI Architecture

#### 9. React 19, @xyflow/react, and TanStack Query
- **1. What is it?** A modern web frontend stack comprising React 19 for reactive UI rendering, `@xyflow/react` for interactive graph topologies, and TanStack Query for asynchronous server state caching.
- **2. Why is it used?** Provides an intuitive, visual drag-and-drop microservice topology editor and real-time observability telemetry graphs.
- **3. Which exact files use it?** `src/routes/`, `src/features/topology/`, `src/services/api/`.
- **4. How does it communicate with other components?** Sends JSON requests over HTTP to `/api/v1/` endpoints using `fetch`/`apiClient.ts`.
- **5. What problem would occur without it?** Users would be forced to define complex microservice architectures and chaos experiments via manual YAML files and CLI flags.
- **6. What are alternatives?** Vue.js, Angular, Vis.js, D3.js.
- **7. Why might those alternatives be less appropriate?** React Flow (`@xyflow/react`) is the industry benchmark for node-based graph editors in modern web applications.
- **8. What are its limitations?** Complex graph layouts with 50+ animated nodes can experience frame drops on lower-end client hardware without canvas virtualization.
