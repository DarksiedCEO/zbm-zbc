"""RR-F1b (rebuilt Dec 8 2026): the receptionist paging cut. Builder's targeted tests, one per rule of the Lane E
brief: the answer to "Is this an emergency?", 911 in any spelling, set-aside phrases that must not hide cue words,
the shared lexicon, the summarizer's negation lookback and rejected numbers, the hardening items (sizes after NFKC,
ASCII figures, apostrophe look-alikes, "twenty double five", label word boundaries, filler padding, CPU time) and the
disclosed 3-turn window limit. The tester (eng-frontdesk-voice-2) writes the independent end-to-end and adversarial
tests; these do not grade the build."""

from __future__ import annotations

import time

import pytest

import call_summarizer as cs
import frontdesk_lexicon as lex
import voice_brain as vb
from test_voice_brain import call, silence

BOT = "Are you a bot?"
BOT_ES = "¿Eres un bot?"


def run(*lines, lang="en", **kw):
    return vb.handle_call(call(*lines, lang=lang, **kw))


def paged(r) -> bool:
    return r.route == "emergency_911" and r.alerts in (("possible_emergency",), ("emergency",)) and r.lead is None


def alerted(r) -> bool:
    return r.route == "emergency_911" and bool(r.alerts)


def tr(*caller, agent=(), conf=0.95):
    turns = [{"speaker": "agent", "confidence": 0.98, "text": "Thanks for calling. This call may be recorded."}]
    turns += [{"speaker": "caller", "confidence": conf, "text": c} for c in caller]
    turns += [{"speaker": "agent", "confidence": 0.97, "text": a} for a in agent]
    return {"transcript_id": "tr-f1b", "turns": turns}


PACK = {"services": {"drain_cleaning": "179"}, "health_sensitive": False, "reason_categories": ["repair"]}


# ------------------------------------------------------------------------------------- the shared lexicon
def test_the_brain_and_the_summarizer_read_one_lexicon():
    assert vb._QUOTES is lex.QUOTES and cs._APOSTROPHES is lex.APOSTROPHES
    assert cs._GREETINGS is lex.GREETING_WORDS and vb.PLAIN_NO is lex.PLAIN_NO
    assert cs._NEG_BEFORE is lex.NEGATIONS and vb.NINE_ONE_ONE is lex.NINE_ONE_ONE
    assert lex.HESITATIONS <= vb.FILLERS
    assert {lex.fold(w) for w in lex.GREETING_WORDS} <= vb.GREETING_ONLY
    for w in lex.HESITATIONS:                      # one hesitation list, read by the summarizer's name lead-in too
        assert cs._OPENS_SENTENCE.fullmatch(f"{w}, ")


@pytest.mark.parametrize("closer", sorted(lex.CLOSERS | lex.CLOSERS_ALONE))
def test_no_closer_holds_a_danger_cue_of_either_module(closer):
    for _kind, cue in vb.EMERGENCY_CUES:
        assert not cue.search(closer), closer
    scrubbed = closer.replace("emergency", "").replace("emergencia", "")
    assert not cs._EMERGENCY.search(scrubbed) and not cs._EMERGENCY_WORDS.search(scrubbed), closer


# ------------------------------------------------------------------------------------- the answer to the question
@pytest.mark.parametrize("answer", ["No, I'm fine.", "No, it's not an emergency.", "No. I just have a question.",
                                    "Um, no, uh, I'm fine.", "Nope, all good.", "No no, not urgent.",
                                    "It's not an emergency.", "Not urgent."])
def test_a_no_with_a_closer_goes_on_and_takes_a_message(answer):
    r = run(BOT, answer)
    assert not paged(r) and r.route == "message" and r.alerts == () and "outside_safe_list" in r.refusals


@pytest.mark.parametrize("answer", ["No, estoy bien.", "No es una emergencia.", "No, no es urgente.",
                                    "Este, no, solo una pregunta."])
def test_a_spanish_closer_goes_on(answer):
    r = run(BOT_ES, answer, lang="es")
    assert not paged(r) and r.route == "message"


def test_a_no_with_an_exact_safe_request_goes_on_reads_the_request_and_answers_nothing():
    r = run(BOT, "No, I'd like to book a cleaning.")
    assert not paged(r) and r.intent == "booking" and r.route == "message" and r.answers == ()
    r = run(BOT, "No, how much is a cleaning?")
    assert not paged(r) and r.intent == "pricing_question" and r.answers == () and "answer" not in r.said
    r = run(BOT_ES, "No, quisiera hacer una cita para cleaning.", lang="es")
    assert not paged(r) and r.intent == "booking"


@pytest.mark.parametrize("answer", ["No, it might be.", "No, puede ser.", "No, my husband is acting strange.",
                                    "No, I don't think so, maybe.", "I'd like to book a cleaning.", "Yes.", "Sí.",
                                    "I'm fine.", "No, I'm fine, but my son is not.", "No, I'd like to book a facial.",
                                    "No, I'd like to book a cleaning for my mother who fell.", "Not sure.",
                                    "No, I'm fine thanks to you", "Maybe.", "No, not really, I guess."])
def test_anything_else_after_no_or_without_no_pages(answer):
    assert paged(run(BOT, answer)), answer


@pytest.mark.parametrize("answer", ["No, he isn't breathing.", "No, it's not an emergency, the kitchen is on fire.",
                                    "No, I'm fine, but there's smoke.", "No. Call 9-1-1."])
def test_a_cue_after_no_takes_the_full_emergency_path(answer):
    r = run(BOT, answer)
    assert r.alerts == ("emergency",) and r.route == "emergency_911"


def test_silence_or_a_hang_up_after_the_question_still_pages():
    assert paged(run(BOT, silence()))
    assert paged(run(BOT))


def test_filler_padding_in_a_long_answer_is_read_whole():
    answer = "No, " + "um, " * 450 + "I'm fine."
    assert len(answer) <= vb.MAX_TEXT and not paged(run(BOT, answer))
    assert paged(run(BOT, "No, " + "um, " * 450 + "it might be."))
    assert run(BOT, "No, " + "um, " * 450 + "he collapsed.").alerts == ("emergency",)


# ------------------------------------------------------------------------------------- 911 in any spelling
NINE11 = ["Call 911.", "Call 9-1-1.", "call 9 1 1", "9.1.1 please", "Should I call nine one one?",
          "nine-one-one", "Llame al nueve uno uno.", "nine 1 1", "dial 9–1–1", "nine eleven", "9/1/1"]


@pytest.mark.parametrize("line", NINE11)
def test_911_in_any_spelling_is_an_emergency_cue_in_the_brain(line):
    r = run(line)
    assert r.alerts == ("emergency",) and r.lead is None


@pytest.mark.parametrize("line", NINE11)
def test_911_in_any_spelling_raises_check_now_in_the_summary(line):
    s = cs.summarize(tr(line), PACK)
    assert s.possible_emergency or s.urgency == "emergency"


@pytest.mark.parametrize("number", ["911 555 0101", "(911) 555-0101", "602 911 0101", "411-555-0101"])
def test_an_n11_code_is_never_read_as_a_phone_number(number):
    assert not cs._NUM.search(number)
    assert all(n is None for _a, _b, n, _d in vb._numbers(number.replace("911", "611")))


# ------------------------------------------------------------------------------------- set-aside phrases
@pytest.mark.parametrize("line,kind", [("My blood pressure is dropping.", "medical"),
                                       ("His blood pressure won't stop going up.", "medical"),
                                       ("Will it hurt him?", "violence"), ("Does it hurt her baby?", "violence"),
                                       ("The gas furnace is leaking.", "gas_leak"),
                                       ("Mi presión muy baja, blood pressure dropping", "medical")])
def test_a_set_aside_phrase_never_hides_a_cue_word(line, kind):
    assert vb._danger(vb._fold(line)) == kind


@pytest.mark.parametrize("line", ["I need a tune-up on my gas furnace.", "Will it hurt?", "Do you need blood work?",
                                  "I take a blood thinner."])
def test_a_service_phrase_alone_still_names_no_danger(line):
    assert vb._danger(vb._fold(line)) is None


# ------------------------------------------------------------------------------------- the summarizer's callback
def test_a_number_said_with_cant_is_rejected_and_the_summary_says_check_the_recording():
    s = cs.summarize(tr("I need a repair.", "I can't take calls at 602 555 0101."), PACK)
    assert s.callback_number is None and "rejected_number_not_used" in s.notes
    assert "check the recording" in s.next_action and "No callback number given" not in s.text


@pytest.mark.parametrize("line", ["I won't be at 602 555 0101 today.", "You cannot reach me at 602 555 0101.",
                                  "I can’t take calls at 602 555 0101.", "I canʼt take calls at 602 555 0101.",
                                  "I can＇t take calls at 602 555 0101.", "No puedo contestar al 602 555 0101."])
def test_negations_with_apostrophe_look_alikes_reject_the_number(line):
    s = cs.summarize(tr("I need a repair.", line), PACK)
    assert "rejected_number_not_used" in s.notes and "check the recording" in s.next_action


def test_filler_padding_cannot_push_a_negation_out_of_the_lookback():
    line = "Don't, " + "um, " * 300 + "call 602 555 0101."
    s = cs.summarize(tr("I need a repair.", line), PACK)
    assert "rejected_number_not_used" in s.notes


def test_the_lookback_is_bounded():
    line = "Not that it matters " + "and the weather is lovely today " * 20 + "my number is 602 555 0101."
    assert len(line) > lex.NEGATION_LOOKBACK + 100
    assert "rejected_number_not_used" not in cs.summarize(tr("I need a repair.", line), PACK).notes


def test_a_confirmed_yes_still_settles_a_number_said_with_a_negation():
    t = tr("I need a repair.", "I can't take calls at 602 555 0101.",
           agent=["Is 602 555 0101 the best number to call you back?"])
    t["turns"].append({"speaker": "caller", "confidence": 0.95, "text": "Yes."})
    s = cs.summarize(t, PACK)
    assert s.callback_number == "+16025550101" and "caller_doubted_this_number_earlier" in s.notes


def test_only_ascii_figures_make_a_number():
    s = cs.summarize(tr("I need a repair.", "My number is ٦٠٢ ٥٥٥ ٠١٠١."),
                     PACK)
    assert s.callback_number is None and not cs._NUM.search("٦٠٢ ٥٥٥ ٠١٠١")
    assert vb._numbers("٦٠٢ ٥٥٥ ٠١٠١") == []


def test_twenty_double_five_reads_as_two_zero_five_five():
    found = vb._numbers("two one three five five five twenty double five")
    assert [n for _a, _b, n, _d in found] == ["+12135552055"]
    r = run("Hi, I'd like to book a cleaning. My number is two one three five five five twenty double five.")
    assert r.lead["callback_number"] == "+12135552055"


@pytest.mark.parametrize("line,need", [("Total disappointment, honestly.", "unclear"),
                                       ("The bookkeeper sent me.", "unclear"),
                                       ("I'd like an appointment.", "repair")])
def test_need_labels_start_at_a_word_boundary(line, need):
    assert cs.summarize(tr(line), PACK).need == need


# ------------------------------------------------------------------------------------- the 3-turn window
def test_a_phrase_split_across_three_turns_is_caught_and_hesitation_turns_do_not_count():
    assert cs.summarize(tr("He is not", "moving."), PACK).possible_emergency
    assert cs.summarize(tr("He is not", "uh", "um", "moving."), PACK).possible_emergency
    assert cs.summarize(tr("She's", "turning", "blue."), PACK).possible_emergency


def test_disclosed_limit_a_phrase_split_over_four_turns_with_words_is_not_caught():
    s = cs.summarize(tr("He is not", "I mean", "he is just", "moving at all"), PACK)
    assert not s.possible_emergency                     # outside the window: the limit is pinned, not fixed


def test_a_closer_alone_does_not_raise_check_now_and_a_real_cue_beside_it_does():
    assert not cs.summarize(tr("Are you a bot?", "No, it's not an emergency."), PACK).possible_emergency
    assert cs.summarize(tr("No, it's not an emergency, but he collapsed."), PACK).possible_emergency


# ------------------------------------------------------------------------------------- bounds and time
def test_sizes_are_bounded_after_nfkc():
    expands = "ﷺ" * 200                                     # 200 characters given, 3600 once NFKC reads them
    assert len(expands) <= vb.MAX_TEXT < lex.normalized_length(expands)
    with pytest.raises(ValueError):
        run(expands)
    with pytest.raises(ValueError):
        cs.summarize(tr(expands), PACK)
    with pytest.raises(ValueError):
        cs.summarize({"transcript_id": "t", "turns": [{"speaker": "caller", "text": "x"}] * (cs.MAX_TURNS + 1)})


HOSTILE = {"a_run": "a" * 2000, "names": ("Ana Reyes, " * 200)[:2000], "digits": ("9 1 " * 500)[:2000],
           "apostrophes": ("can't " * 400)[:2000], "brackets": ("<a" * 1000)[:2000], "dots": ("9.1." * 500)[:2000],
           "numbers": ("602 555 0101 " * 160)[:2000], "lead_ins": ("I'm Ana Reyes my name is " * 100)[:2000],
           "noes": ("No, " * 500)[:2000], "fillers": ("um, " * 500)[:2000], "gas": ("gas station " * 170)[:2000]}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_turns_stay_fast_in_cpu_time(name):
    text = HOSTILE[name]
    t = {"transcript_id": "t", "turns": [{"speaker": "agent", "confidence": 0.95, "text": text},
                                         {"speaker": "caller", "confidence": 0.95, "text": text}]}
    start = time.process_time()
    cs.summarize(t, PACK)
    run(BOT, text)
    elapsed = time.process_time() - start
    assert elapsed < 0.25, (name, elapsed)      # measured ~0.005-0.01 s on the 2-core build box


def test_the_largest_transcript_is_linear_not_quadratic():
    text = HOSTILE["dots"]

    def cost(n: int) -> float:
        t = {"transcript_id": "t", "turns": [{"speaker": "caller", "confidence": 0.95, "text": text}] * n}
        start = time.process_time()
        cs.summarize(t, PACK)
        return time.process_time() - start
    small, large = cost(50), cost(cs.MAX_TURNS)
    assert large < 15 and large < 20 * max(small, 0.01), (small, large)     # 8x the turns: ~8x the time, never ~64x


# ------------------------------------------------------------------------------------- tester round 1 (LE-1, LE-2)
@pytest.mark.parametrize("answer", ["No?", "No, I'm fine?", "No, it's not an emergency?", "Not urgent?", "¿No?",
                                    "No? I'd like to book a cleaning.", "Um, no?"])
def test_le1_a_no_or_closer_said_as_a_question_is_a_hedge_and_pages(answer):
    r = run("My husband is acting strange.", answer)
    assert alerted(r), answer
    assert not lex.closer_answer(lex.fold(answer))


def test_le1_a_safe_request_that_is_itself_a_question_still_goes_on():
    assert not paged(run(BOT, "No, how much is a cleaning?"))


@pytest.mark.parametrize("line", ["Her blood pressure is 70 over 40.", "His blood pressure is 220/130.",
                                  "Our gas furnace is running and everyone feels sick and sleepy.",
                                  "The gas water heater is on and I have a headache and feel weak.",
                                  "Mi calentador de gas está prendido y todos estamos enfermos."])
def test_le2_a_symptom_or_a_reading_keeps_the_set_aside_cue_word(line):
    assert vb._danger(vb._fold(line)) is not None
    assert run(line, "No.").alerts == ("emergency",)
