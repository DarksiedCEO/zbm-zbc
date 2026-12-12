"""Lane F round 8 rules (written before the redesign), from the red team on 821cfa1. Coordinator class: STRUCTURAL.

Both Highs were identity bugs: the front desk lost track of WHO a consent fact belongs to and WHICH event caused it.
- H1 (rt-labyrinth fmt_probe / mark_probe D): ``send`` used the raw client and number for its decision, its lock, its
  history read, the opt-out mark, its final check and its fence, while ``record_event`` filed under the normalised
  form. A STOP on file for client-a/+13105550142 did not stop "(310) 555-0142", "310-555-0142", "13105550142",
  "tel:+13105550142", "Client-A" or " client-a". Rule: ONE canonical consent key (``frontdesk.ConsentKey``), built by
  one function (``frontdesk.consent_key``); every consent-store function takes it, never raw strings.
- H2 (rt-revenant mark_dup): the fail-closed "unfiled" mark forgot which STOP it was for, so a re-delivered OLD STOP
  (already on file) cleared the mark of a NEWER STOP that failed to file. Rule: the mark records the unfiled STOP
  event ids per key; it clears only when a STOP at least as new as the newest unfiled one is actually filed;
  duplicates of filed events clear nothing.
Also (LOCAL): the consent view reports ``opt_out_arriving``; an empty send id or key is a coded 422; the transfer
tick's yield uses OPT_OUT_YIELD_SECONDS; one failing transfer never stops the tick and its error is recorded.
Fake 555-01xx numbers only; no network."""

from __future__ import annotations

import ast
import inspect
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

import consent_keeper as ck
import frontdesk
import frontdesk_calls
from frontdesk import FrontDesk, FrontDeskError
from frontdesk_fakes import DedupingProvider
from test_frontdesk_lane_f_send_contract import CLIENT, FROM, NUM, VClock, World, caller

SRC = Path(__file__).resolve().parent.parent / "src"
# the 7 spellings of client-a / +13105550142 the red team used (fmt_probe.py); the last is the canonical form
SPELLINGS = [("client-a", "(310) 555-0142"), ("client-a", "310-555-0142"), ("client-a", "13105550142"),
             ("client-a", "tel:+13105550142"), ("Client-A", NUM), (" client-a", NUM), ("client-a", NUM)]
IDS = ["paren", "dash", "eleven", "tel", "case", "space", "canonical"]
_n = [0]


def _send(w: World, client: str = CLIENT, number: str = NUM):
    _n[0] += 1
    return w.fd.send(client, number, "informational", "reminder", f"r8-{_n[0]}", FROM, "reminders")


def _stop(w: World, eid: str, text: str = "STOP", number: str = NUM, client: str = CLIENT) -> dict:
    return w.fd.record_event("sms_gateway", {"event_id": eid, "kind": "inbound_sms", "client_id": client,
                                             "number": number, "text": text})


def _opt_in(w: World, eid: str) -> dict:
    return w.fd.record_event("hub", {"event_id": eid, "kind": "opt_in", "client_id": CLIENT, "number": NUM,
                                     "consent": "express_written", "source": "web_form",
                                     "occurred_at": w.clock.now() - timedelta(seconds=1)})


def _fail_next_store(w: World) -> None:
    """The next consent write fails (503), as the red team's probes do (instance attribute, source untouched)."""
    real = w.fd._store_event

    def once(*a):
        w.fd._store_event = real
        raise FrontDeskError(503, "FD_STORE_CLOSED")
    w.fd._store_event = once


def _unfiled_stop(w: World, eid: str, text: str = "STOP") -> None:
    _fail_next_store(w)
    with pytest.raises(FrontDeskError):
        _stop(w, eid, text)


# =================================================================== H1: one canonical consent key
@pytest.mark.parametrize("client, number", SPELLINGS, ids=IDS)
def test_a_stop_on_file_blocks_every_spelling_of_the_same_person_at_rest(tmp_path, client, number):
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1")
    r = _send(w, client, number)
    assert (r.decision, r.result) == ("block", "not_attempted")
    assert w.provider.deliveries == [] and w.provider.submits == []
    assert w.fd.blocked(client, number) is True


@pytest.mark.parametrize("client, number", SPELLINGS, ids=IDS)
def test_a_stop_filed_under_any_spelling_blocks_the_canonical_send(tmp_path, client, number):
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1", number=number, client=client)
    assert _send(w).result == "not_attempted" and w.provider.deliveries == []


@pytest.mark.parametrize("client, number", SPELLINGS, ids=IDS)
def test_an_unfiled_stop_blocks_every_spelling_while_the_mark_is_set(tmp_path, client, number):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e1")
    assert w.fd.status()["opt_outs_unfiled"] == 1
    r = _send(w, client, number)
    assert (r.decision, r.reason, r.result) == ("block", "opt_out_arriving", "not_attempted")
    assert w.provider.deliveries == []
    assert w.fd.opt_out_arriving(client, number) is True


@pytest.mark.parametrize("client, number", SPELLINGS, ids=IDS)
def test_a_stop_being_filed_blocks_every_spelling(tmp_path, client, number):
    w = World(tmp_path, DedupingProvider())
    entered, gate = threading.Event(), threading.Event()
    real = w.fd._store_event

    def parked(*a):
        entered.set()
        gate.wait(10)
        return real(*a)
    w.fd._store_event = parked
    stop = threading.Thread(target=lambda: _stop(w, "eS"), daemon=True)
    stop.start()
    assert entered.wait(10)
    assert w.fd.opt_out_arriving(client, number) is True
    box: dict = {}
    sender = threading.Thread(target=lambda: box.update(r=_send(w, client, number)), daemon=True)
    sender.start()
    sender.join(0.3)                     # it may wait for the number's lock (the STOP holds it) or refuse at once
    gate.set()
    stop.join(10)
    sender.join(10)
    assert box["r"].decision == "block" and box["r"].result == "not_attempted"
    assert w.provider.deliveries == []


@pytest.mark.parametrize("client, number", SPELLINGS[:-1], ids=IDS[:-1])
def test_a_send_in_flight_under_another_spelling_is_fenced_by_the_stop(tmp_path, client, number):
    w = World(tmp_path, DedupingProvider())
    at_fence, go = threading.Event(), threading.Event()
    w.provider.hooks["S2"] = lambda: (at_fence.set(), go.wait(10))
    box: dict = {}
    sender = threading.Thread(target=lambda: box.update(r=_send(w, client, number)), daemon=True)
    sender.start()
    assert at_fence.wait(10)                                    # decided allow; the adapter has not read the fence
    _stop(w, "e1")                                              # filed under the canonical form
    go.set()
    sender.join(10)
    assert box["r"].result == "withdrawn" and w.provider.deliveries == []


@pytest.mark.parametrize("client, number", SPELLINGS[:-1], ids=IDS[:-1])
def test_every_spelling_is_one_send_identity(tmp_path, client, number):
    """A send id spent for the person is a duplicate under any spelling, never another number's id conflict, and the
    provider is handed the canonical number."""
    w = World(tmp_path, DedupingProvider())
    first = w.fd.send(CLIENT, NUM, "informational", "hi", "same-1", FROM, "p")
    again = w.fd.send(client, number, "informational", "hi", "same-1", FROM, "p")
    assert first.result == "sent" and again.result == "duplicate:sent"
    assert [m.to for m in w.provider.deliveries] == [NUM]
    other = World(tmp_path / "o", DedupingProvider())
    assert other.fd.send(client, number, "informational", "hi", "x-1", FROM, "p").result == "sent"
    assert [m.to for m in other.provider.deliveries] == [NUM]


def test_the_consent_view_and_history_are_one_per_person(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1", number="(310) 555-0142", client="Client-A")
    for client, number in SPELLINGS:
        v = w.fd.consent_view(client, number)
        assert (v["client_id"], v["number"], v["events"]) == (CLIENT, NUM, 1)
        assert v["informational"]["decision"] == "block"
    assert w.fd.status()["numbers"] == 1


# ------------------------------------------------------------------- unreadable input fails closed with a code
@pytest.mark.parametrize("client, number, code", [
    (CLIENT, "+44 20 7946 0000", "FD_NUMBER_UNREADABLE"), (CLIENT, "", "FD_NUMBER_UNREADABLE"),
    (CLIENT, None, "FD_NUMBER_UNREADABLE"), (CLIENT, "555-0142", "FD_NUMBER_UNREADABLE"),
    ("client a", NUM, "FD_CLIENT_UNREADABLE"), ("", NUM, "FD_CLIENT_UNREADABLE"), (None, NUM, "FD_CLIENT_UNREADABLE"),
    ("clíent-a", NUM, "FD_CLIENT_UNREADABLE")])
def test_an_unreadable_client_or_number_fails_closed_with_a_code(tmp_path, client, number, code):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        _send(w, client, number)
    assert (e.value.status, e.value.code) == (422, code)
    assert [r for r in w.fd.log.records() if r["kind"].startswith("send")] == []
    assert w.provider.submits == []
    with pytest.raises(FrontDeskError) as e2:
        frontdesk.consent_key(client, number)
    assert (e2.value.status, e2.value.code) == (422, code)
    with pytest.raises(FrontDeskError) as e3:
        w.fd.consent_view(client, number)
    assert (e3.value.status, e3.value.code) == (422, code)
    assert w.fd.blocked(client, number) is True                # a yes/no question about garbage answers "blocked"
    assert w.fd.opt_out_arriving(client, number) is True


def test_a_consent_key_is_canonical_by_construction():
    k = frontdesk.consent_key(" Client-A", "tel:+1 (310) 555-0142")
    assert (k.client, k.number) == (CLIENT, NUM) and k == frontdesk.consent_key(CLIENT, NUM)
    assert hash(k) == hash(frontdesk.consent_key("CLIENT-A", "3105550142"))
    for client, number in SPELLINGS[:-1]:
        with pytest.raises(ValueError):
            frontdesk.ConsentKey(client, number)               # only consent_key() makes one from raw input
    with pytest.raises(TypeError):
        frontdesk.ConsentKey(CLIENT, 13105550142)
    with pytest.raises(Exception):
        k.number = "+13105550147"                              # frozen


# ------------------------------------------------------------------- the raw-str guard (it must be able to fail)
def _store_funcs() -> list:
    names = frontdesk.CONSENT_STORE_FUNCS
    assert len(names) >= 10 and len(set(names)) == len(names)
    return names


def test_every_consent_store_function_takes_a_consent_key_by_signature():
    for name in _store_funcs():
        fn = getattr(FrontDesk, name)
        fn = getattr(fn, "__wrapped__", fn)
        params = list(inspect.signature(fn).parameters.values())
        assert params[0].name == "self", name
        assert params[1].annotation in ("ConsentKey", frontdesk.ConsentKey), (name, params[1])
        assert not {"client", "number", "client_id"} & {p.name for p in params}, name
        assert not [p for p in params[2:] if p.annotation in ("str", str) and p.name in ("client", "number")], name


@pytest.mark.parametrize("raw", [(CLIENT, NUM), NUM, CLIENT, None])
def test_every_consent_store_function_refuses_a_raw_value_at_run_time(tmp_path, raw):
    w = World(tmp_path, DedupingProvider())
    for name in _store_funcs():
        fn = getattr(w.fd, name)
        params = list(inspect.signature(getattr(FrontDesk, name)).parameters.values())[2:]
        rest = [None for p in params if p.default is inspect.Parameter.empty]
        with pytest.raises(TypeError, match="ConsentKey"):
            out = fn(raw, *rest)
            if hasattr(out, "__enter__"):                       # a lock / mark: the check runs on entry at the latest
                with out:
                    pass
    for index in frontdesk.CONSENT_INDEXES:
        table = getattr(w.fd, index)
        with pytest.raises(TypeError):
            table.get(raw)
        with pytest.raises(TypeError):
            table[raw] = 1


def _calls_to_store_funcs(path: Path) -> list:
    names, found = set(frontdesk.CONSENT_STORE_FUNCS), []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in names:
            found.append(node)
    return found


@pytest.mark.parametrize("module", ["frontdesk.py", "frontdesk_calls.py", "frontdesk_routes.py", "api.py",
                                    "../devtools/frontdesk_replay.py"])
def test_no_consent_store_call_in_src_passes_raw_strings(module):
    """AST scan: every call to a consent-store function passes ONE key expression first (never a literal, a tuple, a
    string expression, or a (client, number) pair as two positional arguments), and no consent index is read or
    written with a tuple or a string."""
    path = SRC / module
    bad = []
    for call in _calls_to_store_funcs(path):
        first = call.args[0] if call.args else None
        if first is None or isinstance(first, (ast.Tuple, ast.Constant, ast.JoinedStr, ast.BinOp, ast.List)):
            bad.append((call.lineno, call.func.attr, "first argument is not a key"))
        if len(call.args) >= 2 and isinstance(call.args[1], ast.Name) and call.args[1].id in ("number", "n"):
            bad.append((call.lineno, call.func.attr, "a (client, number) pair"))
        for kw in call.keywords:
            if kw.arg in ("client", "number", "client_id"):
                bad.append((call.lineno, call.func.attr, f"keyword {kw.arg}"))
    indexes = set(frontdesk.CONSENT_INDEXES)
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        target = None
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr in indexes:
            target = node.slice
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in ("get", "pop", "setdefault") and isinstance(node.func.value, ast.Attribute)
              and node.func.value.attr in indexes and node.args):
            target = node.args[0]
        if target is not None and isinstance(target, (ast.Tuple, ast.Constant, ast.JoinedStr)):
            bad.append((node.lineno, "index", "tuple/str key"))
    assert bad == []


def test_the_ast_guard_catches_a_planted_raw_call(tmp_path):
    """C7: the scan above can fail: a copy of frontdesk.py with one call put back to the old raw form is caught."""
    src = (SRC / "frontdesk.py").read_text(encoding="utf-8")
    planted = src.replace("self.stamp(key)", "self.stamp((client, number))", 1)
    assert planted != src
    p = tmp_path / "frontdesk.py"
    p.write_text(planted, encoding="utf-8")
    calls = [c for c in _calls_to_store_funcs(p) if c.args and isinstance(c.args[0], ast.Tuple)]
    assert calls, "the planted raw call must be found"


# =================================================================== H2: the unfiled mark tracks event identity
def test_a_redelivered_old_stop_never_clears_the_mark_of_a_newer_unfiled_stop(tmp_path):
    """mark_dup.py: e1 on file; a written opt-in; e3 cannot be filed; the gateway re-delivers e1."""
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1")
    w.clock.advance(300)
    _opt_in(w, "e2")
    w.clock.advance(60)
    assert _send(w).result == "sent"                            # the written opt-in restored informational
    _unfiled_stop(w, "e3")
    r0 = _send(w)
    assert (r0.decision, r0.reason) == ("block", "opt_out_arriving")
    w.clock.advance(60)
    assert _stop(w, "e1")["duplicate"] is True
    assert w.fd.status()["opt_outs_unfiled"] == 1 and w.fd.opt_out_arriving(CLIENT, NUM)
    r1 = _send(w)
    assert (r1.decision, r1.reason, r1.result) == ("block", "opt_out_arriving", "not_attempted")
    assert len(w.provider.deliveries) == 1                      # only the send before e3
    _stop(w, "e3")                                              # e3 itself is filed at last: the mark clears
    assert w.fd.status()["opt_outs_unfiled"] == 0 and not w.fd.opt_out_arriving(CLIENT, NUM)
    assert _send(w).result == "not_attempted"                   # and e3 on file blocks


def test_a_duplicate_of_a_filed_stop_clears_nothing_under_any_spelling(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1")
    _unfiled_stop(w, "e3")
    for client, number in SPELLINGS:
        assert _stop(w, "e1", number=number, client=client)["duplicate"] is True
        assert w.fd.status()["opt_outs_unfiled"] == 1


def test_two_unfiled_stops_the_older_filing_alone_keeps_the_mark(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    w.clock.advance(5)
    _unfiled_stop(w, "e4")
    assert w.fd.status()["opt_outs_unfiled"] == 2
    _stop(w, "e3")                                              # the OLDER one is filed: e4 is newer, still unfiled
    assert w.fd.status()["opt_outs_unfiled"] == 1 and w.fd.opt_out_arriving(CLIENT, NUM)
    assert _stop(w, "e3")["duplicate"] is True and w.fd.status()["opt_outs_unfiled"] == 1
    _stop(w, "e4")
    assert w.fd.status()["opt_outs_unfiled"] == 0 and not w.fd.opt_out_arriving(CLIENT, NUM)


def test_two_unfiled_stops_the_newest_filing_clears_the_mark(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    w.clock.advance(5)
    _unfiled_stop(w, "e4")
    _stop(w, "e4")                                              # at least as new as the newest unfiled one
    assert w.fd.status()["opt_outs_unfiled"] == 0 and not w.fd.opt_out_arriving(CLIENT, NUM)
    assert w.fd.blocked(CLIENT, NUM)                            # e4 on file blocks


def test_a_new_stop_filed_after_an_unfiled_one_clears_the_mark(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    _stop(w, "e5")                                              # a newer STOP, never seen before, is on file
    assert w.fd.status()["opt_outs_unfiled"] == 0 and w.fd.blocked(CLIENT, NUM)


@pytest.mark.parametrize("text", ["hello there", "stp"])
def test_a_newer_reply_a_reviewer_could_clear_never_clears_an_unfiled_stop(tmp_path, text):
    """A reply held for a person (unrecognised_reply / possible_opt_out) is suppressive but not an opt-out on file: a
    staff ruling could clear it while the real STOP is still not on file."""
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    _stop(w, "e6", text)
    assert w.fd.status()["opt_outs_unfiled"] == 1 and w.fd.opt_out_arriving(CLIENT, NUM)
    view = w.fd.consent_view(CLIENT, NUM)
    seen = ck.seen_digest(CLIENT, NUM, [(u["t"], u["text"]) for u in view["unread_replies"]])
    w.clock.advance(5)
    w.fd.record_event("dashboard", {"event_id": "rv-1", "kind": "staff_review", "client_id": CLIENT, "number": NUM,
                                    "reviewer": "Reviewer One", "ruling": "not_an_opt_out", "seen": seen})
    assert _send(w).result == "not_attempted" and w.provider.deliveries == []


def test_an_unfiled_reply_is_cleared_by_its_own_filing(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e6", "hello there")
    assert w.fd.status()["opt_outs_unfiled"] == 1
    _stop(w, "e6", "hello there")
    assert w.fd.status()["opt_outs_unfiled"] == 0


def test_an_unfiled_stop_redelivered_with_other_words_does_not_clear_itself_unless_it_is_an_opt_out(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3", "STOP")
    _stop(w, "e3", "hello there")                              # same id, other words: not the STOP that was lost
    assert w.fd.status()["opt_outs_unfiled"] == 1
    _stop(w, "e7", "STOP")
    assert w.fd.status()["opt_outs_unfiled"] == 0


@pytest.mark.parametrize("seed", range(6))
def test_randomised_the_mark_is_set_exactly_while_the_newest_unfiled_stop_has_no_newer_filed_stop(tmp_path, seed):
    """Property: across a long random sequence of STOPs (some fail to file, some are re-delivered, some duplicates),
    the mark is set exactly when some unfiled STOP has no STOP filed after it (a model with the spec's rule), and no
    send is delivered while it is set."""
    import random
    rnd = random.Random(seed)
    w = World(tmp_path, DedupingProvider())
    order, unfiled, filed = 0, {}, {}                           # model: event id -> receipt order
    for step in range(40):
        w.clock.advance(rnd.choice((1, 30)))
        pool = list(unfiled) + list(filed)
        if pool and rnd.random() < 0.4:
            eid = rnd.choice(pool)                              # a re-delivery
        else:
            eid = f"s{step}"
        fail = rnd.random() < 0.35 and eid not in filed
        sp = rnd.choice(SPELLINGS)
        if eid in filed:
            assert _stop(w, eid, number=sp[1], client=sp[0])["duplicate"] is True
        elif fail:
            _fail_next_store(w)
            with pytest.raises(FrontDeskError):
                _stop(w, eid, number=sp[1], client=sp[0])
            if eid not in unfiled:
                order += 1
                unfiled[eid] = order
        else:
            mine = unfiled.pop(eid, None)
            if mine is None:
                order += 1
                mine = order
            _stop(w, eid, number=sp[1], client=sp[0])
            filed[eid] = mine
            if unfiled and mine >= max(unfiled.values()):
                unfiled.clear()
        assert w.fd.opt_out_arriving(CLIENT, NUM) is bool(unfiled), (seed, step, unfiled)
        assert w.fd.status()["opt_outs_unfiled"] == len(unfiled)
        r = _send(w, *rnd.choice(SPELLINGS))
        assert r.result == "not_attempted"
    assert w.provider.deliveries == []


def test_restart_drops_the_in_memory_mark_as_already_accepted(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    w.start()
    assert w.fd.status()["opt_outs_unfiled"] == 0


# =================================================================== LOCAL items
def test_the_consent_view_reports_an_arriving_opt_out(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    v = w.fd.consent_view("Client-A", "(310) 555-0142")
    assert v["informational"] == {"decision": "block", "reason": "opt_out_arriving"}
    assert v["marketing"] == {"decision": "block", "reason": "opt_out_arriving"}


def test_any_opt_out_arriving_is_gone():
    assert not hasattr(FrontDesk, "any_opt_out_arriving")


@pytest.mark.parametrize("send_id, key", [("", None), ("ok-1", ""), (" ", None)])
def test_an_empty_send_id_or_key_is_a_coded_422(tmp_path, send_id, key):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        w.fd.send(CLIENT, NUM, "informational", "hi", send_id, FROM, "p", idempotency_key=key)
    assert (e.value.status, e.value.code) == (422, "FD_ID_UNREADABLE")
    assert w.fd.log.records() and not [r for r in w.fd.log.records() if r["kind"].startswith("send")]


def _late_transfers(w: World, cases: list) -> None:
    for c in cases:
        w.cd.transfer_start("voice_gateway", dict(caller(), case_id=c, client_id=CLIENT))
    w.clock.advance(21)


def test_the_tick_yields_for_OPT_OUT_YIELD_SECONDS_per_transfer_to_an_arriving_opt_out(tmp_path):
    """The constant itself is used (not a test-supplied timeout): one late transfer under an opt-out that stays
    arriving waits that long, no less and no more."""
    assert frontdesk_calls.OPT_OUT_YIELD_SECONDS == 1
    w = World(tmp_path, DedupingProvider())
    _late_transfers(w, ["c1"])
    with w.fd._arriving(frontdesk.consent_key(CLIENT, "+13105550147")):
        t0 = time.monotonic()
        out = w.cd.transfer_tick()
        took = time.monotonic() - t0
    assert out["ended"] == 1
    assert 0.9 <= took < 1.9, took


def test_the_tick_does_not_wait_when_no_opt_out_is_arriving(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _late_transfers(w, ["c1", "c2", "c3"])
    t0 = time.monotonic()
    assert w.cd.transfer_tick()["ended"] == 3
    assert time.monotonic() - t0 < 0.9


def test_a_transfer_reported_after_the_scan_never_stops_the_rest_of_the_tick(tmp_path):
    w = World(tmp_path, DedupingProvider())
    _late_transfers(w, ["c1", "c2", "c3"])
    real = w.fd.yield_to_opt_outs
    done = []

    def report_first(timeout):
        if not done:                                            # c1 is reported between the scan and its record
            done.append(1)
            w.cd.transfer_result("voice_gateway", "c1", {"behaviour": {}})
        return real(timeout)
    w.fd.yield_to_opt_outs = report_first
    out = w.cd.transfer_tick()
    assert out["case_ids"] == ["c2", "c3"] and out["errors"] == []


def test_a_transfer_not_late_by_a_fresh_reading_never_stops_the_rest_of_the_tick(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.cd.transfer_start("voice_gateway", dict(caller(), case_id="b-late", client_id=CLIENT))
    w.clock.advance(10)
    w.cd.transfer_start("voice_gateway", dict(caller(), case_id="a-not-late", client_id=CLIENT))
    w.clock.advance(25)                                         # both late at the scan; "a-not-late" is judged first
    real, done = w.fd.yield_to_opt_outs, []

    def step_back(timeout):
        if not done:                                            # the clock steps back: only b is late now
            done.append(1)
            w.clock.advance(-10)
        return real(timeout)
    w.fd.yield_to_opt_outs = step_back
    out = w.cd.transfer_tick()
    assert out["case_ids"] == ["b-late"] and out["errors"] == []
    assert w.cd._view("a-not-late", False)["status"] == "ringing"


@pytest.mark.parametrize("err, code", [(FrontDeskError(503, "FD_STORE_CLOSED"), "FD_STORE_CLOSED"),
                                       (RuntimeError("boom"), "FD_INTERNAL_ERROR")])
def test_a_failing_transfer_never_stops_the_tick_and_its_error_is_recorded(tmp_path, err, code):
    w = World(tmp_path, DedupingProvider())
    _late_transfers(w, ["c1", "c2", "c3"])
    real = w.cd._record_outcome

    def fail_c1(case_id, *a):
        if case_id == "c1":
            raise err
        return real(case_id, *a)
    w.cd._record_outcome = fail_c1
    out = w.cd.transfer_tick()
    assert out["case_ids"] == ["c2", "c3"]
    assert out["errors"] == [{"case_id": "c1", "step": "outcome", "code": code}]
    w.cd._record_outcome = real
    again = w.cd.transfer_tick()                                # still open: the next tick ends it
    assert again["case_ids"] == ["c1"] and again["errors"] == []


# =================================================================== end to end, from the real entry points
def test_end_to_end_both_highs_through_the_service_routes(tmp_path):
    """The service's own ASGI app (the routes the SMS and voice gateways call) and the in-process send path."""
    from test_frontdesk_lane_f import CALLER, FD, event, missed, routing, sent
    from helpers import Harness, RecordingSender
    from ports import Ports
    ports = Ports.default()
    ports.senders["sms"] = RecordingSender()
    h = Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports)
    h.ok(h.put(f"{FD}/clients/{CLIENT}/routing", routing(), andre=True))
    fd = h.svc.frontdesk
    # H1: a STOP filed through the gateway route; the person written four other ways
    h.ok(event(h, "ev-1", text="STOP"), 201)
    r = fd.send("Client-A", "(310) 555-0150", "informational", "x", "e2e-1", "+13105550111", "reminders")
    assert (r.decision, r.result) == ("block", "not_attempted")
    st = h.ok(h.get(f"{FD}/consent/state", params={"client_id": " Client-A", "number": "310-555-0150"}))
    assert (st["number"], st["informational"]["decision"]) == (CALLER, "block")
    assert h.ok(missed(h, "mc-1", number="tel:+13105550150"), 201)["reason"] == "opted_out"
    assert sent(h) == []
    # H2: a newer STOP for another caller fails to file (503); the gateway re-delivers that caller's OLD STOP
    other = "+13105550151"
    h.ok(event(h, "ev-o1", number=other, text="STOP"), 201)
    h.clock.advance(minutes=5)
    captured = (h.clock.now() - timedelta(seconds=1)).isoformat()
    h.ok(event(h, "ev-o2", kind="opt_in", number=other, caller="hub", consent="express_written", source="web_form",
               occurred_at=captured), 201)
    h.clock.advance(minutes=1)
    real = fd._store_event

    def once(*a):
        fd._store_event = real
        raise FrontDeskError(503, "FD_STORE_CLOSED")
    fd._store_event = once
    assert event(h, "ev-o3", number="(310) 555-0151", text="STOP").status_code == 503
    assert h.ok(event(h, "ev-o1", number=other, text="STOP"), 201)["duplicate"] is True
    status = h.ok(h.get(f"{FD}/status"))
    assert status["opt_outs_unfiled"] == 1
    r2 = fd.send(CLIENT, "13105550151", "informational", "x", "e2e-2", "+13105550111", "reminders")
    assert (r2.decision, r2.reason) == ("block", "opt_out_arriving")
    assert h.ok(missed(h, "mc-2", number=other), 201)["action"] == "do_not_send"
    assert sent(h) == []


# =================================================================== mutation follow-ups (round 8)
def test_a_consent_key_refuses_an_unreadable_client_as_well_as_a_respelled_one():
    for bad in ("client a", "clíent-a", ""):
        with pytest.raises(ValueError):
            frontdesk.ConsentKey(bad, NUM)
    with pytest.raises(ValueError):
        frontdesk.ConsentKey(CLIENT, "not a number")


def test_a_consent_index_behaves_as_a_dict_for_keys_only():
    idx = frontdesk._KeyIndex()
    k = frontdesk.consent_key(CLIENT, NUM)
    idx[k] = 5
    assert k in idx and idx[k] == 5 and idx.get(k) == 5 and idx.setdefault(k, 9) == 5
    assert idx.pop(k) == 5 and idx.pop(k, "gone") == "gone" and k not in idx
    idx[k] = 1
    del idx[k]
    assert dict(idx) == {}


def _legacy_world(tmp_path, records) -> World:
    """A data directory whose log holds records older code wrote (raw spellings), then a start that rebuilds."""
    w = World(tmp_path, DedupingProvider())
    for kind, rid, data in records:
        w.fd.log.append(kind, rid, int(w.clock.now().timestamp()), data)
    w.start()
    return w


def test_a_legacy_send_decision_in_a_raw_spelling_counts_for_the_person(tmp_path):
    """Older code filed send records under the caller's raw spelling: they are read canonically (a text counted and a
    stamp held for the person)."""
    future = int(VClock().now().timestamp()) + 3600
    w = _legacy_world(tmp_path, [("send_decision", "old-1", {
        "send_id": "old-1", "client_id": "Client-A", "number": "(310) 555-0142", "message_class": "informational",
        "purpose": "p", "decision": "allow", "reason": None, "evidence": [], "t": future, "text_sha256": "0" * 64})])
    out = _stop(w, "e1")
    rec = [r for r in w.fd.log.records() if r["kind"] == "consent"][-1]
    assert rec["data"]["stamped_t"] == future                   # never stamped before the legacy send
    assert out["informational_send_now"]["decision"] == "block"
    assert w.fd.send(CLIENT, NUM, "informational", "x", "old-1", FROM, "p").result.startswith("duplicate:")


def test_a_legacy_allowed_send_in_a_raw_spelling_counts_as_a_recent_text(tmp_path):
    now = int(VClock().now().timestamp())
    w = _legacy_world(tmp_path, [("send_decision", "old-2", {
        "send_id": "old-2", "client_id": " client-a", "number": "310-555-0142", "message_class": "informational",
        "purpose": "p", "decision": "allow", "reason": None, "evidence": [], "t": now, "text_sha256": "0" * 64})])
    out = w.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="mc-r"),
                           w.cd.config(CLIENT))
    assert (out["action"], out["reason"]) == ("do_not_send", "texted_within_5_minutes") and w.provider.deliveries == []


def test_a_consent_record_with_no_readable_person_closes_the_log(tmp_path):
    w = _legacy_world(tmp_path, [("consent", "bad-1", {
        "event": {"kind": "inbound_sms", "t": 1, "client_id": CLIENT, "number": "garbage", "text": "STOP"},
        "event_id": "bad-1", "actor": "sms_gateway", "received_t": 1})])
    assert w.fd.closed is True
    r = _send(w)
    assert (r.decision, r.reason) == ("block", "store_closed")


def test_a_legacy_sent_result_in_a_raw_spelling_counts_as_a_recent_text(tmp_path):
    now = int(VClock().now().timestamp())
    for result, action in (("sent", "do_not_send"), ("failed", "sent")):
        w = _legacy_world(tmp_path / result, [("send_result", "old-3", {
            "send_id": "old-3", "client_id": "Client-A", "number": "13105550142", "result": result, "t": now})])
        out = w.fd.missed_call("voice_gateway", dict(caller(), client_id=CLIENT, missed_call_id="mc-s"),
                               w.cd.config(CLIENT))
        assert out["action"] == action, result


@pytest.mark.parametrize("kind, actor, extra", [
    ("carrier_opt_out", "sms_gateway", {}), ("number_reassigned", "compliance_38", {}),
    ("staff_review", "dashboard", {"reviewer": "Reviewer One", "ruling": "opt_out"})])
def test_a_newer_carrier_reassignment_or_reviewer_opt_out_clears_an_unfiled_stop(tmp_path, kind, actor, extra):
    w = World(tmp_path, DedupingProvider())
    _unfiled_stop(w, "e3")
    w.clock.advance(5)
    w.fd.record_event(actor, dict({"event_id": "k-1", "kind": kind, "client_id": CLIENT, "number": NUM}, **extra))
    assert w.fd.status()["opt_outs_unfiled"] == 0 and not w.fd.opt_out_arriving(CLIENT, NUM)
    assert w.fd.blocked(CLIENT, NUM)


def test_the_decision_refuses_a_raw_key_even_with_the_log_closed(tmp_path):
    w = World(tmp_path, DedupingProvider())
    w.fd.log.close("test")
    with pytest.raises(TypeError, match="ConsentKey"):
        w.fd._decide((CLIENT, NUM), "informational", "probe", 0)


def test_a_conflicting_opt_out_keeps_its_derived_id_format(tmp_path):
    """The derived id of an opt-out under a reused id hashes its fields with sorted keys (records already on file
    use it): the same event re-delivered lands on the same record."""
    import hashlib
    import json
    w = World(tmp_path, DedupingProvider())
    _stop(w, "e1", "hello there")                               # e1 is held by another event
    out = _stop(w, "e1")
    fields = {"actor": "sms_gateway", "event": {"kind": "inbound_sms", "client_id": CLIENT, "number": NUM,
                                                 "text": "STOP"}}
    want = "e1#conflict-" + hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()[:16]
    assert out["record_id"] == want
    assert _stop(w, "e1")["duplicate"] is True


@pytest.mark.parametrize("send_id, key", [(None, None), (7, None), ("ok-1", 7), ("ok-1", b"k")])
def test_a_send_id_or_key_that_is_not_text_is_refused(tmp_path, send_id, key):
    w = World(tmp_path, DedupingProvider())
    with pytest.raises(FrontDeskError) as e:
        w.fd.send(CLIENT, NUM, "informational", "hi", send_id, FROM, "p", idempotency_key=key)
    assert (e.value.status, e.value.code) == (422, "FD_ID_RESERVED")
    assert w.provider.submits == []


@pytest.mark.parametrize("first, second", [(NUM, NUM), ("not a number", "not a number")])
def test_a_missed_call_redelivered_for_another_client_is_refused(tmp_path, first, second):
    w = World(tmp_path, DedupingProvider())
    body = dict(caller(), missed_call_id="mc-c")
    w.fd.missed_call("voice_gateway", dict(body, caller_id=first, client_id=CLIENT), w.cd.config(CLIENT))
    with pytest.raises(FrontDeskError) as e:
        w.fd.missed_call("voice_gateway", dict(body, caller_id=second, client_id="client-b"), w.cd.config(CLIENT))
    assert (e.value.status, e.value.code) == (409, "FD_TEXTBACK_ID_TAKEN")
