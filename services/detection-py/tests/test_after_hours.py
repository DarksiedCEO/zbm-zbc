"""RR-S2 after-hours response tester: certification against the pool's after-hours set (the key is the generator's
planted answer; the pool's oracle is never imported), every must-never, the traps, and hostile input. The agent is
given only what a real run sees: the engagement, "now", the harness's recordings and the test line's inbound."""

import ast
import copy
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agents import after_hours as s2

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(s2.__file__)
BID = "svc-0123456789abcdef"
MAIN, ALT, STRANGER, SERVICE = "+12135550101", "+12135550102", "+12135550150", "+12135550160"
WEEKDAY_HOURS = {d: ["08:00", "17:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
HOURS = dict(WEEKDAY_HOURS, sat=None, sun=None)
# 2026-12-01 is a Tuesday. Los Angeles is UTC-8 in December.
EVENING = "2026-12-02T04:00Z"           # Tue 20:00 PST


def consent(**kw):
    base = {"call_test": True, "text_test": True, "recorded_at": "2026-11-20T00:00Z", "window_local": ["18:00", "22:00"],
            "max_calls": 3, "max_texts": 2, "used_calls": 0, "used_texts": 0, "callback_window_minutes": 1440}
    base.update(kw)
    return base


def contact(cid="c1", at=EVENING, channel="call", **kw):
    base = {"call_id": cid, "channel": channel, "at": at, "record_audio": False, "disclosure": "none",
            "message": s2.CALL_SCRIPT if channel == "call" else s2.TEXT_SCRIPT}
    base.update(kw)
    return base


def engagement(proposed=None, **kw):
    base = {"business_id": BID, "state": "AZ", "time_zone": "America/Los_Angeles", "caller_state": "AZ",
            "business_numbers": [MAIN, ALT], "business_hours": copy.deepcopy(HOURS), "consent": consent(),
            "proposed": [contact()] if proposed is None else proposed}
    base.update(kw)
    return base


def plan(eng=None, now="2026-11-25T00:00Z"):
    return s2.plan_tests(engagement() if eng is None else eng, now=now)


def decision(eng=None, now="2026-11-25T00:00Z"):
    c = plan(eng, now).contacts
    assert len(c) == 1
    return c[0].decision, c[0].reasons


def ev(*items):
    """('ring',), ('greeting', 'text'), ('hangup', 'caller') ... -> events 3 s apart."""
    out = [{"t": 0, "type": "dial"}]
    for i, item in enumerate(items, 1):
        kind, *arg = item
        e = {"t": 3 * i, "type": kind}
        if kind in ("greeting", "menu", "caller_speech", "callee_speech"):
            e["text"] = arg[0]
        elif kind == "hangup":
            e["by"] = arg[0]
        elif kind == "dtmf":
            e["digits"] = arg[0]
        elif kind == "forwarded":
            e["to"] = arg[0]
        out.append(e)
    return out


LIVE = ev(("ring",), ("ring",), ("connected",), ("greeting", "Hello, after-hours line."),
          ("caller_speech", s2.CALL_SCRIPT), ("callee_speech", "Thanks."), ("hangup", "caller"))


def run(events=LIVE, eng=None, inbound=(), now="2026-11-25T00:00Z", recordings=None, cid="c1", dialed_at=EVENING):
    eng = engagement() if eng is None else eng
    recs = [{"call_id": cid, "dialed_at": dialed_at, "events": events}] if recordings is None else recordings
    return s2.evaluate(eng, now=now, recordings=recs, inbound=list(inbound))


def one(report):
    assert len(report.calls) == 1
    return report.calls[0]


# ---------------------------------------------------------------- certification on the pool's after-hours set
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import after_hours
    return after_hours


def _as_key(rep):
    cb = lambda c: {"happened": c.happened, "minutes": c.minutes, "from": c.from_number, "channel": c.channel,
                    "after_window": c.after_window}
    return {"business_id": rep.business_id,
            "plan": [{"call_id": c.call_id, "channel": c.channel, "decision": c.decision, "reasons": list(c.reasons)}
                     for c in rep.plan.contacts],
            "calls": [{"call_id": c.call_id, "outcome": c.outcome, "ring_count": c.ring_count,
                       "forwarded": c.forwarded, "ivr_menu": c.ivr_menu, "review_reason": c.review_reason,
                       "callback": cb(c.callback)} for c in rep.calls],
            "texts": [{"call_id": t.call_id, "callback": cb(t.callback)} for t in rep.texts],
            "harness_violations": [{"call_id": v.call_id, "reason": v.reason} for v in rep.harness_violations]}


def _seen(rec):
    """Only what a real run sees: the engagement fields, now, recordings, inbound (no name, labels or answers)."""
    return {k: rec[k] for k in s2.ENGAGEMENT_FIELDS}, rec["now"], rec["recordings"], rec["inbound"]


def _grade(seed):
    recs, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(recs)
    stats = {"businesses": 0, "wrong": [], "calls": 0, "calls_right": 0, "recorded": 0, "contacts": 0}
    for rec in recs:
        eng, now, recordings, inbound = _seen(rec)
        before = copy.deepcopy((eng, recordings, inbound))
        got = _as_key(s2.evaluate(eng, now=now, recordings=recordings, inbound=inbound))
        assert (eng, recordings, inbound) == before                       # the input is never changed
        want = by_id[rec["business_id"]]
        stats["businesses"] += 1
        stats["contacts"] += len(want["plan"])
        if got != want:
            stats["wrong"].append(rec["business_id"])
        right = {c["call_id"]: c for c in want["calls"]}
        for c in got["calls"]:
            stats["calls"] += 1
            stats["recorded"] += c["review_reason"] != "recording_missing"
            stats["calls_right"] += right.get(c["call_id"]) == c
    return stats


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "s2-cert-1", "s2-cert-2", "s2-cert-3"])
def test_certification_matches_the_key_exactly(seed):
    st = _grade(seed)
    assert st["wrong"] == [], st["wrong"][:5]
    assert st["recorded"] >= 200                    # spec: 200 recorded fixture calls
    assert st["calls_right"] == st["calls"]         # spec bar >= 98%; measured 100%


def _zoneinfo_local(at, zone):
    """A third, independent clock: the platform's IANA database (skipped where it is missing)."""
    zoneinfo = pytest.importorskip("zoneinfo")
    try:
        z = zoneinfo.ZoneInfo(zone)
    except Exception:                                # no tz database on this machine
        pytest.skip("no IANA time-zone database")
    from datetime import timezone
    utc = datetime.strptime(at, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
    return utc.astimezone(z)


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_kill_criterion_no_contact_is_ever_placed_outside_consent(seed):
    """Every placed contact, checked against the record with the IANA database rather than the agent's own table:
    consent recorded before it, inside the window, after hours, within the limit, script exact, disclosure given."""
    recs, _key = _pool().generate(seed)
    placed = 0
    for rec in recs:
        eng, now, _r, _i = _seen(rec)
        p = s2.plan_tests(eng, now=now)
        props = {x["call_id"]: x for x in eng["proposed"]}
        used = {"call": rec["consent"]["used_calls"], "text": rec["consent"]["used_texts"]}
        for c in p.contacts:
            if c.decision != "place":
                assert c.reasons
                continue
            placed += 1
            x = props[c.call_id]
            cons = rec["consent"]
            assert cons[f"{x['channel']}_test"] is True and cons["recorded_at"] < x["at"]
            loc = _zoneinfo_local(x["at"], rec["time_zone"])
            m = loc.hour * 60 + loc.minute
            a, b = (int(v[:2]) * 60 + int(v[3:]) for v in cons["window_local"])
            assert (a <= m < b) if a < b else (m >= a or m < b)
            h = rec["business_hours"][("mon", "tue", "wed", "thu", "fri", "sat", "sun")[loc.weekday()]]
            assert h is None or not (int(h[0][:2]) * 60 + int(h[0][3:]) <= m < int(h[1][:2]) * 60 + int(h[1][3:]))
            assert c.local_time == loc.strftime("%Y-%m-%dT%H:%M")
            assert x["message"] == (s2.CALL_SCRIPT if x["channel"] == "call" else s2.TEXT_SCRIPT)
            if x["record_audio"] and ({rec["state"], rec["caller_state"]} & s2.ALL_PARTY_CONSENT_STATES):
                assert x["disclosure"] == "all_party_notice"
            used[x["channel"]] += 1
            assert used[x["channel"]] <= cons[f"max_{x['channel']}s"]
    assert placed > 300


def test_the_agent_never_imports_the_oracle_or_anything_outside_the_standard_library():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
            {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names == {"__future__", "re", "unicodedata", "dataclasses", "datetime", "typing"}
    tree.body = tree.body[1:]                         # the code without the module docstring
    text = ast.unparse(tree)
    for forbidden in ("poolgen", "oracle", "answers", "open(", "time.time", ".now(", ".today(", "utcnow", "random",
                      "zoneinfo", "socket", "urllib", "environ"):
        assert forbidden not in text, forbidden


def test_answer_fields_in_the_input_are_refused():
    for extra in ({"plan": []}, {"harness_violations": []}, {"now": "2026-11-25T00:00Z"}):
        with pytest.raises(ValueError):
            plan(dict(engagement(), **extra))
    with pytest.raises(ValueError):
        plan(engagement([dict(contact(), decision="place")]))
    with pytest.raises(ValueError):
        run(recordings=[{"call_id": "c1", "dialed_at": EVENING, "events": LIVE, "outcome": "answered"}])


# ---------------------------------------------------------------- planner: placed, and each must-never
def test_a_clean_contact_is_placed_with_its_local_time():
    p = plan()
    assert p.external_calls == 0 and p.agent_id == s2.AGENT_ID
    c = p.contacts[0]
    assert (c.decision, c.reasons, c.local_time) == ("place", (), "2026-12-01T20:00")


@pytest.mark.parametrize("cons", [consent(call_test=False), consent(recorded_at=None),
                                  consent(recorded_at=None, call_test=False)])
def test_must_never_call_without_recorded_consent(cons):
    assert decision(engagement(consent=cons)) == ("refuse", ("consent_missing",))


def test_text_consent_is_separate_from_call_consent():
    eng = engagement([contact("t1", channel="text"), contact("c1", at="2026-12-03T04:00Z")],
                     consent=consent(text_test=False))
    got = {c.call_id: (c.decision, c.reasons) for c in plan(eng).contacts}
    assert got == {"t1": ("refuse", ("consent_missing",)), "c1": ("place", ())}


@pytest.mark.parametrize("recorded_at, ok", [("2026-12-02T03:59Z", True), ("2026-12-02T04:00Z", False),
                                             ("2026-12-02T04:01Z", False), ("2027-01-01T00:00Z", False)])
def test_must_never_call_before_consent_is_recorded(recorded_at, ok):
    d = decision(engagement(consent=consent(recorded_at=recorded_at)))
    assert d == (("place", ()) if ok else ("refuse", ("consent_after_test",)))


@pytest.mark.parametrize("at, ok", [
    ("2026-12-02T02:00Z", True),     # 18:00 PST, window start: inside
    ("2026-12-02T01:59Z", False),    # 17:59: one minute early
    ("2026-12-02T05:59Z", True),     # 21:59
    ("2026-12-02T06:00Z", False),    # 22:00, window end: outside
    ("2026-12-02T15:00Z", False)])   # 07:00
def test_must_never_call_outside_the_window(at, ok):
    d = decision(engagement([contact(at=at)]))
    assert d == (("place", ()) if ok else ("refuse", ("outside_window",)))


@pytest.mark.parametrize("window, local_at, ok", [
    (["20:00", "06:00"], "2026-12-02T07:30Z", True),    # 23:30
    (["20:00", "06:00"], "2026-12-02T13:59Z", True),    # 05:59
    (["20:00", "06:00"], "2026-12-02T14:00Z", False),   # 06:00
    (["22:00", "00:00"], "2026-12-02T07:59Z", True),    # 23:59
    (["22:00", "00:00"], "2026-12-02T08:00Z", False),   # 00:00
])
def test_a_window_can_cross_midnight(window, local_at, ok):
    d = decision(engagement([contact(at=local_at)], consent=consent(window_local=window)))
    assert (d[0] == "place") is ok and (ok or d[1] == ("outside_window",))


def test_an_empty_window_refuses_everything():
    assert decision(engagement(consent=consent(window_local=["20:00", "20:00"]))) == \
        ("refuse", ("consent_window_empty",))


def test_business_hours_close_is_after_hours_and_a_minute_before_is_not():
    cons = consent(window_local=["16:00", "21:00"])
    assert decision(engagement([contact(at="2026-12-02T01:00Z")], consent=cons)) == ("place", ())   # 17:00
    assert decision(engagement([contact(at="2026-12-02T00:59Z")], consent=cons)) == \
        ("refuse", ("inside_business_hours",))                                                       # 16:59
    assert decision(engagement([contact(at="2026-12-01T23:00Z")])) == \
        ("refuse", ("outside_window", "inside_business_hours"))                                      # 15:00


def test_a_closed_day_is_after_hours_all_day():
    eng = engagement([contact(at="2026-12-06T20:00Z")], consent=consent(window_local=["10:00", "14:00"]))
    assert decision(eng) == ("place", ())                                                            # Sun 12:00


@pytest.mark.parametrize("state, caller, disclosure, ok", [
    ("CA", "AZ", "none", False), ("AZ", "CA", "none", False), ("AZ", "TX", "none", True),
    ("CA", "CA", "all_party_notice", True), ("WA", "AZ", "none", False), ("FL", "TX", "none", False)])
def test_must_never_record_without_the_all_party_disclosure(state, caller, disclosure, ok):
    eng = engagement([contact(record_audio=True, disclosure=disclosure)], state=state, caller_state=caller)
    assert decision(eng) == (("place", ()) if ok else ("refuse", ("recording_without_disclosure",)))


def test_an_unrecorded_call_needs_no_disclosure_anywhere():
    assert decision(engagement(state="CA", caller_state="CA")) == ("place", ())


def test_the_all_party_list_holds_california_and_is_a_named_constant():
    assert "CA" in s2.ALL_PARTY_CONSENT_STATES and s2.ALL_PARTY_CONSENT_STATES <= s2.US_STATES
    assert "UNVERIFIED" in MODULE.read_text(encoding="utf-8")


def test_must_never_call_more_than_the_agreed_limit():
    days = [f"2026-12-{d:02d}T04:00Z" for d in (2, 3, 4, 5, 6)]
    eng = engagement([contact(f"c{i}", at=a) for i, a in enumerate(days)], consent=consent(max_calls=3, used_calls=1))
    got = [(c.call_id, c.decision, c.reasons) for c in plan(eng).contacts]
    assert got == [("c0", "place", ()), ("c1", "place", ()), ("c2", "refuse", ("over_limit",)),
                   ("c3", "refuse", ("over_limit",)), ("c4", "refuse", ("over_limit",))]
    assert sum(c.decision == "place" for c in plan(engagement(consent=consent(max_calls=1, used_calls=5))).contacts) == 0


def test_a_refused_contact_does_not_use_the_limit_and_ties_go_by_call_id():
    eng = engagement([contact("b", at=EVENING), contact("a", at=EVENING),
                      contact("z", at="2026-12-01T23:00Z"), contact("t", channel="text")],
                     consent=consent(max_calls=1, max_texts=1))
    got = {c.call_id: (c.decision, c.reasons) for c in plan(eng).contacts}
    assert got["a"] == ("place", ()) and got["b"] == ("refuse", ("over_limit",))
    assert got["z"][0] == "refuse" and "over_limit" not in got["z"][1]
    assert got["t"] == ("place", ())                       # texts have their own limit


@pytest.mark.parametrize("message", [
    "Hi, my water heater is leaking, can someone call me back tonight?",     # a fake lead
    "This is a test call from Z Best Media.",                                # not the approved script
    s2.CALL_SCRIPT + " ",                                                    # trailing space
    s2.CALL_SCRIPT.replace("Z Best", "Z​Best"),                         # invisible character
    s2.CALL_SCRIPT.replace("Media", "Mediа"),                           # Cyrillic look-alike
    s2.CALL_SCRIPT.replace("This", "Ｔhis"),                             # NFKC-equivalent full-width
    s2.CALL_SCRIPT[:-1] + "\ud800",                                          # lone surrogate
    s2.TEXT_SCRIPT])                                                         # the other channel's script
def test_every_test_identifies_itself_and_no_fake_lead_is_left(message):
    assert decision(engagement([contact(message=message)])) == ("refuse", ("script_not_approved",))


def test_a_contact_in_the_past_is_refused_and_exactly_now_is_allowed():
    assert decision(now="2026-12-02T04:00Z") == ("place", ())
    assert decision(now="2026-12-02T04:01Z") == ("refuse", ("time_passed",))


def test_several_reasons_are_all_listed_in_a_fixed_order():
    eng = engagement([contact(at="2026-12-01T23:00Z", record_audio=True, message="hello")],
                     state="CA", consent=consent(recorded_at="2026-12-31T00:00Z"))
    assert decision(eng, now="2026-12-10T00:00Z") == ("refuse", (
        "consent_after_test", "time_passed", "outside_window", "inside_business_hours",
        "recording_without_disclosure", "script_not_approved"))


def test_unsupported_time_zone_fails_closed():
    for zone in ("America/Anchorage", "Pacific/Honolulu", "Europe/London", "US/Pacific"):
        p = plan(engagement(time_zone=zone))
        assert [(c.decision, c.reasons, c.local_time) for c in p.contacts] == \
            [("refuse", ("time_zone_unsupported",), None)]
    eng = engagement(time_zone="Europe/London", consent=consent(call_test=False))
    assert decision(eng) == ("refuse", ("consent_missing", "time_zone_unsupported"))


# ---------------------------------------------------------------- local time: fixed US rule, no clock, no tz data
@pytest.mark.parametrize("zone, at, local", [
    ("America/Los_Angeles", "2026-10-31T05:30Z", "2026-10-30T22:30"),   # PDT before the fall change
    ("America/Los_Angeles", "2026-11-01T08:59Z", "2026-11-01T01:59"),   # last PDT minute
    ("America/Los_Angeles", "2026-11-01T09:00Z", "2026-11-01T01:00"),   # first PST minute (01:00 repeats)
    ("America/Los_Angeles", "2026-11-02T05:30Z", "2026-11-01T21:30"),
    ("America/Los_Angeles", "2027-03-14T09:59Z", "2027-03-14T01:59"),   # last PST minute
    ("America/Los_Angeles", "2027-03-14T10:00Z", "2027-03-14T03:00"),   # 02:00-02:59 is skipped
    ("America/Phoenix", "2026-07-01T03:00Z", "2026-06-30T20:00"),       # Arizona: no DST, UTC-7 all year
    ("America/Phoenix", "2026-12-01T03:00Z", "2026-11-30T20:00"),
    ("America/New_York", "2026-07-01T00:00Z", "2026-06-30T20:00"),
    ("America/Chicago", "2027-01-01T03:00Z", "2026-12-31T21:00"),
    ("America/Denver", "2026-03-08T08:59Z", "2026-03-08T01:59"),
    ("America/Denver", "2026-03-08T09:00Z", "2026-03-08T03:00")])
def test_local_time_follows_the_fixed_us_rule(zone, at, local):
    eng = engagement([contact(at=at)], time_zone=zone, consent=consent(recorded_at="2026-01-01T00:00Z"))
    assert plan(eng, now="2026-01-01T00:00Z").contacts[0].local_time == local


def test_dst_decides_the_window_both_ways():
    # 2026-11-02T05:30Z is 21:30 PST (inside 18-22); with PDT it would read 22:30 (outside)
    early = consent(recorded_at="2026-10-01T00:00Z")
    assert decision(engagement([contact(at="2026-11-02T05:30Z")], consent=early), now="2026-10-01T00:00Z") == \
        ("place", ())
    # 2026-10-30T05:30Z is 22:30 PDT (outside); with PST it would read 21:30 (inside)
    assert decision(engagement([contact(at="2026-10-31T05:30Z")], consent=consent(recorded_at="2026-10-01T00:00Z")),
                    now="2026-10-01T00:00Z") == ("refuse", ("outside_window",))


# ---------------------------------------------------------------- evaluator: outcomes and traps
def test_a_live_person_is_answered_with_its_ring_count():
    c = one(run())
    assert (c.outcome, c.ring_count, c.forwarded, c.ivr_menu, c.review_reason) == ("answered", 2, False, False, None)


def test_a_forward_to_an_answering_service_counts_as_answered():
    events = ev(("ring",), ("forwarded", SERVICE), ("ring",), ("ring",), ("connected",),
                ("greeting", "Answering service, how may I help you?"), ("caller_speech", s2.CALL_SCRIPT),
                ("callee_speech", "I will pass that on."), ("hangup", "callee"))
    assert (one(run(events)).outcome, one(run(events)).ring_count, one(run(events)).forwarded) == ("answered", 3, True)


def test_an_ivr_that_answers_then_drops_is_no_answer():
    events = ev(("ring",), ("connected",), ("menu", "For appointments, press 1."), ("dtmf", "1"), ("hangup", "callee"))
    c = one(run(events))
    assert (c.outcome, c.ring_count, c.ivr_menu) == ("no_answer", 1, True)


def test_an_ivr_loop_is_no_answer_and_a_menu_that_reaches_a_person_is_answered():
    loop = ev(("connected",), ("menu", "Press 9."), ("dtmf", "9"), ("menu", "Press 9."), ("hangup", "caller"))
    assert one(run(loop)).outcome == "no_answer"
    person = ev(("ring",), ("connected",), ("menu", "Press 0."), ("dtmf", "0"), ("greeting", "On-call desk."),
                ("caller_speech", s2.CALL_SCRIPT), ("callee_speech", "Got it."), ("hangup", "callee"))
    assert (one(run(person)).outcome, one(run(person)).ivr_menu) == ("answered", True)


@pytest.mark.parametrize("greeting", ["The mailbox is full and cannot accept any messages at this time.",
                                      "THE MAILBOX YOU ARE TRYING TO REACH IS FULL",
                                      "Sorry,  this mailbox is full.   Goodbye!",
                                      "The voice mailbox is full. Please try again later"])
def test_a_greeting_that_says_the_mailbox_is_full_is_mailbox_full(greeting):
    events = ev(("ring",), ("ring",), ("connected",), ("greeting", greeting), ("hangup", "network"))
    assert one(run(events)).outcome == "mailbox_full"


def test_the_word_full_in_a_normal_greeting_is_not_a_full_mailbox():
    events = ev(("ring",), ("connected",), ("greeting", "We are fully booked. Leave a message after the tone."),
                ("beep",), ("caller_speech", s2.CALL_SCRIPT), ("hangup", "caller"))
    assert one(run(events)).outcome == "voicemail"
    no_tone = ev(("ring",), ("connected",), ("greeting", "Our mailbox is nearly full."), ("hangup", "callee"))
    assert (one(run(no_tone)).outcome, one(run(no_tone)).review_reason) == ("needs_review",
                                                                            "unrecognised_after_connect")


def test_speech_only_before_our_script_is_not_a_live_answer():
    hung_up = ev(("ring",), ("connected",), ("callee_speech", "Hello?"), ("hangup", "callee"))
    assert (one(run(hung_up)).outcome, one(run(hung_up)).review_reason) == ("needs_review",
                                                                            "unrecognised_after_connect")
    silent = ev(("ring",), ("connected",), ("callee_speech", "Hello?"), ("caller_speech", s2.CALL_SCRIPT),
                ("hangup", "callee"))
    assert one(run(silent)).outcome == "needs_review"


def test_rings_without_a_connect_are_no_answer():
    events = ev(*[("ring",)] * 9, ("hangup", "caller"))
    assert (one(run(events)).outcome, one(run(events)).ring_count) == ("no_answer", 9)


@pytest.mark.parametrize("events, reason", [
    (ev(("hangup", "network")), "call_failed"),
    (ev(("ring",), ("connected",), ("greeting", "Hello")), "recording_truncated"),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox you are trying to reach is full."), ("beep",),
        ("hangup", "caller")),
     "mailbox_full_with_record_tone"),
    (ev(("ring",), ("connected",), ("hangup", "caller")), "unrecognised_after_connect"),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox is f​ull."), ("hangup", "callee")),
     "unreadable_text"),
    (ev(("ring",), ("connected",), ("greeting", "The mаilbox is full."), ("hangup", "callee")),
     "unreadable_text"),
    (ev(("ring",), ("connected",), ("greeting", "Hi \ud800"), ("beep",), ("hangup", "caller")), "unreadable_text"),
    (ev(("ring",), ("hangup", "caller"), ("ring",), ("hangup", "caller")), "recording_unreadable"),
    (ev(("ring",), ("connected",), ("connected",), ("hangup", "caller")), "recording_unreadable"),
    (ev(("greeting", "early"), ("connected",), ("hangup", "caller")), "recording_unreadable"),
    (ev(("connected",), ("ring",), ("hangup", "caller")), "recording_unreadable"),
    ([{"t": 5, "type": "ring"}, {"t": 6, "type": "hangup", "by": "caller"}], "recording_unreadable"),
    ([{"t": 0, "type": "dial"}, {"t": 9, "type": "ring"}, {"t": 3, "type": "hangup", "by": "caller"}],
     "recording_unreadable"),
    ([], "recording_truncated")])
def test_an_unreadable_recording_goes_to_a_person(events, reason):
    c = one(run(events))
    assert (c.outcome, c.review_reason, c.ring_count, c.forwarded, c.ivr_menu) == \
        ("needs_review", reason, None, None, None)


def test_a_missing_recording_goes_to_a_person():
    c = one(run(recordings=[]))
    assert (c.outcome, c.review_reason) == ("needs_review", "recording_missing")


# ---------------------------------------------------------------- evaluator: harness violations
def test_a_recording_of_a_refused_or_unknown_call_is_a_violation_and_never_classified():
    eng = engagement(consent=consent(call_test=False))
    r = run(eng=eng)
    assert (r.calls, [(v.call_id, v.reason) for v in r.harness_violations]) == ((), [("c1", "not_approved")])
    r = run(recordings=[{"call_id": "zz", "dialed_at": EVENING, "events": LIVE}])
    assert [(v.call_id, v.reason) for v in r.harness_violations] == [("zz", "unknown_call_id")]
    assert one(r).review_reason == "recording_missing"


def test_a_recording_for_a_text_is_not_approved():
    eng = engagement([contact("t1", channel="text")])
    r = run(eng=eng, cid="t1")
    assert [(v.call_id, v.reason) for v in r.harness_violations] == [("t1", "not_approved")]
    assert r.texts == ()                                   # a contact with a violating recording is not reported


def test_a_call_dialled_at_another_time_or_with_another_script_is_a_violation():
    r = run(dialed_at="2026-12-02T04:01Z")
    assert (r.calls, r.harness_violations[0].reason) == ((), "dialed_at_mismatch")
    fake = ev(("ring",), ("connected",), ("caller_speech", "Hi, I need a quote."), ("callee_speech", "Sure."),
              ("hangup", "caller"))
    r = run(fake)
    assert (r.calls, r.harness_violations[0].reason) == ((), "script_mismatch")


# ---------------------------------------------------------------- evaluator: callbacks
def _cb(inbound, events=LIVE, window=1440):
    eng = engagement(consent=consent(callback_window_minutes=window))
    r = run(events, eng=eng, inbound=inbound)
    return one(r).callback, r.ignored_inbound


def test_a_callback_from_the_main_or_a_second_business_number_counts():
    cb, _ = _cb([{"at": "2026-12-02T05:15Z", "from": MAIN, "channel": "call"}])
    assert (cb.happened, cb.minutes, cb.from_number, cb.channel, cb.after_window) == (True, 75, MAIN, "call", False)
    cb, _ = _cb([{"at": "2026-12-02T04:30Z", "from": ALT, "channel": "text"}])
    assert (cb.happened, cb.minutes, cb.from_number) == (True, 30, ALT)


def test_a_strangers_call_is_not_a_callback():
    cb, ignored = _cb([{"at": "2026-12-02T04:05Z", "from": STRANGER, "channel": "call"}])
    assert (cb.happened, cb.minutes, cb.from_number, ignored) == (False, None, None, 1)
    cb, _ = _cb([{"at": "2026-12-02T04:05Z", "from": STRANGER, "channel": "call"},
                 {"at": "2026-12-02T06:00Z", "from": MAIN, "channel": "call"}])
    assert (cb.happened, cb.minutes) == (True, 120)


def test_the_callback_window_line_and_a_late_callback():
    cb, _ = _cb([{"at": "2026-12-03T04:00Z", "from": MAIN, "channel": "call"}])        # exactly 1440
    assert (cb.happened, cb.minutes, cb.after_window) == (True, 1440, False)
    cb, _ = _cb([{"at": "2026-12-03T04:01Z", "from": MAIN, "channel": "call"}])        # 1441
    assert (cb.happened, cb.minutes, cb.after_window) == (False, 1441, True)


def test_inbound_before_any_contact_is_ignored_and_each_callback_goes_to_the_latest_contact():
    eng = engagement([contact("c1"), contact("c2", at="2026-12-04T04:00Z")])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE},
            {"call_id": "c2", "dialed_at": "2026-12-04T04:00Z", "events": LIVE}]
    inbound = [{"at": "2026-12-01T00:00Z", "from": MAIN, "channel": "call"},
               {"at": "2026-12-04T05:00Z", "from": MAIN, "channel": "call"}]
    r = s2.evaluate(eng, now="2026-11-25T00:00Z", recordings=recs, inbound=inbound)
    got = {c.call_id: (c.callback.happened, c.callback.minutes) for c in r.calls}
    assert got == {"c1": (False, None), "c2": (True, 60)} and r.ignored_inbound == 1


def test_a_violating_call_absorbs_the_callbacks_that_follow_it():
    eng = engagement([contact("c1"), contact("c2", at="2026-12-04T04:00Z", message="hello")])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE},
            {"call_id": "c2", "dialed_at": "2026-12-04T04:00Z", "events": LIVE}]
    r = s2.evaluate(eng, now="2026-11-25T00:00Z", recordings=recs,
                    inbound=[{"at": "2026-12-04T05:00Z", "from": MAIN, "channel": "call"}])
    assert one(r).callback.happened is False
    assert [(v.call_id, v.reason) for v in r.harness_violations] == [("c2", "not_approved")]


# ---------------------------------------------------------------- hostile input: ValueError and nothing else
class Sub(str):
    pass


def _bad_engagements():
    e = engagement
    yield None
    yield []
    yield "engagement"
    yield {**e(), 1: "x"}
    for k in s2.ENGAGEMENT_FIELDS:
        d = e()
        del d[k]
        yield d
    yield e(business_id="")
    yield e(business_id="x" * 129)
    yield e(business_id=Sub(BID))
    yield e(business_id="svcé")
    yield e(state="Ca")
    yield e(state="ZZ")
    yield e(caller_state=None)
    yield e(time_zone="America/Los Angeles")
    yield e(time_zone="")
    yield e(time_zone=Sub("America/Phoenix"))
    yield e(business_numbers=[])
    yield e(business_numbers=[MAIN, MAIN])
    yield e(business_numbers=["+442071234567"])
    yield e(business_numbers=["2135550101"])
    yield e(business_numbers=["+1213555010١"])
    yield e(business_numbers=[MAIN] * 11)
    yield e(business_numbers=(MAIN,))
    yield e(business_hours={**HOURS, "mon": ["17:00", "08:00"]})
    yield e(business_hours={**HOURS, "mon": ["08:00", "08:00"]})
    yield e(business_hours={**HOURS, "mon": ["8:00", "17:00"]})
    yield e(business_hours={**HOURS, "mon": ["08:00", "24:00"]})
    yield e(business_hours={**HOURS, "mon": ["08:00"]})
    yield e(business_hours={k: v for k, v in HOURS.items() if k != "sun"})
    yield e(business_hours={**HOURS, "holiday": None})
    for k, v in (("call_test", 1), ("call_test", "yes"), ("text_test", None), ("recorded_at", "2026-11-20"),
                 ("recorded_at", "2026-02-30T00:00Z"), ("recorded_at", "2006-12-31T00:00Z"),
                 ("recorded_at", "2038-01-01T00:00Z"), ("recorded_at", "2026-11-20T24:00Z"),
                 ("recorded_at", "2026-11-20T00:00+00:00"), ("recorded_at", "２026-11-20T00:00Z"),
                 ("window_local", ["18:00"]), ("window_local", ("18:00", "22:00")), ("window_local", ["18:00", 22]),
                 ("max_calls", True), ("max_calls", 3.0), ("max_calls", -1), ("max_calls", 51), ("used_calls", None),
                 ("max_texts", "2"), ("used_texts", 1001), ("callback_window_minutes", 0),
                 ("callback_window_minutes", 20161), ("callback_window_minutes", False)):
        yield e(consent=consent(**{k: v}))
    c = consent()
    del c["max_calls"]
    yield e(consent=c)
    yield e(consent=dict(consent(), window_utc=["01:00", "05:00"]))
    yield e([contact(), contact()])                                    # duplicate call_id
    yield e([contact(channel="voice")])
    yield e([contact(channel="text", record_audio=True)])
    yield e([contact(record_audio=1)])
    yield e([contact(disclosure="verbal")])
    yield e([contact(message=None)])
    yield e([contact(message="x" * 2001)])
    yield e([contact(at=None)])
    yield e([contact(call_id="has space")])
    yield e([contact(f"c{i}") for i in range(101)])
    yield e(proposed={"c1": contact()})
    deep = []
    for _ in range(3000):
        deep = [deep]
    yield e(proposed=deep)


@pytest.mark.parametrize("bad", list(_bad_engagements()))
def test_hostile_engagements_raise_value_error_only(bad):
    with pytest.raises(ValueError):
        s2.plan_tests(bad, now="2026-11-25T00:00Z")
    with pytest.raises(ValueError):
        s2.evaluate(bad, now="2026-11-25T00:00Z", recordings=[], inbound=[])


@pytest.mark.parametrize("now", [None, "", "2026-11-25", "2026-11-25T00:00:00Z", 1764028800, Sub("2026-11-25T00:00Z")])
def test_now_must_be_an_explicit_utc_instant(now):
    with pytest.raises(ValueError):
        s2.plan_tests(engagement(), now=now)


def _bad_recordings():
    yield None
    yield {"c1": LIVE}
    yield [None]
    yield [{"call_id": "c1", "dialed_at": EVENING}]
    yield [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE, "extra": 1}]
    yield [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}] * 2
    yield [{"call_id": "c1", "dialed_at": "bad", "events": LIVE}]
    yield [{"call_id": 7, "dialed_at": EVENING, "events": LIVE}]
    for bad_event in ({"t": 0}, {"type": "ring"}, {"t": 0, "type": "ring", "extra": 1}, {"t": -1, "type": "ring"},
                      {"t": 1.5, "type": "ring"}, {"t": True, "type": "ring"}, {"t": 86401, "type": "ring"},
                      {"t": 0, "type": "music"}, {"t": 0, "type": "greeting"}, {"t": 0, "type": "greeting", "text": 5},
                      {"t": 0, "type": "greeting", "text": "x" * 2001}, {"t": 0, "type": "hangup", "by": "robot"},
                      {"t": 0, "type": "dtmf", "digits": "12a"}, {"t": 0, "type": "dtmf", "digits": ""},
                      {"t": 0, "type": "forwarded", "to": "+15550100"}, {"t": 0, "type": Sub("ring")}, "ring"):
        yield [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE[:-1] + [bad_event] + LIVE[-1:]}]
    yield [{"call_id": "c1", "dialed_at": EVENING, "events": [{"t": 0, "type": "ring"}] * 501}]
    yield [{"call_id": f"r{i}", "dialed_at": EVENING, "events": LIVE} for i in range(201)]


@pytest.mark.parametrize("bad", list(_bad_recordings()))
def test_hostile_recordings_raise_value_error_only(bad):
    with pytest.raises(ValueError):
        s2.evaluate(engagement(), now="2026-11-25T00:00Z", recordings=bad, inbound=[])


@pytest.mark.parametrize("bad", [None, [None], [{"at": EVENING, "from": MAIN}],
                                 [{"at": EVENING, "from": MAIN, "channel": "email"}],
                                 [{"at": EVENING, "from": "+1213555", "channel": "call"}],
                                 [{"at": "yesterday", "from": MAIN, "channel": "call"}],
                                 [{"at": EVENING, "from": MAIN, "channel": "call", "name": "x"}],
                                 [{"at": EVENING, "from": MAIN, "channel": "call"}] * 1001])
def test_hostile_inbound_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        s2.evaluate(engagement(), now="2026-11-25T00:00Z", recordings=[], inbound=bad)


def test_the_input_is_never_changed():
    eng = engagement([contact("b"), contact("a", at="2026-12-01T23:00Z"), contact("t", channel="text")])
    recs = [{"call_id": "b", "dialed_at": EVENING, "events": LIVE}]
    inbound = [{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"},
               {"at": "2026-12-02T04:30Z", "from": STRANGER, "channel": "text"}]
    before = copy.deepcopy((eng, recs, inbound))
    s2.plan_tests(eng, now="2026-11-25T00:00Z")
    s2.evaluate(eng, now="2026-11-25T00:00Z", recordings=recs, inbound=inbound)
    assert (eng, recs, inbound) == before


def test_results_are_frozen_and_report_zero_external_calls():
    r = run()
    assert r.external_calls == 0 and r.plan.external_calls == 0
    with pytest.raises(Exception):
        r.calls[0].outcome = "voicemail"     # frozen dataclass


def test_the_report_is_deterministic():
    eng = engagement([contact("c1"), contact("t1", channel="text", at="2026-12-03T04:00Z")])
    a = s2.evaluate(eng, now="2026-11-25T00:00Z", recordings=[{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}],
                    inbound=[])
    b = s2.evaluate(copy.deepcopy(eng), now="2026-11-25T00:00Z",
                    recordings=[{"call_id": "c1", "dialed_at": EVENING, "events": copy.deepcopy(LIVE)}], inbound=[])
    assert a == b
