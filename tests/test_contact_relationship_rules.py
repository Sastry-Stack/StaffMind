"""Contact relationship health — the pure scoring rules.

This replaced a UI placeholder ("Relationship health pending") that promised a
score NOTHING computed. The guards below are what keep the replacement honest:

* the score is the EXACT clamped sum of its factors (never a bare number),
* every factor carries evidence,
* no interaction history ⇒ honest absence (`score: None`, `unestablished`),
  not a low number presented as a measurement,
* the rubric matches the weights the scorer actually applies (so the UI's
  "how is this scored?" can never drift from the arithmetic),
* sentiment is declared absent, because it is computed nowhere.
"""

from __future__ import annotations

import pytest

from src.services import contact_relationship_rules as rules
from src.services.contact_relationship_rules import compute_relationship_health


def _signals(**over):
    base = {
        "days_since_last_interaction": 5,
        "total_interactions": 6,
        "interactions_90d": 6,
        "conversations_180d": 3,
        "emails_180d": 3,
        "connected_touches_90d": 2,
        "unanswered_attempts_90d": 0,
        "overdue_commitments": 0,
        "open_opportunities": 1,
    }
    base.update(over)
    return base


# ── The core law: the number IS the sum of its explanation ──────────────────

@pytest.mark.parametrize("over", [
    {},
    {"days_since_last_interaction": 45, "interactions_90d": 2},
    {"days_since_last_interaction": 200, "interactions_90d": 0, "conversations_180d": 0},
    {"overdue_commitments": 9, "open_opportunities": 0, "unanswered_attempts_90d": 4},
    {"conversations_180d": 0, "emails_180d": 12, "connected_touches_90d": 0},
])
def test_score_is_exactly_the_sum_of_its_factors(over):
    out = compute_relationship_health(_signals(**over))
    assert out["score"] == sum(f["points"] for f in out["factors"])
    assert out["score"] == max(0, min(100, out["score"]))


def test_every_factor_carries_evidence():
    out = compute_relationship_health(_signals(overdue_commitments=2))
    assert out["factors"], "a scored contact must show its factors"
    for f in out["factors"]:
        assert f["evidence"].strip(), f"{f['label']} has no evidence"
        assert isinstance(f["points"], int)
        assert f["label"]


def test_a_zero_point_factor_still_explains_itself():
    """Absence of a signal must be VISIBLE, not silently omitted — that is how
    a rep learns what would raise the score."""
    out = compute_relationship_health(
        _signals(open_opportunities=0, conversations_180d=0, emails_180d=0,
                 connected_touches_90d=0)
    )
    zero = {f["label"]: f["evidence"] for f in out["factors"] if f["points"] == 0}
    assert "active_business" in zero
    assert "conversation_depth" in zero
    assert "responsiveness" in zero
    assert all(v.strip() for v in zero.values())


# ── Honest absence, not a fabricated verdict ────────────────────────────────

def test_no_interaction_history_is_unestablished_not_at_risk():
    out = compute_relationship_health(_signals(total_interactions=0))
    assert out["score"] is None, "no evidence ⇒ no number"
    assert out["band"] == rules.BAND_UNESTABLISHED
    assert out["factors"] == []
    assert "logged" in out["why"].lower()


def test_unestablished_still_ships_the_rubric():
    """The empty state has to be useful: say what WOULD build a score."""
    out = compute_relationship_health(_signals(total_interactions=0))
    assert out["rubric"] == rules.RUBRIC
    assert out["max_score"] == rules.MAX_SCORE


def test_sentiment_is_declared_absent():
    """The placeholder this replaced promised 'activity + sentiment'. Sentiment
    is computed nowhere in the platform, so the payload must say so rather than
    imply coverage (CLAUDE.md rule 3)."""
    out = compute_relationship_health(_signals())
    assert out["basis"] == "activity_signals_only"
    assert any("sentiment" in g.lower() for g in out["honest_gaps"])


# ── Ordering: the score has to move the right way ───────────────────────────

def test_recency_is_monotonic():
    scores = [
        compute_relationship_health(_signals(days_since_last_interaction=d))["score"]
        for d in (3, 20, 45, 80, 400)
    ]
    assert scores == sorted(scores, reverse=True), scores
    assert scores[0] > scores[-1]


def test_cadence_is_monotonic():
    scores = [
        compute_relationship_health(_signals(interactions_90d=n))["score"]
        for n in (0, 1, 2, 4, 8, 30)
    ]
    assert scores == sorted(scores), scores


def test_live_conversation_beats_email_only():
    email_only = compute_relationship_health(
        _signals(conversations_180d=0, emails_180d=8))["score"]
    met = compute_relationship_health(
        _signals(conversations_180d=3, emails_180d=8))["score"]
    assert met > email_only


def test_unanswered_outreach_scores_no_better_than_silence():
    silent = compute_relationship_health(
        _signals(connected_touches_90d=0, unanswered_attempts_90d=0))["score"]
    ignored = compute_relationship_health(
        _signals(connected_touches_90d=0, unanswered_attempts_90d=5))["score"]
    assert ignored <= silent
    factor = next(f for f in compute_relationship_health(
        _signals(connected_touches_90d=0, unanswered_attempts_90d=5)
    )["factors"] if f["label"] == "responsiveness")
    assert "unanswered" in factor["evidence"]


def test_overdue_commitments_deduct_and_are_capped():
    clean = compute_relationship_health(_signals(overdue_commitments=0))["score"]
    one = compute_relationship_health(_signals(overdue_commitments=1))["score"]
    many = compute_relationship_health(_signals(overdue_commitments=50))["score"]
    assert one == clean - rules.OVERDUE_POINTS_EACH
    assert many == clean - rules.MAX_OVERDUE_PENALTY
    assert many < one < clean


def test_the_penalty_factor_blames_us_not_them():
    out = compute_relationship_health(_signals(overdue_commitments=2))
    f = next(f for f in out["factors"] if f["label"] == "commitment_reliability")
    assert f["points"] < 0
    assert "overdue" in f["evidence"]


# ── Bands & bounds ──────────────────────────────────────────────────────────

def test_a_strong_relationship_lands_healthy():
    out = compute_relationship_health(_signals(
        days_since_last_interaction=2, interactions_90d=12,
        conversations_180d=5, connected_touches_90d=4, open_opportunities=2,
    ))
    assert out["score"] == rules.MAX_SCORE
    assert out["band"] == "healthy"


def test_a_dormant_relationship_lands_at_risk():
    out = compute_relationship_health(_signals(
        days_since_last_interaction=300, interactions_90d=0,
        conversations_180d=0, emails_180d=0, connected_touches_90d=0,
        open_opportunities=0, total_interactions=2,
    ))
    assert out["band"] == "at_risk"
    assert out["score"] < rules.WATCH_BAND


def test_score_never_leaves_zero_to_one_hundred():
    worst = compute_relationship_health(_signals(
        days_since_last_interaction=999, interactions_90d=0, conversations_180d=0,
        emails_180d=0, connected_touches_90d=0, open_opportunities=0,
        overdue_commitments=99, total_interactions=1,
    ))
    assert 0 <= worst["score"] <= 100
    assert worst["score"] == sum(f["points"] for f in worst["factors"]), (
        "a clamp must be recorded as its own factor, or the sum law breaks"
    )


def test_band_thresholds_are_ordered():
    assert 0 < rules.WATCH_BAND < rules.HEALTHY_BAND <= rules.MAX_SCORE
    assert rules.band_for(rules.HEALTHY_BAND) == "healthy"
    assert rules.band_for(rules.HEALTHY_BAND - 1) == "watch"
    assert rules.band_for(rules.WATCH_BAND) == "watch"
    assert rules.band_for(rules.WATCH_BAND - 1) == "at_risk"


# ── The rubric must describe the arithmetic that actually runs ──────────────

def test_rubric_max_points_match_what_the_scorer_can_award():
    """If a weight changes and the rubric doesn't, the UI starts lying about
    the model. Prove each positive rubric row is reachable exactly."""
    awarded = {
        f["label"]: f["points"]
        for f in compute_relationship_health(_signals(
            days_since_last_interaction=1, interactions_90d=99,
            conversations_180d=99, connected_touches_90d=99, open_opportunities=99,
        ))["factors"]
    }
    for row in rules.RUBRIC:
        if row["max_points"] < 0:
            continue  # the penalty row: exercised by the overdue test above
        assert awarded[row["label"]] == row["max_points"], row["label"]


def test_rubric_is_complete_and_described():
    labels = {r["label"] for r in rules.RUBRIC}
    scored = {f["label"] for f in compute_relationship_health(
        _signals(overdue_commitments=1))["factors"]}
    assert scored <= labels, f"factors missing from the rubric: {scored - labels}"
    for row in rules.RUBRIC:
        assert row["description"].strip()


def test_max_score_is_the_sum_of_the_positive_rubric():
    assert rules.MAX_SCORE == sum(
        r["max_points"] for r in rules.RUBRIC if r["max_points"] > 0
    )


def test_signal_keys_are_the_keys_the_scorer_reads():
    """The service gathers exactly SIGNAL_KEYS; drift here means a signal is
    silently ignored (scored as 0) instead of failing loudly."""
    full = _signals()
    assert set(rules.SIGNAL_KEYS) == set(full)
    for key in rules.SIGNAL_KEYS:
        missing = {k: v for k, v in full.items() if k != key}
        compute_relationship_health(missing)  # must not raise


# ── The headline: verdict + next action ─────────────────────────────────────
# A complete factor list is not a READABLE one. The headline exists so a user
# knows the answer and the next step without adding up six rows — and it is a
# restatement of those rows, so it must never say anything they don't support.

def test_every_answer_carries_a_verdict_and_a_next_action():
    for over in ({}, {"total_interactions": 0}, {"days_since_last_interaction": 400},
                 {"overdue_commitments": 3}, {"interactions_90d": 0}):
        out = compute_relationship_health(_signals(**over))
        assert out["verdict"].strip(), over
        assert out["next_action"].strip(), over
        assert out["verdict"].endswith(('.', '!')), out["verdict"]


def test_the_verdict_names_the_biggest_gap():
    """Dormant beats every other gap, so it must lead the sentence."""
    out = compute_relationship_health(_signals(
        days_since_last_interaction=250, interactions_90d=0, conversations_180d=0,
    ))
    assert "no contact in 250 days" in out["verdict"]
    assert "250 days" in out["next_action"]


def test_a_thin_cadence_leads_when_recency_is_fine():
    out = compute_relationship_health(_signals(
        days_since_last_interaction=3, interactions_90d=1,
    ))
    assert "1 touch in 90 days" in out["verdict"]
    assert "recurring touchpoint" in out["next_action"]


def test_email_only_is_named_and_actioned():
    out = compute_relationship_health(_signals(
        conversations_180d=0, emails_180d=9, connected_touches_90d=0,
    ))
    assert "email-only" in out["verdict"].lower()
    assert "call" in out["next_action"].lower()


def test_unanswered_outreach_recommends_changing_the_approach():
    out = compute_relationship_health(_signals(
        connected_touches_90d=0, unanswered_attempts_90d=3,
    ))
    assert "unanswered" in out["verdict"]
    assert "different channel" in out["next_action"] or "second contact" in out["next_action"]


def test_an_overdue_commitment_leads_even_against_a_bigger_gap():
    """A −6 penalty loses a pure point-gap contest to a −16 cadence gap, which
    is how "we owe them something" got buried. It is promoted deliberately: it
    is the only gap that is OURS to fix, and it is concrete."""
    out = compute_relationship_health(_signals(
        overdue_commitments=1,          # gap 6
        interactions_90d=1,             # gap 16 — bigger, but diffuse
        open_opportunities=0,           # gap 10
    ))
    assert out["verdict"].startswith(("Cooling — 1 commitment overdue",
                                      "At risk — 1 commitment overdue")), out["verdict"]
    assert "on us" in out["next_action"]


def test_our_own_overdue_commitment_is_owned_not_blamed():
    out = compute_relationship_health(_signals(
        overdue_commitments=3, days_since_last_interaction=3, interactions_90d=9,
        conversations_180d=4, connected_touches_90d=3, open_opportunities=1,
    ))
    assert "overdue" in out["verdict"]
    assert "on us" in out["next_action"]


def test_a_flawless_relationship_says_so_and_asks_for_nothing():
    out = compute_relationship_health(_signals(
        days_since_last_interaction=1, interactions_90d=20, conversations_180d=6,
        connected_touches_90d=6, open_opportunities=2, overdue_commitments=0,
    ))
    assert out["score"] == rules.MAX_SCORE
    assert "Strong" in out["verdict"]
    assert "Nothing needed" in out["next_action"]


def test_the_unestablished_state_asks_for_the_first_interaction():
    out = compute_relationship_health(_signals(total_interactions=0))
    assert "nothing to measure" in out["verdict"].lower()
    assert "log" in out["next_action"].lower()


def test_the_verdict_never_contradicts_the_factors():
    """The headline is a restatement, so a factor at FULL points can never be
    named as a problem. This is the guard that keeps the card coherent."""
    cases = [
        # (signals override, factor that is perfect, phrase that must NOT appear)
        ({"days_since_last_interaction": 2}, "recency", "days since the last touch"),
        ({"interactions_90d": 20}, "cadence", "in 90 days is thin"),
        ({"conversations_180d": 6}, "conversation_depth", "email-only"),
        ({"connected_touches_90d": 5, "unanswered_attempts_90d": 0},
         "responsiveness", "unanswered"),
        ({"open_opportunities": 3}, "active_business", "no open pipeline"),
    ]
    for over, label, banned in cases:
        out = compute_relationship_health(_signals(**over))
        awarded = next(f for f in out["factors"] if f["label"] == label)
        cap = next(r["max_points"] for r in rules.RUBRIC if r["label"] == label)
        assert awarded["points"] == cap, f"test setup: {label} should be perfect"
        assert banned not in out["verdict"], f"{label}: {out['verdict']}"


def test_only_a_material_gap_becomes_the_headline():
    """A gap at or above MATERIAL_GAP leads; anything smaller is noise and must
    not become the verdict, or every card cries wolf."""
    # recency 22/30 → gap 8: material, so it leads.
    material = compute_relationship_health(_signals(
        days_since_last_interaction=20,
        interactions_90d=20, conversations_180d=6, connected_touches_90d=6,
        open_opportunities=2,
    ))
    assert "20 days since the last touch" in material["verdict"]

    # cadence 14/20 → gap 6, exactly the threshold: still material.
    threshold = compute_relationship_health(_signals(
        days_since_last_interaction=3, interactions_90d=6,
        conversations_180d=6, connected_touches_90d=6, open_opportunities=2,
    ))
    assert "6 touches in 90 days" in threshold["verdict"]

    # Nothing imperfect at all ⇒ no gap to report.
    clean = compute_relationship_health(_signals(
        days_since_last_interaction=2, interactions_90d=20, conversations_180d=6,
        connected_touches_90d=6, open_opportunities=2,
    ))
    assert "Strong" in clean["verdict"]


def test_counts_are_pluralised_like_english():
    """"6 touchs" shipped once; the sibilant rule keeps it from coming back."""
    many = compute_relationship_health(_signals(
        days_since_last_interaction=3, interactions_90d=6, conversations_180d=6,
        connected_touches_90d=6, open_opportunities=2,
    ))["verdict"]
    one = compute_relationship_health(_signals(
        days_since_last_interaction=3, interactions_90d=1, conversations_180d=6,
        connected_touches_90d=6, open_opportunities=2,
    ))["verdict"]
    assert "touches" in many and "touchs" not in many
    assert "1 touch " in one and "touches" not in one


def test_the_verdict_summarises_at_most_two_reasons():
    """One readable sentence, not a second copy of the factor list."""
    out = compute_relationship_health(_signals(
        days_since_last_interaction=400, interactions_90d=0, conversations_180d=0,
        emails_180d=0, connected_touches_90d=0, unanswered_attempts_90d=0,
        open_opportunities=0, overdue_commitments=2,
    ))
    assert out["verdict"].count(" and ") <= 1, out["verdict"]
    assert len(out["verdict"]) < 140, out["verdict"]


def test_the_headline_is_deterministic():
    a = compute_relationship_health(_signals(days_since_last_interaction=75))
    b = compute_relationship_health(_signals(days_since_last_interaction=75))
    assert (a["verdict"], a["next_action"]) == (b["verdict"], b["next_action"])


def test_no_llm_or_db_in_the_rules_module():
    src = (
        __import__("pathlib").Path(rules.__file__).read_text(encoding="utf-8")
    )
    for banned in ("import sqlalchemy", "from sqlalchemy", "AsyncSession",
                   "anthropic", "llm", "select("):
        assert banned not in src, f"pure rules module must not reference {banned}"
