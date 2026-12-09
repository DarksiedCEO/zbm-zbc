"""
Front-desk shared lexicon (RR-F1b, rebuilt Dec 8 2026). ONE module for the word lists the front desk's voice side
reads in more than one place: the greeting words, the hesitation words, the apostrophe look-alikes, the spellings of
911, the negation words, the plain answers to "Is this an emergency?" and the closed list of closers, and the
"acute" words that stop a service phrase from being set aside. The voice brain (``voice_brain``) and the call
summarizer (``call_summarizer``) both import it, so a word added here is added to both.

Every list is data: frozensets of folded words and compiled patterns that are linear in the text (no nested
quantifier can backtrack: each alternation is a fixed word or a bounded run of separators). Nothing here reads a
clock, a file or the network.

Folded text, as the brain and the summarizer read it (ONE function, ``cue_fold``; AEGIS rt-gremlin R5: the two
modules had drifted apart): a turn outside the readable alphabet is read twice, as it came and with gateway mojibake
repaired (UTF-8 read as cp1252 or Latin-1, ``repair_mojibake``), and the cue text holds both readings (rt-gremlin
round 2, G4: the repair alone could erase a cue that was spelled right); each reading has invisible and format
characters removed, Unicode decimal digits read as ASCII and look-alike letters folded; then every turn gets NFKC,
apostrophe look-alikes as ``'``, casefolding, accents removed, "¿" and "¡" dropped and whitespace collapsed
(``fold``). A turn's question marks are read before folding drops "¿" (``is_question``).
"""

from __future__ import annotations

import re
import unicodedata

import lookalikes

# ------------------------------------------------------------------------------------------------ characters
# Every apostrophe look-alike read as "'" (before and after NFKC: some only appear after it): ’ ʼ ＇ ‘ ` ´ ...
APOSTROPHE_CHARS = ("‘’‛`´ʹʻʼʽʾˈˊˋ′‵"
                    "׳ꞌ＇｀΄՚᾽᾿`´")
APOSTROPHES = dict.fromkeys(map(ord, APOSTROPHE_CHARS), "'")
# the brain's wider table: apostrophes, curly double quotes, dashes and the ellipsis as their ASCII forms
QUOTES = {**APOSTROPHES, ord("“"): '"', ord("”"): '"', ord("–"): "-", ord("—"): "-",
          ord("…"): "..."}
# the characters a readable caller turn may hold after NFKC and quote folding: printable ASCII and the Spanish letters
READABLE = frozenset(map(chr, range(0x20, 0x7F))) | frozenset("áéíóúñüÁÉÍÓÚÑÜ¿¡")
# every Unicode decimal digit that is not ASCII ("٩", "۹", "९" ...) as its ASCII figure (rt-gremlin R3), from the
# Unicode database, not a list of scripts
DECIMALS = {cp: str(unicodedata.decimal(chr(cp))) for cp in range(0x80, 0x110000)
            if unicodedata.decimal(chr(cp), None) is not None}
# every question mark in Unicode ("?", "¿", "？", "؟", "⸮", "‽" ...), from the character names (rt-gremlin R2)
QUESTION_MARKS = frozenset(chr(cp) for cp in range(0x110000)
                           if ("QUESTION" in unicodedata.name(chr(cp), "") and "MARK" in unicodedata.name(chr(cp), ""))
                           or "INTERROBANG" in unicodedata.name(chr(cp), ""))
# the look-alike letter table for a turn outside the readable alphabet (Cyrillic "о" in "Nо" ...)
_LOOKALIKES = lookalikes.Table()

# UTF-8 bytes a gateway decoded as cp1252 or Latin-1 ("reacciÃ³n", "Â¿quÃ©"): a lead character (bytes C2-F4) and
# exactly the continuation characters (bytes 80-BF) a UTF-8 sequence needs. Linear: fixed-length alternatives.
_BYTE_OF = {chr(b): b for b in range(0x80, 0x100)}
for _b in range(0x80, 0xA0):
    try:
        _BYTE_OF[bytes([_b]).decode("cp1252")] = _b
    except UnicodeDecodeError:          # 81, 8D, 8F, 90, 9D: undefined in cp1252 (Latin-1 C1 controls cover them)
        pass
_CONT = "[" + "".join(re.escape(c) for c, b in _BYTE_OF.items() if 0x80 <= b <= 0xBF) + "]"
_MOJIBAKE = re.compile(f"[\u00c2-\u00df]{_CONT}|[\u00e0-\u00ef]{_CONT}{{2}}|[\u00f0-\u00f4]{_CONT}{{3}}")
# readings of an unreadable turn for cue words: as it came, repaired once, repaired twice (a gateway that decoded twice:
# "monÃƒÂ³xido" -> "monÃ³xido" -> "monóxido")
MOJIBAKE_PASSES = 2
# between the two readings of an unreadable turn in its cue text: no cue word, no 911 separator, no sentence mark
CUE_JOIN = " | "


def apostrophes(text: str) -> str:
    """NFKC, with every apostrophe look-alike as "'" (applied before and after NFKC)."""
    return unicodedata.normalize("NFKC", text.translate(APOSTROPHES)).translate(APOSTROPHES)


def readable(text: str) -> bool:
    """Every character of the turn, after NFKC and quote folding, is printable ASCII or a Spanish letter."""
    return all(c in READABLE for c in unicodedata.normalize("NFKC", text.translate(QUOTES)).translate(QUOTES))


def _unmojibake(m: re.Match) -> str:
    try:
        return bytes(_BYTE_OF[c] for c in m.group()).decode("utf-8")
    except UnicodeDecodeError:
        return m.group()


def repair_mojibake(text: str) -> str:
    """Every run of characters that is a whole UTF-8 sequence read as cp1252 or Latin-1 put back ("reacciÃ³n" ->
    "reacción"); anything else is left as it is. Deterministic and linear; read only for matching cue words (the turn
    stays unreadable, so it is never a fact and never a plain no). One pass: correct Spanish can look like mojibake
    ("Ü¿" is also the UTF-8 of a Syriac letter), so a second pass is only ever an extra reading (``cue_fold``)."""
    return _MOJIBAKE.sub(_unmojibake, text)


def fold(text: str) -> str:
    """The folded form: NFKC, quotes and dashes folded, casefolded, accents removed, "¿"/"¡" dropped, whitespace
    collapsed. Facts (a callback number) are read on this form, so it never turns another script's digits into
    figures; cue words are read on ``cue_fold``."""
    t = unicodedata.normalize("NFKC", text.translate(QUOTES)).translate(QUOTES).casefold()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    t = t.replace("¿", " ").replace("¡", " ")
    return " ".join(t.split())


def _cue_reading(text: str) -> str:
    """One reading of an unreadable turn for cue words: invisible and format characters removed, every Unicode
    decimal digit as its ASCII figure, look-alike letters folded, then ``fold``."""
    return fold(_LOOKALIKES.fold_cased(lookalikes.strip_invisible(text).translate(DECIMALS)))


def cue_fold(text: str) -> str:
    """The ONE text both modules read cue words, closers and 911 on. A readable turn: ``fold``. Any other turn: the
    turn as it came and the turn with its mojibake repaired (once, then twice: ``MOJIBAKE_PASSES``), each read by
    ``_cue_reading``; the distinct readings are joined by ``CUE_JOIN``, so a cue is found in any reading (rt-gremlin
    R1, R3, R5; round 2, G4: "SE CAYÓ… UN CABLE DE LUZ" with an emoji had "Ó…" repaired into one Cyrillic letter,
    erasing the cue). Never used for a fact."""
    if readable(text):
        return fold(text)
    readings = [_cue_reading(text)]
    for _ in range(MOJIBAKE_PASSES):
        repaired = repair_mojibake(text)
        if repaired == text:
            break
        text = repaired
        reading = _cue_reading(text)
        if reading not in readings:
            readings.append(reading)
    return CUE_JOIN.join(readings)


def is_question(text: str) -> bool:
    """The turn holds a question mark of any script, opening ("¿No") or closing ("No?"), before or after NFKC."""
    t = lookalikes.strip_invisible(repair_mojibake(text))
    return any(c in QUESTION_MARKS for c in t) or any(c in QUESTION_MARKS for c in unicodedata.normalize("NFKC", t))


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
# "9-1-1", "9 1 1", "9.1.1", "9, 1, 1", "9–1–1", keycaps "9⃣1⃣1⃣"), words ("nine one one", "nine, one, one",
# "nueve, uno, uno", "nine eleven", "nueve once"), figures mixed with words ("nine 1 1"), and any script's decimal
# digits ("٩١١", once ``fold`` has made them ASCII). A separator is any character the Unicode database files as
# whitespace, punctuation (but ":", so a time "9:11" is not 911), a combining or enclosing mark or a format
# character (rt-gremlin R3: built from the categories, not a list of cases). Linear: one bounded separator run per gap.
_SEP_CATEGORIES = frozenset({"Zs", "Zl", "Zp", "Pd", "Pc", "Po", "Ps", "Pe", "Pi", "Pf", "Me", "Mn", "Cf"})
_SEP_CODES = sorted({cp for cp in range(0x110000) if unicodedata.category(chr(cp)) in _SEP_CATEGORIES
                     or chr(cp).isspace()} - {ord(":")})
_SEP = "[" + lookalikes.char_class(_SEP_CODES) + "]{0,4}"
_NINE = r"(?:9|nine|nueve)"
_ONE = r"(?:1|one|uno)"
_NOT_AFTER_ALNUM = r"(?<![^\W_])"         # not right after a letter or digit of any script
_NOT_BEFORE_ALNUM = r"(?![^\W_])"
NINE_ONE_ONE = re.compile(rf"{_NOT_AFTER_ALNUM}{_NINE}{_SEP}{_ONE}{_SEP}{_ONE}{_NOT_BEFORE_ALNUM}|"
                          rf"{_NOT_AFTER_ALNUM}(?:nine|nueve){_SEP}(?:eleven|once){_NOT_BEFORE_ALNUM}", re.IGNORECASE)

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


def closer_answer(text: str) -> bool:
    """One answer to "Is this an emergency?" is a plain no or a closer, said as a statement by a readable turn: an
    answer with a question mark of any script anywhere, opening or closing ("No?", "¿No", "¿No, estoy bien", "No,
    I'm fine?") is a hedge, never a no (Lane E finding LE-1, rt-gremlin R2: the check reads the text before folding
    drops "¿"), and an unreadable answer is never a no. Takes the raw turn (or an already folded one)."""
    if is_question(text) or not readable(text):
        return False
    return is_closer_answer(without_hesitations(cue_fold(text)))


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
