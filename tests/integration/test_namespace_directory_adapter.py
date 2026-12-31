"""Offline tests for the private object-storage namespace directory adapter."""

from __future__ import annotations

import pytest

from ograph.adapters.gcs import InMemoryObjectStorage, StorageError, StoragePreconditionFailed
from ograph.adapters.namespace_directory import (
    NAMESPACE_DIRECTORY_KEY,
    NamespaceDirectoryStorageError,
    ObjectStorageNamespaceDirectory,
)
from ograph.domain.namespace_directory import NamespaceConflictError


def test_directory_adapter_creates_queries_and_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = InMemoryObjectStorage()
    directory = ObjectStorageNamespaceDirectory(storage)
    record = directory.create(slug="alice", owner_sub="sub-alice", created_at=5.0)
    assert record.slug == "alice"
    assert directory.get_by_owner("sub-alice") == record
    assert directory.get_by_slug("alice") == record
    assert directory.get_by_slug("missing") is None
    info = storage.head(NAMESPACE_DIRECTORY_KEY)
    assert info is not None
    assert info.cache_control == "no-store"
    assert directory.delete_by_owner("sub-alice") is True
    assert directory.delete_by_owner("sub-alice") is False
    assert directory.get_by_owner("sub-alice") is None


def test_directory_adapter_rejects_duplicate_slug_and_second_owner_namespace() -> None:
    directory = ObjectStorageNamespaceDirectory(InMemoryObjectStorage())
    directory.create(slug="alice", owner_sub="sub-alice", created_at=1.0)
    with pytest.raises(NamespaceConflictError) as slug_error:
        directory.create(slug="alice", owner_sub="sub-bob", created_at=2.0)
    assert slug_error.value.code == "slug_taken"
    with pytest.raises(NamespaceConflictError) as owner_error:
        directory.create(slug="alice-2", owner_sub="sub-alice", created_at=3.0)
    assert owner_error.value.code == "owner_taken"


def test_directory_adapter_retries_after_precondition_contention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = InMemoryObjectStorage()
    directory = ObjectStorageNamespaceDirectory(storage)
    original_write = storage.write
    calls = {"count": 0}

    def racing_write(key: str, data: bytes, **kwargs: object):
        if calls["count"] == 0:
            calls["count"] += 1
            storage.seed(
                NAMESPACE_DIRECTORY_KEY,
                b'{"schema":1,"namespaces":{"bob":{"owner_sub":"sub-bob","created_at":1}}}',
                content_type="application/json",
                cache_control="no-store",
            )
            raise StoragePreconditionFailed("raced")
        return original_write(key, data, **kwargs)

    monkeypatch.setattr(storage, "write", racing_write)
    record = directory.create(slug="alice", owner_sub="sub-alice", created_at=2.0)
    assert directory.get_by_slug("bob") is not None
    assert directory.get_by_owner("sub-alice") == record


def test_directory_adapter_wraps_storage_failures_as_safe_errors() -> None:
    class BrokenStorage:
        def head(self, key: str):
            raise StorageError("boom")

        def read(self, key: str):
            raise StorageError("boom")

        def write(self, key: str, data: bytes, **kwargs: object):
            raise StorageError("boom")

        def copy(self, *args: object, **kwargs: object):
            raise StorageError("boom")

        def delete(self, key: str, **kwargs: object):
            raise StorageError("boom")

        def list(self, prefix: str):
            raise StorageError("boom")

    directory = ObjectStorageNamespaceDirectory(BrokenStorage())  # type: ignore[arg-type]
    with pytest.raises(NamespaceDirectoryStorageError):
        directory.get_by_owner("sub-alice")
