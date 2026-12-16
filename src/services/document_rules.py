"""Pure, deterministic helpers for the Document capability.

No I/O, no DB, no storage SDK — every function here is a pure transformation
so it can be unit-tested without a database or Azure. The DocumentService
(stateful, tenant-scoped) consumes these; the storage providers never do.

Covers: filename sanitisation, server-side object-key generation, content-type
allow/deny policy, size policy, and the lifecycle state machine. Keeping this
logic in one pure module means the security-critical bits (path-traversal
defence, key generation, allowed transitions) have a single home with a
tombstone test file — mirrors `revenue_formulas.py` / `stage_transitions.py`.
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
import uuid

# --- Lifecycle state machine -------------------------------------------------
#
# PENDING_UPLOAD → UPLOADED → (SCANNING) → READY
#                            ↘ FAILED
# READY ⇄ ARCHIVED
# any → deleted (soft-delete, orthogonal flag; not a status)
#
# SCANNING / QUARANTINED are reserved so a malware scanner can be inserted
# later WITHOUT a migration. In this release scanning is DEFERRED: complete()
# moves UPLOADED → READY directly and never claims a file was scanned.


class DocumentStatusValue:
    PENDING_UPLOAD = "pending_upload"
    UPLOADED = "uploaded"
    SCANNING = "scanning"
    READY = "ready"
    QUARANTINED = "quarantined"
    FAILED = "failed"
    ARCHIVED = "archived"


#: Allowed forward transitions for the document lifecycle. Soft-delete is an
#: orthogonal flag (SoftDeleteMixin), not a status, so it is not modelled here.
_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    DocumentStatusValue.PENDING_UPLOAD: frozenset(
        {DocumentStatusValue.UPLOADED, DocumentStatusValue.FAILED}
    ),
    DocumentStatusValue.UPLOADED: frozenset(
        {
            DocumentStatusValue.SCANNING,
            DocumentStatusValue.READY,
            DocumentStatusValue.FAILED,
        }
    ),
    DocumentStatusValue.SCANNING: frozenset(
        {
            DocumentStatusValue.READY,
            DocumentStatusValue.QUARANTINED,
            DocumentStatusValue.FAILED,
        }
    ),
    DocumentStatusValue.READY: frozenset({DocumentStatusValue.ARCHIVED}),
    DocumentStatusValue.ARCHIVED: frozenset({DocumentStatusValue.READY}),
    DocumentStatusValue.QUARANTINED: frozenset(),
    DocumentStatusValue.FAILED: frozenset(
        {DocumentStatusValue.PENDING_UPLOAD}  # retry re-arms an upload
    ),
}


def can_transition(current: str, target: str) -> bool:
    """True iff `current → target` is a permitted lifecycle transition.
    Idempotent no-op (current == target) is allowed so retried completions
    don't raise."""
    if current == target:
        return True
    return target in _ALLOWED_TRANSITIONS.get(current, frozenset())


# --- Filename sanitisation ---------------------------------------------------

_MAX_FILENAME_LEN = 255
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE = re.compile(r"[^A-Za-z0-9._ ()\-\[\]]+")
_DOTS = re.compile(r"\.{2,}")


def sanitize_filename(raw: str) -> str:
    """Return a safe display/original filename.

    Defends against path traversal and object-key manipulation:
      * strips any directory component (both / and \\ separators);
      * removes control characters and unusual bytes;
      * collapses runs of dots (`..` traversal) to a single dot;
      * NFC-normalises unicode and trims length.

    Never returns an empty string — falls back to "file".
    """
    if not raw:
        return "file"
    # Normalise unicode first so lookalike separators are folded.
    name = unicodedata.normalize("NFC", raw).strip()
    # Kill any path component — take the basename under BOTH conventions.
    name = name.replace("\\", "/")
    name = posixpath.basename(name)
    name = _CONTROL_CHARS.sub("", name)
    name = _UNSAFE.sub("_", name)
    name = _DOTS.sub(".", name)
    name = name.strip(" .")
    if not name:
        return "file"
    if len(name) > _MAX_FILENAME_LEN:
        # Preserve the extension when truncating.
        root, ext = posixpath.splitext(name)
        keep = _MAX_FILENAME_LEN - len(ext)
        name = root[: max(1, keep)] + ext
    return name


# --- Object-key generation ---------------------------------------------------


def generate_object_key(
    *,
    org_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    document_id: uuid.UUID,
    filename: str,
) -> str:
    """Server-generated, collision-free, traversal-proof storage key.

    Layout: `<org>/<entity_type>/<entity>/<document_id>/<sanitized_filename>`.
    The document_id (a v4 UUID) guarantees uniqueness so two files with the
    same name never collide, and the client never supplies any path segment —
    so object-key manipulation is impossible. The key is NEVER returned to the
    client.
    """
    safe = sanitize_filename(filename)
    return "/".join(
        [
            str(org_id),
            entity_type,
            str(entity_id),
            str(document_id),
            safe,
        ]
    )


# --- Content-type + size policy ---------------------------------------------

#: Default allow-list — ordinary business documents. Executables, scripts and
#: anything that renders/executes inline are intentionally absent. Overridable
#: via config (DOCUMENT_ALLOWED_CONTENT_TYPES).
DEFAULT_ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/pdf",
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-powerpoint",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "text/plain",
        "text/csv",
        "text/markdown",
        "application/rtf",
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "image/svg+xml",
        "application/zip",
        "application/json",
    }
)

#: Content types that must NEVER be accepted regardless of allow-list — a
#: defence-in-depth deny-list (executables / active content).
DENY_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/x-msdownload",
        "application/x-msdos-program",
        "application/x-sh",
        "application/x-executable",
        "application/vnd.microsoft.portable-executable",
        "text/html",  # never render user HTML inline
        "application/xhtml+xml",
    }
)

#: Default hard size ceiling — 100 MiB. Overridable via config.
DEFAULT_MAX_SIZE_BYTES = 100 * 1024 * 1024


def is_content_type_allowed(
    content_type: str | None,
    *,
    allowed: frozenset[str] | None = None,
    denied: frozenset[str] | None = None,
) -> bool:
    """Allow-list wins only if not on the deny-list. Missing/empty type is
    rejected (we never store an unclassified blob)."""
    if not content_type:
        return False
    ct = content_type.split(";")[0].strip().lower()
    deny = denied if denied is not None else DENY_CONTENT_TYPES
    if ct in {d.lower() for d in deny}:
        return False
    allow = allowed if allowed is not None else DEFAULT_ALLOWED_CONTENT_TYPES
    return ct in {a.lower() for a in allow}


def is_size_allowed(size_bytes: int | None, *, max_bytes: int | None = None) -> bool:
    """A declared size must be a positive int within the ceiling."""
    if size_bytes is None or size_bytes <= 0:
        return False
    ceiling = max_bytes if max_bytes is not None else DEFAULT_MAX_SIZE_BYTES
    return size_bytes <= ceiling


#: entity_type values a document may be attached to (constrained — no
#: unrestricted polymorphism). Maps to the parent's scoped service loader.
DOCUMENT_ENTITY_TYPES: frozenset[str] = frozenset(
    {"account", "contact", "lead", "opportunity"}
)

# --- Labels: category (fixed list) + tags (normalised free-text) -------------
#
# Category is stored as a lowercase key validated against this list (a plain
# String column, NOT a DB enum — so the list can evolve without a migration).
# The UI renders friendly labels. `None` = uncategorised.
#: Curated SUGGESTIONS, not a closed vocabulary (see `is_category_allowed`).
#: Covers the deal-side artefacts plus the evidence a lead actually converts
#: on — an RFP/RFI, a requirements doc, a budget or email approval — which
#: previously all collapsed into "other".
DOCUMENT_CATEGORIES: tuple[str, ...] = (
    "rfp_rfi",
    "requirements",
    "proposal",
    "quote",
    "budget_approval",
    "email_approval",
    "meeting_notes",
    "case_study",
    "nda",
    "sow",
    "contract",
    "invoice",
    "presentation",
    "report",
    "other",
)

_MAX_TAGS = 10
_MAX_TAG_LEN = 32
_TAG_WS = re.compile(r"\s+")


#: A category key: lowercase slug, digits/underscore/hyphen, bounded length.
#: Shape only — see `is_category_allowed` for why membership is not enforced.
_MAX_CATEGORY_LEN = 32
_CATEGORY_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize_category(raw: str | None) -> str | None:
    """Fold a user-typed document type into a stable key.

    Trim → collapse whitespace → lowercase → spaces to underscores → bound
    length. Same discipline as `normalize_tags`, and for the same reason: so
    "Budget Approval", "budget approval" and "BUDGET  APPROVAL" cannot split
    one type into three and quietly break filtering. Returns None for empty.
    """
    if raw is None:
        return None
    # Any run of non-alphanumerics (spaces, slashes, punctuation) collapses to
    # a single underscore, so "RFP / RFI" and "RFP-RFI" land on one key rather
    # than producing something the validator would then reject.
    #
    # Deliberately does NOT truncate: an over-long type is REJECTED by
    # `is_category_allowed`, not silently shortened into a different key the
    # user never chose (and would then fail to find by filtering).
    t = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    return t or None


def is_category_allowed(category: str | None) -> bool:
    """None (uncategorised) is allowed; otherwise the key must be well-SHAPED.

    Membership in `DOCUMENT_CATEGORIES` is deliberately NOT required. That
    tuple is the curated suggestion list the UI offers first, not a closed
    vocabulary — real teams need types the shipped list never anticipated
    (an RFP response, a budget approval, a security questionnaire), and
    forcing every one of them into "Other" destroys the filter's value.
    Callers must `normalize_category` first; this validates the result.
    """
    if category is None:
        return True
    return bool(_CATEGORY_KEY.match(category))


def normalize_tags(raw: list[str] | None) -> list[str]:
    """Trim → collapse whitespace → lowercase → drop empties → truncate to
    `_MAX_TAG_LEN` → dedupe (preserving order) → cap at `_MAX_TAGS`.

    Lowercasing + dedupe keeps filtering consistent (no `Signed`/`signed`
    drift) while staying free-text. Deterministic and pure."""
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        t = _TAG_WS.sub(" ", item).strip().lower()[:_MAX_TAG_LEN].strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
        if len(out) >= _MAX_TAGS:
            break
    return out


# --- Who may delete a document ----------------------------------------------
#
# Rule 13 keeps DELETE = soft-delete, manager+ by default. The exception a rep
# actually needs is narrow: "the documents they uploaded". These are the pure
# halves of that decision, here rather than inline in the service so the four
# conditions can be read in one place and tested without a database.

#: A never-completed upload. The uploader's own housekeeping, not a document.
INCOMPLETE_STATUSES: frozenset[str] = frozenset(
    {DocumentStatusValue.PENDING_UPLOAD, DocumentStatusValue.FAILED}
)

#: A "contract"-category document in one of these states is READ as deal
#: evidence elsewhere -- `_has_signed_contract_doc` consumes UPLOADED/READY for
#: the closed-won readiness rung, and the Living Timeline projects READY/
#: ARCHIVED onto the deal. The union is deliberate: the fence has to cover
#: every reading, and deriving it from one of the two lists would un-fence the
#: other the next time that list changed.
CONTRACT_EVIDENCE_STATUSES: frozenset[str] = frozenset(
    {
        DocumentStatusValue.UPLOADED,
        DocumentStatusValue.READY,
        DocumentStatusValue.ARCHIVED,
    }
)

#: The category whose documents a deal reads as evidence of itself.
CONTRACT_CATEGORY = "contract"


def self_delete_refusal(
    *,
    is_uploader: bool,
    role: str,
    is_restricted_partner: bool,
    write_roles: tuple[str, ...],
    category: str | None,
    status: str,
) -> str | None:
    """Why the SELF-delete rule does not cover this deletion, or None if it does.

    A rep may remove a document when all four hold -- each for its own reason:

    1. they uploaded it. Keyed on the uploader, not the owner: the two columns
       are identical today, but if ownership is ever reassigned, "I uploaded
       it" is the fact that should carry the right.
    2. their role may write documents on that record type at all. This is what
       keeps `pre_sales` out of account documents -- you cannot delete on a
       record you may not modify.
    3. they are not a restricted partner. An external partner is region-scoped
       AND account-allow-listed; widening a delete to them is a separate
       decision nobody has taken, so it is refused explicitly rather than
       inherited from sitting inside PIPELINE_WRITE_ROLES.
    4. it is not a complete contract document. A rep removing their own upload
       must not silently unmake a deal's evidence.

    Returning the REASON, not a bool, is the point: the caller surfaces this
    sentence when the manager+ fallback also refuses. A 403 that does not say
    why is how this comes back as a bug report.

    A returned string is never a decision on its own -- manager+ still passes
    through it unchanged, in every case.
    """
    if not is_uploader:
        return (
            "Only the person who uploaded a document can remove it. "
            "A sales manager can remove anyone's."
        )
    if is_restricted_partner:
        return "Partner accounts cannot delete documents."
    if role not in write_roles:
        return (
            "You can't remove a document on a record you can't modify. "
            "A sales manager can."
        )
    if (category or "") == CONTRACT_CATEGORY and status in CONTRACT_EVIDENCE_STATUSES:
        return (
            "A signed contract document is evidence this deal is real, so it "
            "isn't yours to remove once uploaded. A sales manager can."
        )
    return None
