"""Lane E (RR-F1b front desk voice) mutation survivors: tests that kill them (eng-frontdesk-voice-4, Dec 9 2026).

Lane M's sampled mutation run on cd68237 (docs/rr/mutation-lane-e.md, survivors M-E1..M-E9 in the Lane E findings)
left 25 survivors in frontdesk_lexicon, voice_brain and call_summarizer. Lane E is at its AEGIS cap (final head
31dfc5c), so these are tests only: no source line changes. Each test names the survivor it kills; the survivors argued
equivalent are listed at the end of this docstring and pinned nowhere.

Every test goes through the real route (the ASGI app -> POST /svc/v1/calls/voice-decision, caller voice_gateway ->
service.voice_decision -> voice_pipeline.decide). The route answers ids and codes only (no name, number or line of the
call, by design), and the summary text is kept in the body store by hash; a field the route never shows (the brain's
lead and refusals, the summarizer's notes) is read from ``voice_pipeline.decide`` on the same body, the pure function
the route calls. Fake data only: the fixture dental office, 555-01xx numbers. No port is wired to a real person.

Argued equivalent (no test can tell them apart from the original):
- call_summarizer ``_OPENS_SENTENCE`` HESITATIONS ``reverse=True`` -> False (M-E4): the pattern is only ever used with
  ``fullmatch``. A regex's set of fully matched strings does not depend on the order of its alternatives (the engine
  backtracks into the next alternative), so only the speed changes.
- call_summarizer ``_edges`` ``2 * keep`` -> ``3 * keep`` (M-E9): it changes only turns of 321..480 characters, which
  the mutant reads whole in the cross-turn window instead of by their two 160-character ends. A match inside one turn
  is already found by the per-turn check on the same text, and a match that crosses a turn boundary spans at most ~70
  characters (``huele [^.!?]{0,60}gas`` is the widest), so it lies inside the 160-character ends. The " | " cut cannot
  make a match of its own: "|" is not a word character and not in ``lex._SEP``'s categories.
- voice_brain ``_safe_requests`` ``break`` -> ``continue`` (M-E9): no string fully matches two ``SAFE_FORMS``. Every
  pair differs at a literal before its first wildcard ("i'd like to book" / "i'd like to reschedule" / "i'd like to
  leave", "quiero una cita" / "quiero reprogramar" / "quiero dejar", "how much is" / "how much do"), so the loop finds
  at most one hit and ``_resolve`` runs at most once either way.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from fractions import Fraction

import pytest

import api
import call_summarizer as cs
import frontdesk_lexicon as lex
import voice_brain as vb
import voice_pipeline
from helpers import Harness, RecordingAlerts, rid
from ports import Ports
from test_voice_brain import NO, SCHEDULE
from test_voice_brain import call as brain_call

PATH = api.VOICE_DECISION_PATH
AGENT_OPEN = "Thanks for calling Summit Dental (Fixture). This call may be recorded. How can I help?"
NUMBER, OTHER = "+12135550150", "+12135550160"
CONSENT_Q = "Is 213 555 0150 the best number to call you back?"

Turn = tuple[str, float, str]          # (speaker, speech-recognition confidence, text)


def voice_body(turns: Sequence[Turn], **over: object) -> dict:
    """A voice-decision request whose brain call holds the caller turns of ``turns`` (in order) and whose transcript
    holds the receptionist's opening line and then ``turns`` as given."""
    c = brain_call(*[x for sp, _c, x in turns if sp == "caller"], **over)
    tr = [{"speaker": "agent", "confidence": 0.98, "text": AGENT_OPEN}]
    tr += [{"speaker": sp, "confidence": conf, "text": x} for sp, conf, x in turns]
    return {"request_id": rid(), "brand": "zbm", "call": c, "transcript": {"transcript_id": "tr-" + rid(), "turns": tr}}


def callers(*lines: str, **over: object) -> dict:
    """Caller turns only (clear speech), after the receptionist's opening line."""
    return voice_body([("caller", 0.95, x) for x in lines], **over)


@pytest.fixture
def wired(tmp_path) -> tuple[Harness, RecordingAlerts]:
    ports = Ports.default()
    alerts = ports.alerts = RecordingAlerts()
    return Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports), alerts


def post(h: Harness, b: dict) -> dict:
    return h.ok(h.post(PATH, b, caller="voice_gateway"), 201)


def stored_summary(h: Harness, resp: dict) -> str:
    """The summary text the route kept for the call (by hash in the body store)."""
    text = h.svc.bodies.get(h.svc.calls[resp["call_id"]]["text_sha256"])
    assert isinstance(text, str)
    return text


def decided(b: dict) -> voice_pipeline.VoiceDecision:
    """What the route decided for ``b``: the pure function it calls, on a copy of the same body."""
    b = copy.deepcopy(b)
    return voice_pipeline.decide(b["call"], b["transcript"])


# ============================================================================================ call_summarizer

def test_m_e1_a_low_confidence_unclear_call_with_a_callback_says_review_the_recording(wired):
    """M-E1 (summarizer: ``need in ("spam_call", "wrong_number", "long_silence", "unclear")`` -> ``not in``): a call
    with a turn nobody heard clearly and a confirmed callback still tells Andre to review the recording, not only to
    call back."""
    h, _alerts = wired
    b = voice_body([("caller", 0.95, "You can reach me at 213 555 0150."), ("caller", 0.3, "mmph grr"),
                    ("agent", 0.98, CONSENT_Q), ("caller", 0.95, "Yes.")])
    r = post(h, b)
    assert r["refused"] is False and r["need"] == "unclear"
    text = stored_summary(h, r)
    assert "review the recording and call back at " + NUMBER in text and "A low-confidence turn was ignored." in text
    s = decided(b).summary
    assert s.callback_number == NUMBER and s.next_action == (
        "Part of the call could not be heard clearly; review the recording and call back at " + NUMBER + ".")


def test_m_e2_the_consent_note_is_only_for_a_callback_the_consent_question_picked(wired):
    """M-E2 (summarizer: ``if callback != consent[0]`` -> ``consent[1]``): when the number the caller gave is the
    number the receptionist asked about, ``callback_from_consent_question`` is not noted; when the caller's own words
    gave no callback (two numbers, no correction), it is."""
    h, _alerts = wired
    same = voice_body([("caller", 0.95, "You can reach me at 213 555 0150."), ("agent", 0.98, CONSENT_Q),
                       ("caller", 0.95, "Yes.")])
    r = post(h, same)
    assert "Call back at " + NUMBER in stored_summary(h, r)
    s = decided(same).summary
    assert s.callback_number == NUMBER and "callback_from_consent_question" not in s.notes
    picked = voice_body([("caller", 0.95, "It's 213 555 0160 or 213 555 0150."), ("agent", 0.98, CONSENT_Q),
                         ("caller", 0.95, "Yes.")])
    post(h, picked)
    s = decided(picked).summary
    assert s.callback_number == NUMBER and "callback_from_consent_question" in s.notes


@pytest.mark.parametrize(("confidence", "urgent"), [(0.6, True), (0.61, True), (0.59, False)])
def test_m_e3_a_911_instruction_at_exactly_the_confidence_floor_is_read(wired, confidence, urgent):
    """M-E3 (summarizer: the receptionist's 911 reading ``c >= LOW_CONFIDENCE`` -> ``>``): 0.6 is the floor and is
    read (exactly 3/5, never the float 0.59999...); 0.59 is not."""
    h, _alerts = wired
    b = voice_body([("caller", 0.95, "How much is a cleaning?"),
                    ("agent", confidence, "Please hang up and dial 911.")])
    r = post(h, b)
    assert r["refused"] is False and r["route"] == "end"            # the brain answered a price question
    assert r["urgency"] == ("emergency" if urgent else "routine")
    assert r["alerts"] == (["VOICE_CHECK_NOW"] if urgent else [])
    assert stored_summary(h, r).startswith("URGENT: ") is urgent
    assert cs.LOW_CONFIDENCE == Fraction(3, 5)


def test_m_e9_the_rejected_number_lookback_is_60_characters(wired):
    """M-E9 (summarizer ``_callback``: ``m.start() - 60`` -> ``- 59``): a rejection phrase that starts exactly 60
    characters before the number rejects it; one that starts 61 characters before does not. "old number is" holds no
    negation word, so only this window reads it."""
    h, _alerts = wired
    phrase = "My old number is"
    for gap, rejected in ((60, True), (61, False)):
        line = phrase + " " * (gap - len("old number is")) + "213 555 0150."
        b = voice_body([("caller", 0.95, line), ("agent", 0.98, CONSENT_Q), ("caller", 0.95, "Yes.")])
        r = post(h, b)
        assert r["refused"] is False
        notes = decided(b).summary.notes
        assert ("rejected_number_not_used" in notes) is rejected, gap
        assert ("caller_doubted_this_number_earlier" in notes) is rejected, gap


def _padded(neg: str, length: int) -> str:
    """``neg`` and then one plain word, ``length`` characters in all (no hesitation, negation or cue)."""
    text = neg + " " + "b" * (length - len(neg) - 1)
    assert len(text) == length
    return text


@pytest.mark.parametrize(("neg", "length", "rejected"), [("don't", 400, True), ("no", 400, True), ("no", 401, False),
                                                           ("don't", 402, False)])
def test_m_e9_the_negation_lookback_is_400_characters(wired, neg, length, rejected):
    """M-E9 (frontdesk_lexicon ``NEGATION_LOOKBACK = 400`` -> 399 / 401): a negation whose first letter is exactly
    400 characters before the number (the sentence's words joined) rejects it; at 401 or more it is out of reach."""
    h, _alerts = wired
    line = _padded(neg, length) + " 213 555 0150."
    b = voice_body([("caller", 0.95, line), ("agent", 0.98, CONSENT_Q), ("caller", 0.95, "Yes.")])
    r = post(h, b)
    assert r["refused"] is False
    assert lex.NEGATION_LOOKBACK == 400
    assert ("rejected_number_not_used" in decided(b).summary.notes) is rejected


def test_m_e9_a_transcript_of_exactly_max_turns_is_read_and_one_more_is_refused(wired):
    """M-E9 (summarizer ``MAX_TURNS = 400`` -> 401): 400 transcript turns are summarized; 401 are refused, which pages
    Andre with no content (LE-4)."""
    h, alerts = wired
    for n, refused in ((400, False), (401, True)):
        filler = [("agent", 0.98, "Mm-hm.")] * (n - 3)          # the opening line, the caller's turn and these
        b = voice_body([("caller", 0.95, "How much is a cleaning?"), *filler, ("agent", 0.98, "Okay.")])
        assert len(b["transcript"]["turns"]) == n
        r = post(h, b)
        assert r["refused"] is refused, n
        assert r["alerts"] == (["VOICE_UNREADABLE_CALL"] if refused else []), n
    assert [a.code for a in alerts.sent] == ["VOICE_UNREADABLE_CALL"]


def test_m_e9_a_newline_ends_the_text_read_after_a_name(wired):
    """M-E9 (summarizer ``_names``: ``after`` read from ``x[m.end(1):]`` -> ``x[m.end(0):]``): the words read for
    "someone else" pronouns are the name's own sentence from the end of the name. With "It's Ana Reyes" and the number
    on the next line, that sentence is empty, so the name is a candidate (it is still unconfirmed: no receptionist
    confirmation, so it is withheld and noted). The mutant starts after the line break and drops the name before it
    is ever a candidate. End to end the name is withheld either way; this pins where the read starts."""
    h, _alerts = wired
    b = callers("It's Ana Reyes,\n213 555 0150, she is calling for her son.")
    r = post(h, b)
    assert r["refused"] is False
    s = decided(b).summary
    assert s.name is None and "name_not_confirmed" in s.notes


# ============================================================================================ voice_brain

def test_m_e5_a_one_weekday_hours_question_outside_the_safe_list_is_not_a_missing_fact(wired):
    """M-E5 (voice_brain hours intent: ``len(days) == 1`` -> ``== 0``): an hours question about one weekday that is
    outside the safe list goes to a person, but the pack does hold the fact: no ``fact_not_in_pack``. Two days, or a
    holiday, are not in the pack."""
    h, _alerts = wired
    b = callers("Hi, quick one about weekends. Are you open on Saturday?", NO, "I'm Ana Reyes, 213 555 0151.")
    r = post(h, b)
    assert (r["intent"], r["route"], r["refused"]) == ("hours", "message", False)
    assert decided(b).record.refusals == ("outside_safe_list",)
    b = callers("Hi, quick one about weekends. Are you open on Saturday? Are you open on Sunday?", NO,
                "I'm Ana Reyes, 213 555 0151.")
    post(h, b)
    assert decided(b).record.refusals == ("fact_not_in_pack", "outside_safe_list")


def test_m_e6_the_record_as_plain_data_keeps_its_continuity(wired):
    """M-E6 (voice_brain ``_copy`` of a dict -> None): ``CallRecord.as_dict()`` (what a grader compares) carries the
    continuity as a plain dict equal to the record's, and a copy: changing it leaves the record alone."""
    h, _alerts = wired
    b = callers("How much is a cleaning?")
    post(h, b)
    rec = decided(b).record
    d = rec.as_dict()
    assert d["continuity"] == {"status": "none"} == rec.continuity and type(d["continuity"]) is dict
    d["continuity"]["status"] = "changed"
    assert rec.continuity == {"status": "none"}


@pytest.mark.parametrize("bad", ["\x7f", "\x7e\x7f"])
def test_m_e7_a_del_character_makes_a_caller_turn_unreadable(wired, bad):
    """M-E7 (the readable alphabet ``range(0x20, 0x7F)`` -> ``range(0x20, 128)``, now ``lex.READABLE``): DEL (0x7F) is
    a control character, so a turn holding it is unreadable and never answered; "~" (0x7E) alone is readable."""
    h, alerts = wired
    assert "\x7e" in lex.READABLE and "\x7f" not in lex.READABLE and not lex.readable("a\x7f")
    b = callers("How much is a cleaning?" + bad)
    r = post(h, b)
    assert r["intent"] == "possible_emergency" and r["alerts"] == ["VOICE_POSSIBLE_EMERGENCY"] and r["paged"] is True
    assert "unreadable_turn" in decided(b).record.refusals
    assert [a.code for a in alerts.sent] == ["VOICE_POSSIBLE_EMERGENCY"]
    ok = callers("How much is a cleaning?~")                # outside the safe list, but readable
    assert post(h, ok)["refused"] is False and "unreadable_turn" not in decided(ok).record.refusals


@pytest.mark.parametrize(("n", "refused"), [(64, False), (65, True)])
def test_m_e9_a_pack_list_of_max_items_is_read_and_one_more_is_refused(wired, n, refused):
    """M-E9 (voice_brain ``MAX_ITEMS = 64`` -> 65): a pack list (reason categories) of 64 items is read; 65 are a call
    the brain refuses, which pages Andre with no content."""
    h, _alerts = wired
    b = callers("How much is a cleaning?")
    b["call"]["pack"]["reason_categories"] = ["book_appointment"] * n
    r = post(h, b)
    assert r["refused"] is refused and r["paged"] is refused
    assert vb.MAX_ITEMS == 64


def _lead(b: dict, h: Harness) -> dict:
    r = post(h, b)
    assert r["refused"] is False and r["route"] == "booking" and r["alerts"] == []
    lead = decided(b).record.lead
    assert lead is not None
    return lead


@pytest.mark.parametrize("line", ["My number is 213 triple five 0150.", "Mi numero es 213 triple cinco 0150."])
def test_m_e9_triple_repeats_a_digit_three_times(wired, line):
    """M-E9 (voice_brain ``_REPEAT["es"]["triple"]: 3`` -> 4): "triple" is one key of the merged table, so the Spanish
    value is the one read in both languages; "213 triple five 0150" is 213 555 0150."""
    h, _alerts = wired
    lead = _lead(callers("I'd like to book a cleaning.", line), h)
    assert (lead["callback_number"], lead["callback_source"]) == (NUMBER, "spoken")


def test_m_e9_a_figure_after_digit_words_is_not_a_tens_word(wired):
    """M-E9 (voice_brain ``_numbers``: a figure token sets ``after_tens = False`` -> True): "01 five" is 0 1 5, never
    a tens word merged with the next digit ("fifty five" -> 55)."""
    h, _alerts = wired
    lead = _lead(callers("I'd like to book a cleaning.", "My number is 213 555 01 five zero."), h)
    assert (lead["callback_number"], lead["callback_source"]) == (NUMBER, "spoken")


def test_m_e9_two_number_words_are_not_an_attempt_at_a_number(wired):
    """M-E9 (voice_brain ``_numbers``: ``words = 0`` -> 1 at the start): "twenty five" is two digit words, not the
    three that make an unreadable attempt at a callback number, so the number that follows is used."""
    h, _alerts = wired
    lead = _lead(callers("I'd like to book a cleaning, twenty five.", "My number is 213 555 0150."), h)
    assert (lead["callback_number"], lead["callback_source"]) == (NUMBER, "spoken")
    assert vb._numbers("twenty five") == []
    assert vb._numbers("twenty five six") == [(0, len("twenty five six"), None, "256")]


def test_m_e9_a_repeated_number_after_a_correction_is_compared_with_the_last_number(wired):
    """M-E9 (voice_brain: ``n != nums[-1][0]`` -> ``nums[-0][0]``): after "Sorry, 213 555 0160" corrects the first
    number, saying 0160 again ("Yes, 213 555 0160.") is the same number, not a new one that needs a correction cue."""
    h, _alerts = wired
    lead = _lead(callers("I'd like to book a cleaning.", "My number is 213 555 0150.", "Sorry, 213 555 0160.",
                         "Yes, 213 555 0160."), h)
    assert (lead["callback_number"], lead["callback_source"]) == (OTHER, "spoken")


def test_m_e9_a_correction_cue_that_opens_the_turn_is_read(wired):
    """M-E9 (voice_brain: ``found[i - 1][1] if i else 0`` -> ``if i else 1``): the text before a turn's first number
    starts at the turn's first character, so "Sorry" opening the turn is the correction cue."""
    h, _alerts = wired
    lead = _lead(callers("I'd like to book a cleaning.", "My number is 213 555 0150.", "Sorry, 213 555 0160."), h)
    assert (lead["callback_number"], lead["callback_source"]) == (OTHER, "spoken")


@pytest.mark.parametrize(("started", "persona"), [("2026-11-01T07:59Z", "avery"), ("2026-11-01T08:30Z", "janine"),
                                                  ("2026-11-01T08:59Z", "janine"), ("2026-11-01T09:00Z", "janine"),
                                                  ("2026-11-01T09:30Z", "janine")])
def test_m_e9_daylight_time_ends_at_2_am_local(wired, started, persona):
    """M-E9 (voice_brain ``_local``: the end of daylight time ``hours=2 - std - 1`` -> ``1 - std - 1``): on Sunday
    Nov 1 2026, Los Angeles is on PDT until 09:00 UTC (02:00 PDT becomes 01:00 PST). 08:30 UTC is 01:30 PDT, so the
    01:00 persona slot answers; the mutant reads it as 00:30 PST."""
    h, _alerts = wired
    sched = copy.deepcopy(SCHEDULE)
    sched["sun"] = [["00:00", "avery"], ["01:00", "janine"]]
    b = callers("How much is a cleaning?", started_at=started, persona_schedule=sched)
    r = post(h, b)
    assert r["refused"] is False and r["route"] == "end"
    assert decided(b).record.persona == persona


# ============================================================================================ frontdesk_lexicon

@pytest.mark.parametrize(("plain", "want"), [
    ("no", (True, "")), ("nope", (True, "")), ("no no", (True, "")),
    ("no i'd like to book a cleaning", (True, "i'd like to book a cleaning")),
    ("no no it's fine", (True, "it's fine")), ("nope x", (True, "x")), ("no x", (True, "x")),
    ("nothing", (False, "nothing")), ("i'd like to book a cleaning", (False, "i'd like to book a cleaning")),
    ("", (False, "")), ("now", (False, "now")),
])
def test_m_e8_split_no_lead_contract(plain, want):
    """M-E8 (frontdesk_lexicon ``split_no_lead``: ``return True, ""`` -> False; ``[len(lead) + 1:]`` -> +0 / +2;
    ``return False, plain`` -> True): the shared lexicon's own answer, pinned directly. Its one caller today
    (voice_brain._answer) re-reads the answer with ``_NO_LEAD_RAW`` and uses the remainder only for truthiness, so a
    wrong answer here does not change one call today (see the route test below); the next caller would not have that
    net."""
    assert lex.split_no_lead(plain) == want


@pytest.mark.parametrize(("answer", "goes_on"), [("No.", True), ("No, I'd like to book a cleaning.", True),
                                                 ("I'd like to book a cleaning.", False), ("Nope.", True)])
def test_m_e8_the_answer_to_the_emergency_question_through_the_route(wired, answer, goes_on):
    """The behaviour ``split_no_lead`` feeds, through the route: an unsafe call asks "Is this an emergency?"; a plain
    no, or "No" and a safe-list request, lets the call go on (no page); a bare request with no "No" alerts."""
    h, _alerts = wired
    r = post(h, callers("Hi, quick one about weekends. Are you open on Saturday?", answer,
                        "I'm Ana Reyes, 213 555 0151."))
    assert r["refused"] is False and r["paged"] is (not goes_on), answer
