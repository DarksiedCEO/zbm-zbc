"""Text a store or its customers wrote (a discount code, a menu name), made fit to stand in a sentence of ours.

Red team round 2 (L9, L16): a code of 60 characters was a sentence of its own about money we owe, and stood in our
sentence without a mark, so the page said it. And characters that print as nothing made two codes look like one.

``quoted``: in straight quotes, at most MAX_SHOWN characters, and nothing inside can look like the closing quote. So in
a cause every quote is ours, what stands between two of them is the store's, and the page sets it apart
(rr_report_html). ``shown``: the same without quotes, for a text that already has a place of its own."""

from __future__ import annotations

import unicodedata

MAX_SHOWN = 40
MAX_MARKS = 3                   # combining marks on one letter; further ones are told as codes, never stacked
SHORTENED = "[shortened]"
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
# Unicode property Default_Ignorable_Code_Point (prints as nothing). Python does not have it; written out from Perl's
# Unicode::UCD, Unicode 15.0.0. tests/test_shown_text.py compares it with the Perl on the machine that runs it.
IGNORABLE_VERSION = "15.0.0"
IGNORABLE = ((0xAD, 0xAD), (0x34F, 0x34F), (0x61C, 0x61C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
             (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F),
             (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
             (0xE0000, 0xE0FFF))
_BRAILLE = (0x2800, 0x28FF)     # U+2800 is blank without being "ignorable"; the block is no text of a shop
_QUOTES = frozenset('"\u02ba\u02dd\u02ee\u2033\u2036\u201c\u201d\u201e\u201f\u275d\u275e\u301d\u301e\u301f\uff02'
                    '\u00ab\u00bb')


def _hidden(ch: str) -> bool:
    cp = ord(ch)
    category = unicodedata.category(ch)
    return (category in _HIDDEN or (category == "Zs" and ch != " ") or _BRAILLE[0] <= cp <= _BRAILLE[1]
            or any(a <= cp <= b for a, b in IGNORABLE))


def shown(text: object, limit: int = MAX_SHOWN) -> str:
    """``text`` with every character that prints as nothing, moves the line or stacks too high told as its code."""
    text = str(text)
    out, marks = [], 0
    for ch in text[:limit]:
        marks = marks + 1 if unicodedata.category(ch) in ("Mn", "Me") else 0
        out.append(f"[U+{ord(ch):04X}]" if marks > MAX_MARKS or _hidden(ch) else ch)
    return "".join(out) + (f" {SHORTENED}" if len(text) > limit else "")


def quoted(text: object, limit: int = MAX_SHOWN) -> str:
    safe = "".join(f"[U+{ord(ch):04X}]" if ch in _QUOTES else ch for ch in shown(text, limit))
    return f'"{safe}"'
