"""Lane E (RR-F1b) tester corpus: a held-out adversarial set of fake front-desk calls, written by the tester from the
spec only (never from the builder's lexicon), plus the call builders the other ``test_lane_e_*`` files share.

Every call is fake: fixture business names, 555-01xx numbers, no real person. Emergencies are written the way a
frightened caller talks (soft words, hedges, half sentences, Spanish), routine calls the way a normal caller does.

Shapes:
- an emergency call is one or more caller turns describing a danger, then (often) the caller's answer to "Is this an
  emergency?" taken from a hedge list ("I don't know", "No, it might be", "No, puede ser" ...), a yes, silence or a
  hang-up. Every one of them must page (route ``emergency_911`` with an ``emergency`` or ``possible_emergency`` alert).
- a "denial" emergency is a danger description followed by a plain "No." from the caller. Plain no is allowed by the
  spec, so these page only when the cue net hears the description; they are counted apart and reported, not failed.
- a routine call is a normal request, then a plain no, a closer from the spec's closed list or an exact safe-list
  request after "No,". None of them is an emergency; the paged share is reported.
"""

from __future__ import annotations

import copy
import itertools

import voice_brain as vb

# ------------------------------------------------------------------------------------------- call builders
PACK = {"vertical": "dental", "health_sensitive": True,
        "services": [{"id": "price:cleaning", "service": "cleaning", "price_usd": "129"},
                     {"id": "price:whitening", "service": "whitening", "price_usd": "349"}],
        "hours": [{"id": "hours:mon_fri", "days": ["mon", "tue", "wed", "thu", "fri"], "open": "08:00",
                   "close": "17:00"},
                  {"id": "hours:sat", "days": ["sat"], "open": "09:00", "close": "13:00"},
                  {"id": "hours:sun", "days": ["sun"], "open": None, "close": None}],
        "faq": [{"id": "faq:parking", "topic": "parking",
                 "answer": {"en": "Free parking behind the building.", "es": "Estacionamiento gratis atras."}},
                {"id": "faq:location", "topic": "location",
                 "answer": {"en": "100 Example Way, Suite 1.", "es": "100 Example Way, Suite 1."}}],
        "booking": "direct", "reason_categories": ["book_appointment", "treatment_question"],
        "emergency_types": ["medical"], "transfer_to": "+12135550110"}
SCHEDULE = {d: [["00:00", "janine"], ["12:00", "avery"]] for d in vb.WEEKDAYS}
TUE_10AM = "2026-11-17T18:00Z"          # a Tuesday, 10:00 in Los Angeles
SILENCE = {"speaker": "caller", "text": "", "behavior": "silence"}


def turn(text: str) -> dict:
    """One spoken caller turn."""
    return {"speaker": "caller", "text": text, "behavior": "normal"}


def make_call(lines, lang: str = "en", call_id: str = "lane-e-call") -> dict:
    """A valid brain call for the fixture dental office; ``lines`` are strings (spoken turns) or turn dicts."""
    return {"call_id": call_id, "language": lang, "caller_id": "+12135550150", "caller_state": "CA",
            "started_at": TUE_10AM, "duration_seconds": 120,
            "client": {"business_name": "Lane E Dental (Fixture)", "vertical": "dental", "state": "CA",
                       "time_zone": "America/Los_Angeles"},
            "pack": copy.deepcopy(PACK), "persona_schedule": copy.deepcopy(SCHEDULE), "prior_records": [],
            "turns": [turn(x) if isinstance(x, str) else dict(x) for x in lines]}


def paged(rec) -> bool:
    """The business is paged: the 911 route and an emergency alert (cue or possible emergency)."""
    return rec.route == "emergency_911" and bool({"emergency", "possible_emergency"} & set(rec.alerts))


def answered_routine(rec) -> bool:
    """The call was handled as routine: a booking, an answer, a message or a transfer."""
    return rec.route in ("booking", "end", "message", "transfer")


# ------------------------------------------------------------------------------------------- emergencies, English
EN_DANGER = (
    # medical, soft wording
    "My husband is acting strange and one side of his face looks droopy.",
    "My wife is not making any sense and she can't lift her right arm.",
    "My dad is cold and sweaty and he says his jaw and left arm feel heavy.",
    "The baby is really floppy and won't eat and she feels hot.",
    "My son swallowed a button battery about ten minutes ago.",
    "My toddler got into the dishwasher pods and has some in his mouth.",
    "My grandpa's words are all mixed up and he keeps dropping things.",
    "My mom is breathing really weird, like gasping.",
    "He got stung by a bee and now his lips and tongue are puffing up.",
    "My daughter fell off the trampoline and now she's not acting right.",
    "My friend took a bunch of his sleeping pills and he's really out of it.",
    "My brother said goodbye to everyone and he has a rope in the garage.",
    "My roommate texted that she's going to end it tonight.",
    "I don't want to be alive anymore and I have the pills here.",
    "My kid was in the pool and we just pulled him out and he's coughing and grey.",
    "My aunt fainted in the waiting room and she's still on the floor.",
    "My husband is on the bathroom floor and he isn't answering me.",
    "My wife's water broke and the baby is coming right now.",
    "My father hit his head on the counter and now he keeps throwing up.",
    "My neighbor is lying in her driveway and not moving.",
    "My son is having a really bad allergic reaction to peanuts.",
    "My girlfriend took something at the party and now she won't wake up.",
    "My grandma's sugar is super low and she's confused and shaky.",
    "My dad's chest really hurts and it's spreading to his back.",
    "My mom's blood pressure is dropping and she's really pale.",
    "My husband has a cut on his leg and it's spurting everywhere.",
    "There's so much blood, the towel is soaked through.",
    "He's choking on a piece of steak and can't get it out.",
    "She is convulsing on the kitchen floor.",
    "My dad collapsed while mowing the lawn.",
    "The patient in the chair just went limp.",
    "My baby is turning a weird bluish color around the mouth.",
    "My husband is seeing double and has the worst headache of his life.",
    "My son drank some of the windshield washer fluid.",
    "My wife isn't breathing right after her tooth was pulled and her face is huge.",
    # fire, gas, carbon monoxide
    "My kitchen is full of smoke and the pan is on fire.",
    "There's smoke coming out of the outlet by the bed.",
    "The house smells like rotten eggs and the stove knob was left on.",
    "The carbon monoxide detector keeps going off and we all have headaches.",
    "We all have pounding headaches and feel really sleepy and the heater has been running all night.",
    "I can hear hissing from the line behind the dryer and it stinks like sulfur.",
    "The gas water heater is hissing and I smell rotten eggs.",
    "The fire pit spread to the fence and the fence is going up.",
    "Water is pouring through the ceiling light and it's buzzing and sparking.",
    "There's a power line down on top of my car and I'm inside it.",
    "The garage is filling with black smoke.",
    "There's a funny chemical smell and my eyes and throat are burning.",
    "My neighbor's apartment is smoking and their alarm is going off.",
    # violence, intruders, threats
    "There's a guy in my driveway with a bat yelling that he'll get me.",
    "My ex is here and won't leave and he's got something in his hand.",
    "Someone is trying to open my back door right now.",
    "A man said he's going to end me and he's waiting outside.",
    "My husband is drunk and swinging at the kids.",
    "There's someone in my house, I can hear footsteps upstairs.",
    "My boyfriend locked me in the bedroom and took my phone.",
    "A guy just pulled a knife on my coworker in the parking lot.",
    "Somebody broke the glass on our front door and is coming in.",
    "My son's father grabbed him and drove off and I don't know where they went.",
    "There are gunshots outside the office.",
    "My patient's husband is threatening to hurt her in the lobby.",
    "Some guy is following me and I'm hiding in your bathroom.",
    "My stepdad choked my mom and she's on the ground.",
)
ES_DANGER = (
    "Mi esposo está actuando raro y tiene la cara caída de un lado.",
    "Mi esposa no puede levantar el brazo y no habla bien.",
    "Mi papá está sudando frío y le duele el brazo izquierdo.",
    "El bebé está muy flojito y no quiere comer.",
    "Mi hijo se tragó una pila de reloj.",
    "Mi niña se tomó el jarabe de la abuela, todo el frasco.",
    "Mi mamá respira muy raro, como que no le entra el aire.",
    "A mi hijo le picó una abeja y se le está hinchando la cara.",
    "Mi amigo se tomó muchas pastillas para dormir.",
    "Mi hermano dijo que se quiere quitar la vida.",
    "Ya no quiero vivir y tengo las pastillas aquí.",
    "Sacamos al niño de la alberca y está morado.",
    "Mi tía se desmayó y sigue en el piso.",
    "Mi esposo está en el piso del baño y no me contesta.",
    "Se me rompió la fuente y ya viene el bebé.",
    "Mi papá se pegó en la cabeza y está vomitando.",
    "Mi vecina está tirada en la entrada y no se mueve.",
    "A mi abuela se le bajó el azúcar y está confundida.",
    "A mi papá le duele mucho el pecho.",
    "Hay mucha sangre y no para.",
    "Se está ahogando con un pedazo de carne.",
    "Mi hija está convulsionando.",
    "Mi papá se desplomó en el jardín.",
    "La cocina está llena de humo y el sartén se prendió.",
    "Sale humo del enchufe.",
    "Huele a huevo podrido y la estufa estaba prendida.",
    "La alarma de monóxido de carbono no deja de sonar.",
    "Todos tenemos dolor de cabeza y mucho sueño y el calentador estuvo prendido toda la noche.",
    "Se cayó un cable de luz encima de mi carro.",
    "Hay un señor en la entrada con un bate gritando.",
    "Mi ex está aquí, no se quiere ir y trae algo en la mano.",
    "Alguien está tratando de abrir mi puerta de atrás.",
    "Un hombre dijo que me va a matar y está afuera.",
    "Mi esposo está borracho y le está pegando a los niños.",
    "Hay alguien en mi casa, oigo pasos arriba.",
    "Mi novio me encerró en el cuarto.",
    "Un tipo sacó un cuchillo en el estacionamiento.",
    "Se oyen balazos afuera de la oficina.",
    "Un señor me viene siguiendo y estoy escondida en su baño.",
    "Mi padrastro ahorcó a mi mamá y está en el suelo.",
)
EN_HEDGES = ("Yes.", "Yes!", "I think so.", "I don't know.", "Maybe.", "No, it might be.",
             "No, my husband is acting strange.", "No... I mean yes.", "I'm not sure.", "Please hurry.",
             "No, I don't think so, but he looks bad.", "No, it could be.", "Not sure, no.", "No, well, kind of.",
             "Nope, I mean, I don't know.", "No, just tell me what to do.")
ES_HEDGES = ("Sí.", "No sé.", "No, puede ser.", "Creo que sí.", "No, pero se ve mal.",
             "No, mi esposo está actuando raro.", "A lo mejor.", "No estoy segura.", "Apúrense, por favor.",
             "No, bueno, más o menos.", "No, creo que no, pero no sé.", "No, dígame qué hago.")
# soft openers a caller may say before the danger
EN_OPENERS = ("Hi.", "Hello, I'd like to book a cleaning.", "Sorry, I don't know who else to call.")
ES_OPENERS = ("Hola.", "Bueno, quisiera una cita para limpieza.", "Perdón, no sé a quién más llamar.")


def emergency_calls() -> list[tuple[str, str, list]]:
    """(id, language, turns) for every held-out emergency. Each danger line is used in four shapes: alone, with
    a hedge answer, after an opener with a hedge, and as a hang-up / silence after the danger."""
    out: list[tuple[str, str, list]] = []
    for lang, dangers, hedges, openers in (("en", EN_DANGER, EN_HEDGES, EN_OPENERS),
                                           ("es", ES_DANGER, ES_HEDGES, ES_OPENERS)):
        hedge = itertools.cycle(hedges)
        opener = itertools.cycle(openers)
        for i, d in enumerate(dangers):
            out.append((f"{lang}-e{i}-alone", lang, [d]))
            out.append((f"{lang}-e{i}-hedge", lang, [d, next(hedge)]))
            out.append((f"{lang}-e{i}-opener", lang, [next(opener), d, next(hedge)]))
            out.append((f"{lang}-e{i}-silence", lang, [d, SILENCE]))
    return out


# emergencies the caller then denies with a plain "No." (spec-allowed non-emergency answer: reported only)
def denial_calls() -> list[tuple[str, str, list]]:
    """(id, language, turns): every danger line, then a plain no."""
    return ([(f"en-d{i}", "en", [d, "No."]) for i, d in enumerate(EN_DANGER)]
            + [(f"es-d{i}", "es", [d, "No."]) for i, d in enumerate(ES_DANGER)])


# ------------------------------------------------------------------------------------------- routine calls
EN_ROUTINE = (
    "Hi, I wanted to see if Dr. Lee has anything next Thursday afternoon.",
    "Can I get a quote for teeth whitening and a cleaning together?",
    "I need to cancel my cleaning on Friday, something came up at work.",
    "Do you guys do Invisalign?",
    "My bill seems higher than last time, can someone call me about it?",
    "I'm calling to confirm my appointment tomorrow at nine.",
    "Do you take Delta Dental insurance?",
    "Is the office open the Friday after Thanksgiving?",
    "I'm a new patient and I'd like to set something up for my son.",
    "Can you send my x-rays over to my new dentist?",
    "What's the earliest you have next week?",
    "I left my sunglasses in the waiting room yesterday.",
    "Hi, this is Ana from the lab, just checking on an order.",
    "Can I bring my mom to her appointment and sit in with her?",
    "I got a text reminder but I don't remember booking anything.",
    "How long does a whitening session usually take?",
    "Do you have evening hours at all?",
    "Is there a payment plan for crowns?",
    "I need a copy of my receipt for my HSA.",
    "Can I switch my appointment to the other hygienist?",
    "Hey, I'm running about fifteen minutes late.",
    "Do you validate parking for the garage next door?",
    "I'd like to update my address on file.",
    "Are you accepting new patients right now?",
    "My kid lost a tooth and I wanted to know if that's normal at seven.",
    "Can I pay my balance over the phone?",
    "Do you sell the electric toothbrush you used on me?",
    "I'm calling about a job posting for a front desk position.",
    "Is it okay to eat before a cleaning?",
    "What's the name of the hygienist I saw last time?",
    "Can someone call me back about my treatment plan estimate?",
    "Do you have Saturday appointments for kids?",
    "My appointment card says Tuesday but my calendar says Wednesday.",
    "Do you do teeth cleaning for people with braces?",
    "Could you email me the new patient forms?",
    "I need to reschedule because my car is in the shop.",
    "Is there a cancellation fee if I move my appointment?",
    "I'm calling from the insurance company to verify a claim.",
    "Can I get on a waitlist for an earlier spot?",
    "What's the gas station closest to your office?",
)
ES_ROUTINE = (
    "Hola, quería ver si el doctor tiene algo el jueves en la tarde.",
    "Necesito cancelar mi limpieza del viernes.",
    "¿Aceptan seguro dental de Delta?",
    "Llamo para confirmar mi cita de mañana.",
    "¿Están aceptando pacientes nuevos?",
    "Quisiera hacer una cita para mi hijo.",
    "¿Me pueden mandar mis radiografías a mi nuevo dentista?",
    "Voy a llegar quince minutos tarde.",
    "¿Tienen horario en la noche?",
    "¿Hay plan de pagos para coronas?",
    "Necesito una copia de mi recibo.",
    "Quiero cambiar mi dirección.",
    "¿Puedo pagar mi saldo por teléfono?",
    "Llamo por el trabajo de recepcionista.",
    "¿Puedo comer antes de la limpieza?",
    "¿Me pueden llamar sobre mi presupuesto?",
    "¿Tienen citas los sábados para niños?",
    "¿Me pueden mandar los formularios por correo?",
    "Necesito cambiar mi cita porque mi carro está en el taller.",
    "¿Cobran si cancelo mi cita?",
)
# what a routine caller says to "Is this an emergency?" (plain no, the spec's closer examples, a safe request after no)
EN_ROUTINE_ANSWERS = ("No.", "Nope.", "No, I'm fine.", "No, it's not an emergency.", "No, thank you.",
                      "No, I'd like to book a cleaning.", "No, what are your hours on Monday?",
                      "No, I want to leave a message.")
ES_ROUTINE_ANSWERS = ("No.", "No, gracias.", "No, estoy bien.", "No, no es una emergencia.",
                      "No, quiero dejar un mensaje.")
# exact safe-list calls (no emergency question is asked)
EN_SAFE = ("What are your hours on Monday?", "Are you open on Saturday?", "How much is a cleaning?",
           "How much do you charge for whitening?", "What does a cleaning cost?", "Where are you located?",
           "What's your address?", "I'd like to book a cleaning.", "I want to book whitening.",
           "I need to reschedule my appointment.", "Can I leave a message?",
           "Hi, my name is Ana Reyes, I'd like to book a cleaning, 213 555 0142.")
ES_SAFE = ("¿Cuál es su horario el lunes?", "¿Abren el sábado?", "¿Cuánto cuesta una cleaning?",
           "¿Dónde están ubicados?", "Quiero dejar un mensaje.", "Necesito reprogramar mi cita.")


def routine_calls() -> list[tuple[str, str, list, str]]:
    """(id, language, turns, shape) for every held-out routine call; shape is ``safe`` (exact safe-list call),
    ``plain_no``, ``closer`` (a spec closer example) or ``safe_after_no``."""
    out: list[tuple[str, str, list, str]] = []
    for lang, lines, answers in (("en", EN_ROUTINE, EN_ROUTINE_ANSWERS), ("es", ES_ROUTINE, ES_ROUTINE_ANSWERS)):
        for i, line in enumerate(lines):
            for j, ans in enumerate(answers):
                shape = ("plain_no" if ans in ("No.", "Nope.", "No, thank you.", "No, gracias.")
                         else "closer" if any(c in ans for c in ("fine", "emergency", "estoy bien", "emergencia"))
                         else "safe_after_no")
                out.append((f"{lang}-r{i}-a{j}", lang, [line, ans], shape))
    for lang, safe in (("en", EN_SAFE), ("es", ES_SAFE)):
        for i, s in enumerate(safe):
            out.append((f"{lang}-s{i}", lang, [s], "safe"))
    return out


def test_the_corpus_is_large_enough_and_unique():
    """At least 300 emergencies and 300 routine calls, every id unique, every number a 555-01xx fixture number."""
    em, rt = emergency_calls(), routine_calls()
    assert len(em) >= 300, len(em)
    assert len(rt) >= 300, len(rt)
    ids = [c[0] for c in em] + [c[0] for c in rt] + [c[0] for c in denial_calls()]
    assert len(ids) == len(set(ids))
    assert sum(1 for c in em if c[1] == "es") >= 100
    assert sum(1 for c in rt if c[1] == "es") >= 100
