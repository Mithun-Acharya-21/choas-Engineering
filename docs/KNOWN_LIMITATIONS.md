# ChaosEngine AI — Known Limitations

1. **In-Memory Subsystems:** `observability/engine.py`, `incident/service.py`, `rca/service.py`, and `postmortem/service.py` still store state in module-level dictionaries rather than PostgreSQL tables.
2. **Simulated Observability & Kubernetes:** `observability/engine.py` generates simulated metrics/traces/logs rather than querying Prometheus/Jaeger/Loki; Kubernetes provisioning is verified against `MockK8sClient` rather than a live Kind cluster.
3. **Groq Live Key:** Local/CI tests default to `LLM_PROVIDER="mock"` (with `DeterministicFallbackGenerator` if Groq is unreachable) so tests never require paid API credentials; live Groq synthesis requires setting `LLM_PROVIDER="groq"` and a valid `GROQ_API_KEY` in `.env`.
4. **Exposed Keys in Git History:** Earlier commits of `.env.example` contained API keys; `.env.example` has been scrubbed, and those keys must be rotated at the provider consoles.
5. **Frontend Mock Fallback:** Several UI components retain local mock fallbacks when `VITE_USE_MOCK_DATA` is unset or when optional observability endpoints return empty data.
