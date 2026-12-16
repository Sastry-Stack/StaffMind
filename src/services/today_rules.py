"""Today workspace — pure priority engine (MISSION-005).

No DB, no LLM, no service imports. The composer (TodayService) gathers items
from the organization's real work products; these rules rank them.

The law (005 §4): deterministic and explainable. The score follows the
designed shape `urgency x revenue x evidence` with per-component floors so
an item without revenue context is dampened, never multiplied away. Every
ranked item carries its components and a plain-language explanation. Pins
are policy (governance urgency), not vibes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

# Component floors and normalization (v1 defaults; future Policy Desk).
_URGENCY_FLOOR = 0.1
_REVENUE_FLOOR = 0.1
_EVIDENCE_FLOOR = 0.2
_REVENUE_NORM = 1_000_000.0  # $1M+ saturates the revenue component


def _clamp(v: float, lo: float, hi: float = 1.0) -> float:
    return max(lo, min(float(v or 0), hi))


def priority_score(item: dict[str, Any]) -> float:
    """Deterministic priority in (0, 1]. Multiplicative per the 005 design,
    floored per component; urgency is exponent-weighted so time criticality
    dominates (an overdue judgment call beats a big sleepy number)."""
    urgency = _clamp(item.get("urgency", 0), _URGENCY_FLOOR)
    revenue = _clamp(
        (float(item.get("revenue_impact") or 0)) / _REVENUE_NORM, _REVENUE_FLOOR
    )
    evidence = _clamp(item.get("evidence_strength", 0), _EVIDENCE_FLOOR)
    return round((urgency**2) * revenue**0.5 * evidence, 6)


def score_components(item: dict[str, Any]) -> dict[str, float]:
    return {
        "urgency": _clamp(item.get("urgency", 0), _URGENCY_FLOOR),
        "revenue": _clamp(
            (float(item.get("revenue_impact") or 0)) / _REVENUE_NORM, _REVENUE_FLOOR
        ),
        "evidence": _clamp(item.get("evidence_strength", 0), _EVIDENCE_FLOOR),
    }


def explain_score(item: dict[str, Any]) -> str:
    c = score_components(item)
    return (
        f"urgency {c['urgency']:.2f} (weighted highest) x "
        f"revenue at stake {c['revenue']:.2f} x "
        f"evidence strength {c['evidence']:.2f}"
    )


def is_active_dismissal(dismissal: dict[str, Any], *, now: datetime) -> bool:
    """A plain dismissal is permanent; a snooze expires."""
    until = dismissal.get("snoozed_until")
    if until is None:
        return True
    return until > now


def rank_today(
    items: list[dict[str, Any]],
    *,
    dismissed: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Pins first (governance urgency is policy), then score descending.
    Dismissed fingerprints are honored exactly. Every returned item carries
    its priority block — nothing on Today is unexplained."""
    dismissed = dismissed or set()
    visible = [i for i in items if i.get("fingerprint") not in dismissed]
    for i in visible:
        i["priority"] = {
            "score": priority_score(i),
            "components": score_components(i),
            "why": explain_score(i),
        }
    pinned = [i for i in visible if i.get("pinned")]
    rest = [i for i in visible if not i.get("pinned")]
    pinned.sort(key=lambda i: i["priority"]["score"], reverse=True)
    rest.sort(key=lambda i: i["priority"]["score"], reverse=True)
    return pinned + rest
