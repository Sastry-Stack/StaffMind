"""Migration tool — pure CSV parsing + normalization tests (no DB).

Spec: §05.21.
"""

from __future__ import annotations

import csv
import io

from src.services.account_service import normalize_name
from src.services.dynamics_migration import STAGE_REMAP, clean_email


def test_stage_remap_covers_d365_states() -> None:
    """Stage names must be present-continuous in the target schema."""
    assert STAGE_REMAP["Qualify"] == "qualifying"
    assert STAGE_REMAP["Develop"] == "developing"
    assert STAGE_REMAP["Propose"] == "proposing"
    assert STAGE_REMAP["Close"] == "closing"


def test_clean_email_takes_first_of_list_or_none() -> None:
    """D365 emailaddress1 can carry comma/semicolon lists — one such row
    stored raw 500'd the whole /leads list (2026-08-04). The importer keeps
    the FIRST plausible address and refuses junk with None."""
    assert clean_email("a@x.com") == "a@x.com"
    assert clean_email("  a@x.com  ") == "a@x.com"
    assert clean_email("a@x.com, b@x.com") == "a@x.com"
    assert clean_email("a@x.com; b@x.com") == "a@x.com"
    assert clean_email("not-an-email") is None
    assert clean_email("two@@x.com") is None
    assert clean_email("") is None
    assert clean_email(None) is None


def test_lead_response_email_is_read_tolerant() -> None:
    """LeadResponse is a READ model: it must render what is stored, so
    contact_email is plain str — EmailStr validation lives only on the
    write schemas (Create/Update). Guard against regression."""
    from pydantic import EmailStr

    from src.schemas.lead import LeadCreate, LeadResponse, LeadUpdate

    assert LeadResponse.model_fields["contact_email"].annotation == (str | None)
    # The write door stays strict.
    assert LeadCreate.model_fields["contact_email"].annotation == (EmailStr | None)
    assert LeadUpdate.model_fields["contact_email"].annotation == (EmailStr | None)


def test_csv_parses_pinacca_variants() -> None:
    """Round-trip: CSV → DictReader → normalize_name yields collision detection
    for the Pinacca name-variant set (workshop reference Shishir)."""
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
    # First three are the SAME canonical name; fourth is distinct
    assert normalized[0] == normalized[1] == normalized[2] == "pinacca"
    assert normalized[3] == "pinacca space it"
