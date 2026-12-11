"""Authorization-code redemption against the local tinyauth OIDC provider.

The Android app opens tinyauth in a Custom Tab and receives a one-time code on
its custom-scheme redirect. The code is redeemed here, server-side, because
tinyauth only accepts a confidential client: the secret must never ship in an
APK, and ``token_endpoint_auth_methods_supported`` on this provider has no
``none`` entry.
"""

from __future__ import annotations

import logging

import httpx

from winnie_core.config import OidcConfig

logger = logging.getLogger(__name__)


class OidcRejected(Exception):
    """tinyauth refused the code, or returned no usable identity."""


class OidcUnavailable(Exception):
    """tinyauth could not be reached at all."""


async def exchange_code(
    http: httpx.AsyncClient,
    config: OidcConfig,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str | None = None,
) -> str:
    """Redeem ``code`` and return tinyauth's ``preferred_username``.

    Raises :class:`OidcRejected` for a refusal (4xx, malformed body, missing
    claim) and :class:`OidcUnavailable` for a transport failure, so the HTTP
    layer can answer 401 and 502 respectively.
    """
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": config.client_id,
        "client_secret": config.client_secret,
    }
    if code_verifier:
        form["code_verifier"] = code_verifier

    try:
        token_response = await http.post(config.token_endpoint, data=form, timeout=10.0)
    except httpx.HTTPError as exc:
        raise OidcUnavailable("tinyauth token endpoint unreachable") from exc
    if token_response.status_code != 200:
        logger.info("oidc token exchange refused: status=%s", token_response.status_code)
        raise OidcRejected("token exchange refused")
    try:
        access_token = (token_response.json() or {}).get("access_token")
    except ValueError as exc:
        raise OidcRejected("token response was not JSON") from exc
    if not access_token:
        raise OidcRejected("token response had no access_token")

    try:
        info_response = await http.get(
            config.userinfo_endpoint,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        raise OidcUnavailable("tinyauth userinfo endpoint unreachable") from exc
    if info_response.status_code != 200:
        raise OidcRejected("userinfo refused")
    try:
        username = (info_response.json() or {}).get("preferred_username")
    except ValueError as exc:
        raise OidcRejected("userinfo was not JSON") from exc
    if not username:
        raise OidcRejected("userinfo had no preferred_username")
    return str(username)
