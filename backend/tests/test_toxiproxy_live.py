"""Live integration test against the running M1B-A Toxiproxy 2.9.0 Docker container."""

import asyncio
import socket
from uuid import uuid4

import pytest

from backend.app.integrations.toxiproxy import (
    AsyncToxiproxyClient,
    ProxyCreateRequest,
    ProxyUpdateRequest,
    StreamDirection,
    ToxicCreateRequest,
    ToxicType,
    ToxicUpdateRequest,
    ToxiproxyConfig,
    ToxiproxyNotFoundError,
)


def _toxiproxy_reachable(host: str = "127.0.0.1", port: int = 8474) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _toxiproxy_reachable(), reason="Live Toxiproxy 2.9.0 container not reachable on 127.0.0.1:8474")
def test_live_toxiproxy_proxy_and_toxic_lifecycle():
    """Executes full proxy + toxic CRUD lifecycle against real Toxiproxy 2.9.0 with guaranteed cleanup."""
    async def _test():
        proxy_name = f"m1b-b-live-{uuid4().hex[:8]}"
        toxic_name = f"lat-{uuid4().hex[:6]}"
        cfg = ToxiproxyConfig(base_url="http://127.0.0.1:8474")
        proxy_created = False
        body_failed = False

        async with AsyncToxiproxyClient(cfg) as client:
            try:
                # 1. Connect & verify version
                ver = await client.health_check()
                assert ver.version.startswith("2.9")

                # 2. Create uniquely named test proxy pointing to sample-target:8081
                created = await client.create_proxy(
                    ProxyCreateRequest(
                        name=proxy_name,
                        listen="0.0.0.0:20016",
                        upstream="sample-target:8081",
                        enabled=True,
                    )
                )
                proxy_created = True
                assert created.name == proxy_name
                assert created.upstream == "sample-target:8081"
                assert created.enabled is True

                # 3. Retrieve and verify configuration
                fetched = await client.get_proxy(proxy_name)
                assert fetched.name == proxy_name
                all_proxies = await client.list_proxies()
                assert proxy_name in all_proxies

                # Update proxy (disable then re-enable)
                disabled = await client.update_proxy(proxy_name, ProxyUpdateRequest(enabled=False))
                assert disabled.enabled is False
                enabled = await client.update_proxy(proxy_name, ProxyUpdateRequest(enabled=True))
                assert enabled.enabled is True

                # 4. Add a supported toxic (latency)
                added_toxic = await client.add_toxic(
                    proxy_name,
                    ToxicCreateRequest(
                        name=toxic_name,
                        type=ToxicType.LATENCY,
                        stream=StreamDirection.DOWNSTREAM,
                        toxicity=1.0,
                        attributes={"latency": 150, "jitter": 20},
                    ),
                )
                assert added_toxic.name == toxic_name
                assert added_toxic.type == "latency"

                # 5. Verify toxic through API (list + get + update)
                toxics = await client.list_toxics(proxy_name)
                assert len(toxics) == 1 and toxics[0].name == toxic_name
                got_toxic = await client.get_toxic(proxy_name, toxic_name)
                assert got_toxic.attributes["latency"] == 150

                upd_toxic = await client.update_toxic(
                    proxy_name,
                    toxic_name,
                    ToxicUpdateRequest(toxicity=0.75, attributes={"latency": 220, "jitter": 10}),
                )
                assert upd_toxic.toxicity == 0.75
                assert upd_toxic.attributes["latency"] == 220

                # 6. Remove the toxic
                await client.delete_toxic(proxy_name, toxic_name)
                assert await client.list_toxics(proxy_name) == []

            except Exception:
                body_failed = True
                raise
            finally:
                # 7. Guaranteed cleanup of this test's proxy without masking any original exception
                if proxy_created:
                    try:
                        await client.delete_proxy(proxy_name)
                    except ToxiproxyNotFoundError:
                        pass
                    except Exception:
                        if not body_failed:
                            raise

                    if not body_failed:
                        # 8. Confirm cleanup
                        with pytest.raises(ToxiproxyNotFoundError):
                            await client.get_proxy(proxy_name)
                        remaining = await client.list_proxies()
                        assert proxy_name not in remaining

    asyncio.run(_test())
