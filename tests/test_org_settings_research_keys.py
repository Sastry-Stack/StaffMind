def test_research_keys_are_registered_with_their_defaults():
    from src.services.org_settings_service import _REGISTRY

    assert _REGISTRY["research_enabled"].default is False
    assert _REGISTRY["person_research_enabled"].default is True
    assert _REGISTRY["research_budget_usd_month"].default == 50.0
    assert _REGISTRY["research_budget_usd_month"].max_value == 500.0
    assert _REGISTRY["research_subject_cap_usd_month"].default == 5.0
    assert _REGISTRY["research_subject_cap_usd_month"].max_value == 100.0
