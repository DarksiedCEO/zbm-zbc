"""Lane B fix round 8 (Dec 11 2026): the evidence-ledger client's rules, as behaviour tests (falcon doctrine).

Written against the survivors of remote MUTATION run 48925442050 on 442ff3e (store_connector/ledger.py 0.6984,
88/126, under the 0.80 money bar). Each rule below is a promise the module's docstrings make; each test names the
mutant(s) it kills.

- L1 (C5/C8): an event that fails the contract is refused before any byte leaves (``record`` and ``_check``), one bad
  field is enough, whatever the others are.
- L2 (C5): ``read_events`` refuses a bad ``limit`` / ``after_seq`` (including bools, C1) before any byte leaves; the
  bounds are ledger-rust's 1..10000 and seq >= 0, both ends inclusive.
- L3 (C2): a read retries once on a transport failure only; a non-200, a body that is not JSON, or JSON that is not a
  list is LedgerUnreadable at once (no second request). A record retries once on a transport failure.
- L4 (C3): a try with no time left is not attempted; a body still arriving at or after the deadline is a failed try.
- L5 (C5): unset or unreadable configuration is an ``UnconfiguredLedger`` that refuses both calls; an unset URL never
  opens the token file.
- L6 (C5/C6): the published constants are the enforced ones (SUMMARY_MAX = the contract regex's limit = rr_fix's
  SUMMARY_MAX; READ_PAGE_MAX = ledger-rust MAX_PAGE); the payload digest does not depend on key order; reprs carry
  no token.

Fakes only: httpx.MockTransport (no socket, no network), a fake monotonic clock patched into the ledger module only.
"""

from __future__ import annotations

import json
import socket
import types

import httpx
import pytest

from store_connector import ledger as L
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded, LedgerUnreadable, UnconfiguredLedger

URL = "http://ledger.example.test"
TOKEN = "tok-example-0123456789"
GOOD = dict(event_id="rrs.sync-1.requested", event_type="rr_store_read_requested", subject_id="shop-example",
            payload={"n": 1}, summary="store read requested")


class _Ledger:
    """A scripted ledger: each request takes the next answer (an int status with ``body``, ``"err"`` for a transport
    failure, or an ``httpx.Response``); the last answer repeats. Counts requests."""

    def __init__(self, *answers, body=b"[]"):
        self.answers = list(answers) or [200]
        self.body = body
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        a = self.answers[min(len(self.requests), len(self.answers)) - 1]
        if a == "err":
            raise httpx.ConnectError("refused", request=request)
        if isinstance(a, httpx.Response):
            return a
        return httpx.Response(a, content=self.body)

    def client(self, deadline: float = 30.0) -> HttpLedger:
        return HttpLedger(URL, Secret(TOKEN), timeout=5.0, transport=httpx.MockTransport(self), deadline=deadline)


def _rec(led, **over):
    kw = dict(GOOD, **over)
    return led.record(kw["event_id"], kw["event_type"], kw["subject_id"], kw["payload"], kw["summary"])


# ---------------------------------------------------------------- L1: contract refused before any byte (:77 :79 :204)

def test_l1_good_event_is_recorded_once():
    fake = _Ledger(201)
    _rec(fake.client())
    assert len(fake.requests) == 1
    body = json.loads(fake.requests[0].content)
    assert body["event_id"] == GOOD["event_id"] and body["department"] == "rr_store"


@pytest.mark.parametrize("field,bad", [
    ("event_id", "bad id with spaces"), ("event_id", ""), ("event_id", "x" * 129),
    ("event_type", "Has-Upper"), ("event_type", ""),
    ("subject_id", "shop/../x"), ("subject_id", ""),
    ("summary", ""), ("summary", "tab\tin summary"), ("summary", "x" * 281),
])
def test_l1_one_bad_field_is_refused_before_any_request(field, bad):
    # kills :79 raise-remove, :77 and->or (the other three fields are valid), :204 _check deleted in record
    fake = _Ledger(201)                          # a ledger that would accept anything
    with pytest.raises(LedgerNotRecorded, match="contract"):
        _rec(fake.client(), **{field: bad})
    assert fake.requests == []


@pytest.mark.parametrize("field,bad", [("event_id", "a b"), ("event_type", "A"), ("subject_id", "a b"),
                                       ("summary", "\n")])
def test_l1_check_alone_refuses_one_bad_field(field, bad):
    kw = dict(event_id=GOOD["event_id"], event_type=GOOD["event_type"], subject_id=GOOD["subject_id"],
              summary=GOOD["summary"])
    L._check(**kw)                               # all four valid: no raise
    kw[field] = bad
    with pytest.raises(LedgerNotRecorded):
        L._check(**kw)


# ---------------------------------------------------------------- L2: read_events arguments (:64 :226-229)

@pytest.mark.parametrize("limit", [1, 2, 9_999, 10_000])
def test_l2_limit_inside_bounds_is_sent(limit):
    # kills :226 1<limit, 1->2, <READ_PAGE_MAX, :64 10_000->9999
    fake = _Ledger(200)
    assert fake.client().read_events(None, limit) == []
    assert fake.requests[0].url.params["limit"] == str(limit)
    assert "after_seq" not in fake.requests[0].url.params


@pytest.mark.parametrize("limit", [0, -1, 10_001, True, False, 5.0, "5", None])
def test_l2_bad_limit_refused_before_any_request(limit):
    # kills :226 bool-flip and 1->0, :227 raise-remove, :64 10_000->10001
    fake = _Ledger(200)
    with pytest.raises(ValueError, match="limit"):
        fake.client().read_events(None, limit)
    assert fake.requests == []


@pytest.mark.parametrize("after_seq", [0, 1, 123_456])
def test_l2_after_seq_non_negative_is_sent(after_seq):
    fake = _Ledger(200)
    assert fake.client().read_events(after_seq, 10) == []
    assert fake.requests[0].url.params["after_seq"] == str(after_seq)
    assert fake.requests[0].url.params["department"] == "rr_store"


@pytest.mark.parametrize("after_seq", [-1, -2, True, 1.0, "3"])
def test_l2_bad_after_seq_refused_before_any_request(after_seq):
    # kills :228 bool-flip and 0->(-1), :229 raise-remove
    fake = _Ledger(200)
    with pytest.raises(ValueError, match="after_seq"):
        fake.client().read_events(after_seq, 10)
    assert fake.requests == []


# ---------------------------------------------------------------- L3: retries (:212 :234 :238 :241 :245 :248)

def test_l3_read_retries_once_after_a_transport_failure():
    # kills :238 continue->break and :234 2->1
    fake = _Ledger("err", 200, body=b'[{"seq": 1}]')
    assert fake.client().read_events(None, 10) == [{"seq": 1}]
    assert len(fake.requests) == 2


def test_l3_read_gives_up_after_two_transport_failures():
    # kills :234 2->3 (a third try would get the list)
    fake = _Ledger("err", "err", 200, body=b"[]")
    with pytest.raises(LedgerUnreadable):
        fake.client().read_events(None, 10)
    assert len(fake.requests) == 2


@pytest.mark.parametrize("first", [
    httpx.Response(500, content=b"[]"), httpx.Response(404, content=b"[]"),     # :241 non-200
    httpx.Response(200, content=b"not json"),                                   # :245 not JSON
    httpx.Response(200, content=b'{"entries": []}'),                            # :248 JSON, not a list
])
def test_l3_read_bad_answer_is_unreadable_without_a_second_request(first):
    # kills :241, :245, :248 break->continue (the second answer would be a good list)
    fake = _Ledger(first, httpx.Response(200, content=b'[{"seq": 9}]'))
    with pytest.raises(LedgerUnreadable):
        fake.client().read_events(None, 10)
    assert len(fake.requests) == 1


def test_l3_record_retries_once_after_a_transport_failure():
    # kills :212 continue->break
    fake = _Ledger("err", 201)
    _rec(fake.client())
    assert len(fake.requests) == 2


def test_l3_record_two_transport_failures_not_recorded():
    fake = _Ledger("err", "err", 201)
    with pytest.raises(LedgerNotRecorded):
        _rec(fake.client())
    assert len(fake.requests) == 2


# ---------------------------------------------------------------- L4: the deadline boundaries (:184 :194)

class _Clock:
    """A fake ``time.monotonic`` for the ledger module only: returns ``t``; ``script`` values are served first."""

    def __init__(self, t: float, *script: float):
        self.t = t
        self.script = list(script)

    def __call__(self) -> float:
        return self.script.pop(0) if self.script else self.t


def _patch_clock(monkeypatch, clock):
    monkeypatch.setattr(L, "time", types.SimpleNamespace(monotonic=clock))


def test_l4_try_with_exactly_no_time_left_is_not_attempted(monkeypatch):
    # kills :184 remaining<=0 -> remaining<0. record: end = 100 + 2; each try sees exactly 0.0 left.
    _patch_clock(monkeypatch, _Clock(102.0, 100.0))
    fake = _Ledger(201, body=b"")
    with pytest.raises(LedgerNotRecorded):
        _rec(fake.client(deadline=2.0))
    assert fake.requests == []


@pytest.mark.parametrize("late", [0.0, 1.0])        # body chunk seen exactly at the deadline, and after it
def test_l4_body_arriving_at_or_after_the_deadline_is_a_failed_try(monkeypatch, late):
    # kills :194 or->and (the watchdog's real timer has not fired) and > -> >= (at exactly end, late=0.0 passes)
    clock = _Clock(100.0)
    _patch_clock(monkeypatch, clock)
    end = 100.0 + 30.0

    def handler(request):
        clock.t = end + late                     # time moves on while the ledger answers
        return httpx.Response(200, content=b'[{"seq": 1}]')

    led = HttpLedger(URL, Secret(TOKEN), timeout=5.0, transport=httpx.MockTransport(handler), deadline=30.0)
    if late == 0.0:
        assert led.read_events(None, 10) == [{"seq": 1}]          # at the deadline exactly: still in time
    else:
        with pytest.raises(LedgerUnreadable):
            led.read_events(None, 10)


# ---------------------------------------------------------------- L5: configuration (:165 :167 :261 :269 :270 :274)

def test_l5_unconfigured_refuses_both_calls():
    u = UnconfiguredLedger()
    with pytest.raises(LedgerNotRecorded):
        _rec(u)
    with pytest.raises(LedgerUnreadable):              # kills :261 raise-remove
        u.read_events(None, 10)


@pytest.mark.parametrize("env", [{}, {"DETECTION_LEDGER_URL": URL}, {"DETECTION_LEDGER_URL": "  "},
                                 {"DETECTION_LEDGER_TOKEN_FILE": "/nonexistent/example-token"}])
def test_l5_unset_configuration_is_unconfigured(env):
    # kills :270 return-none
    led = L.ledger_from_env(env)
    assert isinstance(led, UnconfiguredLedger)
    with pytest.raises(LedgerNotRecorded):
        _rec(led)


def test_l5_unset_url_never_opens_the_token_file(monkeypatch, tmp_path):
    # kills :269 not url or not token_file -> and (the mutant reads the secret, then fails on the empty URL)
    opened = []
    monkeypatch.setattr(L, "read_secret_file", lambda p: opened.append(p) or Secret(TOKEN))
    assert isinstance(L.ledger_from_env({"DETECTION_LEDGER_TOKEN_FILE": str(tmp_path / "t")}), UnconfiguredLedger)
    assert opened == []


def test_l5_unreadable_token_file_is_unconfigured(tmp_path):
    # kills :274 return-none
    led = L.ledger_from_env({"DETECTION_LEDGER_URL": URL, "DETECTION_LEDGER_TOKEN_FILE": str(tmp_path / "missing")})
    assert isinstance(led, UnconfiguredLedger)


def test_l5_readable_configuration_is_an_http_ledger(tmp_path):
    p = tmp_path / "token"
    p.write_text(TOKEN)
    p.chmod(0o600)
    led = L.ledger_from_env({"DETECTION_LEDGER_URL": URL, "DETECTION_LEDGER_TOKEN_FILE": str(p)},
                            department="rr_recheck")
    assert isinstance(led, HttpLedger) and led._department == "rr_recheck"


@pytest.mark.parametrize("url", ["ftp://ledger.example.test", "ledger.example.test", ""])
def test_l5_non_http_url_refused(url):
    with pytest.raises(ValueError, match="http"):      # kills :165 raise-remove
        HttpLedger(url, Secret(TOKEN))


@pytest.mark.parametrize("dept", ["RR", "rr-store", "", "x" * 65])
def test_l5_bad_department_refused(dept):
    with pytest.raises(ValueError, match="department"):  # kills :167 raise-remove
        HttpLedger(URL, Secret(TOKEN), department=dept)


# ------------------------------------------------ L6: constants, digest, reprs (:46 :64 :68 :87 :178 :254)

def test_l6_summary_max_is_the_enforced_limit_and_matches_rr_fix():
    # kills :46 280->279 and 280->281
    from rr_fix import state as S
    ok = dict(event_id="e", event_type="t", subject_id="s")
    L._check(summary="x" * L.SUMMARY_MAX, **ok)
    with pytest.raises(LedgerNotRecorded):
        L._check(summary="x" * (L.SUMMARY_MAX + 1), **ok)
    assert L.SUMMARY_MAX == S.SUMMARY_MAX


def test_l6_read_page_max_is_the_enforced_limit():
    fake = _Ledger(200)
    fake.client().read_events(None, L.READ_PAGE_MAX)
    with pytest.raises(ValueError):
        fake.client().read_events(None, L.READ_PAGE_MAX + 1)
    assert len(fake.requests) == 1


def test_l6_payload_digest_ignores_key_order():
    # kills :68 sort_keys True->False: a retried record with a rebuilt dict must hash the same (deterministic ids)
    a = {"b": 1, "a": {"y": 2, "x": 3}}
    b = {"a": {"x": 3, "y": 2}, "b": 1}
    assert L.payload_sha256(a) == L.payload_sha256(b)
    fake = _Ledger(201)
    _rec(fake.client(), payload=a)
    _rec(fake.client(), payload=b)
    assert json.loads(fake.requests[0].content) == json.loads(fake.requests[1].content)


def test_l6_shut_says_false_when_the_socket_cannot_be_shut():
    # kills :87 return False -> return None (the docstring promises False)
    s = socket.socket()
    s.close()
    assert L._shut(s) is False
    a, b = socket.socketpair()
    try:
        assert L._shut(a) is True
    finally:
        a.close()
        b.close()


def test_l6_reprs_name_the_ledger_and_never_the_token():
    # kills :178 and :254 return-falsy / return-none
    r = repr(HttpLedger(URL + "/", Secret(TOKEN)))
    assert r == f"HttpLedger({URL!r})" and TOKEN not in r
    assert repr(UnconfiguredLedger()) == "UnconfiguredLedger()"
