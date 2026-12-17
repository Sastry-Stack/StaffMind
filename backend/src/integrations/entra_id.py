
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
from jose import JWTError, jwt

from src.core.exceptions import DegradedMode, Unauthorized
from src.core.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class EntraUserClaims:

    entra_object_id: str
    email: str
    first_name: str
    last_name: str
    region_code: str | None = None
    is_restricted_partner: bool = False
    user_type: str = "Member"
    directory_id: str = ""


@dataclass(frozen=True)
class OrgEntraConfig:

    tenant_id: str
    client_id: str
    client_secret: str
    redirect_uri: str


_JWKS_TTL_SECONDS = 3600
_jwks_cache: dict[str, tuple[float, dict]] = {}


async def _jwks_for(tenant_id: str) -> dict:
    cached = _jwks_cache.get(tenant_id)
    if cached and (time.monotonic() - cached[0]) < _JWKS_TTL_SECONDS:
        return cached[1]
    url = f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
    except httpx.HTTPError as e:
        raise DegradedMode(
            "SSO is unavailable; please try again in a few minutes.",
            details={"integration": "entra_id"},
        ) from e
    if resp.status_code != 200:
        raise DegradedMode(
            "SSO is unavailable; please try again in a few minutes.",
            details={"integration": "entra_id"},
        )
    keys = resp.json()
    _jwks_cache[tenant_id] = (time.monotonic(), keys)
    return keys


async def _verify_id_token(
    id_token: str, *, cfg: OrgEntraConfig, nonce: str
) -> dict:
    issuer = f"https://login.microsoftonline.com/{cfg.tenant_id}/v2.0"
    try:
        claims = jwt.decode(
            id_token,
            await _jwks_for(cfg.tenant_id),
            algorithms=["RS256"],
            audience=cfg.client_id,
            issuer=issuer,
            options={"verify_at_hash": False},
        )
    except JWTError as e:
        log.warning("entra.id_token_rejected", tenant_id=cfg.tenant_id, error=str(e))
        raise Unauthorized("SSO sign-in could not be verified.") from e

    if nonce and claims.get("nonce") != nonce:
        log.warning("entra.nonce_mismatch", tenant_id=cfg.tenant_id)
        raise Unauthorized("SSO sign-in could not be verified.")

    if not claims.get("tid"):
        log.warning("entra.id_token_no_tid", tenant_id=cfg.tenant_id)
        raise Unauthorized("SSO sign-in could not be verified.")
    return claims


def build_authorize_url(
    state: str, *, cfg: OrgEntraConfig, nonce: str, login_hint: str = ""
) -> str:
    base = f"https://login.microsoftonline.com/{cfg.tenant_id}/oauth2/v2.0/authorize"
    params = {
        "client_id": cfg.client_id,
        "response_type": "code",
        "redirect_uri": cfg.redirect_uri,
        "response_mode": "query",
        "scope": "openid profile email User.Read",
        "state": state,
        "nonce": nonce,
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{base}?{urlencode(params)}"


async def exchange_code(
    code: str, *, cfg: OrgEntraConfig, nonce: str
) -> EntraUserClaims:
    token_url = f"https://login.microsoftonline.com/{cfg.tenant_id}/oauth2/v2.0/token"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                token_url,
                data={
                    "client_id": cfg.client_id,
                    "client_secret": cfg.client_secret,
                    "code": code,
                    "redirect_uri": cfg.redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
    except httpx.HTTPError as e:
        log.warning("entra.exchange_failed", error=str(e))
        raise DegradedMode(
            "SSO is unavailable; please try again in a few minutes.",
            details={"integration": "entra_id"},
        ) from e

    if resp.status_code != 200:
        detail, code = "", ""
        try:
            body = resp.json()
            code = str(body.get("error", ""))
            detail = str(body.get("error_description", ""))[:400]
        except Exception:
            detail = resp.text[:200]
        log.error(
            "entra.exchange_rejected",
            status=resp.status_code, error=code, description=detail,
            tenant_id=cfg.tenant_id, client_id=cfg.client_id,
            redirect_uri=cfg.redirect_uri,
        )
        raise Unauthorized("SSO exchange failed.")

    payload = resp.json()

    id_token = payload.get("id_token")
    if not id_token:
        log.warning("entra.no_id_token", tenant_id=cfg.tenant_id)
        raise Unauthorized("SSO exchange returned no identity token.")
    verified = await _verify_id_token(id_token, cfg=cfg, nonce=nonce)

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            me = await client.get(
                "https://graph.microsoft.com/v1.0/me"
                "?$select=id,mail,userPrincipalName,givenName,surname,userType",
                headers={"Authorization": f"Bearer {payload['access_token']}"},
            )
    except httpx.HTTPError as e:
        raise DegradedMode("SSO user lookup failed.", details={"integration": "entra_id"}) from e

    if me.status_code != 200:
        raise Unauthorized("SSO user lookup failed.")

    p = me.json()
    return EntraUserClaims(
        entra_object_id=str(verified.get("oid") or p.get("id") or ""),
        directory_id=str(verified.get("tid") or ""),
        email=(
            verified.get("preferred_username")
            or verified.get("email")
            or p.get("mail")
            or p.get("userPrincipalName", "")
        ),
        first_name=verified.get("given_name") or p.get("givenName") or "",
        last_name=verified.get("family_name") or p.get("surname") or "",
        region_code=p.get("extension_region"),
        is_restricted_partner=bool(p.get("extension_restricted_partner", False)),
        user_type=p.get("userType") or "Member",
    )


def dev_mock_user_claims() -> EntraUserClaims:
    return EntraUserClaims(
        entra_object_id="dev-mock-pinacca",
        email="dev@pinacca.com",
        first_name="Dev",
        last_name="User",
        region_code="US",
        is_restricted_partner=False,
    )


def new_state() -> str:
    return uuid.uuid4().hex
