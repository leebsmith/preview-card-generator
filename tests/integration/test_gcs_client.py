"""Offline tests for the real GCS adapter against a faked SDK seam."""

from __future__ import annotations

import logging

import pytest
from google.api_core import exceptions as google_exceptions

from ograph.adapters.gcs import (
    GoogleCloudStorage,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)


class _FakeBlob:
    def __init__(
        self,
        bucket: _FakeBucket,
        name: str,
        *,
        generation: int | None = None,
        size: int | None = None,
        content_type: str = "",
        cache_control: str = "",
        data: bytes = b"",
    ) -> None:
        self.bucket = bucket
        self.name = name
        self.generation = generation
        self.size = size
        self.content_type = content_type
        self.cache_control = cache_control
        self._data = data

    def upload_from_string(
        self,
        data: bytes,
        *,
        content_type: str,
        if_generation_match: int | None = None,
        timeout: float | None = None,
    ) -> None:
        self.bucket.upload_calls.append(
            {
                "key": self.name,
                "data": data,
                "content_type": content_type,
                "cache_control": self.cache_control,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
            }
        )
        if self.bucket.upload_error is not None:
            raise self.bucket.upload_error
        self.bucket._write(
            self.name,
            data,
            content_type=content_type,
            cache_control=self.cache_control,
            if_generation_match=if_generation_match,
        )
        stored = self.bucket.blobs[self.name]
        self.generation = stored.generation
        self.size = stored.size

    def download_as_bytes(
        self,
        *,
        start: int | None = None,
        end: int | None = None,
        if_generation_match: int | None = None,
        timeout: float | None = None,
    ) -> bytes:
        self.bucket.download_calls.append(
            {
                "key": self.name,
                "start": start,
                "end": end,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
            }
        )
        if self.bucket.download_error is not None:
            raise self.bucket.download_error
        stored = self.bucket.blobs.get(self.name)
        if stored is None:
            raise google_exceptions.NotFound("missing")
        if if_generation_match is not None and stored.generation != if_generation_match:
            raise google_exceptions.PreconditionFailed("generation mismatch")
        if start is None and end is None:
            return stored._data
        slice_end = None if end is None else end + 1
        return stored._data[start:slice_end]

    def delete(
        self, *, if_generation_match: int | None = None, timeout: float | None = None
    ) -> None:
        self.bucket.delete_calls.append(
            {
                "key": self.name,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
            }
        )
        if self.bucket.delete_error is not None:
            raise self.bucket.delete_error
        self.bucket._delete(self.name, if_generation_match=if_generation_match)

    def patch(
        self,
        *,
        if_generation_match: int | None = None,
        timeout: float | None = None,
    ) -> None:
        self.bucket.patch_calls.append(
            {
                "key": self.name,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
            }
        )
        stored = self.bucket.blobs.get(self.name)
        if stored is None:
            raise google_exceptions.NotFound("missing")
        if if_generation_match is not None and stored.generation != if_generation_match:
            raise google_exceptions.PreconditionFailed("generation mismatch")
        stored.content_type = self.content_type
        stored.cache_control = self.cache_control


class _FakeBucket:
    def __init__(self) -> None:
        self.blobs: dict[str, _FakeBlob] = {}
        self._next_generation = 10
        self.upload_calls: list[dict] = []
        self.download_calls: list[dict] = []
        self.delete_calls: list[dict] = []
        self.copy_calls: list[dict] = []
        self.list_calls: list[dict] = []
        self.patch_calls: list[dict] = []
        self.get_blob_error: Exception | None = None
        self.upload_error: Exception | None = None
        self.download_error: Exception | None = None
        self.delete_error: Exception | None = None
        self.list_error: Exception | None = None
        self.copy_error: Exception | None = None
        self.list_blobs_override: list[_FakeBlob] | None = None

    def seed(
        self,
        key: str,
        data: bytes = b"data",
        *,
        content_type: str = "text/plain",
        cache_control: str = "cc",
        generation: int | None = None,
        size: int | None = None,
    ) -> _FakeBlob:
        if generation is None:
            generation = self._next_generation
            self._next_generation += 1
        blob = _FakeBlob(
            self,
            key,
            generation=generation,
            size=len(data) if size is None else size,
            content_type=content_type,
            cache_control=cache_control,
            data=data,
        )
        self.blobs[key] = blob
        return blob

    def get_blob(self, key: str, *, timeout: float | None = None) -> _FakeBlob | None:
        del timeout
        if self.get_blob_error is not None:
            raise self.get_blob_error
        return self.blobs.get(key)

    def blob(self, key: str) -> _FakeBlob:
        return _FakeBlob(self, key)

    def _next_gen(self) -> int:
        generation = self._next_generation
        self._next_generation += 1
        return generation

    def _write(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
        if_generation_match: int | None,
    ) -> None:
        existing = self.blobs.get(key)
        if if_generation_match is not None:
            if if_generation_match == 0 and existing is not None:
                raise google_exceptions.PreconditionFailed("already exists")
            if if_generation_match != 0 and (
                existing is None or existing.generation != if_generation_match
            ):
                raise google_exceptions.PreconditionFailed("generation mismatch")
        self.blobs[key] = _FakeBlob(
            self,
            key,
            generation=self._next_gen(),
            size=len(data),
            content_type=content_type,
            cache_control=cache_control,
            data=bytes(data),
        )

    def _delete(self, key: str, *, if_generation_match: int | None) -> None:
        existing = self.blobs.get(key)
        if existing is None:
            raise google_exceptions.NotFound("missing")
        if if_generation_match is not None and existing.generation != if_generation_match:
            raise google_exceptions.PreconditionFailed("generation mismatch")
        del self.blobs[key]

    def copy_blob(
        self,
        source_blob: _FakeBlob,
        destination_bucket: _FakeBucket,
        *,
        new_name: str,
        if_source_generation_match: int | None = None,
        if_generation_match: int | None = None,
        timeout: float | None = None,
    ) -> _FakeBlob:
        self.copy_calls.append(
            {
                "source": source_blob.name,
                "new_name": new_name,
                "if_source_generation_match": if_source_generation_match,
                "if_generation_match": if_generation_match,
                "timeout": timeout,
            }
        )
        if self.copy_error is not None:
            raise self.copy_error
        source = self.blobs.get(source_blob.name)
        if source is None:
            raise google_exceptions.NotFound("missing source")
        if (
            if_source_generation_match is not None
            and source.generation != if_source_generation_match
        ):
            raise google_exceptions.PreconditionFailed("source generation mismatch")
        existing = destination_bucket.blobs.get(new_name)
        if if_generation_match is not None:
            if if_generation_match == 0 and existing is not None:
                raise google_exceptions.PreconditionFailed("destination exists")
            if if_generation_match != 0 and (
                existing is None or existing.generation != if_generation_match
            ):
                raise google_exceptions.PreconditionFailed("destination generation mismatch")
        copied = destination_bucket.seed(
            new_name,
            source._data,
            content_type=source.content_type,
            cache_control=source.cache_control,
        )
        return copied

    def list_blobs(self, *, prefix: str, timeout: float | None = None):
        self.list_calls.append({"prefix": prefix, "timeout": timeout})
        if self.list_error is not None:
            raise self.list_error
        if self.list_blobs_override is not None:
            return self.list_blobs_override

        def _iterate():
            yield from list(self.blobs.values())[:1]
            yield from list(self.blobs.values())[1:]

        return _iterate()


def test_head_read_and_metadata_conversion() -> None:
    bucket = _FakeBucket()
    bucket.seed("k", b"abc", content_type="text/plain", cache_control="cc", generation=12)
    client = GoogleCloudStorage(bucket, timeout_seconds=4.5)
    info = client.head("k")
    assert info is not None
    assert info.key == "k"
    assert info.generation == 12
    assert info.size == 3
    assert info.content_type == "text/plain"
    assert info.cache_control == "cc"
    assert client.head("missing") is None
    data, read_info = client.read("k")
    assert data == b"abc"
    assert read_info == info
    assert bucket.download_calls[-1] == {
        "key": "k",
        "start": None,
        "end": None,
        "if_generation_match": 12,
        "timeout": 4.5,
    }
    with pytest.raises(StorageNotFound):
        client.read("missing")

    bucket.seed("weird", b"", generation="7", size=None, content_type="", cache_control="")
    weird = client.head("weird")
    assert weird is not None
    assert weird.generation == 7
    assert weird.size == 0


def test_write_sets_exact_metadata_preconditions_and_maps_errors() -> None:
    bucket = _FakeBucket()
    client = GoogleCloudStorage(bucket, timeout_seconds=2.0)
    info = client.write(
        "alice/_staging/a.pdf",
        b"pdf",
        content_type="application/pdf",
        cache_control="public, max-age=60",
        if_generation_match=0,
    )
    assert info.key == "alice/_staging/a.pdf"
    assert info.size == 3
    assert info.content_type == "application/pdf"
    assert info.cache_control == "public, max-age=60"
    call = bucket.upload_calls[-1]
    assert call["content_type"] == "application/pdf"
    assert call["cache_control"] == "public, max-age=60"
    assert call["if_generation_match"] == 0
    assert call["timeout"] == 2.0
    with pytest.raises(StoragePreconditionFailed):
        client.write(
            "alice/_staging/a.pdf",
            b"other",
            content_type="application/pdf",
            cache_control="cc",
            if_generation_match=0,
        )
    bucket.upload_error = google_exceptions.Forbidden("credential super-secret-token")
    with pytest.raises(StorageError) as excinfo:
        client.write(
            "alice/_staging/b.pdf",
            b"pdf",
            content_type="application/pdf",
            cache_control="cc",
            if_generation_match=0,
        )
    assert "super-secret-token" not in str(excinfo.value)


def test_copy_forwards_preconditions_and_preserves_metadata() -> None:
    bucket = _FakeBucket()
    source = bucket.seed(
        "alice/_staging/a.pdf",
        b"pdf",
        content_type="application/octet-stream",
        cache_control="old-cc",
        generation=44,
    )
    client = GoogleCloudStorage(bucket, timeout_seconds=3.0)
    copied = client.copy(
        "alice/_staging/a.pdf",
        "alice/content/a.pdf",
        content_type="application/pdf",
        cache_control="public, max-age=60",
        if_source_generation_match=source.generation,
        if_generation_match=0,
    )
    assert copied.content_type == "application/pdf"
    assert copied.cache_control == "public, max-age=60"
    assert copied.size == 3
    assert bucket.copy_calls[-1] == {
        "source": "alice/_staging/a.pdf",
        "new_name": "alice/content/a.pdf",
        "if_source_generation_match": 44,
        "if_generation_match": 0,
        "timeout": 3.0,
    }
    assert bucket.patch_calls and bucket.patch_calls[-1]["timeout"] == 3.0
    assert bucket.patch_calls[-1]["if_generation_match"] == copied.generation
    stored = bucket.blobs["alice/content/a.pdf"]
    assert stored._data == b"pdf"
    assert stored.content_type == "application/pdf"
    assert stored.cache_control == "public, max-age=60"
    with pytest.raises(StoragePreconditionFailed):
        client.copy(
            "alice/_staging/a.pdf",
            "alice/content/b.pdf",
            content_type="application/pdf",
            cache_control="cc",
            if_source_generation_match=45,
            if_generation_match=0,
        )
    with pytest.raises(StoragePreconditionFailed):
        client.copy(
            "alice/_staging/a.pdf",
            "alice/content/a.pdf",
            content_type="application/pdf",
            cache_control="cc",
            if_source_generation_match=44,
            if_generation_match=0,
        )
    with pytest.raises(StorageNotFound):
        client.copy(
            "alice/_staging/missing.pdf",
            "alice/content/missing.pdf",
            content_type="application/pdf",
            cache_control="cc",
            if_source_generation_match=1,
            if_generation_match=0,
        )


def test_delete_preconditions_and_mapping() -> None:
    bucket = _FakeBucket()
    info = bucket.seed("alice/cards/a.html", b"html")
    client = GoogleCloudStorage(bucket, timeout_seconds=1.5)
    with pytest.raises(StoragePreconditionFailed):
        client.delete("alice/cards/a.html", if_generation_match=info.generation + 1)
    with pytest.raises(StorageNotFound):
        client.delete("alice/cards/missing.html")
    client.delete("alice/cards/a.html", if_generation_match=info.generation)
    assert bucket.delete_calls[-1] == {
        "key": "alice/cards/a.html",
        "if_generation_match": info.generation,
        "timeout": 1.5,
    }
    assert "alice/cards/a.html" not in bucket.blobs
    bucket.delete_error = google_exceptions.InternalServerError("raw payload secret")
    with pytest.raises(StorageError) as excinfo:
        client.delete("alice/cards/a.html")
    assert "raw payload secret" not in str(excinfo.value)


def test_list_consumes_pages_filters_trailing_slash_prefix_and_sorts() -> None:
    bucket = _FakeBucket()
    bucket.seed("alice/cards/b.html", generation=2, size=20)
    bucket.seed("alice/cards/a.html", generation=1, size=10)
    bucket.seed("alice-2/cards/x.html", generation=3, size=30)
    client = GoogleCloudStorage(bucket, timeout_seconds=6.0)
    infos = client.list("alice/cards/")
    assert [info.key for info in infos] == ["alice/cards/a.html", "alice/cards/b.html"]
    assert [info.generation for info in infos] == [1, 2]
    assert bucket.list_calls[-1] == {"prefix": "alice/cards/", "timeout": 6.0}
    bucket.list_error = google_exceptions.Forbidden("bearer token secret")
    with pytest.raises(StorageError) as excinfo:
        client.list("alice/cards/")
    assert "bearer token secret" not in str(excinfo.value)


def test_head_maps_404_and_sanitizes_sdk_errors(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="ograph")
    bucket = _FakeBucket()
    client = GoogleCloudStorage(bucket)
    bucket.get_blob_error = google_exceptions.NotFound("missing key")
    assert client.head("k") is None
    bucket.get_blob_error = google_exceptions.Forbidden("signed-url-secret")
    with pytest.raises(StorageError) as excinfo:
        client.head("k")
    assert "signed-url-secret" not in str(excinfo.value)
    assert "signed-url-secret" not in caplog.text
    assert "Forbidden" in caplog.text


def test_from_settings_uses_adc_client_and_bucket(monkeypatch) -> None:
    import google.cloud.storage as storage_module

    bucket = _FakeBucket()
    calls: list[dict] = []

    class FakeClient:
        def __init__(self, *, project: str) -> None:
            calls.append({"project": project})

        def bucket(self, name: str) -> _FakeBucket:
            calls.append({"bucket": name})
            return bucket

    monkeypatch.setattr(storage_module, "Client", FakeClient)
    client = GoogleCloudStorage.from_settings("proj", "ograph.blog", timeout_seconds=8.0)
    assert calls == [{"project": "proj"}, {"bucket": "ograph.blog"}]
    assert client.list("nothing/") == []


def test_read_prefix_uses_generation_guarded_range_and_maps_errors() -> None:
    bucket = _FakeBucket()
    bucket.seed("k", b"abcdefghij", generation=15)
    client = GoogleCloudStorage(bucket, timeout_seconds=4.5)

    data, info = client.read_prefix("k", 4)
    assert data == b"abcd"
    assert info.key == "k"
    assert info.generation == 15
    assert bucket.download_calls[-1] == {
        "key": "k",
        "start": 0,
        "end": 3,
        "if_generation_match": 15,
        "timeout": 4.5,
    }
    assert client.read_prefix("k", 100)[0] == b"abcdefghij"

    with pytest.raises(StorageNotFound):
        client.read_prefix("missing", 4)
    with pytest.raises(ValueError):
        client.read_prefix("k", 0)

    bucket.download_error = google_exceptions.Forbidden("prefix-secret")
    with pytest.raises(StorageError) as excinfo:
        client.read_prefix("k", 4)
    assert "prefix-secret" not in str(excinfo.value)
