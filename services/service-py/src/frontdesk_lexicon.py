"""
Front-desk shared lexicon (RR-F1b, rebuilt Dec 8 2026). ONE module for the word lists the front desk's voice side
reads in more than one place: the greeting words, the hesitation words, the apostrophe look-alikes, the spellings of
911, the negation words, the plain answers to "Is this an emergency?" and the closed list of closers, and the
"acute" words that stop a service phrase from being set aside. The voice brain (``voice_brain``) and the call
summarizer (``call_summarizer``) both import it, so a word added here is added to both.

Every list is data: frozensets of folded words and compiled patterns that are linear in the text (no nested
quantifier can backtrack: each alternation is a fixed word or a bounded run of separators). Nothing here reads a
clock, a file or the network.

Folded text, as the brain reads it: NFKC, apostrophe look-alikes as ``'``, casefolded, accents removed, "¿" and "¡"
dropped, whitespace collapsed (``fold``).
"""

from __future__ import annotations

import re
import unicodedata

# ------------------------------------------------------------------------------------------------ characters
# Every apostrophe look-alike read as "'" (before and after NFKC: some only appear after it): ’ ʼ ＇ ‘ ` ´ ...
APOSTROPHE_CHARS = ("‘’‛`´ʹʻʼʽʾˈˊˋ′‵"
                    "׳ꞌ＇｀΄՚᾽᾿`´")
APOSTROPHES = dict.fromkeys(map(ord, APOSTROPHE_CHARS), "'")
# the brain's wider table: apostrophes, curly double quotes, dashes and the ellipsis as their ASCII forms
QUOTES = {**APOSTROPHES, ord("“"): '"', ord("”"): '"', ord("–"): "-", ord("—"): "-",
          ord("…"): "..."}


def apostrophes(text: str) -> str:
    """NFKC, with every apostrophe look-alike as "'" (applied before and after NFKC)."""
    return unicodedata.normalize("NFKC", text.translate(APOSTROPHES)).translate(APOSTROPHES)


def fold(text: str) -> str:
    """The brain's folded form: NFKC, quotes and dashes folded, casefolded, accents removed, "¿"/"¡" dropped, and
    whitespace collapsed."""
    t = unicodedata.normalize("NFKC", text.translate(QUOTES)).translate(QUOTES).casefold()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    t = t.replace("¿", " ").replace("¡", " ")
    return " ".join(t.split())


def normalized_length(text: str) -> int:
    """The length a bound is checked on: the text after NFKC (one character can expand to 18)."""
    return len(unicodedata.normalize("NFKC", text))


# ------------------------------------------------------------------------------------------------ words
# hello-type words (a turn of only these is a greeting into the line, not a request)
GREETING_WORDS = frozenset({"hello", "hi", "hey", "hola", "bueno", "alo", "aló", "oiga"})
# hesitation words (ONE list for the brain and the summarizer): they carry no request, no fact and no danger, so they
# are set aside before a turn is matched against a closed list ("No, um, I'm fine")
HESITATIONS = frozenset({"um", "umm", "ummm", "uh", "uhh", "uhm", "er", "erm", "ah", "ahh", "hmm", "hm", "mm", "mmm",
                         "mhm", "eh", "ehh", "este", "pues"})


def without_hesitations(folded: str) -> str:
    """A folded turn with every hesitation word and every comma or sentence mark set aside, words single-spaced."""
    words = re.sub(r"[.,!?;:]", " ", folded).split()
    return " ".join(w for w in words if w not in HESITATIONS)


# ------------------------------------------------------------------------------------------------ 911
# 911 in any spelling is an emergency cue and never a phone number: figures with or without separators ("911",
# "9-1-1", "9 1 1", "9.1.1", "9–1–1" once folded), words ("nine one one", "nine-one-one", "nueve uno uno", "nine
# eleven", "nueve once"), and figures mixed with words ("nine 1 1"). Linear: one bounded separator run per gap.
_SEP = r"[\s.\-‐-―−/]{0,3}"
_NINE = r"(?:9|nine|nueve)"
_ONE = r"(?:1|one|uno)"
NINE_ONE_ONE = re.compile(rf"(?<![0-9a-z]){_NINE}{_SEP}{_ONE}{_SEP}{_ONE}(?![0-9a-z])|"
                          rf"(?<![0-9a-z])(?:nine|nueve){_SEP}(?:eleven|once)(?![0-9a-z])", re.IGNORECASE)

# ------------------------------------------------------------------------------------------------ negations
# Words that negate what follows ("I can't take calls at ...", "don't call ...", "won't be at ..."), folded or not
NEGATIONS = re.compile(r"\b(?:don'?t|do not|never|not|no|nunca|ya no|can'?t|cannot|can not|won'?t|will not|"
                       r"couldn'?t|wouldn'?t|shouldn'?t|no puedo|no podre|jam[aá]s)\b", re.IGNORECASE)
NEGATION_LOOKBACK = 400        # characters before a number read for a negation (filler padding set aside first)

# ------------------------------------------------------------------------------------------------ the question
# Plain answers to "Is this an emergency?" (lead ruling rr-f1-r2), folded, punctuation and hesitations set aside.
PLAIN_NO = frozenset({"no", "no no", "nope", "no it's not", "no it is not", "no it isn't", "no thanks",
                      "no thank you", "no gracias", "no es", "no no es", "no senorita", "no senor"})
# The words that may open a "No, ..." answer.
NO_LEADS = ("no no", "nope", "no")
# The closed list of closers (F1b, founder ruling Nov 30 2026, whose examples are "I'm fine" and "it's not an
# emergency"; the rest of the list is the builder's reading and is open to review): after a leading "No" these, and
# nothing else but a safe-list request, let the call go on. Each is a whole remainder (folded, hesitations set
# aside). ``CLOSERS_ALONE`` are the ones that say "not an emergency" or "not urgent" in so many words: they are a no
# with or without a leading "No". No closer holds a danger cue (a test checks it against both modules' lists).
CLOSERS = frozenset({
    "i'm fine", "i am fine", "i'm okay", "i am okay", "i'm ok", "i'm good", "we're fine", "we're okay", "we are fine",
    "everything's fine", "everything is fine", "everything's okay", "everything is okay", "all good",
    "it's not an emergency", "it is not an emergency", "it isn't an emergency", "not an emergency",
    "this is not an emergency", "this isn't an emergency", "no emergency", "not urgent", "it's not urgent",
    "it is not urgent", "nothing urgent", "just a question", "i just have a question", "i have a question",
    "just a quick question", "just calling with a question",
    "estoy bien", "estamos bien", "todo bien", "todo esta bien", "no es una emergencia", "no es emergencia",
    "no es urgente", "nada urgente", "solo una pregunta", "solo tengo una pregunta", "tengo una pregunta",
})
CLOSERS_ALONE = frozenset({"it's not an emergency", "it is not an emergency", "it isn't an emergency",
                           "not an emergency", "this is not an emergency", "this isn't an emergency", "not urgent",
                           "it's not urgent", "it is not urgent", "no es una emergencia", "no es emergencia",
                           "no es urgente"})


def split_no_lead(plain: str) -> tuple[bool, str]:
    """(the answer opens with a "No", what follows the longest leading "No") for one folded answer with hesitations
    set aside."""
    for lead in NO_LEADS:
        if plain == lead:
            return True, ""
        if plain.startswith(lead + " "):
            return True, plain[len(lead) + 1:]
    return False, plain


def closer_answer(folded: str) -> bool:
    """One folded answer to "Is this an emergency?" is a plain no or a closer, said as a statement: an answer with a
    question mark anywhere ("No?", "No, I'm fine?") is a hedge, never a no (Lane E finding LE-1)."""
    return "?" not in folded and is_closer_answer(without_hesitations(folded))


def is_closer_answer(plain: str) -> bool:
    """A plain no, a closer that stands alone, or a "No" (or "No no", "Nope") and then exactly one closer, for one
    folded answer with hesitations and punctuation set aside ("no no es urgente" is "No" + "no es urgente")."""
    if plain in PLAIN_NO or plain in CLOSERS_ALONE:
        return True
    return any(plain.startswith(lead + " ") and plain[len(lead) + 1:] in CLOSERS for lead in NO_LEADS)


# ------------------------------------------------------------------------------------------------ set-asides
# Words that say something is happening now to a body or a building. When one of them is in a turn, no service phrase
# ("blood pressure", "gas furnace", "will it hurt") is set aside: "my blood pressure is dropping" is read whole.
# Lane E finding LE-2: symptom words and a vital reading ("70 over 40", "180/110") count too, so "our gas furnace is
# running and everyone feels sick and sleepy" and "her blood pressure is 70 over 40" keep their cue words.
ACUTE = re.compile(r"\b(?:dropp\w*|drops?|crash\w*|spik\w*|plummet\w*|tank(?:ed|ing)|through the roof|"
                   r"won'?t stop|(?:very|really|too|so|super|dangerously|extremely) (?:low|high)|"
                   r"baj\w*|bajo|muy (?:alta|baja|alto)|sube|subiendo|se (?:le|me) (?:bajo|subio)|"
                   r"sick\w*|sleepy|drowsy|groggy|nause\w*|queas\w*|headaches?|tired|exhausted|weak\w*|numb\w*|"
                   r"enferm\w*|sueno|somnolient\w*|dolor de cabeza|cansad\w*|[0-9]{2,3} ?(?:over|sobre|/) ?[0-9]{2,3})")
