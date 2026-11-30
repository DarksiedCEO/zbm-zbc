"""
SEO-X2 — rank tracker (MVP spec v0.1, Search & Answer: national / state / city rank tracking). One job: given a
tracking task (a keyword at a location code, in a language, on a device, to a depth), the client's domain match rule
and the SERP pulls for it (the first pull and its re-pull, shaped like DataForSEO's Google Organic SERP results),
report the client's ORGANIC position, or say plainly why no number can be given. Deterministic, standard library
only, pure: no network, no clock, no randomness. **At MVP nothing is fetched**: the pulls are the input. There is
no live wiring; a fetcher, when one exists, defaults OFF and is not part of this module.

The inverted default. A position is reported only from a pull that passes EVERY check below; a pull that fails any
check is not read for a position, its features or its lookalikes, and its reasons are reported:
- ``malformed_payload``: the payload is not exactly the documented shape (an object whose ``status_code`` is an int
  and whose ``tasks`` is a list of exactly one object with an int ``status_code``; once both codes are 20000, a
  ``data`` object, a ``result`` list of exactly one object holding ``items`` (a list of at most ``MAX_ITEMS``
  objects, each with a text ``type`` and int ``rank_group`` and ``rank_absolute``), an int ``items_count``, text
  ``keyword`` and ``language_code`` and an int ``location_code`` in both ``result`` and ``data``, a text
  ``data.device``, ``spell`` null or an object with a text ``type``, and the feature and organic fields listed under
  "What is read"). bool is never read as int. Any other error while reading a payload is reported the same way;
- ``task_failed``: the payload's or the task's ``status_code`` is not 20000 (checked before the result is read);
- ``location_mismatch`` / ``language_mismatch``: ``location_code`` or ``language_code`` in the result OR in the
  task's ``data`` echo differs from the request (exact equality); ``device_mismatch``: ``data.device`` differs;
- ``keyword_mismatch``: the result's or the echo's keyword differs from the request after lower-casing A-Z (ASCII
  only: no Unicode case mapping or normalisation, so a Kelvin sign is not "k") and collapsing runs of ASCII
  whitespace to one space (a keyword longer than ``MAX_KEYWORD`` never matches);
- ``autocorrected``: ``spell`` is set with any ``type`` other than exactly ``did_you_mean`` (a suggestion; the
  results are still for the query typed). An unknown type fails closed;
- ``personalised``: the result carries a ``personalized`` field that is not exactly ``false``. DataForSEO results
  carry no such field (they are not signed-in searches, UNVERIFIED); its absence is read as not personalised;
- ``truncated``: ``items_count`` is not the number of items present, or fewer organic results are present than the
  depth asked for (a real SERP with fewer organic results than the depth is therefore never measured: fail closed);
- ``rank_inconsistent``: the items' ``rank_absolute`` values are not exactly 1..n in list order, or the organic
  items' ``rank_group`` values are not exactly 1..k in list order;
- ``bad_url``: an organic item's ``url`` is not a readable web address (below);
- ``item_domain_mismatch``: an organic item's ``domain`` field, read as a host, is not exactly the host of its url
  (the link is the evidence; a domain field naming the client over another site's link is never believed).
A pull with ``malformed_payload`` or ``task_failed`` has that one reason; any other failing pull lists every reason
that applies, sorted.

The client's match rule (``target``): ``None`` is ``no_match_rule``; otherwise ``{"domain": text, "scope":
"domain" | "host"}`` (any other scope, or a non-text domain, is malformed input: ValueError). The rule is
``match_rule_ambiguous`` when the domain holds any of ``: / @ ? # \\`` or whitespace (a URL, a port or user info is
not a domain), cannot be read as a host (below), has a label mixing scripts (Latin with Cyrillic, ...), is itself a
public suffix (``test``, ``co.uk``, ``github.io``: see ``registrable``), or, under ``domain``, is not its own
registrable domain (``blog.client.test``). One leading ``www.`` is dropped from the rule first. With no usable rule
the task is ``unmeasured`` and no client flag is given (``client`` is null).

Domain matching (exact; these are the rules, all of them):
- **host reading** (ASCII first, then fold): ONE trailing dot dropped (``client.test.`` is ``client.test``; two
  are unreadable); no ``C*`` character; an ASCII label is lower-cased A-Z only; a non-ASCII label must be unchanged
  by NFKC and hold no character whose lower case is ASCII BEFORE it is lower-cased (so the Kelvin sign U+212A,
  the long s U+017F and full-width letters are unreadable, never "k" or "s"; the dotless i U+0131 stays a non-ASCII
  letter and is its own IDN label, never "i"); every label non-empty and 1-63 characters in its ASCII form; an
  ASCII label is letters, digits and hyphens, not starting or ending with a hyphen;
  an ``xn--`` label must decode (IDNA 2003, the standard library's codec) to a non-ASCII label that passes the
  Unicode rule and encodes back to exactly the same label; a Unicode label must be unchanged by NFKC (no full-width
  or compatibility letters), hold only letters, marks, decimal digits and hyphens, hold none of the IDNA 2003/2008
  deviation characters (``ß``, ``ς``; ZWJ and ZWNJ are format characters and already refused), and survive
  encode-decode unchanged. Hosts are then compared in their ASCII (punycode) form, so ``piñata.test`` and
  ``xn--piata-pta.test`` are the same host. At most 253 characters;
- **url reading**: ASCII text only, checked before anything is parsed (a link to an IDN host must already be in
  punycode; ``httpſ://`` with the long s is not ``https://``), at most ``MAX_URL`` characters, no whitespace,
  control characters or backslash; a scheme that is ``http`` or ``https`` after lower-casing A-Z; the authority holds no ``@`` and no
  ``%``; an optional port of 1-5 digits; then a readable host. Anything else is unreadable;
- **www.**: under ``host``, one leading ``www.`` is ignored on both sides (``www.client.test`` is ``client.test``);
  any other subdomain is a different host. Under ``domain`` every host on the registrable domain counts
  (``www.``, ``shop.``, ``blog.``);
- **registrable domain**: the host's public suffix plus one label, where the public suffix is the longest match in
  ``MULTI_LABEL_SUFFIXES`` (a closed list of common second-level registry suffixes and shared-hosting platforms) or
  else the last label. This is NOT the full Public Suffix List (disclosed);
- **lookalikes**: a readable host whose registrable domain differs from the client's but has the same skeleton is
  listed in ``lookalike_hosts`` and NEVER counted as the client. Skeleton, per label: punycode decoded,
  ``lookalikes.Table().fold_cased`` (the repo's shared confusables fold: invisible characters out, NFKC,
  casefold, Cyrillic/Greek/... lookalike letters to Latin), combining marks removed, then ``rn``->``m``,
  ``vv``->``w``, ``0``->``o``, ``1``->``l``, and hyphens removed. This is the one Unicode case fold in the module,
  on purpose: it can only ADD a host to ``lookalike_hosts``, never make a host match the client.

What is read for a position. Organic items only (``type`` exactly ``organic``), the first ``depth`` of them; the
client's position is the ``rank_group`` of the first one whose url matches. Positions are never deduplicated: the
same page twice (with and without a query string) holds two positions, and ``all_positions`` lists every matching
organic position of the reporting pull. Ads (``paid``), the map pack (``local_pack``), ``ai_overview``,
``featured_snippet``, ``people_also_ask``, ``video`` and ``shopping`` are reported separately (present; and whether
the client's url is among their links: ``url`` of paid, local_pack and featured_snippet items, each null or text;
``references[].url`` of ai_overview; ``items[].url`` of people_also_ask, video and shopping; lists of at most
``MAX_SUBITEMS`` objects) and never give a position. Other item types are ignored, apart from their ranks.

Combining the pulls (``status``):
- ``unmeasured``: no usable match rule, or no pull passed (position null);
- ``unconfirmed``: exactly one pull passed (one pull given, or the other failed): its position, or null if the
  client is not in its organic results; the re-pull agreement could not be checked;
- ``measured``: two pulls passed and both rank the client within one place of each other: the FIRST pull's
  position (the bar's +/-1 re-pull agreement);
- ``volatile``: two pulls passed and they disagree by more than one, or one ranks the client and the other does
  not: no single position is given (position null; ``pull_positions`` shows both);
- ``not_ranked``: two pulls passed and neither has the client in its organic results to the depth.
``features`` merges the passing pulls (present / client in any of them) and is null when none passed.

Cost: every pull handed in is counted in ``serps_used`` (failed ones too: a fail-closed overcount). The run's
``cost_ceiling_micro_usd`` is ``serps_used`` x ``SERP_COST_CEILING_MICRO_USD`` (the spec's ceiling of $0.0006 per
SERP, Standard queue, in integer micro-dollars), not a vendor quote.

Malformed input (not a list of task objects with exactly the documented fields and exact types, a duplicate
``task_id``, more than two pulls, sizes past the bounds, a keyword holding any ``C*`` character (control, format,
surrogate, private-use, unassigned), a target domain holding a surrogate) raises ValueError and nothing else. Any other
character trouble in a target domain makes the rule ``match_rule_ambiguous``. A malformed vendor PAYLOAD is evidence, not input: it makes that
pull ``malformed_payload``. The caller's input is never changed.
"""

from __future__ import annotations

import encodings.idna
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from lookalikes import Table

FIXTURE_LABEL = "FIXTURE DATA - synthetic, not a real business or person"
STATUSES = ("measured", "unconfirmed", "volatile", "not_ranked", "unmeasured")
FEATURES = ("paid", "local_pack", "ai_overview", "featured_snippet", "people_also_ask", "video", "shopping")
PULL_REASONS = ("malformed_payload", "task_failed", "location_mismatch", "language_mismatch", "device_mismatch",
                "keyword_mismatch", "autocorrected", "personalised", "truncated", "rank_inconsistent", "bad_url",
                "item_domain_mismatch")
TARGET_REASONS = ("no_match_rule", "match_rule_ambiguous")
DEVICES = frozenset({"desktop", "mobile"})
SCOPES = frozenset({"domain", "host"})
OK_CODE = 20000
SERP_COST_CEILING_MICRO_USD = 600          # $0.0006 per SERP (spec ceiling, Standard queue)

MAX_TASKS = 20_000
MAX_PULLS = 2
MAX_ID = 200
MAX_KEYWORD = 500
MAX_DOMAIN = 300
MAX_DEPTH = 100
MAX_LOCATION_CODE = 99_999_999
MAX_ITEMS = 500
MAX_SUBITEMS = 50
MAX_URL = 2_048
MAX_HOST = 253

TASK_KEYS = frozenset({"fixture", "pool", "task_id", "request", "target", "pulls"})
TASK_REQUIRED = frozenset({"task_id", "request", "target", "pulls"})
REQUEST_KEYS = frozenset({"keyword", "location_code", "language_code", "device", "depth"})
TARGET_KEYS = frozenset({"domain", "scope"})

# Closed list (disclosed limit: not the Public Suffix List). Registry second levels, then shared-hosting platforms
# whose subdomains belong to different owners. Whether every platform entry is on the PSL is UNVERIFIED; treating
# one as a suffix only makes a "domain" rule on the bare platform ambiguous, which fails closed.
MULTI_LABEL_SUFFIXES = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "me.uk", "net.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au", "co.nz", "org.nz", "net.nz",
    "co.jp", "ne.jp", "or.jp", "ac.jp", "co.kr", "or.kr", "com.br", "net.br", "com.mx", "com.ar", "co.za",
    "com.cn", "com.tw", "com.hk", "co.in", "com.sg", "com.tr", "co.il", "com.my", "com.ph", "co.id",
    "github.io", "gitlab.io", "blogspot.com", "wordpress.com", "myshopify.com", "netlify.app", "vercel.app",
    "pages.dev", "herokuapp.com", "wixsite.com", "squarespace.com", "web.app", "firebaseapp.com",
    "azurewebsites.net", "cloudfront.net", "appspot.com", "glitch.me", "weebly.com", "square.site",
})
DEVIATION = frozenset("ßς‌‍")
TARGET_FORBIDDEN = frozenset(":/@?#\\")
SINGLE_ITEM_URL = frozenset({"paid", "local_pack", "featured_snippet"})

_LDH = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_URL = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#]*)(.*)", re.DOTALL)        # ASCII only; no IGNORECASE
_ASCII_WS = re.compile(r"[ \t\n\r\f\v]+")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_PORT = re.compile(r"[0-9]{1,5}")
_LANG = re.compile(r"[a-z]{2,3}(?:-[a-z]{2,4})?")
_TABLE = Table()


class _Malformed(Exception):
    pass


@dataclass(frozen=True)
class RankReport:
    task_id: str
    status: str                                   # one of STATUSES
    position: Optional[int]
    reasons: tuple                                # sorted, every pull and target reason
    pull_reasons: tuple                           # per pull, a sorted tuple of reasons (empty: the pull passed)
    pull_positions: tuple                         # per pull, the client's organic position or None
    ranking_url: Optional[str]
    all_positions: tuple
    features: Optional[tuple]                     # ((name, present, client_or_None), ...) in FEATURES order
    lookalike_hosts: tuple
    serps_used: int

    def as_dict(self) -> dict:
        return {"task_id": self.task_id, "status": self.status, "position": self.position,
                "reasons": list(self.reasons), "pull_reasons": [list(r) for r in self.pull_reasons],
                "pull_positions": list(self.pull_positions), "ranking_url": self.ranking_url,
                "all_positions": list(self.all_positions),
                "features": None if self.features is None else
                {n: {"present": p, "client": c} for n, p, c in self.features},
                "lookalike_hosts": list(self.lookalike_hosts), "serps_used": self.serps_used}


@dataclass(frozen=True)
class RunReport:
    reports: tuple
    serps_used: int
    cost_ceiling_micro_usd: int


# ---------------------------------------------------------------- hosts and urls
def _bad_text(text: str) -> bool:
    """Any surrogate, control, format, private-use or unassigned character (general category C*)."""
    return any(unicodedata.category(c)[0] == "C" for c in text)


def _unicode_label_ok(label: str) -> bool:
    if not label or label[0] == "-" or label[-1] == "-" or unicodedata.category(label[0])[0] == "M":
        return False
    if unicodedata.normalize("NFKC", label) != label or any(c in DEVIATION for c in label):
        return False
    return all(c == "-" or unicodedata.category(c)[0] in "LM" or unicodedata.category(c) == "Nd" for c in label)


def _ascii_lower(text: str) -> str:
    """A-Z to a-z and nothing else (no Unicode case mapping: the Kelvin sign is not "k", the long s is not "s")."""
    return text.translate(_ASCII_LOWER)


def _fold_label(label: str) -> Optional[str]:
    """ASCII first, then fold. An ASCII label is lower-cased A-Z only. A non-ASCII label must already be unchanged
    by NFKC (this refuses the Kelvin sign, the long s, full-width letters) and hold no non-ASCII character whose
    lower case contains an ASCII character (U+212A KELVIN SIGN -> "k", U+0130 -> "i" + mark); only then is it
    lower-cased, and it must still be unchanged by NFKC."""
    if label.isascii():
        return _ascii_lower(label)
    if unicodedata.normalize("NFKC", label) != label or \
            any(not c.isascii() and any(x.isascii() for x in c.lower()) for c in label):
        return None
    low = label.lower()
    return low if unicodedata.normalize("NFKC", low) == low else None


def _label_ascii(label: str) -> Optional[str]:
    if not label:
        return None
    try:
        if label.isascii():
            if not _LDH.fullmatch(label):
                return None
            if label.startswith("xn--"):
                uni = encodings.idna.ToUnicode(label)
                if uni.isascii() or not _unicode_label_ok(uni) or \
                        _ascii_lower(encodings.idna.ToASCII(uni).decode("ascii")) != label:
                    return None
            return label
        if not _unicode_label_ok(label):
            return None
        out = _ascii_lower(encodings.idna.ToASCII(label).decode("ascii"))
        if encodings.idna.ToUnicode(out) != label or not 1 <= len(out) <= 63:
            return None
        return out
    except (UnicodeError, ValueError, IndexError, OverflowError):
        return None


def read_host(raw: object) -> Optional[str]:
    """A host in ASCII (punycode) form by the rules in the module docstring, or None when it cannot be read."""
    if type(raw) is not str or not raw or len(raw) > MAX_HOST + 1 or _bad_text(raw):
        return None
    h = raw[:-1] if raw.endswith(".") else raw
    out = []
    for lab in h.split("."):
        lab = _fold_label(lab)
        a = None if lab is None else _label_ascii(lab)
        if a is None:
            return None
        out.append(a)
    joined = ".".join(out)
    return joined if len(joined) <= MAX_HOST else None


def url_host(url: object) -> Optional[str]:
    """The readable host of an http(s) url, or None (see "url reading")."""
    if type(url) is not str or not url.isascii() or len(url) > MAX_URL or "\\" in url or _bad_text(url) or \
            any(c.isspace() for c in url):
        return None
    m = _URL.fullmatch(url)
    if not m or _ascii_lower(m.group(1)) not in ("http", "https"):
        return None
    netloc = m.group(2)
    if not netloc or "@" in netloc or "%" in netloc or "[" in netloc:
        return None
    if ":" in netloc:
        netloc, port = netloc.rsplit(":", 1)
        if not _PORT.fullmatch(port):
            return None
    return read_host(netloc)


def registrable(host: str) -> Optional[str]:
    """The registrable domain of an ASCII host: its public suffix plus one label; None when it is a suffix."""
    labels = host.split(".")
    n = 1
    for k in (3, 2):
        if len(labels) >= k and ".".join(labels[-k:]) in MULTI_LABEL_SUFFIXES:
            n = k
            break
    if len(labels) <= n:
        return None
    return ".".join(labels[-(n + 1):])


def _scripts(label: str) -> set:
    out = set()
    for c in label:
        if c.isalpha():
            out.add("LATIN" if c.isascii() else unicodedata.name(c, "?").split(" ", 1)[0])
    return out


def _unicode(label: str) -> str:
    if label.startswith("xn--"):
        try:
            return encodings.idna.ToUnicode(label)
        except (UnicodeError, ValueError, IndexError, OverflowError):
            return label
    return label


@lru_cache(maxsize=8192)
def skeleton(domain: str) -> str:
    """The lookalike skeleton of an ASCII domain (module docstring, "lookalikes")."""
    out = []
    for lab in domain.split("."):
        t = _TABLE.fold_cased(_unicode(lab))
        t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
        out.append(t.replace("rn", "m").replace("vv", "w").replace("0", "o").replace("1", "l").replace("-", ""))
    return ".".join(out)


def _strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") and host.count(".") >= 2 else host


@dataclass(frozen=True)
class _Rule:
    scope: str
    name: str          # the host (scope "host") or registrable domain (scope "domain"), ASCII, www. dropped
    reg: str           # its registrable domain

    def matches(self, host: Optional[str]) -> bool:
        if host is None:
            return False
        if self.scope == "host":
            return _strip_www(host) == self.name
        return registrable(host) == self.name


def _read_rule(target: Optional[dict]) -> tuple[Optional[_Rule], Optional[str]]:
    if target is None:
        return None, "no_match_rule"
    dom, scope = target["domain"], target["scope"]
    if any(c in TARGET_FORBIDDEN or c.isspace() for c in dom):
        return None, "match_rule_ambiguous"
    h = read_host(dom)
    if h is None or any(len(_scripts(_unicode(lab))) > 1 for lab in h.split(".")):
        return None, "match_rule_ambiguous"
    h = _strip_www(h)
    reg = registrable(h)
    if reg is None or (scope == "domain" and h != reg):
        return None, "match_rule_ambiguous"
    return _Rule(scope, h, reg), None


# ---------------------------------------------------------------- input validation (ValueError)
def _validate(task: object) -> dict:
    if type(task) is not dict:
        raise ValueError("each task must be an object")
    if any(type(k) is not str for k in task):
        raise ValueError("task keys must be text")
    keys = set(task)
    if not TASK_REQUIRED <= keys or not keys <= TASK_KEYS:
        raise ValueError("a task holds task_id, request, target and pulls (and optionally fixture, pool) only")
    for k in ("fixture", "pool"):
        if k in task and (type(task[k]) is not str or len(task[k]) > MAX_ID):
            raise ValueError(f"{k} must be text of at most {MAX_ID} characters")
    tid = task["task_id"]
    if type(tid) is not str or not 1 <= len(tid) <= MAX_ID or any(not (" " <= c <= "~") for c in tid):
        raise ValueError("task_id must be printable ASCII text of 1-200 characters")
    req = task["request"]
    if type(req) is not dict or any(type(k) is not str for k in req) or set(req) != REQUEST_KEYS:
        raise ValueError("request must hold exactly keyword, location_code, language_code, device and depth")
    kw = req["keyword"]
    if type(kw) is not str or not kw.strip() or len(kw) > MAX_KEYWORD or _bad_text(kw):
        raise ValueError("keyword must be non-empty text without control, format or surrogate characters")
    loc = req["location_code"]
    if type(loc) is not int or not 1 <= loc <= MAX_LOCATION_CODE:
        raise ValueError("location_code must be a whole number (int) from 1 to 99,999,999")
    lang = req["language_code"]
    if type(lang) is not str or not _LANG.fullmatch(lang):
        raise ValueError("language_code must be a lower-case language code such as 'en' or 'pt-br'")
    if type(req["device"]) is not str or req["device"] not in DEVICES:
        raise ValueError("device must be 'desktop' or 'mobile'")
    depth = req["depth"]
    if type(depth) is not int or not 1 <= depth <= MAX_DEPTH:
        raise ValueError("depth must be a whole number (int) from 1 to 100")
    target = task["target"]
    if target is not None:
        if type(target) is not dict or any(type(k) is not str for k in target) or set(target) != TARGET_KEYS:
            raise ValueError("target must be null or exactly {domain, scope}")
        if type(target["domain"]) is not str or not 1 <= len(target["domain"]) <= MAX_DOMAIN or \
                any(unicodedata.category(c) == "Cs" for c in target["domain"]):
            raise ValueError("target.domain must be text of 1-300 characters")
        if type(target["scope"]) is not str or target["scope"] not in SCOPES:
            raise ValueError("target.scope must be 'domain' or 'host'")
    pulls = task["pulls"]
    if type(pulls) is not list or not 1 <= len(pulls) <= MAX_PULLS:
        raise ValueError("pulls must be a list of one or two SERP payloads")
    return {"task_id": tid, "keyword": kw, "location_code": loc, "language_code": lang, "device": req["device"],
            "depth": depth, "target": None if target is None else {"domain": target["domain"],
                                                                    "scope": target["scope"]},
            "pulls": list(pulls)}


# ---------------------------------------------------------------- reading one pull (evidence; never raises)
def _int(x: object) -> int:
    if type(x) is not int:
        raise _Malformed
    return x


def _text(x: object) -> str:
    if type(x) is not str:
        raise _Malformed
    return x


def _obj(x: object) -> dict:
    if type(x) is not dict:
        raise _Malformed
    return x


def _list(x: object, limit: int) -> list:
    if type(x) is not list or len(x) > limit:
        raise _Malformed
    return x


def _fold_keyword(text: str) -> Optional[str]:
    if len(text) > MAX_KEYWORD:
        return None
    return _ASCII_WS.sub(" ", _ascii_lower(text)).strip(" ")


def _feature_urls(item: dict) -> list:
    """The links of a feature item, each None or text (anything else is malformed)."""
    kind = item["type"]
    if kind in SINGLE_ITEM_URL:
        urls = [item.get("url")]
    else:
        subs = _list(item.get("references" if kind == "ai_overview" else "items"), MAX_SUBITEMS)
        urls = [_obj(s).get("url") for s in subs]
    for u in urls:
        if u is not None and type(u) is not str:
            raise _Malformed
    return urls


def _read_pull(req: dict, payload: object) -> tuple[tuple, Optional[list]]:
    """(reasons, items): reasons empty when the pull passed; items are its items (only for a passing pull)."""
    try:
        return _read_pull_strict(req, payload)
    except _Malformed:
        return ("malformed_payload",), None
    except Exception:      # any other error reading vendor evidence: the pull is not read, never a crash
        return ("malformed_payload",), None


def _read_pull_strict(req: dict, payload: object) -> tuple[tuple, Optional[list]]:
    p = _obj(payload)
    top = _int(p.get("status_code"))
    tasks = _list(p.get("tasks"), 1)
    if len(tasks) != 1:
        raise _Malformed
    t = _obj(tasks[0])
    code = _int(t.get("status_code"))
    if top != OK_CODE or code != OK_CODE:
        return ("task_failed",), None
    data = _obj(t.get("data"))
    results = _list(t.get("result"), 1)
    if len(results) != 1:
        raise _Malformed
    r = _obj(results[0])
    items = _list(r.get("items"), MAX_ITEMS)
    items_count = _int(r.get("items_count"))
    r_kw, d_kw = _text(r.get("keyword")), _text(data.get("keyword"))
    r_loc, d_loc = _int(r.get("location_code")), _int(data.get("location_code"))
    r_lang, d_lang = _text(r.get("language_code")), _text(data.get("language_code"))
    device = _text(data.get("device"))
    spell = r.get("spell")
    if spell is not None:
        _text(_obj(spell).get("type"))
    organic = []
    for it in items:
        _obj(it)
        kind = _text(it.get("type"))
        _int(it.get("rank_group"))
        _int(it.get("rank_absolute"))
        if kind == "organic":
            _text(it.get("url"))
            _text(it.get("domain"))
            organic.append(it)
        elif kind in FEATURES:
            _feature_urls(it)

    reasons = set()
    if r_loc != req["location_code"] or d_loc != req["location_code"]:
        reasons.add("location_mismatch")
    if r_lang != req["language_code"] or d_lang != req["language_code"]:
        reasons.add("language_mismatch")
    if device != req["device"]:
        reasons.add("device_mismatch")
    want = _fold_keyword(req["keyword"])
    if _fold_keyword(r_kw) != want or _fold_keyword(d_kw) != want:
        reasons.add("keyword_mismatch")
    if spell is not None and spell["type"] != "did_you_mean":
        reasons.add("autocorrected")
    if "personalized" in r and r["personalized"] is not False:
        reasons.add("personalised")
    if items_count != len(items) or len(organic) < req["depth"]:
        reasons.add("truncated")
    if [it["rank_absolute"] for it in items] != list(range(1, len(items) + 1)) or \
            [it["rank_group"] for it in organic] != list(range(1, len(organic) + 1)):
        reasons.add("rank_inconsistent")
    for it in organic:
        h = url_host(it["url"])
        if h is None:
            reasons.add("bad_url")
        elif read_host(it["domain"]) != h:
            reasons.add("item_domain_mismatch")
    if reasons:
        return tuple(sorted(reasons)), None
    return (), items


# ---------------------------------------------------------------- one task
def _track(t: dict) -> RankReport:
    rule, target_reason = _read_rule(t["target"])
    read = [_read_pull(t, p) for p in t["pulls"]]
    positions, urls, alls = [], [], []
    feats = {f: [False, False] for f in FEATURES}
    looks: set = set()
    valid = [items is not None for _r, items in read]
    for (_reasons, items) in read:
        hits: list = []
        if items is not None:
            organic = [it for it in items if it["type"] == "organic"][: t["depth"]]
            if rule is not None:
                hits = [(it["rank_group"], it["url"]) for it in organic if rule.matches(url_host(it["url"]))]
            links = [it["url"] for it in organic]
            for it in items:
                if it["type"] in FEATURES:
                    fl = _feature_urls(it)
                    feats[it["type"]][0] = True
                    if rule is not None and any(rule.matches(url_host(u)) for u in fl):
                        feats[it["type"]][1] = True
                    links += fl
            if rule is not None:
                for u in links:
                    h = url_host(u)
                    reg = registrable(h) if h else None
                    if reg and reg != rule.reg and skeleton(reg) == skeleton(rule.reg):
                        looks.add(reg)
        positions.append(hits[0][0] if hits else None)
        urls.append(hits[0][1] if hits else None)
        alls.append(tuple(g for g, _ in hits))
    nvalid = sum(valid)
    report = None
    if rule is None or nvalid == 0:
        status, position = "unmeasured", None
    elif nvalid == 1:
        report = valid.index(True)
        status, position = "unconfirmed", positions[report]
    elif positions[0] is None and positions[1] is None:
        status, position = "not_ranked", None
    elif positions[0] is not None and positions[1] is not None and abs(positions[0] - positions[1]) <= 1:
        status, position, report = "measured", positions[0], 0
    else:
        status, position = "volatile", None
    reasons = sorted({x for r, _ in read for x in r} | ({target_reason} if target_reason else set()))
    return RankReport(
        task_id=t["task_id"], status=status, position=position, reasons=tuple(reasons),
        pull_reasons=tuple(r for r, _ in read), pull_positions=tuple(positions),
        ranking_url=urls[report] if report is not None else None,
        all_positions=alls[report] if report is not None else (),
        features=None if not nvalid else
        tuple((f, v[0], v[1] if rule is not None else None) for f, v in feats.items()),
        lookalike_hosts=tuple(sorted(looks)), serps_used=len(t["pulls"]))


def track_one(task: object) -> RankReport:
    """One tracking task. Malformed input raises ValueError."""
    return _track(_validate(task))


def track(tasks: object) -> RunReport:
    """Every task of a run, in input order, with the run's SERP count and its cost ceiling."""
    if type(tasks) is not list or len(tasks) > MAX_TASKS:
        raise ValueError(f"tasks must be a list of at most {MAX_TASKS} task objects")
    checked = [_validate(t) for t in tasks]
    ids = [t["task_id"] for t in checked]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate task_id")
    reports = tuple(_track(t) for t in checked)
    serps = sum(r.serps_used for r in reports)
    return RunReport(reports=reports, serps_used=serps, cost_ceiling_micro_usd=serps * SERP_COST_CEILING_MICRO_USD)
