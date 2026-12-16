"""Storage-provider package — the narrow seam between the StaffMind document domain
and physical object storage. Import the port + factory from here."""

from src.services.storage.base import (  # noqa: F401
    DownloadGrant,
    ObjectMetadata,
    StorageError,
    StorageProvider,
    StorageUnavailable,
    UploadGrant,
)
from src.services.storage.factory import get_storage_provider  # noqa: F401
