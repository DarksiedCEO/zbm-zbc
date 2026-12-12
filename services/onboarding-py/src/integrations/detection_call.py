"""The one onboarding module that may send HTTP to detection-py (ADR 0055, creds-4 redesign #2).

By construction: every other onboarding module is refused an HTTP library, the name of one, reflection and dynamic
import (tests/test_http_boundary.py), so the requests onboarding can send to detection-py are exactly the functions
here. DetectionCall holds its httpx client only inside a closure in __init__ (no attribute holds it) and has no
attribute but one function per route of ROUTES, which must equal onboarding's entry in
docs/security/service-identity-routes.json (TestChokeSurface). There is no function that takes a path.

Each function posts its body as JSON exactly as HttpRevenueRecoveryClient did before this module existed (same
client settings, same request), and returns the status and a way to read the JSON answer. A request that got no HTTP
answer raises DetectionUnreachable carrying only the httpx exception's class name.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import httpx

# (method, route, function name): exactly onboarding's entry in docs/security/service-identity-routes.json.
ROUTES: tuple[tuple[str, str, str], ...] = (
    ("POST", "/agents/abandoned-cart-coverage/detect", "post_agents_abandoned_cart_coverage_detect"),
    ("POST", "/agents/affiliate-coupon-extension/detect", "post_agents_affiliate_coupon_extension_detect"),
    ("POST", "/agents/contract-pricing-term-drift/detect", "post_agents_contract_pricing_term_drift_detect"),
    ("POST", "/agents/cross-channel-attribution/detect", "post_agents_cross_channel_attribution_detect"),
    ("POST", "/agents/discount-misuse/detect", "post_agents_discount_misuse_detect"),
    ("POST", "/agents/platform-integration/detect", "post_agents_platform_integration_detect"),
    ("POST", "/agents/renewal-never-triggered/detect", "post_agents_renewal_never_triggered_detect"),
    ("POST", "/agents/server-side-attribution/detect", "post_agents_server_side_attribution_detect"),
    ("POST", "/correlation/overlaps", "post_correlation_overlaps"),
)


class DetectionUnreachable(Exception):
    """No HTTP answer from detection-py. ``kind`` is the httpx exception's class name, never its text."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class DetectionReply:
    """One answer: its status code and json(), which parses the body when called (as httpx.Response.json does)."""

    __slots__ = ("status_code", "json")

    def __init__(self, status_code: int, json: Callable[[], Any]):
        self.status_code = status_code
        self.json = json


def _bind(send: Callable[[str, dict], DetectionReply], path: str) -> Callable[[dict], DetectionReply]:
    def call(body: dict) -> DetectionReply:
        return send(path, body)
    return call


class DetectionCall:
    """One function per route of ROUTES, as attributes named in ROUTES; nothing else."""

    __slots__ = tuple(name for _method, _path, name in ROUTES)

    def __init__(self, base_url: str, token: str, timeout_s: float = 10.0, transport: Optional[Any] = None):
        client = httpx.Client(
            base_url=base_url.rstrip("/"), headers={"Authorization": f"Bearer {token}"}, timeout=timeout_s,
            transport=transport,
        )

        def send(path: str, body: dict) -> DetectionReply:
            try:
                r = client.post(path, json=body)
            except httpx.HTTPError as exc:
                raise DetectionUnreachable(type(exc).__name__) from None
            return DetectionReply(r.status_code, r.json)

        for _method, path, name in ROUTES:
            object.__setattr__(self, name, _bind(send, path))
