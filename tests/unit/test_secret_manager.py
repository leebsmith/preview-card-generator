"""Offline tests for Secret Manager adapter normalization and failures."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from ograph.adapters.secret_manager import (
    FakeSecretAccessor,
    GoogleSecretManagerAccessor,
    SecretAccessError,
)


class _FakeClient:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.requests: list[dict] = []

    def access_secret_version(self, *, request: dict, timeout: float):
        self.requests.append({"request": request, "timeout": timeout})
        return SimpleNamespace(payload=SimpleNamespace(data=self.data))


def test_google_accessor_fetches_lazily_and_strips_trailing_newlines() -> None:
    client = _FakeClient(b"token-value\n")
    accessor = GoogleSecretManagerAccessor(
        "proj",
        version="7",
        timeout_seconds=3.5,
        client=client,
    )
    assert client.requests == []
    assert accessor.access_secret("cf-token", version="2") == "token-value"
    assert client.requests == [
        {
            "request": {
                "name": "projects/proj/secrets/cf-token/versions/2",
            },
            "timeout": 3.5,
        }
    ]
    assert accessor.access_secret("cf-token") == "token-value"
    assert client.requests[-1]["request"]["name"] == ("projects/proj/secrets/cf-token/versions/7")


@pytest.mark.parametrize("data", [b"", b"\n\r\n", b"   \n"])
def test_google_accessor_rejects_empty_values(data: bytes) -> None:
    accessor = GoogleSecretManagerAccessor("proj", client=_FakeClient(data))
    with pytest.raises(SecretAccessError):
        accessor.access_secret("cf-token")


def test_google_accessor_rejects_malformed_payload_and_sanitizes_transport_error(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="ograph")

    class MalformedClient:
        def access_secret_version(self, *, request: dict, timeout: float):
            del request, timeout
            return SimpleNamespace(payload=SimpleNamespace(data="text"))

    malformed = GoogleSecretManagerAccessor("proj", client=MalformedClient())
    with pytest.raises(SecretAccessError):
        malformed.access_secret("cf-token")

    invalid_utf8 = GoogleSecretManagerAccessor("proj", client=_FakeClient(b"\xff\xfe"))
    with pytest.raises(SecretAccessError):
        invalid_utf8.access_secret("cf-token")

    class FailingClient:
        def access_secret_version(self, *, request: dict, timeout: float):
            del request, timeout
            raise RuntimeError("token=super-secret-value")

    failing = GoogleSecretManagerAccessor("proj", client=FailingClient())
    with pytest.raises(SecretAccessError) as excinfo:
        failing.access_secret("cf-token")
    assert "super-secret-value" not in str(excinfo.value)
    assert "super-secret-value" not in caplog.text
    assert "RuntimeError" in caplog.text

    with pytest.raises(SecretAccessError):
        GoogleSecretManagerAccessor("proj", client=_FakeClient(b"x")).access_secret("bad/name")
    with pytest.raises(SecretAccessError):
        GoogleSecretManagerAccessor("", client=_FakeClient(b"x")).access_secret("cf-token")


def test_fake_accessor_records_calls_strips_newline_and_fails_closed() -> None:
    fake = FakeSecretAccessor({"cf-token": "abc\n"}, version="4")
    assert fake.access_secret("cf-token") == "abc"
    assert fake.calls == [("cf-token", "4")]
    assert fake.access_secret("cf-token", version="latest") == "abc"
    with pytest.raises(SecretAccessError):
        fake.access_secret("missing")
    empty = FakeSecretAccessor({"empty": " \n"})
    with pytest.raises(SecretAccessError):
        empty.access_secret("empty")
    failing = FakeSecretAccessor({"cf-token": "abc"}, failures_remaining=1)
    with pytest.raises(SecretAccessError):
        failing.access_secret("cf-token")
    assert failing.access_secret("cf-token") == "abc"


def test_google_accessor_resolves_service_client_lazily_on_first_call(monkeypatch) -> None:
    from google.cloud import secretmanager

    created: list[object] = []

    class _FakeServiceClient:
        def __init__(self) -> None:
            created.append(self)

        def access_secret_version(self, *, request: dict, timeout: float):
            del request, timeout
            return SimpleNamespace(payload=SimpleNamespace(data=b"lazy-value\n"))

    monkeypatch.setattr(secretmanager, "SecretManagerServiceClient", _FakeServiceClient)
    accessor = GoogleSecretManagerAccessor("proj")
    assert created == []
    assert accessor.access_secret("cf-token") == "lazy-value"
    assert len(created) == 1
    assert accessor.access_secret("cf-token") == "lazy-value"
    assert len(created) == 1
