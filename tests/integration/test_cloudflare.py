"""Offline tests for the Cloudflare purge fake and protocol."""

from __future__ import annotations

import pytest

from ograph.adapters.cloudflare import CloudflarePurgeError, FakeCloudflarePurger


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
