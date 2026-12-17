
from __future__ import annotations

import posixpath
import re
import unicodedata
import uuid


class DocumentStatusValue:
    PENDING_UPLOAD = "pending_upload"
    UPLOADED = "uploaded"
    SCANNING = "scanning"
    READY = "ready"
    QUARANTINED = "quarantined"
    FAILED = "failed"
    ARCHIVED = "archived"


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
        {DocumentStatusValue.PENDING_UPLOAD}
    ),
}


def can_transition(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in _ALLOWED_TRANSITIONS.get(current, frozenset())


_MAX_FILENAME_LEN = 255
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE = re.compile(r"[^A-Za-z0-9._ ()\-\[\]]+")
_DOTS = re.compile(r"\.{2,}")


def sanitize_filename(raw: str) -> str:
    if not raw:
        return "file"
    name = unicodedata.normalize("NFC", raw).strip()
    name = name.replace("\\", "/")
    name = posixpath.basename(name)
    name = _CONTROL_CHARS.sub("", name)
    name = _UNSAFE.sub("_", name)
    name = _DOTS.sub(".", name)
    name = name.strip(" .")
    if not name:
        return "file"
    if len(name) > _MAX_FILENAME_LEN:
        root, ext = posixpath.splitext(name)
        keep = _MAX_FILENAME_LEN - len(ext)
        name = root[: max(1, keep)] + ext
    return name


def generate_object_key(
    *,
    org_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    document_id: uuid.UUID,
    filename: str,
) -> str:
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

DENY_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/x-msdownload",
        "application/x-msdos-program",
        "application/x-sh",
        "application/x-executable",
        "application/vnd.microsoft.portable-executable",
        "text/html",
        "application/xhtml+xml",
    }
)

DEFAULT_MAX_SIZE_BYTES = 100 * 1024 * 1024


def is_content_type_allowed(
    content_type: str | None,
    *,
    allowed: frozenset[str] | None = None,
    denied: frozenset[str] | None = None,
) -> bool:
    if not content_type:
        return False
    ct = content_type.split(";")[0].strip().lower()
    deny = denied if denied is not None else DENY_CONTENT_TYPES
    if ct in {d.lower() for d in deny}:
        return False
    allow = allowed if allowed is not None else DEFAULT_ALLOWED_CONTENT_TYPES
    return ct in {a.lower() for a in allow}


def is_size_allowed(size_bytes: int | None, *, max_bytes: int | None = None) -> bool:
    if size_bytes is None or size_bytes <= 0:
        return False
    ceiling = max_bytes if max_bytes is not None else DEFAULT_MAX_SIZE_BYTES
    return size_bytes <= ceiling


DOCUMENT_ENTITY_TYPES: frozenset[str] = frozenset(
    {"account", "contact", "lead", "opportunity"}
)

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


_MAX_CATEGORY_LEN = 32
_CATEGORY_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def normalize_category(raw: str | None) -> str | None:
    if raw is None:
        return None
    t = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    return t or None


def is_category_allowed(category: str | None) -> bool:
    if category is None:
        return True
    return bool(_CATEGORY_KEY.match(category))


def normalize_tags(raw: list[str] | None) -> list[str]:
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


INCOMPLETE_STATUSES: frozenset[str] = frozenset(
    {DocumentStatusValue.PENDING_UPLOAD, DocumentStatusValue.FAILED}
)

CONTRACT_EVIDENCE_STATUSES: frozenset[str] = frozenset(
    {
        DocumentStatusValue.UPLOADED,
        DocumentStatusValue.READY,
        DocumentStatusValue.ARCHIVED,
    }
)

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
