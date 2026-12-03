# 00 — ChaosEngine AI: Project Overview & The "From Zero" Guide

**Target Audience:** Beginner to Intermediate Engineer preparing for SRE, Kubernetes, and Backend interviews.  
**Repository Audited:** `https://github.com/Mithun-Acharya-21/choas-Engineering`  
**Milestone:** M0 — Architecture Audit & Technical Onboarding  

---

## 1. What is ChaosEngine AI?

**ChaosEngine AI** is a multi-tenant cloud-native platform designed to help engineering teams test how their microservices behave when things break in production, detect service level objective (SLO) degradations, and use deterministic algorithms plus Large Language Models (LLMs) to diagnose the root cause of failures and automatically write incident postmortems.

### The Problem It Solves
Modern software is built from dozens or hundreds of small, communicating programs called **microservices**. When an application lives on a single server, debugging is straightforward: inspect the server's logs. But when an application is split across 50 Kubernetes pods communicating over an unreliable network, a minor slowdown in a low-level service (e.g., payment or inventory) causes cascading timeouts, retry storms, thread pool exhaustion, and customer outages across the entire platform.

Engineers face two major challenges:
1. **Unpredictability:** You don't know how your system behaves during a network spike or server crash until it happens in production at 3:00 AM.
2. **Investigation Fatigue:** When an outage occurs, on-call engineers spend hours manually sifting through gigabytes of logs, metrics, and trace graphs to answer a simple question: *"What broke first, and why?"*

ChaosEngine provides an isolated playground (a **sandbox**) to safely simulate real-world disasters (like network latency or packet loss), observes the impact on live traffic, mathematically pinpoints the failure source, and generates a ready-to-publish postmortem report.

---

## 2. The Core Scenario: A Breakdown from Scratch

Imagine an e-commerce website with four microservices:

```
[ User Browser ]
       │
       ▼
1. [ API Gateway ]  (Port 8080 - Directs public traffic to backend services)
       │
       ▼
2. [ Order Service ] (Port 8081 - Processes shopping carts and checkouts)
     ├───► 3. [ Payment Service ]   (Port 8082 - Charges credit cards)
     └───► 4. [ Inventory Service ] (Port 8083 - Checks warehouse stock)
```

### The Normal Day
1. A customer clicks "Buy Now" on the frontend.
2. The **API Gateway** receives the HTTP request and routes it to the **Order Service**.
3. The **Order Service** calls the **Inventory Service** to verify items are in stock (~15ms).
4. The **Order Service** calls the **Payment Service** to charge the card (~50ms).
5. Both calls succeed. Total checkout response time: **~70ms**.

### The Disaster Scenario
One afternoon, the **Payment Service** experiences severe database lock contention or cloud network degradation. Instead of taking 50ms, calls to the Payment Service take **5,000ms (5 seconds)**.

**The Cascading Chain Reaction:**
1. The **Order Service** has an internal pool of 100 worker threads.
2. Because each payment request now takes 5 seconds instead of 50ms, threads stay blocked 100 times longer.
3. Within 10 seconds, all 100 worker threads in the Order Service are stuck waiting on Payment.
4. New checkout requests arrive at the Order Service. With no free threads, the Order Service throws `504 Gateway Timeout` or crashes from out-of-memory errors.
5. The **API Gateway** starts returning `502 Bad Gateway` to end-users.
6. Customers see: *"Checkout Failed. Please try again."*

### How ChaosEngine Steps In
Instead of waiting for this outage to happen on Black Friday, an SRE uses ChaosEngine:
1. **Creates a Sandbox:** Spins up an isolated Kubernetes namespace containing copies of all four services.
2. **Injects a Network Fault:** Tells ChaosEngine: *"Add 500ms of latency to the Payment Service for 5 minutes."*
3. **Observes Telemetry:** The platform monitors latency percentiles (P95/P99) and error rates.
4. **Detects the Incident:** An automated triage engine notices the Order Service's SLO error budget burning at 14x normal rate and creates an incident.
5. **RCA Engine Diagnoses:** The deterministic graph engine analyzes the call tree and flags: *"Payment Service is 98% likely the root cause due to anomalous upstream latency propagation."*
6. **AI Postmortem:** An LLM generates an executive summary, chronological timeline, root cause analysis, and remediation recommendations (e.g., *"Add a circuit breaker and 500ms timeout to Order Service"*).

---

## 3. The 10 Foundational Concepts Explained

### 1. Chaos Engineering
- **Beginner Definition:** The practice of intentionally breaking software in controlled environments to discover weaknesses before customers find them.
- **Real-World Analogy:** A building fire drill or a vaccine. You expose the body to a tiny, controlled dose of a pathogen so it develops antibodies.
- **Technical Explanation:** Inducing controlled hardware, network, or software faults (latency, packet loss, process kills) into distributed systems to validate fault tolerance, fallback mechanisms, and circuit breakers.
- **In ChaosEngine:** Users schedule experiments targeting specific microservices with network degradation.

### 2. Sandbox
- **Beginner Definition:** A private, isolated miniature clone of your application where you can experiment and break things without affecting real users.
- **Real-World Analogy:** A crash-test facility where car manufacturers crash test dummies into walls instead of crashing real cars on public highways.
- **Technical Explanation:** A dedicated Kubernetes Namespace configured with strict `ResourceQuotas` (CPU/RAM caps) and `NetworkPolicies` (default-deny egress/ingress) ensuring complete multi-tenant tenant isolation.
- **In ChaosEngine:** Implemented in `backend/app/domains/sandbox/`, dynamically generating isolated namespaces prefixed with `sandbox-`.

### 3. Microservice
- **Beginner Definition:** Designing an application as a collection of small, independent programs that do one specific job and talk over the network.
- **Real-World Analogy:** A restaurant kitchen where one person chops vegetables, one cooks meat, one plates desserts, and a waiter passes orders between them.
- **Technical Explanation:** An architectural style decomposing monolithic software into single-responsibility, independently deployable services communicating via HTTP/REST or gRPC.
- **In ChaosEngine:** Managed via the Service Topology Editor (`backend/app/domains/topology/`) and deployed as Kubernetes Deployments.

### 4. Network Faults
- **Beginner Definition:** Problems that happen while information travels between computers over physical wires and routers.
- **Real-World Analogy:** A traffic jam or a dropped phone call while driving through a tunnel.
- **Technical Explanation:** Layer 4 (TCP) or Layer 7 (HTTP) disruptions, including artificial round-trip latency, jitter (variance in latency), bandwidth throttling, packet loss, or connection drops.
- **In ChaosEngine:** Represented by `ToxicConfig` models (latency, jitter, packet loss, bandwidth limits).

### 5. Toxiproxy
- **Beginner Definition:** A proxy program designed by Shopify specifically to simulate network failures and bad connections between servers.
- **Real-World Analogy:** An evil postal worker who intentionally holds your letters for 3 days or shreds every 10th envelope before delivering them.
- **Technical Explanation:** A TCP proxy running in userspace that sits between client and server. It exposes a management API (port 8474) allowing operators to dynamically inject "toxics" (latency, bandwidth, down) into live sockets.
- **In ChaosEngine:** Injected as a sidecar container (`toxiproxy-sidecar`, image `ghcr.io/shopify/toxiproxy:2.9.0`) inside every Kubernetes pod deployment.

### 6. Observability
- **Beginner Definition:** The ability to understand what is happening inside a complex system based on the external signals it outputs.
- **Real-World Analogy:** The dashboard of a modern car showing speed, fuel level, engine temperature, and tire pressure.
- **Technical Explanation:** Inferring the internal states of a distributed system from three fundamental telemetry pillars: **Metrics** (numeric counters/gauges over time), **Logs** (timestamped text events), and **Traces** (distributed request paths).
- **In ChaosEngine:** Managed by `backend/app/domains/observability/engine.py` and OpenTelemetry manifests.

### 7. Distributed Tracing
- **Beginner Definition:** A tracking number (like a FedEx tracking code) attached to a user's click that follows it across every server it touches.
- **Real-World Analogy:** A baggage claim barcode scanned at the check-in desk, luggage carousel, plane cargo hold, and destination airport.
- **Technical Explanation:** A method for profiling distributed requests. When a request begins, an initial `Trace ID` is created. Each sub-operation creates a `Span` with a `Span ID`, `parent_span_id`, and duration, serialized across HTTP headers via the W3C TraceContext standard (`traceparent`).
- **In ChaosEngine:** Implemented in `DistributedTrace` and `TraceSpan` models in `backend/app/domains/observability/models.py`.

### 8. Incident
- **Beginner Definition:** An active problem where software is broken or failing to meet the quality promises made to users.
- **Real-World Analogy:** A fire alarm ringing in an apartment building signaling active danger.
- **Technical Explanation:** An unplanned interruption or reduction in the quality of an IT service. In SRE practice, an incident is triggered when an SLO (Service Level Objective) error budget burns at an unacceptable rate.
- **In ChaosEngine:** Evaluated in `backend/app/domains/incident/detection.py` using multi-window burn rate triage algorithms.

### 9. Root Cause Analysis (RCA)
- **Beginner Definition:** Finding the true initial spark that caused a big fire, rather than blaming the smoke.
- **Real-World Analogy:** A doctor diagnosing an underlying bacterial infection instead of just treating the fever with ice.
- **Technical Explanation:** The systematic process of identifying the fundamental causal factor responsible for a failure event. In distributed systems, this requires separating the origin service from downstream victim services suffering cascading failures.
- **In ChaosEngine:** Executed in `backend/app/domains/rca/engine.py` using a 4-term deterministic scoring equation combining topology depth, telemetry deviation, log anomalies, and experiment timestamps.

### 10. Large Language Models (LLM) in Postmortems
- **Beginner Definition:** An AI writing assistant that reads technical charts and data, then drafts a clean, readable incident report for human managers and engineers.
- **Real-World Analogy:** A court stenographer and legal clerk who listens to trial testimony and produces a well-structured legal brief.
- **Technical Explanation:** Generative AI models (such as LLaMA 3.3 or Gemini) used strictly as natural language synthesizers. They consume structured JSON evidence from the deterministic RCA engine and draft a standardized postmortem document.
- **In ChaosEngine:** Handled by `backend/app/domains/postmortem/service.py` and `llm_client.py` using structured prompt templates and evidence grounding.
