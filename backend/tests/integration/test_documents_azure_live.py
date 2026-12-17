
from __future__ import annotations

import os
import uuid

import pytest

CONN = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not CONN, reason="AZURE_STORAGE_CONNECTION_STRING not set; Azure test skipped."
    ),
]

CONTAINER = os.environ.get("AZURE_STORAGE_CONTAINER", "crm-documents")


async def test_azure_roundtrip_upload_verify_download_delete():
    from src.services.storage.azure_blob import AzureBlobStorageProvider

    provider = AzureBlobStorageProvider(
        connection_string=CONN, default_container=CONTAINER
    )
    key = f"itest/{uuid.uuid4()}/hello.txt"
    payload = b"hello azure blob"

    grant = await provider.initiate_upload(
        container=CONTAINER, object_key=key, content_type="text/plain",
        max_size_bytes=1024, expires_in_seconds=300,
    )
    assert grant.method == "PUT" and "sig=" in grant.url.lower()

    from azure.storage.blob.aio import BlobServiceClient

    async with BlobServiceClient.from_connection_string(CONN) as svc:
        blob = svc.get_blob_client(container=CONTAINER, blob=key)
        await blob.upload_blob(payload, overwrite=True)

    assert await provider.object_exists(container=CONTAINER, object_key=key)
    meta = await provider.read_metadata(container=CONTAINER, object_key=key)
    assert meta.size_bytes == len(payload)

    dl = await provider.create_download_access(
        container=CONTAINER, object_key=key, download_filename="hello.txt",
        content_type="text/plain", expires_in_seconds=120,
    )
    assert "sig=" in dl.url.lower()

    await provider.delete_object(container=CONTAINER, object_key=key)
    assert not await provider.object_exists(container=CONTAINER, object_key=key)
    await provider.delete_object(container=CONTAINER, object_key=key)
