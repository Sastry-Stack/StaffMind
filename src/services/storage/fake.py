"""In-memory storage provider — for tests and local dev without Azure.

Implements the exact StorageProvider contract so the FULL document domain
(lifecycle, idempotency, authorization, org-isolation, completion verification)
is exercised for real against Postgres, with storage simulated in-process.
This is a genuine implementation of the port, not a mock patched over methods —
so the tests that use it test the real service code path.

The browser's direct PUT is simulated with `put()` (test/dev helper): a test
calls initiate_upload, then put() to place bytes, then the service's completion
verifies existence + size against this store — exactly as a real upload would.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass

from src.services.storage.base import (
    DownloadGrant,
    ObjectMetadata,
    StorageError,
    StorageProvider,
    UploadGrant,
)


@dataclass
class _StoredObject:
    data: bytes
    content_type: str


class InMemoryStorageProvider(StorageProvider):
    name = "azure_blob"  # masquerades as the configured provider id in dev

    #: A TEST double. Its grant URL is a placeholder that resolves nowhere,
    #: so it must never reach a browser: the document route refuses the upload
    #: instead of letting the PUT fail as an unexplained network error. Tests
    #: drive the service directly and simulate the PUT with `put()` below,
    #: which is why that seam is safe to close at the route.
    supports_browser_upload = False

    def __init__(self, *, base_url: str = "https://fake.blob.local") -> None:
        self._objects: dict[tuple[str, str], _StoredObject] = {}
        self._base_url = base_url

    # --- test/dev helper: simulate the browser's direct PUT ---
    def put(
        self, *, container: str, object_key: str, data: bytes, content_type: str
    ) -> None:
        self._objects[(container, object_key)] = _StoredObject(
            data=data, content_type=content_type
        )

    # --- StorageProvider contract ---
    async def initiate_upload(
        self,
        *,
        container: str,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> UploadGrant:
        # No token leakage: the grant URL is opaque and single-object.
        url = f"{self._base_url}/{container}/{object_key}?sig=fake-upload-sas"
        return UploadGrant(
            url=url,
            method="PUT",
            headers={"x-ms-blob-type": "BlockBlob"},
            expires_in_seconds=expires_in_seconds,
        )

    async def create_download_access(
        self,
        *,
        container: str,
        object_key: str,
        download_filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> DownloadGrant:
        if (container, object_key) not in self._objects:
            raise StorageError("Object not found for download.")
        url = f"{self._base_url}/{container}/{object_key}?sig=fake-download-sas"
        return DownloadGrant(url=url, expires_in_seconds=expires_in_seconds)

    async def object_exists(self, *, container: str, object_key: str) -> bool:
        return (container, object_key) in self._objects

    async def read_metadata(
        self, *, container: str, object_key: str
    ) -> ObjectMetadata:
        obj = self._objects.get((container, object_key))
        if obj is None:
            raise StorageError("Object not found.")
        md5 = base64.b64encode(hashlib.md5(obj.data).digest()).decode("ascii")
        return ObjectMetadata(
            size_bytes=len(obj.data),
            content_type=obj.content_type,
            content_md5_b64=md5,
        )

    async def delete_object(self, *, container: str, object_key: str) -> None:
        # Idempotent — deleting a missing object is success.
        self._objects.pop((container, object_key), None)
