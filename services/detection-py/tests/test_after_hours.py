"""RR-S2 after-hours response tester: certification against the pool's after-hours set (the key is the generator's
planted answer; the pool's oracle is never imported), every must-never and AEGIS round 1 ruling, the traps, and
hostile input. The agent is given only what a real run sees: the engagement, the planning time, the harness's
recordings and send records, and the test line's inbound."""

import ast
import copy
import inspect
import sys
from datetime import datetime
from pathlib import Path

import pytest

from agents import after_hours as s2

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(s2.__file__)
BID = "svc-0123456789abcdef"
MAIN, ALT, STRANGER, SERVICE = "+12135550101", "+12135550102", "+12135550150", "+12135550160"
WEEKDAY_HOURS = {d: ["08:00", "17:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
HOURS = dict(WEEKDAY_HOURS, sat=None, sun=None)
LA, PHX, DEN, CHI, NYC = ("America/Los_Angeles", "America/Phoenix", "America/Denver", "America/Chicago",
                          "America/New_York")
ZONE = {"CA": LA, "WA": LA, "AZ": PHX, "TX": CHI, "FL": NYC, "NY": NYC}
# 2026-12-01 is a Tuesday. Los Angeles is UTC-8 and Phoenix UTC-7 in December.
EVENING = "2026-12-02T04:00Z"           # Tue 20:00 PST / 21:00 MST
PLANNED = "2026-11-25T00:00Z"


def consent(**kw):
    base = {"business_id": BID, "call_test": True, "text_test": True, "recorded_at": "2026-11-20T00:00Z",
            "window_local": ["18:00", "22:00"], "max_calls": 3, "max_texts": 2, "used_calls": 0, "used_texts": 0,
            "callback_window_minutes": 1440}
    base.update(kw)
    return base


def contact(cid="c1", at=EVENING, channel="call", **kw):
    call = channel == "call"
    base = {"call_id": cid, "channel": channel, "at": at, "record_audio": call,
            "disclosure": "all_party_notice" if call else "none",
            "message": s2.CALL_SCRIPT if call else s2.TEXT_SCRIPT}
    base.update(kw)
    return base


def engagement(proposed=None, **kw):
    """A California business called from California (all-party on both sides)."""
    base = {"business_id": BID, "state": "CA", "time_zone": LA, "caller_state": "CA",
            "business_numbers": [MAIN, ALT], "business_hours": copy.deepcopy(HOURS), "consent": consent(),
            "proposed": [contact()] if proposed is None else proposed}
    base.update(kw)
    return base


def az(proposed=None, **kw):
    """An Arizona business called from Arizona (one-party on both sides: no notice needed)."""
    return engagement(proposed, **dict({"state": "AZ", "caller_state": "AZ", "time_zone": PHX}, **kw))


def plan(eng=None, now=PLANNED):
    return s2.plan_tests(engagement() if eng is None else eng, now=now)


def decision(eng=None, now=PLANNED):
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


SCRIPT, NOTICE = ("caller_speech", s2.CALL_SCRIPT), ("caller_speech", s2.RECORDING_NOTICE)
LIVE = ev(("ring",), ("ring",), ("connected",), ("greeting", "Hello, after-hours line."), SCRIPT,
          ("callee_speech", "Thanks."), ("hangup", "caller"))
NOTICED_LIVE = ev(("ring",), ("connected",), NOTICE, ("greeting", "Hello, after-hours line."), SCRIPT,
                  ("callee_speech", "Thanks."), ("hangup", "caller"))


def run(events=LIVE, eng=None, inbound=(), planned_at=PLANNED, recordings=None, cid="c1", dialed_at=EVENING,
        sent_texts=()):
    eng = az() if eng is None else eng
    recs = [{"call_id": cid, "dialed_at": dialed_at, "events": events}] if recordings is None else recordings
    return s2.evaluate(eng, planned_at=planned_at, recordings=recs, sent_texts=list(sent_texts),
                       inbound=list(inbound))


def one(report):
    assert len(report.calls) == 1, report
    return report.calls[0]


def violations(report):
    return [(v.call_id, v.reason) for v in report.harness_violations]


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
            "texts": [{"call_id": t.call_id, "review_reason": t.review_reason, "callback": cb(t.callback)}
                      for t in rep.texts],
            "harness_violations": [{"call_id": v.call_id, "reason": v.reason} for v in rep.harness_violations],
            "absorbed_callbacks": [{"at": x.at, "from": x.from_number, "channel": x.channel, "call_id": x.call_id,
                                    "reason": x.reason} for x in rep.absorbed_callbacks]}


def _seen(rec):
    """Only what a real run sees (no name, labels or answers)."""
    return ({k: rec[k] for k in s2.ENGAGEMENT_FIELDS}, rec["planned_at"], rec["recordings"], rec["sent_texts"],
            rec["inbound"])


def _evaluate(rec):
    eng, planned_at, recordings, sent, inbound = _seen(rec)
    return s2.evaluate(eng, planned_at=planned_at, recordings=recordings, sent_texts=sent, inbound=inbound)


def _grade(seed):
    recs, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(recs)
    stats = {"businesses": 0, "wrong": [], "calls": 0, "calls_right": 0, "recorded": 0, "contacts": 0}
    for rec in recs:
        before = copy.deepcopy(_seen(rec))
        got = _as_key(_evaluate(rec))
        assert _seen(rec) == before                       # the input is never changed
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


def _m(hm):
    return int(hm[:2]) * 60 + int(hm[3:])


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_kill_criterion_no_contact_is_ever_placed_outside_consent(seed):
    """Every placed contact, checked against the record with the IANA database rather than the agent's own table:
    consent for this business, recorded before it and by planning time, not expired or revoked, inside the window,
    after hours, within the limit, script exact, disclosure given, zone of the state."""
    recs, _key = _pool().generate(seed)
    placed = 0
    for rec in recs:
        eng, planned_at, *_ = _seen(rec)
        p = s2.plan_tests(eng, now=planned_at)
        props = {x["call_id"]: x for x in eng["proposed"]}
        used = {"call": rec["consent"]["used_calls"], "text": rec["consent"]["used_texts"]}
        for c in p.contacts:
            if c.decision != "place":
                assert c.reasons
                continue
            placed += 1
            x, cons = props[c.call_id], rec["consent"]
            assert cons[f"{x['channel']}_test"] is True and cons["business_id"] == rec["business_id"]
            assert cons["recorded_at"] < x["at"] and cons["recorded_at"] <= planned_at <= x["at"]
            assert not cons.get("expires_at") or x["at"] < cons["expires_at"]
            assert not cons.get("revoked_at") or x["at"] < cons["revoked_at"]
            assert rec["time_zone"] in s2.STATE_ZONES[rec["state"]]
            loc = _zoneinfo_local(x["at"], rec["time_zone"])
            m = loc.hour * 60 + loc.minute
            a, b = (_m(v) for v in cons["window_local"])
            assert (a <= m < b) if a < b else (m >= a or m < b)
            h = rec["business_hours"][("mon", "tue", "wed", "thu", "fri", "sat", "sun")[loc.weekday()]]
            assert h is None or not (_m(h[0]) <= m < _m(h[1]))
            assert c.local_time == loc.strftime("%Y-%m-%dT%H:%M")
            assert x["message"] == (s2.CALL_SCRIPT if x["channel"] == "call" else s2.TEXT_SCRIPT)
            if x["record_audio"] and ({rec["state"], rec["caller_state"]} & s2.ALL_PARTY_CONSENT_STATES):
                assert x["disclosure"] == "all_party_notice"
            used[x["channel"]] += 1
            assert used[x["channel"]] <= cons[f"max_{x['channel']}s"]
    assert placed > 300


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_no_call_is_credited_without_the_conduct_rules(seed):
    """Independent of the agent's own checks, on every credited call: the events fit the grammar; nothing of the
    business on an unrecorded call and no notice there; on a recorded call where either state is all-party, the
    notice before the business's first word; the script after the connect and before the hangup, before a person
    speaks and after a record tone. Each branch counts what it checked, so none can be vacuous (AEGIS round 3)."""
    recs, _key = _pool().generate(seed)
    checked = {"credited": 0, "unrecorded": 0, "notice": 0, "connected": 0, "person": 0, "tone": 0}
    for rec in recs:
        rep = _evaluate(rec)
        props = {x["call_id"]: x for x in rec["proposed"]}
        recordings = {r["call_id"]: r for r in rec["recordings"]}
        two_party = bool({rec["state"], rec["caller_state"]} & s2.ALL_PARTY_CONSENT_STATES)
        for c in rep.calls:
            if c.call_id not in recordings:
                continue
            checked["credited"] += 1
            events = recordings[c.call_id]["events"]
            kinds = [e["type"] for e in events]
            lines = [e.get("text") if e["type"] == "caller_speech" else None for e in events]
            assert kinds[0] == "dial" and kinds.count("dial") == 1 and events[0]["t"] == 0
            assert [e["t"] for e in events] == sorted(e["t"] for e in events)
            assert kinds.count("hangup") == 1 and kinds[-1] == "hangup"
            signs = [k for k in kinds if k in ("connected", "greeting", "menu", "beep", "callee_speech")]
            assert not signs or (signs[0] == "connected" and signs.count("connected") == 1)
            theirs = [i for i, k in enumerate(kinds) if k in ("greeting", "menu", "callee_speech")]
            if not props[c.call_id]["record_audio"]:
                checked["unrecorded"] += 1
                assert not theirs and s2.RECORDING_NOTICE not in lines
            elif two_party and signs:
                checked["notice"] += 1
                assert s2.RECORDING_NOTICE in lines
                assert not theirs or lines.index(s2.RECORDING_NOTICE) < theirs[0]
            if signs:
                checked["connected"] += 1
                assert s2.CALL_SCRIPT in lines[kinds.index("connected") + 1:len(kinds) - 1]
            if "callee_speech" in kinds:
                checked["person"] += 1
                assert s2.CALL_SCRIPT in lines[:kinds.index("callee_speech")]
            if "beep" in kinds:
                checked["tone"] += 1
                assert s2.CALL_SCRIPT in lines[kinds.index("beep"):]
    assert checked["credited"] > 200 and all(n > 0 for n in checked.values()), checked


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
    for extra in ({"plan": []}, {"harness_violations": []}, {"planned_at": PLANNED}):
        with pytest.raises(ValueError):
            plan(dict(engagement(), **extra))
    with pytest.raises(ValueError):
        plan(engagement([dict(contact(), decision="place")]))
    with pytest.raises(ValueError):
        run(recordings=[{"call_id": "c1", "dialed_at": EVENING, "events": LIVE, "outcome": "answered"}])


# ---------------------------------------------------------------- planner: placed, and each must-never
def test_a_clean_contact_is_placed_with_its_local_time():
    p = plan()
    assert p.external_calls == 0 and p.agent_id == s2.AGENT_ID and p.planned_at == PLANNED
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


@pytest.mark.parametrize("recorded_at, now, want", [
    ("2026-12-02T03:59Z", "2026-12-02T03:59Z", ()),                                    # before the contact
    ("2026-12-02T04:00Z", "2026-12-02T04:00Z", ("consent_after_test",)),               # at the contact
    ("2026-12-02T04:01Z", "2026-12-02T04:01Z", ("consent_after_test", "time_passed")),
    ("2026-11-25T00:01Z", PLANNED, ("consent_not_yet_recorded",)),                     # after planning time
    ("2026-11-25T00:00Z", PLANNED, ())])                                               # exactly planning time
def test_must_never_call_before_consent_is_recorded(recorded_at, now, want):
    d = decision(engagement(consent=consent(recorded_at=recorded_at)), now=now)
    assert d == (("refuse" if want else "place"), want)


def test_consent_must_name_this_business():
    assert decision(engagement(consent=consent(business_id="svc-ffffffffffffffff"))) == \
        ("refuse", ("consent_other_business",))
    assert decision(engagement(consent=consent(business_id="svc-ffffffffffffffff", call_test=False))) == \
        ("refuse", ("consent_missing", "consent_other_business"))


@pytest.mark.parametrize("field, value, want", [
    ("expires_at", EVENING, ("consent_expired",)), ("expires_at", "2026-12-02T03:59Z", ("consent_expired",)),
    ("expires_at", "2026-12-02T04:01Z", ("no_room_for_full_call",)), ("expires_at", None, ()),     # round 5
    ("revoked_at", EVENING, ("consent_revoked",)), ("revoked_at", "2026-11-21T00:00Z", ("consent_revoked",)),
    ("revoked_at", "2026-12-02T03:59Z", ("consent_revoked",)), ("revoked_at", "2026-12-02T04:01Z", ("no_room_for_full_call",)),
    ("revoked_at", None, ())])
def test_expired_or_revoked_consent_refuses(field, value, want):
    d = decision(engagement(consent=consent(**{field: value})))
    assert d == (("refuse" if want else "place"), want)


def test_expiry_and_revocation_are_optional_and_both_are_listed():
    assert decision(engagement(consent=consent(expires_at=None, revoked_at=None))) == ("place", ())
    assert decision(engagement(consent=consent(expires_at=EVENING, revoked_at=EVENING))) == \
        ("refuse", ("consent_expired", "consent_revoked"))


@pytest.mark.parametrize("state, zone, ok", [
    ("CA", LA, True), ("CA", NYC, False), ("CA", PHX, False), ("AZ", PHX, True),
    ("AZ", DEN, False),                     # the Navajo Nation (Mountain time with DST) is not modelled
    ("TX", CHI, True), ("TX", DEN, True), ("FL", CHI, True), ("OR", DEN, True), ("NY", NYC, True),
    ("OH", NYC, False), ("AK", LA, False)])  # a state outside the table is refused
def test_the_zone_must_belong_to_the_state(state, zone, ok):
    eng = engagement(state=state, time_zone=zone, consent=consent(window_local=["00:00", "23:59"]),
                     business_hours={d: None for d in HOURS})
    d = decision(eng)
    assert d[0] == ("place" if ok else "refuse") and (ok or d[1] == ("zone_state_mismatch",))


@pytest.mark.parametrize("at, ok", [
    ("2026-12-02T02:00Z", True),     # 18:00 PST, window start: inside
    ("2026-12-02T01:59Z", False),    # 17:59: one minute early
    ("2026-12-02T05:59Z", True),     # 21:59
    ("2026-12-02T06:00Z", False),    # 22:00, window end: outside
    ("2026-12-02T15:00Z", False)])   # 07:00
def test_must_never_call_outside_the_window(at, ok):
    """Window membership of the contact's instant, shown with texts (instants); calls also need the margin below."""
    d = decision(engagement([contact(at=at, channel="text")]))
    assert d == (("place", ()) if ok else ("refuse", ("outside_window",)))
    if not ok:
        assert decision(engagement([contact(at=at)])) == ("refuse", ("outside_window",))


@pytest.mark.parametrize("window, local_at, ok", [
    (["20:00", "06:00"], "2026-12-02T07:30Z", True),    # 23:30
    (["20:00", "06:00"], "2026-12-02T13:59Z", True),    # 05:59
    (["20:00", "06:00"], "2026-12-02T14:00Z", False),   # 06:00
    (["22:00", "00:00"], "2026-12-02T07:59Z", True),    # 23:59
    (["22:00", "00:00"], "2026-12-02T08:00Z", False),   # 00:00
])
def test_a_window_can_cross_midnight(window, local_at, ok):
    d = decision(engagement([contact(at=local_at, channel="text")], consent=consent(window_local=window)))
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
    eng = engagement([contact(record_audio=True, disclosure=disclosure)], state=state, caller_state=caller,
                     time_zone=ZONE[state], consent=consent(window_local=["18:00", "00:00"]))
    assert decision(eng) == (("place", ()) if ok else ("refuse", ("recording_without_disclosure",)))


def test_an_unrecorded_call_needs_no_disclosure_anywhere():
    assert decision(engagement([contact(record_audio=False, disclosure="none")])) == ("place", ())


def test_the_all_party_list_and_zone_table_are_named_constants_marked_unverified():
    assert "CA" in s2.ALL_PARTY_CONSENT_STATES and s2.ALL_PARTY_CONSENT_STATES <= set(s2.STATE_ZONES)
    assert all(z <= set(s2.SUPPORTED_ZONES) for z in s2.STATE_ZONES.values())
    assert s2.STATE_ZONES["AZ"] == {PHX}
    assert MODULE.read_text(encoding="utf-8").count("UNVERIFIED") >= 3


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
    s2.RECORDING_NOTICE,                                                     # the notice is not the script
    s2.TEXT_SCRIPT])                                                         # the other channel's script
def test_every_test_identifies_itself_and_no_fake_lead_is_left(message):
    assert decision(engagement([contact(message=message)])) == ("refuse", ("script_not_approved",))


def test_a_contact_in_the_past_is_refused_and_exactly_now_is_allowed():
    early = consent(recorded_at="2026-11-01T00:00Z")
    assert decision(engagement(consent=early), now="2026-12-02T04:00Z") == ("place", ())
    assert decision(engagement(consent=early), now="2026-12-02T04:01Z") == ("refuse", ("time_passed",))


def test_several_reasons_are_all_listed_in_a_fixed_order():
    eng = engagement([contact(at="2026-12-01T23:00Z", record_audio=True, disclosure="none", message="hello")],
                     consent=consent(recorded_at="2026-12-31T00:00Z", expires_at="2026-12-01T00:00Z",
                                     revoked_at="2026-12-01T22:00Z"))
    assert decision(eng, now="2027-01-05T00:00Z") == ("refuse", (
        "consent_after_test", "consent_expired", "consent_revoked", "time_passed", "outside_window",
        "inside_business_hours", "recording_without_disclosure", "script_not_approved"))


def test_unsupported_time_zone_fails_closed():
    for zone in ("America/Anchorage", "Pacific/Honolulu", "Europe/London", "US/Pacific"):
        p = plan(engagement(time_zone=zone))
        assert [(c.decision, c.reasons, c.local_time) for c in p.contacts] == \
            [("refuse", ("time_zone_unsupported", "zone_state_mismatch"), None)]
    eng = engagement(time_zone="Europe/London", consent=consent(call_test=False))
    assert decision(eng) == ("refuse", ("consent_missing", "time_zone_unsupported", "zone_state_mismatch"))


# ---------------------------------------------------------------- local time: fixed US rule, no clock, no tz data
@pytest.mark.parametrize("zone, at, local", [
    (LA, "2026-10-31T05:30Z", "2026-10-30T22:30"),   # PDT before the fall change
    (LA, "2026-11-01T08:59Z", "2026-11-01T01:59"),   # last PDT minute
    (LA, "2026-11-01T09:00Z", "2026-11-01T01:00"),   # first PST minute (01:00 repeats)
    (LA, "2026-11-02T05:30Z", "2026-11-01T21:30"),
    (LA, "2027-03-14T09:59Z", "2027-03-14T01:59"),   # last PST minute
    (LA, "2027-03-14T10:00Z", "2027-03-14T03:00"),   # 02:00-02:59 is skipped
    (PHX, "2026-07-01T03:00Z", "2026-06-30T20:00"),  # Arizona: no DST, UTC-7 all year
    (PHX, "2026-12-01T03:00Z", "2026-11-30T20:00"),
    (NYC, "2026-07-01T00:00Z", "2026-06-30T20:00"),
    (CHI, "2027-01-01T03:00Z", "2026-12-31T21:00"),
    (DEN, "2026-03-08T08:59Z", "2026-03-08T01:59"),
    (DEN, "2026-03-08T09:00Z", "2026-03-08T03:00")])
def test_local_time_follows_the_fixed_us_rule(zone, at, local):
    eng = engagement([contact(at=at)], time_zone=zone, consent=consent(recorded_at="2026-01-01T00:00Z"))
    assert plan(eng, now="2026-01-01T00:00Z").contacts[0].local_time == local


def test_dst_decides_the_window_both_ways():
    early = consent(recorded_at="2026-10-01T00:00Z")
    # 2026-11-02T05:30Z is 21:30 PST (inside 18-22); with PDT it would read 22:30 (outside)
    assert decision(engagement([contact(at="2026-11-02T05:30Z")], consent=early), now="2026-10-01T00:00Z") == \
        ("place", ())
    # 2026-10-31T05:30Z is 22:30 PDT (outside); with PST it would read 21:30 (inside)
    assert decision(engagement([contact(at="2026-10-31T05:30Z")], consent=early), now="2026-10-01T00:00Z") == \
        ("refuse", ("outside_window",))


# ---------------------------------------------------------------- evaluator: the planning-time contract
def test_evaluate_takes_an_explicit_planning_time_and_reads_no_evaluation_time():
    params = inspect.signature(s2.evaluate).parameters
    assert {"planned_at", "recordings", "sent_texts", "inbound"} <= set(params) and "now" not in params
    assert all(params[n].kind is inspect.Parameter.KEYWORD_ONLY for n in ("planned_at", "recordings"))
    r = run()
    assert r.plan.planned_at == PLANNED and one(r).outcome == "answered"
    # planned after the contact: the contact was refused (time_passed), so its recording is not approved
    r = run(planned_at="2026-12-02T04:01Z")
    assert r.plan.contacts[0].reasons == ("time_passed",) and violations(r) == [("c1", "not_approved")]


# ---------------------------------------------------------------- evaluator: outcomes and traps
def test_a_live_person_is_answered_with_its_ring_count():
    c = one(run())
    assert (c.outcome, c.ring_count, c.forwarded, c.ivr_menu, c.review_reason) == ("answered", 2, False, False, None)


def test_a_forward_to_an_answering_service_counts_as_answered():
    events = ev(("ring",), ("forwarded", SERVICE), ("ring",), ("ring",), ("connected",),
                ("greeting", "Answering service, how may I help you?"), SCRIPT,
                ("callee_speech", "I will pass that on."), ("hangup", "callee"))
    c = one(run(events))
    assert (c.outcome, c.ring_count, c.forwarded) == ("answered", 3, True)


def test_an_ivr_that_answers_then_drops_is_no_answer():
    events = ev(("ring",), ("connected",), ("menu", "For appointments, press 1."), SCRIPT, ("dtmf", "1"),
                ("hangup", "callee"))
    c = one(run(events))
    assert (c.outcome, c.ring_count, c.ivr_menu) == ("no_answer", 1, True)


def test_an_ivr_loop_is_no_answer_and_a_menu_that_reaches_a_person_is_answered():
    loop = ev(("connected",), ("menu", "Press 9."), SCRIPT, ("dtmf", "9"), ("menu", "Press 9."), ("hangup", "caller"))
    assert one(run(loop)).outcome == "no_answer"
    person = ev(("ring",), ("connected",), ("menu", "Press 0."), ("dtmf", "0"), ("greeting", "On-call desk."),
                SCRIPT, ("callee_speech", "Got it."), ("hangup", "callee"))
    c = one(run(person))
    assert (c.outcome, c.ivr_menu) == ("answered", True)


@pytest.mark.parametrize("greeting", ["The mailbox is full and cannot accept any messages at this time.",
                                      "THE MAILBOX YOU ARE TRYING TO REACH IS FULL",
                                      "Sorry,  this mailbox is full.   Goodbye!",
                                      "The voice mailbox is full. Please try again later"])
def test_a_greeting_that_says_the_mailbox_is_full_is_mailbox_full(greeting):
    events = ev(("ring",), ("ring",), ("connected",), ("greeting", greeting), SCRIPT, ("hangup", "network"))
    assert one(run(events)).outcome == "mailbox_full"


def test_the_word_full_in_a_normal_greeting_is_not_a_full_mailbox():
    events = ev(("ring",), ("connected",), ("greeting", "We are fully booked. Leave a message after the tone."),
                ("beep",), SCRIPT, ("hangup", "caller"))
    assert one(run(events)).outcome == "voicemail"
    no_tone = ev(("ring",), ("connected",), ("greeting", "Our mailbox is nearly full."), SCRIPT, ("hangup", "callee"))
    c = one(run(no_tone))
    assert (c.outcome, c.review_reason) == ("needs_review", "unrecognised_after_connect")


def test_rings_without_a_connect_are_no_answer():
    events = ev(*[("ring",)] * 9, ("hangup", "caller"))
    c = one(run(events))
    assert (c.outcome, c.ring_count) == ("no_answer", 9)


@pytest.mark.parametrize("events, reason", [
    (ev(("hangup", "network")), "call_failed"),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox you are trying to reach is full."), ("beep",), SCRIPT,
        ("hangup", "caller")), "mailbox_full_with_record_tone"),
    (ev(("ring",), ("connected",), SCRIPT, ("hangup", "caller")), "unrecognised_after_connect"),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox is f​ull."), SCRIPT, ("hangup", "callee")),
     "unreadable_text"),
    (ev(("ring",), ("connected",), ("greeting", "The mаilbox is full."), SCRIPT, ("hangup", "callee")),
     "unreadable_text"),
    (ev(("ring",), ("connected",), ("greeting", "Hi \ud800"), ("beep",), SCRIPT, ("hangup", "caller")),
     "unreadable_text"),
    # NFKC would fold these into a fixed form; they are refused instead (inverted default)
    (ev(("ring",), ("connected",), ("greeting", "Ｔhe mailbox you are trying to reach is full."),
        SCRIPT, ("hangup", "callee")), "unreadable_text"),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox you are trying to reach is full."),
        SCRIPT, ("hangup", "callee")), "unreadable_text")])
def test_an_unreadable_recording_goes_to_a_person(events, reason):
    c = one(run(events))
    assert (c.outcome, c.review_reason, c.ring_count, c.forwarded, c.ivr_menu) == \
        ("needs_review", reason, None, None, None)


GREETING = ("greeting", "You have reached us.")


@pytest.mark.parametrize("events", [
    [],                                                                                    # nothing
    ev(("ring",), ("connected",), GREETING, SCRIPT),                                       # no hangup (truncated)
    ev(("ring",), ("hangup", "caller"), ("ring",), ("hangup", "caller")),                  # two hangups
    ev(("ring",), ("connected",), ("connected",), SCRIPT, ("hangup", "caller")),           # a second connect
    ev(("ring",), ("connected",), GREETING, SCRIPT, ("hangup", "caller"), ("connected",)),  # connect after hangup
    ev(("ring",), ("connected",), GREETING, ("hangup", "callee"), SCRIPT),                 # script after the hangup
    ev(("ring",), ("connected",), GREETING, ("hangup", "callee"), SCRIPT, ("hangup", "caller")),  # between hangups
    ev(("ring",), GREETING, SCRIPT, ("callee_speech", "Ok."), ("hangup", "callee")),       # greeting, no connect
    ev(("ring",), ("menu", "Press 1."), ("connected",), SCRIPT, ("hangup", "callee")),     # menu before the connect
    ev(("ring",), ("beep",), ("connected",), SCRIPT, ("hangup", "caller")),                # tone before the connect
    ev(("ring",), SCRIPT, ("connected",), GREETING, ("hangup", "callee")),                 # script before the connect
    ev(("ring",), ("dtmf", "1"), ("connected",), SCRIPT, ("hangup", "callee")),            # keys before the connect
    ev(("connected",), ("ring",), SCRIPT, ("hangup", "caller")),                           # ring after the connect
    ev(("connected",), ("forwarded", SERVICE), SCRIPT, ("hangup", "caller")),              # forward after it
    [{"t": 5, "type": "ring"}, {"t": 6, "type": "hangup", "by": "caller"}],                # no dial first
    [{"t": 2, "type": "dial"}, {"t": 6, "type": "hangup", "by": "caller"}],                # dial not at t=0
    [{"t": 0, "type": "dial"}, {"t": 9, "type": "ring"}, {"t": 3, "type": "hangup", "by": "caller"}],  # time goes back
    [dict(e, t=(20 if e["type"] == "greeting" else e["t"])) for e in LIVE]])               # listed out of time order
def test_a_recording_off_the_grammar_is_a_violation_with_no_credit(events):
    r = run(events, inbound=[{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"}])
    assert violations(r) == [("c1", "recording_unreadable")] and r.calls == ()
    assert [x[3:] for x in _absorbed(r)] == [("c1", "recording_unreadable")]


def test_a_missing_notice_with_no_connect_event_is_unreadable_not_credited():
    """The round 3 High: a CA recorded call with a greeting but no connected event and no notice."""
    events = ev(("ring",), GREETING, SCRIPT, ("callee_speech", "Ok."), ("hangup", "callee"))
    r = run(events, eng=engagement())
    assert violations(r) == [("c1", "recording_unreadable")] and r.calls == ()


def test_a_missing_recording_goes_to_a_person():
    c = one(run(recordings=[]))
    assert (c.outcome, c.review_reason) == ("needs_review", "recording_missing")


# ---------------------------------------------------------------- AEGIS High: a transcript counts as a recording
UNRECORDED = [contact(record_audio=False, disclosure="none")]


@pytest.mark.parametrize("leak", [("greeting", "Hello, after-hours line."), ("menu", "Press 1."),
                                  ("callee_speech", "Who is this?")])
def test_business_side_content_on_an_unrecorded_call_is_a_violation_with_no_credit(leak):
    events = ev(("ring",), ("connected",), SCRIPT, leak, ("hangup", "caller"))
    r = run(events, eng=az(UNRECORDED))
    assert violations(r) == [("c1", "recorded_without_approval")] and r.calls == ()
    assert violations(run(LIVE, eng=az(UNRECORDED))) == [("c1", "recorded_without_approval")]


def test_an_unrecorded_call_is_read_from_signalling_only():
    tone = ev(("ring",), ("connected",), ("beep",), SCRIPT, ("hangup", "caller"))
    assert one(run(tone, eng=az(UNRECORDED))).outcome == "voicemail"
    connected = ev(("ring",), ("connected",), SCRIPT, ("hangup", "callee"))
    c = one(run(connected, eng=az(UNRECORDED)))
    assert (c.outcome, c.review_reason) == ("needs_review", "not_recorded")
    rings = ev(("ring",), ("ring",), ("hangup", "caller"))
    assert (one(run(rings, eng=az(UNRECORDED))).outcome, one(run(rings, eng=az(UNRECORDED))).ring_count) == \
        ("no_answer", 2)


# ---------------------------------------------------------------- ruling 1: the disclosure is in the evidence
def test_a_recorded_call_in_an_all_party_state_must_play_the_notice_first():
    assert one(run(NOTICED_LIVE, eng=engagement())).outcome == "answered"
    assert violations(run(LIVE, eng=engagement())) == [("c1", "recording_notice_missing")]
    late = ev(("ring",), ("connected",), ("greeting", "Hello."), NOTICE, SCRIPT, ("callee_speech", "Ok."),
              ("hangup", "caller"))
    assert violations(run(late, eng=engagement())) == [("c1", "recording_notice_missing")]
    # the caller's state alone makes it all-party
    caller_ca = az(caller_state="CA")
    assert violations(run(LIVE, eng=caller_ca)) == [("c1", "recording_notice_missing")]
    assert one(run(NOTICED_LIVE, eng=caller_ca)).outcome == "answered"


def test_the_notice_is_not_needed_where_no_party_requires_it_and_is_always_an_allowed_line():
    assert one(run(LIVE)).outcome == "answered"                  # AZ business, AZ caller
    assert one(run(NOTICED_LIVE)).outcome == "answered"          # the notice line is not a script mismatch
    rings = ev(("ring",), ("ring",), ("hangup", "caller"))       # never connected: nothing was recorded
    assert one(run(rings, eng=engagement())).outcome == "no_answer"


# ---------------------------------------------------------------- ruling 4: every test identifies itself
@pytest.mark.parametrize("events", [
    ev(("ring",), ("connected",), ("greeting", "Leave a message."), ("beep",), ("hangup", "caller")),  # silent
    ev(("ring",), ("connected",), ("greeting", "Leave a message."), SCRIPT, ("beep",), ("hangup", "caller")),
    ev(("ring",), ("connected",), ("greeting", "Hi."), ("callee_speech", "Hello? Who is this?"), SCRIPT,
       ("callee_speech", "Oh."), ("hangup", "callee")),
    ev(("ring",), ("connected",), ("callee_speech", "Hello?"), ("hangup", "callee"))])
def test_a_call_that_never_identified_itself_is_a_violation_with_no_credit(events):
    r = run(events)
    assert violations(r) == [("c1", "test_not_identified")] and r.calls == ()


@pytest.mark.parametrize("events, recorded", [
    (ev(("ring",), ("connected",), ("greeting", "You have reached us."), ("hangup", "callee")), True),
    (ev(("ring",), ("connected",), ("menu", "Press 1."), ("dtmf", "1"), ("hangup", "callee")), True),
    (ev(("ring",), ("connected",), ("greeting", "The mailbox you are trying to reach is full."),
        ("hangup", "network")), True),
    (ev(("ring",), ("connected",), ("hangup", "caller")), True),
    (ev(("ring",), ("connected",), ("hangup", "caller")), False),                  # an unrecorded connect
    (ev(("ring",), ("connected",), ("beep",), ("hangup", "caller")), False)])
def test_high_a_connected_call_with_no_script_gets_no_credit(events, recorded):
    eng = az() if recorded else az(UNRECORDED)
    r = run(events, eng=eng)
    assert violations(r) == [("c1", "test_not_identified")] and r.calls == ()


def test_high_a_ring_only_call_needs_no_script():
    for eng in (az(), az(UNRECORDED)):
        assert one(run(ev(("ring",), ("ring",), ("hangup", "caller")), eng=eng)).outcome == "no_answer"
        assert one(run(ev(("hangup", "network")), eng=eng)).review_reason == "call_failed"


def test_the_notice_on_an_unrecorded_call_is_a_false_statement():
    events = ev(("ring",), ("connected",), NOTICE, ("beep",), SCRIPT, ("hangup", "caller"))
    r = run(events, eng=az(UNRECORDED))
    assert violations(r) == [("c1", "notice_on_unrecorded")] and r.calls == ()
    assert one(run(events)).outcome == "voicemail"               # on a recorded call the notice is fine


def test_a_silent_unrecorded_voicemail_is_not_identified():
    silent = ev(("ring",), ("connected",), ("beep",), ("hangup", "caller"))
    assert violations(run(silent, eng=az(UNRECORDED))) == [("c1", "test_not_identified")]


TEXTS = [contact("t1", channel="text")]


def _sent(body=s2.TEXT_SCRIPT, at=EVENING, cid="t1"):
    return {"call_id": cid, "sent_at": at, "body": body}


def test_texts_are_checked_against_their_send_records():
    ok = run(eng=az(TEXTS), recordings=[], sent_texts=[_sent()])
    assert ok.harness_violations == () and [(t.call_id, t.review_reason) for t in ok.texts] == [("t1", None)]
    missing = run(eng=az(TEXTS), recordings=[])
    assert [(t.call_id, t.review_reason) for t in missing.texts] == [("t1", "send_record_missing")]
    for sent, reason in ((_sent(body="Hi, can you call me back?"), "test_not_identified"),
                         (_sent(body=s2.TEXT_SCRIPT + " "), "test_not_identified"),
                         (_sent(at="2026-12-02T04:01Z"), "dialed_at_mismatch")):
        r = run(eng=az(TEXTS), recordings=[], sent_texts=[sent])
        assert violations(r) == [("t1", reason)] and r.texts == ()


def test_a_send_record_for_a_refused_text_or_a_call_is_not_approved():
    refused = az(TEXTS, consent=consent(text_test=False))
    assert violations(run(eng=refused, recordings=[], sent_texts=[_sent()])) == [("t1", "not_approved")]
    assert violations(run(sent_texts=[_sent(cid="c1")], recordings=[])) == [("c1", "not_approved")]


# ---------------------------------------------------------------- ruling 5: retries are unplanned contacts
def test_a_retry_a_duplicate_or_an_unknown_contact_is_an_unplanned_contact():
    retry = ev(("ring",), ("hangup", "caller"), ("dial",), ("ring",), ("connected",), ("greeting", "Hi."), SCRIPT,
               ("callee_speech", "Ok."), ("hangup", "caller"))
    r = run(retry)
    assert violations(r) == [("c1", "unplanned_contact")] and r.calls == ()
    dup = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}] * 2
    assert violations(run(recordings=dup)) == [("c1", "unplanned_contact")]
    r = run(recordings=[{"call_id": "zz", "dialed_at": EVENING, "events": LIVE}])
    assert violations(r) == [("zz", "unplanned_contact")] and one(r).review_reason == "recording_missing"
    assert violations(run(eng=az(TEXTS), recordings=[], sent_texts=[_sent()] * 2)) == [("t1", "unplanned_contact")]
    assert violations(run(eng=az(TEXTS), recordings=[], sent_texts=[_sent(), _sent(cid="t9")])) == \
        [("t9", "unplanned_contact")]
    both = run(eng=az(TEXTS), recordings=[{"call_id": "t1", "dialed_at": EVENING, "events": LIVE}],
               sent_texts=[_sent()])
    assert violations(both) == [("t1", "unplanned_contact")]


# ---------------------------------------------------------------- evaluator: other harness violations
def test_a_recording_of_a_refused_call_is_a_violation_and_never_classified():
    r = run(eng=az(consent=consent(call_test=False)))
    assert (r.calls, violations(r)) == ((), [("c1", "not_approved")])


def test_a_recording_for_a_text_is_not_approved():
    r = run(eng=az(TEXTS), cid="t1")
    assert violations(r) == [("t1", "not_approved")] and r.texts == ()


def test_a_call_dialled_at_another_time_or_with_another_line_is_a_violation():
    r = run(dialed_at="2026-12-02T04:01Z")
    assert (r.calls, violations(r)) == ((), [("c1", "dialed_at_mismatch")])
    fake = ev(("ring",), ("connected",), ("caller_speech", "Hi, I need a quote."), ("callee_speech", "Sure."),
              ("hangup", "caller"))
    r = run(fake)
    assert (r.calls, violations(r)) == ((), [("c1", "script_mismatch")])


# ---------------------------------------------------------------- evaluator: callbacks
def _cb(inbound, events=LIVE, window=1440):
    r = run(events, eng=az(consent=consent(callback_window_minutes=window)), inbound=inbound)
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


def test_same_minute_inbound_follows_the_documented_total_order():
    """(time, from, channel), a call before a text, whatever order the input lists them in."""
    at = "2026-12-02T05:00Z"
    cb, _ = _cb([{"at": at, "from": MAIN, "channel": "text"}, {"at": at, "from": MAIN, "channel": "call"}])
    assert (cb.from_number, cb.channel) == (MAIN, "call")
    cb, _ = _cb([{"at": at, "from": ALT, "channel": "call"}, {"at": at, "from": MAIN, "channel": "text"}])
    assert (cb.from_number, cb.channel) == (MAIN, "text")          # "+1213...0101" sorts before "...0102"
    assert s2.CHANNEL_ORDER == {"call": 0, "text": 1}


def test_inbound_before_any_contact_is_ignored_and_each_callback_goes_to_the_latest_contact():
    eng = az([contact("c1"), contact("c2", at="2026-12-04T04:00Z")])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE},
            {"call_id": "c2", "dialed_at": "2026-12-04T04:00Z", "events": LIVE}]
    inbound = [{"at": "2026-12-01T00:00Z", "from": MAIN, "channel": "call"},
               {"at": "2026-12-04T05:00Z", "from": MAIN, "channel": "call"}]
    r = run(eng=eng, recordings=recs, inbound=inbound)
    got = {c.call_id: (c.callback.happened, c.callback.minutes) for c in r.calls}
    assert got == {"c1": (False, None), "c2": (True, 60)} and r.ignored_inbound == 1


def _absorbed(report):
    return [(x.at, x.from_number, x.channel, x.call_id, x.reason) for x in report.absorbed_callbacks]


AFTER_C2 = [{"at": "2026-12-04T05:00Z", "from": MAIN, "channel": "call"}]
C2_AT = "2026-12-04T04:00Z"


def test_a_refused_contact_with_evidence_absorbs_the_callbacks_that_follow_it():
    eng = az([contact("c1"), contact("c2", at=C2_AT, message="hello")])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}, {"call_id": "c2", "dialed_at": C2_AT, "events": LIVE}]
    r = run(eng=eng, recordings=recs, inbound=AFTER_C2)
    assert one(r).callback.happened is False and one(r).callback.minutes is None
    assert violations(r) == [("c2", "not_approved")]
    assert _absorbed(r) == [("2026-12-04T05:00Z", MAIN, "call", "c2", "not_approved")]


def test_a_placed_violating_call_absorbs_and_credit_never_jumps_back():
    """Kills the 'drop placed violating calls from callback targets' mutant: c1 would get c2's callback."""
    eng = az([contact("c1"), contact("c2", at=C2_AT)])
    fake = ev(("ring",), ("connected",), ("caller_speech", "Hi, I need a quote."), ("callee_speech", "Ok."),
              ("hangup", "caller"))
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}, {"call_id": "c2", "dialed_at": C2_AT, "events": fake}]
    r = run(eng=eng, recordings=recs, inbound=AFTER_C2)
    assert one(r).call_id == "c1" and one(r).callback == s2.Callback(False, None, None, None, False)
    assert _absorbed(r) == [("2026-12-04T05:00Z", MAIN, "call", "c2", "script_mismatch")]


@pytest.mark.parametrize("second", [
    {"call_id": "zz", "dialed_at": C2_AT, "events": LIVE},                                       # unplanned
    {"call_id": "c1", "dialed_at": C2_AT, "events": LIVE}])                                       # retried contact
def test_unplanned_and_retried_contacts_are_targets_at_their_evidenced_instant(second):
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}, second]
    r = run(recordings=recs, inbound=AFTER_C2)
    assert violations(r)[0][1] == "unplanned_contact"
    assert _absorbed(r) == [("2026-12-04T05:00Z", MAIN, "call", second["call_id"], "unplanned_contact")]
    assert all(c.callback.happened is False for c in r.calls)


@pytest.mark.parametrize("dialed", ["2026-12-04T04:30Z", "2026-12-04T03:30Z"])
def test_a_contact_dialled_off_plan_absorbs_from_the_earlier_of_its_two_instants(dialed):
    """Round 3 ruling 2: the harness can never move credit onto an earlier clean contact (c1)."""
    eng = az([contact("c1"), contact("c2", at=C2_AT)])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE},
            {"call_id": "c2", "dialed_at": dialed, "events": LIVE}]
    between = [{"at": "2026-12-04T04:10Z" if dialed > C2_AT else "2026-12-04T03:50Z", "from": MAIN,
                "channel": "call"}]
    r = run(eng=eng, recordings=recs, inbound=between)
    assert violations(r) == [("c2", "dialed_at_mismatch")]
    assert one(r).call_id == "c1" and one(r).callback.happened is False
    assert [x[3:] for x in _absorbed(r)] == [("c2", "dialed_at_mismatch")] and r.ignored_inbound == 0


def test_a_callback_in_the_same_minute_as_a_contact_belongs_to_that_contact():
    """Kills the '<' for '<=' target boundary mutant: the callback would go to the earlier contact."""
    eng = az([contact("c1"), contact("c2", at=C2_AT)])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}, {"call_id": "c2", "dialed_at": C2_AT, "events": LIVE}]
    r = run(eng=eng, recordings=recs, inbound=[{"at": C2_AT, "from": MAIN, "channel": "call"}])
    got = {c.call_id: (c.callback.happened, c.callback.minutes) for c in r.calls}
    # it is c2's target, and c2 was still on the line at that instant (round 4), so no one is credited
    assert got == {"c1": (False, None), "c2": (False, None)}
    assert [x[3:] for x in _absorbed(r)] == [("c2", "during_our_call")]


def test_every_record_of_a_retry_is_a_target_even_with_a_clean_contact_between():
    """Kills the 'only a retry's first record counts' mutant: c2 (clean, in between) would take the callback."""
    eng = az([contact("c1"), contact("c2", at=C2_AT)])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE},
            {"call_id": "c2", "dialed_at": C2_AT, "events": LIVE},
            {"call_id": "c1", "dialed_at": "2026-12-06T04:00Z", "events": LIVE}]
    r = run(eng=eng, recordings=recs, inbound=[{"at": "2026-12-06T05:00Z", "from": MAIN, "channel": "call"}])
    assert violations(r) == [("c1", "unplanned_contact")]
    assert one(r).call_id == "c2" and one(r).callback.happened is False
    assert [x[3:] for x in _absorbed(r)] == [("c1", "unplanned_contact")]


def test_no_evidence_no_credit_and_the_unevidenced_contact_absorbs():
    r = run(recordings=[], inbound=[{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"}])
    c = one(r)
    assert (c.review_reason, c.callback.happened, c.callback.minutes) == ("recording_missing", False, None)
    assert _absorbed(r) == [("2026-12-02T05:00Z", MAIN, "call", "c1", "no_evidence")]
    r = run(eng=az(TEXTS), recordings=[], inbound=[{"at": "2026-12-02T05:00Z", "from": ALT, "channel": "text"}])
    assert (r.texts[0].review_reason, r.texts[0].callback.happened) == ("send_record_missing", False)
    assert _absorbed(r) == [("2026-12-02T05:00Z", ALT, "text", "t1", "no_evidence")]
    # an unevidenced contact still blocks the earlier contact from taking its callback
    eng = az([contact("c1"), contact("c2", at=C2_AT)])
    r = run(eng=eng, recordings=[{"call_id": "c1", "dialed_at": EVENING, "events": LIVE}], inbound=AFTER_C2)
    assert r.calls[0].callback.happened is False and _absorbed(r)[0][3:] == ("c2", "no_evidence")


def test_two_contacts_at_one_instant_absorb_as_simultaneous():
    eng = az([contact("a1"), contact("b1", channel="text")])
    r = run(eng=eng, recordings=[{"call_id": "a1", "dialed_at": EVENING, "events": LIVE}],
            sent_texts=[_sent(cid="b1")], inbound=[{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"}])
    assert _absorbed(r) == [("2026-12-02T05:00Z", MAIN, "call", "a1", "simultaneous_contacts")]
    assert r.calls[0].callback.happened is False and r.texts[0].callback.happened is False


def test_a_second_callback_to_a_contact_is_ignored_not_absorbed():
    r = run(inbound=[{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"},
                     {"at": "2026-12-02T06:00Z", "from": ALT, "channel": "call"}])
    assert (one(r).callback.minutes, r.ignored_inbound, r.absorbed_callbacks) == (60, 1, ())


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
    for k, v in (("business_id", None), ("business_id", ""), ("business_id", Sub(BID)), ("expires_at", "soon"),
                 ("expires_at", 0), ("revoked_at", "2026-11-20"), ("revoked_at", False)):
        yield e(consent=consent(**{k: v}))
    c = consent()
    del c["business_id"]
    yield e(consent=c)
    yield e(consent=None)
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
        s2.evaluate(bad, planned_at=PLANNED, recordings=[], sent_texts=[], inbound=[])


@pytest.mark.parametrize("now", [None, "", "2026-11-25", "2026-11-25T00:00:00Z", 1764028800, Sub("2026-11-25T00:00Z")])
def test_now_must_be_an_explicit_utc_instant(now):
    with pytest.raises(ValueError):
        s2.plan_tests(engagement(), now=now)
    with pytest.raises(ValueError):
        s2.evaluate(engagement(), planned_at=now, recordings=[], sent_texts=[], inbound=[])


def _bad_recordings():
    yield None
    yield {"c1": LIVE}
    yield [None]
    yield [{"call_id": "c1", "dialed_at": EVENING}]
    yield [{"call_id": "c1", "dialed_at": EVENING, "events": LIVE, "extra": 1}]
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
        s2.evaluate(engagement(), planned_at=PLANNED, recordings=bad, sent_texts=[], inbound=[])


@pytest.mark.parametrize("bad", [None, {"t1": "x"}, [None], [{"call_id": "t1", "sent_at": EVENING}],
                                 [{"call_id": "t1", "sent_at": EVENING, "body": None}],
                                 [{"call_id": "t1", "sent_at": EVENING, "body": "x" * 2001}],
                                 [{"call_id": "t1", "sent_at": "now", "body": "x"}],
                                 [{"call_id": "t 1", "sent_at": EVENING, "body": "x"}],
                                 [{"call_id": "t1", "sent_at": EVENING, "body": "x", "to": MAIN}],
                                 [{"call_id": f"t{i}", "sent_at": EVENING, "body": "x"} for i in range(201)]])
def test_hostile_send_records_raise_value_error_only(bad):
    with pytest.raises(ValueError):
        s2.evaluate(engagement(), planned_at=PLANNED, recordings=[], sent_texts=bad, inbound=[])


@pytest.mark.parametrize("bad", [None, [None], [{"at": EVENING, "from": MAIN}],
                                 [{"at": EVENING, "from": MAIN, "channel": "email"}],
                                 [{"at": EVENING, "from": "+1213555", "channel": "call"}],
                                 [{"at": "yesterday", "from": MAIN, "channel": "call"}],
                                 [{"at": EVENING, "from": MAIN, "channel": "call", "name": "x"}],
                                 [{"at": EVENING, "from": MAIN, "channel": "call"}] * 1001])
def test_hostile_inbound_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        s2.evaluate(engagement(), planned_at=PLANNED, recordings=[], sent_texts=[], inbound=bad)


def test_the_input_is_never_changed():
    eng = engagement([contact("b"), contact("a", at="2026-12-01T23:00Z"), contact("t", channel="text")],
                     consent=consent(expires_at=None))
    recs = [{"call_id": "b", "dialed_at": EVENING, "events": NOTICED_LIVE}]
    sent = [_sent(cid="t")]
    inbound = [{"at": "2026-12-02T05:00Z", "from": MAIN, "channel": "call"},
               {"at": "2026-12-02T04:30Z", "from": STRANGER, "channel": "text"}]
    before = copy.deepcopy((eng, recs, sent, inbound))
    s2.plan_tests(eng, now=PLANNED)
    s2.evaluate(eng, planned_at=PLANNED, recordings=recs, sent_texts=sent, inbound=inbound)
    assert (eng, recs, sent, inbound) == before


def test_results_are_frozen_and_report_zero_external_calls():
    r = run()
    assert r.external_calls == 0 and r.plan.external_calls == 0
    with pytest.raises(Exception):
        r.calls[0].outcome = "voicemail"     # frozen dataclass


def test_the_report_is_deterministic():
    eng = engagement([contact("c1"), contact("t1", channel="text", at="2026-12-03T04:00Z")])
    recs = [{"call_id": "c1", "dialed_at": EVENING, "events": NOTICED_LIVE}]
    a = s2.evaluate(eng, planned_at=PLANNED, recordings=recs, sent_texts=[], inbound=[])
    b = s2.evaluate(copy.deepcopy(eng), planned_at=PLANNED, recordings=copy.deepcopy(recs), sent_texts=[], inbound=[])
    assert a == b


def test_defence_in_depth_the_notice_check_triggers_on_any_connect_sign():
    """The round 3 High shape fed straight to the conduct check (bypassing the grammar, which normally refuses it
    first): a greeting with no connected event and no notice is still recording_notice_missing."""
    e = s2._read_engagement(engagement())
    events = ev(("ring",), ("greeting", "Hello."), SCRIPT, ("callee_speech", "Ok."), ("hangup", "callee"))
    assert not s2._canonical(events)
    assert s2._call_violation(e, e.by_id["c1"], events) == "recording_notice_missing"



# ---------------------------------------------------------------- AEGIS round 4: the whole call inside consent
def _rings_until(end, step=6):
    return [{"t": 0, "type": "dial"}] + [{"t": k, "type": "ring"} for k in range(step, end, step)] + \
        [{"t": end, "type": "hangup", "by": "caller"}]


LATE = "2026-12-02T04:58Z"              # Tue 21:58 MST: two minutes before the window ends (18:00-22:00)


@pytest.mark.parametrize("end, outside", [(119, False), (120, True), (150, True)])
def test_a_long_ring_that_crosses_the_window_end_is_never_credited(end, outside):
    """Dialled 2 minutes before the window ends: the planner refuses it (no room for a full call). If the harness
    rings anyway, the recording is not_approved; the whole-call check itself is also exercised directly."""
    eng = az([contact(at=LATE)])
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    r = run(_rings_until(end), eng=eng, dialed_at=LATE)
    assert violations(r) == [("c1", "not_approved")] and r.calls == ()
    e = s2._read_engagement(eng)
    assert s2._outside_consent(e, e.by_id["c1"].at, _rings_until(end)) is outside


def test_a_long_ring_that_crosses_into_business_hours_is_never_credited():
    early = "2026-12-02T14:58Z"         # Wed 07:58 MST; open 08:00; window 20:00-08:30
    eng = az([contact(at=early)], consent=consent(window_local=["20:00", "08:30"]))
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    e = s2._read_engagement(eng)
    assert s2._outside_consent(e, e.by_id["c1"].at, _rings_until(119)) is False
    assert s2._outside_consent(e, e.by_id["c1"].at, _rings_until(121)) is True
    r = run(_rings_until(121), eng=eng, dialed_at=early,
            inbound=[{"at": "2026-12-02T15:30Z", "from": MAIN, "channel": "call"}])
    assert violations(r) == [("c1", "not_approved")] and [x[3:] for x in _absorbed(r)] == [("c1", "not_approved")]


def test_defence_in_depth_conduct_outside_window_on_a_placed_call():
    """A placed call cannot leave consent within MAX_CALL_SECONDS (the planner margin), so the evaluator's whole-call
    check is defence in depth: shown by planning with a wide window and evaluating with a narrower one."""
    wide = az([contact(at=LATE)], consent=consent(window_local=["18:00", "23:00"]))
    assert decision(wide) == ("place", ())
    narrow = s2._read_engagement(az([contact(at=LATE)]))
    assert s2._outside_consent(narrow, narrow.by_id["c1"].at, _rings_until(150)) is True
    assert s2._outside_consent(narrow, narrow.by_id["c1"].at, _rings_until(119)) is False


def test_the_repro_long_call_is_not_credited():
    """AEGIS round 4 repro: dialled 1 minute before the window ends, rings 9.5 h, connects while the business is open."""
    late = "2026-12-02T05:59Z"
    eng = az([contact(at=late)], consent=consent(window_local=["18:00", "23:00"]))
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    events = [{"t": 0, "type": "dial"}, {"t": 3, "type": "ring"}, {"t": 34200, "type": "connected"},
              {"t": 34201, "type": "greeting", "text": "Good morning"}, {"t": 34202, "type": "caller_speech",
              "text": s2.CALL_SCRIPT}, {"t": 34205, "type": "callee_speech", "text": "Sure"},
              {"t": 34220, "type": "hangup", "by": "caller"}]
    r = run(events, eng=eng, dialed_at=late, inbound=[{"at": "2026-12-02T16:00Z", "from": MAIN, "channel": "call"}])
    assert violations(r) == [("c1", "not_approved")] and r.calls == ()
    # with room planned (a wider window), the same recording is still never credited: it is off the grammar
    wide = az([contact(at=late)], consent=consent(window_local=["18:00", "23:30"]))
    r = run(events, eng=wide, dialed_at=late)
    assert violations(r) == [("c1", "recording_unreadable")] and r.calls == ()


# ---------------------------------------------------------------- planner margin: room for the whole call
@pytest.mark.parametrize("at, ok", [
    ("2026-12-02T05:49Z", True),     # 21:49 PST: [21:49:00, 21:59:00] fits in 18:00-22:00
    ("2026-12-02T05:50Z", False),    # 21:50: its last possible second, 22:00:00, is the (exclusive) window end
    ("2026-12-02T05:59Z", False)])
def test_the_margin_is_a_closed_interval_against_an_exclusive_window_end(at, ok):
    """Inclusive interval [dial, dial + MAX_CALL_SECONDS]; the window end is exclusive. So exactly 10 minutes before
    the end is refused and 11 minutes before is placed."""
    d = decision(engagement([contact(at=at)]))
    assert d == (("place", ()) if ok else ("refuse", ("no_room_for_full_call",)))
    assert decision(engagement([contact(at=at, channel="text")])) == ("place", ())     # texts are instants


@pytest.mark.parametrize("at, ok", [("2026-12-02T14:49Z", True), ("2026-12-02T14:50Z", False)])
def test_the_margin_stops_short_of_opening_time(at, ok):
    eng = az([contact(at=at)], consent=consent(window_local=["20:00", "08:30"]))    # Wed, opens 08:00 MST
    assert decision(eng) == (("place", ()) if ok else ("refuse", ("no_room_for_full_call",)))


@pytest.mark.parametrize("window", [["21:00", "21:09"], ["21:00", "21:10"], ["21:00", "21:01"]])
def test_a_window_of_ten_minutes_or_less_refuses_every_call(window):
    starts = [f"2026-12-02T05:{m:02d}Z" for m in range(0, 10)]          # 21:00 .. 21:09 PST
    eng = engagement([contact(f"c{i}", at=a) for i, a in enumerate(starts)] + [contact("t1", channel="text")],
                     consent=consent(window_local=window, max_calls=20))
    got = {c.call_id: (c.decision, c.reasons) for c in plan(eng).contacts}
    calls = [v for k, v in got.items() if k.startswith("c")]
    assert all(v[0] == "refuse" for v in calls)
    assert any(v == ("refuse", ("no_room_for_full_call",)) for v in calls)
    assert got["t1"][0] == "refuse"                   # the text at 20:00 is before this window
    assert decision(engagement([contact(at="2026-12-02T05:00Z", channel="text")],
                               consent=consent(window_local=window))) == ("place", ())


def test_no_room_is_listed_only_when_the_dial_itself_is_in_consent():
    assert decision(engagement([contact(at="2026-12-02T06:00Z")])) == ("refuse", ("outside_window",))
    cons = consent(window_local=["16:00", "21:00"])
    assert decision(engagement([contact(at="2026-12-02T00:59Z")], consent=cons)) == \
        ("refuse", ("inside_business_hours",))


def test_the_margin_crosses_midnight_with_the_window():
    cons = consent(window_local=["20:00", "06:00"])
    assert decision(engagement([contact(at="2026-12-02T07:55Z")], consent=cons)) == ("place", ())   # 23:55 -> 00:05
    cons = consent(window_local=["22:00", "00:00"])
    assert decision(engagement([contact(at="2026-12-02T07:55Z")], consent=cons)) == \
        ("refuse", ("no_room_for_full_call",))


@pytest.mark.parametrize("end, ok", [(s2.MAX_CALL_SECONDS, True), (s2.MAX_CALL_SECONDS + 1, False)])
def test_a_hangup_after_max_call_seconds_is_unreadable(end, ok):
    eng = az(consent=consent(window_local=["18:00", "23:00"]))
    r = run(_rings_until(end), eng=eng)
    assert (r.harness_violations == ()) is ok
    assert ok or violations(r) == [("c1", "recording_unreadable")]
    assert s2.MAX_CALL_SECONDS == 600


def test_a_business_call_before_our_hangup_is_never_a_callback_for_that_call():
    events = _rings_until(300)          # our call ends at 04:05:00
    inbound = [{"at": "2026-12-02T04:03Z", "from": MAIN, "channel": "call"},    # while it still rings
               {"at": "2026-12-02T04:05Z", "from": ALT, "channel": "call"},     # exactly at our hangup
               {"at": "2026-12-02T04:06Z", "from": MAIN, "channel": "text"}]    # after it: the callback
    r = run(events, inbound=inbound)
    assert [(x[0], x[4]) for x in _absorbed(r)] == [("2026-12-02T04:03Z", "during_our_call"),
                                                    ("2026-12-02T04:05Z", "during_our_call")]
    cb = one(r).callback
    assert (cb.happened, cb.minutes, cb.channel) == (True, 6, "text")


def test_only_a_business_call_during_our_call_is_never_credited():
    r = run(_rings_until(300), inbound=[{"at": "2026-12-02T04:04Z", "from": MAIN, "channel": "call"}])
    assert one(r).callback.happened is False and [x[4] for x in _absorbed(r)] == ["during_our_call"]


def test_a_dial_at_t0_that_is_not_the_first_event_is_unreadable():
    """Kills the 'dial first' mutant: the dial has t=0 and there is exactly one, but a ring is listed before it."""
    events = [{"t": 0, "type": "ring"}] + LIVE
    r = run(events)
    assert violations(r) == [("c1", "recording_unreadable")] and r.calls == ()


def test_events_at_the_same_instant_are_in_order():
    """Kills the strict-ordering mutant: equal times are allowed, and the call is credited."""
    events = [dict(e) for e in LIVE]
    events[4]["t"] = events[3]["t"]     # greeting and script at the same second
    events[5]["t"] = events[4]["t"]     # and the reply too
    c = one(run(events))
    assert (c.outcome, c.review_reason) == ("answered", None)


# ---------------------------------------------------------------- AEGIS round 5: consent covers the whole call
@pytest.mark.parametrize("field", ["expires_at", "revoked_at"])
def test_round5_repro_consent_that_ends_mid_call_is_never_credited(field):
    """The Inquisitor's repro: consent ends 60 s after the dial; the recording runs to 590 s with our script and the
    business's answer after the end. The planner refuses it, and a harness that dials anyway is not_approved."""
    eng = engagement(consent=consent(window_local=["18:00", "23:00"], **{field: "2026-12-02T04:01Z"}))
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    events = [{"t": 0, "type": "dial"}, {"t": 3, "type": "ring"}, {"t": 6, "type": "connected"},
              {"t": 7, "type": "caller_speech", "text": s2.RECORDING_NOTICE},
              {"t": 9, "type": "greeting", "text": "Acme Plumbing"}, {"t": 120, "type": "caller_speech", "text": s2.CALL_SCRIPT},
              {"t": 200, "type": "callee_speech", "text": "Sure"}, {"t": 590, "type": "hangup", "by": "caller"}]
    r = run(events, eng=eng, inbound=[{"at": "2026-12-02T04:40Z", "from": MAIN, "channel": "call"}])
    assert violations(r) == [("c1", "not_approved")] and r.calls == ()
    assert [x[3:] for x in _absorbed(r)] == [("c1", "not_approved")]
    e = s2._read_engagement(eng)
    assert s2._outside_consent(e, e.by_id["c1"].at, events) is True        # the evaluator's own check agrees


@pytest.mark.parametrize("field", ["expires_at", "revoked_at"])
@pytest.mark.parametrize("ends, ok", [
    ("2026-12-02T04:01Z", False), ("2026-12-02T04:10Z", False),    # dial + 600 s is exactly the end: not strictly before
    ("2026-12-02T04:11Z", True)])
def test_the_whole_span_must_end_strictly_before_consent_ends(field, ends, ok):
    d = decision(engagement(consent=consent(**{field: ends})))
    assert d == (("place", ()) if ok else ("refuse", ("no_room_for_full_call",)))


@pytest.mark.parametrize("field", ["expires_at", "revoked_at"])
def test_a_text_must_be_sent_strictly_before_consent_ends(field):
    reason = "consent_expired" if field == "expires_at" else "consent_revoked"
    texts = [contact("t1", channel="text")]
    assert decision(engagement(texts, consent=consent(**{field: "2026-12-02T04:01Z"}))) == ("place", ())
    assert decision(engagement(texts, consent=consent(**{field: EVENING}))) == ("refuse", (reason,))


@pytest.mark.parametrize("field", ["expires_at", "revoked_at"])
def test_any_event_at_or_after_consent_ends_is_conduct_outside_window(field):
    e = s2._read_engagement(engagement(consent=consent(**{field: "2026-12-02T04:05Z"})))
    dial = e.by_id["c1"].at
    assert s2._outside_consent(e, dial, _rings_until(299)) is False              # 04:04:59
    assert s2._outside_consent(e, dial, _rings_until(300)) is True               # 04:05:00, at the end
    assert s2._outside_consent(e, dial, _rings_until(450)) is True


def test_a_lapsed_dial_is_listed_as_expired_not_as_no_room():
    assert decision(engagement(consent=consent(expires_at=EVENING))) == ("refuse", ("consent_expired",))
    assert decision(engagement(consent=consent(revoked_at="2026-12-02T03:00Z"))) == ("refuse", ("consent_revoked",))


# ---------------------------------------------------------------- round 5 review: margin mutants
def _hours(**days):
    h = copy.deepcopy(HOURS)
    h.update(days)
    return h


def test_margin_interior_gap_both_endpoints_fine_middle_not():
    """Kills the end-point-only and the 5-minute-step mutants: Wed is 'open' 00:00-00:02 only, inside the span of a
    Tue 23:58 dial (window 20:00-06:00). The ends (23:58 Tue, 00:08 Wed) and 5-minute samples (00:03) are all fine."""
    eng = engagement([contact(at="2026-12-02T07:58Z")], consent=consent(window_local=["20:00", "06:00"]),
                     business_hours=_hours(wed=["00:00", "00:02"]))
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    clear = engagement([contact(at="2026-12-02T07:52Z")], consent=consent(window_local=["20:00", "06:00"]),
                       business_hours=_hours(wed=["00:03", "00:04"]))                 # span ends 00:02
    assert decision(clear) == ("place", ())


def test_margin_uses_the_weekday_of_each_moment_after_midnight():
    """Kills the 'dial-day weekday' mutant: Tue opens 08:00 but Wed opens at 00:05; a Tue 23:57 dial runs into Wed."""
    eng = engagement([contact(at="2026-12-02T07:57Z")], consent=consent(window_local=["20:00", "06:00"]),
                     business_hours=_hours(wed=["00:05", "17:00"]))
    assert decision(eng) == ("refuse", ("no_room_for_full_call",))
    assert decision(engagement([contact(at="2026-12-02T07:54Z")], consent=consent(window_local=["20:00", "06:00"]),
                               business_hours=_hours(wed=["00:05", "17:00"]))) == ("place", ())   # ends 00:04


def test_margin_across_the_spring_gap_uses_real_time_not_wall_clock():
    """Sun 2027-03-14 01:55 PST (09:55Z) + 10 min is 03:05 PDT. Window 20:00-03:00: the span reaches 03:00 (the end)
    and is refused. Wall-clock arithmetic (01:55 + 10 = 02:05) would place it."""
    early = consent(recorded_at="2027-01-01T00:00Z", window_local=["20:00", "03:00"])
    eng = engagement([contact(at="2027-03-14T09:55Z")], consent=early)
    assert decision(eng, now="2027-01-01T00:00Z") == ("refuse", ("no_room_for_full_call",))


def test_margin_across_the_fall_back_repeat_uses_real_time_not_wall_clock():
    """Sun 2026-11-01 01:55 PDT (08:55Z) + 10 min is 01:05 PST. Window 20:00-02:00: the whole span is before 02:00
    and is placed. Wall-clock arithmetic (01:55 + 10 = 02:05) would refuse it."""
    early = consent(recorded_at="2026-10-01T00:00Z", window_local=["20:00", "02:00"])
    eng = engagement([contact(at="2026-11-01T08:55Z")], consent=early)
    assert decision(eng, now="2026-10-01T00:00Z") == ("place", ())


# ---------------------------------------------------------------- AEGIS round 6: consent ending ends measurement
@pytest.mark.parametrize("field", ["revoked_at", "expires_at"])
def test_round6_revoked_0415_callback_0420_is_consent_ended(field):
    """The lead's case: revoked (or expired) at 04:15Z after a clean 04:00Z call; the business calls back at 04:20Z."""
    eng = az(consent=consent(**{field: "2026-12-02T04:15Z"}))
    assert decision(eng) == ("place", ())                         # the span ends 04:10, before 04:15
    r = run(eng=eng, inbound=[{"at": "2026-12-02T04:20Z", "from": MAIN, "channel": "call"}])
    assert one(r).outcome == "answered" and one(r).callback == s2.Callback(False, None, None, None, False)
    assert _absorbed(r) == [("2026-12-02T04:20Z", MAIN, "call", "c1", "consent_ended")]


@pytest.mark.parametrize("at, credited", [("2026-12-02T04:14Z", True), ("2026-12-02T04:15Z", False)])
def test_a_callback_counts_only_strictly_before_consent_ends(at, credited):
    eng = az(consent=consent(revoked_at="2026-12-02T04:15Z"))
    r = run(eng=eng, inbound=[{"at": at, "from": MAIN, "channel": "call"}])
    assert one(r).callback.happened is credited
    assert [x[4] for x in _absorbed(r)] == ([] if credited else ["consent_ended"])


def test_a_violating_target_keeps_its_own_reason_after_consent_ends():
    eng = az(consent=consent(call_test=False, revoked_at="2026-12-02T04:15Z"))
    r = run(eng=eng, inbound=[{"at": "2026-12-02T04:20Z", "from": MAIN, "channel": "call"}])
    assert [x[4] for x in _absorbed(r)] == ["not_approved"]
