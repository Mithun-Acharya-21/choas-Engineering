"""Unit tests for AsyncToxiproxyClient using deterministic httpx.MockTransport."""

import asyncio
from uuid import uuid4

import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.integrations.toxiproxy import (
    AsyncToxiproxyClient,
    ProxyCreateRequest,
    ProxyUpdateRequest,
    StreamDirection,
    ToxicCreateRequest,
    ToxicType,
    ToxicUpdateRequest,
    ToxiproxyBadRequestError,
    ToxiproxyConfig,
    ToxiproxyConfigurationError,
    ToxiproxyConflictError,
    ToxiproxyConnectionError,
    ToxiproxyInvalidPayloadError,
    ToxiproxyNotFoundError,
    ToxiproxyServerError,
    ToxiproxyTimeoutError,
)


def _cfg(**overrides) -> ToxiproxyConfig:
    defaults = {
        "base_url": "http://toxiproxy.local:8474",
        "connect_timeout_seconds": 1.0,
        "read_timeout_seconds": 2.0,
        "max_connections": 10,
        "max_keepalive_connections": 5,
        "max_retries": 2,
    }
    defaults.update(overrides)
    return ToxiproxyConfig(**defaults)


def test_configuration_validation():
    with pytest.raises(ToxiproxyConfigurationError):
        ToxiproxyConfig(base_url="")
    with pytest.raises(ToxiproxyConfigurationError):
        ToxiproxyConfig(base_url="ftp://invalid:8474")
    with pytest.raises(ToxiproxyConfigurationError):
        ToxiproxyConfig.from_settings(Settings(TOXIPROXY_BASE_URL=None))

    cfg = ToxiproxyConfig(base_url="http://toxiproxy:8474/")
    assert cfg.base_url == "http://toxiproxy:8474"


def test_proxy_crud_lifecycle_mock_transport():
    async def _test():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET" and request.url.path == "/version":
                return httpx.Response(200, json={"version": "2.9.0"})
            if request.method == "POST" and request.url.path == "/proxies":
                return httpx.Response(201, json={"name": "p1", "listen": "[::]:20001", "upstream": "target:8081", "enabled": True, "toxics": []})
            if request.method == "GET" and request.url.path == "/proxies":
                return httpx.Response(200, json={"p1": {"name": "p1", "listen": "[::]:20001", "upstream": "target:8081", "enabled": True, "toxics": []}})
            if request.method == "GET" and request.url.path == "/proxies/p1":
                return httpx.Response(200, json={"name": "p1", "listen": "[::]:20001", "upstream": "target:8081", "enabled": True, "toxics": []})
            if request.method == "POST" and request.url.path == "/proxies/p1":
                return httpx.Response(200, json={"name": "p1", "listen": "[::]:20001", "upstream": "target:8081", "enabled": False, "toxics": []})
            if request.method == "DELETE" and request.url.path == "/proxies/p1":
                return httpx.Response(204)
            return httpx.Response(404, json={"error": "not found"})

        async with AsyncToxiproxyClient(_cfg(), transport=httpx.MockTransport(handler)) as client:
            ver = await client.health_check()
            assert ver.version == "2.9.0"

            created = await client.create_proxy(ProxyCreateRequest(name="p1", listen="0.0.0.0:20001", upstream="target:8081"))
            assert created.name == "p1" and created.enabled is True

            listed = await client.list_proxies()
            assert "p1" in listed

            fetched = await client.get_proxy("p1")
            assert fetched.upstream == "target:8081"

            updated = await client.update_proxy("p1", ProxyUpdateRequest(enabled=False))
            assert updated.enabled is False

            await client.delete_proxy("p1")

        assert client.is_closed is True
        with pytest.raises(ToxiproxyConnectionError):
            await client.health_check()

    asyncio.run(_test())


def test_toxic_crud_and_validation_mock_transport():
    async def _test():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST" and request.url.path == "/proxies/p1/toxics":
                return httpx.Response(200, json={"name": "lat-1", "type": "latency", "stream": "downstream", "toxicity": 1.0, "attributes": {"latency": 200, "jitter": 10}})
            if request.method == "GET" and request.url.path == "/proxies/p1/toxics":
                return httpx.Response(200, json=[{"name": "lat-1", "type": "latency", "stream": "downstream", "toxicity": 1.0, "attributes": {"latency": 200, "jitter": 10}}])
            if request.method == "GET" and request.url.path == "/proxies/p1/toxics/lat-1":
                return httpx.Response(200, json={"name": "lat-1", "type": "latency", "stream": "downstream", "toxicity": 1.0, "attributes": {"latency": 200, "jitter": 10}})
            if request.method == "PATCH" and request.url.path == "/proxies/p1/toxics/lat-1":
                return httpx.Response(200, json={"name": "lat-1", "type": "latency", "stream": "downstream", "toxicity": 0.5, "attributes": {"latency": 300}})
            if request.method == "DELETE" and request.url.path == "/proxies/p1/toxics/lat-1":
                return httpx.Response(204)
            return httpx.Response(404)

        with pytest.raises(ValueError):
            ToxicCreateRequest(name="bad", type=ToxicType.LATENCY, attributes={"latency": -5})
        with pytest.raises(ValueError):
            ToxicCreateRequest(name="bad-bw", type=ToxicType.BANDWIDTH, attributes={})

        async with AsyncToxiproxyClient(_cfg(), transport=httpx.MockTransport(handler)) as client:
            t = await client.add_toxic(
                "p1",
                ToxicCreateRequest(
                    name="lat-1",
                    type=ToxicType.LATENCY,
                    stream=StreamDirection.DOWNSTREAM,
                    attributes={"latency": 200, "jitter": 10},
                ),
            )
            assert t.name == "lat-1"
            assert len(await client.list_toxics("p1")) == 1
            assert (await client.get_toxic("p1", "lat-1")).attributes["latency"] == 200
            upd = await client.update_toxic("p1", "lat-1", ToxicUpdateRequest(toxicity=0.5, attributes={"latency": 300}))
            assert upd.toxicity == 0.5
            await client.delete_toxic("p1", "lat-1")

    asyncio.run(_test())


def test_http_error_status_mapping():
    async def _test():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/proxies/bad":
                return httpx.Response(400, json={"error": "invalid listen address"})
            if request.url.path == "/proxies/missing":
                return httpx.Response(404, json={"error": "proxy not found"})
            if request.url.path == "/proxies" and request.method == "POST":
                return httpx.Response(409, json={"error": "proxy already exists"})
            if request.url.path == "/proxies/boom":
                return httpx.Response(500, json={"error": "internal error"})
            return httpx.Response(200, json={})

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ToxiproxyBadRequestError) as e400:
                await client.get_proxy("bad")
            assert e400.value.status_code == 400

            with pytest.raises(ToxiproxyNotFoundError) as e404:
                await client.get_proxy("missing")
            assert e404.value.status_code == 404

            with pytest.raises(ToxiproxyConflictError) as e409:
                await client.create_proxy(ProxyCreateRequest(name="dup", listen="0.0.0.0:20001", upstream="a:80"))
            assert e409.value.status_code == 409

            with pytest.raises(ToxiproxyServerError) as e500:
                await client.get_proxy("boom")
            assert e500.value.status_code == 500

    asyncio.run(_test())


def test_connection_timeout_invalid_json_and_schema_errors():
    async def _test():
        def conn_err_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused", request=request)

        def connect_timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("Connect timeout", request=request)

        def read_timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Read timeout", request=request)

        def bad_json_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"not-json{{{")

        def bad_schema_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"unexpected": "field"})

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(conn_err_handler)) as c:
            with pytest.raises(ToxiproxyConnectionError):
                await c.health_check()

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(connect_timeout_handler)) as c:
            with pytest.raises(ToxiproxyTimeoutError):
                await c.health_check()

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(read_timeout_handler)) as c:
            with pytest.raises(ToxiproxyTimeoutError):
                await c.health_check()

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(bad_json_handler)) as c:
            with pytest.raises(ToxiproxyInvalidPayloadError):
                await c.health_check()

        async with AsyncToxiproxyClient(_cfg(max_retries=0), transport=httpx.MockTransport(bad_schema_handler)) as c:
            with pytest.raises(ToxiproxyInvalidPayloadError):
                await c.health_check()

    asyncio.run(_test())


def test_retry_policy_retries_idempotent_only_not_creates():
    async def _test():
        get_attempts = 0
        post_attempts = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal get_attempts, post_attempts
            if request.method == "GET":
                get_attempts += 1
                if get_attempts < 2:
                    return httpx.Response(503, json={"error": "temporarily unavailable"})
                return httpx.Response(200, json={"version": "2.9.0"})
            if request.method == "POST":
                post_attempts += 1
                return httpx.Response(503, json={"error": "temporarily unavailable"})
            return httpx.Response(404)

        async with AsyncToxiproxyClient(_cfg(max_retries=2), transport=httpx.MockTransport(handler)) as client:
            ver = await client.health_check()
            assert ver.version == "2.9.0"
            assert get_attempts == 2

            with pytest.raises(ToxiproxyServerError):
                await client.create_proxy(ProxyCreateRequest(name="p", listen="0.0.0.0:20001", upstream="a:80"))
            assert post_attempts == 1  # Non-idempotent POST must NEVER be retried blindly

    asyncio.run(_test())
