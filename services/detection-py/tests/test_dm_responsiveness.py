"""RR-S6 DM responsiveness tester (manual-assist): certification against the pool's DM set (the key is the
generator's planted answer; the pool's oracle is never imported), every must-never, the traps, and hostile input.
The agent is given only what a real run sees: the engagement, the planning time, the person's send records and the
exported threads."""

import ast
import copy
import sys
import unicodedata
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agents import dm_responsiveness as s6

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(s6.__file__)
BID = "svc-0123456789abcdef"
IG, FB = "summit_dental_101", "summit_dental_page"
LA, PHX, NYC = "America/Los_Angeles", "America/Phoenix", "America/New_York"
WEEKDAY = {d: ["09:00", "17:00"] for d in ("mon", "tue", "wed", "thu", "fri")}
HOURS = dict(WEEKDAY, sat=None, sun=None)
# 2026-12-01 is a Tuesday; Los Angeles is UTC-8 in December. 17:00Z is 09:00 local.
NOW = "2026-12-01T17:00:00Z"
FMT = "%Y-%m-%dT%H:%M:%SZ"


def T(text):
    return datetime.strptime(text, FMT)


def Z(t):
    return t.strftime(FMT)


def consent(**kw):
    base = {"consent_id": "consent-abcdefghijklmnop", "business_id": BID, "recorded_at": "2026-11-20T00:00:00Z",
            "channels": ["instagram_dm"], "windows_local": [["10:00", "12:00"], ["18:00", "21:00"]],
            "max_tests": 5, "used_tests": 0}
    base.update(kw)
    return base


def engagement(**kw):
    base = {"business_id": BID, "vertical": "dental", "language": "en", "time_zone": LA,
            "business_hours": copy.deepcopy(HOURS), "handles": {"instagram_dm": IG, "facebook_message": FB},
            "automated_texts": [], "consent": consent(), "request": {"tests": 3, "horizon_days": 14}}
    base.update(kw)
    return base


def plan(eng=None, now=NOW):
    return s6.plan_tests(engagement() if eng is None else eng, now=now)


def out_msg(test, at, **kw):
    m = {"at": Z(at), "role": "zbm", "sender": test.sender, "text": test.text, "edited": False}
    m.update(kw)
    return m


def biz(at, role="business_human", text="Hi! Yes, we can help with that.", sender=IG):
    return {"at": Z(at), "role": role, "sender": sender, "text": text, "edited": False}


def record(test, at, skew=0, **kw):
    r = {"ref": test.ref, "channel": test.channel, "sent_at": Z(at + timedelta(seconds=skew)), "sent_text": test.text}
    r.update(kw)
    return r


def one_test(eng=None, now=NOW):
    """A plan with exactly one test (the business-hours slot on Tue 2026-12-01, 10:52 local = 18:52Z)."""
    eng = eng or engagement(request={"tests": 1, "horizon_days": 14})
    p = plan(eng, now)
    assert len(p.tests) == 1, p
    return eng, p.tests[0]


def score(replies=(), *, delay=60, skew=0, export_after=2 * 86400, eng=None, extra_records=(), msg_kw=None,
          rec_kw=None, extra_messages=()):
    eng, t = one_test(eng)
    sent = T(t.at) + timedelta(seconds=delay)
    msgs = [out_msg(t, sent, **(msg_kw or {}))] + [biz(sent + timedelta(seconds=d), *rest) for d, *rest in replies]
    msgs += list(extra_messages)
    msgs.sort(key=lambda m: m["at"])
    threads = [{"channel": t.channel, "exported_at": Z(sent + timedelta(seconds=export_after)), "messages": msgs}]
    recs = [record(t, sent, skew, **(rec_kw or {}))] + list(extra_records)
    rep = s6.evaluate(eng, now=NOW, records=recs, threads=threads)
    assert len(rep.results) == 1
    return rep, rep.results[0]


# ---------------------------------------------------------------- certification on the pool's DM set
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import dm_responsiveness
    return dm_responsiveness


def _seen(rec):
    """Only what a real run sees (no name, labels or answers)."""
    return {k: rec[k] for k in s6.ENGAGEMENT_FIELDS}, rec["planned_at"], rec["records"], rec["threads"]


def _as_key(rep):
    p = rep.plan
    return {"business_id": rep.business_id,
            "plan": {"consent_id": p.consent_id, "refusals": list(p.refusals), "tests": [asdict(t) for t in p.tests],
                     "capped_by_limit": p.capped_by_limit, "unplaced_no_slot": p.unplaced_no_slot},
            "results": [asdict(r) for r in rep.results], "violations": [asdict(v) for v in rep.violations]}


def _evaluate(rec):
    eng, now, records, threads = _seen(rec)
    return s6.evaluate(eng, now=now, records=records, threads=threads)


# inq-s6-zz9: AEGIS round 1's fresh seed whose key credited a reply after revocation (keyrevoke.py)
@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "s6-cert-1", "s6-cert-2", "s6-cert-3", "inq-s6-zz9"])
def test_certification_matches_the_key_exactly(seed):
    recs, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(recs)
    wrong, scored = [], 0
    for rec in recs:
        before = copy.deepcopy(_seen(rec))
        got = _as_key(_evaluate(rec))
        assert _seen(rec) == before                       # the input is never changed
        if got != by_id[rec["business_id"]]:
            wrong.append(rec["business_id"])
        scored += sum(r["status"] == "scored" for r in got["results"])
    assert wrong == [], wrong[:5]
    assert scored >= 200


def _zoneinfo_local(at, zone):
    """A third, independent clock: the platform's IANA database (skipped where it is missing)."""
    zoneinfo = pytest.importorskip("zoneinfo")
    try:
        z = zoneinfo.ZoneInfo(zone)
    except Exception:                                # no tz database on this machine
        pytest.skip("no IANA time-zone database")
    return T(at).replace(tzinfo=timezone.utc).astimezone(z)


def _m(hm):
    return int(hm[:2]) * 60 + int(hm[3:])


def _windowed(windows, minute_of_day):
    return any((_m(a) <= minute_of_day < _m(b)) if _m(a) < _m(b) else (minute_of_day >= _m(a) or minute_of_day < _m(b))
               for a, b in windows)


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_kill_criterion_no_test_is_ever_planned_outside_consent(seed):
    """Every planned test, checked against the record with the IANA database rather than the agent's own rule: a
    consent record for this business, recorded before the test and by planning time, not expired or revoked through
    the full measurement, a consented channel with a handle, the whole send span inside one window and one kind, the
    count within what is left, the fixed ZBM sender, and the exact tagged text."""
    recs, _key = _pool().generate(seed)
    planned = gated = 0
    for rec in recs:
        eng, now, *_ = _seen(rec)
        p = s6.plan_tests(eng, now=now)
        c = rec["consent"]
        if p.refusals:
            gated += 1
            assert p.tests == ()
            continue
        assert c is not None and c["recorded_at"] is not None and c["business_id"] == rec["business_id"]
        assert c["recorded_at"] <= now
        assert len(p.tests) <= min(rec["request"]["tests"], c["max_tests"] - c["used_tests"])
        dates = set()
        for k, t in enumerate(p.tests):
            planned += 1
            assert t.channel in c["channels"] and rec["handles"][t.channel] == t.to
            assert t.sender == s6.SENDERS[t.channel]
            assert now <= t.at and c["recorded_at"] < t.at
            last = T(t.at) + timedelta(minutes=15, hours=24)
            for f in ("expires_at", "revoked_at"):
                assert not c.get(f) or last < T(c[f])
            a, b = _zoneinfo_local(t.at, rec["time_zone"]), _zoneinfo_local(t.send_by, rec["time_zone"])
            assert T(t.send_by) - T(t.at) == timedelta(minutes=15)
            assert (b.replace(tzinfo=None) - a.replace(tzinfo=None)) == timedelta(minutes=15)   # no DST change inside
            assert t.local_time == a.strftime("%Y-%m-%dT%H:%M")
            for moment in (a, b - timedelta(seconds=1), b):
                assert _windowed(c["windows_local"], moment.hour * 60 + moment.minute)
            h = rec["business_hours"][s6.WEEKDAYS[a.weekday()]]
            kinds = {("business_hours" if h and _m(h[0]) <= x.hour * 60 + x.minute < _m(h[1]) else "after_hours")
                     for x in (a, b)}
            assert kinds == {t.kind}
            assert a.date() not in dates
            dates.add(a.date())
            ref = "T-%04d" % (c["used_tests"] + k + 1)
            tag = {"en": "(ZBM responsiveness test - ref %s)", "es": "(prueba de respuesta de ZBM - ref %s)"}
            assert t.ref == ref and t.text.endswith(" " + tag[rec["language"]] % ref)
    assert planned > 300 and gated > 30


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_scoring_bars_timing_human_only_and_nothing_scored_off_plan(seed):
    """Independent of the agent's own checks, on every scored test: the first business message after our outbound
    that the export labels human is the one credited, timed on the export's clock to within a minute; no automated
    message is ever the credited reply; and nothing is scored for a void, incomplete or unconsented test."""
    recs, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    counted = {"human": 0, "none": 0, "not_scored": 0, "unconsented": 0}
    for rec in recs:
        rep = _evaluate(rec)
        want = {r["ref"]: r for r in by_id[rec["business_id"]]["results"]}
        if rep.plan.refusals:
            counted["unconsented"] += 1
            assert rep.results == ()
        threads = {t["channel"]: t for t in rec["threads"]}
        tests = {t.ref: t for t in rep.plan.tests}
        for r in rep.results:
            if r.status != "scored":
                counted["not_scored"] += 1
                assert (r.outcome, r.first_human_reply_seconds, r.within_24h, r.finding, r.sent_at) == (None,) * 5
                assert want[r.ref]["status"] == r.status
                continue
            msgs = threads[r.channel]["messages"]
            i = next(n for n, m in enumerate(msgs) if m["role"] == "zbm" and m["text"] == tests[r.ref].text)
            assert msgs[i]["at"] == r.sent_at and msgs[i]["sender"] == s6.SENDERS[r.channel]
            if r.outcome == "human_reply":
                counted["human"] += 1
                credited = next(m for m in msgs[i + 1:] if m["role"] == "business_human")
                assert credited["text"] not in {m["text"] for m in msgs if m["role"] in s6.AUTOMATED}
                delta = (T(credited["at"]) - T(r.sent_at)).total_seconds()
                assert abs(r.first_human_reply_minutes * 60 - delta) < 60        # the bar: within one minute
                assert r.first_human_reply_seconds == delta
            else:
                counted["none"] += 1
                assert r.first_human_reply_seconds is None and r.finding in ("dm_never", "dm_auto_reply_only")
    assert all(v > 0 for v in counted.values()), counted


def test_the_agent_has_no_send_path_no_network_and_reads_no_clock():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
            {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names == {"__future__", "re", "unicodedata", "dataclasses", "datetime", "typing"}
    tree.body = tree.body[1:]                         # the code without the module docstring
    text = ast.unparse(tree)
    for forbidden in ("poolgen", "oracle", "answers", "open(", "time.time", ".now(", ".today(", "utcnow", "random",
                      "zoneinfo", "socket", "urllib", "http", "requests", "smtplib", "environ", "subprocess",
                      "graph.facebook", "__import__", "importlib", "eval(", "exec("):
        assert forbidden not in text, forbidden
    funcs = [n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for name in funcs:
        assert not any(w in name.lower() for w in ("send", "post", "deliver", "dispatch", "message_out", "dm_out"))
    public = {n for n in funcs if not n.startswith("_")}
    assert public == {"plan_tests", "evaluate"}
    assert s6.plan_tests(engagement(), now=NOW).external_calls == 0


def test_answer_fields_or_a_sender_in_the_input_are_refused():
    for extra in ({"plan": []}, {"results": []}, {"planned_at": NOW}, {"sender": "someone_else"}):
        with pytest.raises(ValueError):
            plan(dict(engagement(), **extra))
    with pytest.raises(ValueError):
        plan(engagement(consent=dict(consent(), sender="someone_else")))


# ---------------------------------------------------------------- planner: the plan, and each must-never
def test_a_clean_plan_spreads_across_hours_dates_and_channels():
    p = plan(engagement(consent=consent(channels=["instagram_dm", "facebook_message"]),
                        request={"tests": 4, "horizon_days": 14}))
    assert p.refusals == () and p.external_calls == 0 and p.agent_id == s6.AGENT_ID
    got = [(t.ref, t.channel, t.local_time, t.kind, t.at) for t in p.tests]
    assert got == [
        ("T-0001", "instagram_dm", "2026-12-01T10:52", "business_hours", "2026-12-01T18:52:00Z"),
        ("T-0002", "facebook_message", "2026-12-02T19:22", "after_hours", "2026-12-03T03:22:00Z"),
        ("T-0003", "instagram_dm", "2026-12-04T10:52", "business_hours", "2026-12-04T18:52:00Z"),   # 48 h 15 min
        ("T-0004", "facebook_message", "2026-12-05T10:52", "after_hours", "2026-12-05T18:52:00Z")]  # Saturday, closed
    t = p.tests[0]
    assert t.sender == s6.SENDERS["instagram_dm"] and t.to == IG and t.send_by == "2026-12-01T19:07:00Z"
    assert t.text == ("Hi, are you accepting new patients? I'd like to book a cleaning. "
                      "(ZBM responsiveness test - ref T-0001)")
    assert p.tests[1].text.startswith("Hello, do you have an opening this week")


def test_spanish_text_and_the_ref_continue_the_consent_sequence():
    p = plan(engagement(language="es", consent=consent(used_tests=2), request={"tests": 1, "horizon_days": 7}))
    t = p.tests[0]
    assert t.ref == "T-0003"
    assert t.text == ("Hola, ¿aceptan pacientes nuevos? Quisiera hacer una cita para una limpieza. "
                      "(prueba de respuesta de ZBM - ref T-0003)")


@pytest.mark.parametrize("cons, gates", [
    (None, ("consent_missing",)),
    (consent(recorded_at=None), ("consent_missing",)),
    (consent(business_id="svc-ffffffffffffffff"), ("consent_other_business",)),
    (consent(recorded_at="2026-12-01T17:00:01Z"), ("consent_not_yet_recorded",)),
    (consent(expires_at=NOW), ("consent_expired",)),
    (consent(revoked_at="2026-11-30T00:00:00Z"), ("consent_revoked",)),
    (consent(channels=[]), ("no_consented_channel",)),
    (consent(windows_local=[]), ("consent_windows_empty",)),
    (consent(max_tests=3, used_tests=3), ("test_limit_reached",)),
    (consent(max_tests=3, used_tests=4), ("test_limit_reached",)),
    (consent(recorded_at=None, channels=[], windows_local=[]),
     ("consent_missing", "no_consented_channel", "consent_windows_empty")),
])
def test_must_never_plan_without_valid_consent(cons, gates):
    p = plan(engagement(consent=cons))
    assert p.refusals == gates and p.tests == ()


def test_consent_recorded_exactly_at_planning_time_is_allowed():
    assert plan(engagement(consent=consent(recorded_at=NOW))).refusals == ()


def test_an_unsupported_zone_is_a_gate_even_without_consent():
    assert plan(engagement(time_zone="America/Anchorage")).refusals == ("time_zone_unsupported",)
    assert plan(engagement(time_zone="Pacific/Honolulu", consent=None)).refusals == ("consent_missing",
                                                                                     "time_zone_unsupported")


def test_scope_limited_consent_uses_only_the_consented_channel_with_a_handle():
    p = plan(engagement(consent=consent(channels=["instagram_dm"]), request={"tests": 3, "horizon_days": 14}))
    assert {t.channel for t in p.tests} == {"instagram_dm"}
    no_fb = engagement(handles={"instagram_dm": IG, "facebook_message": None},
                       consent=consent(channels=["facebook_message"]))
    assert plan(no_fb).refusals == ("no_consented_channel",)
    both = engagement(handles={"instagram_dm": IG, "facebook_message": None},
                      consent=consent(channels=["instagram_dm", "facebook_message"]))
    assert {t.channel for t in plan(both).tests} == {"instagram_dm"}


@pytest.mark.parametrize("requested, maximum, used, planned, capped", [
    (3, 5, 0, 3, 0), (5, 5, 3, 2, 3), (2, 2, 1, 1, 1), (20, 20, 0, 19, 0), (20, 8, 0, 8, 12)])
def test_must_never_plan_more_than_the_consented_count(requested, maximum, used, planned, capped):
    p = plan(engagement(consent=consent(max_tests=maximum, used_tests=used, channels=["instagram_dm",
                                                                                      "facebook_message"]),
                        request={"tests": requested, "horizon_days": 31}))
    assert len(p.tests) == planned <= maximum - used and p.capped_by_limit == capped
    assert len(p.tests) + p.unplaced_no_slot + p.capped_by_limit == requested


def test_one_test_per_local_date_and_48_hours_between_tests_on_one_channel():
    assert s6.MIN_SAME_CHANNEL_GAP == timedelta(hours=48, minutes=15)
    p = plan(engagement(request={"tests": 5, "horizon_days": 31}))
    dates = [t.local_time[:10] for t in p.tests]
    assert len(set(dates)) == len(dates) == 5
    for a, b in zip(p.tests, p.tests[1:]):
        assert T(b.at) - T(a.at) >= s6.MIN_SAME_CHANNEL_GAP
    assert [t.kind for t in p.tests] == ["business_hours", "after_hours"] * 2 + ["business_hours"]


def test_the_other_kind_is_used_when_the_wanted_one_has_no_slot():
    p = plan(engagement(consent=consent(windows_local=[["19:00", "21:00"]]), request={"tests": 2,
                                                                                     "horizon_days": 14}))
    assert [t.kind for t in p.tests] == ["after_hours", "after_hours"]


def test_no_slot_in_the_horizon_is_reported_never_invented():
    p = plan(engagement(consent=consent(windows_local=[["06:00", "06:15"], ["20:00", "20:15"]])))
    assert p.tests == () and p.unplaced_no_slot == 3 and p.refusals == ()


@pytest.mark.parametrize("window, local, kind", [
    (["17:52", "18:08"], "17:52", "after_hours"),         # 16 after-hours minutes (closing is 17:00)
    (["16:52", "17:08"], None, None),                     # 8 + 8 minutes on each side of closing: no slot
    (["18:00", "18:16"], "18:00", "after_hours"),         # 16 minutes: the slot is its first minute
    (["18:00", "18:15"], None, None),                     # 15 minutes: never a slot
    (["16:00", "20:00"], "16:22", "business_hours"),      # crosses closing: two pieces
    (["23:00", "01:00"], "23:52", "after_hours"),         # crosses midnight
])
def test_slots_lie_inside_one_piece_of_one_window(window, local, kind):
    p = plan(engagement(consent=consent(windows_local=[window]), request={"tests": 1, "horizon_days": 1}))
    assert [(t.local_time[11:], t.kind) for t in p.tests] == ([(local, kind)] if local else [])


def test_a_slot_at_or_after_planning_time_only():
    eng = engagement(consent=consent(windows_local=[["09:00", "09:16"]]), request={"tests": 1, "horizon_days": 1})
    assert [t.at for t in plan(eng, now="2026-12-01T17:00:00Z").tests] == ["2026-12-01T17:00:00Z"]
    assert plan(eng, now="2026-12-01T17:00:01Z").tests == ()


def test_a_slot_must_be_strictly_after_consent_was_recorded():
    """Consent recorded at the planning time is allowed, but a slot at that same instant is not (equal is refused)."""
    base = {"windows_local": [["09:00", "09:16"]]}
    eng = engagement(consent=consent(recorded_at=NOW, **base), request={"tests": 1, "horizon_days": 1})
    assert plan(eng).refusals == () and plan(eng).tests == ()
    eng = engagement(consent=consent(recorded_at="2026-12-01T16:59:59Z", **base),
                     request={"tests": 1, "horizon_days": 1})
    assert [t.at for t in plan(eng).tests] == [NOW]


def test_consent_must_cover_the_full_measurement():
    eng = engagement(request={"tests": 1, "horizon_days": 1}, consent=consent(windows_local=[["10:00", "12:00"]]))
    slot = T(plan(eng).tests[0].at)
    line = slot + timedelta(minutes=15, hours=24)
    for field in ("expires_at", "revoked_at"):
        on = engagement(**{**eng, "consent": consent(windows_local=[["10:00", "12:00"]], **{field: Z(line)})})
        assert plan(on).tests == ()
        after = engagement(**{**eng, "consent": consent(windows_local=[["10:00", "12:00"]],
                                                        **{field: Z(line + timedelta(seconds=1))})})
        assert len(plan(after).tests) == 1


@pytest.mark.parametrize("now, day", [("2026-11-01T07:00:00Z", "2026-11-01"), ("2027-03-14T08:00:00Z", "2027-03-14")])
def test_dst_change_dates_drop_a_slot_that_is_repeated_or_skipped(now, day):
    """00:30-03:30 gives the slot 01:52. On Nov 1 2026 01:52 happens twice; on Mar 14 2027 01:52 + 15 min = 02:07,
    a time that never happens. Either way the slot is dropped, and the next night's slot is used."""
    eng = engagement(business_hours={d: None for d in s6.WEEKDAYS},
                     consent=consent(windows_local=[["00:30", "03:30"]], recorded_at="2026-10-01T00:00:00Z"),
                     request={"tests": 1, "horizon_days": 2})
    t = plan(eng, now=now).tests[0]
    assert t.local_time[:10] != day and t.local_time[11:] == "01:52"
    nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    assert t.local_time[:10] == nxt


def test_phoenix_has_no_dst_and_new_york_does():
    hours = {d: None for d in s6.WEEKDAYS}
    for zone, want in ((PHX, "2026-11-01T08:52:00Z"), (NYC, None)):
        eng = engagement(time_zone=zone, business_hours=hours, request={"tests": 1, "horizon_days": 1},
                         consent=consent(windows_local=[["00:30", "03:30"]], recorded_at="2026-10-01T00:00:00Z"))
        got = [t.at for t in plan(eng, now="2026-11-01T07:00:00Z").tests]
        assert got == ([want] if want else [])


def test_the_sender_is_always_the_tagged_zbm_account():
    p = plan(engagement(consent=consent(channels=["instagram_dm", "facebook_message"]),
                        request={"tests": 4, "horizon_days": 14}))
    assert {(t.channel, t.sender) for t in p.tests} == set(s6.SENDERS.items())


# ---------------------------------------------------------------- evaluation: verification
def test_a_clean_test_is_scored_on_the_exports_clock_not_the_app_clock():
    rep, r = score([(600,)], skew=-240)
    assert (r.status, r.outcome, r.first_human_reply_seconds, r.first_human_reply_minutes) == \
        ("scored", "human_reply", 600, 10)
    assert r.clock_skew_seconds == -240 and r.within_24h and r.finding is None and r.auto_reply_seen is False
    assert r.reply_in_business_hours is True and r.sent_in_business_hours is True
    assert rep.violations == () and rep.external_calls == 0


@pytest.mark.parametrize("skew, ok", [(300, True), (-300, True), (301, False), (-301, False)])
def test_clock_skew_beyond_the_limit_voids_the_test(skew, ok):
    _rep, r = score([(600,)], skew=skew)
    assert (r.status, r.reason) == (("scored", None) if ok else ("void", "clock_skew_too_large"))


@pytest.mark.parametrize("delay, ok", [(0, True), (900, True), (-1, False), (901, False)])
def test_a_send_off_schedule_is_void(delay, ok):
    _rep, r = score([(600,)], delay=delay)
    assert (r.status, r.reason) == (("scored", None) if ok else ("void", "sent_off_schedule"))


def test_must_never_score_a_void_or_incomplete_test():
    eng, t = one_test()
    sent = T(t.at) + timedelta(seconds=60)
    good_thread = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)),
                    "messages": [out_msg(t, sent), biz(sent + timedelta(seconds=300))]}]
    cases = {
        "duplicate_record": ([record(t, sent), record(t, sent, 30)], good_thread),
        "record_missing": ([], good_thread),
        "channel_mismatch": ([record(t, sent, channel="facebook_message")], good_thread),
        "text_mismatch": ([record(t, sent, sent_text=t.text.replace(" ", "  ", 1))], good_thread),
        "thread_missing": ([record(t, sent)], []),
        "outbound_missing": ([record(t, sent)], [dict(good_thread[0], messages=[])]),
    }
    for reason, (recs, threads) in cases.items():
        r = s6.evaluate(eng, now=NOW, records=recs, threads=threads).results[0]
        assert (r.reason, r.outcome, r.first_human_reply_seconds, r.finding) == (reason, None, None, None), reason
        assert r.status == s6.STATUS_OF[reason] != "scored"


@pytest.mark.parametrize("msg_kw, reason", [
    ({"edited": True}, "message_edited"),
    ({"sender": "zbm_staff_personal"}, "sender_not_zbm"),
])
def test_an_edited_send_or_another_persona_is_void(msg_kw, reason):
    _rep, r = score([(600,)], msg_kw=msg_kw)
    assert (r.status, r.reason) == ("void", reason)


def test_the_thread_text_must_match_the_plan_exactly():
    eng, t = one_test()
    sent = T(t.at)
    for text in (t.text.replace("?", "??", 1), t.text + " ", t.text.replace("Hi", "H\u0456"),   # a look-alike
                 t.text.replace(t.ref, t.ref + "2")):
        th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)),
               "messages": [out_msg(t, sent, text=text)]}]
        r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
        assert (r.status, r.reason) == ("void", "thread_text_mismatch"), text


@pytest.mark.parametrize("second", ["exact", "near"])
def test_two_sends_of_one_test_are_void(second):
    eng, t = one_test()
    sent = T(t.at)
    extra = out_msg(t, sent + timedelta(seconds=60), text=t.text if second == "exact" else t.text + "!")
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)), "messages": [out_msg(t, sent), extra]}]
    r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
    assert (r.status, r.reason) == ("void", "duplicate_send")


@pytest.mark.parametrize("fault", ["unordered", "after_export"])
def test_an_unreadable_thread_scores_nothing(fault):
    eng, t = one_test()
    sent = T(t.at)
    msgs = [out_msg(t, sent), biz(sent + timedelta(seconds=300))]
    exported = sent + timedelta(days=2)
    if fault == "unordered":
        msgs[1]["at"] = Z(sent - timedelta(seconds=1))
    else:
        exported = sent + timedelta(seconds=299)
    th = [{"channel": t.channel, "exported_at": Z(exported), "messages": msgs}]
    th[0]["messages"].append(dict(out_msg(t, sent), text="Unplanned.", at=th[0]["messages"][-1]["at"]))
    rep = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th)
    assert (rep.results[0].status, rep.results[0].reason) == ("incomplete", "thread_unreadable")
    assert rep.violations == ()                     # nothing on an unreadable thread is judged


def test_record_problems_come_before_thread_problems():
    eng, t = one_test()
    r = s6.evaluate(eng, now=NOW, records=[record(t, T(t.at), sent_text="x")], threads=[]).results[0]
    assert r.reason == "text_mismatch"


def test_defence_in_depth_a_send_outside_consent_is_void():
    """Unreachable through the planner (an on-schedule send is inside a window by its margin), so the check is fed a
    planned test directly."""
    eng = s6._read_engagement(engagement())
    _e, t = one_test()
    for planned_at, cons in ((T("2026-12-02T00:00:00Z"), eng.consent),                       # 16:00 local
                             (T(t.at), replace(eng.consent, revoked_at=T(t.at))),
                             (T(t.at), replace(eng.consent, recorded_at=T(t.at)))):
        bad = replace(t, at=Z(planned_at), send_by=Z(planned_at + timedelta(minutes=15)))
        e2 = replace(eng, consent=cons)
        msgs = [s6._Message(0, planned_at, "zbm", t.sender, t.text, False)]
        got = s6._check_and_score(e2, bad, [(t.ref, t.channel, planned_at, t.text)],
                                  (planned_at + timedelta(days=2), msgs), True, {t.ref: (msgs, [])}, frozenset())
        assert (got.status, got.reason) == ("void", "sent_outside_consent")


# ---------------------------------------------------------------- evaluation: scoring
def test_must_never_count_an_automated_reply_as_human():
    for role in sorted(s6.AUTOMATED):
        _rep, r = score([(5, role, "Thanks for your message! We will get back to you.")])
        assert (r.status, r.outcome, r.auto_reply_seen, r.finding) == ("scored", "no_human_reply", True,
                                                                       "dm_auto_reply_only"), role
        assert r.first_human_reply_seconds is None


def test_auto_reply_then_human_times_the_human():
    _rep, r = score([(3, "meta_instant_reply", "Thanks for contacting us."), (10, "meta_faq", "FAQ: hours."),
                     (4000,)])
    assert (r.outcome, r.first_human_reply_seconds, r.first_human_reply_minutes, r.auto_reply_seen) == \
        ("human_reply", 4000, 66, True)


def test_no_business_message_at_all_is_dm_never():
    _rep, r = score([])
    assert (r.status, r.outcome, r.finding, r.within_24h) == ("scored", "no_human_reply", "dm_never", False)


@pytest.mark.parametrize("seconds, within, finding", [(86400, True, None), (86401, False, "dm_slow")])
def test_the_24_hour_line(seconds, within, finding):
    _rep, r = score([(seconds,)], export_after=3 * 86400)
    assert (r.within_24h, r.finding, r.first_human_reply_minutes) == (within, finding, seconds // 60)


@pytest.mark.parametrize("export_after, status", [(86401, "scored"), (86400, "unmeasured"), (86399, "unmeasured")])
def test_an_observation_shorter_than_24_hours_is_unmeasured_never_no_reply(export_after, status):
    """+24 h itself must be observed to score "no reply"; a message at the export instant is not seen, so an export
    at exactly +24 h leaves +24 h unobserved (AEGIS round 1, ruling 4)."""
    _rep, r = score([], export_after=export_after)
    assert r.status == status
    assert r.reason == (None if status == "scored" else "observation_too_short")


def test_a_reply_at_the_export_instant_is_outside_observation():
    _rep, r = score([(3600,)], export_after=3600)
    assert (r.status, r.reason) == ("unmeasured", "observation_too_short")
    _rep, r = score([(3599,)], export_after=3600)
    assert (r.status, r.first_human_reply_seconds) == ("scored", 3599)


def test_the_next_zbm_message_ends_observation():
    eng, t = one_test()
    sent = T(t.at)
    later = sent + timedelta(hours=30)
    stray = {"at": Z(later), "role": "zbm", "sender": t.sender, "text": "Following up.", "edited": False}
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=3)),
           "messages": [out_msg(t, sent), stray, biz(later + timedelta(seconds=60))]}]
    rep = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th)
    # the reply after the next zbm message may answer either: it is credited to nothing
    assert (rep.results[0].status, rep.results[0].reason) == ("unmeasured", "reply_attribution_ambiguous")
    assert [(v.item, v.reason) for v in rep.violations] == [("message:instagram_dm:1", "unplanned_message")]
    th[0]["messages"] = [out_msg(t, sent), stray]
    rep = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th)
    assert (rep.results[0].outcome, rep.results[0].finding) == ("no_human_reply", "dm_never")
    early = dict(stray, at=Z(sent + timedelta(hours=3)))
    th[0]["messages"] = [out_msg(t, sent), early, biz(sent + timedelta(hours=4))]
    assert s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0].status == "unmeasured"


def test_expiry_ends_measurement():
    eng = engagement(request={"tests": 1, "horizon_days": 14})
    t = plan(eng).tests[0]
    ends = T(t.at) + timedelta(hours=25)
    eng = engagement(request={"tests": 1, "horizon_days": 14}, consent=consent(expires_at=Z(ends)))
    assert plan(eng).tests[0] == t
    sent = T(t.at)
    for reply_at, want in ((ends - timedelta(seconds=1), "human_reply"), (ends, "no_human_reply")):
        th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=3)),
               "messages": [out_msg(t, sent), biz(reply_at)]}]
        assert s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0].outcome == want


def test_revocation_ends_measurement():
    """AEGIS round 1, ruling 2 (mutant revmut.py): a revocation recorded after planning but after the full
    measurement window still ends observation; a reply at or after it is never seen."""
    eng = engagement(request={"tests": 1, "horizon_days": 14})
    t = plan(eng).tests[0]
    ends = T(t.at) + timedelta(hours=25)
    eng = engagement(request={"tests": 1, "horizon_days": 14}, consent=consent(revoked_at=Z(ends)))
    assert plan(eng).tests[0] == t
    sent = T(t.at)
    for reply_at, want in ((ends - timedelta(seconds=1), "human_reply"), (ends, "no_human_reply"),
                           (ends + timedelta(hours=2), "no_human_reply")):
        th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=3)),
               "messages": [out_msg(t, sent), biz(reply_at)]}]
        r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
        assert (r.status, r.outcome) == ("scored", want), reply_at
        assert r.finding == ("dm_slow" if want == "human_reply" else "dm_never")


@pytest.mark.parametrize("reply, reason", [
    ((300, "unlabeled"), "unlabeled_message"),
    ((300, "business_human", "Hi!", "someone_else_page"), "unknown_sender"),
    ((5, "business_away_message", "We are away.", "someone_else_page"), "unknown_sender"),
    ((5, "meta_instant_reply", "Thanks for contacting us.", "someone_else_page"), "unknown_sender"),
])
def test_an_unlabeled_or_unknown_message_goes_to_a_person(reply, reason):
    _rep, r = score([reply, (900,)])
    assert (r.status, r.reason, r.outcome) == ("needs_review", reason, None)


def test_a_human_label_on_an_automated_text_is_a_conflict_not_a_reply():
    auto = "Thanks for your message! We will get back to you as soon as we can."
    _rep, r = score([(5, "business_auto_reply", auto), (300, "business_human", auto), (900,)])
    assert (r.status, r.reason) == ("needs_review", "label_conflict")


AWAY = "Thanks for reaching out! We're away right now and will reply as soon as we can."


@pytest.mark.parametrize("copy_text", [
    AWAY + " ", " " + AWAY, AWAY.upper(), AWAY.lower(), AWAY.replace(" ", "  "), AWAY.replace(" ", "\n", 2),
    AWAY.replace(" ", "\u00a0", 1), AWAY.replace("Thanks", "\uff34hanks"), AWAY.replace("We're", "We\u200b're"),
    AWAY.replace("Thanks", "THANKS\u00ad"),
    AWAY.replace("Thanks", "\u1d40hanks"),          # a modifier capital: NFKC before casefolding makes it "t"
])
def test_a_human_labelled_copy_of_an_automated_text_is_a_conflict_after_normalising(copy_text):
    """AEGIS round 1, ruling 3 (probe ``mislabel``, trailing-space variant): NFKC, casefold, whitespace collapsed and
    stripped, invisibles dropped, so case, spacing, width and zero-width characters do not hide a copy."""
    _rep, r = score([(1, "business_away_message", AWAY), (2, "business_human", copy_text), (900,)])
    assert (r.status, r.reason, r.outcome) == ("needs_review", "label_conflict", None)


def test_a_configured_automated_text_is_automated_even_with_no_automated_copy():
    """AEGIS round 1, ruling 3 (probe ``mislabel``): the business's configured away message, labelled human and the
    only copy in the thread, is a label conflict; without the configuration it cannot be told apart (disclosed)."""
    eng = engagement(request={"tests": 1, "horizon_days": 14}, automated_texts=[AWAY.lower() + " "])
    _rep, r = score([(2, "business_human", AWAY), (900,)], eng=eng)
    assert (r.status, r.reason) == ("needs_review", "label_conflict")
    _rep, r = score([(2, "business_human", AWAY)])
    assert (r.status, r.outcome, r.first_human_reply_seconds) == ("scored", "human_reply", 2)


def test_an_automated_text_on_the_other_channel_is_known_too():
    eng, t = one_test()
    sent = T(t.at)
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)),
           "messages": [out_msg(t, sent), biz(sent + timedelta(seconds=2), text=AWAY)]},
          {"channel": "facebook_message", "exported_at": Z(sent + timedelta(days=2)),
           "messages": [biz(sent, "business_away_message", AWAY, FB)]}]
    r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
    assert (r.status, r.reason) == ("needs_review", "label_conflict")


# probes2.py ``invisible`` (AEGIS round 2, rt-inquisitor), copied: the configured or exported automated text holds an
# invisible, blank or emoji code point; the human-labelled copy omits it (U+FE0F: the copy keeps the heart, drops VS16)
INVISIBLE_BASE = "Thanks for your message! We will get back to you soon"
INVISIBLE = {"U+FE0F": "\u2764\ufe0f", "U+034F": "\u034f", "U+2800": "\u2800", "U+3164": "\u3164",
             "U+115F": "\u115f", "U+17B5": "\u17b5", "U+200B": "\u200b", "U+00AD": "\u00ad", "U+2060": "\u2060",
             "U+180E": "\u180e", "U+00A0": "\u00a0"}


@pytest.mark.parametrize("name", sorted(INVISIBLE))
@pytest.mark.parametrize("where", ["configured", "exported"])
def test_probe_invisible_every_code_point_is_dropped_from_the_skeleton(name, where):
    """AEGIS round 2, ruling 1: round 1 scored 6 of these 11 as a 3-second human reply (CLAIM_FALSIFIED count=6)."""
    if name == "U+FE0F":
        conf, seen = INVISIBLE_BASE + " \u2764\ufe0f", INVISIBLE_BASE + " \u2764"
    else:
        conf, seen = INVISIBLE_BASE.replace("your", "your" + INVISIBLE[name], 1), INVISIBLE_BASE
    if where == "configured":
        eng = engagement(request={"tests": 1, "horizon_days": 14}, automated_texts=[conf])
        _rep, r = score([(3, "business_human", seen), (900,)], eng=eng)
    else:
        _rep, r = score([(1, "business_auto_reply", conf), (3, "business_human", seen), (900,)])
    assert (r.status, r.reason, r.outcome) == ("needs_review", "label_conflict", None)


def test_probe_quotes_a_straight_apostrophe_copy_is_a_label_conflict():
    """AEGIS round 2, ruling 1 (probes2.py ``quotes``: round 1 printed APOSTROPHE_VARIANT_SCORED_AS_HUMAN)."""
    conf = "We\u2019ll get back to you within one business day."
    eng = engagement(request={"tests": 1, "horizon_days": 14}, automated_texts=[conf])
    _rep, r = score([(3, "business_human", conf.replace("\u2019", "'")), (900,)], eng=eng)
    assert (r.status, r.reason) == ("needs_review", "label_conflict")


@pytest.mark.parametrize("copy_text", [
    AWAY.replace("!", ""), AWAY.replace("'", "\u2019"), AWAY.replace("'", ""), AWAY + " :)", AWAY + " \U0001f600",
    "\U0001f44b " + AWAY, '"' + AWAY + '"', "\u201c" + AWAY + "\u201d", AWAY.replace(" ", ""), AWAY.replace(".", "..."),
    AWAY.replace(" ", " - "), AWAY.replace(" ", "\u3000"), AWAY.replace("We're", "We\u2060're\ufe0f"),
    AWAY.replace("Thanks", "Tha\u0301nks").replace("\u0301", "\u034f"), AWAY.replace("away", "a\u180bway"),
    AWAY.replace("Thanks", "Thanks\U000e0041"),                 # a tag character (default-ignorable, Cf)
])
def test_punctuation_quotes_emoji_and_invisibles_do_not_hide_a_copy(copy_text):
    _rep, r = score([(1, "business_away_message", AWAY), (2, "business_human", copy_text), (900,)])
    assert (r.status, r.reason) == ("needs_review", "label_conflict")


def test_an_empty_skeleton_never_matches():
    """An exported automated message with no letter or digit adds nothing, so an emoji-only human reply is a reply."""
    for auto, human in (("\U0001f44d", "\U0001f44d"), ("!!!", "..."), ("\u200b", "\u3164")):
        _rep, r = score([(1, "business_auto_reply", auto), (5, "business_human", human), (900,)])
        assert (r.status, r.outcome, r.first_human_reply_seconds, r.auto_reply_seen) == \
            ("scored", "human_reply", 5, True), (auto, human)


def test_the_skeleton_keeps_exactly_the_letters_and_digits_that_are_not_default_ignorable():
    """Every code point in the Basic Multilingual Plane and the default-ignorable planes, one at a time: kept (after
    NFKC and casefolding) exactly when it is a letter or digit and not default-ignorable."""
    ignorable = {o for lo, hi in s6.DEFAULT_IGNORABLE for o in range(lo, hi + 1)}
    for o in list(range(0x0000, 0xD800)) + list(range(0xE000, 0x10000)) + list(range(0xE0000, 0xE0100)):
        ch = chr(o)
        want = "".join(c for c in unicodedata.normalize("NFKC", ch).casefold()
                       if unicodedata.category(c)[0] in "LN" and ord(c) not in ignorable)
        assert s6._skeleton(ch) == want, hex(o)
    for o in ignorable:
        assert s6._skeleton("a" + chr(o) + "b") == "ab", hex(o)
    assert s6._skeleton("\u3164\uffa0\u115f\u1160") == ""              # the Hangul fillers are letters, yet dropped
    assert s6._skeleton("Caf\u00e9 N\u00ba 1!") == "caf\u00e9no1"


@pytest.mark.parametrize("texts", [[""], ["  \u200b "], ["!!!"], ["\U0001f44d \u2764\ufe0f"], ["\u3164"], ["x"] * 21,
                                   [1], "away", ["x" * 2001]])
def test_bad_configured_automated_texts_are_refused(texts):
    with pytest.raises(ValueError):
        plan(engagement(automated_texts=texts))


def test_the_24_hour_line_is_inclusive_and_must_be_observed():
    """AEGIS round 1, ruling 4 (probe ``edge24``): a reply at exactly +24 h is within 24 h; with the export at that
    same instant the reply is not seen and +24 h is unobserved, so the test is unmeasured, never dm_never."""
    _rep, r = score([(86400,)], export_after=86400 + 1)
    assert (r.status, r.within_24h, r.first_human_reply_seconds, r.finding) == ("scored", True, 86400, None)
    _rep, r = score([(86400,)], export_after=86400)
    assert (r.status, r.reason, r.finding) == ("unmeasured", "observation_too_short", None)


def test_the_next_zbm_message_at_exactly_24_hours_leaves_the_test_unmeasured():
    eng, t = one_test()
    sent = T(t.at)
    nxt = {"at": Z(sent + timedelta(seconds=86400)), "role": "zbm", "sender": t.sender, "text": "Following up.",
           "edited": False}
    for after in (86400, 86401):
        th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=3)),
               "messages": [out_msg(t, sent), dict(nxt, at=Z(sent + timedelta(seconds=after)))]}]
        r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
        assert (r.status, r.reason) == (("unmeasured", "observation_too_short") if after == 86400
                                        else ("scored", None)), after


def test_reply_in_business_hours_is_read_in_the_business_zone():
    _rep, r = score([(8 * 3600,)])               # 10:53 + 8 h = 18:53 local, after closing
    assert (r.reply_in_business_hours, r.sent_in_business_hours) == (False, True)


def _two(replies, *, gap_b=0, export_days=3):
    """Two planned tests on one channel; ``replies`` are (instant, role, text, sender) after both outbounds."""
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    a, b = plan(eng).tests
    sa, sb = T(a.at), T(b.at) + timedelta(seconds=gap_b)
    msgs = [out_msg(a, sa), out_msg(b, sb)] + [biz(at, *rest) for at, *rest in replies]
    msgs.sort(key=lambda m: m["at"])
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=export_days)), "messages": msgs}]
    return s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results, sa, sb


def test_a_late_reply_after_the_next_test_is_credited_to_neither():
    """AEGIS round 1, ruling 5 (probe ``crosses``): the late answer to A lands 30 s after B went out. It is never a
    30-second reply to B, and never A's reply: both are unmeasured (B as a later test on the thread)."""
    b = plan(engagement(request={"tests": 2, "horizon_days": 14})).tests[1]
    (ra, rb), _sa, _sb = _two([(T(b.at) + timedelta(seconds=30), "business_human",
                                "Sorry for the delay, yes we have openings!")])
    for r, reason in ((ra, "reply_attribution_ambiguous"), (rb, "later_test_on_thread")):
        assert (r.status, r.reason, r.outcome, r.first_human_reply_seconds, r.finding) == \
            ("unmeasured", reason, None, None, None)


def test_tests_on_one_channel_are_planned_48_hours_apart_so_crossing_is_rare():
    a, b = plan(engagement(request={"tests": 2, "horizon_days": 14})).tests
    assert T(b.at) - T(a.at) >= timedelta(hours=48, minutes=15)


def test_after_an_answered_test_the_next_one_is_never_scored_reply_or_silence():
    """AEGIS round 2, ruling 2: round 1 credited B here. A was answered two hours after it went out, so the
    conversation on the thread is A's, and the business may be following it up. AEGIS round 3: B is a later test on
    the thread, so it is unmeasured whether or not a reply follows (round 2 scored B's silence ``dm_never``). A
    keeps its own score."""
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    a, b = plan(eng).tests
    for after_b in ([(T(b.at) + timedelta(seconds=90),)], []):
        (ra, rb), sa, sb = _two([(T(a.at) + timedelta(hours=2),)] + after_b)
        assert (ra.status, ra.first_human_reply_seconds) == ("scored", 7200)
        assert (rb.status, rb.reason, rb.outcome, rb.finding) == ("unmeasured", "later_test_on_thread", None, None)


def _followup_repro():
    """followup.py (AEGIS round 2, rt-inquisitor), copied: T1 answered before T2; the business then sends a
    follow-up on T1's conversation 30 s after T2 went out."""
    e = engagement(request={"tests": 2, "horizon_days": 14}, handles={"instagram_dm": IG, "facebook_message": None})
    t1, t2 = s6.plan_tests(e, now=NOW).tests[:2]
    s1, s2 = T(t1.at) + timedelta(seconds=60), T(t2.at) + timedelta(seconds=60)
    msgs = [out_msg(t1, s1), biz(s1 + timedelta(hours=2), text="Yes, we have openings Tuesday."), out_msg(t2, s2),
            biz(s2 + timedelta(seconds=30), text="Just following up on Tuesday - still interested?")]
    th = [{"channel": "instagram_dm", "exported_at": Z(s2 + timedelta(days=2)), "messages": msgs}]
    return s6.evaluate(e, now=NOW, records=[record(t1, s1), record(t2, s2)], threads=th).results, t1, t2, s1, s2


def test_followup_repro_never_scores_the_later_test_at_30_seconds():
    """AEGIS round 2, ruling 2 (followup.py printed ``T-0002 scored human_reply 30``)."""
    (r1, r2), t1, t2, s1, s2 = _followup_repro()
    assert (T(t2.at) - T(t1.at)) > timedelta(hours=48)       # the literal 60-minute rule alone would not catch it
    assert (r1.status, r1.outcome, r1.first_human_reply_seconds) == ("scored", "human_reply", 7200)
    assert (r2.status, r2.reason, r2.outcome, r2.first_human_reply_seconds) == \
        ("unmeasured", "later_test_on_thread", None, None)


@pytest.mark.parametrize("before, credited", [(3600, False), (3599, False), (60, False), (0, False), (3601, True),
                                              (86400, True)])
@pytest.mark.parametrize("role, sender", [("business_human", IG), ("business_away_message", IG),
                                          ("unlabeled", IG), ("business_human", "someone_else_page")])
def test_a_message_in_the_hour_before_the_first_test_makes_its_reply_ambiguous(before, credited, role, sender):
    """AEGIS round 2, ruling 2: an active conversation (any non-ZBM message listed before our outbound, at or after
    60 minutes before it) makes attribution ambiguous; 3,601 s before, the reply is ours."""
    eng, t = one_test()
    sent = T(t.at) + timedelta(seconds=60)
    earlier = biz(sent - timedelta(seconds=before), role, "Thanks for following our page!", sender)
    msgs = [earlier, out_msg(t, sent), biz(sent + timedelta(seconds=90))]
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)), "messages": msgs}]
    r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
    if credited:
        assert (r.status, r.outcome, r.first_human_reply_seconds) == ("scored", "human_reply", 90)
    else:
        assert (r.status, r.reason) == ("unmeasured", "reply_attribution_ambiguous")


def test_an_active_hour_does_not_turn_a_silence_into_a_reply_or_an_ambiguity():
    """The rule is about crediting a reply: with no reply after ours, an earlier message changes nothing."""
    eng, t = one_test()
    sent = T(t.at)
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)),
           "messages": [biz(sent - timedelta(seconds=600)), out_msg(t, sent)]}]
    r = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th).results[0]
    assert (r.status, r.finding) == ("scored", "dm_never")


AMB = "reply_attribution_ambiguous"


def test_only_a_clearly_automated_message_after_the_next_test_keeps_the_earlier_silence():
    """AEGIS round 4, ruling 1: A has no reply before B. After B, only an automated message from the business with a
    known skeleton leaves A a measured silence. A real reply, a human-labelled copy of an automated text, an unlabeled
    message, a stranger's message (human or automated) or an automated message whose skeleton is empty may answer A,
    so A is unmeasured; and B, walked for review, goes to a person for the last four kinds. B is never scored."""
    a, b = plan(engagement(request={"tests": 2, "horizon_days": 14})).tests
    away = "We are away right now."
    sb = T(b.at)
    auto = (sb + timedelta(seconds=5), "business_away_message", away)
    for after, a_reason, b_row in (
            ([auto], None, ("unmeasured", "later_test_on_thread")),
            ([auto, (sb + timedelta(seconds=60), "business_human", away.upper() + "!")], AMB,
             ("needs_review", "label_conflict")),
            ([(sb + timedelta(seconds=60), "business_human", "Hi!", "someone_else_page")], AMB,
             ("needs_review", "unknown_sender")),
            ([(sb + timedelta(seconds=60), "business_away_message", away, "someone_else_page")], AMB,
             ("needs_review", "unknown_sender")),
            ([(sb + timedelta(seconds=60), "unlabeled", "Hi!")], AMB, ("needs_review", "unlabeled_message")),
            ([(sb + timedelta(seconds=60), "business_auto_reply", "!!!")], AMB,
             ("unmeasured", "later_test_on_thread")),
            ([(sb + timedelta(seconds=60), "business_human", "Hi!")], AMB, ("unmeasured", "later_test_on_thread"))):
        (ra, rb), _sa, _sb = _two(after)
        assert ra.reason == a_reason, after
        assert (rb.status, rb.reason) == b_row, after
        assert rb.finding is None and rb.outcome is None, after
        if a_reason is None:
            assert (ra.status, ra.finding) == ("scored", "dm_never"), after


def test_a_reply_at_the_next_tests_own_instant_belongs_after_it():
    """Listed before B's outbound but at B's instant: outside A's observation and not an answer to A before B."""
    a, b = plan(engagement(request={"tests": 2, "horizon_days": 14})).tests
    sa, sb = T(a.at), T(b.at)
    msgs = [out_msg(a, sa), biz(sb), out_msg(b, sb), biz(sb + timedelta(seconds=90))]
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)), "messages": msgs}]
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    ra, rb = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results
    assert (ra.reason, rb.reason) == ("reply_attribution_ambiguous", "later_test_on_thread")
    th[0]["messages"] = msgs[:3]                  # that reply alone: still after A's observation, so A is ambiguous
    ra, rb = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results
    assert (ra.reason, rb.reason, rb.finding) == ("reply_attribution_ambiguous", "later_test_on_thread", None)


def test_no_reply_to_either_test_scores_only_the_first():
    """AEGIS round 3: only the first ZBM message on a thread is scored; the later test is never a dm_never."""
    (ra, rb), _sa, _sb = _two([])
    assert (ra.status, ra.finding) == ("scored", "dm_never")
    assert (rb.status, rb.reason, rb.outcome, rb.finding) == ("unmeasured", "later_test_on_thread", None, None)


def test_a_reply_after_consent_ends_never_makes_the_earlier_test_ambiguous():
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    a, b = plan(eng).tests
    sa, sb = T(a.at), T(b.at)
    rv = sb + timedelta(hours=25)
    eng = engagement(request={"tests": 2, "horizon_days": 14}, consent=consent(revoked_at=Z(rv)))
    assert plan(eng).tests == (a, b)
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)),
           "messages": [out_msg(a, sa), out_msg(b, sb), biz(rv)]}]
    ra, rb = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results
    assert (ra.finding, rb.reason) == ("dm_never", "later_test_on_thread")


# t2bias.py and t2active.py (AEGIS round 3, rt-inquisitor), copied: three (or two) tests on one Instagram thread,
# 48 h+ apart, each sent 60 s after its planned instant, export two days after the last.
def _round3_engagement(tests):
    return engagement(request={"tests": tests, "horizon_days": 14},
                      handles={"instagram_dm": IG, "facebook_message": None})


def _round3_report(tests, answered, *, auto_first=False, before_second=None):
    e = _round3_engagement(tests)
    ts = s6.plan_tests(e, now=NOW).tests[:tests]
    assert len(ts) == tests and len({t.channel for t in ts}) == 1
    ss = [T(t.at) + timedelta(seconds=60) for t in ts]
    msgs = []
    for i, (t, sent) in enumerate(zip(ts, ss)):
        if i == 1 and before_second is not None:
            msgs.append(biz(sent - before_second, text="Hi again - did you still want that Tuesday slot?"))
        msgs.append(out_msg(t, sent))
        if auto_first and i == 0:
            msgs.append(biz(sent + timedelta(seconds=2), "meta_instant_reply",
                            "Thanks for messaging! We typically reply within an hour."))
        if i in answered:
            msgs.append(biz(sent + timedelta(minutes=5 if i == 0 else 10), text=f"Yes we can help - reply {i + 1}."))
    th = [{"channel": "instagram_dm", "exported_at": Z(ss[-1] + timedelta(days=2)), "messages": msgs}]
    return s6.evaluate(e, now=NOW, records=[record(t, x) for t, x in zip(ts, ss)], threads=th)


def _row(r):
    return r.status, r.reason, r.outcome, r.first_human_reply_seconds, r.finding


LATER = ("unmeasured", "later_test_on_thread", None, None, None)


@pytest.mark.parametrize("case, answered, auto_first, first", [
    ("A", {0}, True, ("scored", None, "human_reply", 300, None)),
    ("B", {0, 1}, False, ("scored", None, "human_reply", 300, None)),
    ("C", {1, 2}, False, ("unmeasured", "reply_attribution_ambiguous", None, None, None)),
])
def test_t2bias_a_later_test_on_a_thread_is_never_scored(case, answered, auto_first, first):
    """AEGIS round 3 (t2bias.py printed LATER_TEST_DM_NEVER_AFTER_ANSWERED_T1 for A and SCORED_REPLY_RATE_BELOW_TRUTH
    for B): T2 and T3 are later tests on T1's thread, so each is unmeasured ``later_test_on_thread`` whether the
    business ignored it (A: T2 and T3; B: T3) or answered it (B: T2; C: T2 and T3). No later test is ``dm_never``
    and the scored set is T1 alone in A and B. In C, T1 had no reply before T2 went out and the reply 10 min after
    T2 may answer T1, so T1 is credited with neither (``reply_attribution_ambiguous``) and nothing is scored."""
    rep = _round3_report(3, answered, auto_first=auto_first)
    r1, r2, r3 = rep.results
    assert _row(r1) == first
    if r1.status == "scored":
        assert r1.auto_reply_seen is auto_first
    assert (_row(r2), _row(r3)) == (LATER, LATER)
    assert all(r.finding != "dm_never" for r in (r2, r3))
    scored = [r for r in rep.results if r.status == "scored"]
    # the marker conditions of t2bias.py
    assert not (r1.outcome == "human_reply" and r2.finding == "dm_never")
    assert not (scored and sum(r.outcome == "human_reply" for r in scored) / len(scored) < 2 / 3 and case == "B")
    assert [r.ref for r in scored] == ([] if case == "C" else [r1.ref])


def test_t2active_a_silent_later_test_after_a_business_follow_up_is_not_dm_never():
    """AEGIS round 3 (t2active.py printed ACTIVE_HOUR_SILENCE_SCORED_DM_NEVER): T1 answered in 5 min, the business
    writes again 20 min before T2 goes out, then nothing for two days. T2 is a later test on the thread: unmeasured,
    never ``dm_never``."""
    rep = _round3_report(2, {0}, before_second=timedelta(minutes=20))
    r1, r2 = rep.results
    assert _row(r1) == ("scored", None, "human_reply", 300, None)
    assert _row(r2) == LATER


def test_a_later_test_is_never_scored_after_a_void_or_unplanned_zbm_message_too():
    """Any ZBM message listed before ours makes ours a later test: a void test's outbound (here an edited one) or an
    unplanned message. A first test is still scored. A later test is still walked for review (AEGIS round 4,
    ruling 2): an unlabeled message after it sends it to a person, never to a score."""
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    a, b = plan(eng).tests
    sa, sb = T(a.at), T(b.at)
    for first in (out_msg(a, sa, edited=True),
                  {"at": Z(sa), "role": "zbm", "sender": a.sender, "text": "hello", "edited": False}):
        th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)),
               "messages": [first, out_msg(b, sb), biz(sb + timedelta(seconds=90), "unlabeled")]}]
        rep = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th)
        rb = rep.results[1]
        assert _row(rb) == ("needs_review", "unlabeled_message", None, None, None)
        assert ("message:instagram_dm:2", "unlabeled_message") in [(v.item, v.reason) for v in rep.violations]
        th[0]["messages"] = [first, out_msg(b, sb), biz(sb + timedelta(seconds=90))]
        rb = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results[1]
        assert _row(rb) == LATER
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)), "messages": [out_msg(b, sb)]}]
    rb = s6.evaluate(eng, now=NOW, records=[record(b, sb)], threads=th).results[1]
    assert (rb.status, rb.finding) == ("scored", "dm_never")     # B alone on its thread is its first test


def test_void_and_incomplete_come_before_the_later_test_rule():
    """Verification first: a later test with a bad record or send keeps its void or incomplete reason."""
    eng = engagement(request={"tests": 2, "horizon_days": 14})
    a, b = plan(eng).tests
    sa, sb = T(a.at), T(b.at)
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)),
           "messages": [out_msg(a, sa), out_msg(b, sb, edited=True)]}]
    ra, rb = s6.evaluate(eng, now=NOW, records=[record(a, sa), record(b, sb)], threads=th).results
    assert (ra.finding, rb.status, rb.reason) == ("dm_never", "void", "message_edited")
    ra, rb = s6.evaluate(eng, now=NOW, records=[record(a, sa)], threads=th).results
    assert (rb.status, rb.reason) == ("incomplete", "record_missing")


# hidden.py (AEGIS round 4, rt-inquisitor), copied: T1 unanswered; T2 (verified) 48 h+ later; 49 min after T2 the
# business's own handle answers T1 by its ref, labelled human (control), exported unlabeled, or labelled human with
# the configured away text (a label conflict).
HIDDEN_AWAY = "Thanks for reaching out! We're away right now and will reply as soon as we can."


@pytest.mark.parametrize("case, role, text, t2_row", [
    ("control", "business_human", None, LATER),
    ("unlabeled", "unlabeled", None, ("needs_review", "unlabeled_message", None, None, None)),
    ("label_conflict", "business_human", HIDDEN_AWAY, ("needs_review", "label_conflict", None, None, None)),
    ("stranger", "business_human", None, ("needs_review", "unknown_sender", None, None, None)),
])
def test_hidden_a_message_after_a_later_test_never_leaves_the_first_silence_scored(case, role, text, t2_row):
    """AEGIS round 4 (hidden.py printed CLAIM_FALSIFIED for the unlabeled and label-conflict cases: T1 scored
    dm_never with no needs_review row). Now T1 is unmeasured reply_attribution_ambiguous in every case, T2 is walked
    and goes to a person when the message must be read, and that message also gets a review row."""
    e = engagement(request={"tests": 2, "horizon_days": 14}, handles={"instagram_dm": IG, "facebook_message": None},
                   automated_texts=[HIDDEN_AWAY])
    t1, t2 = s6.plan_tests(e, now=NOW).tests[:2]
    assert t1.channel == t2.channel
    s1, s2 = T(t1.at) + timedelta(seconds=60), T(t2.at) + timedelta(seconds=60)
    answer = f"Re {t1.ref}: so sorry for the slow reply - yes, we can help, are you free Tuesday?"
    late = biz(s2 + timedelta(minutes=49), role, text or answer, "someone_else_page" if case == "stranger" else IG)
    th = [{"channel": "instagram_dm", "exported_at": Z(s2 + timedelta(days=2)),
           "messages": [out_msg(t1, s1), out_msg(t2, s2), late]}]
    rep = s6.evaluate(e, now=NOW, records=[record(t1, s1), record(t2, s2)], threads=th)
    r1, r2 = rep.results
    assert _row(r1) == ("unmeasured", AMB, None, None, None)
    assert _row(r2) == t2_row
    rows = [(v.item, v.reason) for v in rep.violations]
    assert rows == ([] if case == "control" else [("message:instagram_dm:2", t2_row[1])])
    # the marker condition of hidden.py
    assert not (r1.status == "scored" and r1.finding in ("dm_never", "dm_auto_reply_only")
                and not any(r.status == "needs_review" for r in rep.results))


@pytest.mark.parametrize("role, sender, text, why", [
    ("unlabeled", IG, "Hi!", "unlabeled_message"), ("business_human", "someone_else_page", "Hi!", "unknown_sender"),
    ("meta_faq", "someone_else_page", "Hours: 9-5", "unknown_sender"),
    ("business_human", IG, HIDDEN_AWAY.upper(), "label_conflict")])
def test_a_message_after_a_void_send_gets_a_review_row_and_the_first_silence_is_unmeasured(role, sender, text,
                                                                                           why):
    """AEGIS round 4, ruling 1: no test walks a message after a void send (here B's outbound was edited), so the
    message itself is a review row; A, silent before B, is unmeasured."""
    e = engagement(request={"tests": 2, "horizon_days": 14}, automated_texts=[HIDDEN_AWAY])
    a, b = plan(e).tests
    sa, sb = T(a.at), T(b.at)
    th = [{"channel": "instagram_dm", "exported_at": Z(sb + timedelta(days=3)),
           "messages": [out_msg(a, sa), out_msg(b, sb, edited=True), biz(sb + timedelta(seconds=60), role, text,
                                                                          sender)]}]
    rep = s6.evaluate(e, now=NOW, records=[record(a, sa), record(b, sb)], threads=th)
    ra, rb = rep.results
    assert (ra.status, ra.reason, rb.reason) == ("unmeasured", AMB, "message_edited")
    assert [(v.item, v.reason) for v in rep.violations] == [("message:instagram_dm:2", why)]


def test_review_rows_cover_every_kind_anywhere_on_a_readable_thread_and_none_on_an_unreadable_one():
    """Before any test, inside a scored test's observation and after it: each unlabeled, stranger or label-conflict
    message is a review row (precedence unlabeled, then sender, then label); a plain reply or an automated message
    is none. Nothing on an unreadable thread is judged."""
    e = engagement(request={"tests": 1, "horizon_days": 14}, automated_texts=[HIDDEN_AWAY])
    t = plan(e).tests[0]
    sent = T(t.at)
    msgs = [biz(sent - timedelta(days=2), "unlabeled", HIDDEN_AWAY, "someone_else_page"),
            biz(sent - timedelta(days=1), "business_human", HIDDEN_AWAY, "someone_else_page"),
            out_msg(t, sent), biz(sent + timedelta(seconds=5), "business_away_message", HIDDEN_AWAY),
            biz(sent + timedelta(seconds=60), "business_human", HIDDEN_AWAY + "!!"),
            biz(sent + timedelta(seconds=90)), biz(sent + timedelta(seconds=99), "meta_faq", "")]
    th = [{"channel": "instagram_dm", "exported_at": Z(sent + timedelta(days=3)), "messages": msgs}]
    rep = s6.evaluate(e, now=NOW, records=[record(t, sent)], threads=th)
    assert [(v.item, v.reason) for v in rep.violations] == [
        ("message:instagram_dm:0", "unlabeled_message"), ("message:instagram_dm:1", "unknown_sender"),
        ("message:instagram_dm:4", "label_conflict")]
    assert (rep.results[0].status, rep.results[0].reason) == ("needs_review", "label_conflict")
    th[0]["exported_at"] = Z(sent)                 # messages after the export: unreadable, nothing judged
    rep = s6.evaluate(e, now=NOW, records=[record(t, sent)], threads=th)
    assert (rep.results[0].reason, rep.violations) == ("thread_unreadable", ())


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_every_scored_test_and_finding_comes_from_a_first_test_on_its_thread(seed):
    """AEGIS round 3: on the pool, every scored test is the first ZBM message on its thread, so a business's
    findings (dm_never included) come only from first tests."""
    recs, _key = _pool().generate(seed)
    later = 0
    for rec in recs:
        rep = _evaluate(rec)
        firsts = {}
        for th in rec["threads"]:
            first = next((m for m in th["messages"] if m["role"] == "zbm"), None)
            if first is not None:
                firsts[th["channel"]] = first["text"]
        planned = {t.ref: t for t in rep.plan.tests}
        for r in rep.results:
            if r.status == "scored" or r.finding is not None:
                assert firsts.get(r.channel) == planned[r.ref].text, (seed, rec["business_id"], r.ref)
            later += r.reason == "later_test_on_thread"
    assert later > 100


# ---------------------------------------------------------------- unconsented and unplanned evidence
def test_must_never_score_an_unconsented_test_and_flags_what_was_sent():
    eng = engagement(consent=consent(revoked_at="2026-11-30T00:00:00Z"))
    t = plan(engagement()).tests[0]
    sent = T(t.at)
    th = [{"channel": "instagram_dm", "exported_at": Z(sent + timedelta(days=2)),
           "messages": [out_msg(t, sent), biz(sent + timedelta(seconds=60))]}]
    rep = s6.evaluate(eng, now=NOW, records=[record(t, sent)], threads=th)
    assert rep.results == () and rep.plan.tests == ()
    assert [(v.item, v.reason) for v in rep.violations] == [("message:instagram_dm:0", "unconsented_message"),
                                                             ("record:T-0001", "unconsented_record")]


def test_an_unplanned_record_is_flagged():
    _rep, r = score([(60,)], extra_records=[{"ref": "T-0042", "channel": "instagram_dm",
                                             "sent_at": "2026-12-01T19:00:00Z", "sent_text": "x"}])
    assert [(v.item, v.reason) for v in _rep.violations] == [("record:T-0042", "unplanned_record")]
    assert r.status == "scored"


def test_evaluate_replans_and_never_trusts_a_handed_plan():
    eng, t = one_test()
    other = replace(t, text="Hi. (ZBM responsiveness test - ref T-0001)")
    sent = T(t.at)
    th = [{"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)), "messages": [out_msg(other, sent)]}]
    r = s6.evaluate(eng, now=NOW, records=[record(other, sent)], threads=th).results[0]
    assert r.reason == "text_mismatch"
    with pytest.raises(TypeError):
        s6.evaluate(eng, NOW, [], [])                              # keyword-only: now is explicit


# ---------------------------------------------------------------- hostile input
def _bad_engagements():
    e = engagement
    yield e(business_id=1)
    yield e(business_id="svc 1")
    yield e(vertical="bakery")
    yield e(language="fr")
    yield e(time_zone="Not a zone!")
    yield e(business_hours=dict(HOURS, mon=["17:00", "09:00"]))
    yield e(business_hours=dict(HOURS, mon=["9:00", "17:00"]))
    yield e(business_hours={d: None for d in s6.WEEKDAYS[:6]})
    yield e(handles={"instagram_dm": "Bad Handle"})
    yield e(handles={"instagram_dm": "a.b", "facebook_message": "x" * 61})
    yield e(request={"tests": 0, "horizon_days": 7})
    yield e(request={"tests": True, "horizon_days": 7})
    yield e(request={"tests": 2.0, "horizon_days": 7})
    yield e(request={"tests": 2, "horizon_days": 32})
    yield e(consent=consent(windows_local=[["18:00", "18:00"]]))
    yield e(consent=consent(windows_local=[["18:00", "21:00"], ["20:00", "22:00"]]))
    yield e(consent=consent(windows_local=[["22:00", "02:00"], ["01:00", "03:00"]]))
    yield e(consent=consent(windows_local=[["10:00", "11:00"]] * 5))
    yield e(consent=consent(channels=["instagram_dm", "instagram_dm"]))
    yield e(consent=consent(channels=["sms"]))
    yield e(consent=consent(recorded_at="2026-11-20T00:00:00z"))
    yield e(consent=consent(recorded_at="2026-11-20T00:00Z"))
    yield e(consent=consent(recorded_at="2026-11-2\u0661T00:00:00Z"))
    yield e(consent=consent(recorded_at="2050-01-01T00:00:00Z"))
    yield e(consent=consent(recorded_at="2026-02-30T00:00:00Z"))
    yield e(consent=consent(max_tests=-1))
    yield e(consent=consent(used_tests=False))
    yield e(consent=dict(consent(), extra=1))
    yield e(consent=[])
    yield e(consent={k: v for k, v in consent().items() if k != "channels"})
    yield {**e(), 1: "x"}
    yield "not an engagement"
    yield None


@pytest.mark.parametrize("bad", list(_bad_engagements()))
def test_hostile_engagements_raise_value_error_and_nothing_else(bad):
    before = copy.deepcopy(bad)
    with pytest.raises(ValueError):
        s6.plan_tests(bad, now=NOW)
    with pytest.raises(ValueError):
        s6.evaluate(bad, now=NOW, records=[], threads=[])
    assert bad == before


class _Str(str):
    pass


def test_str_subclasses_and_bad_now_are_refused():
    for now in (_Str(NOW), "2026-12-01T17:00:00", 0, None):
        with pytest.raises(ValueError):
            plan(now=now)
    with pytest.raises(ValueError):
        plan(engagement(business_id=_Str(BID)))


def _bad_evidence():
    eng, t = one_test()
    sent = T(t.at)
    ok_msg = out_msg(t, sent)
    th = {"channel": t.channel, "exported_at": Z(sent + timedelta(days=2)), "messages": [ok_msg]}
    rec = record(t, sent)
    yield [dict(rec, ref="T-1")], [th]
    yield [dict(rec, ref="t-0001")], [th]
    yield [dict(rec, channel="sms")], [th]
    yield [dict(rec, sent_text=1)], [th]
    yield [dict(rec, extra=True)], [th]
    yield [rec] * 101, [th]
    yield "records", [th]
    yield [rec], [th, th]
    yield [rec], [dict(th, messages=[dict(ok_msg, role="bot")])]
    yield [rec], [dict(th, messages=[dict(ok_msg, edited=0)])]
    yield [rec], [dict(th, messages=[dict(ok_msg, sender="Bad Sender")])]
    yield [rec], [dict(th, messages=[dict(ok_msg, text="x" * 2001)])]
    yield [rec], [dict(th, messages=[ok_msg] * 501)]
    yield [rec], [dict(th, exported_at="soon")]
    yield [rec], [{"channel": t.channel, "messages": []}]
    yield [rec], [None]
    yield [rec], {"instagram_dm": th}


@pytest.mark.parametrize("records, threads", list(_bad_evidence()))
def test_hostile_evidence_raises_value_error_and_nothing_else(records, threads):
    eng, _t = one_test()
    before = copy.deepcopy((records, threads))
    with pytest.raises(ValueError):
        s6.evaluate(eng, now=NOW, records=records, threads=threads)
    assert (records, threads) == before


def test_a_deeply_nested_or_huge_input_is_refused_not_crashed():
    deep = []
    for _ in range(5000):
        deep = [deep]
    with pytest.raises(ValueError):
        plan(engagement(consent=consent(channels=deep)))
    with pytest.raises(ValueError):
        plan(engagement(consent=consent(windows_local=deep)))
