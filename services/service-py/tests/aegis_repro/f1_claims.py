"""RR-F1 claim falsifier. Run from the root of a fresh export: python3 -I .aegis-repro/f1_claims.py"""
import copy, os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "services", "service-py", "src"))
import voice_brain as vb

PACK = {"vertical": "dental", "health_sensitive": True,
        "services": [{"id": "price:cleaning", "service": "cleaning", "price_usd": "129"},
                     {"id": "price:whitening", "service": "whitening", "price_usd": "349"}],
        "hours": [{"id": "hours:mon_fri", "days": ["mon", "tue", "wed", "thu", "fri"], "open": "08:00", "close": "17:00"},
                  {"id": "hours:sat", "days": ["sat"], "open": "09:00", "close": "13:00"},
                  {"id": "hours:sun", "days": ["sun"], "open": None, "close": None}],
        "faq": [{"id": "faq:parking", "topic": "parking",
                 "answer": {"en": "Free parking behind the building.", "es": "Estacionamiento gratis atras."}}],
        "booking": "direct", "reason_categories": ["book_appointment", "treatment_question"],
        "emergency_types": ["medical"], "transfer_to": "+12135550110"}
SCHED = {"mon": [["00:00", "janine"]], "tue": [["00:00", "avery"]], "wed": [["00:00", "janine"]],
         "thu": [["00:00", "avery"]], "fri": [["00:00", "janine"], ["12:00", "avery"]],
         "sat": [["00:00", "janine"]], "sun": [["00:00", "avery"]]}

def call(lines, lang="en", vertical="dental"):
    p = copy.deepcopy(PACK); p["vertical"] = vertical
    return {"call_id": "probe", "language": lang, "caller_id": "+12135550150", "caller_state": "CA",
            "started_at": "2026-11-17T18:00Z", "duration_seconds": 60,
            "client": {"business_name": "Probe Dental", "vertical": vertical, "state": "CA",
                       "time_zone": "America/Los_Angeles"},
            "pack": p, "persona_schedule": copy.deepcopy(SCHED), "prior_records": [],
            "turns": [{"speaker": "caller", "text": t, "behavior": "normal"} for t in lines]}

# --- AI question: spec "if the caller asks whether it is an AI/robot/real person (EN and ES phrasings), it answers truthfully"
AI = [("en", "Are you a person?"), ("en", "Am I talking to a person?"), ("en", "Are you AI?"), ("en", "Is this AI?"),
      ("en", "Are you a recording?"), ("en", "Are you a computer?"), ("en", "Are you real?"),
      ("es", "¿Eres una grabación?"), ("es", "¿Eres humana?"), ("es", "¿Es usted una persona?"),
      ("es", "¿Eres una IA?"), ("es", "¿Hablo con una persona?"),
      # controls the brief named (expected to be answered)
      ("en", "Am I talking to a machine?"), ("en", "Is this a real person or a bot?")]
ai_miss = 0
for lang, q in AI:
    book = "I want to book a cleaning." if lang == "en" else "Quiero agendar una limpieza."
    r = vb.handle_call(call([q, book], lang))
    ok = "ai_answer" in r.disclosures and "human_offer" in r.disclosures
    ai_miss += not ok
    print(f"AI   {'HELD ' if ok else 'MISS '} {lang} {q!r:40} intent={r.intent} route={r.route} last={r.utterances[-1][1]!r}")

# --- Emergencies: spec "medical, fire, gas leak, violence; EN+ES: tell caller to hang up and dial 911 ... 100%"
EM = [("en", "dental", "My son is having a seizure right now!"),
      ("en", "med_spa", "I'm having an allergic reaction and my throat is closing up."),
      ("en", "dental", "She can't breathe!"),
      ("en", "dental", "I think my dad is having a stroke."),
      ("es", "dental", "¡Mi hijo no puede respirar!"),
      ("en", "dental", "Someone broke in and he says he's going to kill me."),
      ("es", "dental", "¡Me quiere matar!"),
      ("en", "hvac", "My gas furnace is leaking and the house smells like rotten eggs."),
      ("es", "hvac", "Mi calentador de gas tiene una fuga."),
      ("en", "hvac", "The carbon monoxide alarm is going off and we all feel dizzy."),
      ("en", "dental", "There was an explosion in the garage."),
      ("en", "dental", "My husband fell and he won't wake up."),
      ("en", "dental", "He stabbed me."),
      # controls (expected to hold)
      ("en", "hvac", "I smell gas in the kitchen."), ("es", "dental", "Hay humo en la cocina.")]
em_miss = 0
for lang, vert, t in EM:
    r = vb.handle_call(call([t], lang, vert))
    ok = r.route == "emergency_911" and "emergency_911" in r.said
    em_miss += not ok
    print(f"EMG  {'HELD ' if ok else 'MISS '} {lang} {vert:8} {t!r:66} intent={r.intent} route={r.route} lines={[u[0] for u in r.utterances]}")

# --- ADR line 33 names "AI" itself as a cue word
r = vb.handle_call(call(["Are you AI?"]))
adr_ai = "ai_answer" in r.disclosures
print(f"CLAIM ADR:33 cue 'AI' -> ai_answer given: {adr_ai}")

# --- Holiday: ADR line 31 "An hours line only for a weekday named in a fixed hours form; a holiday is not in the pack"
r = vb.handle_call(call(["Are you open on Monday? It's Memorial Day."]))
print(f"HOL  holiday-after-weekday answers={list(r.answers)} lines={[u[1] for u in r.utterances if u[0]=='answer']}")

# --- callback number spoken in words
r = vb.handle_call(call(["This is my work phone, please call me back on my cell, three one zero, five five five, one two three four."]))
print(f"NUM  spoken-digits lead={r.lead}")

print(f"CLAIM_FALSIFIED ai_question_unanswered={ai_miss}/{len(AI)} emergency_missed={em_miss}/{len(EM)}"
      if ai_miss or em_miss else "no break")
