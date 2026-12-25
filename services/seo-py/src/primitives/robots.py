"""
robots.txt parsing and matching, RFC 9309 (stdlib only; ``urllib.robotparser`` is not used: it does not implement
the RFC's longest-match rule or the ``*`` / ``$`` wildcards).

- groups start at one or more ``user-agent`` lines; ``allow`` / ``disallow`` rules belong to the current group;
  rules before any user-agent line are ignored; unknown lines are ignored; ``sitemap`` lines are global;
- a crawler uses the group(s) whose user-agent value matches its product token case-insensitively (all such groups
  are merged); if none, the ``*`` group(s); if none, everything is allowed;
- the most specific (longest) matching rule wins; on equal length ``allow`` wins; an empty ``disallow`` value
  matches nothing; ``/robots.txt`` is always allowed;
- paths are compared after percent-encoding normalisation of unreserved characters only;
- only a ``*`` written as such is a wildcard and only a final ``$`` written as such is the end: ``%2A`` and ``%24`` are
  the characters themselves (2.2.3), so the rule is split before its escapes are decoded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import quote, unquote

MAX_LINES = 20_000
MAX_RULE = 2000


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
        p = _norm(path or "/")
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


def _norm_all(parts: list) -> list:
    """Each part normalised, or every part as written when one of them cannot be encoded."""
    try:
        return [quote(unquote(p), safe="/?=&*$%:;@+,!~'()[]-._") for p in parts]
    except (UnicodeError, ValueError):
        return parts


def _norm(path: str) -> str:
    return _norm_all([path])[0]


def _match_len(pattern: str, path: str):
    """Length of ``pattern`` (its specificity) when it matches ``path`` from the start, else None."""
    anchored = pattern.endswith("$")
    pieces = _norm_all((pattern[:-1] if anchored else pattern).split("*"))
    return len(pattern) if _matches(pieces, anchored, path) else None


def _matches(pieces: list, anchored: bool, path: str) -> bool:
    """Do the literal ``pieces`` between the rule's ``*`` wildcards appear in ``path`` in order, the first at its start
    and, when ``anchored``, the last at its end? No regular expression: a robots.txt is a stranger's text, and one
    ``.*`` per wildcard backtracks exponentially. Taking each piece at its leftmost place is exact, and the search
    never goes back. A path ``_norm`` could not encode may still hold a newline: a wildcard does not cross
    it, and an end anchor also matches just before a final one (what the regular expression decided)."""
    if not path.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    wildcard_end = path.find("\n", pos)            # a wildcard starting at ``pos`` stops here (-1: never)
    middle = pieces[1:-1] if anchored else pieces[1:]
    for piece in middle:
        at = path.find(piece, pos)
        if at < 0 or 0 <= wildcard_end < at:
            return False
        pos = at + len(piece)
        if 0 <= wildcard_end < pos:                # the newline was in the piece itself: look for the next one
            wildcard_end = path.find("\n", pos)
    if not anchored:
        return True
    ends = (len(path), len(path) - 1) if path.endswith("\n") else (len(path),)
    if len(pieces) == 1:
        return pos in ends
    last = pieces[-1]
    return any(path.endswith(last, pos, end) and not 0 <= wildcard_end < end - len(last)
               for end in ends)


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
