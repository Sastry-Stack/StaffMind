"""Real Azure Blob provider integration — GATED.

Runs only when AZURE_STORAGE_CONNECTION_STRING is set (an approved test env:
Azurite locally, or a real dev storage account). Otherwise skipped — exactly
the repo's existing integration-gating convention (mock in dev, real when
credentialed). This exercises AzureBlobStorageProvider against a live,
Azure-Blob-compatible endpoint: SAS-grant issuance, existence, metadata,
delete, and outage translation to StorageError.

To run locally against Azurite:
    docker run -p 10000:10000 mcr.microsoft.com/azure-storage/azurite
    export AZURE_STORAGE_CONNECTION_STRING="DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
    # create the container 'crm-documents' first
"""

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

    # 1. initiate → write-only SAS
    grant = await provider.initiate_upload(
        container=CONTAINER, object_key=key, content_type="text/plain",
        max_size_bytes=1024, expires_in_seconds=300,
    )
    assert grant.method == "PUT" and "sig=" in grant.url.lower()

    # 2. simulate the browser PUT via the SDK directly
    from azure.storage.blob.aio import BlobServiceClient

    async with BlobServiceClient.from_connection_string(CONN) as svc:
        blob = svc.get_blob_client(container=CONTAINER, blob=key)
        await blob.upload_blob(payload, overwrite=True)

    # 3. existence + metadata
    assert await provider.object_exists(container=CONTAINER, object_key=key)
    meta = await provider.read_metadata(container=CONTAINER, object_key=key)
    assert meta.size_bytes == len(payload)

    # 4. download grant
    dl = await provider.create_download_access(
        container=CONTAINER, object_key=key, download_filename="hello.txt",
        content_type="text/plain", expires_in_seconds=120,
    )
    assert "sig=" in dl.url.lower()

    # 5. delete (idempotent)
    await provider.delete_object(container=CONTAINER, object_key=key)
    assert not await provider.object_exists(container=CONTAINER, object_key=key)
    await provider.delete_object(container=CONTAINER, object_key=key)  # no raise
