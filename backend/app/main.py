"""FastAPI application entry point for ChaosEngine AI backend."""

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.v1.auth import router as auth_router
from backend.app.api.v1.experiments import router as experiments_router
from backend.app.api.v1.incidents import router as incidents_router
from backend.app.api.v1.postmortems import router as postmortems_router
from backend.app.api.v1.projects import router as projects_router
from backend.app.api.v1.proxies import router as proxies_router
from backend.app.api.v1.rca import router as rca_router
from backend.app.api.v1.sandboxes import router as sandboxes_router
from backend.app.api.v1.telemetry import router as telemetry_router
from backend.app.api.v1.tenants import router as tenants_router
from backend.app.api.v1.topologies import router as topologies_router
from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.core.observability import RequestContextMiddleware, reliability_metrics
from backend.app.domains.sandbox.service import cancel_pending_background_tasks


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manages database connection pool and resource lifecycle across application startup/shutdown."""
    try:
        await db_manager.initialize()
        yield
    finally:
        await cancel_pending_background_tasks()
        await db_manager.dispose()


app = FastAPI(
    title=settings.PROJECT_NAME,
    openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
    docs_url=f"{settings.API_V1_PREFIX}/docs",
    redoc_url=f"{settings.API_V1_PREFIX}/redoc",
    lifespan=lifespan,
)

# Correlation / Request Context Middleware
app.add_middleware(RequestContextMiddleware)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "ok", "service": "ChaosEngine AI Backend", "version": "1.0.0"}


@app.get("/health/metrics", tags=["Health"])
async def health_metrics():
    return {
        "status": "ok",
        "database_pool": db_manager.get_pool_metrics(),
        "reliability": reliability_metrics.snapshot(),
    }


# Mount API V1 Routers
app.include_router(auth_router, prefix=settings.API_V1_PREFIX)
app.include_router(tenants_router, prefix=settings.API_V1_PREFIX)
app.include_router(projects_router, prefix=settings.API_V1_PREFIX)
app.include_router(experiments_router, prefix=settings.API_V1_PREFIX)
app.include_router(incidents_router, prefix=settings.API_V1_PREFIX)
app.include_router(postmortems_router, prefix=settings.API_V1_PREFIX)
app.include_router(proxies_router, prefix=settings.API_V1_PREFIX)
app.include_router(rca_router, prefix=settings.API_V1_PREFIX)
app.include_router(sandboxes_router, prefix=settings.API_V1_PREFIX)
app.include_router(telemetry_router, prefix=settings.API_V1_PREFIX)
app.include_router(topologies_router, prefix=settings.API_V1_PREFIX)
