"""Autonomous Revenue Operations — pure orchestration rules (MVP-5).

No DB, no LLM, no service imports (same law as coach_rules /
mission_control_rules / customer_intelligence_rules). These functions COMPOSE
the specialists' already-computed outputs — the Revenue Controller's review &
movement, the Customer Workspace portfolio, the Deal Coach's worry ranking,
and the approval store — into:

  * intelligent ESCALATIONS: raised ONLY when business impact exceeds policy
    (never spam), each carrying why + evidence + expected outcome + suggested
    action + the audience persona(s) that should act;
  * the operational SUMMARY (headline numbers, consumed — never recomputed);
  * the what-changed DIFF versus the previous cycle;
  * a deterministic NARRATIVE (templated over the above — no generation);
  * the per-PERSONA slice (CEO/CRO/VP-Sales/Sales-Manager/CS/RevOps).

This never re-derives a revenue number (Formula Library owns it, consumed via
the Revenue Controller) or a risk (Deal Coach owns it). It only relays and
decides-to-escalate.
"""

from __future__ import annotations

from typing import Any

# ── Escalation policy thresholds (v1 defaults, one place — future Policy Desk) ─
COVERAGE_FLOOR = 3.0          # weighted pipeline / gap below this ⇒ coverage risk
PACE_BEHIND_FRACTION = 0.15   # attainment behind elapsed-year by ≥ this ⇒ behind pace
LARGE_DEAL_RISK_SCORE = 30    # a worry's risk_score ≥ this ⇒ material
MAX_DEAL_ESCALATIONS = 3      # never flood leadership with deal escalations
_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

# Which personas act on which escalation code (deterministic routing).
PERSONAS = ("ceo", "cro", "vp_sales", "sales_manager", "customer_success", "revops")
_AUDIENCE = {
    "coverage_risk": ["cro", "revops"],
    "behind_pace": ["ceo", "cro"],
    "large_deal_at_risk": ["cro", "sales_manager"],
    "customer_at_risk": ["customer_success", "cro"],
    "renewal_at_risk": ["customer_success", "cro"],
    "approvals_past_sla": ["revops", "cro"],
}


def _attainment(metrics: dict[str, Any]) -> float:
    target = float(metrics.get("target") or 0)
    if target <= 0:
        return 0.0
    return float(metrics.get("won_to_date") or 0) / target


# ── Escalations ─────────────────────────────────────────────────────────────


def derive_escalations(
    *,
    revenue_metrics: dict[str, Any],
    revenue_movement: dict[str, Any],
    customer_attention: list[dict[str, Any]],
    renewals: list[dict[str, Any]],
    worries: list[dict[str, Any]],
    approvals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Raise an escalation ONLY when impact exceeds policy. Each is complete:
    code, severity, audience personas, why, evidence, expected outcome,
    suggested action."""
    out: list[dict[str, Any]] = []

    # Revenue pace/coverage are only judgeable when a target exists — with no
    # target there is nothing to be behind (honest, never a false alarm).
    target = float(revenue_metrics.get("target") or 0)
    coverage = revenue_metrics.get("coverage")
    gap = float(revenue_metrics.get("gap") or 0)
    if target > 0 and coverage is not None and gap > 0 and float(coverage) < COVERAGE_FLOOR:
        out.append(_esc(
            "coverage_risk", "high",
            why=f"Coverage {float(coverage):.1f}x is below the {COVERAGE_FLOOR:.0f}x "
                f"floor with a {gap:,.0f} gap still open.",
            evidence=[f"metrics:coverage={float(coverage):.2f}", f"metrics:gap={gap:.0f}"],
            expected_outcome="Restore coverage so the gap is credibly closeable.",
            suggested_action="Inspect commit quality and build pipeline against the gap.",
        ))

    attainment = _attainment(revenue_metrics)
    elapsed = float(revenue_metrics.get("elapsed_fraction") or 0)
    if target > 0 and elapsed - attainment >= PACE_BEHIND_FRACTION:
        out.append(_esc(
            "behind_pace", "high",
            why=f"{attainment*100:.0f}% attained vs {elapsed*100:.0f}% of the year "
                f"elapsed — behind pace.",
            evidence=[f"metrics:attainment={attainment:.2f}",
                      f"metrics:elapsed={elapsed:.2f}"],
            expected_outcome="Close the pace gap before the period ends.",
            suggested_action="Pull forward committable pipeline; review at-risk commits.",
        ))

    ranked = sorted(worries, key=lambda w: float(w.get("risk_score") or 0), reverse=True)
    for w in [w for w in ranked if float(w.get("risk_score") or 0) >= LARGE_DEAL_RISK_SCORE][
        :MAX_DEAL_ESCALATIONS
    ]:
        out.append(_esc(
            "large_deal_at_risk", "high",
            why=f"{w.get('opportunity_name')} is at risk (score "
                f"{int(w.get('risk_score') or 0)}): "
                f"{', '.join(w.get('top_risk_labels') or w.get('top_risks') or []) or 'multiple signals'}.",
            evidence=[f"assessment:{w.get('assessment_id')}",
                      f"opportunity:{w.get('opportunity_id')}"],
            expected_outcome="Protect the deal or de-risk the forecast.",
            suggested_action="Coach the owner on the top risk; consider an exec sponsor.",
            subject={"type": "opportunities", "id": w.get("opportunity_id")},
        ))

    for c in customer_attention:
        if c.get("health_band") == "at_risk":
            out.append(_esc(
                "customer_at_risk", "high",
                why=f"{c.get('name')} health is at risk (score {c.get('health_score')}).",
                evidence=list(c.get("evidence_refs") or [f"account:{c.get('account_id')}"]),
                expected_outcome="Stabilize the relationship before it churns.",
                suggested_action="Re-engage the exec sponsor; close open commitments.",
                subject={"type": "accounts", "id": c.get("account_id")},
            ))

    for r in renewals:
        if r.get("at_risk"):
            out.append(_esc(
                "renewal_at_risk", "high",
                why=f"{r.get('name')} renews in {r.get('days_to_renewal')} day(s) and "
                    "is at risk.",
                evidence=list(r.get("evidence_refs") or [f"account:{r.get('account_id')}"]),
                expected_outcome="Secure the renewal in-window.",
                suggested_action="Run the renewal play; clear blockers before the date.",
                subject={"type": "accounts", "id": r.get("account_id")},
            ))

    past_sla = [a for a in approvals if a.get("past_sla")]
    if past_sla:
        out.append(_esc(
            "approvals_past_sla", "medium",
            why=f"{len(past_sla)} approval(s) are past SLA and blocking execution.",
            evidence=[ref for a in past_sla
                      for ref in (a.get("evidence_refs") or [f"approval:{a.get('id')}"])][:8],
            expected_outcome="Unblock governed work waiting on a decision.",
            suggested_action="Clear the past-SLA approvals or delegate the decision.",
        ))

    out.sort(key=lambda e: _SEVERITY_ORDER.get(e["severity"], 9))
    return out


def _esc(code: str, severity: str, *, why: str, evidence: list[str],
         expected_outcome: str, suggested_action: str,
         subject: dict[str, Any] | None = None) -> dict[str, Any]:
    e = {
        "code": code, "severity": severity, "audience": list(_AUDIENCE.get(code, ["cro"])),
        "why": why, "evidence": evidence, "expected_outcome": expected_outcome,
        "suggested_action": suggested_action,
    }
    if subject is not None:
        e["subject"] = subject
    return e


# ── Summary ─────────────────────────────────────────────────────────────────


def summarize_operations(
    *,
    revenue_metrics: dict[str, Any],
    revenue_movement: dict[str, Any],
    customer_portfolio: dict[str, Any],
    worries: list[dict[str, Any]],
    approvals: list[dict[str, Any]],
    escalations: list[dict[str, Any]],
) -> dict[str, Any]:
    """The headline operational picture — numbers CONSUMED from the specialists,
    never recomputed. Stored as the cycle's memory."""
    attention = customer_portfolio.get("customers_needing_attention") or []
    renewals = customer_portfolio.get("renewals_in_window") or []
    by_sev: dict[str, int] = {}
    for e in escalations:
        by_sev[e["severity"]] = by_sev.get(e["severity"], 0) + 1
    top = worries[0] if worries else None
    return {
        "fiscal_year": revenue_metrics.get("fiscal_year"),
        "reporting_currency": revenue_metrics.get("reporting_currency"),
        "target": float(revenue_metrics.get("target") or 0),
        "won_to_date": float(revenue_metrics.get("won_to_date") or 0),
        "gap": float(revenue_metrics.get("gap") or 0),
        "coverage": revenue_metrics.get("coverage"),
        "attainment": round(_attainment(revenue_metrics), 4),
        "movement_baseline": bool(revenue_movement.get("baseline")),
        "movement_won_delta": float(revenue_movement.get("won_delta") or 0),
        "movement_pipeline_delta": float(revenue_movement.get("pipeline_delta") or 0),
        "customers_scanned": int(customer_portfolio.get("scanned") or 0),
        "customers_needing_attention": len(attention),
        "renewals_in_window": len(renewals),
        "renewals_at_risk": sum(1 for r in renewals if r.get("at_risk")),
        "expansion_count": len(customer_portfolio.get("expansion_opportunities") or []),
        "open_worries": len(worries),
        "top_worry": (top.get("opportunity_name") if top else None),
        "pending_approvals": len(approvals),
        "past_sla_approvals": sum(1 for a in approvals if a.get("past_sla")),
        "escalation_count": len(escalations),
        "escalation_codes": [e["code"] for e in escalations],
        "escalation_by_severity": by_sev,
    }


# ── Diff (what changed vs the previous cycle) ───────────────────────────────


def diff_operations(
    prev: dict[str, Any] | None, curr: dict[str, Any]
) -> dict[str, Any]:
    """Deterministic what-changed. Honest 'no baseline' when there is no prior
    cycle to compare against."""
    if not prev:
        return {"baseline": False,
                "note": "First operational cycle on record — no prior to compare."}
    prev_codes = set(prev.get("escalation_codes") or [])
    curr_codes = set(curr.get("escalation_codes") or [])
    return {
        "baseline": True,
        "won_delta": round(float(curr.get("won_to_date") or 0)
                           - float(prev.get("won_to_date") or 0), 2),
        "gap_delta": round(float(curr.get("gap") or 0)
                           - float(prev.get("gap") or 0), 2),
        "coverage_delta": _num_delta(prev.get("coverage"), curr.get("coverage")),
        "attention_delta": int(curr.get("customers_needing_attention") or 0)
        - int(prev.get("customers_needing_attention") or 0),
        "new_escalations": sorted(curr_codes - prev_codes),
        "resolved_escalations": sorted(prev_codes - curr_codes),
    }


def _num_delta(a: Any, b: Any) -> float | None:
    if a is None or b is None:
        return None
    return round(float(b) - float(a), 4)


# ── Narrative (deterministic template, no generation) ───────────────────────


def build_narrative(
    summary: dict[str, Any],
    escalations: list[dict[str, Any]],
    diff: dict[str, Any],
) -> str:
    parts: list[str] = []
    parts.append(
        f"FY{summary.get('fiscal_year')}: {summary.get('attainment', 0)*100:.0f}% "
        f"attained ({summary.get('won_to_date', 0):,.0f} of "
        f"{summary.get('target', 0):,.0f}); gap {summary.get('gap', 0):,.0f}"
        + (f", coverage {float(summary['coverage']):.1f}x"
           if summary.get("coverage") is not None else "")
        + "."
    )
    if diff.get("baseline"):
        parts.append(
            f"Since the last cycle: won {diff.get('won_delta', 0):+,.0f}, gap "
            f"{diff.get('gap_delta', 0):+,.0f}."
        )
        if diff.get("new_escalations"):
            parts.append("New concerns: " + ", ".join(diff["new_escalations"]) + ".")
        if diff.get("resolved_escalations"):
            parts.append("Resolved: " + ", ".join(diff["resolved_escalations"]) + ".")
    if escalations:
        parts.append(f"{len(escalations)} escalation(s) need attention: "
                     + "; ".join(e["why"] for e in escalations[:3]))
    else:
        parts.append("No escalations — the business is operating within policy.")
    parts.append(
        f"Customers: {summary.get('customers_needing_attention', 0)} need attention, "
        f"{summary.get('renewals_at_risk', 0)} renewal(s) at risk, "
        f"{summary.get('expansion_count', 0)} with open expansion."
    )
    return " ".join(parts)


# ── Persona slice ───────────────────────────────────────────────────────────

_PERSONA_SECTIONS = {
    "ceo": ("revenue", "customers", "escalations"),
    "cro": ("revenue", "customers", "deals", "approvals", "escalations"),
    "vp_sales": ("deals", "revenue", "escalations"),
    "sales_manager": ("deals", "escalations"),
    "customer_success": ("customers", "escalations"),
    "revops": ("approvals", "revenue", "escalations"),
}


def persona_view(persona: str, review: dict[str, Any]) -> dict[str, Any]:
    """Slice a persisted operational review to what one persona should see —
    only the escalations routed to them, plus the sections they own. Everything
    is relayed verbatim; nothing is recomputed."""
    escalations = [
        e for e in (review.get("escalations") or [])
        if persona in (e.get("audience") or [])
    ]
    summary = review.get("summary") or {}
    headline = build_narrative(summary, escalations, review.get("diff") or {})
    return {
        "persona": persona,
        "sections": list(_PERSONA_SECTIONS.get(persona, ("escalations",))),
        "headline": headline,
        "summary": summary,
        "escalations": escalations,
        "narrative": review.get("narrative"),
    }
