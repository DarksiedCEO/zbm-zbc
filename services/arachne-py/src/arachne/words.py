"""How alike two pages are, by the words a visitor sees. Digits do not count: page 7 and page 8 of a calendar are one
page to this measure, two articles are not."""

from __future__ import annotations

import hashlib
import re

SIZE = 64
ALIKE = 0.9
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
