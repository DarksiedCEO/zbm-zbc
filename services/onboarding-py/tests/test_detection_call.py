"""onboarding's choke point to detection-py (ADR 0055, creds-4 redesign #2) and the client on top of it: the same
requests, errors and messages as before the choke point existed. Fake transports only; nothing leaves the process."""

from __future__ import annotations

import httpx
import pytest

from integrations.detection_call import ROUTES, DetectionCall, DetectionUnreachable
from integrations.revenue_recovery import (CORRELATION_ROUTE, FakeRevenueRecovery, HttpRevenueRecoveryClient,
                                           NotConfiguredRevenueRecovery, RevenueRecoveryError)


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def test_every_route_function_posts_json_with_the_bearer_to_its_route():
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers["authorization"], request.content))
        return httpx.Response(201, json={"ok": True})

    c = DetectionCall("http://det.invalid/", "tok", transport=httpx.MockTransport(answer))
    for method, path, name in ROUTES:
        r = getattr(c, name)({"a": 1})
        assert r.status_code == 201 and r.json() == {"ok": True}
    assert seen == [("POST", p, "Bearer tok", b'{"a":1}') for _m, p, _n in ROUTES]


def test_no_answer_is_detection_unreachable_with_the_class_name_only():
    c = DetectionCall("http://det.invalid", "tok", transport=httpx.MockTransport(_refuse))
    with pytest.raises(DetectionUnreachable) as ei:
        c.post_correlation_overlaps({})
    assert ei.value.kind == "ConnectError" and str(ei.value) == "ConnectError" and ei.value.__cause__ is None


def test_the_choke_point_has_no_attribute_but_its_route_functions():
    c = DetectionCall("http://det.invalid", "tok", transport=httpx.MockTransport(_refuse))
    with pytest.raises(AttributeError):
        c.post  # noqa: B018 - there is no generic sender
    with pytest.raises(AttributeError):
        c.extra = 1


@pytest.mark.parametrize("url,token", [("", "t"), ("http://d", ""), ("", "")])
def test_client_refuses_a_missing_url_or_token(url, token):
    with pytest.raises(ValueError, match="DETECTION_SERVICE_URL and DETECTION_SERVICE_TOKEN"):
        HttpRevenueRecoveryClient(url, token)


def test_client_maps_no_answer_to_the_same_error_as_before():
    c = HttpRevenueRecoveryClient("http://det.invalid", "tok", transport=httpx.MockTransport(_refuse))
    with pytest.raises(RevenueRecoveryError, match=r"^Revenue Recovery unreachable \(ConnectError\)$"):
        c.overlaps([{"finding_id": "f"}])


def test_client_skips_an_empty_kind_and_still_runs_the_next():
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"findings": [{"id": request.url.path}]})

    c = HttpRevenueRecoveryClient("http://det.invalid", "tok", transport=httpx.MockTransport(answer))
    out = c.detect({"orders": [], "subscriptions": [{"id": 1}]})
    assert seen == ["/agents/renewal-never-triggered/detect"] and out == [{"id": seen[0]}]
    assert c.overlaps([]) == {} and seen == ["/agents/renewal-never-triggered/detect"]
    assert CORRELATION_ROUTE == "/correlation/overlaps"


def test_not_configured_and_fake_clients():
    nc = NotConfiguredRevenueRecovery()
    with pytest.raises(RevenueRecoveryError, match="not configured"):
        nc.detect({})
    with pytest.raises(RevenueRecoveryError, match="^Revenue Recovery not configured$"):
        nc.overlaps([])
    f = FakeRevenueRecovery(overlaps={"k": [1]})
    assert f.findings == [] and f.detect({"orders": [1]}) == [] and f.calls == [{"orders": [1]}]
    assert f.overlaps([]) == {"k": [1]}


# PY-D (rt-labyrinth, round 4): the choke point read the module global ROUTES at __init__ time, so rebinding it
# before construction re-aimed an allowlisted function at an off-allowlist route. Rule: the routes (and everything
# else the closure uses: the httpx client class and error, the reply and error types) are frozen at import time;
# rebinding any module attribute afterwards changes nothing that is sent.
def test_rebinding_module_globals_before_construction_changes_nothing():
    from integrations import detection_call as dc
    seen = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={})

    saved = {k: getattr(dc, k) for k in ("ROUTES", "httpx", "DetectionReply", "DetectionUnreachable", "_bind")}
    try:
        dc.ROUTES = (("POST", "/revenue-recovery/recheck", "post_correlation_overlaps"),)
        dc.httpx = None
        dc.DetectionReply = None
        dc._bind = None
        c = dc.DetectionCall("http://det.invalid", "tok", transport=httpx.MockTransport(answer))
        r = c.post_correlation_overlaps({})
    finally:
        for k, v in saved.items():
            setattr(dc, k, v)
    assert seen == ["/correlation/overlaps"] and r.status_code == 200


def test_frozen_routes_cannot_be_changed():
    from integrations import detection_call as dc
    with pytest.raises(TypeError):
        dc.FROZEN_ROUTES["post_correlation_overlaps"] = ("POST", "/revenue-recovery/recheck")
    assert dict(dc.FROZEN_ROUTES) == {n: (m, p) for m, p, n in dc.ROUTES}
