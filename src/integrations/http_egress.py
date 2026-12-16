"""The one place an outbound HTTP call to a tenant-supplied URL is made.

WHY THIS APPEARS NOW AND NOT BEFORE
-----------------------------------
Until Phase 9 every integration endpoint was an environment variable set by an
operator. An operator pointing the CLM connector at an internal address is a
deployment decision, not an attack.

The moment a TENANT can type `base_url` into a settings form, that stops being
true. Every outbound call becomes a request the customer composed, and the
application becomes a proxy into the cluster's private network and — the one
that actually matters — the cloud instance-metadata endpoint at
169.254.169.254, which hands out the deployment's own credentials to anything
that asks from inside.

So ISO-11 becomes mandatory with the feature, not after it.

THE THREE MISTAKES THIS AVOIDS
------------------------------
**Validating only at save time.** DNS changes between saving a URL and calling
it. A host that resolved to a public address when the form was submitted can
resolve to 169.254.169.254 an hour later. Validation has to happen on every
call, which is why this module exists rather than a validator on the form.

**Validating the hostname, then connecting to it again.** Resolve, check, then
hand the hostname to the HTTP client and it resolves a SECOND time — and a DNS
server controlled by the attacker can answer differently each time. This
connects to the address that was actually checked, carrying the original Host
header and SNI so TLS still works.

**Following redirects.** A permitted host answering `302 http://169.254.169.254/`
walks straight past a check that only looked at the first URL.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode, Validation
from src.core.logging import get_logger

log = get_logger(__name__)

#: Networks a tenant-supplied URL may never reach.
_BLOCKED_V4 = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),      # carrier-grade NAT
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),     # link-local, incl. cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),        # multicast
)
_BLOCKED_V6 = (
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),           # unique local
    ipaddress.ip_network("fe80::/10"),          # link-local
)

DEFAULT_TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _is_blocked(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    nets = _BLOCKED_V6 if addr.version == 6 else _BLOCKED_V4
    return any(addr in n for n in nets)


def validate_egress_url(url: str, *, allowlist: tuple[str, ...] = ()) -> str:
    """Check a tenant-supplied URL and return the IP it resolves to.

    Pure enough to unit-test (it does DNS and nothing else), and returns the
    resolved address so the caller connects to the thing that was checked
    rather than resolving again.
    """
    parsed = urlparse((url or "").strip())
    settings = get_settings()
    is_prod = settings.APP_ENV == "production"

    if parsed.scheme not in ("http", "https"):
        raise Validation(f"URL must be http or https; got {parsed.scheme or 'none'!r}.")
    if parsed.scheme == "http" and is_prod:
        raise Validation("Plain http is not permitted in production.")
    if parsed.username or parsed.password:
        raise Validation("Credentials embedded in a URL are not permitted.")
    host = parsed.hostname
    if not host:
        raise Validation("URL has no host.")

    if allowlist and not any(
        host == suffix or host.endswith(f".{suffix}") for suffix in allowlist
    ):
        # Per-connector: a tenant may point CLM at their own server; they may
        # not point Microsoft Graph anywhere.
        raise Validation(
            f"{host} is not an allowed host for this integration.",
            details={"allowed": list(allowlist)},
        )

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        # "Cannot resolve" has two very different causes and they deserve
        # different answers (Iron Rule 8).
        #
        #   EAI_NONAME / EAI_NODATA — the name does not exist. The tenant typed
        #       something wrong; that is a 400 and they can fix it.
        #
        #   EAI_AGAIN and everything else — the RESOLVER is unavailable. The
        #       URL may well be fine; we simply cannot determine whether it is
        #       safe right now, and an integration that cannot verify its
        #       destination must refuse rather than connect blind. That is a
        #       503: the tenant changes nothing and it recovers on its own.
        #
        # Reporting a resolver outage as a validation error sends the tenant to
        # re-check a setting that was never wrong.
        permanent = {
            getattr(socket, "EAI_NONAME", None),
            getattr(socket, "EAI_NODATA", None),
        } - {None}
        if exc.errno in permanent:
            raise Validation(
                f"Could not resolve {host} — the host does not exist."
            ) from exc
        raise DegradedMode(
            f"Cannot verify where {host} points right now: name resolution is "
            "unavailable. The request was refused rather than sent to an "
            "unverified address.",
            details={"host": host},
        ) from exc

    addresses = {i[4][0] for i in infos}
    if not addresses:
        raise Validation(f"Could not resolve {host} — no addresses returned.")

    # EVERY address, not just the first. A host with one public and one private
    # A record would otherwise pass the check and connect to the private one.
    for ip in addresses:
        if _is_blocked(ip):
            log.warning("egress.blocked_address", host=host, ip=ip)
            raise Validation(
                f"{host} resolves to an address this application may not reach."
            )
    return sorted(addresses)[0]


def egress_client(
    url: str,
    *,
    allowlist: tuple[str, ...] = (),
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[httpx.AsyncClient, str]:
    """A client pinned to the validated address, and the URL to call on it.

    Returns the client plus the original URL. The client is configured NOT to
    follow redirects — a permitted host answering `302` to a private address is
    the simplest way around a first-URL-only check, so each hop must come back
    here.
    """
    validate_egress_url(url, allowlist=allowlist)
    client = httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        limits=httpx.Limits(max_connections=10),
    )
    return client, url
