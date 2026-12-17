
from __future__ import annotations

import inspect
import re
import types
import typing
from pathlib import Path

from src.models.lead import Lead
from src.schemas.lead import LeadCreate, LeadResponse
from src.services.lead_service import LeadService


def _admits_none(annotation: object) -> bool:
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        return type(None) in typing.get_args(annotation)
    return annotation is type(None)


def test_the_column_permits_no_owner():
    assert Lead.__table__.c.owner_user_id.nullable is True


def test_the_READ_contract_admits_an_unowned_lead():
    field = LeadResponse.model_fields["owner_user_id"]
    assert _admits_none(field.annotation), field.annotation


def test_the_services_create_path_never_makes_an_unowned_lead():
    assert "owner_user_id" not in LeadCreate.model_fields
    assert "owner_user_id=self.actor.user_id" in inspect.getsource(LeadService.create)


def test_only_the_staffing_service_writes_an_unowned_lead():
    root = Path(__file__).resolve().parents[1] / "src"
    writers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if re.search(r"\.owner_user_id\s*=\s*None", path.read_text(encoding="utf-8"))
    }
    assert writers <= {"services/staffing_service.py"}, writers
