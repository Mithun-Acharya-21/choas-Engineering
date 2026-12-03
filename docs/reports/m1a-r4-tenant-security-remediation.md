# ChaosEngine AI — M1A-R4 Tenant Security Remediation Report (DEF-003)

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R4 — Fix DEF-003 Tenant Identity Spoofing  
**Engineer:** Senior Backend Security Engineer  
**Date:** November 28, 2026  
**Status:** **DEF-003 FIXED AND VERIFIED** (DEF-002 remains UNRESOLVED)  

---

## 1. Original Vulnerability
- **Defect ID:** DEF-003 (HIGH Severity — Tenant Isolation Bypass)
- **Location:** `backend/app/domains/auth/dependencies.py` (Note: referenced in prompt as `backend/app/api/dependencies.py`; no file exists at that path in the repo).
- **Description:** `get_current_user()` allowed any authenticated caller to override the `tenant_id` claim in their verified JWT by supplying an arbitrary `X-Tenant-ID` HTTP header, with zero verification of tenant membership. Additionally, missing `tenant_id` claims fell back to a hardcoded default UUID (`"c1f7b0f6-9304-4c57-897e-d309085ec617"`).

---

## 2. Root Cause
Line 56 of `backend/app/domains/auth/dependencies.py` previously evaluated:
```python
active_tenant_str = x_tenant_id or jwt_tenant_id_str or "c1f7b0f6-9304-4c57-897e-d309085ec617"
```
This trusted client-controlled HTTP headers (`X-Tenant-ID`) over signed JWT claims, failed open to a hardcoded UUID when claims were absent, and never queried `TenantMembership` or `Tenant`/`User` active flags.

---

## 3. Previous Authentication Flow
1. Extract Bearer token and decode JWT (`verify_exp: True`).
2. Require only `sub`; `tenant_id` was optional.
3. Resolve `tenant_id` from `X-Tenant-ID` header first, then JWT `tenant_id`, then hardcoded default UUID.
4. Trust JWT `role` claim directly without checking `TenantMembership`.

---

## 4. New Trusted Tenant Resolution Flow
Responsibilities are now separated across three distinct layers in `backend/app/domains/auth/dependencies.py`:

1. **`authenticate_jwt()` (JWT Identity Layer):**
   - Validates Bearer token signature, expiration (`exp`), required claims (`sub`, `exp`, `tenant_id`), and optional `iss`/`aud` claims (`JWT_ISSUER`, `JWT_AUDIENCE`).
   - Fails closed (`401 Unauthorized`) if `sub` or `tenant_id` is missing or malformed. No hardcoded default tenant UUID exists.
2. **`get_tenant_repository()` (Membership Store Provider):**
   - Yields `PostgresTenantRepository(session)` when `db_manager.is_connected` is `True`.
   - Fails closed (`503 Service Unavailable`) in `production` if database connectivity is unavailable.
   - Yields `None` only in non-production `in_memory` mode (unless overridden via FastAPI `dependency_overrides` in tests).
3. **`resolve_tenant_context()` (Tenant & Membership Authorization Layer):**
   - When a membership repository is active: verifies active `Tenant` (`is_active=True`), active `User` (`is_active=True`), and active `TenantMembership` (`status="active"`), and uses `membership.role` as the authoritative `AuthContext.role`.
   - When no membership repository is active (non-production in-memory mode): rejects any `X-Tenant-ID` header that conflicts with `jwt_tenant_id` (`403 Forbidden`).

---

## 5. Files Modified / Created
- **Modified:** [backend/app/core/config.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/core/config.py) — Added optional `JWT_ISSUER` and `JWT_AUDIENCE`.
- **Modified:** [backend/app/core/security.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/core/security.py) — Enforced `require: ["sub", "exp"]` and optional `iss`/`aud` validation.
- **Modified:** [backend/app/repositories/tenant_repository.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/repositories/tenant_repository.py) — Added `get_user_by_id()` to `ITenantRepository`, `PostgresTenantRepository`, and `InMemoryTenantRepository`, plus `status` and `is_active` support on in-memory entities.
- **Modified:** [backend/app/domains/auth/dependencies.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/domains/auth/dependencies.py) — Refactored into `authenticate_jwt`, `get_tenant_repository`, `resolve_tenant_context`, and `get_current_user`.
- **Modified:** [backend/tests/test_postmortem_api.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/tests/test_postmortem_api.py) — Updated `test_tenant_isolation_boundary` to verify `403 Forbidden` on spoofed `X-Tenant-ID` and `404 Not Found` with a genuine foreign tenant token.
- **Created:** [backend/tests/test_tenant_security.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/tests/test_tenant_security.py) — 14 end-to-end HTTP security tests.

---

## 6. Membership Verification Behavior
When `ITenantRepository` is active, `resolve_tenant_context()` verifies:
1. Target `Tenant` exists and `tenant.is_active is True`.
2. Authenticated `User` exists and `user.is_active is True`.
3. `TenantMembership` exists for `(target_tenant_id, user_id)` and `membership.status == "active"`.
4. `AuthContext.role` is populated from `membership.role` (ignoring any tampered/stale role claim in the JWT).

---

## 7. Tenant-Switching Policy
- **With Active Membership Store:** Switching tenants via `X-Tenant-ID` is permitted **only** when the authenticated user holds an active `TenantMembership` in the target active tenant. Otherwise, `403 Forbidden` is returned.
- **Without Active Membership Store (Non-Production In-Memory Mode):** Any `X-Tenant-ID` differing from the verified JWT `tenant_id` is rejected with `403 Forbidden`.
- **Request Body `tenant_id`:** Ignored by Pydantic request schemas; routes pass `auth.tenant_id` from `AuthContext`.

---

## 8. Security Tests & Exact Results
Command: `python -m pytest backend/tests/test_tenant_security.py -v`  
Result: **14 passed in 0.50s**

| Test | Scenario Verified | Result |
| :--- | :--- | :--- |
| `test_authentication_valid_jwt` | Valid JWT grants access (`200`) | PASSED |
| `test_authentication_missing_jwt` | Missing Bearer token rejected (`401`) | PASSED |
| `test_authentication_malformed_jwt` | Malformed token rejected (`401`) | PASSED |
| `test_authentication_invalid_signature_jwt` | Invalid HMAC signature rejected (`401`) | PASSED |
| `test_authentication_expired_jwt` | Expired JWT rejected (`401`) | PASSED |
| `test_authentication_missing_tenant_id_claim_fails_closed` | Missing `tenant_id` claim fails closed (`401`) | PASSED |
| `test_valid_jwt_with_active_membership_grants_access` | Valid JWT + active membership uses DB role (`201`) | PASSED |
| `test_valid_jwt_without_membership_rejected` | Valid JWT with no membership rejected (`403`) | PASSED |
| `test_suspended_membership_rejected` | Suspended membership rejected (`403`) | PASSED |
| `test_inactive_tenant_and_inactive_user_rejected` | Inactive tenant or user rejected (`403`) | PASSED |
| `test_arbitrary_x_tenant_id_header_rejected_in_memory_and_db_modes` | Arbitrary `X-Tenant-ID` rejected (`403`) | PASSED |
| `test_tenant_switching_requires_active_membership` | Valid switch enforces target DB role; invalid switch returns `403` | PASSED |
| `test_request_body_tenant_id_cannot_override_authenticated_context` | Body `tenant_id` ignored; uses `auth.tenant_id` | PASSED |
| `test_cross_tenant_http_isolation_and_non_disclosure` | Cross-tenant sandbox/topology/version access returns `404` (no disclosure) | PASSED |

---

## 9. Full Regression Results
- Command: `python -m pytest backend/tests -q`
- Result: **152 passed, 117 warnings in 11.23s** (138 prior tests + 14 new security tests).
- Static checks: `ruff`, `mypy`, `flake8` are not installed in this environment.

---

## 10. Remaining Limitations
- **DEF-002 (CRITICAL — UNRESOLVED):** Sandbox and topology HTTP routes/services are still backed by in-memory globals rather than PostgreSQL sessions, so end-to-end membership verification against a live PostgreSQL 16 database was not executed (verified via `InMemoryTenantRepository` wired into FastAPI `dependency_overrides` and SQLite persistence tests).
- **M1A is not yet complete.** Next remediation phase: **DEF-002** (wiring API routes and domain services to PostgreSQL repositories).
