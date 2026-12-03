"""Database lifecycle, async engine, connection pool, and session dependency."""

import asyncio
import logging
import socket
from typing import AsyncGenerator, Optional
from urllib.parse import urlparse, urlunparse
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool, StaticPool

from backend.app.core.config import settings, validate_persistence_configuration

logger = logging.getLogger("chaosengine.database")


def _redact_db_url(db_url: str) -> str:
    """Removes username/password credentials from a database URL before logging or raising."""
    try:
        parsed = urlparse(db_url)
        if parsed.username is not None or parsed.password is not None:
            host_part = parsed.hostname or ""
            if parsed.port is not None:
                host_part = f"{host_part}:{parsed.port}"
            netloc = f"***@{host_part}" if host_part else "***"
            return urlunparse(parsed._replace(netloc=netloc))
    except Exception:
        pass
    if "@" in db_url:
        return f"***@{db_url.split('@', 1)[-1]}"
    return db_url


def _is_host_reachable(host: str, port: int, timeout: float = 0.3) -> bool:
    """Fast socket probe to check if database port is listening before initiating connection pool."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, TimeoutError, ConnectionRefusedError):
        return False


class DatabaseManager:
    """Manages the lifecycle of the SQLAlchemy 2.0 async engine and session factory."""

    def __init__(self):
        self._engine: Optional[AsyncEngine] = None
        self._session_factory: Optional[async_sessionmaker[AsyncSession]] = None
        self._is_connected: bool = False
        self._database_url: Optional[str] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def is_connected(self) -> bool:
        return self._is_connected

    @property
    def database_url(self) -> Optional[str]:
        return self._database_url

    def get_pool_metrics(self) -> dict:
        """Returns safe connection pool telemetry without exposing credentials."""
        if self._engine is None or not self._is_connected:
            return {
                "connected": False,
                "pool_class": None,
                "size": 0,
                "checked_in": 0,
                "checked_out": 0,
                "overflow": 0,
            }
        pool = self._engine.pool
        return {
            "connected": True,
            "pool_class": type(pool).__name__,
            "size": pool.size() if hasattr(pool, "size") else 0,
            "checked_in": pool.checkedin() if hasattr(pool, "checkedin") else 0,
            "checked_out": pool.checkedout() if hasattr(pool, "checkedout") else 0,
            "overflow": pool.overflow() if hasattr(pool, "overflow") else 0,
        }

    @property
    def engine(self) -> AsyncEngine:
        if self._engine is None:
            raise RuntimeError("Database engine has not been initialized. Call initialize() first.")
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            raise RuntimeError("Database session factory has not been initialized. Call initialize() first.")
        return self._session_factory

    def is_ready_for(self, db_url: str, loop: Optional[asyncio.AbstractEventLoop] = None) -> bool:
        """Returns True only if connected with matching URL and active event loop."""
        if not self._is_connected or self._engine is None or self._session_factory is None:
            return False
        if self._database_url != db_url:
            return False
        if loop is not None and self._loop is not loop:
            return False
        return True

    def _reset_state(self) -> None:
        self._engine = None
        self._session_factory = None
        self._is_connected = False
        self._database_url = None
        self._loop = None

    async def initialize(self, custom_url: Optional[str] = None) -> None:
        """Initializes the async engine with connection pooling and tests connectivity."""
        db_url = custom_url if custom_url is not None else settings.DATABASE_URL
        mode = validate_persistence_configuration(
            app_env=settings.APP_ENV,
            persistence_backend=settings.PERSISTENCE_BACKEND,
            database_url=db_url,
        )

        # If explicitly configured for in-memory mode in non-production, bypass external database engine
        if mode == "in_memory":
            if self._engine is not None:
                await self.dispose()
            logger.info(
                "PERSISTENCE_BACKEND is set to '%s'. Skipping external database initialization.",
                settings.PERSISTENCE_BACKEND,
            )
            return

        current_loop = asyncio.get_running_loop()

        if self._engine is not None:
            if self._database_url == db_url and self._loop is current_loop and self._is_connected:
                return  # Already initialized for this exact URL and event loop
            logger.info(
                "Reinitializing database engine (url_changed=%s, loop_changed=%s).",
                self._database_url != db_url,
                self._loop is not current_loop,
            )
            await self.dispose()

        is_sqlite = db_url.startswith("sqlite")
        safe_url = _redact_db_url(db_url)

        # Fast socket probe for TCP databases to avoid slow connect timeout
        if not is_sqlite:
            parsed = urlparse(db_url)
            host = parsed.hostname or "localhost"
            port = parsed.port or 5432
            if not _is_host_reachable(host, port):
                self._reset_state()
                logger.warning("Database host %s:%s is unreachable (offline/test mode active).", host, port)
                if settings.APP_ENV.strip().lower() == "production":
                    raise RuntimeError(
                        f"Production startup halted: Database connection failed at {host}:{port}."
                    )
                return

        engine_kwargs = {
            "echo": settings.DATABASE_ECHO,
            "future": True,
        }

        if is_sqlite:
            if ":memory:" in db_url or "mode=memory" in db_url:
                engine_kwargs["poolclass"] = StaticPool
                engine_kwargs["connect_args"] = {"check_same_thread": False}
            else:
                engine_kwargs["connect_args"] = {"check_same_thread": False}
        else:
            # Production PostgreSQL with asyncpg async-compatible connection pooling
            engine_kwargs.update({
                "poolclass": AsyncAdaptedQueuePool,
                "pool_size": settings.DATABASE_POOL_SIZE,
                "max_overflow": settings.DATABASE_MAX_OVERFLOW,
                "pool_timeout": settings.DATABASE_POOL_TIMEOUT,
                "pool_recycle": settings.DATABASE_POOL_RECYCLE,
                "pool_pre_ping": True,
                "connect_args": {"timeout": 2},
            })

        engine = create_async_engine(db_url, **engine_kwargs)
        if is_sqlite:
            # Ensure SQLite emits explicit BEGIN so SAVEPOINTs (begin_nested) roll back with the outer transaction.
            @event.listens_for(engine.sync_engine, "connect")
            def _sqlite_do_connect(dbapi_connection, _connection_record):
                dbapi_connection.isolation_level = None

            @event.listens_for(engine.sync_engine, "begin")
            def _sqlite_do_begin(conn):
                conn.exec_driver_sql("BEGIN")

        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        self._engine = engine
        self._session_factory = session_factory
        self._database_url = db_url
        self._loop = current_loop

        # Test connectivity
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            self._is_connected = True
            logger.info("Successfully connected to database: %s", safe_url)
        except Exception as exc:
            logger.error("Failed to connect to database at %s: %s", safe_url, type(exc).__name__)
            try:
                await self._engine.dispose()
            except Exception:
                pass
            self._reset_state()
            if settings.APP_ENV.strip().lower() == "production":
                raise RuntimeError(
                    f"Production startup halted: Database connection failed at {safe_url}."
                ) from exc

    async def dispose(self) -> None:
        """Gracefully and idempotently disposes of the connection pool."""
        engine = self._engine
        orig_loop = self._loop
        if engine is not None:
            logger.info("Disposing database engine connection pool...")
            try:
                current_loop: Optional[asyncio.AbstractEventLoop] = None
                try:
                    current_loop = asyncio.get_running_loop()
                except RuntimeError:
                    current_loop = None

                if orig_loop is not None and (orig_loop.is_closed() or orig_loop is not current_loop):
                    # Try async dispose first (needed for aiosqlite greenlet cleanup); fall back if loop-bound
                    try:
                        await engine.dispose()
                    except RuntimeError:
                        engine.sync_engine.dispose(close=False)
                else:
                    await engine.dispose()
            except Exception as exc:
                logger.warning("Error during database engine disposal: %s", type(exc).__name__)
            finally:
                self._reset_state()
        else:
            self._reset_state()


# Global database manager singleton
db_manager = DatabaseManager()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session per request in database mode."""
    mode = validate_persistence_configuration(
        app_env=settings.APP_ENV,
        persistence_backend=settings.PERSISTENCE_BACKEND,
        database_url=settings.DATABASE_URL,
    )
    if mode == "in_memory":
        raise RuntimeError(
            "get_db_session() cannot be invoked when PERSISTENCE_BACKEND is 'in_memory'."
        )

    current_loop = asyncio.get_running_loop()
    if not db_manager.is_ready_for(settings.DATABASE_URL, current_loop):
        if settings.APP_ENV.strip().lower() == "production":
            raise RuntimeError("Database connection is not available in production.")
        await db_manager.initialize()
        if not db_manager.is_ready_for(settings.DATABASE_URL, current_loop):
            raise RuntimeError("Database connection is unavailable.")

    async with db_manager.session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
