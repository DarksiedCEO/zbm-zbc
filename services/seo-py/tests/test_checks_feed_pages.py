"""The feed-pages check end to end: registered sites only, nothing unread reads as equal."""

from __future__ import annotations

import pytest

from checks_support import feed_pair, found, opened, report, run, supplied

KIND = "feed-pages"


@pytest.fixture
def o(hd):
    return opened(hd)


def body(*pairs, **over) -> dict:
    return supplied(pairs=list(pairs), **over)


def test_pairs_are_equal_different_or_not_compared(o):
    got = o.ok(run(o, KIND, body(
        feed_pair("same"), feed_pair("dear", page={"price_texts": ["$24.00"]}), feed_pair("gone", captured=False),
        feed_pair("two", page={"price_texts": ["$19.99", "$35.00"]}))), 201)
    assert found(got) == {"dear": "feed_differs", "gone": "not_compared", "two": "not_compared"}
    dear = next(f for f in got["result"]["findings"] if f["ref"] == "dear")
    assert list(dear["detail"]["differs"]) == ["price"] and "24" in dear["detail"]["differs"]["price"]
    assert (got["result"]["outcome"], got["result"]["judged"]) == ("PARTIAL", 2)
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "The feed does not match the page" in doc and "multiple prices" in doc


@pytest.mark.parametrize("pair", [feed_pair("p", feed={"link": "https://globex.test/x"}),
                                  feed_pair("p", page={"url": "https://globex.test/x"}),
                                  feed_pair("p", feed={"link": "https://[broken"})])
def test_a_page_on_another_site_is_refused(o, pair):
    o.refused(run(o, KIND, body(pair)), 403, "DOMAIN_NOT_AUTHORIZED")


def test_a_capture_from_another_day_and_a_twin_are_refused(o):
    old = feed_pair("p") | {"checked_at": "2026-09-01T10:00:00Z"}
    o.refused(run(o, KIND, body(old)), 422, "CHECK_INPUT_INVALID")
    o.refused(run(o, KIND, body(feed_pair("p"), feed_pair("p"))), 422, "CHECK_INPUT_INVALID")


def test_page_text_is_kept_only_as_a_short_extract(o):
    got = o.ok(run(o, KIND, body(feed_pair("p", page={"title": "Another thing " * 100}))), 201)
    shown = got["result"]["findings"][0]["detail"]
    assert "title" in shown["differs"] | shown["not_known"]
    assert max(len(v) for v in shown["differs"].values()) <= 300
