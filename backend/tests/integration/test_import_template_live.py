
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

    assert body[:2] == b"PK", f"{entity}: not a workbook"

    ws = load_workbook(io.BytesIO(body)).active
    row1 = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    assert row1 == list(template_headers(entity))

    assert ws.max_row == 1, f"{entity}: the template carries {ws.max_row - 1} data row(s)"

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
