"""Entra ID SSO — real OIDC flow + dev mock.

Spec: §05.01, §09.09 entra-id-sso.
Iron Rule 8: graceful degraded mode when Entra is unreachable.
"""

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
    """Subset of Entra claims we map into our `users` table."""

    entra_object_id: str
    email: str
    first_name: str
    last_name: str
    # custom-claim extension fields (per §09.09 claim mapping)
    region_code: str | None = None
    is_restricted_partner: bool = False
    # Graph `userType`: "Member" or "Guest". Organization-only access means
    # a B2B guest inside the tenant must not be treated as an employee even
    # though the tenant restriction on the App Registration lets them
    # complete the OIDC handshake at all.
    user_type: str = "Member"
    #: The Entra DIRECTORY (tenant) id this person actually signed in from,
    #: taken from the validated `tid` claim of the ID token. Finding C-8 was
    #: that no such signal existed: identity came from Graph `/me`, which
    #: says who someone is and never which directory they came from. With one
    #: tenant that was survivable; with two it is the whole question.
    directory_id: str = ""


@dataclass(frozen=True)
class OrgEntraConfig:
    """One organization's Entra app registration.

    Passed in rather than read from settings, because every value here is
    per-org now (Phase 8). The incumbent's values still arrive from the
    `ENTRA_*` env vars — they just travel through the connector's platform
    fallback instead of being read here directly.
    """

    tenant_id: str
    client_id: str
    client_secret: str
    redirect_uri: str


# === Real OIDC ===


#: JWKS per directory, with a TTL. Microsoft rotates signing keys, so this
#: cannot be cached forever; fetching on every sign-in would put a network
#: round-trip in the middle of every login. One hour is Microsoft's own
#: guidance and is well inside their rotation window.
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
    """Verify an Entra ID token and return its claims.

    EVERY CHECK HERE IS LOAD-BEARING, so none is optional:

      * **signature** against the directory's published JWKS — without it the
        token is a string the caller could have written themselves;
      * **`aud` == our client id** — a token minted for a DIFFERENT
        application, which the same user may legitimately hold, must not be
        accepted here;
      * **`iss` == this directory's issuer** — pins the token to the tenant
        we sent the person to;
      * **`exp` / `nbf`** — handled by the library, stated here so nobody
        "simplifies" the options dict later;
      * **`nonce`** — ties the token to THIS sign-in attempt, so one captured
        from another flow cannot be replayed.

    A failure is always `Unauthorized` and never names which check failed:
    the person on the other end either has a valid token or is probing.
    """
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

    # `tid` is the directory the person actually authenticated against. It is
    # compared to the org's configured tenant id by the caller; asserting it
    # here too would duplicate the rule in two places.
    if not claims.get("tid"):
        log.warning("entra.id_token_no_tid", tenant_id=cfg.tenant_id)
        raise Unauthorized("SSO sign-in could not be verified.")
    return claims


def build_authorize_url(
    state: str, *, cfg: OrgEntraConfig, nonce: str, login_hint: str = ""
) -> str:
    """The authorize URL for ONE organization's directory.

    The authority is that org's tenant id, so a person is only ever sent to
    their own directory. `/common` and `/organizations` are deliberately not
    used: they would accept a sign-in from ANY directory and leave us to sort
    out afterwards which tenant the person belonged to — exactly the
    arrangement that made C-4 possible.
    """
    base = f"https://login.microsoftonline.com/{cfg.tenant_id}/oauth2/v2.0/authorize"
    params = {
        "client_id": cfg.client_id,
        "response_type": "code",
        "redirect_uri": cfg.redirect_uri,
        "response_mode": "query",
        "scope": "openid profile email User.Read",
        "state": state,
        # Bound to the state in Redis and compared against the ID token's
        # `nonce` claim on return. Without it a token minted for one sign-in
        # attempt can be replayed into another.
        "nonce": nonce,
    }
    if login_hint:
        # We already asked for this address to pick the organization, so
        # making Microsoft ask for it a second time is a worse flow for no
        # gain. `login_hint` pre-fills their account picker and takes the
        # person straight to their password or passkey.
        #
        # IT IS A HINT AND NOTHING MORE. Microsoft still authenticates the
        # person, and a hint for one account cannot sign anybody in as
        # another. It is also not a tenancy control: the authority above is
        # already pinned to this org's directory, so a hint naming an address
        # in some other directory simply fails to match there.
        params["login_hint"] = login_hint
    return f"{base}?{urlencode(params)}"


async def exchange_code(
    code: str, *, cfg: OrgEntraConfig, nonce: str
) -> EntraUserClaims:
    """Exchange the authorization code, and VALIDATE THE ID TOKEN.

    The previous version threw the ID token away and asked Graph `/me` who
    the caller was. That identifies the human but not their directory, so
    there was no authenticated tenant signal anywhere in the flow (C-8).

    Now the ID token is verified properly — signature against the directory's
    JWKS, `aud`, `iss`, `exp`/`nbf`, and the `nonce` — and identity comes from
    its claims. Graph `/me` is demoted to profile enrichment, which is all it
    was ever able to do honestly.
    """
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
        # Iron Rule 8: integration unavailable → Pattern C (hard block)
        log.warning("entra.exchange_failed", error=str(e))
        raise DegradedMode(
            "SSO is unavailable; please try again in a few minutes.",
            details={"integration": "entra_id"},
        ) from e

    if resp.status_code != 200:
        # MICROSOFT ALREADY TOLD US WHY. LOG IT.
        #
        # The token endpoint returns {"error", "error_description"} and the
        # description carries an AADSTS code that names the fault exactly:
        # 7000215 invalid client secret, 50011 redirect URI mismatch, 700016
        # app not found in that directory, 65001 consent not granted.
        #
        # This used to log the status code alone, which says only "Microsoft
        # said no" — and a misconfigured tenant then looks identical to a
        # wrong secret, a bad redirect URI and a missing consent. That is the
        # same mistake the Redis fault made this morning: discarding the one
        # thing that distinguishes the causes.
        #
        # It is logged, never returned. The caller is unauthenticated, and
        # "which part of our Entra configuration is wrong" is not something
        # to hand out.
        detail, code = "", ""
        try:
            body = resp.json()
            code = str(body.get("error", ""))
            detail = str(body.get("error_description", ""))[:400]
        except Exception:  # - a non-JSON body is itself the clue
            detail = resp.text[:200]
        log.error(
            "entra.exchange_rejected",
            status=resp.status_code, error=code, description=detail,
            tenant_id=cfg.tenant_id, client_id=cfg.client_id,
            redirect_uri=cfg.redirect_uri,
        )
        raise Unauthorized("SSO exchange failed.")

    payload = resp.json()

    # --- THE PART THAT MAKES THIS A TENANT SIGNAL (C-8) -------------------
    id_token = payload.get("id_token")
    if not id_token:
        # Without an ID token there is no verifiable directory, and the whole
        # point of this exchange is the directory. Refuse rather than fall
        # back to Graph, which is what used to happen implicitly.
        log.warning("entra.no_id_token", tenant_id=cfg.tenant_id)
        raise Unauthorized("SSO exchange returned no identity token.")
    verified = await _verify_id_token(id_token, cfg=cfg, nonce=nonce)

    # Get user profile via Graph
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            me = await client.get(
                # $select is an allowlist — userType isn't in Graph's default
                # property set, so it must be named explicitly alongside
                # every other field this call already relies on.
                "https://graph.microsoft.com/v1.0/me"
                "?$select=id,mail,userPrincipalName,givenName,surname,userType",
                headers={"Authorization": f"Bearer {payload['access_token']}"},
            )
    except httpx.HTTPError as e:
        raise DegradedMode("SSO user lookup failed.", details={"integration": "entra_id"}) from e

    if me.status_code != 200:
        raise Unauthorized("SSO user lookup failed.")

    p = me.json()
    # IDENTITY COMES FROM THE VERIFIED TOKEN; GRAPH ONLY DECORATES IT.
    #
    # `oid` and `tid` are signed by the directory. The Graph response is an
    # ordinary API reply over a bearer token and is fine for a display name,
    # but it must never be the thing that decides WHO signed in or FROM
    # WHERE — that was C-8. Where a field exists in both, the token wins and
    # Graph fills the blank.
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
        # Custom claims map below — in practice via Entra app token claims
        region_code=p.get("extension_region"),
        is_restricted_partner=bool(p.get("extension_restricted_partner", False)),
        # Graph-only: the ID token carries no userType, and the guest check
        # needs it. An absent value is treated as Member, which is what the
        # previous code did and what Entra means by omitting it.
        user_type=p.get("userType") or "Member",
    )


# === Dev mock (ENTRA_DEV_MOCK=true) ===


def dev_mock_user_claims() -> EntraUserClaims:
    """Synthetic user for Phase 0 local development without Entra credentials.

    Stable id (not random per call): a real Entra object id never changes
    between logins for the same person, and jit_provision_or_get relies on
    that — a fresh random id on every dev-mock login would make every
    *second* "Sign in with Microsoft" click in dev collide on the
    (org_id, email) unique constraint / the identity-link-conflict guard
    instead of quietly returning the same dev user, as a real IdP would.
    """
    return EntraUserClaims(
        entra_object_id="dev-mock-pinacca",
        email="dev@pinacca.com",
        first_name="Dev",
        last_name="User",
        region_code="US",
        is_restricted_partner=False,
    )


def new_state() -> str:
    """OIDC state parameter — CSRF protection."""
    return uuid.uuid4().hex
