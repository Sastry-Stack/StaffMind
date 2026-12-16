"""Mission Control — pure composition rules (MISSION-007).

No DB, no LLM, no service imports, and — the law — NO reasoning: these
functions categorize and assemble outputs the specialists already produced
(Revenue Controller movement/insights, Deal Coach worries, the approval
store). Evidence references are carried through verbatim; nothing is
recomputed or re-ranked beyond the sources' own ordering.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# Why each approval class matters to leadership — labels, not logic.
_WHY_IT_MATTERS: dict[str, str] = {
    "intent.send_follow_up_email": "Customer-visible communication waiting on judgment.",
    "intent.create_task": "AI-prepared work is idle until someone decides.",
    "quota_reduction": "A revenue-plan change needs executive sign-off.",
    "opportunity.close_won": "A revenue-recognition event awaits approval.",
}
_DEFAULT_WHY = "A governed decision is waiting — work is paused until it's made."


def categorize_approvals(
    rows: list[dict[str, Any]], *, now: datetime
) -> list[dict[str, Any]]:
    """Label pending approvals for leadership. Past-SLA first (they block);
    otherwise the store's own order is kept."""
    out: list[dict[str, Any]] = []
    for r in rows:
        sla = r.get("sla_due_at")
        past = bool(sla is not None and sla <= now)
        why = _WHY_IT_MATTERS.get(str(r.get("request_type")), _DEFAULT_WHY)
        if past:
            why = f"PAST SLA — blocking. {why}"
        out.append(
            {
                "id": str(r.get("id")),
                "request_type": r.get("request_type"),
                "past_sla": past,
                "sla_due_at": sla.isoformat() if sla is not None else None,
                "why_it_matters": why,
                "subject": {"type": r.get("entity_type"), "id": r.get("entity_id")},
                "evidence_refs": [f"approval:{r.get('id')}"],
            }
        )
    out.sort(key=lambda o: (not o["past_sla"],))
    return out


def build_forecast_brief(
    movement: dict[str, Any],
    controller_insights: list[dict[str, Any]],
    coach_worries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the forecast-call brief from what the specialists already
    concluded. Deterministic templates over their outputs — no generation,
    no new judgment, evidence carried through."""
    evidence: list[str] = []
    discuss: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    agenda: list[str] = []

    has_movement = bool(movement.get("baseline"))
    movement_note = None if has_movement else movement.get("note")
    if has_movement:
        evidence += list(movement.get("evidence_refs") or [])
        agenda.append(
            f"Movement: won {movement['won_delta']:+,.0f}, weighted pipeline "
            f"{movement['pipeline_delta']:+,.0f} since the last snapshot."
        )
        for d in (movement.get("left_pipeline") or [])[:3]:
            discuss.append(
                {
                    "label": f"Left the book: {d.get('name')}",
                    "detail": f"weighted {float(d.get('weighted') or 0):,.0f} no longer open",
                    "evidence_refs": [f"opportunity:{d.get('id')}"],
                }
            )
        for d in (movement.get("resized") or [])[:3]:
            discuss.append(
                {
                    "label": f"Resized: {d.get('name')}",
                    "detail": f"weighted delta {float(d.get('delta') or 0):+,.0f}",
                    "evidence_refs": [f"opportunity:{d.get('id')}"],
                }
            )

    for w in (coach_worries or [])[:3]:
        discuss.append(
            {
                "label": f"Coach concern: {w.get('opportunity_name')}",
                "detail": "top risks: " + ", ".join(
                    w.get("top_risk_labels") or w.get("top_risks") or []
                ),
                "evidence_refs": [f"assessment:{w.get('assessment_id')}"],
            }
        )
        agenda.append(
            f"Discuss {w.get('opportunity_name')} — "
            + ", ".join(w.get("top_risks") or [])
        )

    assumption_codes = ("close_date_hygiene", "commit_shortfall", "late_period_dependency")
    for i in controller_insights or []:
        if i.get("code") in assumption_codes:
            weak.append(
                {
                    "code": i["code"],
                    "evidence": i.get("evidence") or [],
                    "action": (i.get("coaching") or {}).get("action"),
                }
            )
            agenda.append(f"Challenge assumption: {i['code'].replace('_', ' ')}.")

    if not agenda:
        agenda.append(
            "Nothing structural to escalate — confirm calls and review "
            "coverage as usual."
        )
    return {
        "available": True,
        "movement_note": movement_note,
        "discuss": discuss,
        "weak_assumptions": weak,
        "agenda": agenda,
        "evidence_refs": evidence,
    }
