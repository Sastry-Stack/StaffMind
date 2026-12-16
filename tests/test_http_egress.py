"""Tenant-supplied URLs cannot reach inside the deployment (ISO-11).

WHY THIS BECAME NECESSARY IN PHASE 9 AND NOT BEFORE
---------------------------------------------------
Until a tenant could type `base_url` into a settings form, every integration
endpoint was an environment variable set by an operator. An operator pointing
the CLM connector at an internal address is a deployment decision.

The moment the customer composes the URL, the application becomes a proxy into
the cluster's private network — and, the one that actually matters, into the
cloud instance-metadata endpoint at 169.254.169.254, which hands the
deployment's own credentials to anything that asks from inside.
"""

from __future__ import annotations

import pytest

from src.core.exceptions import Validation
from src.integrations.http_egress import validate_egress_url


class TestBlockedDestinations:
    """Each of these is a real exfiltration route, not a hypothetical."""

    def test_cloud_metadata_is_blocked(self):
        # The one that turns an SSRF into a full credential compromise.
        with pytest.raises(Validation):
            validate_egress_url("http://169.254.169.254/latest/meta-data/")

    def test_loopback_is_blocked(self):
        # Reaches the app's own unauthenticated health and admin surfaces.
        for url in ("http://127.0.0.1:8700/health", "http://localhost:8700/"):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_private_networks_are_blocked(self):
        # The database, Redis, and every other service on the cluster network.
        for url in (
            "http://10.0.0.5/", "http://172.16.0.1/", "http://192.168.1.1/",
        ):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_ipv6_loopback_and_local_are_blocked(self):
        # Blocking only IPv4 is a common and complete miss: the same host is
        # reachable over v6 on most modern networks.
        for url in ("http://[::1]/", "http://[fe80::1]/", "http://[fc00::1]/"):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_carrier_grade_nat_is_blocked(self):
        with pytest.raises(Validation):
            validate_egress_url("http://100.64.0.1/")


class TestUrlShape:
    def test_credentials_in_the_url_are_refused(self):
        # `https://user:pass@host/` leaks the credential into every log and
        # referrer that touches the request.
        with pytest.raises(Validation):
            validate_egress_url("https://user:secret@example.com/")

    def test_non_http_schemes_are_refused(self):
        for url in ("ftp://example.com/", "file:///etc/passwd", "gopher://x/"):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_a_url_with_no_host_is_refused(self):
        with pytest.raises(Validation):
            validate_egress_url("https:///path-only")


class TestAllowlist:
    """Per connector: a tenant may point CLM at their own server; they may not
    point Microsoft Graph anywhere."""

    def test_an_allowlisted_host_passes(self):
        ip = validate_egress_url(
            "https://graph.microsoft.com/v1.0/me",
            allowlist=("graph.microsoft.com",),
        )
        assert ip

    def test_a_subdomain_of_an_allowlisted_suffix_passes(self):
        ip = validate_egress_url(
            "https://login.microsoftonline.com/common",
            allowlist=("microsoftonline.com",),
        )
        assert ip

    def test_an_off_allowlist_host_is_refused(self):
        with pytest.raises(Validation):
            validate_egress_url(
                "https://evil.example.com/", allowlist=("graph.microsoft.com",)
            )

    def test_a_lookalike_suffix_does_not_pass(self):
        # `evilgraph.microsoft.com.attacker.test` must not match
        # `graph.microsoft.com` — the boundary is a label, not a substring.
        with pytest.raises(Validation):
            validate_egress_url(
                "https://graph.microsoft.com.attacker.test/",
                allowlist=("graph.microsoft.com",),
            )


def test_the_validator_returns_the_address_it_checked():
    """So the caller connects to the thing that was validated.

    Resolving, checking, then handing the HOSTNAME to an HTTP client means a
    second DNS lookup — and an attacker-controlled resolver can answer
    differently the second time. Returning the address is what makes
    check-then-connect a single decision.
    """
    ip = validate_egress_url("https://graph.microsoft.com/", allowlist=())
    assert ip and ip.count(".") >= 3 or ":" in ip
