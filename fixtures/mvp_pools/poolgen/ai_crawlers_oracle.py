"""Independent re-derivation of SEO-C3's answers from the subject data alone: its own RFC 9309 reader (line ends,
groups, longest match with ``*`` and ``$``), the gate's review rules, and the HTTP / edge rules. It shares nothing with
the gate or the generator beyond ``common.py``.

The rules it applies, per crawler (the spec's allow / block verdict plus the inverted default):

robots.txt
- not fetched: review (``robots_not_fetched``); a 3xx final status, or more than 5 redirects followed: review
  (``robots_redirect_unresolved``; RFC 9309 2.3.1.2 asks crawlers to follow at least five); 429: review
  (``robots_rate_limited``); any other 4xx: every path allowed (2.3.1.3); 5xx: every path blocked
  (``robots_unreachable``, 2.3.1.4);
- 2xx: the body is UTF-8 (invalid bytes arrive as lone surrogates). Over 512,000 bytes, over 20,000 lines or over 4,096
  allow / disallow lines: review (``robots_over_limits``). A leading BOM is ignored. Lines end at CR, LF or CRLF only.
  ``#`` starts a comment. Keys: user-agent (also "useragent", "_" for "-", any case), allow, disallow; any other
  record is ignored and does not end a run of user-agent lines (2.2.4). A key that is none of these but reads as one
  once invisible characters and look-alikes are folded: review for every crawler (``robots_suspect_rule``);
- a user-agent value is ``*`` or a token of letters, "_" and "-", optionally followed by "/version". A token that is
  not the crawler's but has the crawler's letters (case, "-" and "_" aside), or a malformed value whose folded letters
  contain the crawler's, or a malformed value starting with ``*`` (every crawler): review
  (``robots_ambiguous_user_agent``). A malformed value addresses no crawler;
- a rule holding a control, line-separator, invisible (format or default-ignorable) or surrogate character, U+2800,
  or any whitespace but space and tab, longer than 2,000 characters, with more
  than two ``*``, or with a percent escape of a reserved or other non-unreserved ASCII character, in a group that
  applies to the crawler: review (``robots_suspect_rule``);
- otherwise per path: a path with such an escape is ``path_ambiguous_encoding``; else the crawler's named groups
  (merged), or the ``*`` groups, or none; the matching rule with the most UTF-8 octets as written wins, allow on a
  tie, an empty disallow matches nothing (matching is octet by octet: unreserved escapes decoded, every
  other escape and raw non-ASCII kept as escaped octets), /robots.txt is always allowed; a disallowed path is
  ``robots_disallowed``.
HTTP (not Google-Extended, which sends no requests)
- no baseline: ``baseline_not_fetched``; a baseline that is not 2xx: ``baseline_not_ok`` (nothing else is judged);
- no probe: ``probe_not_fetched``; no edge results: ``edge_not_reported`` (nothing else is judged);
- the probe is denied (a ``cf-mitigated: challenge`` header at any status, or 401 / 403), ok (2xx), or inconclusive
  (anything else, or another ``cf-mitigated`` value): inconclusive is ``probe_inconclusive``; an edge layer whose action
  is block or a challenge with a denied probe is ``<layer>_blocks``, with an ok probe ``probe_conflict``; no edge block
  and a denied probe is ``probe_denied`` when verified and ``spoofed_probe_denied`` when spoofed.
The verdict is blocked when any reason is a block, review when any other reason stands, reachable otherwise.
"""

from __future__ import annotations

import base64
import re
import unicodedata

from . import common

NAMES = ("OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot", "Bingbot")
BLOCKS = {"robots_disallowed", "robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks", "probe_denied"}
UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
CONFUSE = {"\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y", "\u0445": "x",
           "\u03bf": "o", "\u03c1": "p", "\u03b1": "a", "\u03b5": "e"}
TOKEN = re.compile(r"(\*|[A-Za-z_-]+)(/[!-~]*)?")
ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")


def letters(text: str) -> str:
    t = unicodedata.normalize("NFKC", "".join(ch for ch in text if not odd_char(ch) or ch in "\t "))
    t = "".join(CONFUSE.get(ch, ch) for ch in t)
    t = "".join(ch for ch in unicodedata.normalize("NFD", t) if unicodedata.category(ch) != "Mn").lower()
    return "".join(ch for ch in t if "a" <= ch <= "z")      # accents off ("\u00e9" reads as "e"), other letters out


# Unicode Default_Ignorable_Code_Point (DerivedCoreProperties.txt), the set the gate also treats as invisible
IGNORABLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
             (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
             (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
             (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))


def odd_char(ch: str) -> bool:
    if ch in " \t":
        return False
    return unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") or ch.isspace() or ch == "\u2800" or \
        any(lo <= ord(ch) <= hi for lo, hi in IGNORABLE)


def bad_escape(text: str) -> bool:
    return any(int(h, 16) < 0x80 and chr(int(h, 16)) not in UNRESERVED for h in ESCAPE.findall(text))


def norm(text: str) -> list:
    """Octets as a list of ints: a raw ASCII character is its code, an escape of an unreserved character is that
    character's code, every other escape, raw non-ASCII (as UTF-8) and a "%" that starts no escape are 256 + octet."""
    out, i = [], 0
    while i < len(text):
        m = ESCAPE.match(text, i)
        if m:
            b = int(m.group(1), 16)
            out.append(b if chr(b) in UNRESERVED else 256 + b)
            i = m.end()
            continue
        ch = text[i]
        if ch == "%":
            out.append(256 + 0x25)
        elif ch.isascii():
            out.append(ord(ch))
        else:
            out.extend(256 + b for b in ch.encode("utf-8", "surrogatepass"))
        i += 1
    return out


def glob(pattern: str, path: str) -> bool:
    """``*`` any run, a final ``$`` the end; prefix match otherwise. Dynamic programming over the pattern."""
    anchored = pattern.endswith("$")
    pat = []
    for k, piece in enumerate((pattern[:-1] if anchored else pattern).split("*")):
        pat += (["*"] if k else []) + norm(piece)
    p = norm(path)
    reach = {0}                                   # positions in p reachable after each pattern octet
    for ch in pat:
        if ch == "*":
            reach = set(range(min(reach), len(p) + 1)) if reach else set()
        else:
            reach = {i + 1 for i in reach if i < len(p) and p[i] == ch}
        if not reach:
            return False
    return len(p) in reach if anchored else True


def read_robots(text: str):
    """(over_limits, global_suspect, groups, ambiguous) where groups = [[agents], [(allow, value, suspect)]]."""
    if len(text) > 512_000 or len(text.encode("utf-8", "surrogatepass")) > 512_000:
        return True, False, [], {}
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = re.split(r"\r\n|\r|\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) > 20_000:
        return True, False, [], {}
    groups, ambiguous, suspect_all, rule_lines, in_agents = [], {n: False for n in NAMES}, False, 0, False
    for raw in lines:
        body = raw.split("#", 1)[0].strip(" \t")
        if not body or ":" not in body:
            continue
        key, value = body.split(":", 1)
        key, value = key.strip(" \t"), value.strip(" \t")
        k = key.lower().replace("_", "-") if key.isascii() else None
        if k in ("user-agent", "useragent"):
            m = TOKEN.fullmatch(value)
            agent = m.group(1) if m else None
            for n in NAMES:
                if m and agent != "*" and agent.lower() != n.lower() and letters(agent) == letters(n):
                    ambiguous[n] = True
                if not m and (letters(n) in letters(value) or value.startswith("*")):
                    ambiguous[n] = True
            if not in_agents:
                groups.append([[], []])
            groups[-1][0].append(agent)
            in_agents = True
        elif k in ("allow", "disallow"):
            rule_lines += 1
            in_agents = False
            if groups:
                odd = any(odd_char(ch) for ch in value) or len(value) > 2000 or value.count("*") > 2 \
                    or bad_escape(value)
                groups[-1][1].append((k == "allow", value, odd))
        elif letters(key) in ("useragent", "allow", "disallow"):
            suspect_all = True
    if rule_lines > 4096:
        return True, False, [], {}
    return False, suspect_all, groups, ambiguous


def robots_reasons(cfg: dict, name: str) -> tuple[set, set]:
    r, paths = cfg["robots"], cfg["paths"]
    if r is None:
        return {"robots_not_fetched"}, set()
    st = r["status"]
    if 300 <= st < 400 or (200 <= st < 300 and r["redirects"] > 5):
        return {"robots_redirect_unresolved"}, set()
    if st == 429:
        return {"robots_rate_limited"}, set()
    if 400 <= st < 500:
        return set(), set()
    if st >= 500:
        return {"robots_unreachable"}, set(paths)
    text = base64.b64decode("".join(r["body_b64_lines"])).decode("utf-8", "surrogateescape")
    over, suspect_all, groups, ambiguous = read_robots(text)
    if over:
        return {"robots_over_limits"}, set()
    named = [g for g in groups if any(a is not None and a.lower() == name.lower() for a in g[0])]
    mine = named or [g for g in groups if "*" in g[0]]
    reasons = set()
    if suspect_all or any(odd for g in mine for _a, _v, odd in g[1]):
        reasons.add("robots_suspect_rule")
    if ambiguous[name]:
        reasons.add("robots_ambiguous_user_agent")
    if reasons:
        return reasons, set()
    blocked = set()
    for path in paths:
        if bad_escape(path):
            reasons.add("path_ambiguous_encoding")
            continue
        if norm(path) == norm("/robots.txt"):
            continue
        best = None
        for allow, value, _odd in (rule for g in mine for rule in g[1]):
            if (value == "" and not allow) or not glob(value, path):
                continue
            size = len(value.encode("utf-8", "surrogatepass"))           # the most octets (2.2.2)
            if best is None or size > best[0] or (size == best[0] and allow):
                best = (size, allow)
        if best is not None and not best[1]:
            blocked.add(path)
    if blocked:
        reasons.add("robots_disallowed")
    return reasons, blocked


def http_reasons(cfg: dict, name: str) -> set:
    if name == "Google-Extended":
        return set()
    base, entry = cfg["baseline"], cfg["crawlers"][name]
    if base is None:
        return {"baseline_not_fetched"}
    if not 200 <= base["status"] < 300:
        return {"baseline_not_ok"}
    probe, edge = entry["probe"], entry["edge"]
    out = set()
    if probe is None:
        out.add("probe_not_fetched")
    if edge is None:
        out.add("edge_not_reported")
    if out:
        return out
    mitigated = [v.strip(" \t").lower() for k, v in probe["headers"].items() if k.lower() == "cf-mitigated"]
    if mitigated and mitigated != ["challenge"]:
        kind = "other"
    elif mitigated or probe["status"] in (401, 403):
        kind = "denied"
    elif 200 <= probe["status"] < 300:
        kind = "ok"
    else:
        kind = "other"
    if kind == "other":
        return {"probe_inconclusive"}
    layers = {f"{e['layer']}_blocks" for e in edge
              if e["action"] in ("block", "challenge", "js_challenge", "managed_challenge")}
    if layers:
        return layers if kind == "denied" else {"probe_conflict"}
    if kind == "denied":
        return {"probe_denied" if probe["identity"] == "verified" else "spoofed_probe_denied"}
    return set()


def derive(cfg: dict) -> dict:
    out = {}
    for name in NAMES:
        if name not in cfg["crawlers"]:
            continue
        rr, blocked = robots_reasons(cfg, name)
        reasons = rr | http_reasons(cfg, name)
        verdict = "blocked" if reasons & BLOCKS else "review" if reasons else "reachable"
        want = cfg["crawlers"][name]["want"]
        finding = "person_checks" if verdict == "review" else \
            ("ok" if want == "block" else "blocked_but_wanted") if verdict == "blocked" else \
            ("ok" if want == "allow" else "reachable_but_unwanted")
        out[name] = {"verdict": verdict, "finding": finding, "reasons": sorted(reasons),
                     "blocked_paths": sorted(blocked)}
    return out


def check(configs: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["config_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(c["config_id"] for c in configs):
        errors.append("answer rows do not match the configs one to one")
    for cfg in configs:
        k = by.get(cfg["config_id"])
        want = {"config_id": cfg["config_id"], "crawlers": derive(cfg)}
        if common.differs(k, want):
            errors.append(f"{cfg['config_id']}: key {k and k['crawlers']} vs derived {want['crawlers']}")
    return errors
