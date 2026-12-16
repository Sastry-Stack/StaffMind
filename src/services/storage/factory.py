"""Storage-provider factory — one place that reads config and hands back a
StorageProvider. Callers depend on the PORT, never on a concrete provider.

Selection is the single `resolved_document_provider` (DOCUMENT_STORAGE_PROVIDER,
with the deprecated AZURE_BLOB_DEV_MODE honoured for back-compat):
  * memory  → in-memory singleton (no Azure dep; browser PUT not possible).
              A process-wide singleton so a simulated PUT survives between the
              initiate and complete calls within a request/test.
  * azurite → AzureBlobStorageProvider via connection string (local emulator).
  * azure   → AzureBlobStorageProvider via Entra managed/workload identity.

The config validator soft-warns when a non-'azure' provider is used in prod.
"""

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
            # Optional host-reachable base for the SAS URL handed to the browser.
            # The connection string drives the SDK client (internal azurite:10000
            # for CORS/container ops); when this is set it overrides the SAS host
            # so a browser on the host can actually PUT to it (see azure_blob
            # `_account_url or service.url`). Empty ⇒ same as before.
            account_url=settings.AZURE_STORAGE_ACCOUNT_URL,
            default_container=settings.AZURE_STORAGE_CONTAINER,
        )
    # 'azure' — managed/workload identity, no keys.
    return AzureBlobStorageProvider(
        account_url=settings.AZURE_STORAGE_ACCOUNT_URL,
        default_container=settings.AZURE_STORAGE_CONTAINER,
    )
