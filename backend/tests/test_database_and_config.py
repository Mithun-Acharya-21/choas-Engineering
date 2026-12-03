"""Focused verification tests for DEF-001 (Async Pool) and DEF-004 (Production Persistence Enforcement)."""

import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from backend.app.core.config import Settings, settings, validate_persistence_configuration
from backend.app.core.database import DatabaseManager
from backend.app.main import app


@contextmanager
def override_settings(**kwargs):
    """Temporarily overrides attributes on the global settings singleton and restores them afterwards."""
    originals = {k: getattr(settings, k) for k in kwargs}
    for k, v in kwargs.items():
        setattr(settings, k, v)
    try:
        yield
    finally:
        for k, v in originals.items():
            setattr(settings, k, v)


# ==============================================================================
# DEF-001: Async SQLAlchemy Engine, Pool Class, Configuration & Disposal
# ==============================================================================


def test_async_engine_uses_async_adapted_queue_pool_and_applies_config():
    """Verifies PostgreSQL async engine uses AsyncAdaptedQueuePool and applies pool settings."""
    async def _test():
        manager = DatabaseManager()
        mock_conn = AsyncMock()
        mock_conn_ctx = AsyncMock()
        mock_conn_ctx.__aenter__.return_value = mock_conn
        mock_conn_ctx.__aexit__.return_value = None

        with override_settings(
            APP_ENV="production",
            PERSISTENCE_BACKEND="database",
            DATABASE_POOL_SIZE=7,
            DATABASE_MAX_OVERFLOW=13,
            DATABASE_POOL_TIMEOUT=15,
            DATABASE_POOL_RECYCLE=900,
        ):
            with patch("backend.app.core.database._is_host_reachable", return_value=True):
                with patch.object(AsyncEngine, "connect", return_value=mock_conn_ctx):
                    await manager.initialize(
                        custom_url="postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine"
                    )

        assert manager.is_connected is True
        pool = manager.engine.pool
        assert isinstance(pool, AsyncAdaptedQueuePool)
        assert type(pool).__name__ == "AsyncAdaptedQueuePool"
        assert pool.size() == 7
        assert pool._max_overflow == 13
        assert pool._timeout == 15
        assert pool._recycle == 900
        assert pool._pre_ping is True

        # Verify engine disposal cleans up all state
        await manager.dispose()
        assert manager.is_connected is False
        assert manager._engine is None
        assert manager._session_factory is None

    asyncio.run(_test())


def test_failed_connection_disposes_engine_without_leaking():
    """Verifies invalid credentials / connection failure disposes the created engine cleanly."""
    async def _test():
        manager = DatabaseManager()
        failing_ctx = AsyncMock()
        failing_ctx.__aenter__.side_effect = PermissionError("password authentication failed")

        with override_settings(APP_ENV="production", PERSISTENCE_BACKEND="database"):
            with patch("backend.app.core.database._is_host_reachable", return_value=True):
                with patch.object(AsyncEngine, "connect", return_value=failing_ctx):
                    with patch.object(AsyncEngine, "dispose", new_callable=AsyncMock) as dispose_mock:
                        with pytest.raises(RuntimeError, match="Production startup halted: Database connection failed"):
                            await manager.initialize(
                                custom_url="postgresql+asyncpg://postgres:wrongpass@localhost:5432/chaosengine"
                            )

        dispose_mock.assert_awaited_once()
        assert manager.is_connected is False
        assert manager._engine is None
        assert manager._session_factory is None

    asyncio.run(_test())


# ==============================================================================
# DEF-004: Centralized Production Persistence Backend Enforcement
# ==============================================================================


@pytest.mark.parametrize("bad_backend", ["in_memory", "memory", "IN_MEMORY", "MEMORY", "unknown"])
def test_production_rejects_memory_and_invalid_backends(bad_backend):
    """Production must reject in_memory, memory, and unknown backends across all entry points."""
    with pytest.raises(RuntimeError, match="Production startup halted"):
        validate_persistence_configuration("production", bad_backend, "postgresql+asyncpg://u:p@localhost:5432/db")

    # Settings validation on instantiation
    with pytest.raises(RuntimeError, match="Production startup halted"):
        Settings(APP_ENV="production", PERSISTENCE_BACKEND=bad_backend)

    # DatabaseManager.initialize() enforcement
    async def _test_mgr():
        mgr = DatabaseManager()
        with override_settings(APP_ENV="production", PERSISTENCE_BACKEND=bad_backend):
            with pytest.raises(RuntimeError, match="Production startup halted"):
                await mgr.initialize()

    asyncio.run(_test_mgr())

    # FastAPI lifespan startup enforcement
    with override_settings(APP_ENV="production", PERSISTENCE_BACKEND=bad_backend):
        with pytest.raises(RuntimeError, match="Production startup halted"):
            with TestClient(app):
                pass


@pytest.mark.parametrize("bad_url", ["", "   ", None, "sqlite+aiosqlite:///test.db"])
def test_production_rejects_missing_or_sqlite_database_url(bad_url):
    """Production must reject missing, empty, or SQLite database URLs."""
    with pytest.raises(RuntimeError, match="Production startup halted"):
        validate_persistence_configuration("production", "database", bad_url)


def test_production_rejects_unavailable_postgresql():
    """Production startup must fail when PostgreSQL is unreachable."""
    async def _test():
        mgr = DatabaseManager()
        with override_settings(APP_ENV="production", PERSISTENCE_BACKEND="database"):
            with pytest.raises(RuntimeError, match="Production startup halted: Database connection failed"):
                await mgr.initialize(custom_url="postgresql+asyncpg://postgres:postgres@127.0.0.1:59999/chaosengine")

    asyncio.run(_test())


@pytest.mark.parametrize("env", ["development", "testing"])
@pytest.mark.parametrize("backend", ["in_memory", "memory"])
def test_non_production_allows_explicit_memory_backend(env, backend):
    """Development and testing environments may use memory only when explicitly configured."""
    mode = validate_persistence_configuration(env, backend, "")
    assert mode == "in_memory"

    async def _test():
        mgr = DatabaseManager()
        with override_settings(APP_ENV=env, PERSISTENCE_BACKEND=backend):
            await mgr.initialize()
            assert mgr.is_connected is False
            assert mgr._engine is None

    asyncio.run(_test())


def test_no_silent_fallback_from_database_to_memory():
    """When database backend is selected in development and unreachable, backend setting never falls back to memory."""
    async def _test():
        mgr = DatabaseManager()
        with override_settings(APP_ENV="development", PERSISTENCE_BACKEND="database"):
            await mgr.initialize(custom_url="postgresql+asyncpg://postgres:postgres@127.0.0.1:59999/chaosengine")
            assert mgr.is_connected is False
            assert settings.PERSISTENCE_BACKEND == "database"

    asyncio.run(_test())


def test_database_url_credentials_redacted_in_errors():
    """Database credentials must never appear in exception messages on connection failure."""
    from backend.app.core.database import _redact_db_url

    secret_pass = "SuperSecretPass987!"
    url = f"postgresql+asyncpg://dbadmin:{secret_pass}@db.internal:5432/chaosengine"
    redacted = _redact_db_url(url)
    assert secret_pass not in redacted
    assert "dbadmin" not in redacted
    assert "db.internal:5432/chaosengine" in redacted

    async def _test():
        mgr = DatabaseManager()
        failing_ctx = AsyncMock()
        failing_ctx.__aenter__.side_effect = ConnectionRefusedError("refused")
        with override_settings(APP_ENV="production", PERSISTENCE_BACKEND="database"):
            with patch("backend.app.core.database._is_host_reachable", return_value=True):
                with patch.object(AsyncEngine, "connect", return_value=failing_ctx):
                    with pytest.raises(RuntimeError) as exc_info:
                        await mgr.initialize(custom_url=url)
        assert secret_pass not in str(exc_info.value)

    asyncio.run(_test())


def test_database_manager_reinitializes_on_url_or_loop_change_and_idempotent_dispose():
    """Verifies stale URL/event-loop engines are never reused and dispose() is idempotent."""
    mgr = DatabaseManager()

    async def _init_with_url(url: str):
        with override_settings(APP_ENV="development", PERSISTENCE_BACKEND="database"):
            await mgr.initialize(custom_url=url)
            assert mgr.is_connected is True
            assert mgr.database_url == url
            return mgr.engine

    # First event loop with sqlite+aiosqlite
    eng1 = asyncio.run(_init_with_url("sqlite+aiosqlite:///:memory:"))
    # Second event loop with same URL must NOT reuse the closed-loop engine
    eng2 = asyncio.run(_init_with_url("sqlite+aiosqlite:///:memory:"))
    assert eng2 is not eng1

    # Changing URL inside the same loop must replace the engine
    async def _switch_url_and_dispose():
        e_a = await _init_with_url("sqlite+aiosqlite:///:memory:?cache=shared")
        e_b = await _init_with_url("sqlite+aiosqlite:///:memory:")
        assert e_b is not e_a
        await mgr.dispose()
        await mgr.dispose()  # Idempotent second dispose
        assert mgr.is_connected is False
        assert mgr._engine is None
        assert mgr._session_factory is None

    asyncio.run(_switch_url_and_dispose())


def test_in_memory_mode_never_invokes_postgres_session_and_rejects_get_db_session(client: TestClient, owner_token: str):
    """In-memory API requests must not initialize PostgreSQL, and get_db_session() must reject in_memory mode."""
    from backend.app.core.database import db_manager, get_db_session
    from backend.app.repositories import get_sandbox_repository as init_sandbox_provider
    from backend.app.repositories.providers import (
        get_optional_db_session,
        get_sandbox_repository as providers_sandbox_provider,
    )

    # Ensure __init__.py and providers.py export the exact same provider function
    assert init_sandbox_provider is providers_sandbox_provider

    resp = client.get("/api/v1/sandboxes", headers={"Authorization": f"Bearer {owner_token}"})
    assert resp.status_code == 200
    assert db_manager.is_connected is False
    assert db_manager._engine is None

    async def _check_session_deps():
        with override_settings(APP_ENV="testing", PERSISTENCE_BACKEND="in_memory"):
            gen = get_optional_db_session()
            val = await anext(gen)
            assert val is None
            await gen.aclose()

            bad_gen = get_db_session()
            with pytest.raises(RuntimeError, match="in_memory"):
                await anext(bad_gen)
            await bad_gen.aclose()

    asyncio.run(_check_session_deps())


def test_database_mode_providers_fail_closed_when_db_unavailable(owner_token: str):
    """When PERSISTENCE_BACKEND=database and PostgreSQL is unreachable, tenant and resource providers return 503."""
    from backend.app.core.database import db_manager

    with override_settings(
        APP_ENV="development",
        PERSISTENCE_BACKEND="database",
        DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:59999/chaosengine",
    ):
        asyncio.run(db_manager.dispose())
        with TestClient(app) as tc:
            resp = tc.get("/api/v1/sandboxes", headers={"Authorization": f"Bearer {owner_token}"})
            assert resp.status_code == 503
        asyncio.run(db_manager.dispose())


# ==============================================================================
# P1: Production JWT Secret Validation & Timezone-Aware UTC Regression Tests
# ==============================================================================


def test_production_rejects_default_missing_empty_short_and_placeholder_jwt_secrets():
    """Production must reject insecure JWT secrets without exposing the secret value."""
    from backend.app.core.config import _DEV_DEFAULT_JWT_SECRET, validate_jwt_secret

    prod_db = "postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine"

    # Default dev secret
    with pytest.raises(RuntimeError, match="Production startup halted") as exc_def:
        Settings(APP_ENV="production", PERSISTENCE_BACKEND="database", DATABASE_URL=prod_db)
    assert _DEV_DEFAULT_JWT_SECRET not in str(exc_def.value)

    # Missing / empty / whitespace
    for empty_val in (None, "", "   "):
        with pytest.raises(RuntimeError, match="missing or empty"):
            validate_jwt_secret("production", empty_val)

    # Short secret (< 32 chars)
    short_secret = "too-short-secret-123"
    with pytest.raises(RuntimeError, match="at least 32 characters") as exc_short:
        Settings(
            APP_ENV="production",
            PERSISTENCE_BACKEND="database",
            DATABASE_URL=prod_db,
            JWT_SECRET_KEY=short_secret,
        )
    assert short_secret not in str(exc_short.value)

    # Known placeholders
    for placeholder in (
        "changeme",
        "your_jwt_secret_here",
        "replace_with_strong_random_secret_at_least_32_chars",
    ):
        with pytest.raises(RuntimeError, match="Placeholder JWT_SECRET_KEY") as exc_ph:
            Settings(
                APP_ENV="production",
                PERSISTENCE_BACKEND="database",
                DATABASE_URL=prod_db,
                JWT_SECRET_KEY=placeholder,
            )
        assert placeholder not in str(exc_ph.value)


def test_production_accepts_strong_jwt_secret_and_dev_test_remain_functional():
    """Production accepts strong 32+ char secrets; development and testing remain functional."""
    prod_db = "postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine"
    strong_secret = "xK9#mP2$vL7@nQ4&zR8!wT5^yU1*cF6%bN3"

    prod_settings = Settings(
        APP_ENV="production",
        PERSISTENCE_BACKEND="database",
        DATABASE_URL=prod_db,
        JWT_SECRET_KEY=strong_secret,
    )
    assert prod_settings.JWT_SECRET_KEY == strong_secret

    dev_settings = Settings(APP_ENV="development", PERSISTENCE_BACKEND="in_memory")
    assert dev_settings.APP_ENV == "development"

    test_settings = Settings(APP_ENV="testing", PERSISTENCE_BACKEND="in_memory")
    assert test_settings.APP_ENV == "testing"


def test_utc_timezone_aware_timestamps_across_sandbox_reconciler_and_topology(mock_k8s):
    """Newly generated timestamps must be UTC-aware and reconciler must handle aware timestamps."""
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from backend.app.domains.sandbox.models import AuditLogRecord, SandboxCreateRequest, SandboxLifecycleState
    from backend.app.domains.sandbox.reconciler import SandboxReconciler
    from backend.app.domains.sandbox.service import SandboxService
    from backend.app.domains.topology.models import TopologyCreateRequest, TopologyEdge, TopologyNode, TopologyUpdateRequest
    from backend.app.domains.topology.service import TopologyService
    from backend.app.repositories.audit_repository import InMemoryAuditLogRepository
    from backend.app.repositories.sandbox_repository import InMemorySandboxRepository
    from backend.app.repositories.topology_repository import InMemoryTopologyRepository

    tenant_id = uuid4()
    project_id = uuid4()
    user_id = uuid4()

    audit_rec = AuditLogRecord(tenant_id=tenant_id, action="TEST", resource_id=uuid4())
    assert audit_rec.created_at.tzinfo == timezone.utc

    async def _verify():
        sb_repo = InMemorySandboxRepository()
        audit_repo = InMemoryAuditLogRepository()
        sb_svc = SandboxService(k8s_client=mock_k8s, repository=sb_repo, audit_repository=audit_repo)
        sb = await sb_svc.create_sandbox(
            request=SandboxCreateRequest(name="utc-sb", project_id=project_id),
            tenant_id=tenant_id,
            tenant_slug="utc",
            user_id=user_id,
        )
        assert sb.created_at.tzinfo == timezone.utc
        assert sb.updated_at.tzinfo == timezone.utc
        assert sb.expires_at.tzinfo == timezone.utc

        # Reconcile an expired UTC-aware sandbox
        sb.status = SandboxLifecycleState.READY
        sb.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        await sb_repo.update(tenant_id, sb)
        reconciler = SandboxReconciler(k8s_client=mock_k8s, sandbox_repository=sb_repo)
        rep = await reconciler.run_reconciliation()
        assert rep["expired_sandboxes_terminated"] == 1
        updated_sb = await sb_repo.get_by_id(tenant_id, sb.id)
        assert updated_sb is not None and updated_sb.updated_at.tzinfo == timezone.utc

        # Topology creation & version ordering with UTC-aware timestamps
        topo_repo = InMemoryTopologyRepository()
        topo_svc = TopologyService(repository=topo_repo, audit_repository=audit_repo)
        nodes = [
            TopologyNode(id="n1", name="api", type="service", image="chaosengine/api:1.0.0"),
            TopologyNode(id="n2", name="db", type="database", image="postgres:16"),
        ]
        edges = [TopologyEdge(id="e1", source="n1", target="n2")]
        t1 = await topo_svc.create_topology_async(
            TopologyCreateRequest(project_id=project_id, name="utc-topo", nodes=nodes, edges=edges),
            tenant_id=tenant_id,
            user_id=user_id,
        )
        assert t1.created_at.tzinfo == timezone.utc
        t2 = await topo_svc.update_topology_async(
            t1.id,
            TopologyUpdateRequest(name="utc-topo-v2", expected_version=1, nodes=nodes, edges=edges),
            tenant_id=tenant_id,
            user_id=user_id,
        )
        assert t2.updated_at.tzinfo == timezone.utc
        assert t2.updated_at >= t1.created_at

    asyncio.run(_verify())
