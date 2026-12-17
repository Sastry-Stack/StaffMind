
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode, Validation
from src.core.logging import get_logger

log = get_logger(__name__)

_BLOCKED_V4 = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
)
_BLOCKED_V6 = (
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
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
        raise Validation(
            f"{host} is not an allowed host for this integration.",
            details={"allowed": list(allowlist)},
        )

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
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
    validate_egress_url(url, allowlist=allowlist)
    client = httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        limits=httpx.Limits(max_connections=10),
    )
    return client, url
