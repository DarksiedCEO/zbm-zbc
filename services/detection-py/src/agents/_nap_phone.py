"""
Vendored copy of the two NAP phone-key functions of ``services/seo-py/src/nap.py`` (SEO-L4 / SEO-L5), for RR-S4.

detection-py cannot import seo-py (each service ships and runs on its own), and RR-S4 needs exactly one NAP key: the
phone key, so a formatting-only difference ("(206) 555-0127" / "+12065550127") is never a wrong phone. This file holds
``_fold`` and ``phone_key`` copied VERBATIM, and nothing else. ``tests/test_gbp_completeness.py`` reads seo-py's
nap.py from the repository and fails if either function's source text differs from the copy here, and runs both
copies on the same phone corpus, so the two can never drift apart silently. A change to the phone key is made in
seo-py first and then re-copied here; the parity test names the function that drifted.
"""

from __future__ import annotations

import unicodedata
from typing import Optional

VENDORED_FROM = "services/seo-py/src/nap.py"
VENDORED_FUNCTIONS = ("_fold", "phone_key")


def _fold(text: object) -> str:
    """NFKC, case-folded, accents set aside on LATIN letters only ("Café" is "cafe"), then NFC. A mark on any other
    script stays: Japanese voicing marks make another word ("ガ" is not "カ"; AEGIS L5 round 2)."""
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFKC", text).casefold()
    out, base_latin = [], False
    for c in unicodedata.normalize("NFD", text):
        if unicodedata.combining(c):
            if not base_latin:
                out.append(c)
            continue
        base_latin = "LATIN" in unicodedata.name(c, "")
        out.append(c)
    return unicodedata.normalize("NFC", "".join(out))


def phone_key(phone: object) -> Optional[str]:
    """Ten digits of a North American number, or None. Digits of any script count ("٦٠٢" is "602")."""
    digits = "".join(str(unicodedata.decimal(c)) for c in _fold(phone) if unicodedata.decimal(c, None) is not None)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "23456789" and digits[3] in "23456789" else None
