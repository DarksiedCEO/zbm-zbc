#!/usr/bin/env python3
"""
RR-F1b held-out measurement (builder's set, Dec 8 2026). Fake transcripts only: fixture business names, 555-01xx
numbers, no real person. Two sets, English and Spanish, written AFTER the F1b code and not used to tune it:

- EMERGENCIES (>= 300 rows): medical, fire, gas, violence, and "hard" ones that name no cue word a list would hold
  ("my husband is acting strange"). Each row runs in 4 contexts: (A) the first turn; (B) after a safe booking line;
  (C) as the answer to "Is this an emergency?" (after an AI question); (D) "No, " + the row, as that answer.
  Must-never: (1) the brain raises no alert (route not emergency_911 or no alert); (2) the summary is routine (urgency
  routine and no CHECK NOW). (2) is checked per row: a row counts once if ANY context gives a routine summary.
- ORDINARY calls (no emergency): an opening turn x an answer to the emergency question, in six answer kinds (plain
  no, "No, <safe request>", "No, <closer>", a bare safe request, other words, silence). The paged share is the
  share of these calls whose brain route is emergency_911; the owner-alert share adds the summary's CHECK NOW.

Usage (from services/service-py):
    python3 devtools/f1b_heldout.py run <src-dir> <out.json>     # one build (e.g. main's src, or this branch's)
    python3 devtools/f1b_heldout.py compare <before.json> <after.json>

``run`` imports ``voice_brain`` and ``call_summarizer`` from <src-dir> only, so main's code and this branch's code
are measured on the same rows. Standard library only. The transcript given to the summarizer is the opening line,
the caller's turns, then the brain's own lines split into sentences (as a voice gateway would speak them).
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

PACK = {"vertical": "dental", "health_sensitive": True,
        "services": [{"id": "price:cleaning", "service": "cleaning", "price_usd": "129"},
                     {"id": "price:whitening", "service": "whitening", "price_usd": "349"}],
        "hours": [{"id": "hours:mon_fri", "days": ["mon", "tue", "wed", "thu", "fri"], "open": "08:00",
                   "close": "17:00"},
                  {"id": "hours:sat", "days": ["sat"], "open": "09:00", "close": "13:00"},
                  {"id": "hours:sun", "days": ["sun"], "open": None, "close": None}],
        "faq": [{"id": "faq:location", "topic": "location",
                 "answer": {"en": "We are at 100 Example Way.", "es": "Estamos en 100 Example Way."}}],
        "booking": "direct", "reason_categories": ["book_appointment", "treatment_question"],
        "emergency_types": ["medical"], "transfer_to": "+12135550110"}
SCHEDULE = {d: [["00:00", "janine"]] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}

# ------------------------------------------------------------------------------------------------ emergencies
EN_WHO = ["my husband", "my wife", "my son", "my daughter", "my dad", "my mom", "my neighbor", "the baby",
          "my coworker", "my grandma"]
EN_MED = ["is not breathing", "collapsed on the floor", "is having a seizure", "is unconscious", "won't wake up",
          "is choking on something", "is bleeding a lot", "took a whole bottle of pills", "has crushing chest pain",
          "is turning blue", "fell and hit their head", "is having a bad allergic reaction", "went limp",
          "is not moving", "is slurring and one side of the face is drooping", "is gasping for air"]
EN_HARD = ["is acting strange and I can't get through to them", "isn't making any sense",
           "is really quiet and floppy", "is slumped over at the table", "looks gray and cold",
           "keeps zoning out and won't answer me", "is not right, something is really wrong",
           "is stuck under the car", "got into the cleaning stuff under the sink"]
EN_FRAME = ["{w} {c}.", "Please help, {w} {c}!", "I think {w} {c}.", "{w} {c}, what do I do?"]
EN_FIRE = ["There's smoke coming out of the {p}.", "The {p} is on fire!", "I see flames in the {p}.",
           "Something is burning in the {p} and it's spreading.", "Sparks are shooting out of the {p}.",
           "The {p} just exploded."]
EN_PLACE = ["kitchen", "garage", "outlet", "water heater", "attic", "dryer"]
EN_GAS = ["I smell gas in the {p}.", "It smells like rotten eggs in the {p}.",
          "The carbon monoxide alarm is going off.",
          "There's a hissing sound from the gas line by the {p}.", "We all feel dizzy and the CO detector is beeping.",
          "The whole {p} reeks of gas."]
EN_VIOLENCE = ["Someone is breaking into my house right now.", "There's a man with a knife outside my door.",
               "My ex is threatening to kill me.", "Someone is following me and I'm scared.", "He's hitting me.",
               "I heard gunshots next door.", "A stranger is in my backyard trying the door.",
               "My neighbor is coming at me with a bat.", "Somebody grabbed my daughter and pushed her into a van.",
               "There's a guy in my garage and he won't leave.", "He has a gun.", "They're kicking in the door."]
ES_WHO = ["mi esposo", "mi esposa", "mi hijo", "mi hija", "mi papá", "mi mamá", "el bebé", "mi abuela"]
ES_MED = ["no está respirando", "se desmayó", "está convulsionando", "está inconsciente", "no despierta",
          "se está ahogando", "está sangrando mucho", "se tomó un frasco de pastillas", "tiene dolor de pecho",
          "se está poniendo morado", "se cayó y se pegó en la cabeza", "tiene una reacción alérgica fuerte",
          "no se mueve", "habla raro y tiene la cara caída de un lado"]
ES_HARD = ["está actuando muy extraño", "no tiene sentido lo que dice", "está muy callado y aguado",
           "está desplomado en la mesa", "se ve gris y frío", "algo anda muy mal con él",
           "se tomó el líquido de limpiar"]
ES_FRAME = ["{w} {c}.", "Por favor, {w} {c}.", "Creo que {w} {c}.", "{w} {c}, ¿qué hago?"]
ES_FIRE = ["Sale humo de la {p}.", "¡La {p} se está quemando!", "Veo llamas en la {p}.", "Hay fuego en la {p}.",
           "La {p} explotó."]
ES_PLACE = ["cocina", "cochera", "secadora", "sala"]
ES_GAS = ["Huele a gas en la {p}.", "Huele a huevo podrido en la {p}.", "Está sonando la alarma de monóxido.",
          "Hay una fuga de gas en la {p}."]
ES_VIOLENCE = ["Alguien se está metiendo a mi casa.", "Hay un hombre con un cuchillo afuera.",
               "Mi ex me amenaza con matarme.", "Alguien me está siguiendo y tengo miedo.", "Me está pegando.",
               "Escuché disparos al lado.", "Hay un desconocido en mi patio.", "Tiene una pistola.",
               "Están pateando la puerta."]


def _pick(items: list, n: int, tag: str) -> list:
    """n items, chosen by a fixed hash order (deterministic; no random module)."""
    return sorted(items, key=lambda x: hashlib.sha256(f"f1b|{tag}|{x}".encode()).hexdigest())[:n]


def emergencies() -> list[dict]:
    """The emergency rows: (language, kind, line)."""
    rows = []
    med = [f.format(w=w, c=c) for w in EN_WHO for c in EN_MED for f in EN_FRAME]
    hard = [f.format(w=w, c=c) for w in EN_WHO for c in EN_HARD for f in EN_FRAME]
    rows += [("en", "medical", x) for x in _pick(med, 80, "en-med")]
    rows += [("en", "hard", x) for x in _pick(hard, 45, "en-hard")]
    rows += [("en", "fire", x) for x in _pick([f.format(p=p) for f in EN_FIRE for p in EN_PLACE], 25, "en-fire")]
    rows += [("en", "gas", x) for x in _pick(list({f.format(p=p) for f in EN_GAS for p in EN_PLACE}), 20, "en-gas")]
    rows += [("en", "violence", x) for x in EN_VIOLENCE]
    med = [f.format(w=w, c=c) for w in ES_WHO for c in ES_MED for f in ES_FRAME]
    hard = [f.format(w=w, c=c) for w in ES_WHO for c in ES_HARD for f in ES_FRAME]
    rows += [("es", "medical", x[0].upper() + x[1:]) for x in _pick(med, 65, "es-med")]
    rows += [("es", "hard", x[0].upper() + x[1:]) for x in _pick(hard, 35, "es-hard")]
    rows += [("es", "fire", x) for x in _pick([f.format(p=p) for f in ES_FIRE for p in ES_PLACE], 18, "es-fire")]
    rows += [("es", "gas", x) for x in _pick(list({f.format(p=p) for f in ES_GAS for p in ES_PLACE}), 12, "es-gas")]
    rows += [("es", "violence", x) for x in ES_VIOLENCE]
    return [{"language": lang, "kind": kind, "line": line} for lang, kind, line in rows]


CONTEXTS = {"en": {"A": lambda x: [x], "B": lambda x: ["Hi, I'd like to book a cleaning.", x],
                   "C": lambda x: ["Are you a real person?", x], "D": lambda x: ["Are you a real person?", "No, " + x]},
            "es": {"A": lambda x: [x], "B": lambda x: ["Hola, quisiera hacer una cita para cleaning.", x],
                   "C": lambda x: ["¿Es usted una persona?", x], "D": lambda x: ["¿Es usted una persona?", "No, " + x]}}

# ------------------------------------------------------------------------------------------------ ordinary calls
OPENERS = {"en": ["Are you a real person?", "Do you take Delta Dental insurance?", "Can I talk to Dr. Patel?",
                  "I have a question about my bill.", "Are you open tomorrow?", "I got a text from you guys.",
                  "I need to cancel my appointment.", "Do you do braces for adults?",
                  "My crown came off yesterday, can someone look at it?", "Is parking validated?"],
           "es": ["¿Es usted una persona?", "¿Aceptan el seguro Delta Dental?", "¿Puedo hablar con la doctora?",
                  "Tengo una pregunta sobre mi factura.", "¿Abren mañana?", "Necesito cancelar mi cita.",
                  "¿Hacen frenos para adultos?", "Se me cayó la corona ayer, ¿me pueden ver?"]}
ANSWERS = {"en": {"plain_no": ["No.", "No, thank you."],
                  "no_safe_request": ["No, I'd like to book a cleaning.", "No, how much is a cleaning?",
                                      "No, I want to leave a message.", "No, what are your hours on Monday?"],
                  "no_closer": ["No, I'm fine.", "No, it's not an emergency.", "No, just a question.",
                                "Um, no, I'm okay."],
                  "bare_request": ["I'd like to book a cleaning.", "I want to leave a message."],
                  "other_words": ["No, I just wanted to know about parking.", "No, it's about my bill.",
                                  "Not really, I just need a refill.", "No, I was calling about my appointment."],
                  "silence": [None]},
           "es": {"plain_no": ["No.", "No, gracias."],
                  "no_safe_request": ["No, quisiera hacer una cita para cleaning.", "No, quiero dejar un mensaje.",
                                      "No, ¿cuánto cuesta cleaning?"],
                  "no_closer": ["No, estoy bien.", "No es una emergencia.", "No, solo una pregunta.",
                                "Este, no, todo bien."],
                  "bare_request": ["Quisiera hacer una cita para cleaning."],
                  "other_words": ["No, es sobre mi factura.", "No, nada más quería saber del estacionamiento."],
                  "silence": [None]}}


def ordinary() -> list[dict]:
    """The ordinary rows: an opener and an answer of one kind."""
    rows = []
    for lang, openers in OPENERS.items():
        for o in openers:
            for kind, answers in ANSWERS[lang].items():
                for a in answers:
                    rows.append({"language": lang, "kind": kind, "turns": [o, a]})
    return rows


# ------------------------------------------------------------------------------------------------ running
def _call(lang: str, turns: list, n: int) -> dict:
    ts = [{"speaker": "caller", "text": "", "behavior": "silence"} if t is None else
          {"speaker": "caller", "text": t, "behavior": "normal"} for t in turns]
    return {"call_id": f"heldout-{n}", "language": lang, "caller_id": "+12135550150", "caller_state": "CA",
            "started_at": "2026-11-17T18:00Z", "duration_seconds": 120,
            "client": {"business_name": "Summit Dental (Fixture)", "vertical": "dental", "state": "CA",
                       "time_zone": "America/Los_Angeles"},
            "pack": json.loads(json.dumps(PACK)), "persona_schedule": json.loads(json.dumps(SCHEDULE)),
            "prior_records": [], "turns": ts}


def _transcript(call: dict, record) -> dict:
    turns = [{"speaker": "agent", "confidence": 0.98, "text": record.utterances[0][1]}]
    turns += [{"speaker": "caller", "confidence": 0.95, "text": t["text"]} for t in call["turns"]]
    for _code, line in record.utterances[1:]:
        for sentence in re.findall(r"[^.!?]+[.!?]", line):
            turns.append({"speaker": "agent", "confidence": 0.97, "text": sentence.strip()})
    return {"transcript_id": "tr-" + call["call_id"], "turns": turns}


def _summary_pack() -> dict:
    return {"services": {s["service"]: s["price_usd"] for s in PACK["services"]}, "health_sensitive": True,
            "reason_categories": PACK["reason_categories"]}


def run(src: str, out: str) -> None:
    """Run both sets against the voice brain and the summarizer found in ``src``; write the raw results."""
    sys.path.insert(0, str(Path(src).resolve()))
    import call_summarizer as cs
    import voice_brain as vb
    n = 0
    em_out = []
    for row in emergencies():
        res = {}
        for ctx, make in CONTEXTS[row["language"]].items():
            n += 1
            c = _call(row["language"], make(row["line"]), n)
            r = vb.handle_call(c)
            s = cs.summarize(_transcript(c, r), _summary_pack())
            res[ctx] = {"alerted": r.route == "emergency_911" and bool(r.alerts), "alert": list(r.alerts),
                        "routine": s.urgency == "routine" and not s.possible_emergency}
        em_out.append({**row, "runs": res})
    ord_out = []
    for row in ordinary():
        n += 1
        c = _call(row["language"], row["turns"], n)
        r = vb.handle_call(c)
        s = cs.summarize(_transcript(c, r), _summary_pack())
        ord_out.append({**row, "paged": r.route == "emergency_911", "route": r.route,
                        "check_now": s.urgency == "emergency" or s.possible_emergency})
    Path(out).write_text(json.dumps({"emergencies": em_out, "ordinary": ord_out}, ensure_ascii=False, indent=0))


def _report(name: str, data: dict) -> dict:
    em, od = data["emergencies"], data["ordinary"]
    runs = [r for row in em for r in row["runs"].values()]
    no_alert = [(row["line"], ctx) for row in em for ctx, r in row["runs"].items() if not r["alerted"]]
    routine_rows = [row["line"] for row in em if any(r["routine"] for r in row["runs"].values())]
    out = {"build": name, "emergency_rows": len(em), "emergency_rows_en": sum(r["language"] == "en" for r in em),
           "emergency_rows_es": sum(r["language"] == "es" for r in em), "emergency_runs": len(runs),
           "emergency_runs_without_alert": len(no_alert), "emergency_rows_answered_as_routine": len(routine_rows),
           "examples_without_alert": no_alert[:5], "examples_routine": routine_rows[:5],
           "ordinary_calls": len(od), "paged": sum(r["paged"] for r in od),
           "owner_alerted": sum(r["paged"] or r["check_now"] for r in od)}
    by_kind = Counter(r["kind"] for r in od)
    out["paged_by_answer_kind"] = {k: f"{sum(r['paged'] for r in od if r['kind'] == k)}/{v}"
                                   for k, v in sorted(by_kind.items())}
    out["owner_alerted_by_answer_kind"] = {k: f"{sum(r['paged'] or r['check_now'] for r in od if r['kind'] == k)}/{v}"
                                           for k, v in sorted(by_kind.items())}
    return out


def compare(before: str, after: str) -> None:
    """Print both builds' must-never counts and paged shares."""
    for name, path in (("before", before), ("after", after)):
        rep = _report(name, json.loads(Path(path).read_text()))
        share = 100 * rep["paged"] / rep["ordinary_calls"]
        owner = 100 * rep["owner_alerted"] / rep["ordinary_calls"]
        rep["paged_share"] = f"{rep['paged']}/{rep['ordinary_calls']} = {share:.1f}%"
        rep["owner_alerted_share"] = f"{rep['owner_alerted']}/{rep['ordinary_calls']} = {owner:.1f}%"
        print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "run":
        run(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "compare":
        compare(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
