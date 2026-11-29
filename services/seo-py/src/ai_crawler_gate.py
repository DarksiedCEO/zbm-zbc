"""
SEO-C3 — AI crawler access gate (MVP spec v0.1). One job: say, for each AI search crawler the client cares about
(OAI-SearchBot, PerplexityBot, the Google-Extended policy token, ClaudeBot, Bingbot), whether it can reach the site's
pages, and report anything that blocks it. A pure evaluator: its input is what a fetch layer already collected (the
robots.txt response, a baseline page response, and per crawler a page response and the CDN / WAF / bot-fight rule
results). It fetches nothing, reads no clock, writes nothing, and never changes robots.txt or a CDN rule: a fix is a
``Handoff`` to SEO-X1 that always requires approval and is never applied from here.

Input (``evaluate``; anything malformed raises ValueError and nothing else):
- ``config_id``: 1-128 printable ASCII characters; ``site``: optional text of at most 2,048 characters (accepted, not
  used); ``paths``: 1-8 distinct paths, each "/" then at most 255 visible ASCII characters (no space, no "#"), every
  "%" starting a two-hex-digit escape;
- ``robots``: None (not fetched) or {"status": 200-599, "redirects": 0-20, "text": str or None}; a 2xx needs text,
  decoded from UTF-8 by the fetch layer with invalid bytes kept as lone surrogates;
- ``baseline``: None or {"status": 200-599, "headers": {...}}: the same page fetched with a browser user agent;
- ``crawlers``: {name: {"want": "allow" | "block", "probe": ..., "edge": ...}} for a non-empty subset of the five
  names; Google-Extended has "want" only (it is a robots.txt token and sends no requests). ``probe``: None or
  {"identity": "verified" | "spoofed", "status": 200-599, "headers": {...}}; "verified" means the request reached the
  site as the real crawler would (from its network), "spoofed" that it only carried the crawler's name. ``edge``: None
  or a list of at most 64 {"layer": "cdn" | "waf" | "bot_fight", "rule_id": 1-128 printable ASCII characters,
  "action": block | challenge | js_challenge | managed_challenge | allow | skip | log}: each layer's final
  action for that crawler's request as the CDN's own evaluation reports it; the gate does not re-run CDN precedence.
  Headers: at most 64, names HTTP tokens (1-128 characters) unique without regard to case, values text of at most
  4,096 characters with no CR, LF or NUL.

robots.txt (RFC 9309, through Wave 1's parser ``primitives.robots``, which this module does not change):
- not fetched: review ``robots_not_fetched``; a 3xx final status, or more than 5 redirects followed (2.3.1.2 asks for
  at least five): review ``robots_redirect_unresolved``; 429: review ``robots_rate_limited``; any other 4xx: every
  path allowed (2.3.1.3); 5xx: every path blocked ``robots_unreachable`` (2.3.1.4);
- 2xx: over 512,000 UTF-8 bytes (a lone surrogate counts as 3), over 20,000 lines or over 4,096 allow / disallow
  lines: review ``robots_over_limits``. Otherwise the text is rewritten before Wave 1's parser reads it, to close what
  that parser does differently from the RFC: a leading BOM is dropped; lines end at CR, LF or CRLF only (the parser's
  ``splitlines`` also splits at U+2028, NEL and other separators); only user-agent / allow / disallow lines are kept
  (the exact keys only, in any case: "useragent", "User_agent" and other near forms, which Wave 1 accepts and
  Google's parser, urllib.robotparser and the RFC do not, go to review instead), so another record between
  user-agent lines no longer splits the group (2.2.4); a malformed user-agent value is replaced by a token no crawler
  has (the parser read "/tools" as ``*``);
- review ``robots_suspect_rule`` for a crawler when a rule in a group that applies to it holds a control, format or
  other default-ignorable (invisible), surrogate or line-separator character, U+2800 (renders blank), or any
  whitespace but space and tab, is
  longer than 2,000 characters (the parser cuts it), has more than two ``*`` (a fail-closed cap; matching itself is
  linear), or has a percent escape of a reserved or other non-unreserved ASCII character (a fail-closed policy: the
  gate matches these octet by octet as 2.2.2 says, but Wave 1 decodes "%2F" to "/" and "%2A" to a wildcard, so
  readers disagree); and for every crawler when a key that is not user-agent, allow or disallow looks like one once
  invisible characters and look-alikes are folded and everything but letters is set aside: its letters equal one
  ("Dis" + soft hyphen + "allow", "User agent", "User_agent"), start with one or with one of Google's typo stems
  ("Disallowed", "Disalowed", "Dissallowing"), share 4 leading letters with one ("Disa"), are within two edits of
  user-agent or disallow or one edit of allow ("Disalow", "Aallow"), or have a first 5-10 letters within those edits
  of the directive's first 5-10 letters, whatever follows ("Dixalow-all"; see ``_looks_like_directive``); the same
  test runs on the first word of a line with no colon, cut at any Unicode whitespace, "=" or a look-alike colon
  ("Disalow /x", "Disallow=/x", NBSP or a full-width colon), whatever follows it, since a lenient reader takes these
  as the directive;
- a malformed user-agent value's leading [A-Za-z_-] run (what Google reads as the token: "Claude3", "Claude 3",
  "Claude.ai", "bot2") is a partial token under the rule below when its letters are a proper part of a crawler's;
- review ``line_separator`` for every crawler when the file holds VT, FF, FS, GS, RS, NEL, U+2028 or U+2029
  anywhere (Python's ``splitlines`` readers, Wave 1 among them, end a line there, so a comment or Sitemap value can
  hide a directive; RFC 9309 does not). This also covers VT or FF around a user-agent value;
- a user-agent value is stripped of space, tab, VT and FF (as Google's parser strips ASCII whitespace), then is valid
  when it is exactly ``*`` or a token of letters, "_" and "-" with an optional "/version";
- review ``robots_ambiguous_user_agent`` when a valid token has the crawler's letters but is not its token
  ("Claude-Bot"); when the crawler's own token carries a "/version" ("ClaudeBot/1.0": the RFC product-token
  grammar says it is not that group, Google strips the version); when a token's letters are a proper part of the
  crawler's ("Claude", "SearchBot", "bot") and the crawler has no exact group of its own; or when a malformed value
  ("ClaudeBot PerplexityBot", a look-alike or invisible letter) folds to letters that contain the crawler's; and for
  every crawler when a malformed value holds ``*`` or a look-alike of it (``STAR_LIKE``) once invisible characters
  and whitespace are set aside, or "%2A" ("* all", "*/1.0", NBSP or ZWSP then "*", a full-width star), which a
  reader may take as the global group;
- otherwise per path: a path with such an escape is ``path_ambiguous_encoding``; else Wave 1's parser picks the
  groups (named groups merged, else ``*``) and the gate matches rules itself, never with Wave 1's regex matcher:
  rule and path become octets (``octets``: an escape of an unreserved character decoded, every other escape and raw
  non-ASCII kept as escaped octets, nothing decoded to Unicode), ``matches`` compares them with prefix / leftmost
  find / suffix only. Specificity (2.2.2, "percent-encoded prior to comparison") is the length of the canonical
  encoded form (``encoded_length``: an unreserved escape 1, every other octet 3, "*" and "$" 1); the longest
  matching rule wins, allow on a tie. The same winner is also computed with the decoded count and the as-written
  count; when the three readings disagree on allow or block, the path is review ``specificity_ambiguous``, never a
  guess. An empty disallow matches nothing, the literal path /robots.txt is always allowed (a spelling that only
  decodes to it, "/%72obots.txt", is judged like any other path); a disallowed path is
  ``robots_disallowed``;
- a robots.cc-style reading is computed beside it (``rcc_blocked``, written from the reviewer's description of
  Google's parser, UNVERIFIED against its source): rules compared literally with their hex upper-cased and raw
  non-ASCII as %XX, unreserved escapes NOT decoded, the path exactly as given; an allow whose last segment starts with
  index.htm also allows its directory ("/x/$"); the longest rule by escaped length wins, allow on a tie. A path where
  it decides otherwise than the gate is ``reader_disagreement`` (review); like the other per-path reviews it makes a
  want=block crawler review, never ok;
- review ``long_line`` for every crawler when any line is longer than 16,663 UTF-8 bytes (Google's parser cuts it
  there); this review comes before any path is judged, so the robots.cc-style reading never needs to model the cut.

HTTP (not Google-Extended): no baseline ``baseline_not_fetched``, a baseline that is not 2xx ``baseline_not_ok``
(nothing else is judged: the site is not answering anyone); no probe ``probe_not_fetched``, no edge results
``edge_not_reported``. The probe is denied (a ``cf-mitigated: challenge`` header at any status, or 401 / 403), ok
(2xx) or inconclusive (anything else, or another ``cf-mitigated`` value: ``probe_inconclusive``). An edge layer whose
action is block or a challenge, with a denied probe: ``<layer>_blocks``; with an ok probe: ``probe_conflict``. No edge
block and a denied probe: ``probe_denied`` when verified, ``spoofed_probe_denied`` (review) when spoofed.

Verdict: ``blocked`` when any reason is a block (robots_disallowed, robots_unreachable, cdn_blocks, waf_blocks,
bot_fight_blocks, probe_denied), else ``review`` when any reason stands (a person checks), else ``reachable``.
When the client wants the crawler blocked and a path is ``specificity_ambiguous`` or ``path_ambiguous_encoding``, the
verdict is ``review`` even if another path is blocked, unless a whole-site block (robots 5xx, a CDN / WAF /
bot-fight block or a refused verified probe) already covers every path: an ambiguous path may be reachable.
Finding against the client's wish: ``ok``, ``blocked_but_wanted``, ``reachable_but_unwanted`` or ``person_checks``.
Notes (information only, never a verdict): a reachable Google-Extended result says when a Googlebot group of its own
blocks paths, since Google-Extended content is gathered by Googlebot's crawl.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

import lookalikes
from primitives import robots as robots_parser

CRAWLERS = ("OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot", "Bingbot")
POLICY_ONLY = frozenset({"Google-Extended"})
LAYERS = ("cdn", "waf", "bot_fight")
BLOCK_ACTIONS = frozenset({"block", "challenge", "js_challenge", "managed_challenge"})
PASS_ACTIONS = frozenset({"allow", "skip", "log"})
BLOCKING = frozenset({"robots_disallowed", "robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks",
                      "probe_denied"})
REVIEW_REASONS = frozenset({"robots_not_fetched", "robots_redirect_unresolved", "robots_rate_limited",
                            "robots_over_limits", "robots_suspect_rule", "robots_ambiguous_user_agent",
                            "path_ambiguous_encoding", "specificity_ambiguous", "line_separator",
                            "reader_disagreement", "long_line",
                            "baseline_not_fetched",
                            "baseline_not_ok", "probe_not_fetched",
                            "edge_not_reported", "probe_inconclusive", "probe_conflict", "spoofed_probe_denied"})
PER_PATH_REVIEW = frozenset({"specificity_ambiguous", "path_ambiguous_encoding", "reader_disagreement"})
WHOLE_SITE_BLOCKS = frozenset({"robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks", "probe_denied"})
FIX_LAYER = {"robots_disallowed": "robots", "robots_unreachable": "robots", "cdn_blocks": "cdn", "waf_blocks": "waf",
             "bot_fight_blocks": "bot_fight", "probe_denied": "origin"}

MAX_BYTES = 512_000             # RFC 9309 2.5: crawlers parse at least 500 KiB
MAX_LINES = robots_parser.MAX_LINES
MAX_RULE = robots_parser.MAX_RULE
MAX_RULE_LINES = 4096
MAX_STARS = 2
MAX_PATHS, MAX_PATH = 8, 256
MAX_HEADERS, MAX_HEADER_VALUE, MAX_EDGE = 64, 4096, 64
MAX_ID = 128
MAX_REDIRECTS_FOLLOWED = 5

_EOL = re.compile(r"\r\n|\r|\n")
_AGENT = re.compile(r"\*|([A-Za-z_-]+)(?:/[!-~]*)?")      # a bare "*", or a token with an optional "/version"
_UA_STRIP = " \t\x0b\x0c"                      # ASCII whitespace a reader strips around a user-agent value
_LEADING_TOKEN = re.compile(r"[A-Za-z_-]*")      # the run Google's parser reads as the product token
# "*" and the characters that look like it; a malformed value holding any of these may be read as the global group
STAR_LIKE = frozenset("*\uff0a\ufe61\u2217\u204e\u066d\u2731\u2732\u2733\u273a\u2722\u22c6\u2055\u2042"
                      "\u2051\u229b\ua673\u273b\u273d\u274b\u2736\u20f0\U0001031f")
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_HEX2 = re.compile(r"[0-9A-Fa-f]{2}")
_PATH = re.compile(r"/(?:[!-\"$-~]){0,%d}" % (MAX_PATH - 1))
_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}")
_PRINTABLE = re.compile(r"[ -~]{1,%d}" % MAX_ID)
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PLACEHOLDER = "zbm-unaddressed-agent"           # stands in for a malformed user-agent value: no crawler has it
_KEYS = {"user-agent": "user-agent", "allow": "allow", "disallow": "disallow"}   # exact keys only (any case)
_FOLD = lookalikes.Table()


@dataclass(frozen=True)
class Handoff:
    """A proposed fix for SEO-X1. Never applied here; always needs approval. ``to``, ``requires_approval`` and
    ``applied`` are not constructor arguments, and the dataclass is frozen."""
    crawler: str
    change: str                 # "allow" or "block"
    layers: tuple               # where the fix belongs: robots, cdn, waf, bot_fight, origin
    to: str = field(default="SEO-X1", init=False)
    requires_approval: bool = field(default=True, init=False)
    applied: bool = field(default=False, init=False)


@dataclass(frozen=True)
class CrawlerVerdict:
    crawler: str
    want: str
    verdict: str                # reachable / blocked / review
    finding: str                # ok / blocked_but_wanted / reachable_but_unwanted / person_checks
    reasons: tuple              # sorted reason codes
    blocked_paths: tuple        # sorted paths robots.txt blocks
    evidence: tuple             # what each reason rests on, as text
    handoff: Optional[Handoff]
    notes: tuple = ()           # information that does not change the verdict


@dataclass(frozen=True)
class GateReport:
    config_id: str
    verdicts: tuple
    handoffs: tuple
    network_calls: int = 0      # cost per run: this module makes no network and no LLM calls
    llm_calls: int = 0


# ---------------------------------------------------------------- validation
def _text(value: object, what: str, limit: int = MAX_ID) -> str:
    if type(value) is not str or not _PRINTABLE.fullmatch(value) or len(value) > limit:
        raise ValueError(f"{what} must be 1-{limit} printable ASCII characters")
    return value


def _int(value: object, what: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{what} must be an integer {lo}-{hi}")
    return value


def _keys(obj: object, what: str, required: set, optional: frozenset = frozenset()) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{what} must be an object")
    keys = set(obj)
    if any(type(k) is not str for k in keys) or not required <= keys or keys - required - optional:
        raise ValueError(f"{what} must have exactly the keys {sorted(required)} (optional {sorted(optional)})")
    return obj


def _headers(obj: object, what: str) -> dict:
    if type(obj) is not dict or len(obj) > MAX_HEADERS:
        raise ValueError(f"{what} headers must be an object of at most {MAX_HEADERS}")
    out = {}
    for k, v in obj.items():
        if type(k) is not str or not _HEADER_NAME.fullmatch(k):
            raise ValueError(f"{what} header names must be HTTP tokens")
        if type(v) is not str or len(v) > MAX_HEADER_VALUE or any(c in v for c in "\r\n\x00"):
            raise ValueError(f"{what} header values must be text without CR, LF or NUL")
        if k.lower() in out:
            raise ValueError(f"{what} header {k!r} appears twice")
        out[k.lower()] = v
    return out


def _response(obj: object, what: str, with_identity: bool) -> Optional[dict]:
    if obj is None:
        return None
    req = {"status", "headers"} | ({"identity"} if with_identity else set())
    _keys(obj, what, req)
    out = {"status": _int(obj["status"], f"{what} status", 200, 599), "headers": _headers(obj["headers"], what)}
    if with_identity:
        if type(obj["identity"]) is not str or obj["identity"] not in ("verified", "spoofed"):
            raise ValueError(f"{what} identity must be verified or spoofed")
        out["identity"] = obj["identity"]
    return out


def _edge(obj: object, what: str) -> Optional[tuple]:
    if obj is None:
        return None
    if type(obj) is not list or len(obj) > MAX_EDGE:
        raise ValueError(f"{what} edge results must be a list of at most {MAX_EDGE}")
    out = []
    for e in obj:
        _keys(e, f"{what} edge result", {"layer", "rule_id", "action"})
        if type(e["layer"]) is not str or e["layer"] not in LAYERS:
            raise ValueError(f"{what} edge layer must be one of {LAYERS}")
        if type(e["action"]) is not str or e["action"] not in BLOCK_ACTIONS | PASS_ACTIONS:
            raise ValueError(f"{what} edge action must be one of {sorted(BLOCK_ACTIONS | PASS_ACTIONS)}")
        out.append((e["layer"], _text(e["rule_id"], f"{what} rule_id"), e["action"]))
    return tuple(out)


def _paths(obj: object) -> tuple:
    if type(obj) is not list or not 1 <= len(obj) <= MAX_PATHS:
        raise ValueError(f"paths must be a list of 1-{MAX_PATHS}")
    for p in obj:
        if type(p) is not str or not _PATH.fullmatch(p) or _BAD_PERCENT.search(p):
            raise ValueError("each path is '/' then at most 255 printable ASCII characters, no '#', valid escapes")
    if len(set(obj)) != len(obj):
        raise ValueError("paths must be distinct")
    return tuple(obj)


def _robots(obj: object) -> Optional[dict]:
    if obj is None:
        return None
    _keys(obj, "robots", {"status", "redirects", "text"})
    status = _int(obj["status"], "robots status", 200, 599)
    redirects = _int(obj["redirects"], "robots redirects", 0, 20)
    text = obj["text"]
    if text is not None and type(text) is not str:
        raise ValueError("robots text must be text or None")
    if 200 <= status < 300 and text is None:
        raise ValueError("a 2xx robots.txt needs its text")
    return {"status": status, "redirects": redirects, "text": text}


def _crawlers(obj: object) -> dict:
    if type(obj) is not dict or not obj:
        raise ValueError("crawlers must be a non-empty object")
    out = {}
    for name, entry in obj.items():
        if type(name) is not str or name not in CRAWLERS:
            raise ValueError(f"crawler names must be among {CRAWLERS}")
        if name in POLICY_ONLY:
            _keys(entry, name, {"want"})            # a robots.txt token only: no probe, no edge results
        else:
            _keys(entry, name, {"want", "probe", "edge"})
        if type(entry["want"]) is not str or entry["want"] not in ("allow", "block"):
            raise ValueError(f"{name} want must be allow or block")
        out[name] = {"want": entry["want"],
                     "probe": None if name in POLICY_ONLY else _response(entry["probe"], f"{name} probe", True),
                     "edge": None if name in POLICY_ONLY else _edge(entry["edge"], name)}
    return out


# ---------------------------------------------------------------- robots.txt
def _odd(ch: str) -> bool:
    """A character that may read differently to Wave 1's parser and to a crawler, or hide a difference."""
    if ch == " " or ch == "\t":
        return False
    return unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") or ch.isspace() or lookalikes.is_invisible(ch) \
        or ch == "\u2800"                     # BRAILLE PATTERN BLANK: renders blank, not default-ignorable


def _bad_escape(text: str) -> bool:
    """A percent escape of a reserved or other non-unreserved ASCII octet: RFC 9309 2.2.2 keeps it encoded, Wave 1
    decodes it."""
    return any(int(h, 16) < 0x80 and chr(int(h, 16)) not in _UNRESERVED for h in _ESCAPE.findall(text))


def octets(text: str) -> str:
    """A rule or path as octets, one character per octet, for RFC 9309 2.2.2 comparison. A %XX escape of an
    unreserved ASCII character (A-Z a-z 0-9 - . _ ~) is decoded to that character; every other %XX escape stays an
    escaped octet, shown as chr(0x100 + octet), so it never equals the raw character and hex case does not matter;
    raw non-ASCII becomes its UTF-8 octets, also escaped (a lone surrogate as its surrogatepass octets); a "%" that
    starts no escape is the escaped octet 0x25; raw ASCII is itself. Nothing is decoded to Unicode."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "%" and i + 3 <= n and _HEX2.fullmatch(text, i + 1, i + 3):
            b = int(text[i + 1:i + 3], 16)
            out.append(chr(b) if b < 0x80 and chr(b) in _UNRESERVED else chr(0x100 + b))
            i += 3
            continue
        if ch == "%":
            out.append(chr(0x125))
        elif ch.isascii():
            out.append(ch)
        else:
            out.extend(chr(0x100 + b) for b in ch.encode("utf-8", "surrogatepass"))
        i += 1
    return "".join(out)


def compile_rule(pattern: str) -> tuple:
    """(pieces, anchored): the rule split at every "*" (a literal "*" is only ever written "%2A"), each piece as
    octets; a final "$" anchors the end."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    return tuple(octets(piece) for piece in body.split("*")), anchored


def matches(rule: tuple, path: str) -> bool:
    """Does the compiled rule match the octet path? No regex: the first piece is a prefix, each later piece is found
    leftmost after the previous one (greedy-leftmost is exact for "*"-only patterns), and with "$" the last piece is a
    suffix starting at or after that point. About O(rule + path) per rule with str.find."""
    pieces, anchored = rule
    if not path.startswith(pieces[0]):
        return False
    if len(pieces) == 1:
        return len(path) == len(pieces[0]) if anchored else True
    pos = len(pieces[0])
    for piece in pieces[1:-1]:
        at = path.find(piece, pos)
        if at < 0:
            return False
        pos = at + len(piece)
    last = pieces[-1]
    if anchored:
        return path.endswith(last) and len(path) - len(last) >= pos
    return path.find(last, pos) >= 0


_ROBOTS_TXT = "/robots.txt"


# how many edits from each directive still read as it: 1 for the short "allow" (2 caught "All", "Flow", "Below")
_DIRECTIVE_EDITS = {"useragent": 2, "allow": 1, "disallow": 2}
# what may stand for the colon on a line that has none: whitespace, "=", and look-alike colons
_NO_COLON_SPLIT = re.compile("[\\s=\uff1a\ufe55\u2236\u0589\ua789\ufe13\u02d0\ua4fd\u0703\u05c3\u2982\ufe30]+")
# what a lenient reader takes a key that STARTS with these for (Google's robots.cc typo list, from the reviewer's
# memory of it: UNVERIFIED here)
_DIRECTIVE_STEMS = ("useragent", "allow", "disallow", "dissallow", "dissalow", "disalow", "diasllow", "disallaw")
# characters other readers (Python's splitlines: Wave 1, urllib.robotparser) end a line at; RFC 9309 does not
LINE_SEPARATORS = frozenset("\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


def _within_edits(a: str, b: str, limit: int) -> bool:
    """Levenshtein distance of at most ``limit`` (insert, delete, substitute), with an early length cut."""
    if abs(len(a) - len(b)) > limit:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= limit


def _looks_like_directive(letters: str) -> bool:
    """An unknown key that a lenient reader may take as user-agent, allow or disallow. Its letters (folded, letters
    only) match when they: start with a directive or a known typo stem (``_DIRECTIVE_STEMS``: "Disalowed",
    "Dissallowing"); share 4 or more leading letters with a stem ("Disa", "Allox"); are within two edits of
    user-agent or disallow, or one of allow, as a whole word ("Disalow"); or have a first 5-10 letters within those
    edits of the directive's first 5-10 letters, whatever follows ("Dixalow-all")."""
    if not letters:
        return False
    if any(letters.startswith(d) or _common_prefix(letters, d) >= 4 for d in _DIRECTIVE_STEMS):
        return True
    for d, n in _DIRECTIVE_EDITS.items():
        if _within_edits(letters, d, n):
            return True
        if any(_within_edits(letters[:k], d[:k], n) for k in range(5, min(10, len(d), len(letters)) + 1)):
            return True
    return False


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _star_like(value: str) -> bool:
    """A malformed user-agent value with "*" or a look-alike of it anywhere once invisible characters and whitespace
    are set aside, or a "%2A" escape."""
    t = "".join(c for c in unicodedata.normalize("NFKC", value) if not (_odd(c) or c.isspace()))
    return any(c in STAR_LIKE for c in t) or "%2a" in t.lower() or "%252a" in t.lower()


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", _FOLD.fold_cased(text))


_TOKEN_LETTERS = {name: _letters(name) for name in CRAWLERS}


@dataclass
class _View:
    over_limits: bool = False
    suspect_all: bool = False
    line_separator: bool = False
    long_line: bool = False
    parsed: Optional[robots_parser.Robots] = None
    suspect_groups: set = field(default_factory=set)
    ambiguous: set = field(default_factory=set)
    partial: set = field(default_factory=set)
    cache: dict = field(default_factory=dict)
    compiled: dict = field(default_factory=dict)


def _read(text: str) -> _View:
    view = _View()
    if len(text) > MAX_BYTES or len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        view.over_limits = True
        return view
    view.line_separator = any(ch in LINE_SEPARATORS for ch in text)
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = _EOL.split(text)
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_LINES:
        view.over_limits = True
        return view
    view.long_line = any(len(line) > MAX_LINE_BYTES // 4 and len(line.encode("utf-8", "surrogatepass")) > MAX_LINE_BYTES
                         for line in lines)
    out, groups, in_agents, rule_lines = [], 0, False, 0
    for raw in lines:
        body = raw.split("#", 1)[0].strip(" \t")
        if not body:
            continue
        if ":" not in body:
            first = [w for w in _NO_COLON_SPLIT.split(body, 1) if w]
            if first and _looks_like_directive(_letters(first[0])):
                view.suspect_all = True        # "Disallow /", "Disalow /x", "Disallow=/x": a lenient reader's directive
            continue
        key, value = body.split(":", 1)
        key, value = key.strip(" \t"), value.strip(" \t")
        kind = _KEYS.get(key.lower()) if key.isascii() else None
        if kind == "user-agent":
            value = value.strip(_UA_STRIP)
            m = _AGENT.fullmatch(value)
            if m:
                token = m.group(1) or "*"
                for name in CRAWLERS:
                    if token == "*":
                        continue
                    if token.lower() != name.lower() and _letters(token) == _TOKEN_LETTERS[name]:
                        view.ambiguous.add(name)
                    elif token.lower() == name.lower() and token != value:
                        view.ambiguous.add(name)    # "ClaudeBot/1.0": RFC grammar says not this group, Google strips
                    elif _letters(token) and _letters(token) != _TOKEN_LETTERS[name] \
                            and _letters(token) in _TOKEN_LETTERS[name]:
                        view.partial.add(name)      # "Claude", "SearchBot", "bot": an operator may mean this crawler
                out.append("user-agent: " + value)
            else:
                folded = _letters(value)
                view.ambiguous.update(n for n in CRAWLERS if _TOKEN_LETTERS[n] in folded)
                run = _letters(_LEADING_TOKEN.match(value).group(0))   # Google reads the leading [A-Za-z_-] run
                view.partial.update(n for n in CRAWLERS
                                    if run and run != _TOKEN_LETTERS[n] and run in _TOKEN_LETTERS[n])
                if _star_like(value):
                    view.ambiguous.update(CRAWLERS)    # "* all", "*/1.0", NBSP + "*": may be the global group
                out.append("user-agent: " + _PLACEHOLDER)
            if not in_agents:
                groups += 1
            in_agents = True
        elif kind in ("allow", "disallow"):
            rule_lines += 1
            in_agents = False
            if not groups:
                continue                       # a rule before any user-agent line belongs to no group
            if any(_odd(c) for c in value) or len(value) > MAX_RULE or value.count("*") > MAX_STARS \
                    or _bad_escape(value):
                view.suspect_groups.add(groups - 1)
                out.append("allow:")           # a no-op rule keeps the group structure
            else:
                out.append(f"{kind}: {value}")
        elif _looks_like_directive(_letters(key)):
            view.suspect_all = True            # hidden, prefixed or misspelt: "Dis\u00adallow", "Disallowed", "Disalow"
    if rule_lines > MAX_RULE_LINES:
        view.over_limits = True
        return view
    view.parsed = robots_parser.parse("\n".join(out) + "\n")
    if len(view.parsed.groups) != groups:
        raise ValueError("robots.txt could not be read consistently")
    return view


def encoded_length(pattern: str) -> int:
    """Specificity, RFC 9309 2.2.2 ("percent-encoded prior to comparison"): the length of the canonical encoded form.
    An escape of an unreserved character decodes to 1; every other octet (a kept %XX escape, raw non-ASCII as UTF-8, a
    "%" that starts no escape) is written %XX and counts 3; raw ASCII, "*" and "$" count 1."""
    n, i, size = len(pattern), 0, 0
    while i < n:
        ch = pattern[i]
        if ch == "%" and i + 3 <= n and _HEX2.fullmatch(pattern, i + 1, i + 3):
            b = int(pattern[i + 1:i + 3], 16)
            size += 1 if b < 0x80 and chr(b) in _UNRESERVED else 3
            i += 3
            continue
        size += 3 if ch == "%" else 1 if ch.isascii() else 3 * len(ch.encode("utf-8", "surrogatepass"))
        i += 1
    return size


# The specificity readings: the encoded one ranks (it is what 2.2.2's "percent-encoded prior to comparison" describes;
# robots.cc itself is checked separately as its own reading, ``rcc_blocked``); the decoded one
# (AEGIS round 3) and the as-written one (round 2) are checked, and any disagreement is review, never a guess.
READINGS = (("encoded", encoded_length), ("decoded", lambda p: len(octets(p))),
            ("written", lambda p: len(p.encode("utf-8", "surrogatepass"))))


MAX_LINE_BYTES = 16_663       # Google's parser cuts a line there (reviewer's emulation of robots.cc: UNVERIFIED)


def rcc_form(text: str) -> str:
    """A rule as a robots.cc-style reader compares it: raw non-ASCII written %XX (UTF-8), every existing escape's hex
    upper-cased, nothing decoded (so "%61" stays "%61", not "a"); raw ASCII, "*" and "$" as they are. A path is
    compared exactly as given (its escapes are not upper-cased)."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "%" and i + 3 <= n and _HEX2.fullmatch(text, i + 1, i + 3):
            out.append("%" + text[i + 1:i + 3].upper())
            i += 3
            continue
        out.append(ch if ch.isascii() else "".join(f"%{b:02X}" for b in ch.encode("utf-8", "surrogatepass")))
        i += 1
    return "".join(out)


def rcc_blocked(rules: list, path: str) -> bool:
    """Is ``path`` blocked under the robots.cc-style reading: literal comparison of ``rcc_form`` rules against the
    path as given, with "*" and "$"; an allow whose last "/"-segment starts with "index.htm" ("index.html",
    "index.html$", "index.html?x", "index.htm*", "index.html.gz") also allows its directory exactly ("/x/$"); the
    longest rule by escaped length wins, allow on a tie; an empty disallow matches nothing."""
    best = None
    for allow, pattern in rules:
        if pattern == "" and not allow:
            continue
        form = rcc_form(pattern)
        forms = [form]
        slash = form.rfind("/")
        if allow and slash >= 0 and form.startswith("/index.htm", slash):    # "index.html$", "index.html?x", ...
            forms.append(form[:slash + 1] + "$")
        for f in forms:
            anchored = f.endswith("$")
            if not matches((tuple((f[:-1] if anchored else f).split("*")), anchored), path):
                continue
            if best is None or len(f) > best[0] or (len(f) == best[0] and allow and not best[1]):
                best = (len(f), allow)
    return best is not None and not best[1]


def _winner(matching: list, measure) -> Optional[str]:
    best = None
    for allow, pattern in matching:
        size = measure(pattern)
        if best is None or size > best[0] or (size == best[0] and allow and not best[1]):
            best = (size, allow, pattern)
    return None if best is None or best[1] else best[2]


def _decide(view: _View, rules: list, path: str) -> tuple:
    """("allowed", None), ("blocked", winning disallow pattern) or ("ambiguous", None) for ``path``. The longest
    matching rule wins, allow on a tie, under each of ``READINGS``; when the readings do not all give the same
    allow / block answer the path is ambiguous. An empty disallow matches nothing; the literal path /robots.txt is
    always allowed. Matching is ``matches`` on octets, never Wave 1's regex matcher."""
    p = octets(path)
    if path == _ROBOTS_TXT:                     # the literal path only; "/%72obots.txt" is judged like any path
        return "allowed", None
    matching = []
    for allow, pattern in rules:
        if pattern == "" and not allow:
            continue
        compiled = view.compiled.get(pattern)
        if compiled is None:
            compiled = view.compiled[pattern] = compile_rule(pattern)
        if matches(compiled, p):
            matching.append((allow, pattern))
    winners = [_winner(matching, measure) for _name, measure in READINGS]
    if len({w is None for w in winners}) > 1:
        return "ambiguous", None
    return ("allowed", None) if winners[0] is None else ("blocked", winners[0])


def _robots_layer(robots: Optional[dict], view: Optional[_View], name: str, paths: tuple) -> tuple:
    """(reasons, blocked paths, evidence) for one crawler."""
    if robots is None:
        return {"robots_not_fetched"}, set(), ["robots.txt was not fetched"]
    st = robots["status"]
    if 300 <= st < 400 or (200 <= st < 300 and robots["redirects"] > MAX_REDIRECTS_FOLLOWED):
        return {"robots_redirect_unresolved"}, set(), [f"robots.txt status {st} after {robots['redirects']} redirects"]
    if st == 429:
        return {"robots_rate_limited"}, set(), ["robots.txt status 429"]
    if 400 <= st < 500:
        return set(), set(), [f"robots.txt status {st}: every path allowed (RFC 9309 2.3.1.3)"]
    if st >= 500:
        return {"robots_unreachable"}, set(paths), [f"robots.txt status {st}: complete disallow (RFC 9309 2.3.1.4)"]
    if view.over_limits:
        return {"robots_over_limits"}, set(), ["robots.txt is over the size, line or rule limits"]
    parsed = view.parsed
    rules, kind = parsed.group_for(name)
    mine = tuple(i for i, g in enumerate(parsed.groups)
                 if (kind == "named" and any(a.lower() == name.lower() for a in g.agents))
                 or (kind == "star" and "*" in g.agents))
    reasons, evidence = set(), []
    if view.long_line:
        reasons.add("long_line")
        evidence.append(f"robots.txt has a line over {MAX_LINE_BYTES} bytes, which Google's parser cuts")
    if view.line_separator:
        reasons.add("line_separator")
        evidence.append("robots.txt holds a character other readers end a line at (VT, FF, FS-RS, NEL, U+2028/9)")
    if view.suspect_all or any(i in view.suspect_groups for i in mine):
        reasons.add("robots_suspect_rule")
        evidence.append("a rule or key in the group that applies cannot be read the same way by every crawler")
    if name in view.ambiguous or (name in view.partial and kind != "named"):
        reasons.add("robots_ambiguous_user_agent")
        evidence.append(f"a user-agent line may be meant for {name} but does not name it exactly")
    if reasons:
        return reasons, set(), evidence
    blocked = set()
    for path in paths:
        if _bad_escape(path):
            reasons.add("path_ambiguous_encoding")
            evidence.append(f"{path}: a reserved character is percent-encoded")
            continue
        key = (mine, path)
        if key not in view.cache:
            view.cache[key] = _decide(view, rules, path)
        outcome, rule = view.cache[key]
        if outcome != "ambiguous" and path != _ROBOTS_TXT:     # the literal /robots.txt: allowed in both
            rkey = ("rcc", mine, path)
            if rkey not in view.cache:
                view.cache[rkey] = rcc_blocked(rules, path)
            if view.cache[rkey] != (outcome == "blocked"):
                reasons.add("reader_disagreement")
                evidence.append(f"robots.txt {path}: a robots.cc-style reader decides the other way")
                continue
        if outcome == "blocked":
            blocked.add(path)
            evidence.append(f"robots.txt {path}: disallow: {rule} ({kind} group)")
        elif outcome == "ambiguous":
            reasons.add("specificity_ambiguous")
            evidence.append(f"robots.txt {path}: the winning rule depends on how octets are counted")
    if blocked:
        reasons.add("robots_disallowed")
    return reasons, blocked, evidence


# ---------------------------------------------------------------- HTTP and edge
def _http_layer(baseline: Optional[dict], entry: dict) -> tuple:
    if baseline is None:
        return {"baseline_not_fetched"}, ["no baseline response"]
    if not 200 <= baseline["status"] < 300:
        return {"baseline_not_ok"}, [f"baseline status {baseline['status']}: the site is not answering anyone"]
    probe, edge = entry["probe"], entry["edge"]
    out = set()
    if probe is None:
        out.add("probe_not_fetched")
    if edge is None:
        out.add("edge_not_reported")
    if out:
        return out, ["a dependency did not report"]
    mitigated = probe["headers"].get("cf-mitigated")
    shown = f"probe ({probe['identity']}) status {probe['status']}"
    value = None if mitigated is None else mitigated.strip(" \t")
    if value is not None and value.lower() != "challenge":
        return {"probe_inconclusive"}, [f"{shown}, cf-mitigated: {value[:64]!r}"]
    if mitigated is not None or probe["status"] in (401, 403):
        kind = "denied"
    elif 200 <= probe["status"] < 300:
        kind = "ok"
    else:
        return {"probe_inconclusive"}, [shown]
    if mitigated is not None:
        shown += ", cf-mitigated: challenge"
    blocks = [(layer, rule, action) for layer, rule, action in edge if action in BLOCK_ACTIONS]
    if blocks:
        if kind == "ok":
            return {"probe_conflict"}, [shown] + [f"{lay} rule {r}: {a}" for lay, r, a in blocks]
        return {f"{layer}_blocks" for layer, _r, _a in blocks}, [shown] + [f"{lay} rule {r}: {a}"
                                                                         for lay, r, a in blocks]
    if kind == "denied":
        return {"probe_denied" if probe["identity"] == "verified" else "spoofed_probe_denied"}, [shown]
    return set(), [shown]


# ---------------------------------------------------------------- the gate
def _googlebot_note(view: Optional[_View], paths: tuple) -> tuple:
    """Information only: Google-Extended is a policy token and its content comes from Googlebot's crawl, so when a
    Googlebot group of its own blocks a path, say so beside a reachable Google-Extended result."""
    if view is None or view.parsed is None or view.over_limits:
        return ()
    rules, kind = view.parsed.group_for("Googlebot")
    if kind != "named":
        return ()
    held = [p for p in paths if not _bad_escape(p) and _decide(view, rules, p)[0] == "blocked"]
    return (f"Googlebot is blocked on {', '.join(sorted(held))}: Google-Extended content comes from Googlebot's "
            "crawl, so those paths are not gathered",) if held else ()


def _finding(want: str, verdict: str) -> str:
    if verdict == "review":
        return "person_checks"
    if verdict == "blocked":
        return "ok" if want == "block" else "blocked_but_wanted"
    return "ok" if want == "allow" else "reachable_but_unwanted"


def evaluate(config: dict) -> GateReport:
    """Judge one site config. Malformed input raises ValueError (and nothing else); the input is never changed."""
    try:
        return _evaluate(config)
    except ValueError:
        raise
    except Exception as exc:            # a hostile object anywhere: the config cannot be read
        raise ValueError("the config cannot be read") from exc


def _evaluate(config: dict) -> GateReport:
    _keys(config, "config", {"config_id", "paths", "robots", "baseline", "crawlers"}, frozenset({"site"}))
    cid = _text(config["config_id"], "config_id")
    if "site" in config and (type(config["site"]) is not str or len(config["site"]) > 2048):
        raise ValueError("site must be text")
    paths = _paths(config["paths"])
    robots = _robots(config["robots"])
    baseline = _response(config["baseline"], "baseline", False)
    crawlers = _crawlers(config["crawlers"])
    view = _read(robots["text"]) if robots is not None and 200 <= robots["status"] < 300 \
        and robots["redirects"] <= MAX_REDIRECTS_FOLLOWED else None
    verdicts, handoffs = [], []
    for name in CRAWLERS:
        if name not in crawlers:
            continue
        entry = crawlers[name]
        reasons, blocked, evidence = _robots_layer(robots, view, name, paths)
        if name not in POLICY_ONLY:
            h_reasons, h_evidence = _http_layer(baseline, entry)
            reasons |= h_reasons
            evidence += h_evidence
        verdict = "blocked" if reasons & BLOCKING else "review" if reasons else "reachable"
        if entry["want"] == "block" and reasons & PER_PATH_REVIEW and not reasons & WHOLE_SITE_BLOCKS:
            verdict = "review"      # a path the client wants blocked may be reachable: never "blocked / ok"
        finding = _finding(entry["want"], verdict)
        handoff = None
        if finding == "blocked_but_wanted":
            handoff = Handoff(name, "allow", tuple(sorted({FIX_LAYER[r] for r in reasons & BLOCKING})))
        elif finding == "reachable_but_unwanted":
            handoff = Handoff(name, "block", ("robots",))
        if handoff:
            handoffs.append(handoff)
        notes = _googlebot_note(view, paths) if name == "Google-Extended" and verdict == "reachable" else ()
        verdicts.append(CrawlerVerdict(name, entry["want"], verdict, finding, tuple(sorted(reasons)),
                                       tuple(sorted(blocked)), tuple(evidence), handoff, notes))
    return GateReport(cid, tuple(verdicts), tuple(handoffs))
