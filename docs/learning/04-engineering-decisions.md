# 04 — Architectural & Engineering Decisions Audit

**Target Audience:** SREs, Systems Architects, and Technical Interviewers evaluating the design trade-offs of ChaosEngine AI.  
**Classification:** Audit of Documented ADRs vs. Inferred Engineering Rationales.

---

## 1. Decision: Two-Tier Root Cause Analysis (Deterministic Math + Generative AI)
- **Status:** **Documented Architecture Decision** (`docs/08_deterministic_rca.md`, `docs/09_ai_assisted_rca.md`).
- **Problem Being Solved:** LLMs are prone to hallucinating facts, guessing incorrect root causes, and providing non-reproducible answers when handed raw logs. Conversely, pure mathematical algorithms produce dry numbers without actionable human guidance.
- **Chosen Approach:** Split RCA into two distinct tiers:
  - **Tier 1 (Deterministic RCA):** Pure graph traversal and weighted mathematical equations calculate candidate scores with evidence provenance.
  - **Tier 2 (Generative AI):** An LLM reads Tier 1's structured output and synthesizes natural language postmortems and remediation advice.
- **Why It Makes Sense:** Guarantees that the critical decision—*"Which service broke?"*—is 100% reproducible, auditable, and mathematically provable. The LLM is used strictly as a communication tool.
- **Alternatives Considered:** (1) Pure LLM analysis where all logs and metrics are dumped directly into a prompt context; (2) Traditional APM threshold rules without AI postmortems.
- **Trade-offs:** Requires maintaining a custom scoring equation and graph analyzer in Python, but prevents catastrophic AI hallucinations during incident investigations.
- **Security Implications:** Eliminates prompt injection vectors that could trick an LLM into altering the root cause verdict.

---

## 2. Decision: Userspace Toxiproxy Sidecars vs. Kernel Chaos (eBPF / Linux `tc`)
- **Status:** **Documented Architecture Decision** (`docs/03_sandbox_provisioning.md`, `docs/kubernetes_security.md`).
- **Problem Being Solved:** Simulating network latency and packet loss inside a Kubernetes cluster without compromising the host node's security.
- **Chosen Approach:** Automatically inject Shopify's `toxiproxy:2.9.0` as an unprivileged sidecar container in every microservice pod and rewrite the Kubernetes Service to route traffic through port 8080.
- **Why It Makes Sense:** Multi-tenant clusters cannot grant root privileges (`CAP_NET_ADMIN` or `privileged: true`) to user workloads. Toxiproxy operates completely in userspace as a standard TCP socket forwarder.
- **Alternatives Considered:** (1) Chaos Mesh daemonsets using eBPF or Linux `tc/netem`; (2) Istio service mesh fault injection.
- **Trade-offs:** Userspace proxying adds minor CPU overhead and requires container port remapping, but provides complete tenant safety.
- **Security Implications:** Pods run under standard unprivileged security contexts (`automountServiceAccountToken: False`, non-root).

---

## 3. Decision: Asynchronous Decoupled Provisioning via `asyncio.create_task`
- **Status:** **Inferred Architectural Rationale** (derived from `backend/app/domains/sandbox/service.py:158`).
- **Problem Being Solved:** Kubernetes API requests (creating namespaces, applying quotas, deploying 4+ workloads) can take several seconds. A synchronous REST API would block the HTTP worker and cause client timeouts.
- **Chosen Approach:** The `create_sandbox` endpoint creates a database record with status `PENDING`, spawns `asyncio.create_task(self._provision_workflow(sandbox.id))`, and returns HTTP 201 Created to the caller in **under 10ms**.
- **Why It Makes Sense:** Provides an instantaneous user experience. The client polls or listens via WebSockets for the transition from `PENDING` to `READY`.
- **Alternatives Considered:** (1) Synchronous blocking API calls; (2) Distributed Celery workers backed by Redis/RabbitMQ.
- **Trade-offs:** Using in-memory `asyncio.create_task` is lightweight and requires no external Redis cluster, but if the FastAPI process crashes mid-provisioning, the task is lost. (Roadmap: transition to durable task queues).
- **Operational Implications:** Low infrastructure footprint for local development and demos.

---

## 4. Decision: Multi-Tenant Zero-Trust Isolation (Namespace + ResourceQuota + NetworkPolicy)
- **Status:** **Documented Architecture Decision** (`docs/08_security_architecture.md`, `docs/kubernetes_security.md`).
- **Problem Being Solved:** Preventing a malicious or runaway experiment in Tenant A's sandbox from consuming all cluster CPU/RAM or sniffing traffic from Tenant B.
- **Chosen Approach:** Defense-in-depth triad:
  1. **Namespace Isolation:** Every sandbox lives in a dedicated namespace prefixed with `sandbox-`.
  2. **ResourceQuota & LimitRange:** Enforces hard caps on CPU cores (4.0), memory (8GiB), and total pods (20).
  3. **Default-Deny NetworkPolicy:** Drops all cross-namespace ingress and egress; surgically whitelists only intra-namespace pods, CoreDNS, and the chaos control plane.
- **Why It Makes Sense:** Enforces the principle of least privilege at the Kubernetes SDN layer.
- **Security Implications:** Even if a container in Tenant A is fully compromised, the attacker cannot reach any other tenant's pods or the Kubernetes control plane.

---

## 5. Decision: Container Image Security Allowlist (Admission Guardrail)
- **Status:** **Documented Architecture Decision** (`docs/kubernetes_security.md`, implemented in `backend/app/domains/sandbox/safety.py`).
- **Problem Being Solved:** Preventing users from deploying untrusted Docker images containing malware, cryptominers, or host-escape exploits.
- **Chosen Approach:** Enforce a strict regex allowlist (`APPROVED_CONTAINER_IMAGES`) during both topology validation and manifest generation.
- **Why It Makes Sense:** Protects the cluster infrastructure from supply-chain attacks and unauthorized binary execution.
- **Trade-offs:** Users cannot deploy arbitrary public Docker Hub images without first adding them to the platform allowlist.
- **Security Implications:** Prevents unauthorized container images from ever reaching the Kubernetes API server.

---

## 6. Decision: Multi-Window Burn Rate Alerting vs. Single-Threshold Alerts
- **Status:** **Documented Architecture Decision** (`docs/07_incident_detection.md`, `docs/slo_and_error_budget.md`).
- **Problem Being Solved:** Single-threshold alerts (e.g. "alert if latency > 200ms for 1 minute") generate massive alert fatigue from temporary network blips.
- **Chosen Approach:** Implement Google SRE multi-window burn rate triage. Evaluates both a short window (5 minutes) and a long window (1 hour). An incident is created only if both windows confirm error budget consumption exceeding the burn rate threshold.
- **Why It Makes Sense:** High precision and rapid detection without false positives.
- **Trade-offs:** Slightly more complex mathematical evaluation than basic threshold checks.
