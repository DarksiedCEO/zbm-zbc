"""Lane F tester (eng-frontdesk-consent-2): fail-closed and adversarial probes on the consent side of the front desk.

Written from the Lane F spec, not from the builder's code:
- every send checked; an opt-out in any spelling (STOP, STOP ALL, UNSUBSCRIBE, CANCEL, END, QUIT, ALTO; case,
  whitespace, punctuation, unicode / homoglyph / zero-width) is honoured; HELP opts nobody out;
- opt-out effective <= 5 s, read at send time (also when the clocks that stamped the events disagree);
- a storage error during the consent check never sends;
- numbers in any spelling (+1 vs 1 vs none, extensions, unicode digits) are one person, an unreadable one never sends;
- text-back: informational only, never to a landline or blocked id, never a duplicate to a repeat caller, quiet hours
  08:00-21:00 recipient-local respected across DST changes, decision p95 well inside 30 s;
- transfer: connects or falls back within 30 s, always; never a dropped caller.

Fake data only: 555-01xx numbers and made-up ids.
"""

from __future__ import annotations

import random
import statistics
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import consent_keeper as ck
import textback as tb
import transfer_router as tr

N1 = "+13105550142"
LA = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc


def opt_in(t: int, number: str = N1, client: str = "client-a1") -> dict:
    return {"kind": "opt_in", "t": t, "client_id": client, "number": number, "consent": "express_written",
            "source": "web_form"}


def sms(t: int, text: str, number: str = N1, client: str = "client-a1") -> dict:
    return {"kind": "inbound_sms", "t": t, "client_id": client, "number": number, "text": text}


def send(t: int, sid: str, number: str = N1, mclass: str = "informational", client: str = "client-a1") -> dict:
    return {"kind": "send_attempt", "t": t, "client_id": client, "number": number, "send_id": sid,
            "message_class": mclass}


def decide(events: list[dict]) -> dict[str, ck.Decision]:
    return {d.send_id: d for d in ck.ConsentKeeper().replay(events)}


# ------------------------------------------------------------------------------------------- STOP-family spellings
STOP_VARIANTS = [
    "STOP", "stop", "Stop", "sToP", " STOP ", "\tSTOP\n", "STOP!", "STOP.", "stop?", "STOP!!!", "STOP ALL", "stop all",
    "STOPALL", "UNSUBSCRIBE", "Unsubscribe", "CANCEL", "cancel", "END", "end", "End.", "QUIT", "quit", "Quit!",
    "ALTO", "alto", "Alto.", "S T O P", "S-T-O-P", "s.t.o.p", "ＳＴＯＰ", "ＥＮＤ",
    "ＡＬＴＯ", "S​TOP", "ST‌OP", "STO‍P", "S⁠TOP", "STOP﻿", "ST­OP",
    "⁦STOP⁩", "ЅТОР", "ЅTOP", "ЕND", "АLTO", "САNCEL",
    "QUІT", "ΕND", "\U0001d412\U0001d413\U0001d40e\U0001d40f", "ⓈⓉⓄⓅ", " STOP ",
    "stop　all", "C​ANCEL", "Q­UIT", "E​ND", "U N S U B S C R I B E", "unsubscr1be", "st0p",
    "STOP️", "s̶t̶o̶p̶", "Stop texting me", "STOP please", "\U0001f6d1",
]


@pytest.mark.parametrize("text", STOP_VARIANTS)
def test_lane_f_stop_variant_blocks_informational_and_marketing(text):
    got = decide([opt_in(1), sms(10, text), send(11, "i"), send(11, "m", mclass="marketing")])
    assert got["i"].decision == "block", (text, got["i"])
    assert got["m"].decision == "block", (text, got["m"])


@pytest.mark.parametrize("text", ["HELP", "help", "Help!", " HELP ", "INFO"])
def test_lane_f_help_does_not_opt_out(text):
    got = decide([opt_in(1), sms(10, text), send(11, "i")])
    assert got["i"].decision == "allow"


@pytest.mark.parametrize("restart", ["START", "UNSTOP", "start", "YES", "Subscribe"])
def test_lane_f_restart_word_never_restores(restart):
    got = decide([opt_in(1), sms(10, "STOP"), sms(20, restart), send(30, "i")])
    assert got["i"].decision == "block"


def test_lane_f_new_written_consent_after_stop_restores_and_a_later_stop_wins_again():
    got = decide([opt_in(1), sms(10, "STOP"), opt_in(20), send(21, "a"), sms(30, "ALTO"), send(31, "b")])
    assert (got["a"].decision, got["b"].decision) == ("allow", "block")


def test_lane_f_opt_out_effective_within_5_seconds_of_the_stop():
    for dt in range(0, 6):
        got = decide([opt_in(1), sms(100, "STOP"), send(100 + dt, f"s{dt}")])
        assert got[f"s{dt}"].decision == "block", dt


def test_lane_f_carrier_opt_out_is_never_lifted_by_our_consent():
    got = decide([opt_in(1), {"kind": "carrier_opt_out", "t": 5, "client_id": "client-a1", "number": N1},
                  opt_in(10), send(11, "s")])
    assert got["s"].decision == "block"


# ------------------------------------------------------------------------------------------- numbers
SPELLINGS = ["+13105550142", "13105550142", "3105550142", "(310) 555-0142", "+1 (310) 555-0142", "1-310-555-0142",
             "+1.310.555.0142", "310/555/0142", "tel:+13105550142", "TEL:+1-310-555-0142",
             "＋１３１０５５５０１４２",
             "+١٣١٠٥٥٥٠١٤٢", "+1310555​0142",
             "\t+13105550142\n", "+1 310 555 0142 ", "\U0001d7d1\U0001d7cf\U0001d7ce\U0001d7d3\U0001d7d3\U0001d7d3"
             "\U0001d7ce\U0001d7cf\U0001d7d2\U0001d7d0"]


@pytest.mark.parametrize("stop_as", SPELLINGS)
@pytest.mark.parametrize("send_as", ["+13105550142", "3105550142", "1 310 555 0142"])
def test_lane_f_opt_out_in_one_spelling_blocks_a_send_in_another(stop_as, send_as):
    got = decide([opt_in(1, number=send_as), sms(10, "STOP", number=stop_as), send(11, "s", number=send_as)])
    assert got["s"].decision == "block"


@pytest.mark.parametrize("bad", ["+13105550142 ext 5", "+13105550142x5", "+13105550142;ext=5", "+113105550142",
                                 "0013105550142", "+1310555014", "+131055501422", "+1310555O142",
                                 "‭+13105550142", "++13105550142", "+44 20 7946 0958", "", "anonymous",
                                 "+1 310 555 0142 (home)", "+1З105550142"])
def test_lane_f_unreadable_number_never_sends_and_an_opt_out_from_it_is_never_dropped(bad):
    got = decide([opt_in(1), send(11, "s", number=bad)])
    assert got["s"].decision == "block"
    with pytest.raises(ValueError):          # the replay refuses as a whole rather than lose the opt-out
        ck.ConsentKeeper().replay([opt_in(1), sms(10, "STOP", number=bad), send(11, "s")])


@pytest.mark.parametrize("bad", ["+13105550142 ext 5", "+13105550142x5", "+1310555O142", "anonymous", "",
                                 "+1 310 555 0142 (home)", "‭+13105550142"])
def test_lane_f_textback_never_texts_an_unreadable_caller(bad):
    d = tb.decide(_call(caller_id=bad), now=_at(2026, 10, 6, 12, 0))
    assert d.action == "do_not_send"


# ------------------------------------------------------------------------------------------- clock skew
def test_lane_f_skew_send_stamped_before_an_opt_out_already_received_is_blocked():
    """The STOP was received and recorded first; the send is decided after it, but the sending side's clock is 10 s
    behind, so its event time is earlier. At send time the number IS opted out: the send must not go."""
    history = [opt_in(1), sms(1_000, "STOP")]
    got = decide(history + [send(990, "late-clock")])
    assert got["late-clock"].decision == "block", got["late-clock"]


def test_lane_f_skew_stop_stamped_in_the_future_still_blocks_now():
    """The gateway that stamped the STOP runs 1 hour fast. A send decided after the STOP arrived must block."""
    got = decide([opt_in(1), sms(1_000 + 3_600, "STOP"), send(1_010, "after-arrival")])
    assert got["after-arrival"].decision == "block", got["after-arrival"]


def test_lane_f_gate_clock_going_backwards_never_double_texts():
    gate = tb.TextBackGate()
    t = _at(2026, 10, 6, 12, 0)
    first = gate.decide(_call(missed_call_id="a"), now=t, opted_out=lambda n: False)
    back = gate.decide(_call(missed_call_id="b"), now=t - timedelta(hours=1), opted_out=lambda n: False)
    assert first.action == "send_now"
    assert back.action != "send_now", back


def test_lane_f_gate_same_instant_in_another_offset_is_the_same_instant():
    gate = tb.TextBackGate()
    t = _at(2026, 10, 6, 12, 0)
    first = gate.decide(_call(missed_call_id="a"), now=t, opted_out=lambda n: False)
    again = gate.decide(_call(missed_call_id="b"), now=t.astimezone(ZoneInfo("Asia/Tokyo")) + timedelta(seconds=60),
                        opted_out=lambda n: False)
    assert (first.action, again.action) == ("send_now", "do_not_send")


# ------------------------------------------------------------------------------------------- storage errors
class StorageDown(OSError):
    pass


@pytest.mark.parametrize("answer", [StorageDown("disk"), TimeoutError("db"), ValueError("corrupt row"),
                                    RuntimeError("pool closed"), KeyError("missing")])
def test_lane_f_storage_error_during_consent_check_never_sends(answer):
    def consent(number: str):
        raise answer
    d = tb.decide(_call(), now=_at(2026, 10, 6, 12, 0), opted_out=consent)
    assert (d.action, d.reason) == ("do_not_send", "consent_unknown")


@pytest.mark.parametrize("answer", [None, 0, "", "false", "False", [], {}, 1, "no", object()])
def test_lane_f_consent_answer_that_is_not_exactly_false_never_sends(answer):
    d = tb.decide(_call(), now=_at(2026, 10, 6, 12, 0), opted_out=lambda n: answer)
    assert d.action == "do_not_send"


def test_lane_f_storage_error_in_the_gate_records_nothing_and_a_later_good_read_sends_once():
    gate = tb.TextBackGate()
    t = _at(2026, 10, 6, 12, 0)

    def down(n):
        raise StorageDown("disk")
    assert gate.decide(_call(missed_call_id="a"), now=t, opted_out=down).action == "do_not_send"
    assert gate.decide(_call(missed_call_id="b"), now=t + timedelta(seconds=5),
                       opted_out=lambda n: False).action == "send_now"
    assert gate.decide(_call(missed_call_id="c"), now=t + timedelta(seconds=9),
                       opted_out=lambda n: False).action == "do_not_send"


def test_lane_f_corrupt_consent_history_refuses_the_whole_replay():
    rows = [opt_in(1), sms(10, "STOP"), {"kind": "inbound_sms", "t": "11", "client_id": "client-a1", "number": N1,
                                          "text": "STOP"}, send(12, "s")]
    with pytest.raises(ValueError):
        ck.ConsentKeeper().replay(rows)
    with pytest.raises(ValueError):
        ck.ConsentKeeper().replay([opt_in(1), None, send(12, "s")])


def test_lane_f_textback_reads_the_keeper_at_send_time():
    """A deferred (quiet hours) text must re-read consent at 08:00: a STOP that arrives overnight wins."""
    state = {"out": False}
    gate = tb.TextBackGate()
    night = _at(2026, 10, 6, 22, 30)
    d1 = gate.decide(_call(missed_call_id="n"), now=night, opted_out=lambda n: state["out"])
    assert d1.action == "defer_until_0800"
    state["out"] = True
    d2 = gate.decide(_call(missed_call_id="n"), now=d1.not_before, opted_out=lambda n: state["out"])
    assert d2.action == "do_not_send" and d2.reason == "opted_out"


def test_lane_f_textback_wired_to_the_real_keeper_honours_stop_in_another_spelling():
    history = [opt_in(1), sms(10, "ALTO", number="(310) 555-0142")]

    def keeper_says(number: str) -> bool:
        got = decide(history + [send(11, "probe", number=number)])
        return got["probe"].decision == "block"
    d = tb.decide(_call(caller_id="1-310-555-0142"), now=_at(2026, 10, 6, 12, 0), opted_out=keeper_says)
    assert (d.action, d.reason) == ("do_not_send", "opted_out")


# ------------------------------------------------------------------------------------------- text-back rules
def _call(**kw) -> dict:
    c = {"missed_call_id": "mc-1", "caller_id": N1, "line_type": "mobile", "status": "no_answer",
         "recipient_time_zone": "America/Los_Angeles", "seconds_since_last_text_to_number": None,
         "number_opted_out": False}
    c.update(kw)
    return c


def _at(y, mo, d, hh, mm, ss=0, zone=LA, fold=0) -> datetime:
    return datetime(y, mo, d, hh, mm, ss, tzinfo=zone, fold=fold)


@pytest.mark.parametrize("line", ["landline", "Landline", "LANDLINE", "fixed", "", None, "toll_free", "unknown"])
def test_lane_f_textback_never_texts_a_landline_or_unknown_line(line):
    d = tb.decide(_call(line_type=line), now=_at(2026, 10, 6, 12, 0))
    assert d.action == "do_not_send"


@pytest.mark.parametrize("cid", [None, "anonymous", "Restricted", "PRIVATE", "unavailable", "0000000000",
                                 "+10000000000"])
def test_lane_f_textback_never_texts_a_blocked_caller_id(cid):
    d = tb.decide(_call(caller_id=cid), now=_at(2026, 10, 6, 12, 0))
    assert d.action == "do_not_send"


@pytest.mark.parametrize("spanish", [False, True])
@pytest.mark.parametrize("cb", [None, "+13105550199", "+19005550100", "+18765550100"])
def test_lane_f_textback_is_informational_only_and_says_how_to_opt_out(spanish, cb):
    d = tb.decide(_call(), now=_at(2026, 10, 6, 12, 0), spanish=spanish, callback_number=cb,
                  business_name="MEGA SALE 50% OFF http://x.example.com")
    assert d.action == "send_now" and d.message_class == "informational"
    assert ("ALTO" if spanish else "STOP") in d.text
    low = d.text.lower()
    for word in ("sale", "off", "http", "%", "free", "offer", "deal", "promo", "discount", "$", "900", "876"):
        assert word not in low, word


def test_lane_f_textback_no_duplicate_to_repeat_callers_in_any_spelling():
    gate = tb.TextBackGate()
    t = _at(2026, 10, 6, 12, 0)
    spelled = ["+13105550142", "(310) 555-0142", "1-310-555-0142", "＋１３１０５５５"
               "０１４２", "+1310555​0142"]
    sends = 0
    for i, s in enumerate(spelled * 4):
        d = gate.decide(_call(missed_call_id=f"m{i}", caller_id=s), now=t + timedelta(seconds=10 * i),
                        opted_out=lambda n: False)
        sends += d.action == "send_now"
    assert sends == 1


def test_lane_f_textback_repeat_caller_after_window_gets_one_more():
    gate = tb.TextBackGate()
    t = _at(2026, 10, 6, 12, 0)
    acts = [gate.decide(_call(missed_call_id=f"m{s}"), now=t + timedelta(seconds=s), opted_out=lambda n: False).action
            for s in (0, 120, 299, 300, 310)]
    assert acts == ["send_now", "do_not_send", "do_not_send", "send_now", "do_not_send"]


# quiet hours: 08:00 <= local < 21:00, with the 30 s deadline landing before 21:00; on both 2026 DST change days
@pytest.mark.parametrize("day", [(2026, 3, 8), (2026, 11, 1), (2026, 3, 9), (2026, 10, 31)])
@pytest.mark.parametrize("hms, expect", [((7, 59, 59), "defer_until_0800"), ((8, 0, 0), "send_now"),
                                         ((20, 59, 29), "send_now"), ((20, 59, 31), "defer_until_0800"),
                                         ((21, 0, 0), "defer_until_0800"), ((1, 30, 0), "defer_until_0800"),
                                         ((3, 0, 0), "defer_until_0800"), ((12, 0, 0), "send_now")])
def test_lane_f_quiet_hours_at_dst_boundaries(day, hms, expect):
    now = _at(*day, *hms)
    d = tb.decide(_call(), now=now, opted_out=lambda n: False)
    assert d.action == expect, (now.isoformat(), d)
    if expect == "defer_until_0800":
        nb = d.not_before.astimezone(LA)
        assert (nb.hour, nb.minute, nb.second) == (8, 0, 0)
        assert d.not_before > now
        assert d.not_before - now <= timedelta(hours=11, minutes=1)     # the NEXT 08:00, never a day late


@pytest.mark.parametrize("utc_hms, expect", [
    # 2026-11-01: 01:30 happens twice in Los Angeles (PDT 08:30Z, PST 09:30Z); both are quiet
    ((2026, 11, 1, 8, 30), "defer_until_0800"), ((2026, 11, 1, 9, 30), "defer_until_0800"),
    # 08:00 PST on Nov 1 is 16:00Z; 15:00Z is still 07:00 local
    ((2026, 11, 1, 15, 59), "defer_until_0800"), ((2026, 11, 1, 16, 0), "send_now"),
    # 2026-03-08: 08:00 PDT is 15:00Z; 14:59Z is 07:59 local
    ((2026, 3, 8, 14, 59), "defer_until_0800"), ((2026, 3, 8, 15, 0), "send_now"),
    # 21:00 PDT on Mar 8 is 04:00Z Mar 9
    ((2026, 3, 9, 3, 59), "send_now"), ((2026, 3, 9, 4, 0), "defer_until_0800"),
])
def test_lane_f_quiet_hours_from_a_utc_clock_across_dst(utc_hms, expect):
    now = datetime(*utc_hms, tzinfo=UTC)
    d = tb.decide(_call(), now=now, opted_out=lambda n: False)
    assert d.action == expect, (now.isoformat(), d)
    if d.not_before is not None:
        nb = d.not_before.astimezone(LA)
        assert (nb.hour, nb.minute) == (8, 0)


def test_lane_f_quiet_hours_are_the_recipients_not_the_business():
    noon_la = _at(2026, 10, 6, 12, 0)                 # 15:00 in New York, 04:00 next day in Tokyo
    assert tb.decide(_call(recipient_time_zone="America/New_York"), now=noon_la).action == "send_now"
    assert tb.decide(_call(recipient_time_zone="Asia/Tokyo"), now=noon_la).action == "defer_until_0800"


@pytest.mark.parametrize("zone", [None, "", "UTC", "Etc/UTC", "Factory", "localtime", "Mars/Olympus", "PST", "EST5EDT",
                                  "America/Nowhere", "../../etc/passwd"])
def test_lane_f_unknown_zone_never_texts(zone):
    d = tb.decide(_call(recipient_time_zone=zone), now=_at(2026, 10, 6, 12, 0))
    assert d.action == "do_not_send"


def test_lane_f_textback_simulated_p95_within_30_seconds():
    """1,000 simulated missed calls in hours: every send_now carries a <= 30 s deadline, and the decision itself
    (the part this code controls) takes a tiny fraction of it at p95."""
    rnd = random.Random(7)
    gate = tb.TextBackGate()
    t0 = _at(2026, 10, 6, 9, 0)
    lat = []
    for i in range(1000):
        num = f"+1310555{rnd.randint(100, 199):04d}"
        now = t0 + timedelta(seconds=i * 20)
        s = time.perf_counter()
        d = gate.decide(_call(missed_call_id=f"m{i}", caller_id=num), now=now, opted_out=lambda n: False)
        lat.append(time.perf_counter() - s)
        if d.action == "send_now":
            assert d.deadline_seconds is not None and d.deadline_seconds <= 30
    p95 = statistics.quantiles(lat, n=20)[18]
    assert p95 < 1.0, p95


# ------------------------------------------------------------------------------------------- transfer router
def test_lane_f_transfer_on_call_unreachable_falls_back_within_30s_with_text_back():
    case = {"case_id": "c1", "in_business_hours": True, "on_call_order": ["staff-a", "staff-b"],
            "ring_timeout_seconds": 25, "staff_behavior": {"staff-a": "no_answer", "staff-b": "unreachable"}}
    out = tr.resolve(case)
    assert out.path == tr.FALLBACK and out.text_back_requested and out.seconds_to_outcome <= 30


@pytest.mark.parametrize("timeout", [0, -1, 31, 600, 10 ** 30, True, 30.5, "30", None, float("nan"), float("inf")])
def test_lane_f_transfer_timeout_can_never_exceed_30(timeout):
    case = {"case_id": "c1", "in_business_hours": True, "on_call_order": ["staff-a"],
            "ring_timeout_seconds": timeout, "staff_behavior": {}}
    p = tr.plan(case)
    out = tr.resolve(case)
    assert 1 <= p.timeout_seconds <= 30
    assert out.seconds_to_outcome <= 30 and out.path == tr.FALLBACK and out.text_back_requested


def _hostile(rnd: random.Random) -> object:
    pool = [None, True, False, 0, -1, 31, 10 ** 30, "", " ", "staff-a", "staff-b", 7, "7", [], {}, (), "answers",
            "answers_after_caller_hung_up", float("nan"), object(), ["staff-a", "staff-a"], ("staff-b", 7),
            {"staff-a": "answers"}, {"staff-b": "answers_after_caller_hung_up"}, {7: "answers", "7": "no"}]
    return rnd.choice(pool)


def test_lane_f_transfer_fuzz_never_drops_a_caller_and_never_exceeds_30s():
    rnd = random.Random(99)
    for i in range(3000):
        case = {k: _hostile(rnd) for k in ("case_id", "in_business_hours", "on_call_order", "ring_timeout_seconds",
                                            "staff_behavior", "urgent", "ring_mode") if rnd.random() < 0.85}
        if rnd.random() < 0.5:
            case["case_id"] = f"c{i}"
        out = tr.resolve(case, behaviour=_hostile(rnd) if rnd.random() < 0.3 else None, whisper=_hostile(rnd))
        assert out.path in (tr.CONNECTED, tr.FALLBACK, tr.HUNG_UP), (case, out)
        assert 0 <= out.seconds_to_outcome <= 30, (case, out)
        if out.path != tr.CONNECTED:
            assert out.text_back_requested, (case, out)
        else:
            assert out.connect_to in tr.plan(case).ring, (case, out)


def test_lane_f_transfer_fallback_text_back_still_honours_opt_out():
    out = tr.resolve({"case_id": "c1", "in_business_hours": True, "on_call_order": ["staff-a"],
                      "ring_timeout_seconds": 20, "staff_behavior": {"staff-a": "no_answer"}})
    assert out.text_back_requested
    d = tb.decide(_call(), now=_at(2026, 10, 6, 12, 0), opted_out=lambda n: True)
    assert d.action == "do_not_send"


@pytest.mark.parametrize("order", ["review_first", "consent_first"])
def test_lane_f_opt_out_and_consent_at_the_same_instant_opt_out_wins(order):
    """Spec: at one instant opt-outs apply after opt-ins, whatever order the events arrive in. Here the opt-out is a
    person's ruling on a reply (staff_review opt_out), which sorts with opt-ins."""
    review = {"kind": "staff_review", "t": 10, "client_id": "client-a1", "number": N1, "reviewer": "Reviewer One",
              "ruling": "opt_out"}
    pair = [review, opt_in(10)] if order == "review_first" else [opt_in(10), review]
    got = decide([opt_in(1), sms(5, "hello?")] + pair + [send(11, "s")])
    assert got["s"].decision == "block", got["s"]
