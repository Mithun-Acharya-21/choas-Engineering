# 08 — Comprehensive SRE, Kubernetes & Chaos Engineering Glossary

**Target Audience:** Engineers, SREs, and Platform Architects needing an authoritative, jargon-free reference for all terminology used across ChaosEngine AI.

---

### A
- **Admission Controller:** A Kubernetes plugin that intercepts requests to the Kubernetes API server prior to persistence of the object, evaluating security rules (e.g., verifying that a container image comes from an approved repository).
- **Adjacency Matrix:** A 2D grid/matrix representation of a finite graph used by graph algorithms to indicate whether pairs of vertices (services) are adjacent (connected) in the topology.
- **Alert Fatigue:** The condition where on-call engineers become desensitized to monitoring alarms because of a high frequency of false positives or low-priority notifications.
- **Alembic:** A lightweight database migration tool for usage with the SQLAlchemy Database Toolkit for Python.
- **API Gateway:** A single entry-point microservice that accepts incoming client requests and routes them to appropriate backend microservices, handling authentication, SSL termination, and rate limiting.
- **ASGI (Asynchronous Server Gateway Interface):** The modern Python standard interface between async-capable web servers (like Uvicorn) and Python web frameworks (like FastAPI).

### B
- **Back-Edge:** An edge in a directed graph that points from a vertex to one of its ancestors in a Depth-First Search tree, mathematically proving the existence of a circular cycle.
- **Blast Radius:** The maximum extent of damage, latency, or disruption that an experiment, outage, or security breach can inflict on surrounding systems.
- **Burn Rate:** The speed at which an application's Service Level Objective (SLO) error budget is being consumed over time.

### C
- **Cascading Failure:** A failure in a distributed system where a fault in one service causes progressive, domino-style failures in dependent upstream services due to resource exhaustion or timeouts.
- **Circuit Breaker:** A design pattern in distributed systems that automatically detects failures and encapsulates the logic of preventing a failure from constantly recurring (opening the circuit) during maintenance or temporary outages.
- **ClusterIP:** The default Kubernetes Service type that exposes a pod workload on an internal IP address reachable only within the cluster SDN.
- **CNI (Container Network Interface):** The networking plugin layer in Kubernetes (e.g., Calico, Cilium, Flannel) responsible for allocating IP addresses to pods and enforcing NetworkPolicies.
- **Context Propagation:** The mechanism by which metadata (such as W3C `traceparent` headers) is transmitted across process and network boundaries in distributed systems.

### D
- **DAG (Directed Acyclic Graph):** A graph structure composed of directed edges with no closed loops; used to model dependency relationships between microservices.
- **Dead-Man's Switch:** An automated failsafe mechanism that activates when a heartbeat or human control signal stops, resetting chaos proxies to normal pass-through to prevent permanent outages.
- **Deterministic Algorithm:** An algorithm that, given a particular input, will always produce the exact same output, with the underlying machine always passing through the same sequence of states (in contrast to probabilistic LLMs).
- **DFS (Depth-First Search):** An algorithm for traversing or searching tree or graph data structures, exploring as deep as possible along each branch before backtracking.
- **Distributed Tracing:** A diagnostic technique for tracking and profiling requests as they traverse multiple network hops, microservices, and databases.

### E
- **eBPF (Extended Berkeley Packet Filter):** A revolutionary Linux kernel technology that allows custom bytecode programs to run inside the kernel without changing kernel source code or loading modules.
- **Error Budget:** The allowable threshold of unreliability an application can accumulate within a given time window (e.g. 0.1% errors allowed over 30 days under a 99.9% SLO).
- **Evidence Grounding:** In AI prompt engineering, the practice of strictly bounding the model's response to facts, entities, and data explicitly supplied in the prompt context to prevent hallucination.

### F
- **FastAPI:** A high-performance Python web framework for building APIs, leveraging standard Python type hints, Pydantic V2, and native asyncio event loops.
- **Fault Injection:** The deliberate introduction of errors, delays, or resource stress into a computer system to observe its fault-tolerance and recovery behavior.

### G
- **GIL (Global Interpreter Lock):** A mutex mechanism used in CPython to prevent multiple native operating system threads from executing Python bytecodes simultaneously.
- **Grafana Loki:** A horizontally-scalable, highly-available, multi-tenant log aggregation system inspired by Prometheus that indexes only metadata labels rather than full text.
- **Graph Centrality:** A measure in network graph theory that identifies the most important or influential nodes in a graph structure.

### H
- **Head-Based Sampling:** A trace collection strategy where the decision to sample and persist a trace is made at the very start of the request at the root span.
- **Histogram Quantile:** A mathematical function (e.g. `histogram_quantile(0.95, ...)` in PromQL) that calculates specific latency percentiles from pre-aggregated metric histogram buckets.
- **HTTPX:** A fully featured HTTP client for Python 3, supporting both sync and async APIs, HTTP/1.1, and HTTP/2.

### I
- **Idempotency:** A property of operations whereby performing the operation multiple times produces the exact same state as performing it once (e.g. applying a Kubernetes manifest multiple times).
- **Incident:** An unplanned interruption to or reduction in the quality of a digital service that impacts business operations or violates an SLO.
- **Ingress / Egress:** Ingress refers to network traffic entering a boundary (pod, namespace, cluster); Egress refers to network traffic exiting a boundary.

### J
- **Jaeger:** An open-source, end-to-end distributed tracing platform incubated by the CNCF used for monitoring and troubleshooting microservices-based distributed systems.
- **Jitter:** The statistical variance or irregularity in packet arrival times over a network connection.
- **JWT (JSON Web Token):** A compact, URL-safe means of representing claims to be transferred between two parties, digitally signed using cryptographic algorithms (e.g. HS256).

### K
- **Kubelet:** The primary node agent in Kubernetes that registers nodes with the API server and watches for PodSpecs to ensure containers are running and healthy.
- **Kubernetes (K8s):** An open-source system for automating deployment, scaling, and management of containerized applications.

### L
- **LimitRange:** A Kubernetes admission policy that enforces minimum and maximum compute resource constraints on individual pods or containers in a namespace.
- **Liveness Probe:** A Kubernetes diagnostic mechanism that checks if a container is running; if the probe fails, the kubelet kills the container and initiates restart policies.
- **LLaMA 3.3:** An open-weights Large Language Model developed by Meta capable of natural language reasoning, code synthesis, and structured report drafting.

### M
- **Microservices:** An architectural approach to software development where software is composed of small independent services that communicate over well-defined APIs.
- **Multi-Tenancy:** An architecture in which a single instance of a software application serves multiple independent customer organizations (tenants) with guaranteed data isolation.

### N
- **Namespace:** A virtual cluster boundary inside a physical Kubernetes cluster used to divide cluster resources between multiple users or tenants.
- **NetworkPolicy:** A Kubernetes resource that controls traffic flow between pods, namespaces, and external IP blocks at Layer 3 and Layer 4.

### O
- **Observability:** A measure of how well internal states of a system can be inferred from knowledge of its external outputs (metrics, traces, logs).
- **OpenTelemetry (OTel):** A vendor-neutral, open-source observability framework providing APIs, SDKs, and instrumentation libraries for distributed tracing and metrics.
- **OTLP (OpenTelemetry Protocol):** The general-purpose telemetry delivery protocol designed by OpenTelemetry for encoding metrics, traces, and logs over gRPC and HTTP.

### P
- **P95 / P99 Latency:** The 95th and 99th percentiles of request duration; represents the performance experienced by the slowest 5% and 1% of users, capturing the long tail.
- **Pod:** The smallest deployable unit of computing in Kubernetes, encapsulating one or more containers sharing network namespaces, storage volumes, and IP addresses.
- **Pod Security Admission (PSA):** A built-in Kubernetes admission controller that evaluates pod specifications against standard security profiles (`privileged`, `baseline`, `restricted`).
- **Postmortem:** A structured, blameless written retrospective conducted after a major production incident to document what happened, why it happened, and actionable remediation steps.
- **Prometheus:** An open-source systems monitoring and alerting toolkit featuring a multi-dimensional timeseries data model and the PromQL query language.
- **PromQL:** The functional query language used to evaluate timeseries data in Prometheus.
- **Pydantic:** A data parsing and validation library for Python that uses Python type annotations to enforce data schemas.

### R
- **RBAC (Role-Based Access Control):** A method of regulating access to computer or network resources based on the roles of individual users within an enterprise.
- **Readiness Probe:** A Kubernetes diagnostic mechanism that checks if a container is ready to accept incoming network traffic; if it fails, the pod is removed from Service endpoints.
- **ReportLab:** A Python library for programmatically generating Adobe Portable Document Format (PDF) files.
- **ResourceQuota:** A Kubernetes policy that limits the aggregate resource consumption (CPU, memory, pod count) within a specific namespace.
- **Root Cause Analysis (RCA):** The systematic process of identifying the fundamental, underlying causal factor responsible for a failure event.

### S
- **Sandbox:** An isolated, ephemeral computing environment used to safely execute, test, or experiment on software without risking production systems.
- **ServiceAccount:** A Kubernetes credential resource that provides an identity for processes running inside a pod to interact with the Kubernetes API server.
- **Sidecar Pattern:** A deployment pattern where a helper container runs inside the same PodSpec as the main application container, sharing localhost networking and lifecycle.
- **SLA (Service Level Agreement):** A legal contract between a service provider and a customer specifying expected reliability and financial penalties for downtime.
- **SLI (Service Level Indicator):** A quantifiable metric that measures how well a service is performing (e.g. error rate, latency).
- **SLO (Service Level Objective):** A formal, internal reliability goal set by engineering teams specifying the target performance of an SLI over an evaluation period.
- **Span:** The fundamental building block of a distributed trace; represents a single contiguous segment of execution time within a service call chain.

### T
- **Tail-Based Sampling:** A trace sampling strategy where the decision to persist a trace is made after the entire request has completed, allowing slow or errored traces to be preserved.
- **TCP (Transmission Control Protocol):** A fundamental transport-layer protocol providing reliable, ordered, and error-checked delivery of octets between networked applications.
- **Topological Centrality:** A mathematical metric in graph theory measuring the structural prominence or dependency depth of a vertex within a network.
- **Toxic:** In Toxiproxy, a configurable network degradation rule (e.g. latency, bandwidth throttle, socket drop) applied to a proxy stream.
- **Toxiproxy:** An open-source TCP proxy framework written in Go by Shopify specifically designed for simulating chaotic network conditions.
- **Trace ID:** A unique 128-bit hexadecimal identifier shared by all spans in a distributed trace, tracking a request across microservice boundaries.
- **TraceContext (W3C):** A universally standardized specification for passing distributed tracing context across HTTP headers (`traceparent`, `tracestate`).

### U
- **Userspace:** The memory and execution area where regular user programs and applications run, isolated from the privileged operating system kernel.
- **Uvicorn:** A lightning-fast, production-ready ASGI web server implementation for Python based on uvloop and httptools.

### W
- **W3C (World Wide Web Consortium):** The main international standards organization for the World Wide Web, governing standards like TraceContext.
- **Workload:** An application running on Kubernetes, typically managed by higher-level controllers like Deployments, StatefulSets, or DaemonSets.

### Z
- **Zero-Trust Security:** A security model requiring all users and services, inside or outside the network boundary, to be authenticated, authorized, and continuously validated before being granted access.
