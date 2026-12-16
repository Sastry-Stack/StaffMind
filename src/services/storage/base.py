"""Storage-provider port — a deliberately small interface.

This is NOT a storage framework. It is the narrow seam that keeps
provider-specific SDK objects (Azure Blob clients, SAS tokens, container
clients) from leaking into the StaffMind domain, routers or UI. The domain service
speaks in these neutral dataclasses; only implementations under this package
import an SDK.

Contract (six operations):
  * initiate_upload      → a short-lived, write-only grant to a single object
  * create_download_access → a short-lived, read-only grant (safe disposition)
  * object_exists        → does the blob physically exist?
  * read_metadata        → size / content-type / md5 as stored
  * delete_object        → remove the blob (idempotent — missing is success)

Completion ("mark READY") is a DOMAIN concern that COMPOSES object_exists +
read_metadata; it is intentionally not a provider method.

Future providers (e.g. SharePoint) implement this SAME interface and reuse the
entire StaffMind document domain, authorization, audit and relationship model.

Providers also declare `supports_browser_upload`. Uploads are direct-to-blob --
the browser PUTs to the grant URL itself -- so a provider whose URL only means
something inside this process (the in-memory double) cannot serve one. The
route checks that flag rather than trusting every deployment to have configured
storage; see `routers/documents.py`.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass


class StorageError(Exception):
    """Provider-neutral storage failure. Implementations translate SDK
    exceptions into this so callers never catch an Azure-specific type."""


class StorageUnavailable(StorageError):
    """The storage backend could not be reached / is misconfigured."""


@dataclass(frozen=True, slots=True)
class UploadGrant:
    """A narrowly-scoped, short-lived authorization for the browser to PUT one
    object directly to storage. `url` already embeds the time-boxed token; it
    is write-only and single-object. Never persisted, never logged."""

    url: str
    method: str                # "PUT"
    headers: dict[str, str]    # required request headers (e.g. blob type)
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class DownloadGrant:
    """A short-lived, read-only authorization to GET one object, with a safe
    Content-Disposition so browsers download (never inline-execute)."""

    url: str
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class ObjectMetadata:
    size_bytes: int
    content_type: str | None
    content_md5_b64: str | None  # Azure exposes MD5, not SHA-256, on properties


class StorageProvider(abc.ABC):
    #: Can a BROWSER PUT to the URL this provider hands out? True for real
    #: object storage. False for the in-memory double, whose URL resolves
    #: nowhere -- serving that to a browser produces a DNS failure that reads
    #: as "network error", blaming the network for a setting nobody made.
    supports_browser_upload: bool = True

    """The port every storage backend implements."""

    #: Stable identifier stored on the Document row (`storage_provider`).
    name: str = "abstract"

    @abc.abstractmethod
    async def initiate_upload(
        self,
        *,
        container: str,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> UploadGrant:
        ...

    @abc.abstractmethod
    async def create_download_access(
        self,
        *,
        container: str,
        object_key: str,
        download_filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> DownloadGrant:
        ...

    @abc.abstractmethod
    async def object_exists(self, *, container: str, object_key: str) -> bool:
        ...

    @abc.abstractmethod
    async def read_metadata(
        self, *, container: str, object_key: str
    ) -> ObjectMetadata:
        ...

    @abc.abstractmethod
    async def delete_object(self, *, container: str, object_key: str) -> None:
        ...
