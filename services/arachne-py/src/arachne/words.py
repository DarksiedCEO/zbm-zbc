"""How alike two pages are, by the words a visitor sees. Digits do not count: page 7 and page 8 of a calendar are one
page to this measure, two articles are not."""

from __future__ import annotations

import hashlib
import re
from collections import Counter

SIZE = 64
ALIKE = 0.9
SAMPLES, SAMPLE = 10, 200                              # blocks shown for each side, and characters of each
AROUND = ("navigation", "header", "footer", "sidebar", "comment")
ENOUGH = 5                                             # fewer words say nothing about likeness
_WORD = re.compile(r"[^\W\d_]+")


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def skeleton(text: str) -> str:
    return hashlib.sha256(" ".join(words(text)).encode()).hexdigest()


def sketch(text: str) -> list[str]:
    """The smallest hashes of the page's distinct words: comparing two sketches estimates the share they have."""
    return sorted(hashlib.blake2b(w.encode(), digest_size=6).hexdigest() for w in set(words(text)))[:SIZE]


def alike(a: list[str], b: list[str]) -> bool:
    if len(a) < ENOUGH or len(b) < ENOUGH:
        return False
    union = sorted({*a, *b})[:SIZE]
    return len({*a} & {*b} & {*union}) / len(union) >= ALIKE


def main_blocks(extract: dict) -> tuple[list[str], str]:
    """The page's main text, block by block, and where that was taken from: its main landmark, or, on a page that marks
    none, everything outside the parts it does mark as something else."""
    main = [b["text"] for b in extract["blocks"] if b["place"] == "content"]
    if main:
        return main, "LANDMARK"
    return [b["text"] for b in extract["blocks"] if b["place"] not in AROUND], "REST"


def main_text(ours: dict, theirs: dict) -> dict:
    """The main text as our crawler was served it beside the one a plain browser got. Facts only: a page can also differ
    from itself, by a date or a random offer, from one minute to the next."""
    (a, basis), (b, other) = main_blocks(ours), main_blocks(theirs)
    if basis != other:                                 # one of the two marks no main part: take both the same way
        basis = "REST"
        a, b = ([x["text"] for x in e["blocks"] if x["place"] not in AROUND] for e in (ours, theirs))
    words_a, words_b = (Counter(w for text in side for w in text.split()) for side in (a, b))
    total = words_a.total() + words_b.total()
    only_a, only_b = Counter(a) - Counter(b), Counter(b) - Counter(a)
    return {"differs": bool(only_a or only_b), "basis": basis, "words_crawler": words_a.total(),
            "words_browser": words_b.total(),
            "similarity": round(2 * (words_a & words_b).total() / total, 3) if total else 1.0,
            "only_crawler": _shown(only_a), "only_browser": _shown(only_b)}


def _shown(blocks: Counter) -> list[str]:
    return [text[:SAMPLE] for text in list(blocks)[:SAMPLES]]
