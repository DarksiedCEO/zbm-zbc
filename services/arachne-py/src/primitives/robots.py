"""
robots.txt parsing and matching, RFC 9309 (stdlib only; ``urllib.robotparser`` is not used: it does not implement
the RFC's longest-match rule or the ``*`` / ``$`` wildcards).

- groups start at one or more ``user-agent`` lines; ``allow`` / ``disallow`` rules belong to the current group;
  rules before any user-agent line are ignored; unknown lines are ignored; ``sitemap`` lines are global;
- a crawler uses the group(s) whose user-agent value matches its product token case-insensitively (all such groups
  are merged); if none, the ``*`` group(s); if none, everything is allowed;
- the most specific (longest) matching rule wins; on equal length ``allow`` wins; an empty ``disallow`` value
  matches nothing; ``/robots.txt`` is always allowed;
- an encoded reserved character is the character itself, never its raw form, in rules and in paths (2.2.2): only
  escapes of unreserved characters are decoded, so ``%2F`` is not ``/``. Only a ``*`` written as such is a wildcard
  and only a final ``$`` written as such is the end; a ``*`` or ``$`` in a path is the character, as ``%2A`` and
  ``%24`` are in a rule (2.2.3).
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from urllib.parse import quote

MAX_LINES = 20_000
MAX_RULE = 2000
_ESCAPE = re.compile(r"(%[0-9A-Fa-f]{2})")
_UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
_RAW_KEPT = ":/?#[]@!&'()+,;="              # the reserved characters but "*" and "$", which are compared encoded


@dataclass
class Group:
    agents: list = field(default_factory=list)
    rules: list = field(default_factory=list)        # (allow: bool, pattern: str)


@dataclass
class Robots:
    groups: list = field(default_factory=list)
    sitemaps: list = field(default_factory=list)
    lines_ignored: int = 0
    lines_total: int = 0

    def group_for(self, token: str) -> tuple[list, str]:
        """The rules that apply to ``token`` and which group kind matched: "named", "star" or "none"."""
        t = token.lower()
        named = [g for g in self.groups if any(a.lower() == t for a in g.agents)]
        if named:
            return [r for g in named for r in g.rules], "named"
        star = [g for g in self.groups if "*" in g.agents]
        if star:
            return [r for g in star for r in g.rules], "star"
        return [], "none"

    def allowed(self, token: str, path: str) -> bool:
        return self.decide(token, path)["allowed"]

    def decide(self, token: str, path: str) -> dict:
        rules, kind = self.group_for(token)
        p = _literal(path or "/")
        if p == "/robots.txt":
            return {"allowed": True, "group": kind, "rule": None}
        best = None
        for allow, pattern in rules:
            if pattern == "" and not allow:
                continue
            n = _match_len(pattern, p)
            if n is None:
                continue
            if best is None or n > best[0] or (n == best[0] and allow and not best[1]):
                best = (n, allow, pattern)
        if best is None:
            return {"allowed": True, "group": kind, "rule": None}
        return {"allowed": best[1], "group": kind, "rule": ("allow: " if best[1] else "disallow: ") + best[2]}


def _literal(text: str) -> str:
    """``text`` as it is compared: escapes of unreserved characters decoded, every other escape kept in upper case,
    everything else that is not a reserved character encoded."""
    out = []
    for i, part in enumerate(_ESCAPE.split(text)):
        if i % 2 == 0:
            out.append(quote(part, safe=_RAW_KEPT, errors="surrogatepass"))
        else:
            char = chr(int(part[1:], 16))
            out.append(char if char in _UNRESERVED else part.upper())
    return "".join(out)


def _match_len(pattern: str, path: str):
    """Length of ``pattern`` (its specificity) when it matches ``path`` (a ``_literal``) from the start, else None."""
    anchored = pattern.endswith("$")
    pieces = [_literal(p) for p in (pattern[:-1] if anchored else pattern).split("*")]
    return len(pattern) if _matches(pieces, anchored, path) else None


def _matches(pieces: list, anchored: bool, path: str) -> bool:
    """Do the literal ``pieces`` between the rule's ``*`` wildcards appear in ``path`` in order, the first at its start
    and, when ``anchored``, the last at its end? No regular expression: a robots.txt is a stranger's text, and one
    ``.*`` per wildcard backtracks exponentially. Taking each piece at its leftmost place is exact, and the search
    never goes back."""
    if not path.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    if anchored and len(pieces) == 1:
        return pos == len(path)
    for piece in pieces[1:-1] if anchored else pieces[1:]:
        at = path.find(piece, pos)
        if at < 0:
            return False
        pos = at + len(piece)
    return not anchored or path.endswith(pieces[-1], pos)


def parse(text: str) -> Robots:
    out = Robots()
    current = None
    last_was_agent = False
    lines = text.splitlines()
    out.lines_total = min(len(lines), MAX_LINES)
    for raw in lines[:MAX_LINES]:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, sep, value = line.partition(":")
        if not sep:
            out.lines_ignored += 1
            continue
        key = key.strip().lower().replace("_", "-")
        value = value.strip()[:MAX_RULE]
        if key in ("user-agent", "useragent"):
            if current is None or not last_was_agent:
                current = Group()
                out.groups.append(current)
            current.agents.append(value.split("/", 1)[0].strip() or "*" if value else value)
            last_was_agent = True
            continue
        last_was_agent = False
        if key in ("allow", "disallow"):
            if current is None:
                out.lines_ignored += 1
                continue
            current.rules.append((key == "allow", value))
        elif key == "sitemap":
            if value:
                out.sitemaps.append(value)
        else:
            out.lines_ignored += 1
    return out
