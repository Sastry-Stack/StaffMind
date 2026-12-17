
from __future__ import annotations

from datetime import datetime
from typing import Any

_URGENCY_FLOOR = 0.1
_REVENUE_FLOOR = 0.1
_EVIDENCE_FLOOR = 0.2
_REVENUE_NORM = 1_000_000.0


def _clamp(v: float, lo: float, hi: float = 1.0) -> float:
    return max(lo, min(float(v or 0), hi))


def priority_score(item: dict[str, Any]) -> float:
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
    until = dismissal.get("snoozed_until")
    if until is None:
        return True
    return until > now


def rank_today(
    items: list[dict[str, Any]],
    *,
    dismissed: set[str] | None = None,
) -> list[dict[str, Any]]:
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
