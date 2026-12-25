"""Offline tests for the Cloudflare purge fake and protocol."""

from __future__ import annotations

import json
import logging

import pytest

from ograph.adapters.cloudflare import (
    CloudflareHttpPurger,
    CloudflarePurgeError,
    FakeCloudflarePurger,
    PurgeHttpResponse,
)
from ograph.adapters.secret_manager import FakeSecretAccessor


def test_fake_purger_records_ordered_urls_and_returns_copy() -> None:
    purger = FakeCloudflarePurger()
    urls = ("https://ograph.blog/alice/cards/a.html", "https://ograph.blog/alice/content/a.pdf")
    purger(urls)
    purger.purge(("https://ograph.blog/alice/_staging/b.pdf",))
    assert purger.purged_urls == [urls, ("https://ograph.blog/alice/_staging/b.pdf",)]
    assert purger.urls() == purger.purged_urls
    assert purger.urls() is not purger.purged_urls


def test_fake_purger_failure_injection_records_attempt_and_expires() -> None:
    purger = FakeCloudflarePurger(failures_remaining=1)
    with pytest.raises(CloudflarePurgeError):
        purger(("https://ograph.blog/alice/card_art/pic.png",))
    assert purger.purged_urls == [("https://ograph.blog/alice/card_art/pic.png",)]
    purger(("https://ograph.blog/alice/card_art/pic2.png",))
    assert len(purger.purged_urls) == 2
    purger.fail_next(2)
    with pytest.raises(CloudflarePurgeError):
        purger(("u1",))
    with pytest.raises(CloudflarePurgeError):
        purger(("u2",))
    purger(("u3",))


class _RecordingTransport:
    def __init__(self, responses=None) -> None:
        self.calls: list[dict] = []
        self.responses = list(responses or [])
        self.error: Exception | None = None

    def __call__(self, url, *, headers, body, timeout):
        self.calls.append(
            {
                "url": url,
                "headers": dict(headers),
                "json": json.loads(body.decode("utf-8")),
                "timeout": timeout,
            }
        )
        if self.error is not None:
            raise self.error
        if self.responses:
            return self.responses.pop(0)
        return PurgeHttpResponse(200, b'{"success": true}')


def test_http_purger_lazy_token_cache_batching_and_request_shape() -> None:
    transport = _RecordingTransport()
    accessor = FakeSecretAccessor({"cf-secret": "bearer-token\n"})
    purger = CloudflareHttpPurger(
        zone_id="zone-secret",
        token_accessor=accessor,
        secret_name="cf-secret",
        secret_version="9",
        timeout_seconds=2.5,
        transport=transport,
    )
    assert accessor.calls == []
    urls = tuple(f"https://ograph.blog/alice/cards/{index}.html" for index in range(65))
    purger(urls)
    assert accessor.calls == [("cf-secret", "9")]
    assert [len(call["json"]["files"]) for call in transport.calls] == [30, 30, 5]
    assert [url for call in transport.calls for url in call["json"]["files"]] == list(urls)
    for call in transport.calls:
        assert call["url"] == ("https://api.cloudflare.com/client/v4/zones/zone-secret/purge_cache")
        assert call["headers"]["Authorization"] == "Bearer bearer-token"
        assert call["timeout"] == 2.5
    purger(("https://ograph.blog/alice/cards/only.html",))
    assert accessor.calls == [("cf-secret", "9")]
    assert len(transport.calls) == 4


def test_http_purger_refreshes_cached_token_once_on_401_or_403() -> None:
    for status in (401, 403):
        transport = _RecordingTransport(
            [
                PurgeHttpResponse(status, b'{"success": false}'),
                PurgeHttpResponse(200, b'{"success": true}'),
            ]
        )
        accessor = FakeSecretAccessor({"cf-secret": "tok"})
        purger = CloudflareHttpPurger(
            zone_id="zone-id",
            token_accessor=accessor,
            secret_name="cf-secret",
            transport=transport,
        )
        purger(("https://ograph.blog/alice/cards/a.html",))
        assert accessor.calls == [("cf-secret", "latest"), ("cf-secret", "latest")]
        assert len(transport.calls) == 2
        assert transport.calls[0]["headers"]["Authorization"] == "Bearer tok"

        transport2 = _RecordingTransport(
            [
                PurgeHttpResponse(status, b'{"success": false}'),
                PurgeHttpResponse(status, b'{"success": false}'),
            ]
        )
        accessor2 = FakeSecretAccessor({"cf-secret": "tok"})
        purger2 = CloudflareHttpPurger(
            zone_id="zone-id",
            token_accessor=accessor2,
            secret_name="cf-secret",
            transport=transport2,
        )
        with pytest.raises(CloudflarePurgeError) as excinfo:
            purger2(("https://ograph.blog/alice/cards/a.html",))
        assert accessor2.calls == [("cf-secret", "latest"), ("cf-secret", "latest")]
        assert len(transport2.calls) == 2
        assert "zone-id" not in str(excinfo.value)
        assert "tok" not in str(excinfo.value)


def test_http_purger_error_redaction_and_response_validation(caplog) -> None:
    caplog.set_level(logging.WARNING, logger="ograph")
    transport = _RecordingTransport([PurgeHttpResponse(200, b'{"success": false}')])
    purger = CloudflareHttpPurger(
        zone_id="zone-secret",
        token_accessor=FakeSecretAccessor({"cf": "super-token"}),
        secret_name="cf",
        transport=transport,
    )
    with pytest.raises(CloudflarePurgeError) as excinfo:
        purger(("https://ograph.blog/alice/cards/a.html",))
    message = str(excinfo.value)
    assert "zone-secret" not in message
    assert "super-token" not in message
    assert "ograph.blog" not in message

    invalid_json = _RecordingTransport([PurgeHttpResponse(200, b"not-json")])
    purger_invalid = CloudflareHttpPurger(
        zone_id="zone-secret",
        token_accessor=FakeSecretAccessor({"cf": "super-token"}),
        secret_name="cf",
        transport=invalid_json,
    )
    with pytest.raises(CloudflarePurgeError):
        purger_invalid(("https://ograph.blog/alice/cards/a.html",))

    server_error = _RecordingTransport([PurgeHttpResponse(503, b'{"error": "zone-secret"}')])
    purger_server = CloudflareHttpPurger(
        zone_id="zone-secret",
        token_accessor=FakeSecretAccessor({"cf": "super-token"}),
        secret_name="cf",
        transport=server_error,
    )
    with pytest.raises(CloudflarePurgeError) as server_exc:
        purger_server(("https://ograph.blog/alice/cards/a.html",))
    assert "zone-secret" not in str(server_exc.value)
    assert "super-token" not in str(server_exc.value)
    assert "503" in str(server_exc.value)

    transport_error = _RecordingTransport()
    transport_error.error = RuntimeError(
        "https://api.cloudflare.com/client/v4/zones/zone-secret/purge_cache Bearer super-token"
    )
    purger_transport = CloudflareHttpPurger(
        zone_id="zone-secret",
        token_accessor=FakeSecretAccessor({"cf": "super-token"}),
        secret_name="cf",
        transport=transport_error,
    )
    with pytest.raises(CloudflarePurgeError) as transport_exc:
        purger_transport(("https://ograph.blog/alice/cards/a.html",))
    message = str(transport_exc.value)
    assert "zone-secret" not in message
    assert "super-token" not in message
    assert "cloudflare.com" not in message
    assert "zone-secret" not in caplog.text
    assert "super-token" not in caplog.text
    assert "cloudflare.com" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_http_purger_empty_urls_and_credential_failures() -> None:
    transport = _RecordingTransport()
    accessor = FakeSecretAccessor({"cf": "tok"})
    purger = CloudflareHttpPurger(
        zone_id="zone-id",
        token_accessor=accessor,
        secret_name="cf",
        transport=transport,
    )
    purger(())
    assert accessor.calls == []
    assert transport.calls == []

    failing = FakeSecretAccessor({"cf": "tok"}, failures_remaining=1)
    purger_fail = CloudflareHttpPurger(
        zone_id="zone-id",
        token_accessor=failing,
        secret_name="cf",
        transport=transport,
    )
    with pytest.raises(CloudflarePurgeError) as excinfo:
        purger_fail(("https://ograph.blog/alice/cards/a.html",))
    assert "tok" not in str(excinfo.value)
    assert "zone-id" not in str(excinfo.value)

    with pytest.raises(ValueError):
        CloudflareHttpPurger(
            zone_id="zone-id",
            token_accessor=accessor,
            secret_name="cf",
            batch_size=31,
        )
