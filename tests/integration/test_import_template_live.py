"""The blank import template, as the route actually emits it.

`tests/test_import_template.py` pins the COLUMNS (and that they round-trip
through the mapper). This pins the FILE: that it is a real workbook, that row 1
is the header row, that it carries no data rows, and that it goes out through
the one audited exit like every other file this product emits.

The audit assertion is the one worth keeping. `ExportService.render` is the
only place that writes `export.generated`, and the template was the obvious
candidate for a second exit — it holds no tenant data, so the audit row it
writes answers little. A rule that bends for the harmless case stops holding
for the rest, so the exit is shared and this proves it.
"""

from __future__ import annotations

import io

import pytest
from sqlalchemy import select

from src.models.audit_log import AuditLog
from src.routers import bulk_import as bulk_import_router
from src.services.import_mapping_rules import template_headers

pytestmark = pytest.mark.integration

ENTITIES = ("contact", "lead", "opportunity", "account")


async def _download(session, actor, entity: str) -> bytes:
    resp = await bulk_import_router.download_template(
        actor=actor, session=session, entity_type=entity,
    )
    chunks = [c async for c in resp.body_iterator]
    return b"".join(
        c if isinstance(c, bytes) else str(c).encode("utf-8") for c in chunks
    )


@pytest.mark.parametrize("entity", ENTITIES)
@pytest.mark.asyncio
async def test_the_template_is_a_real_workbook_with_only_a_header_row(
    session, seeded_world, actor_for, entity: str
):
    from openpyxl import load_workbook

    body = await _download(session, actor_for(seeded_world.user_exec_a), entity)

    # An .xlsx is a zip; a mislabelled CSV would start with the first header.
    assert body[:2] == b"PK", f"{entity}: not a workbook"

    ws = load_workbook(io.BytesIO(body)).active
    row1 = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    assert row1 == list(template_headers(entity))

    # Nothing below the header. An example row left in place and uploaded
    # imports as a real record, which is the whole reason there isn't one.
    assert ws.max_row == 1, f"{entity}: the template carries {ws.max_row - 1} data row(s)"

    # Typing under a named column however far you scroll is the point of
    # shipping a workbook rather than a CSV.
    assert ws.freeze_panes == "A2"
    assert ws.cell(row=1, column=1).font.bold


@pytest.mark.asyncio
async def test_the_download_is_audited_like_every_other_file(
    session, seeded_world, actor_for
):
    await _download(session, actor_for(seeded_world.user_exec_a), "contact")
    await session.flush()

    rows = (await session.execute(
        select(AuditLog)
        .where(AuditLog.action == "export.generated")
        .where(AuditLog.entity_type == "export")
    )).scalars().all()

    mine = [r for r in rows if (r.context or {}).get("dataset") == "import-template-contact"]
    assert len(mine) == 1
    ctx = mine[0].context
    assert ctx["format"] == "xlsx"
    assert ctx["row_count"] == 0
    assert ctx["columns"] == list(template_headers("contact"))
