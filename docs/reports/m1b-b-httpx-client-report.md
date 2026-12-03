# ChaosEngine M1B-B: Async Toxiproxy HTTPX Client Report

**Milestone:** M1B-B — Production-Quality Async Toxiproxy HTTPX Client  
**Verdict:** **PASS**

---

## 1. Summary

Implemented a production-quality asynchronous HTTPX client package for the Toxiproxy 2.9.0 REST API at `backend/app/integrations/toxiproxy/`, integrated configuration into `backend/app/core/config.py`, `docker-compose.yml`, and `.env.example`, and verified the client with deterministic `httpx.MockTransport` unit tests, a live integration test against the running `ghcr.io/shopify/toxiproxy:2.9.0` container, and the full backend test suite.

---

## 2. Architecture & Files Created / Modified

### Created
- `backend/app/integrations/toxiproxy/__init__.py` — Public package exports for client, configuration, request/response models, and exceptions.
- `backend/app/integrations/toxiproxy/config.py` — `ToxiproxyConfig` with `http://`/`https://` `base_url` validation, `from_settings(app_settings)` constructor, and `auth_token` (`repr=False`).
- `backend/app/integrations/toxiproxy/exceptions.py` — Typed exception hierarchy:
  - `ToxiproxyError`
  - `ToxiproxyConfigurationError`
  - `ToxiproxyConnectionError`
  - `ToxiproxyTimeoutError`
  - `ToxiproxyInvalidPayloadError`
  - `ToxiproxyResponseError`
  - `ToxiproxyBadRequestError` (HTTP 400)
  - `ToxiproxyNotFoundError` (HTTP 404)
  - `ToxiproxyConflictError` (HTTP 409)
  - `ToxiproxyServerError` (HTTP 5xx)
- `backend/app/integrations/toxiproxy/models.py` — Typed request/response models:
  - `ToxicType`, `StreamDirection`
  - `ProxyCreateRequest`, `ProxyUpdateRequest`, `ProxyResponse`
  - `ToxicCreateRequest` (with attribute validation for `latency`, `bandwidth`, `timeout`, `slow_close`, `reset_peer`), `ToxicUpdateRequest`
  - `ToxiproxyVersionResponse`
- `backend/app/integrations/toxiproxy/client.py` — `AsyncToxiproxyClient` using a single pooled `httpx.AsyncClient`, async context manager (`__aenter__`/`__aexit__`) + explicit `close()`, injectable `transport`, structured logging (never logging auth headers or tokens), and `create_toxiproxy_client()` factory without global mutable client state.
- `backend/tests/test_toxiproxy_client.py` — 6 deterministic unit tests using `httpx.MockTransport`.
- `backend/tests/test_toxiproxy_live.py` — Live integration test (`test_live_toxiproxy_proxy_and_toxic_lifecycle`) against real Toxiproxy 2.9.0 (`http://127.0.0.1:8474`) with `try/finally` cleanup.

### Modified
- `backend/app/core/config.py` — Added `TOXIPROXY_BASE_URL`, `TOXIPROXY_CONNECT_TIMEOUT_SECONDS`, `TOXIPROXY_READ_TIMEOUT_SECONDS`, `TOXIPROXY_MAX_CONNECTIONS`, `TOXIPROXY_MAX_KEEPALIVE_CONNECTIONS`, `TOXIPROXY_MAX_RETRIES`, and `TOXIPROXY_AUTH_TOKEN`.
- `docker-compose.yml` — Added `TOXIPROXY_BASE_URL=http://toxiproxy:8474`, `TOXIPROXY_CONNECT_TIMEOUT_SECONDS=2.0`, and `TOXIPROXY_READ_TIMEOUT_SECONDS=5.0` to the `backend` service environment.
- `.env.example` — Documented `TOXIPROXY_BASE_URL="http://127.0.0.1:8474"` and timeout/pool/retry defaults.

---

## 3. Configuration & Dependency Injection Strategy

- **Inside Docker (`backend` container):** Uses the Docker service hostname and internal API port (`TOXIPROXY_BASE_URL=http://toxiproxy:8474`) on `chaosengine-network`.
- **Host-based local development & tests:** Uses the loopback-published API port (`TOXIPROXY_BASE_URL="http://127.0.0.1:8474"`).
- **DI / Lifecycle:** `create_toxiproxy_client()` constructs a configured `AsyncToxiproxyClient` from `ToxiproxyConfig.from_settings(...)` with a single pooled `httpx.AsyncClient` and explicit `close()` / `async with` lifecycle management, avoiding module-level mutable client globals.

---

## 4. Verified Toxiproxy 2.9.0 Endpoints & Semantics

Probed and verified against live `ghcr.io/shopify/toxiproxy:2.9.0` at `http://127.0.0.1:8474`:

| Endpoint | Method | Verified Status |
|---|---|---|
| `/version` | `GET` | `200` (`{"version": "2.9.0"}`) |
| `/proxies` | `GET` | `200` |
| `/proxies` | `POST` | `201` / `409` |
| `/proxies/{name}` | `GET` | `200` / `404` |
| `/proxies/{name}` | `POST` | `200` |
| `/proxies/{name}` | `DELETE` | `204` |
| `/proxies/{name}/toxics` | `POST` | `200` |
| `/proxies/{name}/toxics` | `GET` | `200` |
| `/proxies/{name}/toxics/{toxic}` | `GET` | `200` |
| `/proxies/{name}/toxics/{toxic}` | `PATCH` | `200` |
| `/proxies/{name}/toxics/{toxic}` | `DELETE` | `204` |

**Notable API behavior verified:** Toxiproxy 2.9.0 returns HTTP `200` (not `201`) on `POST /proxies/{name}/toxics`, and accepts both `PATCH` and `POST` on `/proxies/{name}/toxics/{toxic}`.

---

## 5. Timeout & Retry Semantics

- Separate configurable connect and read timeouts (`TOXIPROXY_CONNECT_TIMEOUT_SECONDS`, `TOXIPROXY_READ_TIMEOUT_SECONDS`) and connection pool limits (`TOXIPROXY_MAX_CONNECTIONS`, `TOXIPROXY_MAX_KEEPALIVE_CONNECTIONS`).
- **Safe retry policy:** Retries are performed **only** on idempotent `GET` and `DELETE` requests for `ConnectError`, `TimeoutException`, or HTTP `502`/`503`/`504` up to `TOXIPROXY_MAX_RETRIES`. Non-idempotent `POST` and `PATCH` requests are never retried (`retryable=False`).

---

## 6. Verification Results

### Unit & Live Toxiproxy Client Tests
Command:
```powershell
python -m pytest backend/tests/test_toxiproxy_client.py backend/tests/test_toxiproxy_live.py -v
```
Result: **`7 passed in 0.70s`**
- 6 deterministic `httpx.MockTransport` unit tests covering config validation, proxy CRUD and client close, toxic CRUD and attribute validation, HTTP `400`/`404`/`409`/`500` exception mapping, connection/timeout/invalid JSON/schema errors, and retry policy (`GET` retries, `POST` does not).
- 1 live integration test (`test_live_toxiproxy_proxy_and_toxic_lifecycle`) against `http://127.0.0.1:8474` with `try/finally` cleanup.

### Post-Test Cleanup Verification
Command:
```powershell
python -c "import httpx; print('PROXIES_AFTER_TEST:', httpx.get('http://127.0.0.1:8474/proxies').json())"
```
Result: **`PROXIES_AFTER_TEST: {}`**

### Full Backend Regression Suite
Command:
```powershell
python -m pytest backend/tests -q
```
Result: **`161 passed, 136 warnings in 11.61s`**

---

## 7. Known Limitations / Scope Boundaries

- M1B-B implements only the low-level asynchronous Toxiproxy HTTPX client, configuration, models, exceptions, and tests.
- Tenant-scoped proxy lifecycle management (M1B-C) and fault experiment orchestration (M1B-D / M1C) remain intentionally out of scope until explicit approval.
- Live integration test `backend/tests/test_toxiproxy_live.py` requires the `chaosengine-toxiproxy` container to be running and reachable at `TOXIPROXY_BASE_URL` (`http://127.0.0.1:8474`).
