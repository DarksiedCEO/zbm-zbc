"""Which paths robots.txt leaves open, in time linear in the rule.

The certified parser reads the file. Its matcher turns ``*`` into a backtracking ``.*``: six wildcards against a
100-character path took 11 seconds, so one robots.txt could stop a crawler. This matcher takes the leftmost place for
each piece between wildcards, which finds a match whenever there is one."""

from __future__ import annotations

import math
from dataclasses import dataclass

from primitives import robots as certified
from primitives.fetch import PRODUCT_TOKEN

DELAY_MAX = 86_400.0


def match(pattern: str, path: str) -> bool:
    """``path`` begins with ``pattern`` (``*`` any run of characters, a final ``$`` the end). Both normalised."""
    anchored = pattern.endswith("$")
    pieces = (pattern[:-1] if anchored else pattern).split("*")
    if not path.startswith(pieces[0]):
        return False
    at = len(pieces[0])
    if len(pieces) == 1:
        return not anchored or at == len(path)
    for piece in pieces[1:-1]:
        found = path.find(piece, at)
        if found < 0:
            return False
        at = found + len(piece)
    if anchored:
        return len(path) - len(pieces[-1]) >= at and path.endswith(pieces[-1])
    return path.find(pieces[-1], at) >= 0


@dataclass(frozen=True)
class Rules:
    rules: tuple[tuple[bool, int, str], ...]           # allow, specificity, normalised pattern
    delay: float
    sitemaps: tuple[str, ...]

    def allowed(self, path: str) -> bool:
        path = certified._norm(path or "/")
        if path == "/robots.txt":
            return True
        best = (-1, True)                              # longest rule; allow wins a tie
        for allow, size, pattern in self.rules:
            if (size, allow) > best and match(pattern, path):
                best = (size, allow)
        return best[1]


def _normalised(pattern: str) -> str:
    return certified._norm(pattern[:-1]) + "$" if pattern.endswith("$") else certified._norm(pattern)


def _delay(text: str) -> float:
    """Crawl-delay of the group that applies to us; the largest one if it is named twice."""
    named, star, agents, in_agents = [], [], [], False
    for raw in text.splitlines()[:certified.MAX_LINES]:
        key, sep, value = raw.split("#", 1)[0].partition(":")
        key, value = key.strip().lower().replace("_", "-"), value.strip()
        if not sep:
            continue
        if key in ("user-agent", "useragent"):
            agents = [*agents, value] if in_agents else [value]
            in_agents = True
            named += [0.0] if value.split("/", 1)[0].strip().lower() == PRODUCT_TOKEN.lower() else []
            continue
        in_agents = False
        if key == "crawl-delay":
            try:
                seconds = float(value)
            except ValueError:
                continue
            if math.isnan(seconds) or seconds < 0:
                continue
            names = {a.split("/", 1)[0].strip().lower() for a in agents}
            if PRODUCT_TOKEN.lower() in names:
                named.append(min(seconds, DELAY_MAX))
            if "*" in names:
                star.append(min(seconds, DELAY_MAX))
    return max(named or star or [0.0])


def read(text: str) -> Rules:
    parsed = certified.parse(text)
    rules = dict.fromkeys((allow, len(p), _normalised(p)) for allow, p in parsed.group_for(PRODUCT_TOKEN)[0]
                          if p or allow)
    return Rules(tuple(rules), _delay(text), tuple(dict.fromkeys(parsed.sitemaps)))
