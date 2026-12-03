"""Asynchronous HTTPX client for the Toxiproxy 2.9.0 control-plane API."""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional
import httpx
from pydantic import ValidationError

from backend.app.core.config import settings
from backend.app.integrations.toxiproxy.config import ToxiproxyConfig
from backend.app.integrations.toxiproxy.exceptions import (
    ToxiproxyBadRequestError,
    ToxiproxyConflictError,
    ToxiproxyConnectionError,
    ToxiproxyInvalidPayloadError,
    ToxiproxyNotFoundError,
    ToxiproxyResponseError,
    ToxiproxyServerError,
    ToxiproxyTimeoutError,
)
from backend.app.integrations.toxiproxy.models import (
    ProxyCreateRequest,
    ProxyResponse,
    ProxyUpdateRequest,
    ToxicCreateRequest,
    ToxicResponse,
    ToxicUpdateRequest,
    ToxiproxyVersionResponse,
)

logger = logging.getLogger("chaosengine.toxiproxy_client")

_TRANSIENT_STATUS_CODES = {502, 503, 504}


class AsyncToxiproxyClient:
    """Async HTTPX control-plane client for Toxiproxy 2.9.0 with explicit lifecycle and safe retries."""

    def __init__(
        self,
        config: ToxiproxyConfig,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ):
        self.config = config
        headers: Dict[str, str] = {"Accept": "application/json"}
        if config.auth_token:
            headers["Authorization"] = f"Bearer {config.auth_token}"

        timeout = httpx.Timeout(
            timeout=config.read_timeout_seconds,
            connect=config.connect_timeout_seconds,
        )
        limits = httpx.Limits(
            max_connections=config.max_connections,
            max_keepalive_connections=config.max_keepalive_connections,
        )

        client_kwargs: Dict[str, Any] = {
            "base_url": config.base_url,
            "headers": headers,
            "timeout": timeout,
            "limits": limits,
        }
        if transport is not None:
            client_kwargs["transport"] = transport

        self._client = httpx.AsyncClient(**client_kwargs)
        self._closed = False

    async def __aenter__(self) -> "AsyncToxiproxyClient":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    @property
    def is_closed(self) -> bool:
        return self._closed or self._client.is_closed

    async def close(self) -> None:
        """Closes the underlying HTTPX connection pool."""
        if not self._closed:
            await self._client.aclose()
            self._closed = True

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        retryable: bool = False,
    ) -> httpx.Response:
        if self.is_closed:
            raise ToxiproxyConnectionError("AsyncToxiproxyClient is already closed.")

        max_attempts = (self.config.max_retries + 1) if retryable else 1
        last_exc: Optional[Exception] = None

        for attempt in range(1, max_attempts + 1):
            start = time.monotonic()
            try:
                response = await self._client.request(method, path, json=json_body)
                elapsed_ms = round((time.monotonic() - start) * 1000, 2)
                logger.info(
                    "toxiproxy_request method=%s path=%s status=%d duration_ms=%.2f attempt=%d",
                    method,
                    path,
                    response.status_code,
                    elapsed_ms,
                    attempt,
                )

                if retryable and response.status_code in _TRANSIENT_STATUS_CODES and attempt < max_attempts:
                    await asyncio.sleep(0.05 * (2 ** (attempt - 1)))
                    continue

                self._raise_for_status(method, path, response)
                return response

            except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.PoolTimeout, httpx.TimeoutException) as exc:
                last_exc = exc
                logger.warning(
                    "toxiproxy_timeout method=%s path=%s attempt=%d/%d error=%s",
                    method,
                    path,
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                )
                if attempt < max_attempts:
                    await asyncio.sleep(0.05 * (2 ** (attempt - 1)))
                    continue
                raise ToxiproxyTimeoutError(
                    f"Toxiproxy request timed out: {method} {path} ({type(exc).__name__})"
                ) from exc

            except (httpx.ConnectError, httpx.RequestError) as exc:
                last_exc = exc
                logger.warning(
                    "toxiproxy_connection_error method=%s path=%s attempt=%d/%d error=%s",
                    method,
                    path,
                    attempt,
                    max_attempts,
                    type(exc).__name__,
                )
                if attempt < max_attempts:
                    await asyncio.sleep(0.05 * (2 ** (attempt - 1)))
                    continue
                raise ToxiproxyConnectionError(
                    f"Failed to connect to Toxiproxy at {self.config.base_url}: {method} {path}"
                ) from exc

        raise ToxiproxyConnectionError(f"Toxiproxy request failed: {last_exc}")

    @staticmethod
    def _raise_for_status(method: str, path: str, response: httpx.Response) -> None:
        code = response.status_code
        if 200 <= code < 300:
            return

        detail: Optional[str] = None
        try:
            payload = response.json()
            if isinstance(payload, dict):
                detail = str(payload.get("error") or payload)
            else:
                detail = str(payload)
        except Exception:
            detail = response.text[:500] if response.text else None

        msg = f"Toxiproxy API error {code} on {method} {path}: {detail or 'No error detail'}"
        if code == 400:
            raise ToxiproxyBadRequestError(msg, code, method, path, detail)
        if code == 404:
            raise ToxiproxyNotFoundError(msg, code, method, path, detail)
        if code == 409:
            raise ToxiproxyConflictError(msg, code, method, path, detail)
        if code >= 500:
            raise ToxiproxyServerError(msg, code, method, path, detail)
        raise ToxiproxyResponseError(msg, code, method, path, detail)

    @staticmethod
    def _parse_json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except Exception as exc:
            raise ToxiproxyInvalidPayloadError(
                f"Toxiproxy returned invalid JSON (status {response.status_code}): {exc}"
            ) from exc

    # ==========================================================================
    # Health & Proxy Management
    # ==========================================================================

    async def health_check(self) -> ToxiproxyVersionResponse:
        """GET /version — Safe to retry."""
        resp = await self._request("GET", "/version", retryable=True)
        data = self._parse_json(resp)
        try:
            return ToxiproxyVersionResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected /version schema: {exc}") from exc

    async def list_proxies(self) -> Dict[str, ProxyResponse]:
        """GET /proxies — Safe to retry."""
        resp = await self._request("GET", "/proxies", retryable=True)
        data = self._parse_json(resp)
        if not isinstance(data, dict):
            raise ToxiproxyInvalidPayloadError(f"Expected dict from GET /proxies, got {type(data).__name__}")
        try:
            return {name: ProxyResponse.model_validate(proxy) for name, proxy in data.items()}
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected proxy schema in GET /proxies: {exc}") from exc

    async def get_proxy(self, name: str) -> ProxyResponse:
        """GET /proxies/{name} — Safe to retry."""
        resp = await self._request("GET", f"/proxies/{name}", retryable=True)
        data = self._parse_json(resp)
        try:
            return ProxyResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected proxy schema in GET /proxies/{name}: {exc}") from exc

    async def create_proxy(self, request: ProxyCreateRequest) -> ProxyResponse:
        """POST /proxies — Non-idempotent create; never retried blindly."""
        resp = await self._request(
            "POST",
            "/proxies",
            json_body=request.model_dump(),
            retryable=False,
        )
        data = self._parse_json(resp)
        try:
            return ProxyResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected proxy schema in POST /proxies: {exc}") from exc

    async def update_proxy(self, name: str, request: ProxyUpdateRequest) -> ProxyResponse:
        """POST /proxies/{name} — Updates listen, upstream, or enabled state; not retried."""
        resp = await self._request(
            "POST",
            f"/proxies/{name}",
            json_body=request.model_dump(exclude_none=True),
            retryable=False,
        )
        data = self._parse_json(resp)
        try:
            return ProxyResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected proxy schema in POST /proxies/{name}: {exc}") from exc

    async def delete_proxy(self, name: str) -> None:
        """DELETE /proxies/{name} — Idempotent delete; safe to retry on transient network failures."""
        await self._request("DELETE", f"/proxies/{name}", retryable=True)

    # ==========================================================================
    # Toxic Management
    # ==========================================================================

    async def list_toxics(self, proxy_name: str) -> List[ToxicResponse]:
        """GET /proxies/{proxy_name}/toxics — Safe to retry."""
        resp = await self._request("GET", f"/proxies/{proxy_name}/toxics", retryable=True)
        data = self._parse_json(resp)
        if not isinstance(data, list):
            raise ToxiproxyInvalidPayloadError(
                f"Expected list from GET /proxies/{proxy_name}/toxics, got {type(data).__name__}"
            )
        try:
            return [ToxicResponse.model_validate(t) for t in data]
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected toxic schema in list_toxics: {exc}") from exc

    async def get_toxic(self, proxy_name: str, toxic_name: str) -> ToxicResponse:
        """GET /proxies/{proxy_name}/toxics/{toxic_name} — Safe to retry."""
        resp = await self._request("GET", f"/proxies/{proxy_name}/toxics/{toxic_name}", retryable=True)
        data = self._parse_json(resp)
        try:
            return ToxicResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected toxic schema in get_toxic: {exc}") from exc

    async def add_toxic(self, proxy_name: str, request: ToxicCreateRequest) -> ToxicResponse:
        """POST /proxies/{proxy_name}/toxics — Non-idempotent create; never retried blindly."""
        resp = await self._request(
            "POST",
            f"/proxies/{proxy_name}/toxics",
            json_body=request.model_dump(mode="json"),
            retryable=False,
        )
        data = self._parse_json(resp)
        try:
            return ToxicResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected toxic schema in add_toxic: {exc}") from exc

    async def update_toxic(
        self, proxy_name: str, toxic_name: str, request: ToxicUpdateRequest
    ) -> ToxicResponse:
        """PATCH /proxies/{proxy_name}/toxics/{toxic_name} — Not retried."""
        resp = await self._request(
            "PATCH",
            f"/proxies/{proxy_name}/toxics/{toxic_name}",
            json_body=request.model_dump(exclude_none=True),
            retryable=False,
        )
        data = self._parse_json(resp)
        try:
            return ToxicResponse.model_validate(data)
        except ValidationError as exc:
            raise ToxiproxyInvalidPayloadError(f"Unexpected toxic schema in update_toxic: {exc}") from exc

    async def delete_toxic(self, proxy_name: str, toxic_name: str) -> None:
        """DELETE /proxies/{proxy_name}/toxics/{toxic_name} — Idempotent delete; safe to retry."""
        await self._request("DELETE", f"/proxies/{proxy_name}/toxics/{toxic_name}", retryable=True)


def create_toxiproxy_client(
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> AsyncToxiproxyClient:
    """Factory creating an AsyncToxiproxyClient from validated global settings (no global mutable state)."""
    cfg = ToxiproxyConfig.from_settings(settings)
    return AsyncToxiproxyClient(config=cfg, transport=transport)
