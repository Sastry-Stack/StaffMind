
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from src.core.exceptions import DegradedMode, Validation
from src.core.logging import get_logger
from src.models.opportunity import CloseOutcome
from src.services.base import TenantScopedService
from src.services.fx_rate_service import FxRateService
from src.services.goal_service import GoalService
from src.services.booked_amount import booked_amount
from src.services.opportunity_service import OpportunityService

log = get_logger(__name__)

_SUPPORTED_REPORTS = {
    "pipeline",
    "win_loss",
    "aging",
    "goal_rollup",
    "multi_currency_rollup",
}

_SUPPORTED_FORMATS = {"csv", "xlsx", "pdf"}


class ExportService(TenantScopedService):

    async def export_csv(
        self, report_name: str, base_currency: str = "USD"
    ) -> bytes:
        return await self.export_report(report_name, "csv", base_currency)

    async def export_xlsx(
        self, report_name: str, base_currency: str = "USD"
    ) -> bytes:
        return await self.export_report(report_name, "xlsx", base_currency)

    async def export_pdf(
        self, report_name: str, base_currency: str = "USD"
    ) -> bytes:
        return await self.export_report(report_name, "pdf", base_currency)

    async def export_report(
        self, report_name: str, fmt: str, base_currency: str = "USD"
    ) -> bytes:
        rows, headers = await self._gather(report_name, base_currency)
        return await self.render(
            dataset=report_name,
            fmt=fmt,
            headers=headers,
            rows=rows,
            base_currency=base_currency,
        )

    async def render(
        self,
        *,
        dataset: str,
        fmt: str,
        headers: list[str],
        rows: list[dict[str, Any]],
        base_currency: str = "USD",
        filters: dict[str, Any] | None = None,
    ) -> bytes:
        fmt_norm = fmt.lower().strip()
        if fmt_norm not in _SUPPORTED_FORMATS:
            raise Validation(
                f"Unsupported export format {fmt!r}. "
                f"Supported: {sorted(_SUPPORTED_FORMATS)}"
            )

        await self.write_audit(
            action="export.generated",
            entity_type="export",
            context={
                "dataset": dataset,
                "format": fmt_norm,
                "row_count": len(rows),
                "columns": list(headers),
                "filters": {
                    k: str(v)
                    for k, v in (filters or {}).items()
                    if v is not None and v != ""
                },
                "base_currency": base_currency.upper(),
            },
        )

        tz = await self.resolve_user_tz()
        if fmt_norm == "csv":
            return self._render_csv(dataset, headers, rows, base_currency, tz)
        if fmt_norm == "xlsx":
            return self._render_xlsx(dataset, headers, rows, base_currency, tz)
        return self._render_pdf(dataset, headers, rows, base_currency, tz)

    async def _gather(
        self, report_name: str, base_currency: str
    ) -> tuple[list[dict[str, Any]], list[str]]:
        name = report_name.lower().strip()
        if name not in _SUPPORTED_REPORTS:
            raise Validation(
                f"Unknown report: {report_name!r}. "
                f"Supported: {sorted(_SUPPORTED_REPORTS)}"
            )
        if name == "pipeline":
            return await self._gather_pipeline()
        if name == "win_loss":
            return await self._gather_win_loss()
        if name == "aging":
            return await self._gather_aging()
        if name == "goal_rollup":
            return await self._gather_goal_rollup()
        if name == "multi_currency_rollup":
            return await self._gather_mc_rollup(base_currency)
        raise Validation(f"Unknown report: {report_name}")

    async def _gather_pipeline(
        self,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        svc = OpportunityService(self.session, self.actor)
        opps, _ = await svc.list(limit=10_000)
        by_stage: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"tcv": Decimal("0"), "count": 0}
        )
        for o in opps:
            if o.close_outcome is not None:
                continue
            tcv = o.tcv_amount or Decimal("0")
            row = by_stage[o.stage.value]
            row["tcv"] += tcv
            row["count"] += 1
        rows = [
            {"stage": stage, "open_count": v["count"], "open_tcv": str(v["tcv"])}
            for stage, v in sorted(by_stage.items())
        ]
        return rows, ["stage", "open_count", "open_tcv"]

    async def _gather_win_loss(
        self,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        svc = OpportunityService(self.session, self.actor)
        opps, _ = await svc.list(limit=10_000)
        won = won_provisional = lost = 0
        won_tcv = lost_tcv = Decimal("0")
        for o in opps:
            booked = booked_amount(o)
            tcv = booked.amount or Decimal("0")
            if o.close_outcome == CloseOutcome.WON:
                won += 1
                won_tcv += tcv
            elif o.close_outcome == CloseOutcome.WON_PROVISIONAL:
                won_provisional += 1
                won_tcv += tcv
            elif o.close_outcome == CloseOutcome.LOST:
                lost += 1
                lost_tcv += tcv
        rows = [
            {"metric": "won_count", "value": str(won)},
            {"metric": "won_provisional_count", "value": str(won_provisional)},
            {"metric": "lost_count", "value": str(lost)},
            {"metric": "won_tcv_total", "value": str(won_tcv)},
            {"metric": "lost_tcv_total", "value": str(lost_tcv)},
        ]
        return rows, ["metric", "value"]

    async def _gather_aging(
        self,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        svc = OpportunityService(self.session, self.actor)
        opps, _ = await svc.list(limit=10_000)
        now = datetime.now(UTC)
        rows = []
        for o in opps:
            if o.close_outcome is not None:
                continue
            days = (now - o.stage_changed_at).days
            rows.append(
                {
                    "short_id": o.short_id,
                    "name": o.name,
                    "stage": o.stage.value,
                    "heat": o.heat.value,
                    "days_in_stage": days,
                    "owner_user_id": str(o.owner_user_id),
                }
            )
        rows.sort(key=lambda r: r["days_in_stage"], reverse=True)
        return rows, [
            "short_id",
            "name",
            "stage",
            "heat",
            "days_in_stage",
            "owner_user_id",
        ]

    async def _gather_goal_rollup(
        self,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        svc = GoalService(self.session, self.actor)
        goals, _ = await svc.list(limit=500)
        rows = []
        for g in goals:
            rollup = await svc.rollup(g.id)
            target = rollup.get("target", Decimal("0"))
            attained = (
                Decimal(str(rollup.get("won_to_date", 0)))
                + Decimal(str(rollup.get("provisional_won", 0)))
            )
            pct = None
            if target and float(target) > 0:
                pct = round(100 * float(attained) / float(target), 1)
            rows.append(
                {
                    "goal_name": g.name,
                    "fiscal_year": g.fiscal_year,
                    "target_currency": g.target_currency,
                    "target_tcv": str(g.target_tcv) if g.target_tcv else "",
                    "won_to_date": str(rollup.get("won_to_date", "0")),
                    "provisional_won": str(rollup.get("provisional_won", "0")),
                    "in_pipeline": str(rollup.get("in_pipeline", "0")),
                    "gap": str(rollup.get("gap", "0")),
                    "attainment_pct": pct if pct is not None else "",
                }
            )
        return rows, [
            "goal_name",
            "fiscal_year",
            "target_currency",
            "target_tcv",
            "won_to_date",
            "provisional_won",
            "in_pipeline",
            "gap",
            "attainment_pct",
        ]

    async def _gather_mc_rollup(
        self, base_currency: str
    ) -> tuple[list[dict[str, Any]], list[str]]:
        opp_svc = OpportunityService(self.session, self.actor)
        opps, _ = await opp_svc.list(limit=10_000)
        fx = FxRateService(self.session, self.actor)
        try:
            snap = await fx.current()
        except DegradedMode:
            return [
                {
                    "base_currency": base_currency.upper(),
                    "cumulative": "0",
                    "note": "fx-snapshot-unavailable",
                }
            ], ["base_currency", "cumulative", "note"]

        cumulative = Decimal("0")
        by_currency: dict[str, Decimal] = {}
        for o in opps:
            if o.tcv_amount is None:
                continue
            converted, _ = await fx.convert(
                amount=o.tcv_amount,
                from_currency=o.tcv_currency,
                to_currency=base_currency,
            )
            cumulative += converted
            by_currency[o.tcv_currency] = (
                by_currency.get(o.tcv_currency, Decimal("0")) + o.tcv_amount
            )
        rows: list[dict[str, Any]] = [
            {
                "currency": "TOTAL",
                "native_amount": "",
                "base_amount": str(cumulative),
                "base_currency": base_currency.upper(),
                "snapshot_date": snap.on.isoformat(),
                "is_indicative": str(snap.is_stale or snap.is_mock),
            }
        ]
        for ccy, native in sorted(by_currency.items()):
            rows.append(
                {
                    "currency": ccy,
                    "native_amount": str(native),
                    "base_amount": "",
                    "base_currency": base_currency.upper(),
                    "snapshot_date": snap.on.isoformat(),
                    "is_indicative": str(snap.is_stale or snap.is_mock),
                }
            )
        return rows, [
            "currency",
            "native_amount",
            "base_amount",
            "base_currency",
            "snapshot_date",
            "is_indicative",
        ]

    def _header_line(self, base_currency: str, tz: str = "UTC") -> str:
        from src.services.timezone import render_instant

        now = datetime.now(UTC)
        local = render_instant(now, tz, with_zone=True)
        return (
            f"Generated by StaffMind | base_currency={base_currency.upper()} "
            f"| generated={local} | timestamp_utc={now.isoformat()}"
        )

    def _render_csv(
        self,
        report_name: str,
        headers: list[str],
        rows: list[dict[str, Any]],
        base_currency: str,
        tz: str = "UTC",
    ) -> bytes:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=headers)
        writer.writeheader()
        for r in rows:
            writer.writerow({h: r.get(h, "") for h in headers})
        return buf.getvalue().encode("utf-8")

    def _render_xlsx(
        self,
        report_name: str,
        headers: list[str],
        rows: list[dict[str, Any]],
        base_currency: str,
        tz: str = "UTC",
    ) -> bytes:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter

        wb = Workbook()
        ws = wb.active
        ws.title = report_name[:31]

        wb.properties.creator = "StaffMind"
        wb.properties.title = report_name
        wb.properties.description = self._header_line(base_currency, tz)

        for col_idx, h in enumerate(headers, start=1):
            ws.cell(row=1, column=col_idx, value=h).font = Font(bold=True)

        for r_idx, r in enumerate(rows, start=2):
            for c_idx, h in enumerate(headers, start=1):
                ws.cell(row=r_idx, column=c_idx, value=r.get(h, ""))

        ws.freeze_panes = "A2"
        if headers:
            ws.auto_filter.ref = (
                f"A1:{get_column_letter(len(headers))}{max(len(rows) + 1, 1)}"
            )

        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()

    def _render_pdf(
        self,
        report_name: str,
        headers: list[str],
        rows: list[dict[str, Any]],
        base_currency: str,
        tz: str = "UTC",
    ) -> bytes:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import (
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )

        out = io.BytesIO()
        doc = SimpleDocTemplate(out, pagesize=landscape(A4))
        styles = getSampleStyleSheet()
        story = []
        story.append(
            Paragraph(
                f"<b>StaffMind export — {report_name}</b>", styles["Title"]
            )
        )
        story.append(Paragraph(self._header_line(base_currency, tz), styles["Normal"]))
        story.append(Spacer(1, 12))

        data: list[list[str]] = [headers]
        for r in rows:
            data.append([str(r.get(h, "")) for h in headers])

        if len(data) == 1:
            data.append(["(no rows)"] + [""] * (len(headers) - 1))

        table = Table(data, repeatRows=1)
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(table)
        doc.build(story)
        return out.getvalue()
