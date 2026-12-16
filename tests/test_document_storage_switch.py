"""The document storage switch — provider selection is config-driven.

Verifies `resolved_document_provider` (explicit DOCUMENT_STORAGE_PROVIDER wins;
deprecated AZURE_BLOB_DEV_MODE honoured for back-compat) and that the factory
hands back the matching provider type. No network/Azure — 'azure'/'azurite'
just construct the provider object (SDK is imported lazily per call).
"""

from __future__ import annotations

import pytest

from src.core.config import Settings
from src.services.storage import factory
from src.services.storage.azure_blob import AzureBlobStorageProvider
from src.services.storage.fake import InMemoryStorageProvider


def _settings(**kw):
    # Pin Azure inputs empty by default so ambient env (a developer's exported
    # AZURE_STORAGE_CONNECTION_STRING) can't leak into the resolver under test.
    base = dict(
        DATABASE_URL="x", DATABASE_URL_SYNC="x", JWT_SECRET_KEY="k" * 32,
        AZURE_STORAGE_CONNECTION_STRING="", AZURE_STORAGE_ACCOUNT_URL="",
        DOCUMENT_STORAGE_PROVIDER="memory", AZURE_BLOB_DEV_MODE=True,
    )
    base.update(kw)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kw,expected",
    [
        ({"DOCUMENT_STORAGE_PROVIDER": "azure"}, "azure"),
        ({"DOCUMENT_STORAGE_PROVIDER": "azurite"}, "azurite"),
        ({"DOCUMENT_STORAGE_PROVIDER": "memory"}, "memory"),
        ({"AZURE_BLOB_DEV_MODE": False, "AZURE_STORAGE_CONNECTION_STRING": "c"}, "azurite"),
        ({"AZURE_BLOB_DEV_MODE": False}, "azure"),
        ({}, "memory"),
    ],
)
def test_resolved_provider(kw, expected):
    assert _settings(**kw).resolved_document_provider == expected


def test_factory_memory(monkeypatch):
    factory._in_memory_singleton.cache_clear()
    monkeypatch.setattr(factory, "get_settings", lambda: _settings())
    assert isinstance(factory.get_storage_provider(), InMemoryStorageProvider)


def test_factory_azurite(monkeypatch):
    monkeypatch.setattr(
        factory, "get_settings",
        lambda: _settings(DOCUMENT_STORAGE_PROVIDER="azurite",
                          AZURE_STORAGE_CONNECTION_STRING="UseDevelopmentStorage=true"),
    )
    p = factory.get_storage_provider()
    assert isinstance(p, AzureBlobStorageProvider)
    assert p._connection_string  # azurite path carries the conn string


def test_factory_azure_uses_account_url_not_key(monkeypatch):
    monkeypatch.setattr(
        factory, "get_settings",
        lambda: _settings(DOCUMENT_STORAGE_PROVIDER="azure",
                          AZURE_STORAGE_ACCOUNT_URL="https://acct.blob.core.windows.net"),
    )
    p = factory.get_storage_provider()
    assert isinstance(p, AzureBlobStorageProvider)
    # Enterprise-grade: the managed-identity path carries NO connection string.
    assert not p._connection_string
    assert p._account_url.endswith("blob.core.windows.net")


# ── Which providers a BROWSER can upload to ─────────────────────────────────
#
# Uploads are direct-to-blob: the browser PUTs the bytes to the grant URL
# itself. The in-memory double's URL is a placeholder that resolves nowhere, so
# handing it to a browser produces a DNS failure the user reads as "Network
# error during upload" -- which is what dev/UAT did for every document, because
# it ships no DOCUMENT_STORAGE_PROVIDER and falls to the `memory` default.
#
# `routers/documents.py` refuses on this flag, so these assertions are what
# stand between that guard and a provider that lies about itself. The route
# tests monkeypatch the provider, and so cannot see it.


def test_the_in_memory_double_is_not_browser_uploadable():
    assert InMemoryStorageProvider().supports_browser_upload is False


def test_real_blob_storage_is_browser_uploadable():
    provider = AzureBlobStorageProvider(
        account_url="https://example.blob.core.windows.net"
    )
    assert provider.supports_browser_upload is True


def test_the_port_defaults_to_uploadable():
    """A new provider is real storage unless it says otherwise. Defaulting the
    other way would refuse uploads on any provider that forgot to opt in --
    failing closed on the wrong axis, since the flag describes a fact about the
    URL, not a permission."""
    from src.services.storage.base import StorageProvider

    assert StorageProvider.supports_browser_upload is True


@pytest.mark.parametrize(
    "kw,uploadable",
    [
        ({}, False),                                                   # the default
        ({"DOCUMENT_STORAGE_PROVIDER": "memory"}, False),
        ({"DOCUMENT_STORAGE_PROVIDER": "azurite",
          "AZURE_STORAGE_CONNECTION_STRING": "c"}, True),
        ({"DOCUMENT_STORAGE_PROVIDER": "azure",
          "AZURE_STORAGE_ACCOUNT_URL": "https://x.blob.core.windows.net"}, True),
    ],
)
def test_config_decides_whether_uploads_can_work_at_all(kw, uploadable, monkeypatch):
    """End to end: settings → factory → capability. The first row is the one
    that mattered — an environment that configures nothing gets a provider no
    browser can reach, which is now a refusal instead of a mystery."""
    monkeypatch.setattr(factory, "get_settings", lambda: _settings(**kw))
    factory._in_memory_singleton.cache_clear()
    assert factory.get_storage_provider().supports_browser_upload is uploadable
