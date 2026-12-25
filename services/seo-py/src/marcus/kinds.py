"""
What kind of link a page gives: news, directory, sponsorship, guest text or resource page. Read from the page's address,
title and the link itself; each kind comes with the signs it was read from. Two kinds with equally many signs are
"unclear", no sign at all is "not known": a site that only calls itself news in its name is not news.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from marcus import text
from marcus.store import Link

KINDS = ("news", "directory", "sponsorship", "guest", "resource")
_SIGNS = {
    "directory": r"\b(?:directory|directories|listings?|find a pro|members? list)\b",
    "sponsorship": r"\b(?:sponsors?|sponsored by|sponsorships?|our partners|supporters|donors)\b",
    "guest": r"\b(?:guest (?:posts?|authors?|articles?|columns?|contributors?)|contributed (?:by|article))\b",
    "resource": r"\b(?:resources?|useful links|helpful links|recommended (?:sites|links|reading)|links page)\b",
    "news": r"\b(?:news|press|breaking|local stories|newsroom)\b",
}
_COMPILED = {k: re.compile(v) for k, v in _SIGNS.items()}
_DATED = re.compile(r"/(?:19|20)\d\d/(?:0?[1-9]|1[0-2])/")


@dataclass(frozen=True)
class Kind:
    name: str                          # one of KINDS, "unclear" or "not known"
    signs: tuple[str, ...]


def kind(link: Link) -> Kind:
    path = " ".join(text.words(link.page.path))
    titles = " ".join(sorted({text.fold(s.title.text) for s in link.sightings if s.title is not None}))
    signs: dict[str, list[str]] = {}
    for name, rule in _COMPILED.items():
        if rule.search(path):
            signs.setdefault(name, []).append(f"the page's address reads as {name}")
        if rule.search(titles):
            signs.setdefault(name, []).append(f"the page's title reads as {name}")
    if _DATED.search(link.page.path):
        signs.setdefault("news", []).append("the page's address carries a date, as a story's does")
    if any("sponsored" in (s.rel or ()) for s in link.latest):
        return Kind("sponsorship", ("the link is marked as sponsored", *signs.get("sponsorship", ())))
    if not signs:
        return Kind("not known", ())
    most = max(len(v) for v in signs.values())
    top = [k for k in KINDS if len(signs.get(k, ())) == most]
    if len(top) > 1:
        return Kind("unclear", tuple(x for k in top for x in signs[k]))
    return Kind(top[0], tuple(signs[top[0]]))
