
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from src.core.division import (
    ACCOUNT_MANAGER,
    RECRUITER,
    SERVICES,
    STAFFING,
    STAFFING_HEAD,
)
from src.models.today_layout import TodayLayout
from src.services.base import TenantScopedService

SPANS: tuple[str, ...] = ("third", "two_thirds", "full")

_DEFAULT_SPANS: tuple[str, ...] = ("full",)


def _spans_of(entry: dict[str, Any]) -> tuple[str, ...]:
    declared = entry.get("spans")
    if not declared:
        return _DEFAULT_SPANS
    return tuple(s for s in SPANS if s in declared) or _DEFAULT_SPANS


def _default_span_of(entry: dict[str, Any]) -> str:
    allowed = _spans_of(entry)
    declared = entry.get("default_span")
    return declared if declared in allowed else allowed[-1]


SERVICES_CATALOG: list[dict[str, Any]] = [
    {
        "key": "revenue_kpis",
        "title": "Revenue KPIs",
        "description": "Attainment, gap, coverage and weighted pipeline vs plan.",
    },
    {
        "key": "my_tasks",
        "title": "My tasks",
        "description": "Your next steps — overdue, due today, upcoming.",
    },
    {
        "key": "opportunity_funnel",
        "title": "Opportunity funnel",
        "description": "Won this period, win rate and what's closing.",
    },
    {
        "key": "lead_funnel",
        "title": "Lead funnel",
        "description": "New leads this period and conversion rate.",
    },
    {
        "key": "day0_setup",
        "title": "Setup checklist",
        "description": "Day-0 org configuration (hides once complete).",
    },
]

STAFFING_CATALOG: list[dict[str, Any]] = [
    {
        "key": "my_work",
        "title": "Your work",
        "description": "The requirements assigned to you and the opportunities you own.",
        "spans": ["two_thirds", "full"],
        "default_span": "full",
    },
    {
        "key": "pipeline_counts",
        "title": "Pipeline numbers",
        "description": "Accounts, agreements, dormancy, open leads, opportunities and positions.",
        "spans": ["two_thirds", "full"],
        "default_span": "full",
    },
    {
        "key": "money",
        "title": "Money",
        "description": "Monthly revenue and profit run rate, hiring fees, and the pipeline.",
        "spans": ["two_thirds", "full"],
        "default_span": "full",
    },
    {
        "key": "requirements_by_type",
        "title": "Opportunities by type",
        "description": "T&M, Enterprise, Full-time and SOW, by count.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "third",
    },
    {
        "key": "leads_by_status",
        "title": "Leads by status",
        "description": "New, working, closed won and closed lost.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "third",
    },
    {
        "key": "positions_donut",
        "title": "Positions: won, lost, open",
        "description": "Every seat the firm is working, by outcome.",
        "spans": ["third", "two_thirds"],
        "default_span": "third",
    },
    {
        "key": "top_positions_won",
        "title": "Top by positions won",
        "description": "Who placed the most people this period.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "third",
    },
    {
        "key": "top_starts",
        "title": "Starts leaders",
        "description": "Who had the most people start this period (by start date; T&M, Enterprise, Full-Time, SOW).",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "third",
    },
    {
        "key": "top_accounts_open",
        "title": "Open reqs by account",
        "description": "Which accounts have the most open reqs (job openings), with their positions and types.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "third",
    },
    {
        "key": "research_news",
        "title": "News on your accounts",
        "description": "Important news on accounts you own, or have an open lead or opportunity on.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "two_thirds",
    },
    {
        "key": "ae_scorecard",
        "title": "AE ramp & recency",
        "description": "Each Account Executive against their cohort: meetings, interviews, deals, days since.",
        "spans": ["full"],
        "default_span": "full",
    },
    {
        "key": "ramp_pipeline",
        "title": "Pipeline by stage",
        "description": "Open seats by stage, with weekly GP, hiring fees and SOW profit weighted by stage.",
        "spans": ["two_thirds", "full"],
        "default_span": "full",
    },
    {
        "key": "ramp_attention",
        "title": "Needs your attention",
        "description": "Upcoming ends, reqs with no submittals, and interviews waiting on feedback.",
        "spans": ["two_thirds", "full"],
        "default_span": "full",
    },
]

RENAMED_KEYS: dict[str, str] = {"top_leads_converted": "top_starts"}

_RECRUITER_BLOCKS: tuple[str, ...] = ("my_work", "top_positions_won")

_CATALOGS: dict[str, list[dict[str, Any]]] = {
    SERVICES: SERVICES_CATALOG,
    STAFFING: STAFFING_CATALOG,
}

_ALL = ["revenue_kpis", "my_tasks", "opportunity_funnel", "lead_funnel"]
_SERVICES_ROLE_WIDGETS: dict[str, list[str]] = {
    "org_admin": [*_ALL, "day0_setup"],
    "super_admin": [*_ALL, "day0_setup"],
    "exec": _ALL,
    "sales_manager": _ALL,
    "sales_ops": _ALL,
    "sales_rep": _ALL,
    "pre_sales": _ALL,
    "restricted_partner": _ALL,
    "marketing_lead": ["revenue_kpis", "my_tasks", "lead_funnel"],
    "delivery_pmo_user": ["revenue_kpis", "my_tasks"],
}

_STAFFING_ALL = [w["key"] for w in STAFFING_CATALOG]
_STAFFING_ROLE_WIDGETS: dict[str, list[str]] = {
    role: _STAFFING_ALL
    for role in (STAFFING_HEAD, ACCOUNT_MANAGER, "org_admin", "super_admin")
}
_STAFFING_ROLE_WIDGETS[RECRUITER] = [
    k for k in _STAFFING_ALL if k in _RECRUITER_BLOCKS
]

_ROLE_WIDGETS: dict[str, dict[str, list[str]]] = {
    SERVICES: _SERVICES_ROLE_WIDGETS,
    STAFFING: _STAFFING_ROLE_WIDGETS,
}

_FALLBACK_WIDGETS: dict[str, list[str]] = {
    SERVICES: ["my_tasks"],
    STAFFING: ["my_work"],
}


class TodayLayoutService(TenantScopedService):
    async def _row(self) -> TodayLayout | None:
        return (
            await self.session.execute(
                select(TodayLayout).where(
                    TodayLayout.org_id == self.org_id,
                    TodayLayout.user_id == self.actor.user_id,
                    TodayLayout.division == self.division,
                )
            )
        ).scalar_one_or_none()

    def _catalog(self) -> list[dict[str, Any]]:
        return _CATALOGS.get(self.division, _CATALOGS[SERVICES])

    def _allowed_keys(self) -> list[str]:
        by_role = _ROLE_WIDGETS.get(self.division, _SERVICES_ROLE_WIDGETS)
        fallback = _FALLBACK_WIDGETS.get(self.division, _FALLBACK_WIDGETS[SERVICES])
        return by_role.get(self.actor.role, fallback)

    def _span(self, key: str, requested: Any) -> str:
        entry = {w["key"]: w for w in self._catalog()}.get(key, {})
        allowed = _spans_of(entry)
        return requested if requested in allowed else _default_span_of(entry)

    def _reconcile(self, saved: list[dict[str, Any]]) -> list[dict[str, Any]]:
        allowed = self._allowed_keys()
        allowed_set = set(allowed)
        by_key = {w["key"]: w for w in self._catalog()}
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for entry in saved or []:
            key = RENAMED_KEYS.get(entry.get("key"), entry.get("key"))
            if key in allowed_set and key not in seen:
                out.append(
                    {
                        "key": key,
                        "visible": bool(entry.get("visible", True)),
                        "span": self._span(key, entry.get("span")),
                    }
                )
                seen.add(key)
        for key in allowed:
            if key not in seen:
                out.append(
                    {"key": key, "visible": True, "span": _default_span_of(by_key.get(key, {}))}
                )
        return out

    def _decorate(self, widgets: list[dict[str, Any]]) -> dict[str, Any]:
        allowed_set = set(self._allowed_keys())
        catalog = self._catalog()
        by_key = {w["key"]: w for w in catalog}
        return {
            "widgets": [
                {
                    **by_key[w["key"]],
                    "key": w["key"],
                    "visible": w["visible"],
                    "span": w["span"],
                    "spans": list(_spans_of(by_key[w["key"]])),
                }
                for w in widgets
            ],
            "catalog": [
                {**w, "spans": list(_spans_of(w))} for w in catalog if w["key"] in allowed_set
            ],
        }

    async def get_mine(self) -> dict[str, Any]:
        row = await self._row()
        base = row.widgets if row else []
        return self._decorate(self._reconcile(base))

    async def save_mine(self, widgets: list[dict[str, Any]]) -> dict[str, Any]:
        clean = self._reconcile(
            [
                {
                    "key": (e or {}).get("key"),
                    "visible": bool((e or {}).get("visible", True)),
                    "span": (e or {}).get("span"),
                }
                for e in (widgets or [])
            ]
        )
        row = await self._row()
        if row is None:
            row = TodayLayout(
                org_id=self.org_id,
                user_id=self.actor.user_id,
                division=self.division,
                widgets=clean,
            )
            self.session.add(row)
        else:
            row.widgets = clean
        await self.session.flush()
        return self._decorate(clean)
