"""Contact Relationship Health — pure scoring rules.

No DB, no LLM, no service imports (same law as coach_rules /
customer_intelligence_rules / opportunity_intelligence_rules). This module
turns already-gathered interaction signals for ONE contact into an explained
relationship-strength score.

Why this exists: the contact detail page carried a "Relationship health
pending" placeholder promising a score that NOTHING computed — no field, no
service, no job. Either build it honestly or delete the promise. This is the
honest build.

Three laws, inherited from the account-level score:

1. **The score is the EXACT clamped sum of its factors.** Never a bare number.
   Every factor carries the evidence row(s) that produced it, so a rep can
   argue with it.
2. **Deterministic, not AI.** These are arithmetic rules over activity rows —
   the UI labels the source `heuristic` (CLAUDE.md rule 3's vocabulary), never
   `agent`. There is no model call here and no confidence.
3. **Activity signals only — sentiment is NOT computed.** The old placeholder
   promised "activity + sentiment"; sentiment exists nowhere in the platform
   (TagType.SENTIMENT is an unpopulated transcript-tag kind, not a signal), so
   claiming it would be fake AI. `HONEST_GAPS` states the absence out loud.

It also differs from `compute_customer_health` in ONE deliberate way: an
account starts at a 100 baseline and loses points, because a signed customer
IS healthy until signals say otherwise. A contact has earned nothing by
existing, so relationship strength is BUILT UP from interaction evidence. A
contact with no interaction history is not "at risk" — it is UNESTABLISHED,
and that is returned as an honest absence (score `None`) rather than a low
number dressed up as a measurement.
"""

from __future__ import annotations

from typing import Any

# ── Thresholds & weights (v1 constants, ONE place — future Policy Desk) ─────
RECENT_DAYS = 14
WARM_DAYS = 30
COOLING_DAYS = 60
DORMANT_DAYS = 90

CADENCE_WINDOW_DAYS = 90
DEPTH_WINDOW_DAYS = 180

STRONG_CADENCE = 8
STEADY_CADENCE = 4
LIGHT_CADENCE = 2

MULTI_CONVERSATION = 3

MAX_BASELINE = 10
MAX_RECENCY = 30
MAX_CADENCE = 20
MAX_DEPTH = 15
MAX_RESPONSIVENESS = 10
MAX_ACTIVE_BUSINESS = 10
MAX_OVERDUE_PENALTY = 18
OVERDUE_POINTS_EACH = 6

HEALTHY_BAND = 65
WATCH_BAND = 35

BAND_UNESTABLISHED = "unestablished"

#: The scoring MODEL, surfaced to the UI so a user can see how the number is
#: built (mirrors the Deal Workspace health rubric) — and so the unestablished
#: state can say what WOULD build a score. Kept in sync by
#: `test_contact_relationship_rules.py`, never re-typed in the frontend.
RUBRIC: list[dict[str, Any]] = [
    {"label": "baseline", "max_points": MAX_BASELINE,
     "description": "Every contact record starts here — a record is not a relationship."},
    {"label": "recency", "max_points": MAX_RECENCY,
     "description": f"How recently you last interacted (full points within {RECENT_DAYS} days)."},
    {"label": "cadence", "max_points": MAX_CADENCE,
     "description": f"Interaction count in the last {CADENCE_WINDOW_DAYS} days "
                    f"(full points at {STRONG_CADENCE}+)."},
    {"label": "conversation_depth", "max_points": MAX_DEPTH,
     "description": f"Meetings and calls in the last {DEPTH_WINDOW_DAYS} days — "
                    f"live conversation outweighs email (full points at {MULTI_CONVERSATION}+)."},
    {"label": "responsiveness", "max_points": MAX_RESPONSIVENESS,
     "description": "Whether they actually answered or attended, from recorded call "
                    "outcomes and meetings."},
    {"label": "active_business", "max_points": MAX_ACTIVE_BUSINESS,
     "description": "Primary contact on at least one open opportunity."},
    {"label": "commitment_reliability", "max_points": -MAX_OVERDUE_PENALTY,
     "description": f"Deducts {OVERDUE_POINTS_EACH} per overdue commitment made to this "
                    f"contact (capped at {MAX_OVERDUE_PENALTY}) — the one factor that is "
                    "about your reliability, not theirs."},
]

MAX_SCORE = (MAX_BASELINE + MAX_RECENCY + MAX_CADENCE + MAX_DEPTH
             + MAX_RESPONSIVENESS + MAX_ACTIVE_BUSINESS)

#: Stated in the payload and rendered in the UI. Absence is displayed as
#: absence — never quietly implied to be covered.
HONEST_GAPS: list[str] = [
    "Sentiment is not computed anywhere in the platform, so this score is "
    "activity-based only — it measures contact strength, not how the contact feels.",
    "Email replies are not distinguished from sends (the activity log has no "
    "direction), so responsiveness reads from call outcomes and meetings only.",
]

#: Signal keys this scorer consumes. The service gathers exactly these.
SIGNAL_KEYS = (
    "days_since_last_interaction",
    "total_interactions",
    "interactions_90d",
    "conversations_180d",
    "emails_180d",
    "connected_touches_90d",
    "unanswered_attempts_90d",
    "overdue_commitments",
    "open_opportunities",
)


def band_for(score: int) -> str:
    if score >= HEALTHY_BAND:
        return "healthy"
    if score >= WATCH_BAND:
        return "watch"
    return "at_risk"


def _plural(n: int, word: str) -> str:
    """"6 touches", not "6 touchs" — sibilant endings take -es."""
    if n == 1:
        return f"{n} {word}"
    suffix = "es" if word.endswith(("ch", "sh", "s", "x", "z")) else "s"
    return f"{n} {word}{suffix}"


def _recency_factor(days: int | None) -> dict[str, Any]:
    if days is None:
        return {"label": "recency", "points": 0,
                "evidence": "No interaction has ever been logged with this contact."}
    if days <= RECENT_DAYS:
        return {"label": "recency", "points": MAX_RECENCY,
                "evidence": f"Last interaction {_plural(days, 'day')} ago — current."}
    if days <= WARM_DAYS:
        return {"label": "recency", "points": 22,
                "evidence": f"Last interaction {days} days ago — still warm."}
    if days <= COOLING_DAYS:
        return {"label": "recency", "points": 12,
                "evidence": f"Last interaction {days} days ago — cooling."}
    if days <= DORMANT_DAYS:
        return {"label": "recency", "points": 4,
                "evidence": f"Last interaction {days} days ago — nearly dormant."}
    return {"label": "recency", "points": 0,
            "evidence": f"No interaction in {days} days — dormant."}


def _cadence_factor(count: int) -> dict[str, Any]:
    window = f"the last {CADENCE_WINDOW_DAYS} days"
    if count >= STRONG_CADENCE:
        points, note = MAX_CADENCE, "a strong cadence"
    elif count >= STEADY_CADENCE:
        points, note = 14, "a steady cadence"
    elif count >= LIGHT_CADENCE:
        points, note = 8, "a light cadence"
    elif count == 1:
        points, note = 4, "a single touch"
    else:
        return {"label": "cadence", "points": 0,
                "evidence": f"No interactions in {window}."}
    return {"label": "cadence", "points": points,
            "evidence": f"{_plural(count, 'interaction')} in {window} — {note}."}


def _depth_factor(conversations: int, emails: int) -> dict[str, Any]:
    window = f"the last {DEPTH_WINDOW_DAYS} days"
    met = "meeting or call" if conversations == 1 else "meetings or calls"
    if conversations >= MULTI_CONVERSATION:
        return {"label": "conversation_depth", "points": MAX_DEPTH,
                "evidence": f"{conversations} {met} in {window} — "
                            "a real conversation, not just email."}
    if conversations >= 1:
        return {"label": "conversation_depth", "points": 9,
                "evidence": f"{conversations} {met} in {window}."}
    if emails > 0:
        return {"label": "conversation_depth", "points": 0,
                "evidence": f"Email-only — {_plural(emails, 'email')} in {window}, "
                            "no meeting or call."}
    return {"label": "conversation_depth", "points": 0,
            "evidence": f"No meeting, call, or email in {window}."}


def _responsiveness_factor(connected: int, unanswered: int) -> dict[str, Any]:
    window = f"the last {CADENCE_WINDOW_DAYS} days"
    if connected >= 1:
        noun = "call or meeting" if connected == 1 else "calls or meetings"
        return {"label": "responsiveness", "points": MAX_RESPONSIVENESS,
                "evidence": f"{connected} {noun} they answered or attended in {window}."}
    if unanswered > 0:
        return {"label": "responsiveness", "points": 0,
                "evidence": f"{_plural(unanswered, 'outreach attempt')} in {window} went "
                            "unanswered (voicemail / no-show)."}
    return {"label": "responsiveness", "points": 0,
            "evidence": f"No answered call or attended meeting recorded in {window}."}


def _active_business_factor(open_opportunities: int) -> dict[str, Any]:
    if open_opportunities >= 1:
        noun = "open opportunity" if open_opportunities == 1 else "open opportunities"
        return {"label": "active_business", "points": MAX_ACTIVE_BUSINESS,
                "evidence": f"Primary contact on {open_opportunities} {noun}."}
    return {"label": "active_business", "points": 0,
            "evidence": "Not the primary contact on any open opportunity."}


# ── The headline: one sentence of verdict + one next action ─────────────────
# A factor list is complete but not READABLE — a user seeing "49 · Watch" and
# six rows has to add up the reasons themselves, and knowing a relationship is
# cooling is not the same as knowing what to do about it.
#
# Both strings are a RESTATEMENT of the factors already on the card, never a
# second opinion: each is chosen by the biggest GAP between what a factor
# awarded and what the rubric says it could award. That is why the headline can
# never contradict the rows beneath it, and why no new signal, threshold, or
# model call is involved.

#: Tie-break when two gaps are the same size.
GAP_PRIORITY = (
    "commitment_reliability",
    "recency",
    "responsiveness",
    "conversation_depth",
    "cadence",
    "active_business",
)

#: Gaps that LEAD regardless of how big the arithmetic gap is. An overdue
#: commitment we made to the customer is the only entry on the list that is
#: OURS to fix, and it is concrete and time-bound where "cadence is thin" is
#: diffuse. Ranking it purely by point-gap buried it — that is how promises get
#: forgotten, so it is promoted explicitly rather than left to magnitude.
LEAD_GAPS = ("commitment_reliability",)

#: A gap smaller than this is noise — a contact 20 days quiet is not "a problem
#: with recency", so it never becomes the headline.
MATERIAL_GAP = 6

#: How the band opens the verdict sentence (the card shows the chip separately).
BAND_HEADLINE = {
    "healthy": "Solid overall",
    "watch": "Cooling",
    "at_risk": "At risk",
}


def _gap_phrases(label: str, signals: dict[str, Any]) -> tuple[str, str] | None:
    """(short reason for the verdict, imperative next action) for one gap."""
    days = signals.get("days_since_last_interaction")
    in_90d = int(signals.get("interactions_90d") or 0)
    conversations = int(signals.get("conversations_180d") or 0)
    unanswered = int(signals.get("unanswered_attempts_90d") or 0)
    overdue = int(signals.get("overdue_commitments") or 0)

    if label == "recency" and days is not None:
        if days > DORMANT_DAYS:
            return (f"no contact in {days} days",
                    f"Reach out — nobody has spoken to them in {days} days.")
        if days > COOLING_DAYS:
            return (f"{days} days since the last touch",
                    f"Book a touchpoint — it has been {days} days.")
        return (f"{days} days since the last touch",
                f"Get back in front of them — the last touch was {days} days ago.")

    if label == "cadence":
        if in_90d == 0:
            return ("nothing logged in the last quarter",
                    "Start a regular rhythm — nothing has been logged in 90 days.")
        return (f"only {_plural(in_90d, 'touch')} in 90 days",
                f"Set a recurring touchpoint — {in_90d} in 90 days is thin.")

    if label == "conversation_depth":
        if conversations == 0:
            return ("email-only, no live conversation",
                    "Get them on a call — every touch so far has been written.")
        return ("only one live conversation",
                "Book a second conversation — one call is a thin footing.")

    if label == "responsiveness":
        if unanswered > 0:
            return (f"{_plural(unanswered, 'attempt')} went unanswered",
                    "Try a different channel, or work a second contact at the "
                    "account — outreach is not landing.")
        return ("no answered call or attended meeting",
                "Get a live conversation on the record — nothing so far "
                "confirms they engage.")

    if label == "commitment_reliability" and overdue > 0:
        return (f"{_plural(overdue, 'commitment')} overdue to them",
                f"Clear {'the' if overdue == 1 else 'your'} "
                f"{_plural(overdue, 'overdue commitment')} — that one is on us.")

    if label == "active_business":
        return ("no open pipeline",
                "No open opportunity with them — worth qualifying if the fit is real.")

    return None


def summarize_relationship(
    *, band: str, factors: list[dict[str, Any]], signals: dict[str, Any]
) -> dict[str, str]:
    """The card's headline — `{verdict, next_action}`.

    Pure restatement of `factors`: gaps are measured against the SAME rubric the
    score sums, so the verdict cannot disagree with the rows it summarizes.
    """
    if band == BAND_UNESTABLISHED:
        return {
            "verdict": "No relationship history yet — nothing to measure.",
            "next_action": "Log your first call, meeting, or email with them "
                           "and the score appears.",
        }

    caps = {r["label"]: r["max_points"] for r in RUBRIC}
    gaps: list[tuple[int, int, int, str]] = []
    for f in factors:
        label = f["label"]
        if label in ("baseline", "clamp"):
            continue
        cap = caps.get(label, 0)
        # A penalty's whole magnitude is the gap; a credit's is what it missed.
        gap = abs(f["points"]) if cap < 0 else cap - f["points"]
        if gap >= MATERIAL_GAP and _gap_phrases(label, signals) is not None:
            order = (GAP_PRIORITY.index(label) if label in GAP_PRIORITY
                     else len(GAP_PRIORITY))
            gaps.append((0 if label in LEAD_GAPS else 1, -gap, order, label))

    if not gaps:
        return {
            "verdict": "Strong — recent, regular contact and they engage.",
            "next_action": "Nothing needed here — hold the current cadence.",
        }

    gaps.sort()
    reasons = [_gap_phrases(g[-1], signals)[0] for g in gaps[:2]]  # type: ignore[index]
    action = _gap_phrases(gaps[0][-1], signals)[1]  # type: ignore[index]
    label_text = BAND_HEADLINE.get(band, band)
    return {
        "verdict": f"{label_text} — {' and '.join(reasons)}.",
        "next_action": action,
    }


def compute_relationship_health(signals: dict[str, Any]) -> dict[str, Any]:
    """Explained contact relationship health — the clamped SUM of its factors.

    Returns `{score, band, factors, verdict, next_action, max_score, rubric,
    honest_gaps, basis}`.

    When the contact has NO interaction history at all, `score` is `None` and
    `band` is `unestablished`: there is no evidence to measure, and a low
    number would read as a verdict the data cannot support. The rubric still
    ships so the UI can say what would build a score.
    """
    total = int(signals.get("total_interactions") or 0)
    base = {
        "max_score": MAX_SCORE,
        "rubric": RUBRIC,
        "honest_gaps": HONEST_GAPS,
        "basis": "activity_signals_only",
    }

    if total <= 0:
        return {
            "score": None,
            "band": BAND_UNESTABLISHED,
            "factors": [],
            # Deliberately does NOT repeat the next action — the card renders
            # that separately, and saying it twice reads as padding.
            "why": "No call, meeting, email, or note has been logged with this "
                   "contact yet, so there is nothing to score.",
            **summarize_relationship(band=BAND_UNESTABLISHED, factors=[], signals=signals),
            **base,
        }

    factors: list[dict[str, Any]] = [
        {"label": "baseline", "points": MAX_BASELINE,
         "evidence": "Every contact with interaction history starts at "
                     f"{MAX_BASELINE} — a record is not a relationship."},
        _recency_factor(signals.get("days_since_last_interaction")),
        _cadence_factor(int(signals.get("interactions_90d") or 0)),
        _depth_factor(int(signals.get("conversations_180d") or 0),
                      int(signals.get("emails_180d") or 0)),
        _responsiveness_factor(int(signals.get("connected_touches_90d") or 0),
                               int(signals.get("unanswered_attempts_90d") or 0)),
        _active_business_factor(int(signals.get("open_opportunities") or 0)),
    ]

    overdue = int(signals.get("overdue_commitments") or 0)
    if overdue > 0:
        factors.append({
            "label": "commitment_reliability",
            "points": -min(overdue * OVERDUE_POINTS_EACH, MAX_OVERDUE_PENALTY),
            "evidence": f"{_plural(overdue, 'commitment')} made to this contact "
                        f"{'is' if overdue == 1 else 'are'} overdue.",
        })

    raw = sum(f["points"] for f in factors)
    score = max(0, min(100, raw))
    if score != raw:
        factors.append({"label": "clamp", "points": score - raw,
                        "evidence": "Clamped to the 0-100 range."})

    band = band_for(score)
    return {
        "score": score,
        "band": band,
        "factors": factors,
        **summarize_relationship(band=band, factors=factors, signals=signals),
        **base,
    }
