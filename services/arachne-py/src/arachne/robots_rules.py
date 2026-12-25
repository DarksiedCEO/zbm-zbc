"""One site's robots.txt as it applies to us. Parsing and matching are the certified file's (primitives.robots); this
module adds the one line it does not read, Crawl-delay."""

from __future__ import annotations

import math
from dataclasses import dataclass

from primitives import robots as certified
from primitives.fetch import PRODUCT_TOKEN

DELAY_MAX = 86_400.0


@dataclass(frozen=True)
class Rules:
    parsed: certified.Robots
    delay: float
    sitemaps: tuple[str, ...]

    def allowed(self, path: str) -> bool:
        return self.parsed.decide(PRODUCT_TOKEN, path)["allowed"]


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
    return Rules(parsed, _delay(text), tuple(dict.fromkeys(parsed.sitemaps)))
