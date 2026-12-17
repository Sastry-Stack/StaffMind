
from __future__ import annotations

import json

from src.agents.base import AgentBase


def _summarise(**kwargs: object) -> str:
    return AgentBase._summarise_input(AgentBase, kwargs)  # type: ignore[arg-type]


def test_names_the_subject_it_acted_on() -> None:
    out = _summarise(lead_id="c1528c1d-31fc-4512-8d46-f0a270a7ae93")
    assert out == "lead c1528c1d"


def test_prefers_the_most_specific_subject() -> None:
    out = _summarise(
        lead_id="c1528c1d-31fc-4512-8d46-f0a270a7ae93",
        linked_entity_id="c1528c1d-31fc-4512-8d46-f0a270a7ae93",
    )
    assert out.startswith("lead ")


def test_falls_back_to_the_linked_entity_type() -> None:
    assert _summarise(linked_entity_type="revenue_actual") == "revenue actual"


def test_nothing_to_name_is_said_plainly() -> None:
    assert _summarise() == "no input recorded"
    assert _summarise(_private="x") == "no input recorded"


def test_never_emits_json() -> None:
    samples = [
        _summarise(lead_id="c1528c1d-31fc-4512-8d46-f0a270a7ae93"),
        _summarise(opportunity_id="a" * 36, extra={"nested": "payload"}),
        _summarise(linked_entity_type="lead", linked_entity_id="b" * 36),
        _summarise(),
    ]
    for out in samples:
        assert "{" not in out and "}" not in out, out
        assert '"' not in out, out
        assert "_id" not in out, out
        try:
            json.loads(out)
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"still JSON: {out!r}")


def test_stays_short_enough_for_a_table_cell() -> None:
    out = _summarise(opportunity_id="c" * 200, junk="d" * 5000)
    assert len(out) < 40, out


def test_a_sentence_is_left_alone() -> None:
    from src.services.export_rules import run_summary_label

    assert run_summary_label("assessment of Acme renewal") == "assessment of Acme renewal"
    assert run_summary_label("FY2026 revenue review") == "FY2026 revenue review"


_LEGACY = (
    '{"lead_id": "c1528c1d-31fc-4512-8d46-f0a270a7ae93", '
    '"linked_entity_id": "c1528c1d-31fc-4512-8d46-f0a270a7ae93"}'
)


def test_a_legacy_json_payload_becomes_the_record_name() -> None:
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        _LEGACY, entity_type="leads", entity_name="Acme — cloud migration",
    ) == "lead Acme — cloud migration"


def test_without_a_name_it_shows_the_type_and_NOT_an_id() -> None:
    from src.services.export_rules import run_summary_label

    out = run_summary_label(_LEGACY)
    assert out == "lead"
    assert "c1528c1d" not in out


def test_the_generic_writer_phrase_is_upgraded_to_a_name() -> None:
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        "lead c1528c1d", entity_type="leads", entity_name="Acme",
    ) == "lead Acme"


def test_a_service_written_sentence_is_never_overwritten() -> None:
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        "assessment of Acme renewal",
        entity_type="opportunities", entity_name="Acme renewal",
    ) == "assessment of Acme renewal"
    assert run_summary_label(
        "FY2026 revenue review", entity_type="revenue_reviews",
    ) == "FY2026 revenue review"


def test_the_writer_and_the_reader_agree() -> None:
    from src.agents.base import AgentBase
    from src.services.export_rules import _RUN_SUBJECT_KEYS

    assert tuple(AgentBase._SUBJECT_KEYS) == tuple(_RUN_SUBJECT_KEYS)


def test_unreadable_input_is_declared_not_printed() -> None:
    from src.services.export_rules import run_summary_label

    assert "{" not in run_summary_label('{"lead_id": "c1528c1d-31fc-45')
    assert "[" not in run_summary_label('[1, 2, 3]')
    assert run_summary_label(None) == ""
    assert run_summary_label("") == ""


def test_no_legacy_row_can_still_show_braces_or_an_id() -> None:
    from src.services.export_rules import run_summary_label

    for raw in [
        '{"a": 1}',
        '{"linked_entity_type": "revenue_actual"}',
        '{"opportunity_id": "abcdefgh-0000"}',
        '{"junk": "' + "x" * 900 + '"}',
        '{"broken',
        '[]',
    ]:
        out = run_summary_label(raw)
        assert "{" not in out and "}" not in out and '"' not in out, (raw[:40], out)
        assert "abcdefgh" not in out, (raw[:40], out)
