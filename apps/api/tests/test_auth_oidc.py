from __future__ import annotations

import urllib.parse

import httpx
import pytest

from winnie_api.main import create_app
from winnie_core.config import OidcConfig

PASSWORD = "correct horse battery"
TOKEN_ENDPOINT = "http://tinyauth.test/api/oidc/token"
USERINFO_ENDPOINT = "http://tinyauth.test/api/oidc/userinfo"


def _oidc() -> OidcConfig:
    return OidcConfig(
        issuer="https://auth.test",
        token_endpoint=TOKEN_ENDPOINT,
        userinfo_endpoint=USERINFO_ENDPOINT,
        client_id="winnie",
        client_secret="s3cret",
        redirect_uris=["dev.winnie.app:/oauth", "dev.winnie.monitor:/oauth"],
    )


class FakeTinyauth:
    """Answer the token and userinfo endpoints the way tinyauth does."""

    def __init__(
        self,
        username: str = "catroll",
        token_status: int = 200,
        info_status: int = 200,
        claim: bool = True,
    ) -> None:
        self.username = username
        self.token_status = token_status
        self.info_status = info_status
        self.claim = claim
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == TOKEN_ENDPOINT:
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx.Response(
                200, json={"access_token": "at-123", "token_type": "Bearer"}
            )
        if str(request.url) == USERINFO_ENDPOINT:
            if self.info_status != 200:
                return httpx.Response(self.info_status, json={"error": "invalid_token"})
            body = {"sub": "subject-1"}
            if self.claim:
                body["preferred_username"] = self.username
            return httpx.Response(200, json=body)
        return httpx.Response(404)


async def _run(auth_settings, fake: FakeTinyauth):
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(fake), timeout=httpx.Timeout(5.0)
    )
    app = create_app(settings=auth_settings, http=http)
    return app, http


async def test_exchange_maps_tinyauth_user_to_the_winnie_account(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    auth_settings.auth.proxy_user_map = {"catroll": "alice"}
    fake = FakeTinyauth()
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            registered = await client.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": PASSWORD},
            )
            assert registered.status_code == 201, registered.text

            response = await client.post(
                "/api/v1/auth/oidc/exchange",
                json={
                    "code": "one-time-code",
                    "redirect_uri": "dev.winnie.app:/oauth",
                },
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["user"]["username"] == "alice"
            me = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {payload['access_token']}"},
            )
            assert me.status_code == 200
            assert me.json()["username"] == "alice"

    # The secret stays server-side: the exchange is the only caller that sees it.
    form = urllib.parse.unquote(fake.requests[0].content.decode())
    assert "code=one-time-code" in form
    assert "redirect_uri=dev.winnie.app:/oauth" in form
    assert "client_id=winnie" in form
    assert "client_secret=s3cret" in form
    assert fake.requests[1].headers["authorization"] == "Bearer at-123"
    await http.aclose()


async def test_unmapped_tinyauth_user_fails_closed(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    fake = FakeTinyauth(username="betty")
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            await client.post(
                "/api/v1/auth/register",
                json={"username": "alice", "password": PASSWORD},
            )
            response = await client.post(
                "/api/v1/auth/oidc/exchange", json={"code": "abc"}
            )
            assert response.status_code == 403, response.text
    await http.aclose()


async def test_rejected_code_is_a_401(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    fake = FakeTinyauth(token_status=400)
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/oidc/exchange", json={"code": "abc"}
            )
            assert response.status_code == 401, response.text
    await http.aclose()


async def test_unregistered_redirect_uri_is_a_401(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    fake = FakeTinyauth()
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/oidc/exchange",
                json={"code": "abc", "redirect_uri": "dev.winnie.app:/evil"},
            )
            assert response.status_code == 401, response.text
            assert fake.requests == []
    await http.aclose()


async def test_userinfo_refusal_is_a_401(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    fake = FakeTinyauth(info_status=401)
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/oidc/exchange", json={"code": "abc"}
            )
            assert response.status_code == 401, response.text
    await http.aclose()


async def test_missing_claim_is_a_401(auth_settings) -> None:
    auth_settings.auth.oidc = _oidc()
    fake = FakeTinyauth(claim=False)
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/oidc/exchange", json={"code": "abc"}
            )
            assert response.status_code == 401, response.text
    await http.aclose()


async def test_unconfigured_provider_is_a_503(auth_settings) -> None:
    # auth_settings has no auth.oidc block.
    fake = FakeTinyauth()
    app, http = await _run(auth_settings, fake)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/auth/oidc/exchange", json={"code": "abc"}
            )
            assert response.status_code == 503, response.text
    await http.aclose()
