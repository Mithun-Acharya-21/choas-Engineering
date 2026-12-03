"""Lightweight HTTP sample target service for ChaosEngine Toxiproxy data-plane verification."""

import logging
import sys
import time
import uuid
from datetime import datetime, timezone
from fastapi import FastAPI, Request

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("chaosengine.sample-target")

app = FastAPI(title="ChaosEngine Sample Target Service", version="1.0.0")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "service": "sample-target",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def handle_api(path: str, request: Request):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    client_host = request.client.host if request.client else "unknown"
    body_bytes = await request.body()

    logger.info(
        "REQUEST_RECEIVED method=%s path=/api/%s request_id=%s client=%s host_header=%s body_len=%d",
        request.method,
        path,
        request_id,
        client_host,
        request.headers.get("host", ""),
        len(body_bytes),
    )

    return {
        "service": "sample-target",
        "request_id": request_id,
        "method": request.method,
        "path": f"/api/{path}",
        "client": client_host,
        "host_header": request.headers.get("host", ""),
        "received_at": datetime.now(timezone.utc).isoformat(),
        "echo_bytes": len(body_bytes),
    }
