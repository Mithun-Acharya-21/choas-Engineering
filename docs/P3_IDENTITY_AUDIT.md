# ChaosEngine AI — P3 Identity & Multi-Tenant Platform Audit

**Date:** 2026-12-03  
**Phase:** P3 Phase 1 (Audit Only — No Application Code Modified)  
**Baseline:** `182 passed, 0 failed, 0 skipped`; Alembic head `0005`

---

## 1. Existing Models & Database Schema

| Entity | Location | Current State | Gaps for P3 |
|---|---|---|---|
| **User** | `backend/app/db/models/tenant.py` | `id`, `email` (unique), `hashed_password` (nullable), `full_name`, `is_active`, `created_at`, `updated_at` | No password hashing/verification helpers; no `create_user` or `get_user_by_email` repository methods |
| **Tenant** | `backend/app/db/models/tenant.py` | `id`, `slug` (unique), `name`, `tier`, `is_active`, `created_at`, `updated_at` | No `update_tenant` or `list_tenants_for_user` repository methods |
| **TenantMembership** | `backend/app/db/models/tenant.py` | `id`, `tenant_id`, `user_id`, `role` (`TenantOwner`, `Engineer`, `Viewer`), `status` (`active`), `uq_tenant_user_membership` | No `update_membership` / role-change / member-listing methods |
| **Project** | *Not implemented* | `SandboxModel.project_id`, `TopologyModel.project_id`, `ExperimentModel.project_id` are un-FK'd UUIDs | **Missing `ProjectModel` (`projects` table)**, Alembic migration `0006`, `IProjectRepository`, and soft-delete (`deleted_at` / `is_active`) |

---

## 2. Security, JWT, and Password Hashing

- **JWT (`backend/app/core/security.py`):**
  - `create_access_token(user_id, tenant_id, role, email, expires_delta)` and `decode_access_token(token)` are implemented with `PyJWT` (`HS256`), `iat`/`exp`, and optional `iss`/`aud`.
  - Production `JWT_SECRET_KEY` validation (`validate_jwt_secret` in `backend/app/core/config.py`) is enforced.
  - **Gap:** No refresh token creation/validation (`token_type="refresh"`) and no password hashing/verification utilities (`bcrypt` is already installed in the environment; `argon2-cffi` is not installed).
- **Auth & RBAC Dependencies (`backend/app/domains/auth/dependencies.py`):**
  - `authenticate_jwt`, `resolve_tenant_context`, `get_current_user`, `require_roles`, `require_sandbox_operator` (`TenantOwner`, `Engineer`), and `require_sandbox_viewer` (`TenantOwner`, `Engineer`, `Viewer`) are implemented and tested.
  - `get_tenant_repository` is unified in `backend/app/repositories/providers.py` and re-exported in `dependencies.py`.
  - **Reusable:** All new `/api/v1/tenants` and `/api/v1/projects` endpoints can reuse `get_current_user`, `authenticate_jwt`, and `require_roles` directly.

---

## 3. Repository, Service & API Layers

- **Missing Services & Routers:**
  - `backend/app/api/v1/` has **no** `auth.py`, `tenants.py`, or `projects.py` routers.
  - `backend/app/domains/auth/` only has `dependencies.py` (no `models.py` or `service.py`).
  - `backend/app/domains/tenant/` and `backend/app/domains/project/` do not exist yet.
- **Database Migrations:**
  - `0001`–`0005` exist and match ORM metadata (`alembic check` clean).
  - Migration `0006` will be needed to add the `projects` table (`id`, `tenant_id` FK -> `tenants.id`, `name`, `slug`, `description`, `is_active`, `deleted_at`, `created_at`, `updated_at`, unique `(tenant_id, slug)` for active projects).

---

## 4. Existing Frontend Expectations (`src/`)

- **`src/services/api/authService.ts`:**
  - Expects `POST /api/v1/auth/register` (`{ email, password, full_name, tenant_name }`)
  - Expects `POST /api/v1/auth/login` (`{ username, password }`) → `{ access_token, token_type, expires_in, user: { id, email, full_name, active_tenant_id, role } }`
  - Expects `POST /api/v1/auth/refresh`
  - Expects `GET /api/v1/tenants`, `GET /api/v1/tenants/{id}`, `POST /api/v1/tenants`
- **`src/services/api/projectService.ts`:**
  - Expects `GET /api/v1/projects` → `{ items: Project[] }`
  - Expects `POST /api/v1/projects` (`{ name, slug, description }`)
- **`src/context/AuthContext.tsx`:**
  - Currently defaults to `isMockMode = import.meta.env.VITE_USE_MOCK_DATA !== 'false'` and `ApiClient` sends `Authorization: Bearer <token>` and `X-Tenant-ID: <activeTenant.id>`.
  - Note: `src/types/domain/` interfaces (`User`, `Tenant`, `Project`) use camelCase (`fullName`, `tenantId`, `createdAt`), whereas `authService.ts` uses snake_case (`full_name`, `active_tenant_id`) — Phase 7 will normalize this cleanly without breaking existing UI components.

---

## 5. Planned P3 Implementation Sequence (Pending Review)

1. **Phase 2 (Auth APIs):** Add `bcrypt` password hashing/verification + refresh token support in `core/security.py`, extend `ITenantRepository` (`get_user_by_email`, `create_user`), implement `AuthService` and `/api/v1/auth/{register,login,me,refresh}`.
2. **Phase 3 (Tenant APIs):** Extend `ITenantRepository` (`list_tenants_for_user`, `update_tenant`), implement `TenantService` and `/api/v1/tenants` (`POST`, `GET`, `GET /{tenant_id}`, `PATCH /{tenant_id}`) with `TenantOwner` / membership enforcement.
3. **Phase 4 & 5 (Project APIs & Migration `0006`):** Add `ProjectModel`, migration `0006_add_projects.py`, `IProjectRepository` (`PostgresProjectRepository` + `InMemoryProjectRepository`), `ProjectService`, and `/api/v1/projects` (`POST`, `GET`, `GET /{project_id}`, `PATCH /{project_id}`, `DELETE /{project_id}` soft-delete).
4. **Phase 6 (Security Testing):** Add comprehensive auth, RBAC, tenant-isolation, SQLi, concurrent registration, and project ownership tests.
5. **Phase 7 (Frontend Integration):** Document API contract and wire `authService.ts`, `projectService.ts`, and `AuthContext.tsx` cleanly.
