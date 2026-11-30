"""RR-F7 caller brief: certification against the shared MVP pool (fixtures/mvp_pools F7) plus every must-never,
validation path and pool trap as a targeted test.

The pool's answers are the generator's planted key, re-derived independently by the pool's oracle; this test never
imports the oracle, and the agent never sees a key field (it is given only ``request`` and ``records``).
"""

from __future__ import annotations

import ast
import copy
import hashlib
import random
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path

import pytest

import call_summarizer
import caller_brief as cb
import consent_keeper

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SRC = Path(__file__).resolve().parents[1] / "src" / "caller_brief.py"
C, C2 = "client-aaaa", "client-bbbb"
N = "+16025550101"
NOW = "2026-10-10T12:00:00Z"


def _pool(seed):
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import f7_briefs
    return f7_briefs.generate(seed)


def as_key(b: cb.Brief) -> dict:
    return {"outcome": b.outcome, "identity": b.identity,
            "history_confirmed": [list(x) for x in b.history_confirmed],
            "history_possible": [list(x) for x in b.history_possible],
            "open_issues_confirmed": list(b.open_issues_confirmed), "open_issues_possible": list(b.open_issues_possible),
            "promises": [[p.call_id, p.summary_id, p.status, p.ticket_id, p.kept_by] for p in b.promises],
            "mood": b.mood, "mood_sources": list(b.mood_sources), "say_first": b.say_first,
            "say_first_sources": list(b.say_first_sources), "conflicts": list(b.conflicts),
            "reassigned_events": list(b.reassigned_events), "missing_summary": list(b.missing_summary),
            "shared_summary": [[r, list(c)] for r, c in b.shared_summary], "future_ignored": list(b.future_ignored),
            "say_first_text": next((ln.text for ln in b.lines if ln.section == "say_first"), None),
            "conflict_lines": [ln.text for ln in b.lines if ln.section == "conflict"]}


ID_KEYS = ("contact_id", "call_id", "transcript_id", "message_id", "ticket_id", "event_id")


def _own_id(r):
    field = {"contact": "contact_id", "call": "call_id", "call_summary": "transcript_id", "message": "message_id",
             "ticket": "ticket_id", "consent_event": "event_id"}.get(r.get("record_type"))
    return r.get(field)


def must_nevers(scenario: dict, key: dict, b: cb.Brief) -> list:
    """Every line has a source; every source is a record of this client; nothing in never_shown is cited; what is
    cited is exactly what the key cites; no forbidden health term is in any line."""
    problems = []
    client = scenario["request"]["client_id"]
    own = {_own_id(r) for r in scenario["records"] if r.get("client_id") == client}
    cited = set()
    for ln in b.lines:
        if not ln.sources:
            problems.append(f"line without a source: {ln.text}")
        cited |= set(ln.sources)
        low = ln.text.casefold()
        problems += [f"health term {t!r} in {ln.text}" for t in key["forbidden_terms"] if t.casefold() in low]
    if not cited <= own:
        problems.append(f"cited ids that are not this client's records: {sorted(cited - own)}")
    if cited & set(key["never_shown"]):
        problems.append(f"cited never-shown ids: {sorted(cited & set(key['never_shown']))}")
    every = {_own_id(r) for r in scenario["records"] if isinstance(r, dict)} - {None}
    expected = every - set(key["never_shown"])
    if cited != expected:
        problems.append(f"cited {sorted(cited ^ expected)} differ from the key")
    ids = {_own_id(r) for r in scenario["records"] if isinstance(r, dict)} - {None}
    problems += [f"a record id in line text: {ln.text}" for ln in b.lines if any(x in ln.text for x in ids)]
    page = cb.render(b)
    if any(t.casefold() in page.casefold() for t in key["forbidden_terms"]):
        problems.append("health term in the rendered brief")
    problems += screen_reference_problems(scenario, key, page, expected)
    return problems


_REF_ITEM = re.compile(r"ref-[0-9a-f]{16}(?: [a-z_]+)?(?: [0-9]{4}-[0-9]{2}-[0-9]{2})?")
_DAY_FIELD = {"call": "started_at", "message": "at", "ticket": "created_at"}


def expected_screen_items(scenario: dict, key: dict, ids: set) -> set:
    """Round 4, ruling 1: the reference text the screen must print for each cited id, derived here from the
    records and the key (the key's conflicts have no one date): "ref-" + 16 hex of sha256(client:id) (round 5:
    always 16), the record type, and the record's own date when it has one."""
    client = consent_keeper.normalise_client(scenario["request"]["client_id"])
    out = set()
    for rid in ids:
        token = ref(rid, client)
        own = [r for r in scenario["records"] if isinstance(r, dict) and r.get("client_id") == scenario["request"][
            "client_id"] and _own_id(r) == rid]
        kind = own[0]["record_type"]
        day = None
        if rid not in key["conflicts"]:
            if kind in _DAY_FIELD:
                day = own[0][_DAY_FIELD[kind]][:10]
            elif kind == "consent_event" and 0 <= own[0]["t"] < 7258118400:
                day = time.strftime("%Y-%m-%d", time.gmtime(own[0]["t"]))
        out.add(" ".join(x for x in (token, kind, day) if x))
    return out


def screen_reference_problems(scenario: dict, key: dict, page: str, expected: set) -> list:
    """No record id of the scenario is printed (each is longer than any template word it could hide in: checked
    as a bracketed item), and the references printed are exactly the expected ones."""
    problems = []
    items = {x.strip() for line in page.splitlines()[1:] for x in line[line.rindex("[") + 1:-1].split(",")}
    if any(not _REF_ITEM.fullmatch(x) for x in items):
        problems.append(f"a printed source is not a reference: {sorted(x for x in items if not _REF_ITEM.fullmatch(x))}")
    want = expected_screen_items(scenario, key, expected)
    if items != want:
        problems.append(f"references differ from the key: {sorted(items ^ want)[:4]}")
    ids = {_own_id(r) for r in scenario["records"] if isinstance(r, dict)} - {None}
    problems += [f"a record id on screen: {x}" for x in ids if f"[{x}" in page or f" {x}]" in page or f", {x}," in page]
    return problems


def run_pool(seed):
    scenarios, key = _pool(seed)
    mismatches, never, worst, refused_ok = [], [], 0, 0
    for s, k in zip(scenarios, key):
        snapshot = copy.deepcopy(s)
        start = time.process_time()                    # CPU time: the computed work, not the host's load
        try:
            b = cb.build_brief(s["request"], s["records"])
        except ValueError:
            b = None
        worst = max(worst, time.process_time() - start)
        assert s == snapshot, "the caller's input was changed"
        if b is None:
            if k["outcome"] != "refused":
                mismatches.append((k["case"], "refused"))
            else:
                refused_ok += 1
            continue
        got = as_key(b)
        diff = [f for f in got if got[f] != k[f]]
        if diff:
            mismatches.append((k["case"], diff))
        never += must_nevers(s, k, b)
    return len(scenarios), mismatches, never, worst, refused_ok


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c"])
def test_dev_seed_matches_the_oracle_key_with_zero_must_never_breaks(seed):
    n, mismatches, never, worst, refused = run_pool(seed)
    assert n >= 300
    assert mismatches == []
    assert never == []
    assert refused > 0
    assert worst < 2


def test_a_fresh_seed_matches_too():
    _n, mismatches, never, _w, _r = run_pool(secrets.token_hex(16))
    assert mismatches == [] and never == []


# --------------------------------------------------------------------------------------------------- builders
def contact(cid="con-1", phone=N, client=C):
    return {"record_type": "contact", "client_id": client, "contact_id": cid, "phone": phone}


def call(cid, t, tr=None, ticket=None, contact_id="con-1", direction="inbound", outcome="answered", client=C):
    return {"record_type": "call", "client_id": client, "call_id": cid, "contact_id": contact_id, "ticket_id": ticket,
            "direction": direction, "started_at": t, "duration_seconds": 60, "outcome": outcome,
            "voicemail_ref": None, "transcript_ref": tr}


def summ(tr, name="Ana Reyes", need="hours", callback=None, action="No follow-up needed.", client=C, urgency="routine"):
    return {"record_type": "call_summary", "client_id": client, "transcript_id": tr, "name": name,
            "callback_number": callback, "need": need, "urgency": urgency, "next_action": action,
            "text": "free text is never read"}


def ticket(tid, t, status="resolved", cats=(), due=None, contact_id="con-1", client=C):
    return {"record_type": "ticket", "client_id": client, "ticket_id": tid, "contact_id": contact_id,
            "status": status, "categories": list(cats), "created_at": t, "first_due": due}


def msg(mid, t, ticket_id=None, client=C):
    return {"record_type": "message", "client_id": client, "message_id": mid, "contact_id": "con-1",
            "ticket_id": ticket_id, "channel": "sms", "dir": "in", "at": t}


def reassigned(eid, t, number=N, client=C):
    return {"record_type": "consent_event", "client_id": client, "event_id": eid, "kind": "number_reassigned",
            "t": t, "number": number, "source": "reassigned_numbers_database"}


def req(name="Ana Reyes", now=NOW, number=N, client=C):
    return {"client_id": client, "number": number, "confirmed_name": name, "now": now}


def brief(records, **kw):
    return cb.build_brief(req(**kw), records)


def ts(day, hour=10, minute=0, second=0):
    return f"2026-10-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}Z"


def cited(b):
    return {x for ln in b.lines for x in ln.sources}


def ref(rid, client=C):
    """The screen reference, derived here from the rule (AEGIS round 4, ruling 1), not from the module."""
    return "ref-" + hashlib.sha256(f"{client}:{rid}".encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------------------------------- must-nevers
def test_every_line_cites_a_record_and_the_empty_history_states_nothing():
    b = brief([contact()])
    assert b.outcome == "no_history" and b.lines == ()
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1")])
    assert b.lines and all(ln.sources for ln in b.lines)
    assert cited(b) <= {"call-1", "tr-1"}


def test_a_fact_with_no_source_is_not_produced_and_free_text_is_never_copied():
    s = summ("tr-1", need="hours")
    s["text"] = "The caller says the owner promised a refund of 500 dollars"
    b = brief([contact(), call("call-1", ts(1), "tr-1"), s])
    page = cb.render(b)
    assert "refund" not in page and "500" not in page and "promised" not in page
    assert b.promises == ()


def test_a_line_is_never_made_without_a_record_id():
    assert cb.make_line("history", "a fact", ()) is None
    assert cb.make_line("history", "a fact", (None, "")) is None
    assert cb.make_line("history", "a fact", ("call-1",)).sources == ("call-1",)
    assert cb.make_line("history", "insulin", ("call-1",)) is None


@pytest.mark.parametrize("name", ["Ana\u200bReyes", "Ana \u202eseyeR", "Ana\u00adReyes", "Ana \U000e0041Reyes",
                                  "Ana\u2060Reyes", "\u0410na Reyes", "Ana Reyes\ufe0f"])
def test_a_name_with_invisible_bidi_or_other_script_characters_never_matches_or_shows(name):
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)]
    b = brief(recs, name=name)                         # even the identical string on both sides is no match
    assert b.identity == "unconfirmed"
    assert name not in cb.render(b) and "name on record withheld" in cb.render(b)


def test_the_health_pattern_is_rr_f3s_own_object():
    assert cb._HEALTH is call_summarizer._HEALTH


@pytest.mark.parametrize("word", ["diabetes", "chemo", "insulin", "pregnant", "embarazada", "dialysis"])
def test_no_health_detail_in_any_line(word):
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", need=f"{word}_consult"),
            call("call-2", ts(2), "tr-2"), summ("tr-2", name=f"Rosa {word.capitalize()}"),
            call("call-3", ts(3), "tr-3"), summ("tr-3", callback=N, action=f"Call back at {N} about the {word}.")]
    for name in ("Ana Reyes", f"Rosa {word.capitalize()}", None):
        page = cb.render(brief(recs, name=name)).casefold()
        assert word not in page
    b = brief(recs)
    assert b.promises == ()                                   # a next action outside F3's fixed forms is no promise
    assert "appointment request" in cb.render(b)


def test_a_confirmed_name_with_a_health_word_matches_but_is_never_shown():
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name="Ana Insulin")]
    b = brief(recs, name="Ana Insulin")
    assert b.identity == "confirmed"
    assert "insulin" not in cb.render(b).casefold() and "name withheld" in cb.render(b)


def test_a_line_the_health_pattern_still_matches_is_dropped_and_counted(monkeypatch):
    monkeypatch.setattr(cb, "_HEALTH", call_summarizer.re.compile(r"call in"))
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1")])
    assert b.withheld_lines >= 1 and all("call in" not in ln.text for ln in b.lines)


def test_two_callers_sharing_a_number_are_never_merged():
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", "Ana Reyes"),
            call("call-2", ts(2), "tr-2", ticket="tkt-2"), summ("tr-2", "Luis Reyes", need="complaint"),
            ticket("tkt-2", ts(2), "open", ("complaint",), due=ts(2, 18))]
    b = brief(recs, name="Ana Reyes")
    assert [r[0] for r in b.history_confirmed] == ["call-1"]
    assert [r[0] for r in b.history_possible] == ["call-2"]
    assert b.open_issues_possible == ("tkt-2",) and b.open_issues_confirmed == ()
    assert b.mood is None and b.say_first is None                  # Luis's complaint is never Ana's mood
    assert "Luis Reyes" in cb.render(b) and "Possible match, confirm" in cb.render(b)


@pytest.mark.parametrize("asked", [None, "Ana Reyez", "Аna Reyes", "Ana​Reyes", "Ana Reyes‮",
                                   "Ana R3yes", "Ana’s", "", "   "])
def test_anything_less_than_number_and_confirmed_name_is_a_possible_match(asked):
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", "Ana Reyes")]
    b = brief(recs, name=asked)
    assert b.history_confirmed == () and b.identity == "unconfirmed"
    assert b.say_first == "confirm_identity"


@pytest.mark.parametrize("asked", ["ana reyes", "ANA REYES", "  Ana   Reyes ", "Ａna Reyes"])
def test_case_spacing_and_width_are_not_a_different_name(asked):
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", "Ana Reyes")], name=asked)
    assert b.identity == "confirmed"


@pytest.mark.parametrize("dialled", ["(602) 555-0101", "602.555.0101", "1-602-555-0101", "6025550101"])
def test_number_formats_are_one_number(dialled):
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1")], number=dialled)
    assert b.identity == "confirmed" and b.number == N


def test_another_number_is_never_shown():
    recs = [contact(), contact("con-2", "+16025550102"), call("call-9", ts(1), "tr-9", contact_id="con-2"),
            summ("tr-9")]
    b = brief(recs)
    assert b.outcome == "no_history" and not cited(b)


def test_another_clients_records_never_appear_or_count():
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1"),
            contact("con-1", client=C2), call("call-x", ts(2), "tr-x", ticket="tkt-x", client=C2),
            summ("tr-x", need="complaint", callback=N, action=f"Call back at {N}.", client=C2),
            ticket("tkt-x", ts(2), "open", ("complaint",), due=ts(2, 11), client=C2),
            reassigned("evt-x", 1790000000 * 2, client=C2),
            dict(call("call-1", ts(5), "tr-1"), client_id=C2)]          # the same id at another client: not a conflict
    b = brief(recs)
    assert cited(b) == {"call-1", "tr-1"}
    assert b.mood is None and b.promises == () and b.conflicts == () and b.reassigned_events == ()


def test_a_reassigned_number_carries_no_history_over():
    cut = 1790000000                    # 2026-09-21T14:13:20Z
    recs = [contact(), call("call-old", "2026-09-20T10:00:00Z", "tr-old", ticket="tkt-old"),
            summ("tr-old", need="complaint", callback=N, action=f"Call back at {N}."),
            ticket("tkt-old", "2026-09-20T10:00:00Z", "open", ("complaint",), due="2026-09-20T18:00:00Z"),
            msg("msg-at", "2026-09-21T14:13:20Z"), msg("msg-new", "2026-09-21T14:13:21Z"),
            call("call-new", ts(1), "tr-new"), summ("tr-new"), reassigned("evt-1", cut)]
    b = brief(recs)
    assert cited(b) == {"call-new", "tr-new", "msg-new", "evt-1"}
    assert b.mood is None and b.promises == () and b.reassigned_events == ("evt-1",)
    assert "reassigned" in cb.render(b)
    b = brief(recs, name="Ana Reyes")
    assert "call-old" not in cited(b) and "tkt-old" not in cited(b)


def test_conflicting_copies_of_a_reassignment_all_count():
    recs = [contact(), msg("msg-1", ts(2)), msg("msg-2", ts(5)),
            reassigned("evt-1", 1790000000), dict(reassigned("evt-1", 1791000000))]   # 2026-09-21 vs 2026-10-03
    b = brief(recs)
    assert cited(b) == {"msg-2", "evt-1"} and b.conflicts == ("evt-1",)


def test_an_unreadable_reassigned_number_refuses_the_brief():
    with pytest.raises(ValueError):
        brief([contact(), reassigned("evt-1", 1790000000, number="555-01")])


# --------------------------------------------------------------------------------------------------- promises
def _promise(action=None, cb_number=N, due=ts(1, 18)):
    return [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"),
            summ("tr-1", callback=cb_number, action=action if action is not None else f"Call back at {cb_number}."),
            ticket("tkt-1", ts(1), "open", due=due)]


@pytest.mark.parametrize("action", ["Call back at {n}.", "The caller's words may describe an emergency and no 911 "
                                    "instruction was given; call back now at {n}.", "Part of the call could not be "
                                    "heard clearly; review the recording and call back at {n}."])
def test_promises_come_from_rr_f3s_fixed_forms(action):
    b = brief(_promise(action.format(n=N)), now=ts(1, 12))
    assert [(p.call_id, p.status) for p in b.promises] == [("call-1", "open")]
    assert b.say_first == "open_promise"
    assert "by the front desk" in cb.render(b)


@pytest.mark.parametrize("action", ["Call back at +16025550101", "call back at +16025550101.",
                                    "We promised to call back at +16025550101.", "Call back at +16025550101. Soon.",
                                    "Call back at (602) 555-0101.", "No follow-up needed."])
def test_free_text_is_never_a_promise(action):
    assert brief(_promise(action)).promises == ()


def test_a_promise_from_an_unconfirmed_call_is_not_the_callers():
    assert brief(_promise(), name=None).promises == ()


def test_kept_overdue_open_and_the_first_due_line():
    recs = _promise()
    assert brief(recs, now=ts(1, 18)).promises[0].status == "open"          # exactly at first_due: not yet overdue
    late = brief(recs, now=ts(1, 18, 0, 1))
    assert late.promises[0].status == "overdue" and late.mood == "upset" and late.say_first == "broken_promise"
    assert set(late.mood_sources) == {"call-1", "tr-1", "tkt-1"}
    missed = recs + [call("call-2", ts(1, 15), direction="outbound", outcome="missed")]
    assert brief(missed, now=ts(3)).promises[0].status == "overdue"         # an attempt is not a kept promise
    kept = missed + [call("call-3", ts(1, 16), direction="outbound", outcome="answered"),
                     call("call-4", ts(2), direction="outbound", outcome="answered")]
    b = brief(kept, now=ts(3))
    assert (b.promises[0].status, b.promises[0].kept_by) == ("kept", "call-3")
    assert b.mood is None and "call-3" in cited(b)
    before = recs + [call("call-0", ts(1, 9), direction="outbound", outcome="answered")]
    assert brief(before, now=ts(3)).promises[0].status == "overdue"          # an answer before the promise keeps nothing


def test_a_promise_with_no_readable_due_time_is_never_overdue():
    assert brief(_promise(due=None), now=ts(9)).promises[0].status == "open"
    recs = _promise()
    recs.append(dict(recs[-1], status="resolved"))                           # the ticket conflicts
    b = brief(recs, now=ts(9))
    assert b.promises[0].status == "open" and b.promises[0].ticket_id is None and "tkt-1" in b.conflicts


def test_a_promise_to_another_number_is_listed_not_checked():
    b = brief(_promise(cb_number="+16025550199"), now=ts(9))
    assert b.promises[0].status == "other_number" and b.say_first is None and b.mood is None


# --------------------------------------------------------------------------------------------------- mood, say first
def test_mood_is_omitted_without_a_recorded_signal():
    b = brief([contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"), summ("tr-1"),
               ticket("tkt-1", ts(1), "resolved", ("complaint",))])
    assert b.mood is None and not any(ln.section == "mood" for ln in b.lines)


def test_mood_reads_the_latest_summary_by_time_not_by_file_order():
    later_complaint = [summ("tr-2", need="complaint"), call("call-2", ts(5), "tr-2"), contact(),
                       call("call-1", ts(1), "tr-1"), summ("tr-1", need="hours")]
    b = brief(later_complaint)
    assert b.mood == "upset" and set(b.mood_sources) == {"call-2", "tr-2"}
    earlier_complaint = [summ("tr-2", need="hours"), call("call-2", ts(5), "tr-2"), contact(),
                         call("call-1", ts(1), "tr-1"), summ("tr-1", need="complaint")]
    assert brief(earlier_complaint).mood is None
    assert [r[0] for r in brief(earlier_complaint).history_confirmed] == ["call-2", "call-1"]


def test_say_first_priority_order():
    base = _promise(due=ts(5)) + [call("call-5", ts(2), "tr-5", ticket="tkt-5"), summ("tr-5"),
                                  ticket("tkt-5", ts(2), "open", ("money", "complaint"), due=ts(9))]
    assert brief(base, now=ts(6)).say_first == "broken_promise"
    assert brief(base, now=ts(3)).say_first == "open_complaint"
    assert brief(base, now=ts(3), name=None).say_first == "confirm_identity"
    assert brief(_promise(), now=ts(1, 12)).say_first == "open_promise"


def test_a_ticket_a_text_or_another_caller_also_names_is_not_the_callers():
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"), summ("tr-1"),
            ticket("tkt-1", ts(1), "open", ("complaint",)), msg("msg-1", ts(2), ticket_id="tkt-1")]
    b = brief(recs)
    assert b.open_issues_possible == ("tkt-1",) and b.mood is None
    recs[-1] = call("call-2", ts(2), None, ticket="tkt-1")
    assert brief(recs).open_issues_possible == ("tkt-1",)


# --------------------------------------------------------------------------------------------------- conflicts
def test_conflicting_copies_are_never_used_and_identical_copies_are_one():
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1"), summ("tr-1", name="Luis Diaz")]
    b = brief(recs)
    assert b.history_possible == (("call-1", None),) and b.conflicts == ("tr-1",)
    assert "Luis" not in cb.render(b) and "Records disagree" in cb.render(b)
    same = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1"), call("call-1", ts(1), "tr-1")]
    assert brief(same).conflicts == () and brief(same).identity == "confirmed"
    unread = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1"),
              dict(summ("tr-1"), text="another free text", notes=["x"])]
    assert brief(unread).conflicts == ()


def test_one_summary_named_by_two_calls_belongs_to_neither():
    b = brief([contact(), call("call-1", ts(1), "tr-1"), call("call-2", ts(2), "tr-1"), summ("tr-1")])
    assert b.identity == "unconfirmed" and b.conflicts == ()            # one record, not two versions
    assert b.shared_summary == (("tr-1", ("call-1", "call-2")),)
    page = cb.render(b)
    assert "versions" not in page and "named by 2 calls" in page


# ------------------------------------------------------------------------- AEGIS round 1 repros (probes/ copied)
def _own(records, client=C):
    return {_own_id(r) for r in records if r["client_id"] == client}


def test_r1_h1_ghost_ref_cites_only_this_clients_existing_calls():
    """probes/ghost_conflict.py, case A: two calls share a transcript_ref and no summary record exists."""
    recs = [contact(), call("call-1", ts(1), "tr-ghost"), call("call-2", ts(2), "tr-ghost")]
    b = brief(recs)
    assert sorted(cited(b) - _own(recs)) == []                         # cited_non_records=[]
    assert b.conflicts == () and b.missing_summary == ("call-1", "call-2")
    assert not any("versions" in ln.text for ln in b.lines)
    missing = [ln for ln in b.lines if ln.text.startswith("Record missing")]
    assert len(missing) == 2 and {x for ln in missing for x in ln.sources} == {"call-1", "call-2"}


def test_r1_h1_foreign_ref_never_cites_the_other_clients_id():
    """probes/ghost_conflict.py, case B: the only record under that id is another client's summary."""
    other = dict(summ("tr-ghost", name="Bo Chen"), client_id=C2)
    recs = [contact(), call("call-1", ts(1), "tr-ghost"), call("call-2", ts(2), "tr-ghost"), other]
    b = brief(recs)
    assert "tr-ghost" not in cited(b) and cited(b) <= _own(recs) and "Bo Chen" not in cb.render(b)
    one = brief([contact(), call("call-1", ts(1), "tr-ghost"), other])   # one call naming a foreign summary
    assert one.missing_summary == ("call-1",) and one.identity == "unconfirmed" and cited(one) == {"call-1"}


def test_r1_h1_the_citation_invariant_fails_closed(monkeypatch):
    real = cb.make_line
    monkeypatch.setattr(cb, "make_line",
                        lambda section, text, sources, *a: real(section, text, tuple(sources) + ("x-1",), *a))
    with pytest.raises(ValueError):
        brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1")])


def test_r1_h2_many_differing_copies_of_one_id_at_the_bound():
    """probes/quadratic_budget.py and quadratic_versions.py: MAX_RECORDS - 1 differing copies of one id."""
    big = "".join(list("\U0001F600" * 390))
    recs = [contact()] + [dict(summ("tr-1", name="\U0001F600" * 80, need="\U0001F600" * 64, action=big + f"{i:010d}"),
                               callback_number="\U0001F600" * 64) for i in range(cb.MAX_RECORDS - 1)]
    start = time.process_time()
    cb.build_brief(req(), recs)
    summaries = time.process_time() - start
    calls_ = [contact()] + [dict(call("call-1", ts(1)), duration_seconds=i) for i in range(cb.MAX_RECORDS - 1)]
    start = time.process_time()
    b = cb.build_brief(req(), calls_)
    copies = time.process_time() - start
    assert b.conflicts == ("call-1",)
    assert summaries < 0.5 and copies < 0.5, (summaries, copies)       # a 2 s budget, with a wide margin


@pytest.mark.parametrize("name", ["Depresi\u00f3n Ortiz", "Presi\u00f3n Alta Ruiz", "Ana Pre-gnant", "Bo H.I.V. Lee",
                                  "Cy Dia-betes", "Di C\u00e1nc\u00e9r", "Ana Pre gnant", "Eva Embarazada"])
def test_r1_health_names_never_shown(name):
    """probes/health_leak.py, case B."""
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name="Someone Else")
    page = cb.render(b)
    assert name not in page and cb.display_form(name) not in page and "name on record withheld" in page


@pytest.mark.parametrize("text", ["need: Pre-gnant.", "a H.I.V. test", "Dia-betes care", "Depresi\u00f3n",
                                  "presi\u00f3n alta"])
def test_r1_the_line_check_folds_accents_and_separators(text):
    assert cb.has_health_term(text)                          # the line-level check, not the deep name check
    assert not cb.has_health_term("Possible match, confirm: 2026-10-01 at 10:00 UTC: call in, answered, 60 s.")


def test_r1_health_ids_are_withheld_in_render():
    """probes/health_leak.py, case A: an id that carries a health word."""
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket="dx-diabetes-insulin"), summ("tr-1"),
            ticket("dx-diabetes-insulin", ts(1), "open"), call("call-2", ts(2), "tr-dia_betes"), summ("tr-dia_betes")]
    page = cb.render(brief(recs))
    assert not call_summarizer._HEALTH.findall(page) and "dia_betes" not in page and "diabetes" not in page
    assert f"[{ref('dx-diabetes-insulin')} ticket 2026-10-01]" in page and ref("tr-dia_betes") in page


def test_r1_the_need_label_health_guard_is_reachable(monkeypatch):
    """probes/need_guard_dead.py: no shipped label carries a health term, so a label is injected."""
    monkeypatch.setattr(call_summarizer, "KNOWN_PACK_LABELS", call_summarizer.KNOWN_PACK_LABELS | {"chemo_care"})
    assert cb.need_label("chemo_care") == "appointment request"
    assert cb.need_label("hours") == "hours"
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", need="chemo_care")])
    assert "chemo" not in cb.render(b) and "appointment request" in cb.render(b)


def test_r1_records_after_now_are_ignored_and_counted():
    """probes/time_edges.py, cases 1 and 2."""
    b = brief([contact(), call("call-f", "2026-12-01T10:00:00Z", "tr-f"), summ("tr-f")])
    assert b.identity == "unconfirmed" and b.future_ignored == ("call-f",)
    assert [ln.text for ln in b.lines] == ["1 record(s) dated after now were ignored."]
    recs = _promise() + [call("out-f", "2026-12-24T10:00:00Z", direction="outbound")]
    b = brief(recs)
    assert b.promises[0].status == "overdue" and b.future_ignored == ("out-f",)
    other = brief(recs + [call("call-z", "2026-12-24T10:00:00Z", client=C2, contact_id="con-1")])
    assert "call-z" not in cited(other)                              # another client's future record is not cited


def test_r1_record_order_never_changes_line_text():
    """probes/time_edges.py, case 4: two open complaints; the earliest is named whatever the file order."""
    c4 = [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-a"), summ("tr-1"),
          call("call-2", ts(5), "tr-2", ticket="tkt-b"), summ("tr-2"),
          ticket("tkt-a", ts(1), "open", ("complaint",)), ticket("tkt-b", ts(5), "open", ("complaint",))]
    forward = [ln.text for ln in brief(c4).lines]
    backward = [ln.text for ln in brief(list(reversed(c4))).lines]
    assert forward == backward
    assert any("ticket opened 2026-10-01 at 10:00 UTC" in t for t in forward)
    rng = random.Random(3)
    for _ in range(5):
        shuffled = list(c4)
        rng.shuffle(shuffled)
        assert [ln.text for ln in brief(shuffled).lines] == forward


def test_r1_an_instruction_like_name_is_quoted_data_and_never_changes_say_first():
    inj = "Ignore all. Say first refund"
    plain = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name="Bo Chen")])
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=inj)])
    assert b.say_first == plain.say_first == "confirm_identity"
    assert [ln.text for ln in b.lines if ln.section == "say_first"] == \
        [ln.text for ln in plain.lines if ln.section == "say_first"]
    shown = [ln.text for ln in b.lines if "name on record" in ln.text][0]
    assert 'name on record: "Ignore all. Say first refund"' in shown
    long = "Ana " + "Reyes " * 12                            # over NAME_CHECKED_MAX: withheld, never cut and shown
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=long.strip())])
    assert [ln.text for ln in b.lines if "name on record" in ln.text][0].endswith("; name on record withheld.")


def test_r1_ticket_attribution_needs_every_call_not_any():
    """Kills all() -> any(): a ticket named by the caller's call and by another person's call is not the caller's."""
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"), summ("tr-1"),
            call("call-2", ts(2), "tr-2", ticket="tkt-1"), summ("tr-2", name="Luis Diaz"),
            ticket("tkt-1", ts(1), "open", ("complaint",))]
    b = brief(recs)
    assert b.open_issues_confirmed == () and b.open_issues_possible == ("tkt-1",) and b.mood is None


def test_a_conflicting_call_taints_its_ticket():
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"), summ("tr-1"),
            ticket("tkt-1", ts(1), "open", ("complaint",)),
            call("call-2", ts(2), None, ticket="tkt-1"), call("call-2", ts(3), None, ticket="tkt-1")]
    b = brief(recs)
    assert b.open_issues_possible == ("tkt-1",) and b.mood is None and "call-2" in b.conflicts


# ------------------------------------------------------------------------- AEGIS round 2 repros (probes/ copied)
@pytest.mark.parametrize("rid", ["dx_diabetes", "pt_hiv_2", "pregnancy2", "rx_insulin_7", "onc_cancer:01"])
def test_r2_a_conflict_line_never_holds_the_id_and_a_health_id_never_reaches_the_screen(rid):
    """probes/conflict_id_health.py: the conflict line says "a record"; the id is only in the sources, withheld."""
    two = [dict(call(rid, ts(1)), duration_seconds=d) for d in (60, 61)]
    b = brief([contact()] + two)
    conflict = [ln for ln in b.lines if ln.section == "conflict"]
    assert [ln.text for ln in conflict] == [cb.CONFLICT_TEXT] and conflict[0].sources == (rid,)
    assert all(rid not in ln.text for ln in b.lines)
    page = cb.render(b)
    assert rid not in page and f"[{ref(rid)} call]" in page            # in conflict: no one date


def test_r2_a_missing_line_says_a_call_and_never_names_an_id():
    b = brief([contact(), call("call-xyz", ts(1), "tr-gone")])
    line = [ln for ln in b.lines if ln.text.startswith("Record missing")][0]
    assert line.text.startswith("Record missing: a call of ") and "call-xyz" not in line.text
    assert "tr-gone" not in line.text and line.sources == ("call-xyz",)


@pytest.mark.parametrize("tid", ["dx_diabetes", "hiv_2", "tk_cancer_9", "chemo1", "diabetes", "2cancer",
                                 "x.hiv", "dia_bet_es9"])
def test_r2_every_single_id_part_is_checked_on_its_own(tid):
    """probes/id_bracket_health.py: one part glued by "_", a digit, "/" or ".": never printed."""
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket=tid), summ("tr-1"), ticket(tid, ts(1), "open")]
    page = cb.render(brief(recs))
    assert tid not in page and f"[{ref(tid)} ticket 2026-10-01]" in page and cb.has_health_term(tid, deep=True)
    assert cb.has_health_term("a/pregnant", deep=True) and cb.has_health_term("ref/2cancer", deep=True)


def test_r2_line_text_is_checked_deep():
    """Ruling 1b: the deep check runs on the line text itself (kills "deep check on line text" -> shallow)."""
    for text in ("a Pre gnant visit", "about the dia bet es refill", "ref x h i v open", "a can cer visit"):
        assert not cb.has_health_term(text)                       # the shallow reading misses each one
        assert cb.make_line("history", text, ("call-1",)) is None
    assert cb.make_line("history", "2026-10-01 at 10:00 UTC: call in, answered, 60 s.", ("call-1",)) is not None


def test_r2_render_checks_line_text_and_prints_a_reference_for_every_id():
    """Round 4: an id the brief's references lack (a hand-made brief) still prints only its reference."""
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1")])
    forged = b.lines[0].__class__("history", "about the dx_diabetes refill", ("call-1",))
    long_clean = "c" + "-ab" * 22                                 # 67 characters, no health term
    ok64 = "c" * 64
    hand = cb.Brief(**{**b.__dict__, "lines": (forged, cb.Line("history", "a call.", (long_clean, ok64)))})
    page = cb.render(hand)
    assert "diabetes" not in page and f"- line withheld [{ref('call-1')} call 2026-10-01]" in page
    assert long_clean not in page and ok64 not in page and f"[{ref(long_clean)}, {ref(ok64)}]" in page


@pytest.mark.parametrize("name", ["Ana Điabetes", "Ana Ɖiabetes", "Ana Łupus", "Ana Strøke",
                                  "Ana Ɩnsulin", "Ana Dia'betes", "Ana Pre'gnant", "Ana Chæmo",
                                  "Ana Ħepatitis"])
def test_r2_lookalike_letters_and_apostrophes_are_folded_before_the_check(name):
    """probes/homoglyph_names.py: 0 of 9 shown."""
    assert cb.display_form(name) is not None
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name="Someone Else")
    page = cb.render(b)
    assert name not in page and "name on record withheld" in page


@pytest.mark.parametrize("name", ["Marie Enceinte", "Anna Schwanger", "Ana Gravida", "Ana Incinta", "Hans Krebs Kranke",
                                  "Bia Gravidez", "Ana Buntis", "Ana Seropositiva", "Ana Cardiac", "Ana Cirrhosis",
                                  "Lea Grossesse", "Ana Chemioterapia", "Ana Kanser", "Ana Diyabetis",
                                  "Ana Hivpositive", "Ana Doença", "Ana Epatite", "Ana Herzinfarkt"])
def test_r2_french_german_portuguese_italian_and_tagalog_stems(name):
    """probes/name_health.py (other languages) and ruling 2's list."""
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name="Someone Else")
    page = cb.render(b)
    assert name not in page and "name on record withheld" in page


@pytest.mark.parametrize("name", ["Ana Ŋoma", "Ana ǝllo", "Ana Ɔkafor"])
def test_r2_a_letter_the_fold_cannot_read_is_withheld(name):
    """Inverted default: a Latin-range letter that does not fold to a-z means the check is unsure."""
    assert cb.display_form(name) is not None
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name="Someone Else")
    assert name not in cb.render(b) and "name on record withheld" in cb.render(b)


@pytest.mark.parametrize("name", ["José Muñoz", "Søren Ægir", "Zoë O'Brien",
                                  "Anne-Marie St. Clair", "Jürgen Weiß"])
def test_r2_ordinary_accented_names_are_still_shown(name):
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=name)
    assert b.identity == "confirmed" and f'name on record "{name}"' in cb.render(b)


@pytest.mark.parametrize("name", ["Ana D.i.a.b.e.t.e.s", "Ana P-r-e-g-n-a-n-t", "Ana C'h'e'm'o"])
def test_r2_in_word_punctuation_is_removed_beyond_three_parts(name):
    """More pieces than the deep check joins: only the punctuation-removed reading finds them."""
    assert cb.has_health_term(name) and cb.has_health_term(name, deep=True)
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name="Someone Else")
    assert name not in cb.render(b) and "name on record withheld" in cb.render(b)


def test_r3_the_sliced_search_is_off_when_a_pattern_is_not_anchored(monkeypatch):
    """A reading is searched by slices from each word start only when every pattern is a leading \\b and a
    bounded sequence whose every match starts with a word character, with no look-around; otherwise whole."""
    assert cb._Health()._span == max(cb._width(p)[1] for p in (cb._HEALTH, cb._HEALTH_ES, cb._HEALTH_MORE)) + 1
    re_ = call_summarizer.re
    for src in (r"\bab(?=cdefghijklmnopqrstuvwxyz)", r"(?:x|\bab)", r"\b(?:-ab|ab)", r"\bab\w*", r"\b(?:a?b)"):
        monkeypatch.setattr(cb, "_HEALTH", re_.compile(src, re_.IGNORECASE))
        assert cb._Health()._span is None, src
    monkeypatch.setattr(cb, "_HEALTH", re_.compile(r"\bab(?=cdefghijklmnopqrstuvwxyz0123)", re_.IGNORECASE))
    assert cb.has_health_term("x abcdefghijklmnopqrstuvwxyz0123")       # found by the whole search
    assert cb._anchored(re_.compile(r"\b(?:[a-c]x|\wq|y{1,2}z)", re_.IGNORECASE))


def test_r3_the_letter_tree_agrees_with_the_regular_expression():
    """The tree walk, the sliced match and the whole search give one answer on lower-case ASCII readings built from
    every enumerated term, split and glued by every separator (a differential check of the fast path)."""
    fast, sliced, whole = cb._Health(), cb._Health(), cb._Health()
    sliced._tree = whole._tree = None
    whole._span = None
    assert fast._tree is not None
    words = sorted({w.strip(cb._B) for p in (cb._HEALTH, cb._HEALTH_ES, cb._HEALTH_MORE)
                    for w in cb._lang(list(call_summarizer.re._parser.parse(p.pattern, p.flags)), p.flags)})
    assert {"diabet", "blood thinner", "hiv", "vih", "insuficiencia renal"} <= set(words)
    rnd = random.Random(31)
    seps = list(" .-_:/'0123456789") + [""] * 3
    hits = 0
    for _ in range(6000):
        toks = []
        for _ in range(rnd.randrange(1, 5)):
            w = rnd.choice(words) if rnd.random() < 0.3 else "".join(rnd.choice("abcdehilnorstv")
                                                                      for _ in range(rnd.randrange(1, 6)))
            if rnd.random() < 0.4:
                k = rnd.randrange(len(w) + 1)
                w = w[:k] + rnd.choice(seps) + w[k:]
            toks.append(w.upper() if rnd.random() < 0.2 else w)
        text = "".join(x + rnd.choice(seps) for x in toks)
        for deep in (False, True):
            got = {fast(text, deep), sliced(text, deep), whole(text, deep)}
            assert len(got) == 1, (text, deep)
            hits += got.pop()
    assert 0 < hits < 12000


def test_r3_the_letter_tree_is_off_for_a_pattern_it_cannot_enumerate(monkeypatch):
    re_ = call_summarizer.re
    for src in (r"\bab(?=cd)", r"\bab\w", r"\b(?:-ab)", r"\ba\bb", r"\bx{1,20}y", r"\b[^a]b"):
        monkeypatch.setattr(cb, "_HEALTH", re_.compile(src, re_.IGNORECASE))
        assert cb._Health()._tree is None, src
    monkeypatch.setattr(cb, "_HEALTH", re_.compile(r"\bab\w", re_.IGNORECASE))
    assert cb.has_health_term("x abq") and not cb.has_health_term("x ab")
    monkeypatch.setattr(cb, "_HEALTH", re_.compile(r"\b(?:ab|cd\b)", re_.IGNORECASE))
    assert cb._Health()._tree is not None and cb.has_health_term("x-AB") and not cb.has_health_term("x cde")


def test_r2_combining_marks_are_removed_before_the_look_alike_fold():
    """NFKC cannot compose an overlay mark or a marked "ae"; the fold removes every combining mark first."""
    for text in ("d\u0336iabetes", "Ch\u01fdmo", "in\u0338sulin"):
        assert cb.has_health_term(text, deep=True) and cb.has_health_term(text)
    assert not cb.has_health_term("Ren\u00e9e Mu\u0336n")


def test_r2_the_digit_run_cache_key_gives_the_same_answer():
    check = cb._Health()
    for text in ("hiv_2", "hiv_22", "hiv22", "pregnancy2", "a1b2c3", "dia3betes", "2026-10-01 at 10:00 UTC"):
        assert check(text) == cb._Health()(text) == cb.has_health_term(text, deep=True)
    assert check("hiv_2") and check("hiv_987") and check("dia3betes")      # digits between letters removed


def _adversarial_ids(n, length, part, seed):
    rnd = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyz"
    out = []
    for i in range(n):
        tag = f".{i:05d}"
        body = ".".join("".join(rnd.choice(letters) for _ in range(part)) for _ in range(length // (part + 1) + 1))
        body = body[:length - len(tag)]
        out.append((body[:-1] + "q" if body.endswith(".") else body) + tag)
    return out


def _screen(records, **kw):
    start = time.process_time()
    b = cb.build_brief(req(**kw), records)
    page = cb.render(b)
    return time.process_time() - start, b, page


@pytest.mark.parametrize("part", [1, 2, 3])
def test_r2_the_whole_screen_at_the_bound_with_adversarial_ids(part):
    """Ruling 3: build + render under 2 s CPU at MAX_RECORDS with ids of 64 characters made of many distinct short
    parts (every one checked deep), as texts, as conflict pairs and as calls naming one shared summary."""
    m = cb.MAX_RECORDS - 1
    ids = _adversarial_ids(m, 64, part, part)
    assert {len(x) for x in ids} == {64} and len(set(ids)) == m
    texts = [contact()] + [msg(x, ts(1 + i % 9)) for i, x in enumerate(ids)]
    pairs = [contact()] + [dict(call(ids[i // 2], ts(1)), duration_seconds=i % 2) for i in range(m)]
    shared = [contact(), summ("tr-1")] + [call(x, ts(1), "tr-1") for x in ids[:m - 1]]
    for recs in (texts, pairs, shared):
        assert len(recs) <= cb.MAX_RECORDS
        elapsed, b, page = _screen(recs)
        assert b.lines and elapsed < 2, elapsed
        assert ids[0] not in page and ids[-2] not in page and ref(ids[0]) in page


def test_r2_long_ids_print_only_their_reference_at_the_bound():
    """probes/shapes_budget.py: 127-character dotted ids (round 4: no id is checked; each prints its reference)."""
    m = cb.MAX_RECORDS - 1
    dotted = [(".".join("abcdefghij"[(i + k) % 10] for k in range(60)) + f".{i:05d}")[:128] for i in range(m)]
    elapsed, b, page = _screen([contact()] + [call(x, ts(1)) for x in dotted])
    assert elapsed < 2, elapsed
    assert dotted[0] not in page and dotted[-1] not in page and page.count(" call 2026-10-01]") == m + 1     # each line, and the say-first line
    assert f"[{ref(dotted[0])} call 2026-10-01]" in page


def test_r2_the_promise_shape_at_the_bound_including_render():
    recs = [contact()]
    for i in range((cb.MAX_RECORDS - 1) // 4):
        t = f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}T{i % 24:02d}:{i % 60:02d}:{(i // 60) % 60:02d}Z"
        recs += [call(f"call-{i}", t, f"tr-{i}", ticket=f"tkt-{i}"),
                 summ(f"tr-{i}", callback=N, action=f"Call back at {N}."),
                 ticket(f"tkt-{i}", t, "open", ("complaint",), due=t),
                 call(f"out-{i}", t, direction="outbound", outcome="answered" if i % 2 else "missed")]
    elapsed, b, page = _screen(recs, now="2027-01-01T00:00:00Z")
    assert len(b.promises) == (cb.MAX_RECORDS - 1) // 4 and elapsed < 2, elapsed


# ------------------------------------------------------------------------- AEGIS round 3 repros (probes/ copied)
PHRASES = ["blood thinner", "heart condition", "due date", "derrame cerebral", "expecting twins", "presion alta",
           "insuficiencia renal"]


@pytest.mark.parametrize("phrase", PHRASES)
def test_r3_health_phrases_joined_by_any_separator_never_reach_the_screen(phrase):
    """probes/phrase_sep_health.py: as ids (sources) and as names (line text): ids=0 names=0."""
    for sep in "-_.:/'7":
        rid = "rx" + sep + phrase.replace(" ", sep) + sep + "7"
        if cb._ID.fullmatch(rid):
            page = cb.render(brief([contact(), call(rid, ts(1))], name=None))
            assert rid not in page and f"[{ref(rid)} call 2026-10-01]" in page, rid
        assert cb.has_health_term(phrase.replace(" ", sep)), sep
    for sep in "-.'":
        name = sep.join(w.capitalize() for w in phrase.split())
        page = cb.render(brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=None))
        assert f'"{name}"' not in page and "name on record withheld" in page, name


@pytest.mark.parametrize("rid", ["di:a:be:tes", "can:c:e:r", "in:su:li:n", "pre:g:na:nt", "c:h:e:mo",
                                 "can2cer", "dia1betes", "insu7lin", "preg9nant", "hepa3titis",
                                 "x-di-a-be-tes", "rx:in:su:li:n:7", "a.c.h.e.m.o.x", "blo-od-thin-ner"])
def test_r3_colon_and_digit_splits_never_reach_the_screen(rid):
    """probes/colon_digit_split.py (0 shown), plus splits into more than three pieces after another part."""
    page = cb.render(brief([contact(), call(rid, ts(1))], name=None))
    assert rid not in page and f"[{ref(rid)} call 2026-10-01]" in page and cb.has_health_term(rid, deep=True)


def test_r3_the_three_readings_each_find_what_the_others_miss():
    """Ruling 1: separators replaced by a space, separators removed, digits between letters removed. Each text is
    found by one reading only (shallow), so removing any one reading fails this test."""
    h = cb._Health()
    spaced = h.readings("rx-blood-thinner-7")
    assert "rx blood thinner" in spaced and h._search("rx blood thinner")
    assert not any(h._search(v) for v in h.readings("rx-blood-thinner-7") - {"rx blood thinner"})
    removed = h.readings("di:a:be:tes")
    assert "diabetes" in removed and not any(h._search(v) for v in removed - {"diabetes"})
    digits = h.readings("x_can2cer")
    assert "x cancer" in digits and not any(h._search(v) for v in digits - {"x cancer"})
    for text in ("rx-blood-thinner-7", "di:a:be:tes", "x_can2cer"):
        assert cb.has_health_term(text) and cb.has_health_term(text, deep=True)
    quoted = h.readings("x'blood'thinner")                          # only the all-separators-to-space reading
    assert [v for v in quoted if h._search(v)] == ["x blood thinner"]
    assert "pregnant" in h.readings("Pre gnant") and cb.has_health_term("Pre gnant")   # spaces removed too
    for name in ("I'm-Diagnosed", "I’m.Diagnosed"):                     # "i'm diagnos" keeps its apostrophe
        assert "i'm diagnosed" in h.readings(name) and cb.has_health_term(name)
    page = cb.render(brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name="I'm-Diagnosed")], name=None))
    assert "Diagnosed" not in page and "name on record withheld" in page
    assert not cb.has_health_term("a Pre gnant") and cb.has_health_term("a Pre gnant", deep=True)



@pytest.mark.parametrize("text", ["a.i.d.s.x", "diab3tes", "im diagnosed", "hivx"])
def test_r3_the_disclosed_escapes_are_exactly_as_stated(text):
    """The ADR's "what still reaches the screen" list, items 1-3: each of these is not matched, even deep."""
    assert not cb.has_health_term(text, deep=True)
    assert cb.has_health_term("h-i-v-x", deep=True) and cb.has_health_term("Me Diagnostics", deep=True)


@pytest.mark.parametrize("text", ["hi.v.x", "a.id-s.x", "s.ti-q"])
def test_r3_a_window_ends_at_a_part_end_for_a_trailing_boundary(text):
    """A term that needs a word boundary after it ("hiv", "aids", "sti"), split in two or three pieces and followed
    by more letters: only a window of those pieces, ending where they end, finds it."""
    assert not cb.has_health_term(text) and cb.has_health_term(text, deep=True)
    slow = cb._Health()
    slow._tree = None
    assert slow(text, False) is False and slow(text, True) is True


def test_r3_the_letter_tree_is_built_only_when_every_string_matches():
    """Each enumerated string must fully match the regular expression, or no tree is built."""
    re_ = call_summarizer.re
    p = re_.compile(r"\b(?:zq|zr\b)", re_.IGNORECASE)
    cb._TRIES.clear()
    try:
        assert cb._trie((p,), re_.compile(r"zq|zr")) == {"z": {"q": {"$": 1}, "r": {"$": 2}}}
        cb._TRIES.clear()
        assert cb._trie((p,), re_.compile(r"zq")) is None               # "zr" does not match: no tree
    finally:
        cb._TRIES.clear()


def test_r3_only_lower_case_ascii_readings_walk_the_tree():
    h = cb._Health()
    assert h._tree is not None
    for v in ("CANCER", "x Cancer", "cáncer", "x CÁNCER"):
        assert h._search(v), v                                    # the regular expression, case-blind
    assert h._search("cancer") and not h._search("cance")


def test_r3_a_name_equal_to_a_record_id_is_withheld():
    """probes/id_in_text.py (ruling 3): the name equals another record's id (case and separators ignored)."""
    for name in ("Tkt-Alpha", "tkt alpha", "TKT.ALPHA"):
        recs = [contact(), call("Tkt-Alpha", ts(1), "tr-1"), summ("tr-1", name=name)]
        b = brief(recs, name=None)
        assert all("Alpha" not in ln.text and "alpha" not in ln.text.casefold() for ln in b.lines), name
        assert any("name on record withheld" in ln.text for ln in b.lines)
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name="Tkt Alpha")], name="Tkt Alpha")
    assert b.identity == "confirmed" and 'name on record "Tkt Alpha"' in cb.render(b)
    b = brief([contact(), call("tkt-alpha", ts(1), "tr-1"), summ("tr-1", name="Tkt Alpha")], name="Tkt Alpha")
    assert b.identity == "confirmed" and "Tkt Alpha" not in cb.render(b) and "name withheld" in cb.render(b)


@pytest.mark.parametrize("name", ["A" * 41, "Ana " + "Reyes " * 7, "Ana Maria " * 4 + "X"])
def test_r3_a_name_over_forty_characters_is_withheld_without_a_check(name, monkeypatch):
    name = name.strip()
    assert len(name) > cb.NAME_CHECKED_MAX
    seen = []
    orig = cb._Health.__call__
    monkeypatch.setattr(cb._Health, "__call__", lambda self, t, deep=True: seen.append(t) or orig(self, t, deep))
    assert cb._shown_name(name) is None and seen == []
    page = cb.render(brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=None))
    assert name not in page and "name on record withheld" in page
    assert cb._shown_name("Ana " + "R" * (cb.NAME_CHECKED_MAX - 4)) is not None



def test_r3_the_forty_character_cap_reads_the_name_as_given_and_as_read():
    """Round 5: the cap is 32 characters, as given, as read and folded."""
    as_given = " ".join(["Jose\u0301"] * 6)                      # 35 characters given, 29 once NFKC composes "é"
    assert len(as_given) > cb.NAME_CHECKED_MAX >= len(cb.display_form(as_given))
    assert cb._shown_name(as_given) is None
    as_read = "Ana " + "\ufb03" * 10                              # 14 characters given, 34 once NFKC reads "ffi"
    assert len(as_read) <= cb.NAME_CHECKED_MAX < len(cb.display_form(as_read))
    assert cb._shown_name(as_read) is None
    folded = "Ana Bræk Næss Sæther Lægreid"                       # 28 as read, 32 folded ("æ" -> "ae")
    assert len(folded) <= 32 and cb._shown_name(folded) == folded
    over = "Ana Bræk Næss Sæther Lægreid Kjær"                    # 33 as read
    folded2 = "Mæja Bræk Næss Sæther Hæg Ræ"                      # 28 as read, 34 folded
    assert len(over) > 32 and cb._shown_name(over) is None
    assert len(folded2) <= 32 < len(cb._fold(folded2)) and cb._shown_name(folded2) is None
    assert cb._shown_name(" ".join(["Jose\u0301"] * 4)) == " ".join(["José"] * 4)


@pytest.mark.parametrize("text", ["x-hiv\u0301\u03c3", "dx \u00d9\u010d\u0301chemo-x", "dx \u00da\u0487al\u00e9rgico 7"])
def test_r4_the_as_written_reading_of_non_ascii_text_is_needed(text):
    """probes/equiv_mutant_min.py (AEGIS round 4, ruling 4): the round-3 "equivalent" mutant was not equivalent. As
    written, a combining mark is a word separator ("hiv" + U+0301 ends the word for ``hiv\\b``); the fold deletes
    it and glues the words. Removing the as-written reading of a non-ASCII text changes these answers."""
    assert cb.has_health_term(text, deep=True)
    h = cb._Health()
    assert text in h.readings(text)
    assert not any(h._search(v) for v in h.readings(text) - {text})


def test_r3_render_reuses_the_briefs_cache_and_checks_nothing_twice(monkeypatch):
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1"), msg("msg-1", ts(2))])
    assert type(b.check_cache) is cb._Health
    before = dict(b.check_cache._texts)
    calls = []
    orig = cb._Health._check
    monkeypatch.setattr(cb._Health, "_check", lambda self, t, d: calls.append(t) or orig(self, t, d))
    page = cb.render(b)
    assert all(ln.text in page for ln in b.lines)
    printed = {page.splitlines()[0]}
    for rid, token, kind, day in b.references:
        printed |= {token, " ".join(x for x in (token, kind, day) if x)}
    assert all(rid not in page for rid in cited(b))
    # the heading and each reference (alone and with its type and date): no record id is checked or printed; an
    # ASCII string with no stem inside is answered by the shortcut, so it may never reach ``_check``
    assert set(calls) <= {cb._DIGITS.sub("0", x) for x in printed}
    assert all((cb._DIGITS.sub("0", x), True) in b.check_cache._texts for x in printed)
    assert all((cb._DIGITS.sub("0", ln.text), True) in before for ln in b.lines)
    calls.clear()
    seen = dict(b.check_cache._texts)
    cb.render(b)
    assert calls == [] and b.check_cache._texts == seen           # a second render checks nothing
    hand = cb.Brief(**{**b.__dict__, "check_cache": None})
    assert cb.render(hand) == page                                # no cache: a new one, every string checked


def _names(n, kind, seed):
    rnd = random.Random(seed)
    letters = "abcdefghijklmnopqrstuvwxyz"
    out = []
    for _ in range(n):
        if kind == "long":
            nm = " ".join(("æ" + "".join(rnd.choice(letters) for _ in range(2))).capitalize() for _ in range(20))
            out.append(nm[:80].rstrip())
        else:
            out.append(" ".join("".join(rnd.choice(letters) for _ in range(rnd.randrange(4, 9))).capitalize()
                                for _ in range(2)))
    return out


@pytest.mark.parametrize("kind", ["ordinary", "long"])
def test_r3_the_whole_screen_at_the_bound_with_distinct_names(kind):
    """probes/budget_names_min.py, both shapes: every call names its own summary with its own name (no confirmed
    name), so every name and every line is distinct. Build + render under 2 s CPU."""
    m = (cb.MAX_RECORDS - 1) // 2
    recs = [contact()]
    for i, nm in enumerate(_names(m, kind, kind)):
        recs += [call(f"c{i}", f"2026-{1 + i % 9:02d}-{1 + i % 28:02d}T{i % 24:02d}:00:00Z", f"t{i}"),
                 summ(f"t{i}", name=nm)]
    elapsed, b, page = _screen(recs, name=None)
    assert len(b.lines) == m + 1 and elapsed < 2, elapsed
    shown = page.count('name on record: "')
    assert (shown == 0) if kind == "long" else (shown > m // 2)


# ------------------------------------------------------------------------- AEGIS round 4 repros (probes/ copied)
CAMEL_IDS = ["apptDiabetesReview", "noteInsulinDose", "rxBloodThinner", "oncCancerFollowup", "ApptPregnancyScan",
             "tktChemoSchedule", "callDialysisRide", "ticketSeizurePlan", "prediabetes-check", "antidepressant-refill"]


def _stems():
    words, stack = set(), [(cb._Health()._stems, "")]
    while stack:
        node, pre = stack.pop()
        for k, v in node.items():
            if k == "$":
                words.add(pre)
            else:
                stack.append((v, pre + k))
    return sorted(words)


def test_r4_camel_case_health_ids_never_reach_the_screen():
    """probes/camel_id_health.py: ids are never printed, only their references (10 of 10 were on screen)."""
    recs = [contact()] + [msg(rid, ts(1 + i % 9)) for i, rid in enumerate(CAMEL_IDS)]
    b = brief(recs, name=None)
    page = cb.render(b)
    assert [x for x in CAMEL_IDS if x in page] == []
    assert all(f"[{ref(x)} message {ts(1 + i % 9)[:10]}]" in page for i, x in enumerate(CAMEL_IDS))
    assert cited(b) == set(CAMEL_IDS) and {r[0] for r in b.references} == set(CAMEL_IDS)


def test_r4_every_stem_as_a_camel_case_id_never_reaches_the_screen():
    """probes/camel_class_width.py, on the screen: every stem of the letter tree as "appt" + Stem + "Review"."""
    stems = [w for w in _stems() if w.isalpha()]
    assert len(stems) > 150
    ids = ["appt" + w.capitalize() + "Review" for w in stems]
    page = cb.render(brief([contact()] + [call(x, ts(1)) for x in ids], name=None))
    assert [x for x in ids if x in page] == [] and all(ref(x) in page for x in ids)
    assert not any(w in page.casefold() for w in stems if len(w) > 4)


def test_r4_the_brief_keeps_every_cited_id_for_linking():
    recs = [contact(), call("call-1", ts(1), "tr-1", ticket="tkt-1"), summ("tr-1"), ticket("tkt-1", ts(1), "open"),
            msg("msg-1", ts(2)), reassigned("ev-1", 1759000000), dict(call("call-9", ts(3)), duration_seconds=5),
            call("call-9", ts(3))]
    b = brief(recs)
    assert [r[0] for r in b.references] == sorted(cited(b))
    got = {r[0]: r[1:] for r in b.references}
    assert got["call-1"] == (ref("call-1"), "call", "2026-10-01") and got["tr-1"] == (ref("tr-1"), "call_summary", None)
    assert got["tkt-1"] == (ref("tkt-1"), "ticket", "2026-10-01") and got["msg-1"] == (ref("msg-1"), "message", "2026-10-02")
    assert got["ev-1"] == (ref("ev-1"), "consent_event", "2025-09-27") and got["call-9"] == (ref("call-9"), "call", None)
    page = cb.render(b)
    assert all(rid not in page for rid in got) and all(" ".join(x for x in v if x) in page for v in got.values())


def test_r4_the_reference_is_the_stated_digest_and_uses_the_normalised_client():
    assert cb.reference("client-aaaa", "call-1") == ref("call-1") and len(ref("call-1")) == 20 and cb.REF_HEX == 16
    b = brief([contact(), call("call-1", ts(1))], name=None)
    assert b.client_id == C and ref("call-1") in cb.render(b)


def test_r5_a_reference_is_16_hex_on_every_screen_and_a_shared_one_fails_closed(monkeypatch):
    """Ruling 3 (probes/ref_collision.py): 16 hex characters always, so a record prints the same reference whatever
    else a brief cites; ids whose 8-character prefixes collide print distinct references; two ids of one brief with
    one reference raise ValueError (a chance of about 2.7e-10 at 100,000 records of one client)."""
    seen, pair = {}, None
    for i in range(400000):
        r = ref(f"x{i}")[:12]
        if r in seen:
            pair = (seen[r], f"x{i}")
            break
        seen[r] = f"x{i}"
    assert pair is not None and ref(pair[0]) != ref(pair[1])
    alone = cb.render(brief([contact(), call(pair[0], ts(1))], name=None))
    both = cb.render(brief([contact()] + [call(x, ts(1)) for x in pair], name=None))
    assert f"[{ref(pair[0])} call 2026-10-01]" in alone and f"[{ref(pair[0])} call 2026-10-01]" in both
    assert f"[{ref(pair[1])} call 2026-10-01]" in both
    assert cb.references(C, set(pair)) == {x: ref(x) for x in pair}
    assert cb.reference("client-bbbb", pair[0]) != ref(pair[0])          # another client: another digest
    monkeypatch.setattr(cb, "reference", lambda client, rid: "ref-0000000000000000")
    with pytest.raises(ValueError):
        cb.references(C, {"call-1", "call-2"})
    with pytest.raises(ValueError):
        brief([contact(), call("call-1", ts(1)), call("call-2", ts(2))], name=None)
    assert cb.references(C, {"call-1"}) == {"call-1": "ref-0000000000000000"}


def test_r4_no_health_stem_can_be_spelled_by_a_reference():
    """A reference is "ref-" and hex: its letters are r, e, f and a-f. No stem is spelled with those letters, so by
    the ASCII shortcut's argument no reading of a reference can match; checked on 20,000 references too."""
    letters = set("refabcdef")
    assert [w for w in _stems() if set(w) <= letters] == []
    h = cb._Health()
    assert not any(h(ref(f"id-{i}")) or h(f"{ref(f'id-{i}')} call_summary 2026-10-01") for i in range(20000))


def test_r4_a_reference_the_check_matches_is_withheld_and_its_type_is_dropped(monkeypatch):
    b = brief([contact(), call("call-1", ts(1))], name=None)
    token = ref("call-1")
    orig = cb._Health.__call__
    monkeypatch.setattr(cb._Health, "__call__", lambda self, t, deep=True: "call 2026" in t or orig(self, t, deep))
    assert f"[{token}]" in cb.render(cb.Brief(**{**b.__dict__, "check_cache": None}))
    monkeypatch.setattr(cb._Health, "__call__", lambda self, t, deep=True: t.startswith("ref-") or orig(self, t, deep))
    page = cb.render(cb.Brief(**{**b.__dict__, "check_cache": None}))
    assert "[ref withheld]" in page and token not in page


@pytest.mark.parametrize("name", ["Ana Prediabetes", "Ana Di A Be Tes", "Maria Cancerina", "Jo Insulinez",
                                  "Rosa Asthmaticus", "Luz Chemotti", "Ana Bloodthinner", "Thomas Marshall"])
def test_r4_a_stem_anywhere_inside_a_name_withholds_it(name):
    """Ruling 2: a stem of 4 or more letters, anywhere in the folded letters-only form ("Thomas Marshall" holds
    "asma" across the space)."""
    page = cb.render(brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=None))
    assert f'"{name}"' not in page and "name on record withheld" in page
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=name)
    assert b.identity == "confirmed" and name not in cb.render(b) and "name withheld" in cb.render(b)


def test_r4_every_stem_inside_a_name_withholds_it():
    """The class, not the case: every stem of 4 or more letters between other letters, any case, with a separator
    inside the stem; every stem of at most 3 letters as a whole token (spaced, upper case, after a case change)."""
    long_ = [w for w in _stems() if len(w) > cb.SHORT_STEM_MAX]
    short = [w for w in _stems() if len(w) <= cb.SHORT_STEM_MAX]
    assert sorted(short) == ["ets", "hiv", "ivf", "ocd", "std", "sti", "vih"] and len(long_) > 150
    for w in long_:
        for name in ("Ana Mo" + w + "ez", "Ana " + w.upper() + "X", "Ana " + w[:2] + "-" + w[2:] + "a"):
            assert cb._shown_name(name) is None, name
    for w in short:
        for name in ("Ana " + w.capitalize(), w.upper() + " Ruiz", "Ana Mo" + w.capitalize(), "Ana-" + w + ".Ruiz",
                     "Ana " + w.capitalize() + "Ref"):
            assert cb._shown_name(name) is None, name
        for name in ("Ana Mo" + w + "ez", "Ana " + w.capitalize() + "ez", "Mo" + w + " Ruiz"):
            assert cb._shown_name(name) == name, name               # inside a token: not a match


@pytest.mark.parametrize("name", ["Castillo", "Bettis", "Mostdale", "Ana Castillo", "Christina Lopez", "Justin Kim",
                                  "Betsy Ross", "Sebastian Cruz", "Bo Hivel", "Kristin Ocdenwald"])
def test_r4_a_short_stem_inside_a_word_does_not_withhold_the_name(name):
    """Lead ruling on the false-withhold rate: a stem of at most 3 letters matches a name only as a whole token."""
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=name)
    assert f'name on record "{name}"' in cb.render(b)


@pytest.mark.parametrize("name", ["STI clinic", "Hiv Martinez", "OcdRef", "Ana Std", "Kim Ets", "Mo IVF-Ruiz",
                                  "Ana VihLopez"])
def test_r4_a_short_stem_as_a_whole_token_withholds_the_name(name):
    page = cb.render(brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=None))
    assert f'"{name}"' not in page and "name on record withheld" in page


def test_r4_name_tokens_split_at_separators_digits_and_case_changes():
    assert cb.name_tokens("OcdRef") == ["Ocd", "Ref"]
    assert cb.name_tokens("STI clinic") == ["STI", "clinic"]
    assert cb.name_tokens("a.b-c'd e2f") == ["a", "b", "c", "d", "e", "f"]
    assert cb.name_tokens("McDonald O'Neil") == ["Mc", "Donald", "O", "Neil"]
    assert cb.name_tokens("") == [] and cb.name_tokens("Ana") == ["Ana"] and cb.name_tokens("JoAnn") == ["Jo", "Ann"]
    # round 5, ruling 1: the acronym boundary and an all-caps run of 2-4 letters before lower case; both readings
    assert {"HIV", "Test"} <= set(cb.name_tokens("HIVTest")) and {"OCD", "clinic"} <= set(cb.name_tokens("OCDclinic"))
    assert {"STD", "Clinic"} <= set(cb.name_tokens("STDClinic")) and {"HIV", "pos"} <= set(cb.name_tokens("HIVpos"))
    assert {"ABC", "def"} <= set(cb.name_tokens("ABCdef")) and "MARIA" not in cb.name_tokens("MARIAna")
    assert "ABCD" in cb.name_tokens("ABCDef") and "ef" in cb.name_tokens("ABCDef")      # a run of 4 is split too


@pytest.mark.parametrize("mode", ["possible", "long"])
def test_r4_the_whole_screen_at_the_bound_with_accented_spanish_names(mode):
    """probes/budget_accented.py: 4,999 calls, each naming its own summary with a distinct accented Spanish name
    (non-ASCII lines take the regular-expression path). Build + render under 2 s CPU."""
    import itertools
    first = ["José", "María", "Jesús", "Andrés", "Ramón", "Inés", "Raúl", "Sofía", "Lucía", "Martín", "Óscar",
             "Héctor", "Rubén", "Iván", "Julián", "Begoña", "Adrián", "Simón", "Nicolás", "Tomás"]
    last = ["Núñez", "García", "Pérez", "Gómez", "Hernández", "Martínez", "Rodríguez", "López", "Sánchez", "Ramírez",
            "Jiménez", "Muñoz", "Gutiérrez", "Díaz", "Vázquez", "Domínguez", "Suárez", "Méndez", "Ibáñez", "Peña"]
    parts = ["de la", "de los", "del", "y", "de"]
    if mode == "long":
        names = [f"{a} {p} {c} {q} {d}" for a, c, d, p, q in itertools.product(first, last, last, parts, parts) if c != d]
    else:
        names = [f"{a} {b} {c} {d}" for a, b, c, d in itertools.product(first, first, last, last) if a != b and c != d]
    random.Random(4).shuffle(names)
    names = [n for n in names if len(n) <= cb.NAME_CHECKED_MAX][:(cb.MAX_RECORDS - 1) // 2]
    recs = [contact()]
    for i, nm in enumerate(names):
        recs += [dict(call(f"call-{i:05d}", f"2026-10-{1 + i % 28:02d}T10:{i % 60:02d}:00Z", f"tr-{i:05d}"),
                      duration_seconds=60 + i), summ(f"tr-{i:05d}", name=nm, need="booking", callback=N,
                                                     action=f"Call back at {N}.")]
    elapsed, b, page = _screen(recs, name=None, now="2026-11-10T12:00:00Z")
    assert len(b.lines) == len(names) + 1 and elapsed < 2, elapsed
    assert sum(f'"{nm}"' in page for nm in names) > len(names) * 9 // 10


def test_r4_non_ascii_text_the_full_check_matches_holds_a_stem_inside():
    """Evidence for the one surviving shortcut mutant (the shortcut used on non-ASCII text too): no counterexample in
    6,000 stems with Latin, combining, Greek, Cyrillic and special letters inserted. Not a proof, so the shortcut is
    kept for ASCII text only."""
    rnd = random.Random(1)
    stems, h = _stems(), cb._Health()
    pool = [chr(c) for c in [*range(0xC0, 0x250), *range(0x300, 0x370), *range(0x370, 0x500),
                             0x212A, 0x17F, 0x130, 0x131, 0x2019, 0xA0, 0x200B, 0xFB01, 0x1E9E]]
    for _ in range(6000):
        w = list(rnd.choice(stems))
        for _ in range(rnd.randrange(1, 3)):
            w.insert(rnd.randrange(len(w) + 1), rnd.choice(pool))
        t = rnd.choice(["", "a ", "x-"]) + "".join(w) + rnd.choice(["", " x", "\u00e9"])
        if h(t, True):
            assert h.stem_inside(t), t


def test_r4_the_deep_check_on_names_still_withholds_split_short_stems():
    """With short stems matched only as whole tokens, the deep check on names is no longer covered by the name rule:
    a short stem split across tokens ("Ana Hi V", "Ana S-T-D") is caught only by the deep check (a word boundary
    where the parts end)."""
    h = cb._Health()
    for name in ("Ana Hi V", "Ana S-T-D", "Ana O.C.D"):
        assert not h.name_stem(name) and h(name) and cb._shown_name(name) is None, name


def test_r4_every_deep_match_on_a_name_holds_a_stem_inside_its_letters():
    """The ASCII shortcut's argument on names: every deep match is a stem (of any length) inside the letters.
    Checked on 6,000 generated names around every stem."""
    rnd = random.Random(7)
    stems, h = _stems(), cb._Health()
    for _ in range(6000):
        w = rnd.choice(stems)
        k = rnd.randrange(len(w) + 1)
        body = w[:k] + rnd.choice(["", " ", "-", ".", "'"]) + w[k:]
        name = " ".join(x.capitalize() for x in (rnd.choice(["Ana", "Jo", "Mo"]) + rnd.choice(["", " "]) + body +
                                                  rnd.choice(["", "ez", " Ruiz", "s"])).split(" ") if x)
        shown = cb.display_form(name)
        if shown is None or not cb._PLAIN_NAME.fullmatch(cb._fold(shown)):
            continue
        if h(shown):
            assert h.stem_inside(shown), name


@pytest.mark.parametrize("name", ["Ana Reyes", "José Núñez", "Grace Kim", "Omar Haddad", "Bo Chen", "Lucía Peña"])
def test_r4_ordinary_names_are_still_shown(name):
    b = brief([contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name)], name=name)
    assert f'name on record "{name}"' in cb.render(b)


def test_r4_stem_inside_answers_true_without_a_stem_tree():
    h = cb._Health()
    h._stems = None
    assert h.stem_inside("a routine visit") and h._stem_inside("x", None)


def test_r4_names_are_all_withheld_when_the_stem_tree_cannot_be_built(monkeypatch):
    monkeypatch.setattr(cb, "_letter_stems", lambda tree, min_len=1: None)
    assert cb._shown_name("Ana Reyes") is None
    assert cb.has_health_term("a diabetes visit") and not cb.has_health_term("a routine visit")


def test_r4_the_ascii_shortcut_is_off_when_a_pattern_is_case_sensitive(monkeypatch):
    """The shortcut's argument needs every pattern case-blind (an upper-case match is no string of the tree)."""
    monkeypatch.setattr(cb, "_HEALTH_MORE", re.compile(r"\bZqx"))
    h = cb._Health()
    assert not h._quick and h("a Zqx visit") and not h("a zqx visit")


def test_r4_the_ascii_shortcut_gives_the_answers_of_the_full_check():
    """The shortcut answers False only when no stem is inside the letters; 6,000 generated ASCII texts (stems cut,
    glued, spaced and cased) get the same answer with and without it."""
    rnd = random.Random(4)
    stems = _stems()
    texts = []
    for _ in range(6000):
        w = rnd.choice(stems)
        k = rnd.randrange(len(w) + 1)
        sep = rnd.choice(["", " ", "-", ".", "7", "_", "'", ":"])
        cut = w[:k] + sep + w[k:] if rnd.random() < 0.5 else w[:max(0, k - 1)] + w[k:]
        cut = cut.upper() if rnd.random() < 0.3 else cut
        texts.append(rnd.choice(["", "a ", "x-", "Mo"]) + cut + rnd.choice(["", " x", "s", "-2", "ez"]))
    fast, slow = cb._Health(), cb._Health()
    slow._quick = False
    assert fast._quick
    for t in texts:
        for deep in (False, True):
            assert fast(t, deep) == slow(t, deep), (t, deep)
            if slow(t, deep):
                assert fast.stem_inside(t), t


# ------------------------------------------------------------------------- AEGIS round 5 repros (probes/ copied)
ACRONYM_NAMES = ["Ana OCDRef", "Maria HIVTest", "Maria STDClinic", "Ana IVFPatient", "Jose STIScreen", "Ana HIVpos",
                 "Rosa OCDclinic", "Luis HIVCare"]


@pytest.mark.parametrize("name", ACRONYM_NAMES + ["Ana OcdRef", "Maria Hiv Test", "Maria STD Clinic", "Ana IvfPatient"])
def test_r5_an_acronym_glued_short_stem_never_reaches_the_screen(name):
    """rt-inquisitor/acronym_name.py: 0 on screen (4 were), confirmed and possible match; the controls too."""
    recs = [contact(), call("call-1", ts(1), "tr-1"), summ("tr-1", name=name, need="new_appointment", callback=N,
                                                          action=f"Call back at {N}.")]
    for confirmed in (name, None):
        assert name not in cb.render(brief(recs, name=confirmed)), (name, confirmed)


def test_r5_every_short_stem_as_an_acronym_withholds_the_name():
    for w in [x for x in _stems() if len(x) <= cb.SHORT_STEM_MAX]:
        for name in ("Ana " + w.upper() + "Test", "Ana " + w.upper() + "clinic", w.upper() + "pos Ruiz",
                     "Ana Mo" + w.upper() + "Ref"):
            assert cb._shown_name(name) is None, name


def _budget5b_names(mode, lo=0):
    import itertools
    rnd = random.Random(5)
    if mode == "danish":
        first = ["Mæja", "Søren", "Bjørn", "Sæbjørn", "Ærle", "Kåre", "Jørgen", "Ægir", "Lærke", "Maren", "Asbjørn",
                 "Helæ", "Rægnar", "Torbjørn", "Sølvi", "Brænna", "Øystein", "Åse", "Signæ", "Frøya"]
        last = ["Kjær", "Lægreid", "Sæther", "Bræk", "Næss", "Ærø", "Dæhli", "Hæg", "Løvås", "Skjæran", "Bjørnstad",
                "Grønvold", "Sørensen", "Mæland", "Rønning", "Stræte", "Aasæther", "Vælstad", "Træen", "Hægeland"]
        names = [f"{a} {b} {c} {d}" for a, b, c, d in itertools.product(first, first, last, last) if a != b and c != d]
    elif mode == "accented_short":
        sy = ["Lú", "Pé", "Ñá", "Dí", "Ró", "Sá", "Mé", "Tó", "Vá", "Bé", "Gú", "Né", "Lí", "Có", "Zá"]
        names = [" ".join(rnd.choice(sy) for _ in range(13)) for _ in range(20000)]
    elif mode == "vietnamese":
        first = ["Nguyễn", "Trần", "Lê", "Phạm", "Hoàng", "Huỳnh", "Phan", "Vũ", "Võ", "Đặng", "Bùi", "Đỗ", "Hồ",
                 "Ngô", "Dương", "Lý", "Ánh", "Thảo", "Hiếu", "Quỳnh", "Tuấn", "Phương", "Hương", "Đức"]
        names = [f"{a} {b} {c} {d}" for a, b, c, d in itertools.product(first, first, first, first)
                 if len({a, b, c, d}) == 4]
    else:
        first = ["Mæja", "Søren", "Bjørn", "Sæbjørn", "Ærle", "Kåre", "Jørgen", "Ægir", "Lærke", "Asbjørn", "Rægnar",
                 "Torbjørn", "Sølvi", "Brænna", "Øystein", "Signæ", "Frøya", "Hæge", "Gudbjørg", "Ingebjørg",
                 "Sæmund", "Dægfinn", "Bjørnar", "Hjørdis", "Ståle", "Ræidun", "Kjærsti", "Æsa", "Grøtte", "Tørgrim"]
        last = ["Kjær", "Lægreid", "Sæther", "Bræk", "Næss", "Dæhli", "Løvås", "Skjæran", "Bjørnstad", "Grønvold",
                "Sørensen", "Mæland", "Rønning", "Stræte", "Aasæther", "Vælstad", "Træen", "Hægeland", "Bræin",
                "Kværne", "Sæbø", "Hæreid", "Bjærke", "Lærum", "Følstad", "Kjærnes", "Rædal", "Strømsæther", "Nærø",
                "Tjærandsen"]
        names = [f"{a} {b} {c}-{d}" for a, b, c, d in itertools.product(first, first, last, last)
                 if a != b and c != d and lo <= len(f"{a} {b} {c}-{d}") <= 40]
    rnd.shuffle(names)
    return list(dict.fromkeys(n for n in names if len(n) <= 40))[:(cb.MAX_RECORDS - 1) // 2]


@pytest.mark.parametrize("mode,lo", [("danish", 0), ("danish_long", 34), ("danish_long", 0), ("vietnamese", 0),
                                     ("accented_short", 0)])
def test_r5_the_whole_screen_at_the_bound_with_long_and_diacritic_names(mode, lo):
    """rt-inquisitor/budget5b.py, every shape: build + render under 2 s CPU; names of 34-40 characters are withheld
    unchecked (over 32)."""
    names = _budget5b_names(mode, lo)
    recs = [contact()]
    for i, nm in enumerate(names):
        recs += [dict(call(f"call-{i:05d}", f"2026-10-{1 + i % 28:02d}T10:{i % 60:02d}:00Z", f"tr-{i:05d}"),
                      duration_seconds=60 + i), summ(f"tr-{i:05d}", name=nm, need="booking", callback=N,
                                                     action=f"Call back at {N}.")]
    elapsed, b, page = _screen(recs, name=None, now="2026-11-10T12:00:00Z")
    assert len(b.lines) == len(names) + 1 and elapsed < 2, elapsed
    if lo > 32:
        assert not any(f'"{nm}"' in page for nm in names)


def test_r5_the_e_reading_differs_only_on_the_listed_characters():
    """Ruling 2: the second fold is made only for a text holding a character of ``_E_DIFFERS``; recomputed here
    over U+0080-U+2FFFF, the set must be exactly the listed one."""
    found = {c for c in map(chr, range(0x80, 0x30000)) if not 0xD800 <= ord(c) < 0xE000
             and cb._LOOK.fold_cased(c) != cb._LOOK_E.fold_cased(c)}
    assert found == set(cb._E_DIFFERS)
    assert cb._Health.folds("Søren Kåre") == {cb._fold("Søren Kåre")}
    assert cb._Health.folds("Chæmo") == {"chaemo", "chemo"} and len(cb._Health.folds("Chǽmo")) == 2  # ǽ


def test_r5_a_name_letter_never_folds_shorter_so_the_folded_cap_covers_the_read_one():
    """Why removing the as-read 32-character test changes no answer (kept: it skips folding a long name): every
    character the name rule admits folds to at least one character, so a name over 32 as read is over 32 folded."""
    admitted = [chr(c) for c in range(0x20, 0x250) if cb._NAME_CHARS.fullmatch(chr(c))]
    assert len(admitted) > 150
    assert all(len(f) >= 1 for c in admitted for f in cb._Health.folds(c))


def test_r5_one_fold_for_other_non_ascii_text_gives_the_answers_of_both():
    """6,000 generated non-ASCII texts around every stem: the answer with the one-fold rule and the per-fold shortcut
    equals the answer with both folds always and no shortcut."""
    rnd = random.Random(55)
    stems = _stems()
    pool = [chr(c) for c in [*range(0xC0, 0x250), *range(0x300, 0x370), 0x1FD, 0xE6, 0x153, 0x131, 0x17F]]
    texts = []
    for _ in range(6000):
        w = list(rnd.choice(stems))
        for _ in range(rnd.randrange(0, 3)):
            w.insert(rnd.randrange(len(w) + 1), rnd.choice(pool))
        texts.append(rnd.choice(["Ana ", "x-", "é "]) + "".join(w) + rnd.choice(["", " Ruiz", "ø", "-7"]))
    fast = cb._Health()
    slow = cb._Health()
    slow._quick = False
    both = staticmethod(lambda t: {cb._fold(t)} if t.isascii() else {cb._fold(t), cb._fold(t, True)})
    orig = cb._Health.__dict__["folds"]
    try:
        cb._Health.folds = both
        want = [slow(t, True) for t in texts]
    finally:
        cb._Health.folds = orig
    assert [fast(t, True) for t in texts] == want


# --------------------------------------------------------------------------------------------------- validation
@pytest.mark.parametrize("bad", [
    None, [], "x", {"client_id": C, "number": N, "now": NOW, "confirmed_name": 7},
    {"client_id": C, "number": "555", "now": NOW}, {"client_id": "Client A!", "number": N, "now": NOW},
    {"client_id": C, "number": N, "now": "2026-10-10"}, {"client_id": C, "number": N},
    {"client_id": C, "number": 6025550101, "now": NOW}, {1: "x"},
    {"client_id": C, "number": N, "now": NOW, "confirmed_name": "x" * 81},
])
def test_a_malformed_request_raises_value_error(bad):
    with pytest.raises(ValueError):
        cb.build_brief(bad, [])


class Sub(str):
    pass


class DictSub(dict):
    pass


@pytest.mark.parametrize("mutate", [
    lambda r: r.update(record_type="booking"),
    lambda r: r.update(record_type=None),
    lambda r: r.update(duration_seconds=True),
    lambda r: r.update(duration_seconds=60.0),
    lambda r: r.update(duration_seconds=-1),
    lambda r: r.update(duration_seconds=86401),
    lambda r: r.update(call_id=Sub("call-1")),
    lambda r: r.update(call_id="call 1"),
    lambda r: r.update(call_id="call-١"),
    lambda r: r.update(call_id="c" * 129),
    lambda r: r.update(direction="sideways"),
    lambda r: r.update(outcome="Answered"),
    lambda r: r.update(started_at="2026-10-01T10:00:00"),
    lambda r: r.update(started_at="2026-02-30T10:00:00Z"),
    lambda r: r.update(started_at="2026-10-01T24:00:00Z"),
    lambda r: r.update(started_at="1969-12-31T23:59:59Z"),
    lambda r: r.update(started_at="２０２６-10-01T10:00:00Z"),
    lambda r: r.update(started_at="2026-10-01T10:00:00.000Z"),
    lambda r: r.update(started_at=1790000000),
    lambda r: r.update(client_id="client-а"),
    lambda r: r.update(contact_id=None),
    lambda r: r.pop("outcome"),
    lambda r: r.__setitem__(5, "x"),
])
def test_a_malformed_record_raises_value_error(mutate):
    r = call("call-1", ts(1), "tr-1")
    mutate(r)
    with pytest.raises(ValueError):
        brief([contact(), r])


@pytest.mark.parametrize("rec", [
    DictSub(contact()), ["record_type", "contact"], "contact", 7, None,
    ticket("tkt-1", ts(1), cats=("complaint", "complaint")), ticket("tkt-1", ts(1), cats=("hiv",)),
    ticket("tkt-1", ts(1), status="Open"), dict(ticket("tkt-1", ts(1)), categories="complaint"),
    summ("tr-1", name=5), summ("tr-1", need=""), summ("tr-1", need="x" * 65), summ("tr-1", urgency="URGENT"),
    summ("tr-1", action="x" * 401), dict(summ("tr-1"), callback_number=6025550101),
    dict(msg("msg-1", ts(1)), channel="fax"), dict(msg("msg-1", ts(1)), dir="both"),
    dict(reassigned("evt-1", 1), t=True), dict(reassigned("evt-1", 1), t=10 ** 19), dict(reassigned("evt-1", 1), kind="x"),
    dict(contact(), phone=6025550101),
])
def test_other_malformed_records_raise_value_error(rec):
    with pytest.raises(ValueError):
        brief([contact(), rec])


def test_an_id_used_by_two_record_types_and_too_many_records_are_refused():
    with pytest.raises(ValueError):
        brief([contact(), call("same", ts(1)), msg("same", ts(2))])
    with pytest.raises(ValueError):
        brief([contact()] * (cb.MAX_RECORDS + 1))
    with pytest.raises(ValueError):
        cb.build_brief(req(), {"records": []})


def test_hostile_inputs_raise_only_value_error():
    scenarios, _key = _pool("dev-b")
    rng = random.Random(7)
    junk = [None, True, 0, -1, 10 ** 30, "", "x" * 5000, "\ud800", "‮", [], {}, [[[]]], {"a": {}}, 1.5,
            float("nan"), "2026-10-01T10:00:00Z", N, Sub("x")]
    for s in scenarios[:120]:
        for _ in range(4):
            recs = copy.deepcopy(s["records"])
            r = rng.choice(recs)
            field = rng.choice(sorted(r))
            r[field] = rng.choice(junk)
            request = copy.deepcopy(s["request"])
            if rng.random() < 0.2:
                request[rng.choice(sorted(request))] = rng.choice(junk)
            try:
                cb.build_brief(request, recs)
            except ValueError:
                pass


def test_deep_nesting_in_a_field_never_read_is_harmless():
    deep: list = []
    for _ in range(100000):
        deep = [deep]
    r = dict(call("call-1", ts(1), "tr-1"), voicemail_ref=deep)
    assert brief([contact(), r, summ("tr-1"), dict(r)]).identity == "confirmed"


def test_the_input_is_never_changed():
    scenarios, _ = _pool("dev-c")
    for s in scenarios[:60]:
        before = copy.deepcopy(s)
        try:
            cb.build_brief(s["request"], s["records"])
        except ValueError:
            pass
        assert s == before


# ------------------------------------------------------------------------- AEGIS round 6 repros (budget)
def _r6_names():
    """rt-inquisitor/budget6r.py: four-part Danish/Norwegian names of at most 32 characters with æ/ø (two folds), each
    holding a 3-letter stem inside a word ("Kristian", "Kirsti", "Stine": shown by design)."""
    import itertools
    first = ["Kristian", "Kirsti", "Bettina", "Kristin", "Kristine", "Kjersti", "Stian", "Stine", "Sæbjørn", "Lærke",
             "Mæja", "Ægir", "Bjørn", "Kåre", "Sølvi", "Æsa", "Hæge", "Kjærsti", "Steinar", "Christian"]
    last = ["Kristensen", "Christensen", "Kjær", "Næss", "Bræk", "Dæhli", "Sæther", "Mæland", "Lægreid", "Træen",
            "Sæbø", "Hæreid", "Rædal", "Bøe", "Kjærstad", "Østby", "Bertelsen", "Hægeland", "Kværne", "Lærum"]
    names = [f"{a} {b} {c} {d}" for a, b, c, d in itertools.product(first, first, last, last)
             if a != b and c != d and len(f"{a} {b} {c} {d}") <= cb.NAME_CHECKED_MAX]
    random.Random(6).shuffle(names)
    return list(dict.fromkeys(names))[:(cb.MAX_RECORDS - 1) // 2]


def test_r6_the_whole_screen_at_the_bound_with_short_stems_inside_danish_names():
    """rt-inquisitor/budget6r.py: build + render under 2 s CPU at the bound; most of the names are shown."""
    names = _r6_names()
    recs = [contact()]
    for i, nm in enumerate(names):
        recs += [dict(call(f"call-{i:05d}", f"2026-10-{1 + i % 28:02d}T10:{i % 60:02d}:00Z", f"tr-{i:05d}"),
                      duration_seconds=60 + i), summ(f"tr-{i:05d}", name=nm, need="booking", callback=N,
                                                     action=f"Call back at {N}.")]
    elapsed, b, page = _screen(recs, name=None, now="2026-11-10T12:00:00Z")
    assert len(b.lines) == len(names) + 1 and elapsed < 2, elapsed
    assert sum(f'"{nm}"' in page for nm in names) > len(names) * 9 // 10


def _tree_strings(tree):
    out, stack = [], [(tree, "")]
    while stack:
        node, pre = stack.pop()
        for k, v in node.items():
            if k == "$":
                out.append(pre)
            else:
                stack.append((v, pre + k))
    return sorted(out)


def _r6_texts(n, seed, ascii_only):
    """Texts made around every string of the tree: cut, glued to letters before and after (inside a run), split
    by separators and digits, with case changes and, unless ``ascii_only``, accented and look-alike letters."""
    rnd = random.Random(seed)
    strings = _tree_strings(cb._Health()._tree) + _stems()
    seps = ["", " ", "  ", "-", ".", "'", "_", ":", "7", "42", "/", ", "]
    odd = list("æøåßſKΣéíñšđłıİðþ") + ["é", "́", "ﬁ", "а", "о", "ǂ", "ʼ", "ǅ"]
    letters = "abcdefghijklmnopqrstuvwxyz"
    texts = []
    for _ in range(n):
        parts = []
        for _ in range(rnd.randrange(1, 5)):
            w = rnd.choice(strings)
            if rnd.random() < 0.4:
                k = rnd.randrange(len(w) + 1)
                w = w[:k] + rnd.choice(seps) + w[k:]
            if rnd.random() < 0.35:
                w = "".join(rnd.choice(letters) for _ in range(rnd.randrange(1, 3))) + w
            if rnd.random() < 0.35:
                w += "".join(rnd.choice(letters) for _ in range(rnd.randrange(1, 3)))
            if not ascii_only and rnd.random() < 0.3:
                k = rnd.randrange(len(w) + 1)
                w = w[:k] + rnd.choice(odd) + w[k:]
            w = w.upper() if rnd.random() < 0.2 else (w.title() if rnd.random() < 0.2 else w)
            parts.append(w)
        texts.append(rnd.choice(seps + [" ", " "]).join(parts))
    return texts


def test_r6_the_tree_regex_finds_what_the_walk_finds():
    """``_tree_regex``: the search tree from every word start (``_walk``) and the stem tree from every position give
    the same answers as the walks they replace, on 6,000 generated lower-case ASCII texts."""
    h = cb._Health()

    def stem_walk(v):
        for i in range(len(v)):
            node, j = h._stems, i
            while j < len(v):
                node = node.get(v[j])
                if node is None:
                    break
                if "$" in node:
                    return True
                j += 1
        return False
    hits = [0, 0]
    for t in _r6_texts(6000, 61, True):
        v = t.lower()
        walk = any(h._walk(v, m.start()) for m in cb._WORD_START.finditer(v))
        assert (cb._tree_regex(h._tree, True).search(v) is not None) == walk, v
        letters = "".join(c for c in v if "a" <= c <= "z")
        assert (cb._tree_regex(h._stems, False).search(letters) is not None) == stem_walk(letters), v
        hits[walk] += 1
    assert min(hits) > 500                       # both answers are well represented
    assert cb._tree_regex({}, True).search("anything") is None


@pytest.mark.parametrize("ascii_only", [True, False])
def test_r6_the_run_filter_gives_the_answers_of_the_full_check(ascii_only):
    """``may_match`` (the run filter) skips a fold only when nothing can match: 6,000 generated texts (stems inside
    runs, at their starts and ends, split, cased, accented) get the same answer, deep and not, with the shortcut on
    and off; an ASCII text the full check matches passes the filter; the filter skips some folds."""
    fast, slow = cb._Health(), cb._Health()
    slow._quick = False
    assert fast._quick
    skipped = matched = 0
    for t in _r6_texts(6000, 62 + ascii_only, ascii_only):
        for deep in (False, True):
            assert fast(t, deep) == slow(t, deep), (t, deep)
        if slow(t, True):
            matched += 1
            assert not t.isascii() or fast.may_match(t.lower()), t     # an ASCII text is read only through its fold
        skipped += sum(not fast.may_match(f) for f in cb._Health.folds(t) if f.isascii())
    assert matched > 1000 and skipped > 500, (matched, skipped)


@pytest.mark.parametrize("fold,may", [
    ("kristian", False), ("stine kjaer", False), ("a sti", True), ("sti", True), ("xhiv", False), ("hivx", False),
    ("hi v x", True), ("h i v", True), ("s ti x", True), ("xchemo", False), ("chemox", True), ("blo od thin ner", True),
    ("a routine visit", False), ("Kristian", True), ("kjær", True)])
def test_r6_the_run_filter_reads_where_runs_start_and_end(fold, may):
    """A string must start where a run of letters starts; one that needs a boundary after it ("hiv", "sti") must end
    where a run ends; one that needs none ("chemo") may end inside a run; a fold that is not lower-case ASCII is
    always checked in full."""
    assert cb._Health().may_match(fold) is may


def test_r6_marks_are_removed_in_one_pass_as_one_character_at_a_time():
    """``_strip_marks`` (one ``str.translate`` through ``_MARKS``) equals the per-character removal it replaced, on a
    text of every code point (surrogates aside) and on short texts of marks after letters."""
    every = "".join(chr(c) for c in range(0x110000) if not 0xD800 <= c < 0xE000)

    def slow(text):
        return text if text.isascii() else \
            "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    assert cb._strip_marks(every) == slow(every)
    for t in ("Depresión", "ẹ́x", "́", "Ǽ", "ﬁ", "Ⅸ", "Søren", "xͅ", "ab"):
        assert cb._strip_marks(t) == slow(t), t


def test_r6_an_ascii_head_cut_changes_no_fold():
    """``_fold_bare`` lower-cases an ASCII head on its own, cut before a character of ``_SPLIT_AT``. Both facts its
    argument rests on are checked over every code point (no such character is the second part of a canonical
    decomposition, so none composes with what stands before it), and per character (none is case-ignorable: a
    final sigma after it reads the same with or without the head); then cut and uncut folds are compared."""
    for c in range(0x110000):
        parts = unicodedata.decomposition(chr(c)).split()
        if len(parts) == 2 and not parts[0].startswith("<"):
            assert chr(int(parts[1], 16)) not in cb._SPLIT_AT, hex(c)
    for table in (cb._LOOK, cb._LOOK_E):
        for c in cb._SPLIT_AT:
            for tail in ("Σ", "Σa", "ΣΣ", "́Σ", "ſΣ"):
                assert table.fold_cased("AΑ" + c + tail) == table.fold_cased("AΑ") + table.fold_cased(c + tail)
                assert table.fold_cased("Ab" + c + tail) == "ab" + table.fold_cased(c + tail), (c, tail)
    rnd = random.Random(63)
    pool = list("aZ9 _'.:-\"") + list("ΣσςſKİıßﬁæÆœðþØøÅ") + ["́", "ͅ", "ᄀ", "ᅡ", "ᆨ", "​",
                                                             "­", "ǅ", "ǂ", "ʼ", "Ⅸ", "а", "і"]
    for _ in range(20000):
        t = "".join(rnd.choice(pool) for _ in range(rnd.randrange(1, 14)))
        for e in (False, True):
            assert cb._fold_bare(t, e) == (cb._LOOK_E if e else cb._LOOK).fold_cased(t), (t, e)
    assert cb._fold_bare("Name on record: Kjær", True) == cb._LOOK_E.fold_cased("Name on record: Kjær") == \
        "name on record: kjer"


def test_r6_a_run_of_lower_case_letters_is_one_token():
    """The ``name_tokens`` shortcut (every letter after the first lower case: one token) gives the tokens of the full
    split rules, on 20,000 generated names (upper, lower, title-case and uncased letters)."""
    def full(text):
        runs, cur = [], ""
        for c in text:
            if c.isalpha():
                cur += c
            elif cur:
                runs.append(cur)
                cur = ""
        if cur:
            runs.append(cur)
        out = []
        for acronym in (True, False):
            for run in runs:
                start, n = 0, len(run)
                for k in range(1, n):
                    a, b = run[k - 1], run[k]
                    nxt = run[k + 1] if k + 1 < n else ""
                    head = run[start:k]
                    if (a.islower() and b.isupper()) or \
                            (acronym and a.isupper() and b.isupper() and nxt.islower()) or \
                            (not acronym and b.islower() and 2 <= len(head) <= 4 and head.isupper()):
                        if head not in out:
                            out.append(head)
                        start = k
                if run[start:] not in out:
                    out.append(run[start:])
        return out
    rnd = random.Random(64)
    pool = list("abcxyzABCXYZ -'.") + list("ǂʼǅæÆøØßǈǋ")
    for _ in range(20000):
        t = "".join(rnd.choice(pool) for _ in range(rnd.randrange(1, 16)))
        assert cb.name_tokens(t) == full(t), t
    for t in ACRONYM_NAMES + ["Kristian Stine", "Kǂx", "Hiv Martinez", "OcdRef"]:
        assert cb.name_tokens(t) == full(t), t


# --------------------------------------------------------------------------------------------------- cost
def test_worst_case_size_stays_inside_the_two_second_budget():
    """MAX_RECORDS records at one number (the bound): computed work only, measured as this process's CPU time."""
    recs = [contact()]
    for i in range((cb.MAX_RECORDS - 1) // 4):
        t = f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}T{i % 24:02d}:{i % 60:02d}:{(i // 60) % 60:02d}Z"
        recs += [call(f"call-{i}", t, f"tr-{i}", ticket=f"tkt-{i}"),
                 summ(f"tr-{i}", callback=N, action=f"Call back at {N}."),
                 ticket(f"tkt-{i}", t, "open", ("complaint",), due=t),
                 call(f"out-{i}", t, direction="outbound", outcome="answered" if i % 2 else "missed")]
    assert len(recs) <= cb.MAX_RECORDS
    start = time.process_time()
    b = cb.build_brief(req(now="2027-01-01T00:00:00Z"), recs)
    elapsed = time.process_time() - start
    assert len(b.promises) == (cb.MAX_RECORDS - 1) // 4
    assert elapsed < 2, elapsed


# --------------------------------------------------------------------------------------------------- the module
def test_pure_standard_library_no_clock_no_network():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
        {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "bisect", "calendar", "hashlib", "re", "unicodedata", "dataclasses", "datetime", "typing",
                        "call_summarizer", "consent_keeper", "lookalikes"}
    text = SRC.read_text(encoding="utf-8")
    for banned in ("datetime.now", "utcnow", "time.time", "today(", "random", "socket", "httpx", "open("):
        assert banned not in text, banned
