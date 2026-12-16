"""Opportunity Intelligence — pure composition rules (MVP-2).

No DB, no LLM, no service imports (same law as coach_rules / today_rules /
mission_control_rules). These functions COMPOSE already-computed inputs —
the Deal Coach's `compute_signals` + `risk_score`, the deal's stage, its
quote status, its CLM contract sync fields, and the account's contact
roster — into the explained Health score, Readiness rungs, buying-committee
analysis, relationship signals, and the Next Best Action.

They NEVER re-derive risk (that is the Deal Coach — one reasoning brain),
and they are honest about what the schema cannot represent (champion /
blocker / economic-buyer personas are not persisted — RD §C.4 is unbuilt).

The Health score is the exact sum of its explained factors — there is no
unexplained number (005 §: never display a score without evidence).
"""

from __future__ import annotations

from typing import Any

# ── Thresholds (v1 defaults, one place — future Policy Desk) ───────────────
RECENT_TOUCH_DAYS = 7
#: A committee member silent longer than this counts as not engaged.
#:
#: 14, matching coach_rules.SILENCE_DAYS, because both describe an ACTIVE
#: pursuit. At 30 the two disagreed on the same screen: deal-level touch is the
#: MAX across contacts, so a deal the Deal Coach flagged "gone quiet" at 20 days
#: still showed every contact as engaged here. Post-won account health keeps its
#: own looser band (customer_intelligence_rules) — a steady-state relationship
#: is not a live deal, so that one is deliberately NOT unified with this.
SILENCE_DAYS = 14
RISK_POINT_COST = 8        # health cost per weighted Deal-Coach risk point
HEALTHY_BAND = 75
WATCH_BAND = 50

# Health-score factor values — one place so the score AND the rubric shown to
# users are the same numbers (the rubric can never drift from the maths below).
HEALTH_BASELINE = 100          # every open deal starts here
MULTI_THREAD_STRONG = 3        # distinct contacts (30d) for the strong credit
MULTI_THREAD_STRONG_PTS = 6
MULTI_THREAD_PAIR_PTS = 3      # exactly two stakeholders engaged
RECENT_TOUCH_PTS = 6           # last customer touch within RECENT_TOUCH_DAYS
CAPTURED_MEMORY_PTS = 4        # ≥1 meeting with a captured summary
MOMENTUM_RATIO_MIN = 1.2       # touch momentum vs prior period for the credit
RISING_MOMENTUM_PTS = 4


def health_rubric() -> dict[str, Any]:
    """The scoring model shown to users — derived from the SAME constants the
    score uses, so the explainer can never drift from `compute_health`."""
    return {
        "baseline": HEALTH_BASELINE,
        "risk_point_cost": RISK_POINT_COST,
        "credits": [
            {"label": "multi_threaded",
             "points": f"+{MULTI_THREAD_STRONG_PTS} / +{MULTI_THREAD_PAIR_PTS}",
             "when": f"Engaged across {MULTI_THREAD_STRONG}+ contacts "
                     f"(or 2) in 30 days."},
            {"label": "recent_touch",
             "points": f"+{RECENT_TOUCH_PTS}",
             "when": f"Last customer touch within {RECENT_TOUCH_DAYS} days."},
            {"label": "captured_memory",
             "points": f"+{CAPTURED_MEMORY_PTS}",
             "when": "At least one meeting with a captured summary."},
            {"label": "rising_momentum",
             "points": f"+{RISING_MOMENTUM_PTS}",
             "when": f"Touch momentum ≥ {MOMENTUM_RATIO_MIN:g}× the prior period."},
        ],
        "bands": [
            {"band": "healthy", "min": HEALTHY_BAND, "label": "Healthy"},
            {"band": "watch", "min": WATCH_BAND, "label": "Watch"},
            {"band": "at_risk", "min": 0, "label": "At risk"},
        ],
    }


def _band(score: int) -> str:
    if score >= HEALTHY_BAND:
        return "healthy"
    if score >= WATCH_BAND:
        return "watch"
    return "at_risk"


def compute_health(signals: dict[str, Any], risk_score: int) -> dict[str, Any]:
    """Explained health 0-100. The score is the clamped SUM of its factors;
    the Deal Coach's risk_score is the single negative driver (so risks are
    never double-counted), and positive credit is given for the depth /
    recency / memory that risks don't capture. Every factor cites evidence.
    """
    factors: list[dict[str, Any]] = [
        {"label": "baseline", "points": HEALTH_BASELINE,
         "evidence": f"Every open deal starts at {HEALTH_BASELINE}."}
    ]

    rs = int(risk_score or 0)
    if rs > 0:
        cost = rs * RISK_POINT_COST
        factors.append({
            "label": "coach_risk",
            "points": -cost,
            "evidence": f"Deal Coach weighted risk score {rs} "
                        f"(each point costs {RISK_POINT_COST}).",
        })

    breadth = int(signals.get("distinct_contacts_30d") or 0)
    if breadth >= MULTI_THREAD_STRONG:
        factors.append({"label": "multi_threaded", "points": MULTI_THREAD_STRONG_PTS,
                        "evidence": f"Engaged across {breadth} contacts in 30 days."})
    elif breadth == 2:
        factors.append({"label": "multi_threaded", "points": MULTI_THREAD_PAIR_PTS,
                        "evidence": "Two stakeholders engaged in 30 days."})

    touch = signals.get("days_since_last_customer_touch")
    if touch is not None and touch <= RECENT_TOUCH_DAYS:
        factors.append({"label": "recent_touch", "points": RECENT_TOUCH_PTS,
                        "evidence": f"Last customer touch {touch} day(s) ago."})

    memory = int(signals.get("meetings_with_memory") or 0)
    if memory >= 1:
        factors.append({"label": "captured_memory", "points": CAPTURED_MEMORY_PTS,
                        "evidence": f"{memory} meeting(s) with captured summaries."})

    momentum = signals.get("momentum_ratio")
    if momentum is not None and momentum >= MOMENTUM_RATIO_MIN:
        factors.append({"label": "rising_momentum", "points": RISING_MOMENTUM_PTS,
                        "evidence": f"Touch momentum rising ({momentum:.1f}x prior period)."})

    score = max(0, min(100, sum(f["points"] for f in factors)))
    # Re-balance so factors always sum EXACTLY to the clamped score (honesty).
    drift = score - sum(f["points"] for f in factors)
    if drift:
        factors.append({"label": "clamp", "points": drift,
                        "evidence": "Clamped to the 0-100 range."})
    return {"score": score, "band": _band(score), "factors": factors,
            "rubric": health_rubric()}


def _rung(ready: bool, reasons: list[str], blockers: list[str]) -> dict[str, Any]:
    return {"ready": ready, "reasons": reasons, "blockers": blockers}


def assess_readiness(
    *,
    stage: str | None,
    quote_status: str | None,
    signals: dict[str, Any],
    risk_score: int,
    contract_status: str | None,
    has_signed_contract_doc: bool = False,
) -> dict[str, Any]:
    """Deterministic readiness for each rung. Consumes deal state — never
    re-derives risk. `closed_won` readiness is CLM-first (the executed sync
    field), with a manual fallback: a "contract"-category document on file
    (uploaded via the opportunity's own Documents panel) counts too, for
    accounts with no live CLM sync. This is an ADVISORY rung, not the actual
    close-won evidence gate (stage_transitions.validate_close_won_evidence
    owns that, unchanged) — so accepting manual evidence here doesn't touch
    the StaffMind/CLM execution boundary, only this checklist's own honesty."""
    breadth = int(signals.get("distinct_contacts_30d") or 0)
    touch = signals.get("days_since_last_customer_touch")

    # Proposal: past qualifying, at least someone engaged and recently.
    p_blockers: list[str] = []
    p_reasons: list[str] = []
    if stage in ("qualifying", None):
        p_blockers.append("Still qualifying — establish need and stakeholders first.")
    else:
        p_reasons.append(f"Stage is {stage}.")
    if breadth < 2:
        p_blockers.append(
            "Fewer than two stakeholders engaged — widen the committee before proposing."
        )
    else:
        p_reasons.append(f"{breadth} stakeholders engaged.")
    if touch is None:
        p_blockers.append("No recorded customer touch.")
    # A draft (or later) quote already existing outranks the heuristic —
    # the rep evidently WAS ready enough to start drafting one, whatever the
    # committee-breadth/touch signals say. Never contradict reality with a
    # prediction of it.
    if quote_status is not None:
        proposal = _rung(True, [f"A proposal already exists (status: {quote_status})."], [])
    else:
        proposal = _rung(not p_blockers, p_reasons, p_blockers)

    # Negotiation: a proposal has been sent.
    sent = quote_status in ("sent", "accepted")
    negotiation = _rung(
        sent,
        (["A proposal has been sent."] if sent else []),
        ([] if sent else ["No proposal has been sent yet."]),
    )

    # Contract request: the customer accepted the proposal.
    accepted = quote_status == "accepted"
    contract_request = _rung(
        accepted,
        (["Proposal accepted in principle."] if accepted else []),
        ([] if accepted else ["Proposal not yet accepted."]),
    )

    # Closed Won: CLM reports the contract executed (StaffMind never rebuilds
    # this), OR a signed-contract document is on file as manual evidence.
    executed = contract_status == "executed"
    manual_evidence = has_signed_contract_doc and not executed
    closed_won = _rung(
        executed or manual_evidence,
        (["Contract executed in CLM."] if executed
         else ["Signed contract document on file."] if manual_evidence
         else []),
        ([] if (executed or manual_evidence) else ["Contract not yet executed (CLM-owned)."]),
    )

    return {
        "proposal": proposal,
        "negotiation": negotiation,
        "contract_request": contract_request,
        "closed_won": closed_won,
    }


# Personas the schema cannot persist today (RD §C.4 unbuilt) — surfaced as an
# honest absence, never faked.
_NOT_TRACKED = ("champion", "blocker", "economic_buyer")


def analyze_committee(members: list[dict[str, Any]]) -> dict[str, Any]:
    """Compose the buying committee from account contacts annotated with
    deal engagement. `members` items: contact_id, name, title?, is_primary,
    is_decision_maker, is_influencer, last_touch_days (int|None).
    Honest: per-deal roles beyond the three booleans are not tracked."""
    annotated: list[dict[str, Any]] = []
    engaged_count = 0
    silent: list[dict[str, Any]] = []
    has_decision_maker = False
    for m in members:
        days = m.get("last_touch_days")
        engaged = days is not None and days <= SILENCE_DAYS
        if engaged:
            engaged_count += 1
        row = {
            "contact_id": m.get("contact_id"),
            "name": m.get("name"),
            "title": m.get("title"),
            "is_primary": bool(m.get("is_primary")),
            "is_decision_maker": bool(m.get("is_decision_maker")),
            "is_influencer": bool(m.get("is_influencer")),
            "last_touch_days": days,
            "engagement": "engaged" if engaged else "cold",
        }
        annotated.append(row)
        if m.get("is_decision_maker"):
            has_decision_maker = True
        if days is not None and days > SILENCE_DAYS:
            silent.append(row)

    personas_missing: list[str] = []
    if not has_decision_maker:
        personas_missing.append("decision_maker")
    if not any(m.get("is_influencer") for m in members):
        personas_missing.append("influencer")

    # Roster-level single-thread (≤1 mapped contact). Engagement depth /
    # silence are tracked separately (engaged_count, silent_stakeholders) and
    # by the Deal Coach's distinct_contacts_30d.
    single_threaded = len(members) <= 1
    risks: list[dict[str, Any]] = []
    if single_threaded:
        risks.append({
            "code": "single_threaded",
            "evidence": f"{len(members)} contact(s) mapped to this deal.",
            "action": "Map the buying committee and get a second stakeholder in.",
        })
    if not has_decision_maker:
        risks.append({
            "code": "no_decision_maker",
            "evidence": "No contact is flagged as a decision maker.",
            "action": "Identify and engage the economic decision maker.",
        })

    return {
        "members": annotated,
        "engaged_count": engaged_count,
        "single_threaded": single_threaded,
        "personas_present": {
            "primary": any(m.get("is_primary") for m in members),
            "decision_maker": has_decision_maker,
            "influencer": any(m.get("is_influencer") for m in members),
        },
        "personas_missing": personas_missing,
        "silent_stakeholders": silent,
        "not_tracked": list(_NOT_TRACKED),
        "risks": risks,
    }


def relationship_signals(
    committee: dict[str, Any], signals: dict[str, Any]
) -> list[dict[str, Any]]:
    """Relationship risks the seller should act on — composed from the
    committee analysis + coach threading signal. Honest: only the risks the
    data supports (no champion/blocker inference)."""
    out: list[dict[str, Any]] = []
    breadth = int(signals.get("distinct_contacts_30d") or 0)
    if committee.get("single_threaded") or breadth <= 1:
        out.append({
            "code": "single_threaded",
            "evidence": f"Only {committee.get('engaged_count', breadth)} stakeholder(s) "
                        "engaged — the deal rests on one relationship.",
            "action": "Multi-thread: bring a second stakeholder into the next meeting.",
        })
    if not committee.get("personas_present", {}).get("decision_maker"):
        out.append({
            "code": "executive_gap",
            "evidence": "No decision maker is engaged on this deal.",
            "action": "Secure access to the economic buyer before proposing.",
        })
    for s in committee.get("silent_stakeholders", []):
        out.append({
            "code": "silent_stakeholder",
            "evidence": f"{s.get('name')} has not been contacted in "
                        f"{s.get('last_touch_days')} days.",
            "action": f"Re-engage {s.get('name')} to keep the committee warm.",
        })
    return out


def next_best_action(
    risks: list[dict[str, Any]], readiness: dict[str, Any]
) -> dict[str, Any]:
    """Compose the single next best action. Prefer the Deal Coach's
    top-priority risk action (its judgment, verbatim); else the first blocker
    of the earliest un-ready rung; else maintain cadence. Never invents a
    parallel recommendation engine."""
    if risks:
        top = sorted(risks, key=lambda r: r.get("coaching", {}).get("priority", 99))[0]
        return {
            "action": top["coaching"]["action"],
            "why": f"Highest-priority risk: {top.get('code')}.",
            "evidence": top.get("evidence", []),
            "source": "deal_coach",
        }
    for rung in ("proposal", "negotiation", "contract_request", "closed_won"):
        r = readiness.get(rung) or {}
        if not r.get("ready") and r.get("blockers"):
            return {
                "action": f"Clear the blocker to {rung.replace('_', ' ')}: {r['blockers'][0]}",
                "why": f"{rung.replace('_', ' ')} is the next rung and it is blocked.",
                "evidence": r["blockers"],
                "source": "readiness",
            }
    return {
        "action": "Maintain cadence and confirm the next step with the customer.",
        "why": "No open risks and the next rung is clear.",
        "evidence": [],
        "source": "cadence",
    }
