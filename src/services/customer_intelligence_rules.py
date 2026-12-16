"""Customer Intelligence — pure composition rules (MVP-4).

No DB, no LLM, no service imports (same law as coach_rules /
opportunity_intelligence_rules). These functions COMPOSE already-gathered
account signals into the explained Customer Health score, Renewal
readiness, Expansion signals, and the Next Best Action for a customer.

They never invent a renewal probability (CLM owns contracting; StaffMind owns
renewal/expansion *opportunity intelligence*) and are honest about what the
schema can't represent (usage/product telemetry). The health score is the
exact sum of its evidence-carrying factors — never an unexplained number.
"""

from __future__ import annotations

from typing import Any

# ── Thresholds (v1 defaults, one place — future Policy Desk) ───────────────
RECENT_TOUCH_DAYS = 14
SILENCE_DAYS = 30
COLD_DAYS = 60
RENEWAL_WINDOW_DAYS = 90
HEALTHY_BAND = 75
WATCH_BAND = 50


def _band(score: int) -> str:
    if score >= HEALTHY_BAND:
        return "healthy"
    if score >= WATCH_BAND:
        return "watch"
    return "at_risk"


#: The scoring MODEL, surfaced to the UI so a user can see how the number is
#: built (mirrors the Deal Workspace / Contact Relationship health rubrics).
#: Kept in sync by `test_customer_intelligence_rules.py`, never re-typed in
#: the frontend — the rubric popover renders these rows verbatim.
RUBRIC: list[dict[str, Any]] = [
    {"label": "baseline", "max_points": 100,
     "description": "Every active customer starts here — signed and active is worth something on its own."},
    {"label": "responsiveness", "max_points": 6,
     "description": f"Touched within {RECENT_TOUCH_DAYS} days: +6. No touch recorded yet: -10. "
                    f"{SILENCE_DAYS}-{COLD_DAYS} days quiet: -8. Over {COLD_DAYS} days quiet: -20."},
    {"label": "commitment_completion", "max_points": 0,
     "description": "Deducts 8 per overdue commitment to the customer, capped at -30 "
                    "— the one factor that is about your reliability, not theirs."},
    {"label": "executive_engagement", "max_points": 6,
     "description": "A decision-maker engaged recently: +6. None engaged recently: -10."},
    {"label": "implementation_momentum", "max_points": 4,
     "description": "At least one meeting with a captured summary: +4."},
    {"label": "expansion_potential", "max_points": 4,
     "description": "Open expansion pipeline on the account: +4."},
]

MAX_SCORE = 100


def compute_customer_health(signals: dict[str, Any]) -> dict[str, Any]:
    """Explained customer health 0-100 — the clamped SUM of its factors,
    composing engagement, responsiveness, commitment completion, executive
    engagement, implementation momentum, and expansion potential."""
    factors: list[dict[str, Any]] = [
        {"label": "baseline", "points": 100,
         "evidence": "Every active customer starts at 100."}
    ]

    touch = signals.get("days_since_last_touch")
    if touch is None:
        factors.append({"label": "responsiveness", "points": -10,
                        "evidence": "No recorded customer touch yet."})
    elif touch <= RECENT_TOUCH_DAYS:
        factors.append({"label": "responsiveness", "points": 6,
                        "evidence": f"Last touch {touch} day(s) ago."})
    elif touch > COLD_DAYS:
        factors.append({"label": "responsiveness", "points": -20,
                        "evidence": f"No customer touch in {touch} days — gone quiet."})
    elif touch > SILENCE_DAYS:
        factors.append({"label": "responsiveness", "points": -8,
                        "evidence": f"Last touch {touch} days ago — cooling."})

    overdue = int(signals.get("overdue_commitments") or 0)
    if overdue > 0:
        factors.append({"label": "commitment_completion",
                        "points": -min(overdue * 8, 30),
                        "evidence": f"{overdue} commitment(s) to the customer are overdue."})

    if signals.get("exec_engaged"):
        factors.append({"label": "executive_engagement", "points": 6,
                        "evidence": "A decision maker has been engaged recently."})
    else:
        factors.append({"label": "executive_engagement", "points": -10,
                        "evidence": "No executive/decision-maker engaged recently."})

    memory = int(signals.get("meetings_with_memory") or 0)
    if memory >= 1:
        factors.append({"label": "implementation_momentum", "points": 4,
                        "evidence": f"{memory} meeting(s) with captured summaries."})

    if int(signals.get("expansion_open_count") or 0) >= 1:
        factors.append({"label": "expansion_potential", "points": 4,
                        "evidence": "Open expansion pipeline on the account."})

    score = max(0, min(100, sum(f["points"] for f in factors)))
    drift = score - sum(f["points"] for f in factors)
    if drift:
        factors.append({"label": "clamp", "points": drift,
                        "evidence": "Clamped to the 0-100 range."})
    return {"score": score, "band": _band(score), "factors": factors,
             "rubric": RUBRIC, "max_score": MAX_SCORE}


def assess_renewal(
    *,
    contract_status: str | None,
    days_to_renewal: int | None,
    days_to_expiration: int | None,
    open_commitments: int,
    overdue_commitments: int,
    health_band: str,
) -> dict[str, Any]:
    """Deterministic renewal readiness — NEVER a probability. Driven by the
    contract dates CLM synced (honest 'unknown' when absent), commitment
    completion, and the customer's health band."""
    days = days_to_renewal if days_to_renewal is not None else days_to_expiration
    if contract_status != "executed" or days is None:
        return {
            "status": "unknown",
            "in_window": False,
            "ready": False,
            "reasons": [],
            "blockers": ["No executed-contract dates synced from CLM yet."],
            "risks": [],
        }

    in_window = days <= RENEWAL_WINDOW_DAYS
    reasons: list[str] = [f"{days} day(s) to the renewal/expiration date."]
    blockers: list[str] = []
    risks: list[str] = []
    if overdue_commitments > 0:
        blockers.append(f"{overdue_commitments} overdue commitment(s) to close first.")
    if open_commitments > 0:
        reasons.append(f"{open_commitments} open commitment(s) in flight.")
    if health_band == "at_risk":
        risks.append("Customer health is at risk — renewal is not safe.")
    elif health_band == "watch":
        risks.append("Customer health is on watch — shore up before renewal.")

    ready = in_window and not blockers and health_band == "healthy"
    status = "in_window" if in_window else "not_due"
    return {
        "status": status,
        "in_window": in_window,
        "ready": ready,
        "days_to_renewal": days,
        "reasons": reasons,
        "blockers": blockers,
        "risks": risks,
    }


def expansion_signals(
    *,
    open_opp_count: int,
    open_opp_weighted: float,
    new_stakeholders: int,
    contract_status: str | None,
) -> list[dict[str, Any]]:
    """Expansion is the account's OPEN opportunity pipeline (StaffMind owns
    renewal/expansion opportunity intelligence) + relationship growth.
    Honest whitespace prompt when there is no open pipeline — never a
    fabricated opportunity."""
    out: list[dict[str, Any]] = []
    if open_opp_count >= 1:
        out.append({
            "code": "active_expansion_pipeline",
            "evidence": f"{open_opp_count} open opportunity(ies) on the customer "
                        f"(~{open_opp_weighted:,.0f} weighted).",
            "action": "Progress the open expansion pursuits; align to realized value.",
        })
    else:
        out.append({
            "code": "whitespace",
            "evidence": "No open expansion pipeline on this active customer.",
            "action": "Run a whitespace review — where has delivered value earned "
                      "the right to expand?",
        })
    if new_stakeholders >= 1:
        out.append({
            "code": "new_stakeholders",
            "evidence": f"{new_stakeholders} newly-engaged stakeholder(s) — a "
                        "widening footprint.",
            "action": "Map the new stakeholders into an expansion motion.",
        })
    return out


def next_best_action(
    *,
    health: dict[str, Any],
    renewal: dict[str, Any],
    expansion: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compose the single next best action for the customer — renewal
    blocker first (money at risk), then health, then expansion, else
    cadence. Never invents."""
    if renewal.get("in_window") and renewal.get("blockers"):
        return {"action": f"Clear before renewal: {renewal['blockers'][0]}",
                "why": "The renewal window is open and blocked.",
                "evidence": renewal["blockers"], "source": "renewal"}
    if health.get("band") == "at_risk":
        return {"action": "Stabilize the relationship — re-engage and close commitments.",
                "why": "Customer health is at risk.",
                "evidence": [f["evidence"] for f in health.get("factors", [])
                             if f["points"] < 0][:3],
                "source": "health"}
    active = [e for e in expansion if e["code"] == "active_expansion_pipeline"]
    if active:
        return {"action": active[0]["action"], "why": "Open expansion pipeline exists.",
                "evidence": [active[0]["evidence"]], "source": "expansion"}
    if renewal.get("in_window"):
        return {"action": "Prepare the renewal — the window is open and the deal is clean.",
                "why": "Renewal is in-window with no blockers.",
                "evidence": renewal.get("reasons", []), "source": "renewal"}
    return {"action": "Maintain the cadence and confirm value realization.",
            "why": "No open risks, renewal not yet due.",
            "evidence": [], "source": "cadence"}
