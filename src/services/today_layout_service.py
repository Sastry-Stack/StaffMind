"""TodayLayoutService — the user's personalized Today board.

The widget CATALOG is server-owned (the source of truth); a saved layout stores
only {key, visible} in order. `get_mine` always RECONCILES a saved layout against
the current catalog — new widgets appear (appended, visible), retired widgets
drop — so shipping a new widget never leaves anyone stranded on a stale layout.

Widgets are all REAL surfaces (rule 3/12): each key maps to an existing frontend
component. No fake tiles. Each widget self-hides when it has nothing to show
(e.g. the setup checklist once the org is configured), so defaulting everything
visible is safe and honest.

PERSONA-DRIVEN (vision doc §C): the catalog is ROLE-AWARE — a role is only
OFFERED the sections its persona can use (a rep never sees "Setup checklist" in
Customize; delivery gets no pipeline funnels). Within an offered widget, the
tiles are then scope-driven by the widget's own backend (rep = own numbers,
leadership = org). Two levels, two mechanisms: role picks the sections,
scope fills the tiles.

WIDTHS ARE SERVER-OWNED TOO (2026-12-01). A block declares the widths it
READS well at — `spans` — and the sheet offers only those. Not every block
survives every width: a four-column table in a one-third column is a feature
doing damage, and "any block, any width" is the simplest rule to explain and
the easiest to regret. The server holds the list for the same reason it holds
the catalog — a client that chose its own widths could store one the page
cannot render, and the next person to open the board would meet it.

DIVISION-AWARE (2026-12-01): there are two Today boards — the Services cockpit
rail and the Talent Solutions dashboard — with DISJOINT widget keys. The
catalog, the role map and the stored row are all resolved per division, and the
row's key includes it (migration 0106). One service, two catalogs: a second
copy of reconcile/persist for Staffing would be the rule-12 defect this file
exists to avoid, and the hard part here is the reconciling, not the list.

A NOTE ON WHAT THIS IS NOT. Offering a role fewer widgets is a statement about
whose job it is to look at them, NOT an access control. Every widget's data
comes from an endpoint that authorises on its own; a key missing from a role's
catalog hides a section from a dashboard, it does not deny anyone anything they
could otherwise read. That is why the Staffing roles are all offered the same
sections below even though a recruiter's board arguably should be narrower —
narrowing what a recruiter may READ is a separate decision, made in
`core/division.py` and `StaffingService`, and a layout feature must not smuggle
it in where nobody would think to look for it.
"""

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

#: The widths a block may occupy, on a three-column board. Ordered narrow to
#: wide; the sheet renders them in this order.
SPANS: tuple[str, ...] = ("third", "two_thirds", "full")

#: A block that does not say otherwise is full-width and cannot be resized —
#: which is every Services rail widget, because a rail has one column.
_DEFAULT_SPANS: tuple[str, ...] = ("full",)


def _spans_of(entry: dict[str, Any]) -> tuple[str, ...]:
    """The widths this block may take, narrow to wide."""
    declared = entry.get("spans")
    if not declared:
        return _DEFAULT_SPANS
    return tuple(s for s in SPANS if s in declared) or _DEFAULT_SPANS


def _default_span_of(entry: dict[str, Any]) -> str:
    """The width a block starts at — its declared default, else its widest."""
    allowed = _spans_of(entry)
    declared = entry.get("default_span")
    return declared if declared in allowed else allowed[-1]


# ── Services: the cockpit rail ───────────────────────────────────────────────
# Server-owned catalog. `key` must match the frontend widget registry.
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

# ── Talent Solutions: the board ──────────────────────────────────────────────
# Same contract, different dashboard. `key` must match
# `frontend/src/pages/staffing/todayBlocks.tsx`.
#: `spans` is what each block READS well at, not what it can be forced into.
#: The tables are excluded from `third` because their columns collapse there;
#: the tile rows are excluded because six tiles in one column is a scroll, not
#: a summary. The bar lists work at every width; the donut has nothing to fill
#: a full row with.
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
        # Company research (Market Intelligence). Not drawn while research is
        # off for the viewer; never offered to a recruiter (below).
        "key": "research_news",
        "title": "News on your accounts",
        "description": "Important news on accounts you own, or have an open lead or opportunity on.",
        "spans": ["third", "two_thirds", "full"],
        "default_span": "two_thirds",
    },
    # AE ramp & recency (0113) — the client's "StaffMind Dashboard Outline". Tables,
    # so never offered a third of the row. The Staffing Head sees every AE; an
    # Account Executive sees their own row, pipeline and alerts.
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

#: Blocks whose data comes from a route a RECRUITER cannot reach
#: (RECRUITER_ROUTE_PREFIXES in core/division.py). Offering one would put a
#: block on their board that can only ever say "permission denied" — a broken
#: block, not a narrower permission — so it is simply not offered.
#: 2026-12-10 (at the org's request — Srikanth: "they will just see the
#: positions assigned to them, and a leaderboard"): a recruiter's board is
#: EXACTLY "Your work" and the leaderboard ("Top by positions won"). The other
#: blocks are the company's accounts, leads and money, and the server now
#: returns them empty for a recruiter (`StaffingService.dashboard`), so they
#: are not offered either. An ALLOW-list, so a block added later is not.
#: Old key → its successor (2026-12-14: "Top by leads closed won" became
#: "Starts leaders", Manny's review), so a saved board keeps its arrangement.
RENAMED_KEYS: dict[str, str] = {"top_leads_converted": "top_starts"}

_RECRUITER_BLOCKS: tuple[str, ...] = ("my_work", "top_positions_won")

_CATALOGS: dict[str, list[dict[str, Any]]] = {
    SERVICES: SERVICES_CATALOG,
    STAFFING: STAFFING_CATALOG,
}

# Persona → the widget sections that role is OFFERED (vision doc §C).
# revenue_kpis is universal because its backend already returns per-role tiles
# (leadership org / rep self / marketing leads / delivery PMO).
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
    # Marketing works leads, not deals (§C: "Leads-scoped; no revenue tiles") —
    # revenue_kpis here serves their lead-gen tiles, not revenue.
    "marketing_lead": ["revenue_kpis", "my_tasks", "lead_funnel"],
    # Delivery/PMO is read-only ops (§C: "no pipeline tiles").
    "delivery_pmo_user": ["revenue_kpis", "my_tasks"],
}

# Every Staffing role is offered every section — see the module docstring on
# why a layout catalog is not the place to narrow a recruiter's board. An admin
# in Staffing view is a Staffing user for this purpose, so they get it too. The
# one exception is a block a recruiter's ROUTES cannot serve (above).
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

#: Unknown/system roles: the safe minimum, per division — the person's own
#: queue, never the org-wide numbers.
_FALLBACK_WIDGETS: dict[str, list[str]] = {
    SERVICES: ["my_tasks"],
    STAFFING: ["my_work"],
}


class TodayLayoutService(TenantScopedService):
    async def _row(self) -> TodayLayout | None:
        # `division` is stated here as well as being applied by
        # `db/division_scope.py`, because a session with NO division (Celery, a
        # seed, a direct-service test) is deliberately unfiltered — and for an
        # admin holding a layout on each side, an unfiltered read of a
        # `scalar_one_or_none` is two rows and an exception where the caller
        # expected a dashboard.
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
        """The widget catalog for the board this actor is looking at."""
        return _CATALOGS.get(self.division, _CATALOGS[SERVICES])

    def _allowed_keys(self) -> list[str]:
        """The widget sections this actor's ROLE is offered on this board."""
        by_role = _ROLE_WIDGETS.get(self.division, _SERVICES_ROLE_WIDGETS)
        fallback = _FALLBACK_WIDGETS.get(self.division, _FALLBACK_WIDGETS[SERVICES])
        return by_role.get(self.actor.role, fallback)

    def _span(self, key: str, requested: Any) -> str:
        """The width to store for a block: what was asked for if the block
        reads well at it, else the block's own default.

        A width the catalog does not offer is CORRECTED rather than refused —
        a stored `full` on a block that later stops offering it is the same
        self-healing problem as a retired widget key, and the person whose
        layout it is did nothing wrong. The same path also normalises whatever
        a hostile client sends, which is why the coercion lives here and not
        in the sheet.
        """
        entry = {w["key"]: w for w in self._catalog()}.get(key, {})
        allowed = _spans_of(entry)
        return requested if requested in allowed else _default_span_of(entry)

    def _reconcile(self, saved: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Merge a saved layout with the actor's ROLE catalog: keep allowed keys
        in their saved order + visibility + width, append role-catalog
        newcomers (visible, at their default width), drop unknown keys AND keys
        the role isn't offered — so a role change (or a widget retiring)
        self-heals the layout."""
        allowed = self._allowed_keys()
        allowed_set = set(allowed)
        by_key = {w["key"]: w for w in self._catalog()}
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for entry in saved or []:
            # A renamed block keeps its saved slot, visibility and width.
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
        for key in allowed:  # newcomers, stable role-catalog order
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
                    # The widths the sheet may OFFER for this block. One entry
                    # means the block is not resizable, and the sheet renders
                    # no control rather than a chooser with a single choice.
                    "spans": list(_spans_of(by_key[w["key"]])),
                }
                for w in widgets
            ],
            # The catalog the sheet may offer = this role's sections only.
            "catalog": [
                {**w, "spans": list(_spans_of(w))} for w in catalog if w["key"] in allowed_set
            ],
        }

    async def get_mine(self) -> dict[str, Any]:
        row = await self._row()
        base = row.widgets if row else []
        return self._decorate(self._reconcile(base))

    async def save_mine(self, widgets: list[dict[str, Any]]) -> dict[str, Any]:
        # Validate + normalize (drop unknown/disallowed keys, dedupe, coerce
        # visible) — _reconcile enforces the role catalog + completeness.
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
            # `division` is stamped by `db/division_scope.py` from the session.
            # It is set explicitly here too, so a direct-service caller on an
            # unscoped session writes the division it READ rather than the
            # default — otherwise saving a Staffing layout off a request would
            # land it on the Services board.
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
