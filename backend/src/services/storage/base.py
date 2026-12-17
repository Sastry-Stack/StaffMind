
from __future__ import annotations

import abc
from dataclasses import dataclass


class StorageError(Exception):
    pass


class StorageUnavailable(StorageError):
    pass


@dataclass(frozen=True, slots=True)
class UploadGrant:

    url: str
    method: str
    headers: dict[str, str]
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class DownloadGrant:

    url: str
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class ObjectMetadata:
    size_bytes: int
    content_type: str | None
    content_md5_b64: str | None


class StorageProvider(abc.ABC):
    supports_browser_upload: bool = True

    """The port every storage backend implements."""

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
