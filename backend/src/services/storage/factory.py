
from __future__ import annotations

from functools import lru_cache

from src.core.config import get_settings
from src.services.storage.base import StorageProvider


@lru_cache(maxsize=1)
def _in_memory_singleton() -> StorageProvider:
    from src.services.storage.fake import InMemoryStorageProvider

    return InMemoryStorageProvider()


def get_storage_provider() -> StorageProvider:
    settings = get_settings()
    provider = settings.resolved_document_provider
    if provider == "memory":
        return _in_memory_singleton()

    from src.services.storage.azure_blob import AzureBlobStorageProvider

    if provider == "azurite":
        return AzureBlobStorageProvider(
            connection_string=settings.AZURE_STORAGE_CONNECTION_STRING,
            account_url=settings.AZURE_STORAGE_ACCOUNT_URL,
            default_container=settings.AZURE_STORAGE_CONTAINER,
        )
    return AzureBlobStorageProvider(
        account_url=settings.AZURE_STORAGE_ACCOUNT_URL,
        default_container=settings.AZURE_STORAGE_CONTAINER,
    )
