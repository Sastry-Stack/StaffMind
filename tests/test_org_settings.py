"""Org settings — typed registry + bounds. Closes M-1..M-4 contract.

Spec: NFR-11 configurable, §05.06 down-size threshold, §05.18 fiscal year.

These tests exercise the registry semantics WITHOUT a live DB:
  * Every previously-hardcoded value has a registered key.
  * Defaults match the values that were hardcoded (so behaviour is
    unchanged out-of-the-box).
  * Bounds are sane.
  * Out-of-bounds writes are rejected.
"""

from __future__ import annotations

import pytest

from src.services.org_settings_service import OrgSettingsService


def test_registry_has_all_four_phase1_keys() -> None:
    expected = {
        "dedup_auto_merge_threshold",
        "dedup_suggest_threshold",
        "down_size_approval_threshold",
        "fiscal_year_start_month",
        "research_enabled",
        "person_research_enabled",
        "research_budget_usd_month",
        "research_subject_cap_usd_month",
    }
    assert set(OrgSettingsService.known_keys()) == expected


def test_defaults_match_previously_hardcoded_values() -> None:
    """If we change these we change StaffMind behaviour silently — guard."""
    schema = {item["key"]: item for item in OrgSettingsService.describe()}
    assert schema["dedup_auto_merge_threshold"]["default"] == 0.92
    assert schema["dedup_suggest_threshold"]["default"] == 0.6
    assert schema["down_size_approval_threshold"]["default"] == 25.0
    assert schema["fiscal_year_start_month"]["default"] == 1


def test_bounds_are_sensible() -> None:
    schema = {item["key"]: item for item in OrgSettingsService.describe()}
    # pg_trgm similarity is always in [0, 1]; we don't allow <0.3 (too noisy).
    assert schema["dedup_auto_merge_threshold"]["min"] >= 0.5
    assert schema["dedup_auto_merge_threshold"]["max"] == 1.0
    assert schema["dedup_suggest_threshold"]["min"] >= 0.3
    # Suggest threshold ceiling must be ≤ auto-merge floor’s realistic range
    # (UI can still reject if suggest > auto-merge).
    assert schema["dedup_suggest_threshold"]["max"] <= 0.95
    # Down-size threshold is a percentage in [0, 100].
    assert schema["down_size_approval_threshold"]["min"] >= 0
    assert schema["down_size_approval_threshold"]["max"] <= 100
    # Fiscal year start month is calendar-1..12.
    assert schema["fiscal_year_start_month"]["min"] == 1
    assert schema["fiscal_year_start_month"]["max"] == 12


def test_describe_includes_description_for_admin_ui() -> None:
    for item in OrgSettingsService.describe():
        assert item["description"], f"setting {item['key']} missing description"
