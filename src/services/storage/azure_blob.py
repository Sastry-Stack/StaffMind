"""Azure Blob Storage provider — the only active provider this release.

Security posture (2026-era, secure by default):
  * Auth prefers Microsoft Entra via DefaultAzureCredential (managed identity /
    workload identity) — NO storage account keys in application config.
  * Uploads/downloads are granted via short-lived **user-delegation SAS**
    (signed with a Key delegated from Entra, not the account key), scoped to a
    SINGLE object with least privilege (write-only for upload, read-only for
    download) and a safe Content-Disposition on download.
  * Containers are private; blobs are never public.
  * A connection string is a DEV-ONLY (Azurite) fallback; when used it issues
    account-key SAS. It must stay empty in production.

The azure-storage-blob / azure-identity SDKs are imported lazily inside methods
so the domain layer and its tests do not require the package to be installed.
All SDK exceptions are translated to the provider-neutral StorageError so no
Azure type escapes this module.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import quote


def _blob_url(base: str, container: str, object_key: str, sas: str) -> str:
    """Build the blob URL with the object key percent-encoded per path segment
    (the SAS is signed over the RAW blob name, but the URL path must be encoded
    — otherwise keys with spaces/unicode produce a malformed, unreachable URL)."""
    path = "/".join(quote(seg, safe="") for seg in object_key.split("/"))
    return f"{base.rstrip('/')}/{quote(container, safe='')}/{path}?{sas}"


#: Guard so dev CORS is configured at most once per process (set_service_
#: properties is account-level and would otherwise run on every upload).
_dev_cors_configured = False


async def _ensure_dev_cors(service) -> None:
    """DEV/Azurite ONLY: set permissive blob-service CORS so the browser can
    PUT direct-to-blob (Azurite ships with no CORS → the preflight 403s).
    Best-effort, once per process. In PROD, CORS is a storage-account setting
    provisioned by infra for the specific app origin (see DEPLOYMENT.md §5a) —
    this code never runs on the managed-identity path."""
    global _dev_cors_configured
    if _dev_cors_configured:
        return
    try:
        from azure.storage.blob import CorsRule

        await service.set_service_properties(
            cors=[CorsRule(
                allowed_origins=["*"],
                allowed_methods=["GET", "PUT", "OPTIONS", "HEAD"],
                allowed_headers=["*"],
                exposed_headers=["*"],
                max_age_in_seconds=3600,
            )]
        )
        _dev_cors_configured = True
    except Exception:
        pass  # dev convenience only — never block an upload on this

from src.services.storage.base import (
    DownloadGrant,
    ObjectMetadata,
    StorageError,
    StorageProvider,
    StorageUnavailable,
    UploadGrant,
)


class AzureBlobStorageProvider(StorageProvider):
    name = "azure_blob"

    def __init__(
        self,
        *,
        account_url: str = "",
        connection_string: str = "",
        default_container: str = "crm-documents",
    ) -> None:
        self._account_url = account_url
        self._connection_string = connection_string
        self._default_container = default_container
        if not account_url and not connection_string:
            raise StorageUnavailable(
                "Azure Blob provider needs either AZURE_STORAGE_ACCOUNT_URL "
                "(Entra/managed-identity) or AZURE_STORAGE_CONNECTION_STRING "
                "(dev/Azurite)."
            )

    # -- SDK client construction (lazy) --
    def _service_client(self):  # - SDK type kept inside module
        try:
            from azure.storage.blob.aio import BlobServiceClient
        except ImportError as exc:  # pragma: no cover - env-dependent
            raise StorageUnavailable(
                "azure-storage-blob is not installed."
            ) from exc
        if self._connection_string:
            return BlobServiceClient.from_connection_string(self._connection_string)
        try:
            from azure.identity.aio import DefaultAzureCredential
        except ImportError as exc:  # pragma: no cover
            raise StorageUnavailable("azure-identity is not installed.") from exc
        return BlobServiceClient(
            account_url=self._account_url, credential=DefaultAzureCredential()
        )

    async def _user_delegation_key(self, service, start, expiry):
        # Only meaningful for Entra auth; connection-string path uses account key.
        return await service.get_user_delegation_key(
            key_start_time=start, key_expiry_time=expiry
        )

    async def initiate_upload(
        self,
        *,
        container: str,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> UploadGrant:
        try:
            from azure.storage.blob import (
                BlobSasPermissions,
                generate_blob_sas,
            )
        except ImportError as exc:  # pragma: no cover
            raise StorageUnavailable("azure-storage-blob is not installed.") from exc

        start = datetime.now(UTC) - timedelta(minutes=5)  # clock skew
        expiry = datetime.now(UTC) + timedelta(seconds=expires_in_seconds)
        # Write-only, single-object, create+write (no read/list/delete).
        perms = BlobSasPermissions(write=True, create=True)

        try:
            service = self._service_client()
            async with service:
                account_name = service.account_name
                if self._connection_string:
                    # DEV/Azurite convenience: ensure the container exists +
                    # permissive CORS so the browser can PUT direct-to-blob.
                    # ONLY on the connection-string path — never for the
                    # managed-identity ('azure') path, where infra provisions
                    # the container and CORS under least privilege.
                    try:
                        await service.create_container(container)
                    except Exception:
                        pass  # already exists / not permitted — ignore in dev
                    await _ensure_dev_cors(service)
                if self._connection_string:
                    # DEV/Azurite: account-key SAS (extracted by the SDK).
                    sas = generate_blob_sas(
                        account_name=account_name,
                        container_name=container,
                        blob_name=object_key,
                        account_key=service.credential.account_key,
                        permission=perms,
                        expiry=expiry,
                        start=start,
                        content_type=content_type,
                    )
                else:
                    udk = await self._user_delegation_key(service, start, expiry)
                    sas = generate_blob_sas(
                        account_name=account_name,
                        container_name=container,
                        blob_name=object_key,
                        user_delegation_key=udk,
                        permission=perms,
                        expiry=expiry,
                        start=start,
                        content_type=content_type,
                    )
                base = self._account_url or service.url
                url = _blob_url(base, container, object_key, sas)
        except StorageError:
            raise
        except Exception as exc:  # translate everything else
            raise StorageUnavailable(f"Azure upload grant failed: {exc}") from exc

        return UploadGrant(
            url=url,
            method="PUT",
            headers={
                "x-ms-blob-type": "BlockBlob",
                "Content-Type": content_type,
            },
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
        try:
            from azure.storage.blob import BlobSasPermissions, generate_blob_sas
        except ImportError as exc:  # pragma: no cover
            raise StorageUnavailable("azure-storage-blob is not installed.") from exc

        start = datetime.now(UTC) - timedelta(minutes=5)
        expiry = datetime.now(UTC) + timedelta(seconds=expires_in_seconds)
        perms = BlobSasPermissions(read=True)
        # Force download (never inline-execute); quote the filename safely.
        safe_name = download_filename.replace('"', "").replace("\r", "").replace(
            "\n", ""
        )
        disposition = f'attachment; filename="{safe_name}"'

        try:
            service = self._service_client()
            async with service:
                account_name = service.account_name
                common = dict(
                    account_name=account_name,
                    container_name=container,
                    blob_name=object_key,
                    permission=perms,
                    expiry=expiry,
                    start=start,
                    content_disposition=disposition,
                    content_type=content_type,
                )
                if self._connection_string:
                    sas = generate_blob_sas(
                        account_key=service.credential.account_key, **common
                    )
                else:
                    udk = await self._user_delegation_key(service, start, expiry)
                    sas = generate_blob_sas(user_delegation_key=udk, **common)
                base = self._account_url or service.url
                url = _blob_url(base, container, object_key, sas)
        except Exception as exc:
            raise StorageUnavailable(f"Azure download grant failed: {exc}") from exc

        return DownloadGrant(url=url, expires_in_seconds=expires_in_seconds)

    async def object_exists(self, *, container: str, object_key: str) -> bool:
        try:
            service = self._service_client()
            async with service:
                blob = service.get_blob_client(container=container, blob=object_key)
                return await blob.exists()
        except Exception as exc:
            raise StorageUnavailable(f"Azure exists check failed: {exc}") from exc

    async def read_metadata(
        self, *, container: str, object_key: str
    ) -> ObjectMetadata:
        try:
            service = self._service_client()
            async with service:
                blob = service.get_blob_client(container=container, blob=object_key)
                props = await blob.get_blob_properties()
        except Exception as exc:
            raise StorageUnavailable(f"Azure metadata read failed: {exc}") from exc
        import base64

        md5 = props.content_settings.content_md5
        return ObjectMetadata(
            size_bytes=props.size,
            content_type=props.content_settings.content_type,
            content_md5_b64=(base64.b64encode(md5).decode("ascii") if md5 else None),
        )

    async def delete_object(self, *, container: str, object_key: str) -> None:
        try:
            service = self._service_client()
            async with service:
                blob = service.get_blob_client(container=container, blob=object_key)
                try:
                    await blob.delete_blob()
                except Exception:  # missing blob → idempotent success
                    if not await blob.exists():
                        return
                    raise
        except StorageUnavailable:
            raise
        except Exception as exc:
            raise StorageUnavailable(f"Azure delete failed: {exc}") from exc
