"""Pure unit tests for the Document rules (no DB, no Azure).

Tombstone for the security-critical helpers: filename sanitisation
(path-traversal defence), object-key generation, content-type allow/deny,
size policy, and the lifecycle state machine.
"""

from __future__ import annotations

import uuid

import pytest

from src.services import document_rules as R


# --- filename sanitisation ---------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected_not_containing",
    [
        ("../../etc/passwd", "/"),
        ("..\\..\\windows\\system32\\cmd.exe", "\\"),
        ("/absolute/path/file.pdf", "/"),
        ("normal name (1).pdf", "\x00"),
    ],
)
def test_sanitize_strips_path_components(raw, expected_not_containing):
    out = R.sanitize_filename(raw)
    assert expected_not_containing not in out
    assert out  # never empty


def test_sanitize_collapses_traversal_dots():
    assert ".." not in R.sanitize_filename("evil..name..pdf")


def test_sanitize_removes_control_chars():
    assert R.sanitize_filename("a\x00b\x1fc.txt") == "abc.txt"


def test_sanitize_empty_falls_back():
    assert R.sanitize_filename("") == "file"
    assert R.sanitize_filename("   ") == "file"
    assert R.sanitize_filename("///") == "file"


def test_sanitize_truncates_but_keeps_extension():
    long = "a" * 400 + ".pdf"
    out = R.sanitize_filename(long)
    assert len(out) <= 255
    assert out.endswith(".pdf")


# --- object key --------------------------------------------------------------


def test_object_key_is_deterministic_and_scoped():
    org = uuid.uuid4()
    ent = uuid.uuid4()
    doc = uuid.uuid4()
    key = R.generate_object_key(
        org_id=org,
        entity_type="opportunity",
        entity_id=ent,
        document_id=doc,
        filename="Q3 Proposal.pdf",
    )
    assert key.startswith(f"{org}/opportunity/{ent}/{doc}/")
    assert key.endswith("Q3 Proposal.pdf")


def test_object_key_neutralises_traversal_in_filename():
    key = R.generate_object_key(
        org_id=uuid.uuid4(),
        entity_type="account",
        entity_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="../../../secret.pdf",
    )
    # No traversal survives into the key path.
    assert "../" not in key
    assert key.count("/") == 4  # org/entity_type/entity/doc/name — exactly


def test_object_key_unique_per_document_id():
    common = dict(
        org_id=uuid.uuid4(),
        entity_type="lead",
        entity_id=uuid.uuid4(),
        filename="same.pdf",
    )
    k1 = R.generate_object_key(document_id=uuid.uuid4(), **common)
    k2 = R.generate_object_key(document_id=uuid.uuid4(), **common)
    assert k1 != k2


# --- content-type policy -----------------------------------------------------


def test_allowed_types_pass():
    assert R.is_content_type_allowed("application/pdf")
    assert R.is_content_type_allowed("image/png")
    assert R.is_content_type_allowed("text/csv; charset=utf-8")  # param stripped


def test_denied_types_rejected_even_if_allowed_listed():
    assert not R.is_content_type_allowed("application/x-msdownload")
    assert not R.is_content_type_allowed("text/html")


def test_unknown_and_empty_types_rejected():
    assert not R.is_content_type_allowed("application/x-random")
    assert not R.is_content_type_allowed("")
    assert not R.is_content_type_allowed(None)


def test_custom_allowlist_overrides_default():
    assert R.is_content_type_allowed(
        "application/x-custom", allowed=frozenset({"application/x-custom"})
    )


# --- size policy -------------------------------------------------------------


def test_size_policy():
    assert R.is_size_allowed(1)
    assert R.is_size_allowed(R.DEFAULT_MAX_SIZE_BYTES)
    assert not R.is_size_allowed(R.DEFAULT_MAX_SIZE_BYTES + 1)
    assert not R.is_size_allowed(0)
    assert not R.is_size_allowed(-5)
    assert not R.is_size_allowed(None)


# --- lifecycle state machine -------------------------------------------------


def test_valid_transitions():
    V = R.DocumentStatusValue
    assert R.can_transition(V.PENDING_UPLOAD, V.UPLOADED)
    assert R.can_transition(V.UPLOADED, V.READY)
    assert R.can_transition(V.READY, V.ARCHIVED)
    assert R.can_transition(V.ARCHIVED, V.READY)
    assert R.can_transition(V.FAILED, V.PENDING_UPLOAD)  # retry


def test_idempotent_transition_allowed():
    V = R.DocumentStatusValue
    assert R.can_transition(V.READY, V.READY)


def test_invalid_transitions_blocked():
    V = R.DocumentStatusValue
    assert not R.can_transition(V.PENDING_UPLOAD, V.READY)  # must go via UPLOADED
    assert not R.can_transition(V.READY, V.UPLOADED)
    assert not R.can_transition(V.QUARANTINED, V.READY)  # terminal
    assert R.can_transition(V.ARCHIVED, V.ARCHIVED)  # idempotent no-op ok


def test_entity_types_constrained():
    assert R.DOCUMENT_ENTITY_TYPES == frozenset(
        {"account", "contact", "lead", "opportunity"}
    )


# --- labels: category + tags -------------------------------------------------


def test_category_validation_is_shape_not_membership():
    """The curated list is a suggestion, not a closed vocabulary — teams need
    document types the shipped list never anticipated. What IS enforced is the
    key's shape, so a category can always be stored, filtered and compared."""
    assert R.is_category_allowed(None)              # uncategorised ok
    assert R.is_category_allowed("contract")        # curated
    assert R.is_category_allowed("banana")          # org-authored — allowed now
    assert R.is_category_allowed("security_review")
    # Shape is still enforced: callers must normalize first.
    assert not R.is_category_allowed("Contract")    # keys are lowercase
    assert not R.is_category_allowed("has space")
    assert not R.is_category_allowed("_leading")
    assert not R.is_category_allowed("x" * 33)      # bounded
    assert not R.is_category_allowed("")


def test_category_normalization_folds_user_input_to_one_key():
    # "Budget Approval" / "budget approval" / "BUDGET  APPROVAL" are ONE type,
    # otherwise the filter silently splits into three.
    assert R.normalize_category("Budget Approval") == "budget_approval"
    assert R.normalize_category("budget approval") == "budget_approval"
    assert R.normalize_category("  BUDGET   APPROVAL  ") == "budget_approval"
    assert R.normalize_category("") is None
    assert R.normalize_category("   ") is None
    assert R.normalize_category(None) is None
    # Over-long input is REJECTED, never silently truncated into a different
    # key the user never chose (and could then never find by filtering).
    assert len(R.normalize_category("x" * 80)) == 80
    assert not R.is_category_allowed(R.normalize_category("x" * 80))
    assert R.normalize_category("__weird__") == "weird"
    # Everything it emits must pass validation — the two stay in lockstep.
    for raw in ["RFP / RFI", "Security Questionnaire", "po", "Case Study 2026"]:
        norm = R.normalize_category(raw)
        assert norm is None or R.is_category_allowed(norm), raw


def test_curated_categories_are_themselves_valid_keys():
    """A suggestion the UI offers must be storable without further munging."""
    for c in R.DOCUMENT_CATEGORIES:
        assert R.normalize_category(c) == c
        assert R.is_category_allowed(c)


def test_tag_normalization_trims_lowercases_dedupes():
    assert R.normalize_tags(["  Signed ", "SIGNED", "final"]) == ["signed", "final"]


def test_tag_normalization_collapses_whitespace_and_drops_empties():
    assert R.normalize_tags(["  ", "a\t b ", ""]) == ["a b"]


def test_tag_normalization_caps_length_and_count():
    long = "x" * 100
    assert len(R.normalize_tags([long])[0]) <= 32
    many = [f"t{i}" for i in range(50)]
    assert len(R.normalize_tags(many)) <= 10


def test_tag_normalization_handles_none_and_nonstrings():
    assert R.normalize_tags(None) == []
    assert R.normalize_tags([1, None, "ok"]) == ["ok"]  # type: ignore[list-item]
