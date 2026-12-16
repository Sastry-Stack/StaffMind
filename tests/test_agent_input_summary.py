"""`input_summary` is shown to users, so it must read as words.

It is the "What ran" column on the Agent Ops activity feed and a column in the
activity export. The default was `json.dumps(kwargs)` — the base class's own
docstring called it "a JSON-ish string" and invited subclasses to override it,
and NO subclass ever did. So every agent running through AgentBase wrote a raw
payload into a user-facing column: rows on screen read

    {"lead_id": "c1528c1d-31fc-4512-8d46-f0a270a7ae93",
     "linked_entity_id": "c1528c1d-31fc-4512-8d46-…

— the same UUID twice and nothing a reader could act on.

These tests pin the replacement: a short phrase naming what the run was about,
never JSON, and an honest phrase when there is nothing to name.
"""

from __future__ import annotations

import json

from src.agents.base import AgentBase


def _summarise(**kwargs: object) -> str:
    """Call the default implementation without constructing a real agent —
    it touches no instance state beyond the class-level key list."""
    return AgentBase._summarise_input(AgentBase, kwargs)  # type: ignore[arg-type]


def test_names_the_subject_it_acted_on() -> None:
    out = _summarise(lead_id="c1528c1d-31fc-4512-8d46-f0a270a7ae93")
    assert out == "lead c1528c1d"


def test_prefers_the_most_specific_subject() -> None:
    """A run carrying both its own subject and a generic link should name the
    subject — "lead" says more than "record"."""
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
    """The regression itself. Any brace, quote or key name on screen is the bug
    coming back."""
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
        # And it is not accidentally valid JSON either.
        try:
            json.loads(out)
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"still JSON: {out!r}")


def test_stays_short_enough_for_a_table_cell() -> None:
    out = _summarise(opportunity_id="c" * 200, junk="d" * 5000)
    assert len(out) < 40, out


# ── the read path, for rows already written ────────────────────────────────────
# Fixing the writer cannot rewrite history: 23 rows in the dev database already
# hold a JSON payload in this column, and a customer database will hold more.


def test_a_sentence_is_left_alone() -> None:
    from src.services.export_rules import run_summary_label

    assert run_summary_label("assessment of Acme renewal") == "assessment of Acme renewal"
    assert run_summary_label("FY2026 revenue review") == "FY2026 revenue review"


_LEGACY = (
    '{"lead_id": "c1528c1d-31fc-4512-8d46-f0a270a7ae93", '
    '"linked_entity_id": "c1528c1d-31fc-4512-8d46-f0a270a7ae93"}'
)


def test_a_legacy_json_payload_becomes_the_record_name() -> None:
    """The point of the whole exercise: the reader sees WHICH lead."""
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        _LEGACY, entity_type="leads", entity_name="Acme — cloud migration",
    ) == "lead Acme — cloud migration"


def test_without_a_name_it_shows_the_type_and_NOT_an_id() -> None:
    """An id the reader cannot map to a name is no more useful than the JSON it
    replaced — so it is dropped, not downgraded to a shorter id."""
    from src.services.export_rules import run_summary_label

    out = run_summary_label(_LEGACY)
    assert out == "lead"
    assert "c1528c1d" not in out


def test_the_generic_writer_phrase_is_upgraded_to_a_name() -> None:
    """The writer emits "lead c1528c1d" when it cannot resolve a name cheaply;
    the read path replaces it once it has one."""
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        "lead c1528c1d", entity_type="leads", entity_name="Acme",
    ) == "lead Acme"


def test_a_service_written_sentence_is_never_overwritten() -> None:
    """Deal Coach and the quote drafter already name the record. Replacing their
    sentence with "opportunity X" would lose the verb — what actually ran."""
    from src.services.export_rules import run_summary_label

    assert run_summary_label(
        "assessment of Acme renewal",
        entity_type="opportunities", entity_name="Acme renewal",
    ) == "assessment of Acme renewal"
    assert run_summary_label(
        "FY2026 revenue review", entity_type="revenue_reviews",
    ) == "FY2026 revenue review"


def test_the_writer_and_the_reader_agree() -> None:
    """Two copies of the subject-key list exist — one in the agent base class,
    one on the read path — because neither module should import the other. This
    fails the build if they drift, the same guard the approval labels have."""
    from src.agents.base import AgentBase
    from src.services.export_rules import _RUN_SUBJECT_KEYS

    assert tuple(AgentBase._SUBJECT_KEYS) == tuple(_RUN_SUBJECT_KEYS)


def test_unreadable_input_is_declared_not_printed() -> None:
    from src.services.export_rules import run_summary_label

    # Truncated JSON (the column is capped at 1000 chars, so this happens).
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
        # No bare identifiers either — that was the second version of this bug.
        assert "abcdefgh" not in out, (raw[:40], out)
