
from __future__ import annotations

import pytest

from src.core.exceptions import Validation
from src.integrations.http_egress import validate_egress_url


class TestBlockedDestinations:

    def test_cloud_metadata_is_blocked(self):
        with pytest.raises(Validation):
            validate_egress_url("http://169.254.169.254/latest/meta-data/")

    def test_loopback_is_blocked(self):
        for url in ("http://127.0.0.1:8700/health", "http://localhost:8700/"):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_private_networks_are_blocked(self):
        for url in (
            "http://10.0.0.5/", "http://172.16.0.1/", "http://192.168.1.1/",
        ):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_ipv6_loopback_and_local_are_blocked(self):
        for url in ("http://[::1]/", "http://[fe80::1]/", "http://[fc00::1]/"):
            with pytest.raises(Validation):
                validate_egress_url(url)

    def test_carrier_grade_nat_is_blocked(self):
        with pytest.raises(Validation):
            validate_egress_url("http://100.64.0.1/")


class TestUrlShape:
    def test_credentials_in_the_url_are_refused(self):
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
        with pytest.raises(Validation):
            validate_egress_url(
                "https://graph.microsoft.com.attacker.test/",
                allowlist=("graph.microsoft.com",),
            )


def test_the_validator_returns_the_address_it_checked():
    ip = validate_egress_url("https://graph.microsoft.com/", allowlist=())
    assert ip and ip.count(".") >= 3 or ":" in ip
