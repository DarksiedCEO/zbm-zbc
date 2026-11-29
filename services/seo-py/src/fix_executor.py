"""
SEO-X1 — fix executor (MVP spec draft v0.1). One job: apply approved SEO fixes to a client's store, with a dry run and
a rollback. Fix types: ``meta`` (SEO title / description), ``alt_text`` (image alt), ``redirect`` (URL redirect),
``json_ld`` (a JSON-LD snippet theme file) and ``robots`` (``templates/robots.txt.liquid``).

At MVP this is a deterministic planner plus executor over an in-memory ``FixtureStore``. There are no API calls:
``LIVE_ENABLED`` is False and ``plan`` / ``apply`` / ``rollback`` accept only a ``FixtureStore`` (anything else is a
ValueError), so live wiring fails closed until it is built and reviewed. Standard library only (plus seo-py's own
RFC 9309 parser, ``primitives.robots``); no network, no clock (``now`` is an input), no randomness; the caller's
inputs are never mutated (the store copies its snapshot).

Approval contract. No approval or tier contract existed in the repo (the earlier "tier-0 approval (spec D3)" net is
not in this repo, ADR 0017), so this module defines one. Every fix carries ``approval``: ``approval_id``,
``store_id``, ``fix_id``, ``approver``, ``tier``, ``expires_at``, ``scope`` (``resource_type``, ``resource_id``,
``field``) and ``approved_diff`` (``base``: the exact value the approver saw, ``null`` when the field did not exist;
``new``: the exact value approved). Tier 0 means not approved; tier 1 is the only tier that applies; any other tier
refuses. The approved diff is carried as exact text, not as a hash (the spec allowed either; only this form exists).

A fix is written only when every rule below holds; otherwise it is refused with every reason that applies:
- ``approval_missing`` (no approval), ``not_approved`` (tier 0), ``approval_tier_unknown``, ``approver_unnamed``
  (no letter or digit), ``approval_wrong_store``, ``approval_mismatch`` (the approval names another fix),
  ``approval_expired`` (``now`` at or after ``expires_at``), ``approval_reused`` (the approval id was already written
  in an earlier batch, per the evidence passed in, or appears twice in this batch), ``diff_not_approved`` (the
  proposed value is not exactly the approved value: a whitespace-only change is a change).
- ``forbidden_resource``: any checkout, payment, shipping or settings resource (a resource type containing
  "checkout", "payment", "shipping" or "setting"; a theme file under ``config/`` or whose path contains one of those
  words), and any redirect from or to a path whose first segment is ``admin``, ``cart``, ``carts``, ``checkout``,
  ``checkouts``, ``account``, ``orders`` or ``payments``. Checked first; an approval never overrides it.
- ``out_of_scope``: the approval's scope is not exactly the fix's target, or the fix type cannot touch that target.
  Allowed targets: ``meta`` -> product / collection / page / article ``seo_title`` or ``seo_description``;
  ``alt_text`` -> image ``alt``; ``redirect`` -> redirect ``target`` (the resource id is the from-path);
  ``json_ld`` -> theme_asset ``snippets/zbm-jsonld-<a-z0-9->.liquid`` ``content``; ``robots`` -> theme_asset
  ``templates/robots.txt.liquid`` ``content``. Every other resource type or field is out of scope.
- ``resource_not_found`` (a meta or alt fix on a resource the store does not have), ``stale_base`` (the store's
  current value is not the approved base: compared as SHA-256 of the UTF-8 bytes), ``no_change`` (approved base and
  new are equal), ``conflicting_fixes`` (two fixes in one batch on the same target; redirect from-paths compared
  case-insensitively and without a trailing slash).
- Values: ``value_unsafe_chars`` (a control character, except newline and tab in JSON-LD and robots files; any format,
  surrogate, private-use, unassigned, line- or paragraph-separator character; or text NFKC would change, such as a
  no-break space), ``value_too_long`` (over 1,024 characters, or 65,536 for JSON-LD and robots files).
- Redirects: ``redirect_invalid`` (from-path or target not a plain path: ``/`` then segments of ASCII letters,
  digits and ``._~-``, no empty, "." or ".." segment, at most 255 characters; or a target that is neither such a path
  nor ``https://<the store's domain>/<path>``), ``redirect_off_domain`` (any other scheme-relative or absolute URL,
  ``http://`` to the store's own domain included), ``redirect_loop`` (the target leads back to the from-path) and
  ``redirect_chain`` (the target is itself redirected, or another redirect already points at this from-path). The
  graph is the store's redirects plus every redirect proposed in the batch, refused ones included; paths compare
  case-insensitively and without a trailing slash, which may call two distinct paths one (fails toward refusing).
- JSON-LD (``jsonld_invalid`` unless all hold): exactly ``<script type="application/ld+json">`` + JSON + ``</script>``
  with at most one trailing newline; no "<" inside the JSON (no script break-out); strict JSON (no duplicate keys, no
  NaN or Infinity); an object whose ``@context`` is schema.org (http or https, with or without the final slash);
  one node, or a non-empty ``@graph`` of nodes, each with an ``@type`` from a fixed list and that type's required
  property: Product / Organization / LocalBusiness / WebSite ``name``, Article ``headline``, BreadcrumbList
  ``itemListElement`` and FAQPage ``mainEntity`` (non-empty lists). This is a structural check only; the schema
  agent (SEO-X3) owns full schema.org and rich-result validation.
- robots.txt.liquid (``robots_unverifiable`` / ``robots_blocks_site`` / ``robots_blocks_wanted_crawler``). The C3
  AI-crawler gate was not on main when this was built, so this reads the file itself, narrowly: Liquid is allowed only
  as Shopify's default ``robots.default_groups`` block, exactly its nine lines in order with only blank lines between;
  any other Liquid, a literal line inside that block, a line that is not ``User-agent`` / ``Allow`` / ``Disallow`` /
  ``Sitemap`` (case aside) or a comment, a rule before any group, an empty user-agent, a line over 2,000 characters
  or a file over 20,000 lines is unverifiable (a person checks). The literal lines are then read with RFC 9309
  (``primitives.robots``: longest match wins, allow wins a tie, named groups before ``*``) and probed at ``/``,
  ``/products/``, ``/collections/``, ``/pages/`` and ``/blogs/``: any probe disallowed for ``*`` blocks the site; any
  probe disallowed for a crawler the client wants blocks that crawler. Shopify's default groups are not evaluated
  (they come from Shopify, not from this file); their rules are not known here.

Batches. ``plan`` is the dry run: it decides every fix and builds the rollback bundle, and writes nothing.
``apply`` decides the same way, then, before any write, builds the rollback bundle, checks on a copy that it restores
the store exactly, and saves it with the store (``save_bundle``); a bundle that cannot be saved stops the batch with
nothing written (``rollback_not_saved``). Writes go in batch order and each is read back; a failed or mismatched
write restores every write already made in that batch, newest first, and the batch reports ``not_applied``
(``batch_write_failed``), never applied. A restore that fails reports ``rollback_failed``: the saved bundle is what a
person restores from. An evidence entry is made for every write and every restore.

Idempotency: a fix whose approval id, fix id, store and exact diff were already written (an ``apply`` entry in the
evidence passed in) and whose new value is still in place is ``already_applied`` and nothing is written; a batch of
only such fixes is ``no_op``. Any other reuse of a written approval id is ``approval_reused``, also after a rollback
or a failed batch: an approval is spent once written (a retry needs a new approval).

Malformed input (wrong types, unknown or missing keys, bad ids, times or sizes, duplicate fix ids) raises ValueError
and nothing is written.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from primitives import robots as robots_mod

LIVE_ENABLED = False

FIX_TYPES = ("meta", "alt_text", "redirect", "json_ld", "robots")
REASONS = ("approval_missing", "not_approved", "approval_tier_unknown", "approver_unnamed", "approval_wrong_store",
           "approval_mismatch", "approval_expired", "approval_reused", "diff_not_approved", "forbidden_resource",
           "out_of_scope", "resource_not_found", "stale_base", "no_change", "conflicting_fixes", "value_unsafe_chars",
           "value_too_long", "redirect_invalid", "redirect_off_domain", "redirect_loop", "redirect_chain",
           "jsonld_invalid", "robots_unverifiable", "robots_blocks_site", "robots_blocks_wanted_crawler",
           "batch_write_failed", "rollback_not_saved", "rollback_failed")
ROLLBACK_REASONS = ("rollback_wrong_store", "rollback_stale", "rollback_failed")
APPROVED_TIER = 1

MAX_FIXES = 200
MAX_FIELDS = 20_000
MAX_EVIDENCE = 100_000
MAX_STORED = 1_000_000          # characters in any one stored or proposed value
MAX_SINGLE_LINE = 1024
MAX_FILE = 65_536
MAX_ROBOTS_LINES = robots_mod.MAX_LINES
MAX_ROBOTS_LINE = robots_mod.MAX_RULE

ROBOTS_ID = "templates/robots.txt.liquid"
JSONLD_ID = re.compile(r"snippets/zbm-jsonld-[a-z0-9-]{1,64}\.liquid")
SEO_TYPES = ("product", "collection", "page", "article")
FORBIDDEN_WORDS = ("checkout", "payment", "shipping", "setting")
FORBIDDEN_FIRST_SEGMENTS = frozenset({"admin", "cart", "carts", "checkout", "checkouts", "account", "orders",
                                      "payments"})
PROBE_PATHS = ("/", "/products/", "/collections/", "/pages/", "/blogs/")
SHOPIFY_DEFAULT_ROBOTS = ("{% for group in robots.default_groups %}", "{{- group.user_agent }}",
                          "{%- for rule in group.rules -%}", "{{ rule }}", "{%- endfor -%}",
                          "{%- if group.sitemap != blank -%}", "{{ group.sitemap }}", "{%- endif -%}",
                          "{% endfor %}")
JSONLD_OPEN, JSONLD_CLOSE = '<script type="application/ld+json">', "</script>"
JSONLD_CONTEXTS = frozenset({"https://schema.org", "https://schema.org/", "http://schema.org", "http://schema.org/"})
JSONLD_REQUIRED = {"Product": "name", "Organization": "name", "LocalBusiness": "name", "WebSite": "name",
                   "Article": "headline", "BreadcrumbList": "itemListElement", "FAQPage": "mainEntity"}

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_CRAWLER = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_FIX_KEYS = frozenset({"fix_id", "fix_type", "resource_type", "resource_id", "field", "new_value", "approval"})
_APPROVAL_KEYS = frozenset({"approval_id", "store_id", "fix_id", "approver", "tier", "expires_at", "scope",
                            "approved_diff"})
_SCOPE_KEYS = frozenset({"resource_type", "resource_id", "field"})
_STORE_KEYS = frozenset({"store_id", "domain", "wanted_crawlers", "resources"})
_UNSAFE_CATEGORIES = frozenset({"Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


class WriteFailed(Exception):
    """A store write did not happen (the fixture store's injected failure, or a live write error)."""


class BundleSaveFailed(Exception):
    """The rollback bundle could not be saved; nothing may be written."""


@dataclass(frozen=True)
class FixDecision:
    fix_id: str
    status: str          # plan: would_apply / refused / already_applied; apply: applied / refused / already_applied /
    #                      not_applied
    reasons: tuple       # sorted; empty unless refused or not_applied


@dataclass(frozen=True)
class Plan:
    outcome: str         # would_apply / refused / no_op
    decisions: tuple
    bundle: tuple        # the rollback bundle apply would save (one entry per fix that would be written)


@dataclass(frozen=True)
class ApplyResult:
    outcome: str         # applied / refused / no_op / not_applied / rollback_failed
    decisions: tuple
    bundle: tuple        # the saved rollback bundle (empty when nothing was to be written)
    evidence: tuple      # one entry per write and per restore


@dataclass(frozen=True)
class RollbackResult:
    outcome: str         # restored / refused / rollback_failed
    reasons: tuple
    evidence: tuple


# ------------------------------------------------------------------------------------------------ helpers
def sha256_text(value: Optional[str]) -> Optional[str]:
    """SHA-256 of the UTF-8 bytes, or None for a field that does not exist."""
    return None if value is None else hashlib.sha256(value.encode("utf-8")).hexdigest()


def diff_sha256(store_id: str, fix_type: str, target: tuple, base: Optional[str], new: str) -> str:
    """The identity of one approved diff: store, fix type, target and the exact base and new values."""
    body = {"v": 1, "store_id": store_id, "fix_type": fix_type, "resource_type": target[0], "resource_id": target[1],
            "field": target[2], "base": base, "new": new}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
                          .encode("ascii")).hexdigest()


def _text(value: object, what: str, limit: int = MAX_STORED) -> str:
    if type(value) is not str:
        raise ValueError(f"{what} must be text")
    if len(value) > limit:
        raise ValueError(f"{what} is too long")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{what} is not valid text (lone surrogate)") from exc
    return value


def _clean_id_text(value: object, what: str) -> str:
    """A resource id: 1..512 characters with no control, format, surrogate, private-use or unassigned character."""
    v = _text(value, what, 512)
    if not v or any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn") for c in v):
        raise ValueError(f"{what} is not a readable id")
    return v


def _match(rx: re.Pattern, value: object, what: str) -> str:
    if type(value) is not str or rx.fullmatch(value) is None:
        raise ValueError(f"{what} is not in its fixed form")
    return value


def _time(value: object, what: str) -> datetime:
    v = _match(_TIME, value, what)
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ValueError(f"{what} is not a real time") from exc


def _plain_dict(value: object, what: str) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{what} must be an object")
    return value


def _plain_list(value: object, what: str, limit: int) -> list:
    if type(value) not in (list, tuple):
        raise ValueError(f"{what} must be a list")
    if len(value) > limit:
        raise ValueError(f"{what} has more than {limit} entries")
    return list(value)


def _target3(value: object, what: str) -> tuple:
    items = _plain_list(value, what, 3)
    if len(items) != 3:
        raise ValueError(f"{what} must be [resource_type, resource_id, field]")
    return (_match(_NAME, items[0], what), _clean_id_text(items[1], what), _match(_NAME, items[2], what))


def _guarded(fn):
    """Anything unexpected while reading input is malformed input: ValueError, nothing else escapes."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"unreadable input: {type(exc).__name__}") from exc
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


# ------------------------------------------------------------------------------------------------ the fixture store
@_guarded
def _read_targets(value: object, what: str) -> frozenset:
    return frozenset(_target3(t, what) for t in _plain_list(value, what, 1000))


@_guarded
def _read_snapshot(snapshot: object) -> dict:
    snap = _plain_dict(snapshot, "the store snapshot")
    if set(snap) != _STORE_KEYS:
        raise ValueError("the store snapshot must have exactly store_id, domain, wanted_crawlers and resources")
    crawlers = _plain_list(snap["wanted_crawlers"], "wanted_crawlers", 50)
    out = {"store_id": _match(_ID, snap["store_id"], "store_id"), "domain": _match(_DOMAIN, snap["domain"], "domain"),
           "wanted_crawlers": tuple(_match(_CRAWLER, c, "a wanted crawler") for c in crawlers), "resources": {}}
    fields = 0
    for rt, by_id in _plain_dict(snap["resources"], "resources").items():
        _match(_NAME, rt, "a resource type")
        dest = out["resources"][rt] = {}
        for rid, fmap in _plain_dict(by_id, f"resources[{rt}]").items():
            _clean_id_text(rid, "a resource id")
            dest[rid] = {}
            for field, value in _plain_dict(fmap, "a resource").items():
                _match(_NAME, field, "a field name")
                dest[rid][field] = _text(value, "a stored value")
                fields += 1
                if fields > MAX_FIELDS:
                    raise ValueError(f"the store has more than {MAX_FIELDS} fields")
    return out


class FixtureStore:
    """An in-memory store from a snapshot (copied; the caller's snapshot is never changed). ``write_fails_on`` and
    ``restore_fails_on`` inject write failures on those targets; ``bundle_save_fails`` makes saving a rollback bundle
    fail. A failing write changes nothing."""

    def __init__(self, snapshot: dict, write_fails_on=(), bundle_save_fails: bool = False, restore_fails_on=()):
        data = _read_snapshot(snapshot)
        if type(bundle_save_fails) is not bool:
            raise ValueError("bundle_save_fails must be true or false")
        self._store_id, self._domain = data["store_id"], data["domain"]
        self._wanted = data["wanted_crawlers"]
        self._res = copy.deepcopy(data["resources"])
        self._fail = _read_targets(write_fails_on, "write_fails_on")
        self._fail_restore = _read_targets(restore_fails_on, "restore_fails_on")
        self._bundle_fails = bundle_save_fails
        self._bundles: list = []

    store_id = property(lambda self: self._store_id)
    domain = property(lambda self: self._domain)
    wanted_crawlers = property(lambda self: self._wanted)
    saved_bundles = property(lambda self: tuple(self._bundles))

    def read(self, rt: str, rid: str, field: str) -> Optional[str]:
        return self._res.get(rt, {}).get(rid, {}).get(field)

    def exists(self, rt: str, rid: str) -> bool:
        return rid in self._res.get(rt, {})

    def redirects(self) -> dict:
        return {rid: f["target"] for rid, f in self._res.get("redirect", {}).items() if "target" in f}

    def write(self, rt: str, rid: str, field: str, value: Optional[str], restoring: bool = False,
              drop_resource: bool = False) -> None:
        """Set one field (``None`` removes it; ``drop_resource`` then removes an emptied resource)."""
        if (rt, rid, field) in (self._fail_restore if restoring else self._fail):
            raise WriteFailed(f"injected write failure on {rt} {rid} {field}")
        if value is None:
            fields = self._res.get(rt, {}).get(rid)
            if fields is not None:
                fields.pop(field, None)
                if drop_resource and not fields:
                    del self._res[rt][rid]
                    if not self._res[rt]:
                        del self._res[rt]
            return
        self._res.setdefault(rt, {}).setdefault(rid, {})[field] = value

    def save_bundle(self, bundle: tuple) -> None:
        if self._bundle_fails:
            raise BundleSaveFailed("injected: the rollback bundle could not be saved")
        self._bundles.append(copy.deepcopy(bundle))

    def snapshot(self) -> dict:
        return {"store_id": self._store_id, "domain": self._domain, "wanted_crawlers": list(self._wanted),
                "resources": copy.deepcopy(self._res)}

    def _resources_copy(self) -> dict:
        return copy.deepcopy(self._res)


def _require_fixture(store: object) -> FixtureStore:
    if type(store) is not FixtureStore:
        raise ValueError("live wiring is off (LIVE_ENABLED is False): only a FixtureStore is accepted")
    return store


# ------------------------------------------------------------------------------------------------ reading fixes
@_guarded
def _read_fixes(fixes: object) -> list:
    out, seen = [], set()
    for f in _plain_list(fixes, "fixes", MAX_FIXES):
        f = _plain_dict(f, "a fix")
        if not set(f) <= _FIX_KEYS or not (_FIX_KEYS - {"approval"}) <= set(f):
            raise ValueError("a fix must have fix_id, fix_type, resource_type, resource_id, field, new_value and "
                             "optionally approval, and nothing else")
        fid = _match(_ID, f["fix_id"], "fix_id")
        if fid in seen:
            raise ValueError(f"fix_id {fid} appears twice")
        seen.add(fid)
        if type(f["fix_type"]) is not str or f["fix_type"] not in FIX_TYPES:
            raise ValueError("fix_type is not one of " + ", ".join(FIX_TYPES))
        fix = {"fix_id": fid, "fix_type": f["fix_type"], "resource_type": _match(_NAME, f["resource_type"], "resource_type"),
               "resource_id": _clean_id_text(f["resource_id"], "resource_id"), "field": _match(_NAME, f["field"], "field"),
               "new_value": _text(f["new_value"], "new_value"), "approval": _read_approval(f.get("approval"))}
        out.append(fix)
    return out


def _read_approval(a: object) -> Optional[dict]:
    if a is None:
        return None
    a = _plain_dict(a, "an approval")
    if set(a) != _APPROVAL_KEYS:
        raise ValueError("an approval must have exactly " + ", ".join(sorted(_APPROVAL_KEYS)))
    scope = _plain_dict(a["scope"], "an approval's scope")
    if set(scope) != _SCOPE_KEYS:
        raise ValueError("an approval's scope must have exactly resource_type, resource_id and field")
    diff = _plain_dict(a["approved_diff"], "an approval's approved_diff")
    if set(diff) != {"base", "new"}:
        raise ValueError("approved_diff must have exactly base and new")
    if type(a["tier"]) is not int:
        raise ValueError("tier must be an integer")
    return {"approval_id": _match(_ID, a["approval_id"], "approval_id"), "store_id": _match(_ID, a["store_id"], "store_id"),
            "fix_id": _match(_ID, a["fix_id"], "an approval's fix_id"), "approver": _text(a["approver"], "approver", 200),
            "tier": a["tier"], "expires_at": _time(a["expires_at"], "expires_at"),
            "scope": (_match(_NAME, scope["resource_type"], "scope resource_type"),
                      _clean_id_text(scope["resource_id"], "scope resource_id"),
                      _match(_NAME, scope["field"], "scope field")),
            "base": None if diff["base"] is None else _text(diff["base"], "approved base"),
            "new": _text(diff["new"], "approved new")}


@_guarded
def _read_evidence(evidence: object) -> list:
    out = []
    for e in _plain_list(evidence, "evidence", MAX_EVIDENCE):
        e = _plain_dict(e, "an evidence entry")
        if type(e.get("kind")) is not str or e["kind"] not in ("apply", "restore"):
            raise ValueError("an evidence entry's kind must be apply or restore")
        out.append({"kind": e["kind"], "approval_id": _match(_ID, e.get("approval_id"), "evidence approval_id"),
                    "fix_id": _match(_ID, e.get("fix_id"), "evidence fix_id"),
                    "store_id": _match(_ID, e.get("store_id"), "evidence store_id"),
                    "diff_sha256": _match(_HEX64, e.get("diff_sha256"), "evidence diff_sha256")})
    return out


# ------------------------------------------------------------------------------------------------ the rules
def _path_ok(p: str) -> bool:
    if not p.startswith("/") or len(p) > 255:
        return False
    segments = p[1:].split("/")
    for i, seg in enumerate(segments):
        if seg == "":
            if i != len(segments) - 1:
                return False
        elif seg in (".", "..") or _SEGMENT.fullmatch(seg) is None:
            return False
    return True


def _redirect_target(target: str, domain: str) -> tuple:
    """('path', path) for this store, ('off', None) for another origin, ('invalid', None) otherwise."""
    own = f"https://{domain}/"
    if target.startswith(own):
        path = target[len(own) - 1:]
        return ("path", path) if _path_ok(path) else ("invalid", None)
    if target.startswith("//") or "://" in target:
        return ("off", None)
    if target.startswith("/"):
        return ("path", target) if _path_ok(target) else ("invalid", None)
    return ("invalid", None)


def _path_key(p: str) -> str:
    return p.casefold().rstrip("/") or "/"


def _first_segment(p: str) -> str:
    return p.casefold().lstrip("/").split("/", 1)[0]


def _target_kind(fix: dict, domain: str) -> str:
    """'forbidden', 'out_of_scope' (this fix type cannot touch this target) or 'ok'."""
    rt, rid, field, ft = fix["resource_type"], fix["resource_id"], fix["field"], fix["fix_type"]
    if any(w in rt for w in FORBIDDEN_WORDS):
        return "forbidden"
    rid_folded = rid.casefold()
    if rt == "theme_asset" and (rid_folded.startswith("config/") or any(w in rid_folded for w in FORBIDDEN_WORDS)):
        return "forbidden"
    if rt == "redirect":
        if _path_ok(rid) and _first_segment(rid) in FORBIDDEN_FIRST_SEGMENTS:
            return "forbidden"
        kind, path = _redirect_target(fix["new_value"], domain)
        if kind == "path" and _first_segment(path) in FORBIDDEN_FIRST_SEGMENTS:
            return "forbidden"
    allowed = {"meta": rt in SEO_TYPES and field in ("seo_title", "seo_description"),
               "alt_text": rt == "image" and field == "alt",
               "redirect": rt == "redirect" and field == "target",
               "json_ld": rt == "theme_asset" and field == "content" and JSONLD_ID.fullmatch(rid) is not None,
               "robots": rt == "theme_asset" and field == "content" and rid == ROBOTS_ID}
    return "ok" if allowed[ft] else "out_of_scope"


def _unsafe(value: str, multi_line: bool) -> bool:
    for c in value:
        cat = unicodedata.category(c)
        if cat == "Cc" and not (multi_line and c in "\n\t"):
            return True
        if cat in _UNSAFE_CATEGORIES:
            return True
    return not unicodedata.is_normalized("NFKC", value)


def _jsonld_valid(text: str) -> bool:
    if text.endswith("\n"):
        text = text[:-1]
    if not (text.startswith(JSONLD_OPEN) and text.endswith(JSONLD_CLOSE)) or len(text) < len(JSONLD_OPEN + JSONLD_CLOSE):
        return False
    body = text[len(JSONLD_OPEN):len(text) - len(JSONLD_CLOSE)]
    if "<" in body:
        return False

    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError("duplicate key")
        return dict(items)

    def constant(name):
        raise ValueError(f"{name} is not JSON")

    try:
        data = json.loads(body, object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError):
        return False
    if type(data) is not dict or type(data.get("@context")) is not str or data["@context"] not in JSONLD_CONTEXTS:
        return False
    if "@graph" in data:
        nodes = data["@graph"]
        if "@type" in data or type(nodes) is not list or not nodes:
            return False
    else:
        nodes = [data]
    for node in nodes:
        if type(node) is not dict or type(node.get("@type")) is not str or node["@type"] not in JSONLD_REQUIRED:
            return False
        need = JSONLD_REQUIRED[node["@type"]]
        value = node.get(need)
        if need in ("itemListElement", "mainEntity"):
            if type(value) is not list or not value:
                return False
        elif type(value) is not str or not value.strip():
            return False
    return True


def _robots_reasons(text: str, wanted: tuple) -> list:
    lines = text.split("\n")
    if len(lines) > MAX_ROBOTS_LINES:
        return ["robots_unverifiable"]
    liquid = [i for i, line in enumerate(lines) if any(t in line for t in ("{%", "%}", "{{", "}}"))]
    if liquid:
        first, last = liquid[0], liquid[-1]
        if tuple(lines[i].strip() for i in liquid) != SHOPIFY_DEFAULT_ROBOTS:
            return ["robots_unverifiable"]
        if any(lines[i].strip() for i in range(first, last + 1) if i not in liquid):
            return ["robots_unverifiable"]
        lines = lines[:first] + lines[last + 1:]
    group_open = False
    for raw in lines:
        if len(raw) > MAX_ROBOTS_LINE:
            return ["robots_unverifiable"]
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, colon, value = line.partition(":")
        key = key.strip().casefold()
        if not colon or key not in ("user-agent", "allow", "disallow", "sitemap"):
            return ["robots_unverifiable"]
        if key == "user-agent":
            if not value.strip():
                return ["robots_unverifiable"]
            group_open = True
        elif key in ("allow", "disallow") and not group_open:
            return ["robots_unverifiable"]
    parsed = robots_mod.parse("\n".join(lines))
    if parsed.lines_ignored:
        return ["robots_unverifiable"]
    out = []
    if any(not parsed.allowed("*", p) for p in PROBE_PATHS):
        out.append("robots_blocks_site")
    if any(not parsed.allowed(w, p) for w in wanted for p in PROBE_PATHS):
        out.append("robots_blocks_wanted_crawler")
    return out


def _redirect_reasons(fix: dict, graph: dict, domain: str) -> list:
    src = fix["resource_id"]
    if not _path_ok(src):
        return ["redirect_invalid"]
    kind, path = _redirect_target(fix["new_value"], domain)
    if kind == "off":
        return ["redirect_off_domain"]
    if kind == "invalid":
        return ["redirect_invalid"]
    me, nxt = _path_key(src), _path_key(path)
    if nxt == me:
        return ["redirect_loop"]
    chained, seen, cur = False, {me}, nxt
    while cur in graph and cur not in seen:
        chained = True
        seen.add(cur)
        k, p = _redirect_target(graph[cur], domain)
        if k != "path":
            break
        cur = _path_key(p)
        if cur == me:
            return ["redirect_loop"]
    for frm, tgt in graph.items():
        if frm != me:
            k, p = _redirect_target(tgt, domain)
            if k == "path" and _path_key(p) == me:
                chained = True
    return ["redirect_chain"] if chained else []


def _value_reasons(fix: dict, graph: dict, store: FixtureStore) -> list:
    v, ft = fix["new_value"], fix["fix_type"]
    multi = ft in ("json_ld", "robots")
    if _unsafe(v, multi):
        return ["value_unsafe_chars"]
    if len(v) > (MAX_FILE if multi else MAX_SINGLE_LINE):
        return ["value_too_long"]
    if ft == "redirect":
        return _redirect_reasons(fix, graph, store.domain)
    if ft == "json_ld":
        return [] if _jsonld_valid(v) else ["jsonld_invalid"]
    if ft == "robots":
        return _robots_reasons(v, store.wanted_crawlers)
    return []


_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")     # Hangul fillers: letters by category, blank on screen


def _named(approver: str) -> bool:
    """A name a person can read: at least one visible letter or digit (the same reading as service-py's consent
    keeper uses for a reviewer; a letter that is only a mark on screen, category Lm, does not count)."""
    return any(unicodedata.category(c) in ("Lu", "Ll", "Lt", "Lo", "Nd", "Nl", "No") and c not in _FILLERS
               for c in approver)


def _target(fix: dict) -> tuple:
    return (fix["resource_type"], fix["resource_id"], fix["field"])


@_guarded
def _decide(store: FixtureStore, fixes: list, now: datetime, evidence: list) -> list:
    """(status, reasons) per fix: would_apply / refused / already_applied. Pure: reads the store, writes nothing."""
    applied = [e for e in evidence if e["kind"] == "apply" and e["store_id"] == store.store_id]
    applied_ids = {e["approval_id"] for e in applied}
    batch_ids = [f["approval"]["approval_id"] for f in fixes if f["approval"] is not None]
    keys = [(f["resource_type"], _path_key(f["resource_id"]) if f["resource_type"] == "redirect" else f["resource_id"],
             f["field"]) for f in fixes]
    graph = {_path_key(src): tgt for src, tgt in store.redirects().items()}
    for f in fixes:
        if f["fix_type"] == "redirect" and f["resource_type"] == "redirect" and f["field"] == "target":
            graph[_path_key(f["resource_id"])] = f["new_value"]
    out = []
    for i, f in enumerate(fixes):
        a, target = f["approval"], _target(f)
        kind = _target_kind(f, store.domain)
        current = store.read(*target)
        if a is not None and kind == "ok" and current == f["new_value"] == a["new"]:
            d = diff_sha256(store.store_id, f["fix_type"], target, a["base"], a["new"])
            if any(e["approval_id"] == a["approval_id"] and e["fix_id"] == f["fix_id"] and e["diff_sha256"] == d
                   for e in applied):
                out.append(("already_applied", ()))
                continue
        reasons = set()
        if kind == "forbidden":
            reasons.add("forbidden_resource")
        elif kind == "out_of_scope":
            reasons.add("out_of_scope")
        elif f["resource_type"] in SEO_TYPES + ("image",) and not store.exists(f["resource_type"], f["resource_id"]):
            reasons.add("resource_not_found")
        if a is None:
            reasons.add("approval_missing")
        else:
            if a["tier"] == 0:
                reasons.add("not_approved")
            elif a["tier"] != APPROVED_TIER:
                reasons.add("approval_tier_unknown")
            if not _named(a["approver"]):
                reasons.add("approver_unnamed")
            if a["store_id"] != store.store_id:
                reasons.add("approval_wrong_store")
            if a["fix_id"] != f["fix_id"]:
                reasons.add("approval_mismatch")
            if now >= a["expires_at"]:
                reasons.add("approval_expired")
            if a["scope"] != target:
                reasons.add("out_of_scope")
            if f["new_value"] != a["new"]:
                reasons.add("diff_not_approved")
            if a["approval_id"] in applied_ids or batch_ids.count(a["approval_id"]) > 1:
                reasons.add("approval_reused")
            if kind == "ok" and "resource_not_found" not in reasons:
                if sha256_text(current) != sha256_text(a["base"]):
                    reasons.add("stale_base")
                if a["base"] == a["new"]:
                    reasons.add("no_change")
        if kind == "ok":
            reasons.update(_value_reasons(f, graph, store))
        if keys.count(keys[i]) > 1:
            reasons.add("conflicting_fixes")
        out.append(("refused", tuple(sorted(reasons))) if reasons else ("would_apply", ()))
    return out


# ------------------------------------------------------------------------------------------------ bundle
def _bundle_entry(store: FixtureStore, fix: dict) -> dict:
    a, target = fix["approval"], _target(fix)
    original = store.read(*target)
    return {"store_id": store.store_id, "fix_id": fix["fix_id"], "approval_id": a["approval_id"],
            "fix_type": fix["fix_type"], "resource_type": target[0], "resource_id": target[1], "field": target[2],
            "original": original, "resource_existed": store.exists(target[0], target[1]),
            "original_sha256": sha256_text(original), "applied_sha256": sha256_text(fix["new_value"]),
            "diff_sha256": diff_sha256(store.store_id, fix["fix_type"], target, a["base"], a["new"])}


def _restore_into(resources: dict, entry: dict) -> None:
    """Undo one entry on a plain resources dict (the same steps a FixtureStore restore takes)."""
    rt, rid, field = entry["resource_type"], entry["resource_id"], entry["field"]
    if entry["original"] is not None:
        resources.setdefault(rt, {}).setdefault(rid, {})[field] = entry["original"]
        return
    fields = resources.get(rt, {}).get(rid)
    if fields is not None:
        fields.pop(field, None)
        if not entry["resource_existed"] and not fields:
            del resources[rt][rid]
            if not resources[rt]:
                del resources[rt]


def _bundle_restores_exactly(store: FixtureStore, bundle: tuple, fixes: list) -> bool:
    before = store._resources_copy()
    trial = copy.deepcopy(before)
    for fix in fixes:
        rt, rid, field = _target(fix)
        trial.setdefault(rt, {}).setdefault(rid, {})[field] = fix["new_value"]
    for entry in reversed(bundle):
        _restore_into(trial, entry)
    return trial == before


@_guarded
def _read_bundle(bundle: object) -> tuple:
    out, seen = [], set()
    for e in _plain_list(bundle, "bundle", MAX_FIXES):
        e = _plain_dict(e, "a bundle entry")
        need = {"store_id", "fix_id", "approval_id", "fix_type", "resource_type", "resource_id", "field", "original",
                "resource_existed", "original_sha256", "applied_sha256", "diff_sha256"}
        if set(e) != need:
            raise ValueError("a bundle entry must have exactly " + ", ".join(sorted(need)))
        original = None if e["original"] is None else _text(e["original"], "bundle original")
        if type(e["resource_existed"]) is not bool:
            raise ValueError("resource_existed must be true or false")
        if original is None and e["original_sha256"] is not None or \
                original is not None and e["original_sha256"] != sha256_text(original):
            raise ValueError("a bundle entry's original does not match its hash")
        target = (_match(_NAME, e["resource_type"], "bundle resource_type"),
                  _clean_id_text(e["resource_id"], "bundle resource_id"), _match(_NAME, e["field"], "bundle field"))
        if target in seen:
            raise ValueError("a bundle names one target twice")
        seen.add(target)
        out.append({**e, "store_id": _match(_ID, e["store_id"], "bundle store_id"),
                    "applied_sha256": _match(_HEX64, e["applied_sha256"], "bundle applied_sha256"),
                    "diff_sha256": _match(_HEX64, e["diff_sha256"], "bundle diff_sha256"),
                    "fix_id": _match(_ID, e["fix_id"], "bundle fix_id"),
                    "approval_id": _match(_ID, e["approval_id"], "bundle approval_id"), "original": original})
    return tuple(out)


def _evidence(kind: str, now: str, entry: dict, before: Optional[str], after: Optional[str], seq: int,
              approver: Optional[str]) -> dict:
    return {"seq": seq, "kind": kind, "at": now, "store_id": entry["store_id"], "fix_id": entry["fix_id"],
            "approval_id": entry["approval_id"], "approver": approver, "resource_type": entry["resource_type"],
            "resource_id": entry["resource_id"], "field": entry["field"], "before_sha256": sha256_text(before),
            "after_sha256": sha256_text(after), "diff_sha256": entry["diff_sha256"]}


def _restore(store: FixtureStore, written: list, now: str, evidence: list) -> bool:
    """Undo ``written`` bundle entries newest first. True when every one restored exactly."""
    ok = True
    for entry in reversed(written):
        rt, rid, field = entry["resource_type"], entry["resource_id"], entry["field"]
        before = store.read(rt, rid, field)
        try:
            store.write(rt, rid, field, entry["original"], restoring=True, drop_resource=not entry["resource_existed"])
        except Exception:
            ok = False
            continue
        after = store.read(rt, rid, field)
        if after != entry["original"] or (not entry["resource_existed"] and entry["original"] is None
                                          and store.exists(rt, rid)):
            ok = False
        evidence.append(_evidence("restore", now, entry, before, after, len(evidence) + 1, None))
    return ok


# ------------------------------------------------------------------------------------------------ public
def _outcome_without_writes(decisions: list) -> str:
    if all(st == "already_applied" for st, _ in decisions):
        return "no_op"
    return "refused"


def plan(store: FixtureStore, fixes: list, now: str, evidence=()) -> Plan:
    """The dry run: every fix's decision and the rollback bundle ``apply`` would save. Writes nothing."""
    store = _require_fixture(store)
    parsed, when, prior = _read_fixes(fixes), _time(now, "now"), _read_evidence(evidence)
    decisions = _decide(store, parsed, when, prior)
    go = [f for f, (st, _) in zip(parsed, decisions) if st == "would_apply"]
    bundle = tuple(_bundle_entry(store, f) for f in go)
    outcome = "would_apply" if go else _outcome_without_writes(decisions)
    return Plan(outcome, tuple(FixDecision(f["fix_id"], st, rs) for f, (st, rs) in zip(parsed, decisions)), bundle)


def apply(store: FixtureStore, fixes: list, now: str, evidence=()) -> ApplyResult:
    """Decide, save the rollback bundle, then write; any failed write rolls the whole batch back (``not_applied``)."""
    store = _require_fixture(store)
    parsed, when, prior = _read_fixes(fixes), _time(now, "now"), _read_evidence(evidence)
    decisions = _decide(store, parsed, when, prior)
    go = [i for i, (st, _) in enumerate(decisions) if st == "would_apply"]

    def result(outcome: str, go_status: str, go_reasons: tuple, bundle: tuple, ev: list) -> ApplyResult:
        rows = []
        for i, (f, (st, rs)) in enumerate(zip(parsed, decisions)):
            rows.append(FixDecision(f["fix_id"], go_status, go_reasons) if i in go else FixDecision(f["fix_id"], st, rs))
        return ApplyResult(outcome, tuple(rows), bundle, tuple(ev))

    if not go:
        return result(_outcome_without_writes(decisions), "", (), (), [])
    fixes_go = [parsed[i] for i in go]
    bundle = tuple(_bundle_entry(store, f) for f in fixes_go)
    if not _bundle_restores_exactly(store, bundle, fixes_go):
        return result("not_applied", "not_applied", ("rollback_not_saved",), (), [])
    try:
        store.save_bundle(bundle)
    except Exception:
        return result("not_applied", "not_applied", ("rollback_not_saved",), (), [])
    ev: list = []
    written: list = []
    for fix, entry in zip(fixes_go, bundle):
        rt, rid, field = _target(fix)
        before = store.read(rt, rid, field)
        try:
            store.write(rt, rid, field, fix["new_value"])
            if store.read(rt, rid, field) != fix["new_value"]:
                written.append(entry)               # something was written, and not what was approved: undo it
                raise WriteFailed("read-back does not match the approved value")
        except Exception:
            if not _restore(store, written, now, ev):
                return result("rollback_failed", "not_applied", ("batch_write_failed", "rollback_failed"), bundle, ev)
            return result("not_applied", "not_applied", ("batch_write_failed",), bundle, ev)
        written.append(entry)
        ev.append(_evidence("apply", now, entry, before, fix["new_value"], len(ev) + 1, fix["approval"]["approver"]))
    return result("applied", "applied", (), bundle, ev)


def rollback(store: FixtureStore, bundle, now: str) -> RollbackResult:
    """Restore a saved bundle, newest entry first. Refuses (writing nothing) when the bundle is for another store or
    any field no longer holds the value that was applied (someone changed it since: a person checks)."""
    store = _require_fixture(store)
    _time(now, "now")
    entries = _read_bundle(bundle)
    reasons = set()
    for e in entries:
        if e["store_id"] != store.store_id:
            reasons.add("rollback_wrong_store")
        elif sha256_text(store.read(e["resource_type"], e["resource_id"], e["field"])) != e["applied_sha256"]:
            reasons.add("rollback_stale")
    if reasons:
        return RollbackResult("refused", tuple(sorted(reasons)), ())
    ev: list = []
    ok = _restore(store, list(entries), now, ev)
    return RollbackResult("restored" if ok else "rollback_failed", () if ok else ("rollback_failed",), tuple(ev))
