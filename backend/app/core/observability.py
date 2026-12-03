"""Structured JSON logging, request correlation context, and runtime reliability metrics."""

import contextvars
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import uuid4
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_request_id_ctx: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "chaosengine_request_id", default=None
)
_tenant_id_ctx: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "chaosengine_tenant_id", default=None
)


def set_request_context(
    request_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> None:
    if request_id is not None:
        _request_id_ctx.set(request_id)
    if tenant_id is not None:
        _tenant_id_ctx.set(tenant_id)


def clear_request_context() -> None:
    _request_id_ctx.set(None)
    _tenant_id_ctx.set(None)


def get_request_id() -> Optional[str]:
    return _request_id_ctx.get()


def get_tenant_id_context() -> Optional[str]:
    return _tenant_id_ctx.get()


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with correlation and tenant-safe context."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        req_id = _request_id_ctx.get()
        if req_id:
            payload["request_id"] = req_id
        tenant_id = _tenant_id_ctx.get()
        if tenant_id:
            payload["tenant_id"] = tenant_id
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns or propagates X-Request-ID and resets correlation context per HTTP request."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        set_request_context(request_id=request_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            clear_request_context()


class ReliabilityMetrics:
    """Thread-safe runtime counters for experiment lifecycle, cleanup, and failure recovery."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: Dict[str, int] = {
            "experiments_started": 0,
            "experiments_completed": 0,
            "experiments_failed": 0,
            "experiments_aborted": 0,
            "experiments_recovered": 0,
            "toxics_injected": 0,
            "toxics_revoked": 0,
            "proxies_cleaned": 0,
            "stale_runs_recovered": 0,
            "cleanup_failures": 0,
        }

    def inc(self, name: str, amount: int = 1) -> int:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + amount
            return self._counters[name]

    def snapshot(self) -> Dict[str, int]:
        with self._lock:
            return dict(self._counters)

    def reset(self) -> None:
        with self._lock:
            for key in self._counters:
                self._counters[key] = 0


reliability_metrics = ReliabilityMetrics()
