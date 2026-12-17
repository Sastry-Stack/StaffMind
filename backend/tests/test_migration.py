
from __future__ import annotations

import csv
import io

from src.services.account_service import normalize_name
from src.services.dynamics_migration import STAGE_REMAP, clean_email


def test_stage_remap_covers_d365_states() -> None:
    assert STAGE_REMAP["Qualify"] == "qualifying"
    assert STAGE_REMAP["Develop"] == "developing"
    assert STAGE_REMAP["Propose"] == "proposing"
    assert STAGE_REMAP["Close"] == "closing"


def test_clean_email_takes_first_of_list_or_none() -> None:
    assert clean_email("a@x.com") == "a@x.com"
    assert clean_email("  a@x.com  ") == "a@x.com"
    assert clean_email("a@x.com, b@x.com") == "a@x.com"
    assert clean_email("a@x.com; b@x.com") == "a@x.com"
    assert clean_email("not-an-email") is None
    assert clean_email("two@@x.com") is None
    assert clean_email("") is None
    assert clean_email(None) is None


def test_lead_response_email_is_read_tolerant() -> None:
    from pydantic import EmailStr

    from src.schemas.lead import LeadCreate, LeadResponse, LeadUpdate

    assert LeadResponse.model_fields["contact_email"].annotation == (str | None)
    assert LeadCreate.model_fields["contact_email"].annotation == (EmailStr | None)
    assert LeadUpdate.model_fields["contact_email"].annotation == (EmailStr | None)


def test_csv_parses_pinacca_variants() -> None:
    csv_text = (
        "name,domain,country\n"
        "Pinacca,pinacca.com,US\n"
        "Pinacca Inc,pinacca.com,US\n"
        "PINACCA INC,pinacca.com,US\n"
        "Pinacca Space IT,sagespaceit.com,US\n"
    )
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = list(reader)
    normalized = [normalize_name(r["name"]) for r in rows]
    assert normalized[0] == normalized[1] == normalized[2] == "pinacca"
    assert normalized[3] == "pinacca space it"
