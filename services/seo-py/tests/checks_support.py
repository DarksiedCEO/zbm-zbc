"""Builders for the checks tests: a real app with one own and two client tenants, everything synthetic."""

from __future__ import annotations

from helpers import Harness, rid

RECORD = {"name": "Owned Example", "street_address": "100 Example Street", "locality": "Example City", "region": "CA",
          "telephone": "202-555-0100", "postal_code": "90001"}


def fields(**over) -> list:
    return [{"field": k, "value": v} for k, v in (RECORD | over).items() if v is not None]


def opened(h: Harness) -> Harness:
    """Checks released by Andre; ``acme`` and ``globex`` are bound clients, each with a full business record."""
    h.ok(h.switch("capability:checks", engaged=False, andre=True))
    for tid in ("acme", "globex"):
        h.tenant(tid, domains=(f"{tid}.test",))
        h.ok(h.post(f"/tenants/{tid}/finance-client", {"request_id": rid(), "finance_client_id": f"fc-{tid}"},
                    andre=True))
        h.ok(h.post(f"/tenants/{tid}/entity", {"request_id": rid(), "fields": [
            {**f, "source": "client_statement", "provenance": "Synthetic", "authority": "first_party"}
            for f in fields()]}, andre=True), 201)
    return h


def supplied(**body) -> dict:
    return {"request_id": rid(), "source": "manual_lookup", "observed_on": "2026-10-08", **body}


def run(h: Harness, kind: str, body: dict, tid: str = "acme", andre: bool = True, caller: str = "dashboard"):
    return h.post(f"/tenants/{tid}/checks/{kind}", body, andre=andre, caller=caller)


def report(h: Harness, ids: list, tid: str = "acme", fmt: str = "markdown", request_id: str | None = None):
    return h.post(f"/tenants/{tid}/check-reports", {"request_id": request_id or rid(), "format": fmt,
                                                     "check_ids": ids}, andre=True)


def found(answer: dict) -> dict:
    """ref -> code."""
    return {f["ref"]: f["code"] for f in answer["result"]["findings"]}


def side(status: str = "open", updated: int | None = None, **over) -> dict:
    return {"status": status, "updated_days_ago": updated, "fields": fields(**over)}


def feed_pair(ref: str, feed: dict | None = None, page: dict | None = None, captured: bool = True) -> dict:
    """A feed item and the page it agrees with; ``captured=False``: there is no page."""
    link = "https://acme.test/products/sweater"
    base = {"url": link, "locale": "en-US", "truncated": False, "title": "Fixture Sweater", "image_url": link + ".jpg",
            "og_image": None, "tax_display": "not_shown", "was_price_text": None, "price_texts": ["$19.99"],
            "availability_text": "In stock", "structured_data": [], "variants": []}
    return {"pair_id": ref, "checked_at": "2026-10-08T10:00:00Z", "page": base | (page or {}) if captured else None,
            "feed_item": {"id": "SKU-ONE", "title": "Fixture Sweater", "price": "19.99 USD", "availability": "in_stock",
                          "image_link": link + ".jpg", "link": link} | (feed or {})}


# one small valid body per kind, for what must hold for every check
SAMPLES = {
    "directory-listings": lambda: supplied(business_open=True, listings=[
        {"listing_id": "yelp", "status": "open", "fields": fields()}]),
    "duplicate-listings": lambda: supplied(pairs=[{"pair_id": "p", "first": side(), "second": side()}]),
    "redirects": lambda: supplied(old_pages=[{"url": "https://acme.test/x", "key": "k"}], new_pages=[], crawl=[
        {"url": "https://acme.test/x", "status": 404}]),
    "review-replies": lambda: supplied(vertical="hvac", reviews=[
        {"review_id": "r", "stars": 5, "text": "Great", "reviewer_reviews": 3, "account_age_days": 400,
         "same_day_new_accounts": 0}]),
    "shopping-feed": lambda: supplied(as_of="2026-10-08T08:00:00Z", target_country="US", currency="USD",
                                      rows=[{"id": "SKU-ONE", "title": "Fixture Sweater"}]),
    "ai-crawlers": lambda: supplied(domain="acme.test", paths=["/"], crawlers=[{"name": "ClaudeBot", "want": "allow"}]),
    "feed-pages": lambda: supplied(pairs=[feed_pair("p", captured=False)]),
    "structured-data": lambda: supplied(pages=[{"page_id": "p", "url": "https://acme.test/", "scripts": ["{}"]}]),
    "question-answers": lambda: supplied(
        timezone="America/Los_Angeles", questions=[{"question_id": "q", "topic": "parking"}],
        sources={k: {"status": "unavailable"} for k in ("gbp", "website", "faq_pack", "reviews")}),
    "profile-posts": lambda: supplied(domain="acme.test", language="en", vertical="hvac", local_time="2026-10-09T10:00",
                                      item_ids=["a"], items=[{"kind": "update", "regulated": "none",
                                                              "details": "We are glad to serve our neighbors."}]),
}
