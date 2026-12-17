
from __future__ import annotations

from datetime import date, datetime
from typing import Any


SILENCE_DAYS = 14
THREADING_WINDOW_DAYS = 30
MOMENTUM_WINDOW_DAYS = 14
CLOSE_PRESSURE_DAYS = 14
STALE_STAGE_DAYS: dict[str, int] = {
    "qualifying": 30,
    "developing": 21,
    "proposing": 14,
    "closing": 14,
}
_LATE_STAGES = ("proposing", "closing")
_SEVERITY_WEIGHT = {"high": 3, "medium": 1}

RISK_LABELS: dict[str, str] = {
    "single_threaded": "Only one contact engaged",
    "gone_quiet": "No contact in 14+ days",
    "stale_stage": "Stuck in this stage",
    "overdue_commitments": "Overdue commitments",
    "no_agreed_next_step": "No agreed next step",
    "close_date_past": "Close date has passed",
    "close_date_pressure": "Close date within 14 days",
    "momentum_loss": "Losing momentum",
}


def risk_label(code: str) -> str:
    mapped = RISK_LABELS.get(code)
    if mapped:
        return mapped
    return (code or "").replace("_", " ").strip().capitalize() or "Risk"


def _days_between(now: datetime, then: datetime | date | None) -> int | None:
    if then is None:
        return None
    then_date = then.date() if isinstance(then, datetime) else then
    return (now.date() - then_date).days


def compute_signals(evidence: dict[str, Any]) -> dict[str, Any]:
    now: datetime = evidence["now"]
    activities: list[dict[str, Any]] = evidence.get("activities") or []
    meetings: list[dict[str, Any]] = evidence.get("meetings") or []
    commitments: list[dict[str, Any]] = evidence.get("commitments") or []

    touches = sorted(
        (a["occurred_at"] for a in activities if a.get("occurred_at")), reverse=True
    )
    last_touch_days = _days_between(now, touches[0]) if touches else None

    threading_cutoff = now.timestamp() - THREADING_WINDOW_DAYS * 86400
    distinct_contacts = {
        a.get("contact_id")
        for a in activities
        if a.get("contact_id")
        and a.get("occurred_at")
        and a["occurred_at"].timestamp() >= threading_cutoff
    }

    recent_cut = now.timestamp() - MOMENTUM_WINDOW_DAYS * 86400
    prior_cut = now.timestamp() - 2 * MOMENTUM_WINDOW_DAYS * 86400
    recent = sum(1 for t in touches if t.timestamp() >= recent_cut)
    prior = sum(1 for t in touches if prior_cut <= t.timestamp() < recent_cut)
    momentum_ratio = round(recent / prior, 3) if prior > 0 else None

    open_commitments = [c for c in commitments if str(c.get("status")) == "open"]
    overdue = [
        c
        for c in open_commitments
        if c.get("due_date") is not None
        and (_days_between(now, c["due_date"]) or 0) > 0
    ]

    expected_close: date | None = evidence.get("expected_close_date")
    days_to_close = (
        -(_days_between(now, expected_close) or 0) if expected_close is not None else None
    )

    return {
        "days_in_stage": _days_between(now, evidence.get("stage_changed_at")) or 0,
        "days_since_last_customer_touch": last_touch_days,
        "distinct_contacts_30d": len(distinct_contacts),
        "meetings_with_memory": sum(1 for m in meetings if m.get("has_summary")),
        "open_commitments": len(open_commitments),
        "overdue_commitments": len(overdue),
        "days_to_close": days_to_close,
        "momentum_ratio": momentum_ratio,
        "recent_touches": recent,
        "prior_touches": prior,
        "tcv_amount": evidence.get("tcv_amount"),
    }


def _risk(
    code: str,
    severity: str,
    evidence: list[str],
    *,
    impact: str,
    action: str,
    expected_outcome: str,
    priority: int,
) -> dict[str, Any]:
    return {
        "code": code,
        "label": risk_label(code),
        "severity": severity,
        "evidence": evidence,
        "coaching": {
            "impact": impact,
            "action": action,
            "expected_outcome": expected_outcome,
            "priority": priority,
        },
    }


def derive_risks(signals: dict[str, Any], *, stage: str) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    late = stage in _LATE_STAGES

    contacts = signals["distinct_contacts_30d"]
    if contacts <= 1 and stage != "qualifying":
        risks.append(
            _risk(
                "single_threaded",
                "high" if late else "medium",
                [f"{contacts} distinct customer contact(s) engaged in the last "
                 f"{THREADING_WINDOW_DAYS} days"],
                impact="One departure or one bad meeting can kill the deal; "
                "multi-threading is a top win-rate predictor.",
                action="Map the buying committee and get a second stakeholder "
                "into the next meeting (ask your champion for the intro).",
                expected_outcome="≥2 engaged contacts within two weeks; "
                "resilience if the champion goes quiet.",
                priority=1 if late else 2,
            )
        )

    silence = signals["days_since_last_customer_touch"]
    if silence is None or silence >= SILENCE_DAYS:
        shown = "no recorded touch" if silence is None else f"{silence} days since the last touch"
        risks.append(
            _risk(
                "gone_quiet",
                "high" if late else "medium",
                [shown],
                impact="Silent buyers are deciding without you — momentum "
                "decays fastest exactly when it looks calm.",
                action="Re-engage with something of value (recap of THEIR "
                "commitments, a relevant proof point) — not a check-in.",
                expected_outcome="A customer response or meeting within a week; "
                "otherwise requalify the timeline.",
                priority=1 if late else 2,
            )
        )

    days_in_stage = signals["days_in_stage"]
    threshold = STALE_STAGE_DAYS.get(stage, 30)
    if days_in_stage >= threshold:
        risks.append(
            _risk(
                "stale_stage",
                "medium",
                [f"{days_in_stage} days in {stage} (threshold {threshold})"],
                impact="Stage age beyond cohort norms correlates with silent "
                "loss; the forecast may be carrying a zombie.",
                action="Hold an honest go/no-go: what buyer-verified event "
                "moves this forward this month?",
                expected_outcome="A stage move with evidence, a re-dated plan, "
                "or an honest disqualification.",
                priority=2,
            )
        )

    overdue = signals["overdue_commitments"]
    if overdue > 0:
        risks.append(
            _risk(
                "overdue_commitments",
                "high" if overdue >= 2 else "medium",
                [f"{overdue} commitment(s) we made are past due"],
                impact="We are the blocker — credibility erodes with every "
                "overdue promise.",
                action="Clear or renegotiate every overdue item today; tell "
                "the customer proactively.",
                expected_outcome="Zero overdue commitments; trust preserved.",
                priority=1,
            )
        )

    if late and signals["open_commitments"] == 0:
        risks.append(
            _risk(
                "no_agreed_next_step",
                "high",
                ["0 open commitments in a late-stage deal"],
                impact="A late-stage deal with no mutual next step is drifting, "
                "whatever the stage says.",
                action="Agree a concrete, dated next step with the buyer in "
                "your next interaction — or question the close date.",
                expected_outcome="A dated commitment both sides own.",
                priority=1,
            )
        )

    dtc = signals["days_to_close"]
    if dtc is not None and dtc < 0:
        risks.append(
            _risk(
                "close_date_past",
                "high",
                [f"expected close was {-dtc} day(s) ago"],
                impact="The forecast is carrying a date that already failed — "
                "this is optimism unsupported by evidence.",
                action="Re-date from buyer-verified events, or move the deal "
                "back a stage with the reason recorded.",
                expected_outcome="A close date the evidence supports.",
                priority=1,
            )
        )
    elif dtc is not None and dtc <= CLOSE_PRESSURE_DAYS and not late:
        risks.append(
            _risk(
                "close_date_pressure",
                "high",
                [f"{dtc} day(s) to close while still in {stage}"],
                impact="The remaining stages cannot honestly fit in the time "
                "left; the commit is at risk.",
                action="Compress with the buyer (agree the evaluation plan) or "
                "re-date now — before the forecast call does it for you.",
                expected_outcome="A plan that fits the calendar, or an honest "
                "re-date this week.",
                priority=1,
            )
        )

    ratio = signals["momentum_ratio"]
    if ratio is not None and ratio < 0.5 and signals["prior_touches"] >= 2:
        risks.append(
            _risk(
                "momentum_loss",
                "medium",
                [
                    f"touch frequency fell to {signals['recent_touches']} in the "
                    f"last {MOMENTUM_WINDOW_DAYS}d from {signals['prior_touches']} "
                    f"in the prior {MOMENTUM_WINDOW_DAYS}d (ratio {ratio})"
                ],
                impact="Declining engagement usually precedes a stall by weeks.",
                action="Book the next two interactions now, while access is warm.",
                expected_outcome="Momentum ratio back above 1.0.",
                priority=2,
            )
        )

    return risks


def risk_score(risks: list[dict[str, Any]]) -> int:
    return sum(_SEVERITY_WEIGHT.get(str(r.get("severity")), 0) for r in risks)


def rank_worry(assessments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        assessments,
        key=lambda a: (a.get("risk_score", 0), float(a.get("tcv_amount") or 0)),
        reverse=True,
    )
