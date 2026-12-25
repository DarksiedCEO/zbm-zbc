"""The fake Shopify of these tests, which also counts a shop's orders (``POST /stores/measure`` asks for that)."""

from __future__ import annotations

import json

import httpx

from _store_fakes import FakeShopify, cost


class CountingShopify(FakeShopify):
    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.url.path.endswith("graphql.json") else {}
        shop = request.url.host.removesuffix(".myshopify.com")
        if "ordersCount(" in body.get("query", "") and request.headers.get(
                "x-shopify-access-token") == self.tokens.get(shop):
            count, limit = len(self.shops[shop]), body["variables"]["limit"]
            said = {"count": min(count, limit), "precision": "EXACT" if count < limit else "AT_LEAST"}
            return self.json({"data": {"ordersCount": said}, "extensions": cost()})
        return super().handle(request)
