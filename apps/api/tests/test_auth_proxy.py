from __future__ import annotations

import httpx
import pytest

from winnie_api.main import create_app

PASSWORD = "correct horse battery"


def _http_stub() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(500)),
        timeout=httpx.Timeout(5.0),
    )


async def _register(client: httpx.AsyncClient, username: str = "alice") -> dict:
    response = await client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_proxy_identity_requires_loopback(auth_settings) -> None:
    auth_settings.auth.trust_proxy = True
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as loop:
            await _register(loop)
            me = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "alice"}
            )
            assert me.status_code == 200, me.text
            assert me.json()["username"] == "alice"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.1.50", 5555)),
            base_url="http://test",
        ) as remote:
            me = await remote.get(
                "/api/v1/auth/me", headers={"Remote-User": "alice"}
            )
            assert me.status_code == 401
    await http.aclose()


async def test_proxy_identity_needs_the_flag(auth_settings) -> None:
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as loop:
            await _register(loop)
            me = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "alice"}
            )
            assert me.status_code == 401
    await http.aclose()


async def test_unknown_proxy_user_is_rejected(auth_settings) -> None:
    auth_settings.auth.trust_proxy = True
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as loop:
            await _register(loop)
            me = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "nobody"}
            )
            assert me.status_code == 401
    await http.aclose()


async def test_local_login_can_be_disabled(auth_settings) -> None:
    auth_settings.auth.trust_proxy = True
    auth_settings.auth.local_login = False
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as loop:
            await _register(loop)
            login = await loop.post(
                "/api/v1/auth/login",
                json={"username": "alice", "password": PASSWORD},
            )
            assert login.status_code == 403
            me = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "alice"}
            )
            assert me.status_code == 200
    await http.aclose()


async def test_proxy_identity_survives_forwarded_client(auth_settings) -> None:
    """Caddy sends X-Forwarded-For; the trust check must still see loopback.

    uvicorn's proxy-header middleware would rewrite the client to the browser's
    address, which made the loopback check reject Caddy's own request.
    """
    auth_settings.auth.trust_proxy = True
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as proxy:
            await _register(proxy)
            me = await proxy.get(
                "/api/v1/auth/me",
                headers={
                    "Remote-User": "alice",
                    "X-Forwarded-For": "2409:8a4d::1",
                    "X-Forwarded-Proto": "https",
                },
            )
            assert me.status_code == 200, me.text
            assert me.json()["username"] == "alice"

        # A direct network peer keeps its own address even when it sends the
        # same headers: the rewrite only applies to a trusted proxy peer.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.1.50", 5555)),
            base_url="http://test",
        ) as remote:
            me = await remote.get(
                "/api/v1/auth/me",
                headers={"Remote-User": "alice", "X-Forwarded-For": "127.0.0.1"},
            )
            assert me.status_code == 401
    await http.aclose()


async def test_proxy_identity_can_be_aliased(auth_settings) -> None:
    """The gate's account name may differ from the app's; map it explicitly."""
    auth_settings.auth.trust_proxy = True
    auth_settings.auth.proxy_user_map = {"gate-admin": "alice"}
    http = _http_stub()
    app = create_app(settings=auth_settings, http=http)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4444)),
            base_url="http://test",
        ) as loop:
            await _register(loop)
            me = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "gate-admin"}
            )
            assert me.status_code == 200, me.text
            assert me.json()["username"] == "alice"
            # An alias never turns an unmapped name into an account.
            unknown = await loop.get(
                "/api/v1/auth/me", headers={"Remote-User": "nobody"}
            )
            assert unknown.status_code == 401
    await http.aclose()


if __name__ == "__main__":
    pytest.main([__file__])
