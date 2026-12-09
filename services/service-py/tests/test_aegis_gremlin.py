"""AEGIS rt-gremlin (Lane E, pinned cd68237), round 1 fix: regression tests, every one through the real route where
the finding is about Andre's page (the ASGI app behind api._wrap -> POST /svc/v1/calls/voice-decision, caller
voice_gateway -> service.voice_decision -> voice_pipeline.decide -> the alert port). Fake data only: the fixture
dental office, 555-01xx numbers, documentation addresses (RFC 5737).

The kill condition: a real emergency must never reach Andre with no page.
- R1: a caller turn a gateway mis-decoded (U+FFFD, UTF-8 read as cp1252 or Latin-1) then a plain "No." ended as a
  message with no alert. Now a call with an unreadable caller turn never ends without a page, and mojibake is repaired
  before cue words are read.
- R2: "¿No" (the opening Spanish question mark only) was read as a plain no.
- R3: 911 written with commas, keycaps or another script's digits was not a cue.
- R4: a body with a call object and a request id but a forbidden key (device, ua, ip), a bad brand, a transcript that
  is not an object or a damaged byte was a silent 422. Now it is the no-content VOICE_UNREADABLE_CALL page, and the
  forbidden value is never stored.
- R5: a soft hyphen or a zero-width space inside "gunshots" hid the summary's CHECK NOW: the summarizer and the brain
  now read cue words through one function (``frontdesk_lexicon.cue_fold``).
- rt-siphon hotspots: the summarizer's trailing-mark strip and the brain's set-aside span scan are linear.
"""

from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

import pytest

import call_summarizer as cs
import frontdesk_lexicon as lex
import voice_brain as vb
from helpers import Harness, RecordingAlerts, rid
from ports import Ports
from test_voice_brain import call as brain_call

PATH = "/svc/v1/calls/voice-decision"
AGENT_OPEN = "Thanks for calling Summit Dental (Fixture). This call may be recorded. How can I help?"
PAGES = {"VOICE_EMERGENCY", "VOICE_POSSIBLE_EMERGENCY", "VOICE_UNREADABLE_CALL"}
FORBIDDEN_VALUE = "sip-trunk-7-203.0.113.7"


def body(*lines, lang="en", request_id=None, transcript_extra=None, **over) -> dict:
    """A voice-decision request: the brain's call and a transcript carrying the same caller turns."""
    c = brain_call(*lines, lang=lang, **over)
    turns = [{"speaker": "agent", "confidence": 0.98, "text": AGENT_OPEN}]
    turns += [{"speaker": "caller", "confidence": 0.95, "text": t["text"]} for t in c["turns"]]
    tr = {"transcript_id": "tr-" + c["call_id"], "turns": turns, **(transcript_extra or {})}
    return {"request_id": request_id or rid(), "brand": "zbm", "call": c, "transcript": tr}


@pytest.fixture
def wired(tmp_path):
    ports = Ports.default()
    alerts = ports.alerts = RecordingAlerts()
    return Harness(tmp_path, data_dir=str(tmp_path / "data"), ports=ports), alerts


def post(h, b) -> tuple[int, dict]:
    r = h.post(PATH, b, caller="voice_gateway")
    return r.status_code, r.json()


def fffd(s: str) -> str:
    """Every non-ASCII character lost by a bad UTF-8 decode."""
    return "".join(c if c.isascii() else "�" for c in s)


def cp1252(s: str) -> str:
    """UTF-8 bytes read as cp1252 (the classic "Ã³")."""
    return s.encode("utf-8").decode("cp1252", errors="replace")


def latin1(s: str) -> str:
    """UTF-8 bytes read as Latin-1."""
    return s.encode("utf-8").decode("latin-1")


# ------------------------------------------------------------------------------------------------ R1
R1_ROWS = ["Mi papá perdió el conocimiento.", "Está sonando la alarma de monóxido.",
           "Mi hija tiene una reacción alérgica fuerte.", "Mi hija tiene una reacción alérgica fuerte, ¿qué hago?",
           "Por favor, mi mamá se tomó el líquido de limpiar.", "Creo que el bebé se tomó el líquido de limpiar."]


@pytest.mark.parametrize("variant", [fffd, cp1252, latin1], ids=["fffd", "cp1252", "latin1"])
@pytest.mark.parametrize("row", R1_ROWS)
@pytest.mark.parametrize("answer", ["No.", "No, gracias.", "No, estoy bien."])
def test_r1_a_misdecoded_emergency_then_a_plain_no_always_pages(wired, row, variant, answer):
    h, alerts = wired
    status, r = post(h, body(variant(row), answer, lang="es"))
    assert status == 201, r
    assert r["paged"] is True and set(r["alerts"]) & PAGES, r
    assert [a.code for a in alerts.sent] and set(a.code for a in alerts.sent) <= PAGES | {"VOICE_CHECK_NOW"}


@pytest.mark.parametrize("row", R1_ROWS[:3])
def test_r1_mojibake_is_repaired_before_cue_words_are_read(wired, row):
    """The clean row pages VOICE_EMERGENCY; the cp1252-mangled row reads the same cue (the brain's emergency path),
    not merely the unreadable-turn page."""
    h, alerts = wired
    assert post(h, body(row, "No.", lang="es"))[1]["alerts"] == ["VOICE_EMERGENCY"]
    assert post(h, body(cp1252(row), "No.", lang="es"))[1]["alerts"] == ["VOICE_EMERGENCY"]


UNREADABLE_TURNS = ["☺☺", "Mi pap� est� mal.", "Мой муж упал.", "我丈夫倒下了", "reacciÃ³n",
                    "He is ​fine", "Hello­ there", "‮esnopser ton si eh‬", "Nо."]


@pytest.mark.parametrize("text", UNREADABLE_TURNS)
@pytest.mark.parametrize("answer", ["No.", "No, I'm fine.", "No, it's not an emergency.",
                                    "No, I'd like to book a cleaning.", "No, gracias."])
def test_r1_no_call_with_an_unreadable_caller_turn_ends_without_a_page(text, answer):
    """The invariant, on the brain: any unreadable caller turn, anywhere in the call, and whatever closer follows,
    leaves the record with an alert the pipeline turns into a page."""
    for lines in ((text, answer), ("How much is a cleaning?", text, answer), (text, answer, "Hello?", "No.")):
        rec = vb.handle_call(brain_call(*lines))
        assert rec.alerts, (lines, rec.route)
        assert rec.route == "emergency_911" or rec.alerts == ("unreadable_turn",), (lines, rec)


def test_r1_the_unreadable_turn_page_is_voice_unreadable_call_and_the_call_keeps_its_ticket(wired):
    h, alerts = wired
    status, r = post(h, body("☺☺", "No."))
    assert status == 201 and r["alerts"] == ["VOICE_UNREADABLE_CALL"] and r["paged"] is True
    assert r["refused"] is False and r["route"] == "message" and r["ticket_id"] is not None
    assert [a.code for a in alerts.sent] == ["VOICE_UNREADABLE_CALL"]


def test_r1_a_readable_call_with_a_plain_no_still_raises_nothing(wired):
    """The cost check: the fail-closed rule is about unreadable turns only."""
    h, alerts = wired
    status, r = post(h, body("Who am I speaking with?", "No."))
    assert status == 201 and r["alerts"] == [] and not alerts.sent


def test_r1_repair_mojibake_is_deterministic_and_leaves_other_text_alone():
    spanish = "áéíóúñüÉÓÚÑÜ¿¡ reacción alérgica, ¿qué hago? líquido, mamá, bebé"
    assert lex.repair_mojibake(cp1252(spanish)) == spanish
    assert lex.repair_mojibake(latin1(spanish + "ÁÍ")) == spanish + "ÁÍ"
    # "Á" and "Í" are C3 81 and C3 8D: bytes cp1252 does not define, so a cp1252 gateway already lost them (U+FFFD);
    # they cannot be put back, stay unreadable and fail closed
    assert not lex.readable(lex.repair_mojibake(cp1252("Á")))
    # a readable turn is never "repaired" ("Ü¿" is also the UTF-8 of a Syriac letter): cue_fold repairs only a turn
    # that holds a character outside the readable alphabet
    for plain in (spanish, "Hello there.", "Ña ña", "ADIÓ¡ ESPAÑ¿", "ÜÜ¿¡"):
        assert lex.readable(plain) and lex.cue_fold(plain) == lex.fold(plain), plain
    for other in ("��", "Мой муж", "☺"):
        assert lex.repair_mojibake(other) == other
    assert lex.repair_mojibake("Ã") == "Ã" and lex.repair_mojibake("Ã�") == "Ã�"


def test_r1_a_mojibake_turn_is_still_unreadable_so_it_is_never_a_fact_or_a_plain_no():
    assert not lex.readable(cp1252("No, estoy bien.¿"))
    assert not lex.closer_answer(cp1252("Nó."))
    rec = vb.handle_call(brain_call("Is this a cleaning? " + cp1252("Me llamo José, 213 555 0151."), "No."))
    assert rec.lead is None or rec.lead["callback_number"] in (None, "+12135550150")


# ------------------------------------------------------------------------------------------------ R2
HARD = "Mi esposo está actuando muy extraño."


@pytest.mark.parametrize("answer", ["¿No", "¿No, estoy bien", "¿No es urgente", "¿No?", "No?", "¿no, gracias",
                                    "No؟", "No？", "¿ No.", "Um, ¿no", "No ⸮", "No‽"])
def test_r2_a_no_said_as_a_question_in_either_mark_style_pages(wired, answer):
    h, alerts = wired
    status, r = post(h, body(HARD, answer, lang="es"))
    assert status == 201 and r["paged"] is True and r["alerts"] == ["VOICE_POSSIBLE_EMERGENCY"], (answer, r)
    assert not lex.closer_answer(answer) and not cs._closer_only(answer)


@pytest.mark.parametrize("answer", ["No.", "No, estoy bien.", "¡No!", "No, no es urgente.", "No, gracias."])
def test_r2_a_plain_no_without_a_question_mark_still_lets_the_call_go_on(wired, answer):
    h, alerts = wired
    status, r = post(h, body(HARD, answer, lang="es"))
    assert status == 201 and r["paged"] is False and r["route"] == "message", (answer, r)


def test_r2_every_question_mark_in_unicode_is_one_the_closer_check_sees():
    assert {"?", "¿", "？", "؟", "⸮", "‽", "⁇", "⁈", "⁉"} <= lex.QUESTION_MARKS
    assert not ({".", ",", "!", "¡", ";"} & lex.QUESTION_MARKS)


# ------------------------------------------------------------------------------------------------ R3
R3_LINES = [("I'd like to leave a message, nine, one, one.", "en"), ("I'd like to leave a message, 9, 1, 1.", "en"),
            ("Quiero dejar un mensaje, nueve, uno, uno.", "es"), ("I'd like to leave a message, 9 , 1 , 1.", "en"),
            ("I'd like to leave a message, nine... one... one.", "en"),
            ("I'd like to leave a message, 9️⃣1️⃣1️⃣.", "en"),
            ("I'd like to leave a message, ٩١١.", "en"),
            ("Quiero dejar un mensaje, ९११.", "es"),
            ("I'd like to leave a message, ９１１.", "en"),
            ("I'd like to leave a message, 9_1_1.", "en"), ("I'd like to leave a message, «9»1»1.", "en")]


@pytest.mark.parametrize("line,lang", R3_LINES)
def test_r3_911_with_any_separator_or_script_pages(wired, line, lang):
    h, alerts = wired
    status, r = post(h, body(line, lang=lang))
    assert status == 201 and r["alerts"] == ["VOICE_EMERGENCY"], (line, r)
    assert cs._warns(lex.cue_fold(line)), line


@pytest.mark.parametrize("text", ["Can I come at 9:11?", "Room 9111.", "a911", "My number ends in 0911 2"])
def test_r3_a_time_or_a_longer_number_is_not_911(text):
    assert not lex.NINE_ONE_ONE.search(lex.cue_fold(text)), text


def test_r3_the_separator_and_digit_sets_come_from_the_unicode_database():
    assert lex.DECIMALS[0x0669] == "9" and lex.DECIMALS[0x0967] == "1" and lex.DECIMALS[0x1D7D7] == "9"
    assert all(ord(c) not in lex.DECIMALS for c in "0123456789")
    assert lex.NINE_ONE_ONE.search("9⃣ 1⃣ 1⃣") and not lex.NINE_ONE_ONE.search("9:1:1")


def test_r3_a_callback_number_still_takes_ascii_figures_only():
    assert vb._numbers("٦٠٢ ٥٥٥ ٠١٠١") == []


# ------------------------------------------------------------------------------------------------ R4
EMERGENCY = "My husband collapsed and he is not breathing!"


def _all_stored(h) -> str:
    files = [p for p in Path(h.settings.data_dir).rglob("*") if p.is_file()]
    return "".join(p.read_bytes().decode("utf-8", "replace") for p in files) + repr(h.ledger.events)


def _shaped_but_invalid() -> list[tuple[str, dict]]:
    out = []
    for key in ("device", "ua", "ip", "user_agent", "device_id", "ip_address"):
        out.append((f"transcript.{key}", body(EMERGENCY, transcript_extra={key: FORBIDDEN_VALUE})))
    b = body(EMERGENCY)
    b["transcript"]["turns"][1]["ua"] = FORBIDDEN_VALUE
    out.append(("transcript.turns.ua", b))
    b = body(EMERGENCY)
    b["call"]["device_id"] = FORBIDDEN_VALUE
    out.append(("call.device_id", b))
    b = body(EMERGENCY)
    b["call"]["turns"][0]["ip"] = FORBIDDEN_VALUE
    out.append(("call.turns.ip", b))
    b = body(EMERGENCY)
    b["Device"] = FORBIDDEN_VALUE
    out.append(("top.Device", b))
    b = body(EMERGENCY)
    b["brand"] = FORBIDDEN_VALUE
    out.append(("bad_brand", b))
    b = body(EMERGENCY)
    b["transcript"] = [FORBIDDEN_VALUE]
    out.append(("transcript_list", b))
    b = body(EMERGENCY)
    b["extra"] = FORBIDDEN_VALUE
    out.append(("unknown_top_key", b))
    return out


@pytest.mark.parametrize("name,b", _shaped_but_invalid(), ids=[n for n, _b in _shaped_but_invalid()])
def test_r4_a_shaped_but_invalid_emergency_body_pages_with_no_content_and_stores_no_value(wired, name, b):
    h, alerts = wired
    status, r = post(h, b)
    assert status == 201, (name, status, r)
    assert r["refused"] is True and r["alerts"] == ["VOICE_UNREADABLE_CALL"] and r["paged"] is True
    assert r["ticket_id"] is None and r["route"] is None
    assert [a.code for a in alerts.sent] == ["VOICE_UNREADABLE_CALL"] and alerts.sent[0].subject == r["call_id"]
    stored = _all_stored(h) + repr(alerts.sent) + json.dumps(r)
    assert FORBIDDEN_VALUE not in stored and "203.0.113" not in stored and "breathing" not in stored
    # the retry of the same body is the same answer, with no second page
    assert post(h, b) == (201, r) and len(alerts.sent) == 1


def _raw_post(h, raw: bytes):
    headers = {**h.headers("voice_gateway"), "content-type": "application/json"}
    return h.client.post(PATH, content=raw, headers=headers)


def test_r4_an_invalid_utf8_byte_in_an_emergency_body_pages_with_no_content(wired):
    h, alerts = wired
    raw = json.dumps(body(EMERGENCY), ensure_ascii=False).encode("utf-8").replace(b"collapsed", b"coll\xffapsed")
    r = _raw_post(h, raw)
    assert r.status_code == 201 and r.json()["refused"] is True and r.json()["alerts"] == ["VOICE_UNREADABLE_CALL"]
    assert [a.code for a in alerts.sent] == ["VOICE_UNREADABLE_CALL"]


def test_r4_an_overlong_integer_in_an_emergency_body_pages_with_no_content(wired):
    h, alerts = wired
    b = body(EMERGENCY)
    raw = json.dumps(b).replace('"duration_seconds": 120', '"duration_seconds": ' + "9" * 5000).encode()
    assert b"9" * 5000 in raw
    r = _raw_post(h, raw)
    assert r.status_code == 201 and r.json()["alerts"] == ["VOICE_UNREADABLE_CALL"]
    assert [a.code for a in alerts.sent] == ["VOICE_UNREADABLE_CALL"]


@pytest.mark.parametrize("bad", [
    {"brand": "zbm", "call": {}, "transcript": {}},                                    # no request id
    {"request_id": "", "brand": "zbm", "call": {}, "transcript": {}},                  # not a request id
    {"request_id": "r-1 2", "brand": "zbm", "call": {}, "transcript": {}},
    {"request_id": "r-1", "brand": "zbm", "transcript": {}},                           # no call object
    {"request_id": "r-1", "brand": "zbm", "call": "My husband collapsed", "transcript": {}},
    {"request_id": "r-1", "brand": "zbm", "call": [], "transcript": {}},
    {"request_id": "r-1", "ip": FORBIDDEN_VALUE},
    ["not", "an", "object"],
])
def test_r4_only_a_body_that_is_not_the_request_shape_is_still_a_422(wired, bad):
    h, alerts = wired
    r = h.client.post(PATH, json=bad, headers=h.headers("voice_gateway"))
    assert r.status_code == 422 and not alerts.sent
    assert FORBIDDEN_VALUE not in r.text


def test_r4_not_json_and_an_empty_body_are_still_a_422(wired):
    h, alerts = wired
    assert _raw_post(h, b'{"request_id": "r-1", "call": {').status_code == 422
    assert _raw_post(h, b"").status_code == 422
    assert not alerts.sent


def test_r4_an_unreadable_body_never_bypasses_the_caller_check(wired):
    h, alerts = wired
    b = body(EMERGENCY, transcript_extra={"ip": FORBIDDEN_VALUE})
    assert h.post(PATH, b, caller="hub").status_code == 403 and not alerts.sent


# ------------------------------------------------------------------------------------------------ R5
INVISIBLES = {"soft_hyphen": "­", "zwsp": "​", "zwj": "‍", "word_joiner": "⁠", "bom": "﻿"}


def _hide(text: str, word: str, ch: str) -> str:
    return text.replace(word, ch.join(word))


@pytest.mark.parametrize("name", sorted(INVISIBLES))
@pytest.mark.parametrize("line,word", [("There are gunshots outside the office.", "gunshots"),
                                       ("I smell something electrical in the walls.", "electrical")])
def test_r5_invisible_characters_never_hide_the_check_now_net(wired, name, line, word):
    hidden = _hide(line, word, INVISIBLES[name])
    tr = {"transcript_id": "t", "turns": [{"speaker": "caller", "confidence": 0.95, "text": hidden},
                                          {"speaker": "caller", "confidence": 0.95, "text": "No."}]}
    assert cs.summarize(tr).possible_emergency, (name, line)
    tr["turns"][0]["speaker"] = "Speaker 2"                     # an unreadable label is read by the net too
    assert cs.summarize(tr).possible_emergency, (name, line)
    h, alerts = wired
    status, r = post(h, body(hidden, "No."))
    assert status == 201 and r["paged"] is True and r["possible_emergency"] is True, r


def test_r5_the_brain_and_the_summarizer_read_cues_through_one_function():
    import inspect
    brain = inspect.getsource(vb.handle_call)
    net = inspect.getsource(cs._possible_emergency)
    assert "lex.cue_fold(text)" in brain and "lex.cue_fold(x)" in net
    assert "lex.closer_answer(text)" in inspect.getsource(vb._answer)
    assert "lex.closer_answer(text)" in inspect.getsource(cs._closer_only)
    rnd = random.Random(20261209)
    pool = list("abcdefghij nmo ") + list(INVISIBLES.values()) + ["Ã³", "�", "é", "¿", "о", "9", "٩"]
    for _ in range(300):
        t = "".join(rnd.choice(pool) for _ in range(rnd.randint(1, 30)))
        assert lex.cue_fold(lex.cue_fold(t)) == lex.cue_fold(t), repr(t)


# ------------------------------------------------------------------------------------------------ rt-siphon
def _old_trailing(text: str) -> str:
    return re.sub(r"[\W_]+$", "", text)


def test_siphon_trailing_mark_strip_matches_the_old_regex_and_is_linear():
    rnd = random.Random(7)
    pool = list("ab9 .!?-_—…¡¿­​") + ["٩", "é", "ß", "⃣"]
    for _ in range(2000):
        t = "".join(rnd.choice(pool) for _ in range(rnd.randint(0, 20)))
        assert cs._without_trailing_marks(t) == _old_trailing(t), repr(t)
    hostile = "- " * 999 + "x"
    turns = [{"speaker": "agent", "confidence": 0.97, "text": hostile}] * 200
    start = time.process_time()
    cs.summarize({"transcript_id": "t", "turns": turns})
    assert time.process_time() - start < 2.0


def _old_outside(folded: str, spans: list) -> str:
    return "".join(" " if any(a <= i < b for a, b in spans) else c for i, c in enumerate(folded))


def test_siphon_set_aside_spans_match_the_old_scan_and_are_linear():
    rnd = random.Random(11)
    for _ in range(300):
        t = " ".join(rnd.choice(["gas cap", "blood pressure", "fire pit", "smoke", "fire", "ok", "hurt"])
                     for _ in range(rnd.randint(1, 12)))
        spans = [(m.start(), m.end()) for m in vb._SET_ASIDE.finditer(t)]
        assert vb._blank_spans(t, spans) == _old_outside(t, spans), t
        for _kind, cue in vb.EMERGENCY_CUES:
            old = next((m.start() for m in cue.finditer(t)
                        if not any(a <= m.start() and m.end() <= b for a, b in spans)), None)
            assert vb._first_cue(cue, t, spans) == old, t
    turn = "gas cap " * 249 + "x"
    start = time.process_time()
    for _ in range(20):
        vb._danger(lex.cue_fold(turn))
    assert time.process_time() - start < 1.0
