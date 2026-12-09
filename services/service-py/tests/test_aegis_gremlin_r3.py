"""AEGIS rt-gremlin round 3 (Lane E, pinned 31dfc5c; approved fix round 4): regression tests through the real routes
(the ASGI app behind api._wrap). Fake data only: documentation addresses (RFC 5737), 555-01xx numbers.

- G6 HIGH: a JSON key holding a lone surrogate (valid JSON: a ``\\udc00`` escape) that the forbidden-key scan
  reports ("ip\\udc00" folds to "ip"), or a forbidden key under a surrogate parent, was echoed in the 422 ``loc``;
  the response could not be UTF-8 encoded, the handler raised and the voice route (after the bearer check) and
  /svc/v1/calls/route answered 500. Every error body now goes through ``api.utf8_safe``: the text is escaped,
  the answer is the 422 the same body with a plain key gets.
"""

from __future__ import annotations

import json

import pytest

import api
from helpers import Harness, RecordingAlerts
from ports import Ports

VOICE = api.VOICE_DECISION_PATH
ROUTE = "/svc/v1/calls/route"


@pytest.fixture
def wired(tmp_path):
    ports = Ports.default()
    alerts = ports.alerts = RecordingAlerts()
    return Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports), alerts


def post(h, path: str, obj) -> object:
    headers = {**h.headers("voice_gateway"), "content-type": "application/json"}
    return h.client.post(path, content=json.dumps(obj).encode(), headers=headers)


CASES = [
    ("voice_forbidden_key_with_surrogate", VOICE, {"request_id": "r3-g6", "ip\udc00": "203.0.113.9"}),
    ("voice_surrogate_parent", VOICE, {"request_id": "r3-g6", "\ud800": {"ip": "203.0.113.9"}}),
    ("route_forbidden_key_with_surrogate", ROUTE, {"brand": "zbm", "ip\udc00": "203.0.113.9"}),
    ("route_surrogate_parent", ROUTE, {"brand": "zbm", "\udfff": {"device": "x"}}),
    ("route_unknown_surrogate_key", ROUTE, {"brand": "zbm", "note\udc00": 1}),   # refused by the model: no echo
]
ECHOED = {"voice_forbidden_key_with_surrogate", "voice_surrogate_parent", "route_forbidden_key_with_surrogate",
          "route_surrogate_parent"}


@pytest.mark.parametrize("name,path,obj", CASES, ids=[c[0] for c in CASES])
def test_g6_a_surrogate_key_is_a_422_never_a_500(wired, name, path, obj):
    h, alerts = wired
    r = post(h, path, obj)
    assert r.status_code == 422, (name, r.text)
    body = r.json()
    assert body["errors_total"] >= 1
    text = r.content.decode("utf-8")              # strictly encodable: no lone surrogate went out
    if name in ECHOED:                           # the key is named, escaped
        assert any(esc in text for esc in ("\\udc00", "\\ud800", "\\udfff"))
    assert alerts.sent == []                     # not a voice-shaped call: a plain refusal, nothing paged


def test_g6_the_answer_matches_the_plain_key_answer(wired):
    """The surrogate only changes how the key is written in the loc; the refusal is the one a plain "ip" gets."""
    h, _ = wired
    plain = post(h, ROUTE, {"brand": "zbm", "ip": "203.0.113.9"}).json()
    odd = post(h, ROUTE, {"brand": "zbm", "ip\udc00": "203.0.113.9"}).json()
    assert [d["type"] for d in odd["detail"]] == [d["type"] for d in plain["detail"]] == ["forbidden_field"]
    assert odd["detail"][0]["loc"] == ["body", "ip\\udc00"] and plain["detail"][0]["loc"] == ["body", "ip"]


@pytest.mark.parametrize("value", ["ip\udc00", {"\ud800x": ["a\udfff", 1, None]}, ("t\udc80",), 7, None])
def test_g6_utf8_safe_makes_every_string_encodable(value):
    out = api.utf8_safe(value)
    json.dumps(out, ensure_ascii=False).encode("utf-8")
    if isinstance(value, str):
        assert out == "ip\\udc00"


def test_g6_utf8_safe_leaves_encodable_text_alone():
    obj = {"detail": [{"loc": ["body", "ｉｐ", 0], "msg": "café ☎ 555-0150", "type": "x"}], "errors_total": 1}
    assert api.utf8_safe(obj) == obj
