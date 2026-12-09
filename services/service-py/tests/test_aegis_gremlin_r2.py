"""AEGIS rt-gremlin round 2 (Lane E, pinned 5538ab8): regression tests. Each one fails on 5538ab8. Where the finding is
about Andre's page the test goes through the real route (the ASGI app behind api._wrap -> POST
/svc/v1/calls/voice-decision, caller voice_gateway -> service.voice_decision -> voice_pipeline.decide -> the alert
port). Fake data only: the fixture dental office, 555-01xx numbers, documentation addresses (RFC 5737).

- G1 HIGH: the shape check scanned raw bytes, so a UTF-16 body with U+0122 (bytes 22 01: a quote) lost track of its
  strings and never counted depth or commas; the parser or the serializer then raised and the route answered 500
  with no page. Now the shape check reads the decoded text, and nothing after the bearer check is a 500.
- G2 HIGH: a valid long emergency call (151 caller turns of 560 characters) was refused 413 by the 128 KiB cap. The
  voice route's cap is now derived from the declared turn and text limits, and a body over it still pages.
- G3: superscript, fullwidth, circled and math digits became the spoken callback number.
- G4: the mojibake repair of an unreadable turn could erase a cue that was spelled right.
- G5: the forbidden-key scan folded only case and "-" ("deviceId", "ｉｐ", "i\\u200bp", "user agent" got through).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import api
import call_summarizer as cs
import frontdesk_lexicon as lex
import models as m
import voice_brain as vb
import voice_pipeline
from helpers import Harness, RecordingAlerts, rid
from ports import Ports
from test_voice_brain import call as brain_call

PATH = api.VOICE_DECISION_PATH
AGENT_OPEN = "Thanks for calling Summit Dental (Fixture). This call may be recorded. How can I help?"
EMERGENCY = "My husband collapsed and he is not breathing!"
CANARY = "203.0.113.77-canary"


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


def raw_post(h, raw: bytes, caller: str = "voice_gateway", bearer: bool = True):
    headers = {**h.headers(caller), "content-type": "application/json"}
    if not bearer:
        headers["Authorization"] = "Bearer not-the-service-token"
    return h.client.post(PATH, content=raw, headers=headers)


def codes(alerts) -> list[str]:
    return [a.code for a in alerts.sent]


def stored_anywhere(root: Path, needle: bytes) -> list[str]:
    """Every file under ``root`` that holds ``needle``."""
    hits = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = Path(dirpath) / name
            if needle in p.read_bytes():
                hits.append(str(p.relative_to(root)))
    return hits


def deep_body(depth: int, pad: str, encoding: str) -> bytes:
    """An emergency body whose transcript metadata holds ``pad`` and then an array nested ``depth`` deep."""
    b = body(EMERGENCY, request_id="g1-" + str(depth))
    text = json.dumps(b, ensure_ascii=False)
    tail = ', "zz": "' + pad + '", "zzz": ' + "[" * depth + "]" * depth + "}"
    tr = json.dumps(b["transcript"], ensure_ascii=False)
    return text.replace(tr, tr[:-1] + tail).encode(encoding)


# ------------------------------------------------------------------------------------------------ G1
ENCODINGS = ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"]


@pytest.mark.parametrize("encoding", ENCODINGS)
@pytest.mark.parametrize("pad", ["x", "Ģ", "Ȣ", "≢", "\U0001f622", "\\\"Ģ\\\\"])
def test_g1_the_shape_check_counts_depth_on_the_decoded_text_in_every_encoding(encoding, pad):
    raw = deep_body(40, pad, encoding)
    assert api.json_shape_problem(raw) == f"JSON nested deeper than {api.MAX_JSON_DEPTH}", (encoding, pad)
    assert api.json_shape_problem(deep_body(5, pad, encoding)) is None, (encoding, pad)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le", "utf-16-be", "utf-32-le"])
def test_g1_commas_are_counted_in_every_encoding(encoding):
    """rt-siphon note: the commas of a UTF-16 body were hidden from MAX_JSON_MEMBERS on every route."""
    wide = json.dumps({"a": "Ģ", "b": list(range(api.MAX_JSON_MEMBERS + 5))}, ensure_ascii=False).encode(encoding)
    assert api.json_shape_problem(wide) == f"JSON with more than {api.MAX_JSON_MEMBERS} members", encoding


def test_g1_the_route_and_the_shape_check_decode_with_the_same_function():
    for encoding in ENCODINGS:
        raw = json.dumps({"k": "Ģ ñ \U0001f622"}, ensure_ascii=False).encode(encoding)
        text, damaged = api.decode_json_text(raw)
        assert json.loads(text) == json.loads(raw) and not damaged, encoding
    text, damaged = api.decode_json_text('{"k": "a"}'.encode("utf-16-le") + b"\x00")     # odd length: damaged
    assert damaged and "�" in text


@pytest.mark.parametrize("depth", [40, 1000, 20000])
@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-8"])
def test_g1_a_deep_emergency_body_pages_and_is_never_a_500(wired, depth, encoding):
    h, alerts = wired
    r = raw_post(h, deep_body(depth, "Ģ", encoding))
    assert r.status_code == 201, r.text
    assert r.json()["refused"] is True and codes(alerts) == ["VOICE_UNREADABLE_CALL"]


def test_g1_a_deep_body_without_the_service_token_is_still_refused_before_auth(wired):
    h, alerts = wired
    r = raw_post(h, deep_body(40, "Ģ", "utf-16-le"), bearer=False)
    assert r.status_code == 422 and not alerts.sent


def test_g1_a_deep_body_from_another_caller_never_pages(wired):
    h, alerts = wired
    assert raw_post(h, deep_body(40, "Ģ", "utf-16-le"), caller="hub").status_code == 403
    assert not alerts.sent


@pytest.mark.parametrize("exc", [RecursionError, MemoryError, ValueError, TypeError, KeyError])
def test_g1_a_parser_failure_after_auth_pages_unread(wired, monkeypatch, exc):
    def boom(raw):
        raise exc("synthetic")
    monkeypatch.setattr(api, "_parse_json", boom)
    h, alerts = wired
    r = raw_post(h, json.dumps(body(EMERGENCY)).encode())
    assert r.status_code == 201 and r.json()["refused"] is True, r.text
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]


@pytest.mark.parametrize("exc", [RecursionError, TypeError, KeyError, AttributeError])
def test_g1_a_decision_failure_pages_unreadable(wired, monkeypatch, exc):
    def boom(call, transcript):
        raise exc("synthetic")
    monkeypatch.setattr(voice_pipeline, "decide", boom)
    h, alerts = wired
    r = raw_post(h, json.dumps(body(EMERGENCY)).encode())
    assert r.status_code == 201 and r.json()["refused"] is True, r.text
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]


def test_g1_a_serializer_failure_pages_unreadable(wired, monkeypatch):
    def boom(self, **kw):
        raise ValueError("Circular reference detected (id repeated)")
    monkeypatch.setattr(m.VoiceDecisionIn, "model_dump", boom)
    h, alerts = wired
    r = raw_post(h, json.dumps(body(EMERGENCY)).encode())
    assert r.status_code == 201 and r.json()["refused"] is True, r.text
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]


# ------------------------------------------------------------------------------------------------ G2
FILL = "Okay, I am still here with him on the kitchen floor, I am doing what you said and waiting for them. " * 6


def test_g2_the_voice_cap_is_derived_from_the_declared_turn_and_text_limits():
    chars = vb.MAX_TURNS * vb.MAX_TEXT + cs.MAX_TURNS * cs.MAX_TURN_TEXT
    assert api.VOICE_TEXT_CHARS == chars == 1_200_000
    assert api.VOICE_MAX_BODY_BYTES == chars * 6 + (vb.MAX_TURNS + cs.MAX_TURNS) * 256 + 512 * 1024 == 7_877_888
    # the largest call both readers accept, every character a "\\uXXXX" escape, fits under the cap
    turn = "é" * vb.MAX_TEXT
    c = brain_call(*([turn] * vb.MAX_TURNS))
    tr = {"transcript_id": "tr-max", "turns": [{"speaker": s, "confidence": 0.95, "text": turn}
                                               for _ in range(vb.MAX_TURNS) for s in ("agent", "caller")]}
    assert len(tr["turns"]) == cs.MAX_TURNS
    size = len(json.dumps({"request_id": "r-max", "brand": "zbm", "call": c, "transcript": tr}).encode())
    assert size <= api.VOICE_MAX_BODY_BYTES, size


def test_g2_a_long_valid_emergency_call_is_decided_not_refused(wired):
    h, alerts = wired
    b = body(EMERGENCY, *([FILL[:560]] * 150))
    raw = json.dumps(b).encode()
    assert len(raw) > api.MAX_BODY_BYTES                   # over the default cap every other route keeps
    r = raw_post(h, raw)
    assert r.status_code == 201 and r.json()["refused"] is False, r.text
    assert codes(alerts) == ["VOICE_EMERGENCY"]


def test_g2_a_body_over_the_voice_cap_still_pages_and_keeps_nothing(wired, tmp_path):
    h, alerts = wired
    b = body(EMERGENCY, transcript_extra={"pad": CANARY + "x" * api.VOICE_MAX_BODY_BYTES})
    raw = json.dumps(b).encode()
    r = raw_post(h, raw)
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["refused"] is True and first["alerts"] == ["VOICE_UNREADABLE_CALL"]
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]
    assert raw_post(h, raw).json() == first                 # a retry of the same body is the same request
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]
    assert not stored_anywhere(tmp_path, CANARY.encode()) and not stored_anywhere(tmp_path, b["request_id"].encode())


def test_g2_an_over_cap_body_without_the_service_token_is_a_413_and_never_pages(wired):
    h, alerts = wired
    raw = json.dumps(body(EMERGENCY, *([FILL[:560]] * 150))).encode()
    assert raw_post(h, raw, bearer=False).status_code == 413
    assert not alerts.sent


def test_g2_an_over_cap_body_from_another_caller_never_pages(wired):
    h, alerts = wired
    raw = json.dumps(body(EMERGENCY, transcript_extra={"pad": "x" * api.VOICE_MAX_BODY_BYTES})).encode()
    assert raw_post(h, raw, caller="hub").status_code == 403
    assert not alerts.sent


def test_g2_every_other_route_keeps_the_default_cap_even_with_the_service_token(wired):
    h, _alerts = wired
    big = json.dumps({"request_id": rid(), "brand": "zbm", "contact_ref": "client:a", "text": "x" * 200_000})
    headers = {**h.headers("hub"), "content-type": "application/json"}
    assert h.client.post("/svc/v1/chat/messages", content=big, headers=headers).status_code == 413


# ------------------------------------------------------------------------------------------------ G3
NUMBER_LINE = "Hi, my name is Ana Reyes, I'd like to book a cleaning, {}."


def lead(number: str) -> dict:
    b = body(NUMBER_LINE.format(number))
    return voice_pipeline.decide(b["call"], b["transcript"]).record.lead or {}


@pytest.mark.parametrize("number", ["²¹³ ⁵⁵⁵ ⁰¹⁴²", "２１３ ５５５ ０１４２", "②①③ ⑤⑤⑤ ⓪①④②",
                                    "\U0001d7d0\U0001d7cf\U0001d7d1 \U0001d7d3\U0001d7d3\U0001d7d3 "
                                    "\U0001d7ce\U0001d7cf\U0001d7d2\U0001d7d0",
                                    "213 ⁵⁵⁵ 0142", "2１3 555 0142"])
def test_g3_a_callback_number_is_read_from_ascii_figures_only(number):
    got = lead(number)
    assert got.get("callback_source") != "spoken" and got.get("callback_number") != "+12135550142", got


def test_g3_ascii_figures_and_digit_words_are_still_the_spoken_callback():
    assert lead("213 555 0142")["callback_source"] == "spoken"
    assert lead("two one three five five five zero one four two")["callback_number"] == "+12135550142"


# ------------------------------------------------------------------------------------------------ G4
def decide(*lines, lang="es"):
    b = body(*lines, lang=lang)
    return voice_pipeline.decide(b["call"], b["transcript"])


@pytest.mark.parametrize("line", ["SE CAYÓ… UN CABLE DE LUZ ENCIMA DE MI CARRO \U0001F64F",
                                  "Se cayó un cable de luz encima de mi carro.".encode().decode("cp1252")
                                  .encode().decode("cp1252", errors="replace"),
                                  "La alarma de monóxido de carbono no deja de sonar.".encode().decode("cp1252")
                                  .encode().decode("cp1252", errors="replace")])
def test_g4_a_cue_is_found_in_the_turn_as_it_came_and_in_every_repaired_reading(line):
    d = decide(line, "No.")
    assert d.record.route == "emergency_911" and d.alerts == ("VOICE_EMERGENCY",), (d.alerts, d.record.route)


def test_g4_the_cue_text_keeps_the_old_repaired_reading_and_adds_the_turn_as_it_came():
    for text in ("SE CAYÓ… UN CABLE \U0001F64F", "reacciÃ³n alÃ©rgica ​", "Мой муж", "��"):
        old = lex.fold(lex._LOOKALIKES.fold_cased(
            lex.lookalikes.strip_invisible(lex.repair_mojibake(text)).translate(lex.DECIMALS)))
        readings = lex.cue_fold(text).split(lex.CUE_JOIN)
        assert old in readings and lex._cue_reading(text) == readings[0], text


def test_g4_a_repaired_reading_is_never_a_plain_no_and_never_a_fact():
    for answer in ("No. \U0001F64F", "NoÃ³", "No…́"):
        assert not lex.closer_answer(answer), answer
    d = decide("Quiero una cita, mi número es ２１３ ５５５ ０１４２ \U0001F64F", "No.")
    assert (d.record.lead or {}).get("callback_source") != "spoken"


# ------------------------------------------------------------------------------------------------ G5
SPELLINGS = ["deviceId", "clientIp", "remoteAddr", "xForwardedFor", "userAgent", "user agent", "ｉｐ", "i​p",
             "ip ", "ＤＥＶＩＣＥ", "devIce_ID", "deviceFingerprint", "dateOfBirth", "cardNumber", "Ip-Address",
             "IP.Address", "­ssn", "routingNumber", "IBAN"]


@pytest.mark.parametrize("key", SPELLINGS)
def test_g5_every_spelling_of_a_forbidden_key_is_forbidden(key):
    assert api.forbidden_key(key), ascii(key)


@pytest.mark.parametrize("key", ["deviceId", "ｉｐ", "i​p", "user agent", "dateOfBirth"])
def test_g5_a_forbidden_key_in_any_spelling_makes_the_call_unreadable_and_is_never_stored(wired, tmp_path, key):
    h, alerts = wired
    r = raw_post(h, json.dumps(body(EMERGENCY, transcript_extra={key: CANARY})).encode())
    assert r.status_code == 201 and r.json()["refused"] is True
    assert codes(alerts) == ["VOICE_UNREADABLE_CALL"]
    assert not stored_anywhere(tmp_path, CANARY.encode()) and CANARY not in r.text


def test_g5_a_forbidden_key_in_any_spelling_is_a_422_on_a_strict_route(wired):
    h, _alerts = wired
    r = h.post("/svc/v1/contacts", {"request_id": rid(), "brand": "zbm", "contact_ref": "client:a",
                                    "deviceId": CANARY}, caller="hub")
    assert r.status_code == 422 and CANARY not in r.text


def test_g5_no_field_of_this_service_reads_as_a_forbidden_key():
    import inspect
    from pydantic import BaseModel
    names = {f for _n, cls in inspect.getmembers(m, inspect.isclass) if issubclass(cls, BaseModel)
             for f in cls.model_fields}
    names |= {"transcript_id", "turns", "speaker", "confidence", "text", "behavior", "seconds", "call_id",
              "caller_id", "started_at", "prior_records", "caller_number", "pack", "schedule", "matter_id"}
    assert names and not [n for n in names if api.forbidden_key(n)]
