"""Independent re-derivation of SEO-C3's answers from the subject data alone: its own RFC 9309 reader (line ends,
groups, longest match with ``*`` and ``$``), the gate's review rules, and the HTTP / edge rules. It shares nothing with
the gate or the generator beyond ``common.py`` and the look-alike fold (``lookalikes.py``, a byte-identical copy of
seo-py's, so both read user-agent letters the same way; AEGIS C3 round 3).

The rules it applies, per crawler (the spec's allow / block verdict plus the inverted default):

robots.txt
- not fetched: review (``robots_not_fetched``); a 3xx final status, or more than 5 redirects followed: review
  (``robots_redirect_unresolved``; RFC 9309 2.3.1.2 asks crawlers to follow at least five); 429: review
  (``robots_rate_limited``); any other 4xx: every path allowed (2.3.1.3); 5xx: every path blocked
  (``robots_unreachable``, 2.3.1.4);
- 2xx: the body is UTF-8 (invalid bytes arrive as lone surrogates). Over 512,000 bytes, over 20,000 lines or over
  4,096 allow / disallow lines: review (``robots_over_limits``). A leading BOM is ignored. Lines end at CR, LF or CRLF
  only. ``#`` starts a comment. Keys: exactly user-agent, allow, disallow (any case); any other
  record is ignored and does not end a run of user-agent lines (2.2.4). A key that is none of these nor a known record
  (``KNOWN_RECORDS``) but whose folded letters share 4 or more leading letters with user-agent, allow, disallow or a
  Google typo stem (``near_directive``: narrower than the gate's rule and written separately; the gate is at least
  as broad), also as the first word
  of a line with no colon (cut at any whitespace, "=" or a look-alike colon): review for every crawler
  (``robots_suspect_rule``). VT, FF, FS, GS, RS, NEL, U+2028 or U+2029 anywhere: review for every crawler
  (``line_separator``);
- a user-agent value, stripped of space, tab, VT and FF, is exactly ``*`` or a token of letters, "_" and "-",
  optionally followed by "/version". A token that is not the crawler's but has the crawler's letters (case, "-" and
  "_" aside), or a malformed value whose folded letters (the gate's look-alike fold, vendored as ``lookalikes.py``)
  contain the crawler's, or a malformed value holding ``*``, a look-alike of it, "%2A" or "%252A" (every crawler):
  review
  (``robots_ambiguous_user_agent``). A malformed value addresses no crawler;
- a rule holding a control, line-separator, invisible (format or default-ignorable) or surrogate character, U+2800,
  or any whitespace but space and tab, longer than 2,000 characters, with more
  than two ``*``, or with a percent escape of a reserved or other non-unreserved ASCII character, in a group that
  applies to the crawler: review (``robots_suspect_rule``);
- otherwise per path: a path with such an escape is ``path_ambiguous_encoding``; else the crawler's named groups
  (merged), or the ``*`` groups, or none; specificity is the canonical encoded length (unreserved escape 1, every
  other octet 3), allow on a tie, and when the decoded or as-written count gives another answer the path is
  ``specificity_ambiguous``; an empty disallow matches nothing (matching is octet by octet), the literal path
  /robots.txt is always allowed (not "/%72obots.txt"); a disallowed path is ``robots_disallowed``; a path the
  robots.cc-style reading (``robots_cc_blocks``: literal characters, upper-case rule hex, raw non-ASCII as %XX,
  nothing decoded, an allow whose last segment starts with index.htm allows its directory, escaped length ranks, allow
  on a tie) decides otherwise is ``reader_disagreement``. A line over 16,663 UTF-8 bytes: ``long_line`` for every
  crawler. A malformed user-agent value's leading [A-Za-z_-] run is a partial token when its letters are a proper
  part of a crawler's;
HTTP (not Google-Extended, which sends no requests)
- no baseline: ``baseline_not_fetched``; a baseline that is not 2xx: ``baseline_not_ok`` (nothing else is judged);
- no probe: ``probe_not_fetched``; no edge results: ``edge_not_reported`` (nothing else is judged);
- the probe is denied (a ``cf-mitigated: challenge`` header at any status, or 401 / 403), ok (2xx), or inconclusive
  (anything else, or another ``cf-mitigated`` value): inconclusive is ``probe_inconclusive``; an edge layer whose action
  is block or a challenge with a denied probe is ``<layer>_blocks``, with an ok probe ``probe_conflict``; no edge block
  and a denied probe is ``probe_denied`` when verified and ``spoofed_probe_denied`` when spoofed.
The verdict is blocked when any reason is a block, review when any other reason stands, reachable otherwise; with
want=block, a per-path ambiguity (specificity, encoding or reader disagreement) is review unless a whole-site block
covers every path.
"""

from __future__ import annotations

import base64
import re
import unicodedata

from . import common, lookalikes

NAMES = ("OAI-SearchBot", "PerplexityBot", "Google-Extended", "ClaudeBot", "Bingbot")
BLOCKS = {"robots_disallowed", "robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks", "probe_denied"}
UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
TOKEN = re.compile(r"(\*)|([A-Za-z_-]+)(/[!-~]*)?")
ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
FOLD = lookalikes.Table()          # the gate's fold, from a byte-identical vendored copy (tests pin the bytes)
STARS = ("*\uff0a\ufe61\u2217\u204e\u066d\u2731\u2732\u2733\u273a\u2722\u22c6\u2055\u2042\u2051\u229b\ua673\u273b"
         "\u273d\u274b\u2736\u20f0\U0001031f")


def letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", FOLD.fold_cased(text))


def odd_char(ch: str) -> bool:
    if ch in " \t":
        return False
    return unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") or ch.isspace() or ch == "\u2800" or \
        lookalikes.is_invisible(ch)


# The oracle's key rule (AEGIS C3 round 6) is NARROWER than the gate's and written separately (round 7: a measured
# strict subset; the gate is at least as broad, so for key forms the oracle can only catch gate misses inside this
# narrower rule): any key that is
# not exactly user-agent / allow / disallow or a known other record, and shares 4 or more leading letters with a
# directive or one of Google's typo stems once non-letters are removed, is review for every crawler.
STEMS = ("useragent", "allow", "disallow", "dissallow", "dissalow", "disalow", "diasllow", "disallaw")
KNOWN_RECORDS = ("sitemap", "crawl-delay", "host", "clean-param", "request-rate", "visit-time", "noindex")


def near_directive(word: str) -> bool:
    for stem in STEMS:
        shared = 0
        while shared < min(len(word), len(stem)) and word[shared] == stem[shared]:
            shared += 1
        if shared >= 4:
            return True
    return False


def starry(value: str) -> bool:
    kept = [ch for ch in unicodedata.normalize("NFKC", value) if not odd_char(ch) and not ch.isspace()]
    flat = "".join(kept).lower()
    return any(ch in STARS for ch in kept) or "%2a" in flat or "%252a" in flat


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


def encoded_size(value: str) -> int:
    """The canonical percent-encoded form's length: an unreserved escape is 1 character, every other octet 3."""
    return sum(1 if o < 256 else 3 for o in norm(value))     # norm marks every escaped octet as 256 + octet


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


def cc_text(value: str) -> list:
    """A rule as robots.cc compares it, as a list of characters: escapes kept with upper-case hex, raw non-ASCII as
    %XX of its UTF-8 bytes, nothing decoded."""
    out, i = [], 0
    while i < len(value):
        m = ESCAPE.match(value, i)
        if m:
            out += ["%", *m.group(1).upper()]
            i = m.end()
        elif value[i].isascii():
            out.append(value[i])
            i += 1
        else:
            for b in value[i].encode("utf-8", "surrogatepass"):
                out += ["%", *f"{b:02X}"]
            i += 1
    return out


def cc_match(pattern: list, path: str) -> bool:
    """Literal match of a robots.cc pattern (list of characters, "*" any run, a final "$" the end) by dynamic
    programming; prefix match otherwise."""
    anchored = bool(pattern) and pattern[-1] == "$"
    pat = pattern[:-1] if anchored else pattern
    live = [True] + [False] * len(path)            # live[j]: the pattern so far can end at path position j
    for ch in pat:
        if ch == "*":
            seen, nxt = False, []
            for j in range(len(path) + 1):
                seen = seen or live[j]
                nxt.append(seen)
            live = nxt
        else:
            live = [False] + [live[j] and path[j] == ch for j in range(len(path))]
    return live[len(path)] if anchored else any(live)


def robots_cc_blocks(rules: list, path: str) -> bool:
    """The robots.cc-style reading of one path: literal matching of ``cc_text`` rules against the path as given; an
    allow whose text from its last "/" starts with /index.htm also allows its directory exactly; the longest rule by
    escaped length wins, allow on a tie; an empty disallow matches nothing."""
    best = None
    for allow, value in rules:
        if value == "" and not allow:
            continue
        candidates = [cc_text(value)]
        joined = "".join(candidates[0])
        cut = joined.rfind("/")
        if allow and cut != -1 and joined[cut:cut + 10] == "/index.htm":
            candidates.append(list(joined[:cut + 1]) + ["$"])
        for pat in candidates:
            if cc_match(pat, path) and (best is None or len(pat) > best[0] or (len(pat) == best[0] and allow)):
                best = (len(pat), allow)
    return best is not None and not best[1]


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
    partial = set()
    for raw in lines:
        body = raw.split("#", 1)[0].strip(" \t")
        if not body:
            continue
        if ":" not in body:
            words = [w for w in re.split(r"[\s=\uff1a\ufe55\u2236\u0589\ua789]+", body) if w]
            if words and near_directive(letters(words[0])):
                suspect_all = True
            continue
        key, value = body.split(":", 1)
        key, value = key.strip(" \t"), value.strip(" \t")
        k = key.lower() if key.isascii() else None
        if k == "user-agent":
            value = value.strip(" \t\x0b\x0c")
            m = TOKEN.fullmatch(value)
            agent = (m.group(1) or m.group(2)) if m else None
            for n in NAMES:
                if m and agent != "*" and agent.lower() != n.lower() and letters(agent) == letters(n):
                    ambiguous[n] = True
                if m and agent != "*" and agent.lower() == n.lower() and m.group(3):
                    ambiguous[n] = True                     # a versioned token: readers disagree
                if m and agent != "*" and letters(agent) and len(letters(agent)) < len(letters(n)) \
                        and letters(agent) in letters(n):
                    partial.add(n)                          # a part of the crawler's token
                if not m and (letters(n) in letters(value) or starry(value)):
                    ambiguous[n] = True
                if not m:
                    lead = letters(re.match(r"[A-Za-z_-]*", value).group(0))
                    if lead and len(lead) < len(letters(n)) and lead in letters(n):
                        partial.add(n)                      # Google reads the leading token run: a part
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
        elif k not in KNOWN_RECORDS and near_directive(letters(key)):
            suspect_all = True
    if rule_lines > 4096:
        return True, False, [], {}
    for n in partial:
        if not any(a is not None and a.lower() == n.lower() for g in groups for a in g[0]):
            ambiguous[n] = True                             # only when the crawler has no exact group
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
    if any(ch in "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029" for ch in text):
        reasons.add("line_separator")                 # other readers end a line there: every crawler, review
    body = text[1:] if text.startswith("\ufeff") else text
    if any(len(line.encode("utf-8", "surrogatepass")) > 16_663 for line in re.split(r"\r\n|\r|\n", body)):
        reasons.add("long_line")                      # Google's parser cuts such a line: every crawler, review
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
        if path == "/robots.txt":                          # as written; "/%72obots.txt" is judged
            continue
        hits = [(allow, value) for allow, value, _odd in (rule for g in mine for rule in g[1])
                if not (value == "" and not allow) and glob(value, path)]
        outcomes = set()
        for measure in (encoded_size, lambda v: len(norm(v)), lambda v: len(v.encode("utf-8", "surrogatepass"))):
            best = None
            for allow, value in hits:
                size = measure(value)
                if best is None or size > best[0] or (size == best[0] and allow):
                    best = (size, allow)
            outcomes.add(best is not None and not best[1])
        if len(outcomes) > 1:
            reasons.add("specificity_ambiguous")          # the readings of 2.2.2 disagree: a person checks
        elif robots_cc_blocks([(a, v) for a, v, _o in (rule for g in mine for rule in g[1])], path) \
                != (True in outcomes):
            reasons.add("reader_disagreement")            # a robots.cc-style reader decides the other way
        elif outcomes == {True}:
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
        if cfg["crawlers"][name]["want"] == "block" \
                and reasons & {"specificity_ambiguous", "path_ambiguous_encoding", "reader_disagreement"} \
                and not reasons & {"robots_unreachable", "cdn_blocks", "waf_blocks", "bot_fight_blocks",
                                   "probe_denied"}:
            verdict = "review"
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
