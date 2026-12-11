"""Configuration objects owned by the framework package."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class JobsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend: Literal["inline", "arq"] = "inline"
    redis_url: str = ""


class OidcConfig(BaseModel):
    """Authorization-code client for the local tinyauth provider.

    tinyauth only accepts a confidential client, so the secret stays on the
    server and the app sends its one-time code here for the exchange.
    """

    model_config = ConfigDict(extra="forbid")

    issuer: str
    token_endpoint: str
    userinfo_endpoint: str
    client_id: str
    client_secret: str
    # One entry per client app; the request names the one it used so the token
    # exchange sends the matching redirect_uri.
    redirect_uris: list[str]


class AuthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    allow_registration: bool = False
    session_ttl_days: int = Field(default=30, ge=1, le=365)
    login_max_attempts: int = Field(default=5, ge=1, le=100)
    login_window_seconds: int = Field(default=300, ge=10, le=86400)
    login_lockout_seconds: int = Field(default=900, ge=10, le=604800)
    # Per-client-address budget for the credential endpoints (login, register
    # and the OIDC exchange). ``burst`` is the bucket size; ``requests`` refill
    # over ``window_seconds``. Ten immediate attempts and 20 a minute is enough
    # for people and expensive for a script.
    ip_rate_limit_burst: int = Field(default=10, ge=1, le=1000)
    ip_rate_limit_requests: int = Field(default=20, ge=1, le=100000)
    ip_rate_limit_window_seconds: int = Field(default=60, ge=1, le=86400)
    # A wrong password freezes that address for 1, 4, 9, 16, 25 ... seconds
    # (the square of consecutive failures), capped here. The per-username
    # lockout above still applies, so varying the username does not help.
    ip_failure_backoff_max_seconds: int = Field(default=900, ge=1, le=86400)
    # Consecutive failures are forgotten after this much quiet.
    ip_failure_reset_seconds: int = Field(default=3600, ge=60, le=604800)
    # 边缘认证：Caddy 的 forward_auth 会把 tinyauth 的 Remote-User 传给回环
    # 上游。开启后不带 bearer token 也能识别用户；local_login=false 关闭自带
    # 登录（迁移完成、门禁稳定后）。
    trust_proxy: bool = False
    local_login: bool = True
    # Edge identity -> local account alias, for when the gate's account name
    # differs from this deployment's ({"catroll": "admin"} lets the tinyauth
    # administrator act as the app's admin). Unmapped names resolve as-is;
    # an alias must still name an existing active account.
    proxy_user_map: dict[str, str] = Field(default_factory=dict)
    # When set, POST /auth/oidc/exchange redeems a tinyauth authorization code
    # and issues a normal Winnie session, so the Android app signs in with the
    # same account as the console.
    oidc: OidcConfig | None = None
