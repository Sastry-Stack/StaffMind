
from __future__ import annotations

from typing import Any

RECENT_TOUCH_DAYS = 7
SILENCE_DAYS = 14
RISK_POINT_COST = 8
HEALTHY_BAND = 75
WATCH_BAND = 50

HEALTH_BASELINE = 100
MULTI_THREAD_STRONG = 3
MULTI_THREAD_STRONG_PTS = 6
MULTI_THREAD_PAIR_PTS = 3
RECENT_TOUCH_PTS = 6
CAPTURED_MEMORY_PTS = 4
MOMENTUM_RATIO_MIN = 1.2
RISING_MOMENTUM_PTS = 4


def health_rubric() -> dict[str, Any]:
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
    breadth = int(signals.get("distinct_contacts_30d") or 0)
    touch = signals.get("days_since_last_customer_touch")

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
    if quote_status is not None:
        proposal = _rung(True, [f"A proposal already exists (status: {quote_status})."], [])
    else:
        proposal = _rung(not p_blockers, p_reasons, p_blockers)

    sent = quote_status in ("sent", "accepted")
    negotiation = _rung(
        sent,
        (["A proposal has been sent."] if sent else []),
        ([] if sent else ["No proposal has been sent yet."]),
    )

    accepted = quote_status == "accepted"
    contract_request = _rung(
        accepted,
        (["Proposal accepted in principle."] if accepted else []),
        ([] if accepted else ["Proposal not yet accepted."]),
    )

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


_NOT_TRACKED = ("champion", "blocker", "economic_buyer")


def analyze_committee(members: list[dict[str, Any]]) -> dict[str, Any]:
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
