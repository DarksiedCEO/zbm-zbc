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
At MVP an approval is caller data: nothing here proves a person made it. Live wiring must verify every approval
against the approval store / tier-0 UI before this module sees it.

A fix is written only when every rule below holds; otherwise it is refused with every reason that applies:
- ``approval_missing`` (no approval), ``not_approved`` (tier 0), ``approval_tier_unknown``, ``approver_unnamed``
  (the approver's NFKC form is not printable ASCII with at least one letter or digit), ``approval_wrong_store``,
  ``approval_mismatch`` (the approval names another fix), ``approval_expired`` (``now`` at or after ``expires_at``),
  ``approval_reused`` (the approval id is already spent: in an ``apply`` entry of the evidence passed in, or in any
  bundle this store has saved, whatever the caller passes; or it appears twice in this batch), ``diff_not_approved``
  (the proposed value is not exactly the approved value: a whitespace-only change is a change).
- ``forbidden_resource``: any checkout, payment, shipping or settings resource (a resource type containing
  "checkout", "payment", "shipping" or "setting"; a theme file under ``config/`` or whose path contains one of those
  words), and any redirect from or to a path any of whose segments, case aside and with an extension such as ``.js``
  removed, is ``admin``, ``cart``, ``carts``, ``checkout``, ``checkouts``, ``account``, ``orders`` or ``payments``
  (every segment is checked, so a locale prefix such as ``/en-us/cart`` does not hide one). Checked first; an approval
  never overrides it.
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
- Redirects. Every target, stored or proposed, is canonicalised first (``canonical_target``: scheme and host
  lower-cased, a trailing dot and the scheme's default port dropped, this store's own origin over http or https turned
  into a path). ``redirect_invalid``: a from-path or path that is not ``/`` then segments of ASCII letters, digits and
  ``._~-`` (no empty, "." or ".." segment, no query, at most 255 characters), or a target that is no URL at all.
  ``redirect_off_domain``: a host that is definitively another site, or a non-web scheme. ``redirect_target_ambiguous``:
  a host that cannot be classified for sure (userinfo, a backslash anywhere, an IP literal, a non-LDH host, a
  non-default port on this store's host, a subdomain or parent of this store's domain). ``redirect_duplicate``: a
  stored redirect has the same from-path up to case and a trailing slash but is not the same text.
  ``redirect_loop`` (the target leads back to the from-path) and ``redirect_chain`` (the target is itself redirected,
  or another redirect already points at this from-path) are found on one graph of all the store's redirects plus every
  redirect proposed in the batch, refused ones included, after canonicalising: own and ambiguous targets are followed,
  other sites are not. A STORED target is read more leniently than a proposed one (``stored_target_key``): one
  containing a backslash anywhere is unreadable before anything is stripped; otherwise its fragment, query and
  userinfo are stripped, its path is normalised (percent-encoded unreserved characters decoded, runs of "/"
  collapsed; any other escape is unreadable), and it is canonicalised. A STORED source is read the same way
  (``stored_source_key``: normalised, then it must be a plain path; a query, fragment, backslash or reserved escape
  makes it unreadable), and the graph and the duplicate check use that key. If any stored target still cannot be
  reduced to a definite path (own or ambiguous host) or a definite other site (``https:/path``, a relative path, a
  non-LDH host, an unreadable path ...), or any stored source is unreadable, every redirect write in that store is
  refused
  (``store_redirects_unreadable``) and ``Plan`` / ``ApplyResult`` name the offending stored redirects
  (``unreadable_redirects``). A PROPOSED target with a fragment, query or userinfo is still refused. Paths compare case-insensitively and without a trailing slash, which may call two distinct
  paths one (fails toward refusing).
- JSON-LD (``jsonld_invalid`` unless all hold): exactly ``<script type="application/ld+json">`` + JSON + ``</script>``
  with at most one trailing newline; literal JSON only: none of ``{{``, ``}}``, ``{%``, ``%}``, ``<``, ``>`` or ``&``
  anywhere inside (no Liquid, no script break-out, no entities; compact JSON whose nested objects end in ``}}`` is
  refused too, so a producer writes them with a space or a newline); strict JSON (no duplicate keys, no NaN or
  Infinity); an object whose ``@context`` is schema.org (http or https, with or without the final slash);
  one node, or a non-empty ``@graph`` of nodes, each with an ``@type`` from a fixed list and that type's required
  property: Product / Organization / LocalBusiness / WebSite ``name``, Article ``headline``, BreadcrumbList
  ``itemListElement`` and FAQPage ``mainEntity`` (non-empty lists). This is a structural check only; the schema
  agent (SEO-X3) owns full schema.org and rich-result validation.
- robots.txt.liquid. The C3 AI-crawler gate was not on main when this was built, so this reads the file itself and
  fails closed. ``robots_rule_after_default_block``: any non-comment line after Shopify's default block (a rule there
  may join the last default group, so its group cannot be told); literal rules go before the block.
  ``robots_dangling_group``: the last directive before the block is not an ``Allow`` or ``Disallow`` (a
  ``User-agent`` with no rule after it, or a ``Sitemap``): Shopify's first default ``User-agent`` would join it.
  ``robots_unverifiable``: Liquid other than Shopify's default ``robots.default_groups`` block (exactly
  its nine lines in order with only blank lines between), a literal line inside that block, a line that is not
  ``User-agent`` / ``Allow`` / ``Disallow`` / ``Sitemap`` (case aside) or a comment, a rule before any group, a
  user-agent that is not ``*`` or a plain token of ASCII letters, digits, ``_`` and ``-``, a line over 2,000
  characters or a file over 20,000 lines. The literal lines are grouped by RFC 9309 (``primitives.robots``). A group
  is checked when it names ``*`` or a crawler related to one the client wants (either token contains the other, case
  aside, so ``Googlebot-Image`` counts for ``Googlebot``); a group only for other crawlers is not. In a checked group
  every non-empty ``Disallow`` is refused unless its first segment is one of Shopify's non-content paths, a fixed list
  (``ROBOTS_NON_CONTENT``: admin, cart, carts, checkout, checkouts, account, orders, search, policies, apps, services,
  recommendations): in a ``*`` group ``robots_blocks_site`` when it matches ``/`` and ``robots_blocks_content``
  otherwise; in a group for a wanted crawler ``robots_blocks_wanted_crawler``. ``Allow`` rules never excuse a
  ``Disallow``. The one exception is a pure removal: compared with the approved base, the same crawlers, the same
  ``Allow`` rules for each, and each crawler's ``Disallow`` rules a strict sub-multiset of what it had; that change is
  applied without the Disallow check (it can only unblock). Shopify's default groups are not evaluated (they come
  from Shopify, not from this file).

Batches. ``plan`` is the dry run: it decides every fix and builds the rollback bundle, and writes nothing.
``apply`` decides the same way, then, before any write, builds the rollback bundle (``bundle_id`` = SHA-256 of its
store id and entries), checks on a copy that it restores the store exactly, saves it with the store
(``save_bundle`` records its canonical text and that text's SHA-256) and reads it back; a bundle that cannot be saved
stops the batch with nothing written (``rollback_not_saved``). Writes go in batch order and each is read back; a
failed or mismatched write restores every write already made in that batch, newest first, and the batch reports
``not_applied`` (``batch_write_failed``), never applied. A restore that fails reports ``rollback_failed``: the saved
bundle is what a person restores from. An evidence entry is made for every write and every restore, and a
``restore_failed`` entry (resource and reason) for every restore that fails.

``rollback(store, bundle, now)`` restores only a bundle this store saved: looked up by its id, the saved text still
hashing to what was recorded, its content still fitting its id, and the bundle passed identical byte for byte to it;
anything else is ``bundle_unknown``. Rollback is last in, first out across the whole store (``rollback_not_latest``):
the bundle must be the newest one in the store whose batch was applied and not rolled back (a failed batch's bundle
never was applied). Before writing, rollback builds the state it would produce and runs apply's must-never checks on
every restored entry (forbidden resource, scope, apply's value rules on the restored value: unsafe characters,
length, JSON-LD; the redirect rules on that state's graph, no unreadable stored redirect, the robots rules); any
failure refuses the whole rollback (``rollback_would_violate`` plus the specific
reasons) and writes nothing.

Apply proves its rollback first: a fix that passes every other rule is still refused (``rollback_not_possible``)
when restoring the field's current value (the state a rollback would produce) would fail those same checks, e.g.
retargeting a redirect whose current target is ``/cart``, repairing an existing chain (its rollback would recreate
it; a person makes that change), any robots change while the current file breaks the robots rules (including a
pure removal from such a file), and replacing a current value that breaks the value rules (an invalid JSON-LD
snippet, a title with invisible characters or over the length limit): a person makes those changes. Every entry must also pass the forbidden-resource and scope checks, belong to this store and still
hold the applied value (``rollback_stale``); any failure refuses the whole rollback and writes nothing.

Idempotency: a fix whose approval id, fix id and exact diff (SHA-256 of store, fix type, target, base and new) were
already written or bundled (the evidence passed in, or this store's saved bundles) and whose new value is still in
place is ``already_applied`` and nothing is written; a batch of only such fixes is ``no_op``. Any other reuse of a
spent approval id is ``approval_reused``, also after a rollback or a failed batch: an approval is spent once its
bundle is saved (a retry needs a new approval).

Malformed input (wrong types, unknown or missing keys, bad ids, times or sizes, duplicate fix ids) raises ValueError
and nothing is written.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from primitives import robots as robots_mod

LIVE_ENABLED = False

FIX_TYPES = ("meta", "alt_text", "redirect", "json_ld", "robots")
REASONS = ("approval_missing", "not_approved", "approval_tier_unknown", "approver_unnamed", "approval_wrong_store",
           "approval_mismatch", "approval_expired", "approval_reused", "diff_not_approved", "forbidden_resource",
           "out_of_scope", "resource_not_found", "stale_base", "no_change", "conflicting_fixes", "value_unsafe_chars",
           "value_too_long", "redirect_invalid", "redirect_off_domain", "redirect_target_ambiguous", "redirect_loop",
           "redirect_chain", "redirect_duplicate", "store_redirects_unreadable", "jsonld_invalid", "robots_unverifiable",
           "robots_rule_after_default_block", "robots_dangling_group", "rollback_not_possible", "robots_blocks_site",
           "robots_blocks_content", "robots_blocks_wanted_crawler", "batch_write_failed", "rollback_not_saved",
           "rollback_failed")
ROLLBACK_REASONS = ("bundle_unknown", "rollback_not_latest", "rollback_would_violate", "forbidden_resource",
                    "out_of_scope", "rollback_wrong_store", "rollback_stale", "rollback_failed")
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
# A redirect from or to a path with any of these segments (case aside, an extension such as ".js" removed) is refused;
# checking every segment also covers locale prefixes ("/en-us/cart").
FORBIDDEN_SEGMENTS = frozenset({"admin", "cart", "carts", "checkout", "checkouts", "account", "orders", "payments"})
# The only robots Disallow values allowed: Shopify's non-content paths (a fixed list), by first segment.
ROBOTS_NON_CONTENT = frozenset({"admin", "cart", "carts", "checkout", "checkouts", "account", "orders", "search",
                                "policies", "apps", "services", "recommendations"})
CONTENT_SECTIONS = {"product": "/products/", "collection": "/collections/", "page": "/pages/", "article": "/blogs/"}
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
    bundle: Optional[dict]   # the rollback bundle apply would save ({bundle_id, store_id, entries}); None if no write
    unreadable_redirects: tuple = ()   # stored redirects (from-paths) whose targets block every redirect write


@dataclass(frozen=True)
class ApplyResult:
    outcome: str         # applied / refused / no_op / not_applied / rollback_failed
    decisions: tuple
    bundle: Optional[dict]   # the saved rollback bundle; None when nothing was saved
    evidence: tuple      # one entry per write and per restore
    unreadable_redirects: tuple = ()   # stored redirects (from-paths) whose targets block every redirect write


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
        self._bundles: dict = {}          # bundle_id -> (SHA-256 recorded at save, the bundle's canonical JSON text)
        self._bundle_state: dict = {}     # bundle_id -> [save order, "saved" / "applied" / "rolled_back"]

    store_id = property(lambda self: self._store_id)
    domain = property(lambda self: self._domain)
    wanted_crawlers = property(lambda self: self._wanted)

    @property
    def saved_bundles(self) -> tuple:
        """Every saved bundle whose text still hashes to what was recorded at save time, oldest first."""
        return tuple(b for b in (self.saved_bundle(i) for i in self._bundles) if b is not None)

    def saved_bundle(self, bundle_id: object) -> Optional[dict]:
        """The bundle saved under ``bundle_id``, or None when there is none or its text no longer matches the
        hash recorded when it was saved."""
        if type(bundle_id) is not str or bundle_id not in self._bundles:
            return None
        recorded, text = self._bundles[bundle_id]
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != recorded:
            return None
        bundle = json.loads(text)
        if type(bundle) is not dict or bundle.get("bundle_id") != bundle_id or bundle_id != _bundle_id(bundle):
            return None
        return bundle

    def type_exists(self, rt: str) -> bool:
        return rt in self._res

    def read(self, rt: str, rid: str, field: str) -> Optional[str]:
        return self._res.get(rt, {}).get(rid, {}).get(field)

    def exists(self, rt: str, rid: str) -> bool:
        return rid in self._res.get(rt, {})

    def redirects(self) -> dict:
        return {rid: f["target"] for rid, f in self._res.get("redirect", {}).items() if "target" in f}

    def write(self, rt: str, rid: str, field: str, value: Optional[str], restoring: bool = False,
              drop_resource: bool = False, drop_type: bool = False) -> None:
        """Set one field (``None`` removes it; ``drop_resource`` then removes an emptied resource and ``drop_type``
        an emptied resource type)."""
        if (rt, rid, field) in (self._fail_restore if restoring else self._fail):
            raise WriteFailed(f"injected write failure on {rt} {rid} {field}")
        if value is None:
            _remove(self._res, rt, rid, field, drop_resource, drop_type)
            return
        self._res.setdefault(rt, {}).setdefault(rid, {})[field] = value

    def save_bundle(self, bundle: dict) -> None:
        """Record a bundle under its id, with the SHA-256 of its canonical text (what ``rollback`` checks)."""
        if self._bundle_fails:
            raise BundleSaveFailed("injected: the rollback bundle could not be saved")
        text = _canonical(bundle)
        self._bundles[bundle["bundle_id"]] = (hashlib.sha256(text.encode("utf-8")).hexdigest(), text)
        self._bundle_state[bundle["bundle_id"]] = [len(self._bundle_state), "saved"]

    def bundle_state(self, bundle_id: str) -> Optional[str]:
        state = self._bundle_state.get(bundle_id)
        return None if state is None else state[1]

    def mark_bundle(self, bundle_id: str, state: str) -> None:
        """Record that a saved bundle's batch was applied, or that the bundle was rolled back."""
        if bundle_id not in self._bundle_state or state not in ("applied", "rolled_back"):
            raise ValueError("unknown bundle or state")
        self._bundle_state[bundle_id][1] = state

    def latest_applied_bundle(self) -> Optional[str]:
        """The id of the newest bundle, in the whole store, whose batch was applied and not rolled back (reads only
        the store's own order and state table, never bundle content)."""
        live = []
        for bid, row in self._bundle_state.items():
            if type(row) is not list or len(row) != 2 or type(row[0]) is not int or type(row[1]) is not str:
                raise ValueError("the store's bundle table is unreadable")
            if row[1] == "applied":
                live.append((row[0], bid))
        return max(live)[1] if live else None

    def resources_view(self) -> dict:
        """The live resources, for read-only checks inside this module."""
        return self._res

    def snapshot(self) -> dict:
        return {"store_id": self._store_id, "domain": self._domain, "wanted_crawlers": list(self._wanted),
                "resources": copy.deepcopy(self._res)}

    def _resources_copy(self) -> dict:
        return copy.deepcopy(self._res)


def _remove(res: dict, rt: str, rid: str, field: str, drop_resource: bool, drop_type: bool) -> None:
    fields = res.get(rt, {}).get(rid)
    if fields is None:
        return
    fields.pop(field, None)
    if drop_resource and not fields:
        del res[rt][rid]
        if drop_type and not res[rt]:
            del res[rt]


def _canonical(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _bundle_id(bundle: dict) -> Optional[str]:
    """SHA-256 of a bundle's store id and entries (its content without the id itself)."""
    try:
        return hashlib.sha256(_canonical({"store_id": bundle["store_id"], "entries": bundle["entries"]})
                              .encode("ascii")).hexdigest()
    except Exception:
        return None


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
        if type(e.get("kind")) is not str or e["kind"] not in ("apply", "restore", "restore_failed"):
            raise ValueError("an evidence entry's kind must be apply, restore or restore_failed")
        out.append({"kind": e["kind"], "approval_id": _match(_ID, e.get("approval_id"), "evidence approval_id"),
                    "fix_id": _match(_ID, e.get("fix_id"), "evidence fix_id"),
                    "store_id": _match(_ID, e.get("store_id"), "evidence store_id"),
                    "diff_sha256": _match(_HEX64, e.get("diff_sha256"), "evidence diff_sha256")})
    return out


# ------------------------------------------------------------------------------------------------ the rules
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
_PORT = re.compile(r"[0-9]{1,5}")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):(.*)", re.DOTALL)
_DEFAULT_PORTS = {"http": 80, "https": 443}
_NON_CONTENT = re.compile(r"/(" + "|".join(sorted(ROBOTS_NON_CONTENT)) + r")(?:[/.?*$]\S*)?", re.IGNORECASE)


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


def canonical_target(target: str, domain: str) -> tuple:
    """Classify a redirect target after canonicalising it (scheme and host lower-cased, a trailing dot and the
    scheme's default port dropped, this store's own origin turned into a path):
    ('path', path) for this store; ('off', None) for definitively another site; ('ambiguous', path or None) when the
    host cannot be classified for sure (userinfo, a backslash, an IP literal, a non-LDH host, a non-default port on
    this store's host, a subdomain or parent of this store's domain); ('invalid', None) for anything else."""
    if target.startswith("/") and not target.startswith("//"):
        return ("path", target) if _path_ok(target) else ("invalid", None)
    if target.startswith("//"):
        scheme, rest = "", target[2:]
    else:
        m = _SCHEME.fullmatch(target)
        if m is None:
            return ("invalid", None)
        scheme, after = m.group(1).lower(), m.group(2)
        if scheme not in _DEFAULT_PORTS or not after.startswith("//"):
            return ("off", None)                # mailto:, javascript:, ftp:// ...: not a page of this store
        rest = after[2:]
    cuts = [i for i in (rest.find("/"), rest.find("?"), rest.find("#")) if i >= 0]
    cut = min(cuts) if cuts else len(rest)
    authority, path = rest[:cut], rest[cut:] or "/"
    if "\\" in rest:                       # browsers read a backslash as "/": the host is not what it seems
        return ("ambiguous", None)
    # userinfo ("@") and IP-literal brackets ("[") need no rule of their own: neither character is allowed by the
    # host grammar below, so such an authority is ("ambiguous", None) there
    host, colon, port = authority.partition(":")
    host = host.lower()
    if host.endswith("."):
        host = host[:-1]
    if not host.isascii() or _HOST.fullmatch(host) is None or host.replace(".", "").isdigit():
        return ("ambiguous", None)
    if colon:
        if _PORT.fullmatch(port) is None:
            return ("ambiguous", None)
        if scheme and int(port) == _DEFAULT_PORTS[scheme]:
            colon = ""
    readable = path if _path_ok(path) else None
    if host == domain:
        if colon:
            return ("ambiguous", readable)
        return ("path", path) if readable else ("invalid", None)
    if host.endswith("." + domain) or domain.endswith("." + host):
        return ("ambiguous", readable)
    return ("off", None)


def stored_target_key(target: str, domain: str) -> tuple:
    """Where a STORED redirect leads, for the graph: the fragment, the query and any userinfo are stripped, then the
    target is canonicalised. ('follow', path key) for this store or an ambiguous host with a readable path;
    ('off', None) for a definite other site or a non-web scheme; ('unreadable', None) for anything else, including
    ``https:/path`` (a web scheme without "//") and any target containing a backslash (checked before anything is
    stripped). The path part is normalised as a stored source is (``_normalise_stored_path``)."""
    if "\\" in target:
        return ("unreadable", None)
    t = target.split("#", 1)[0].split("?", 1)[0]
    m = _SCHEME.fullmatch(t)
    if m is not None and m.group(1).lower() in _DEFAULT_PORTS and not m.group(2).startswith("//"):
        return ("unreadable", None)
    if t.startswith("//") or (m is not None and m.group(2).startswith("//")):
        start = t.index("//") + 2
        rest = t[start:]
        cut = rest.find("/")
        authority, tail = (rest, "") if cut < 0 else (rest[:cut], rest[cut:])
        tail = _normalise_stored_path(tail) if tail else tail
        if tail is None:
            return ("unreadable", None)
        t = t[:start] + authority.rsplit("@", 1)[-1] + tail
    elif t.startswith("/"):
        t = _normalise_stored_path(t)
        if t is None:
            return ("unreadable", None)
    kind, path = canonical_target(t, domain)
    if kind in ("path", "ambiguous") and path is not None:
        return ("follow", _path_key(path))
    if kind == "off":
        return ("off", None)
    return ("unreadable", None)


_PCT = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _normalise_stored_path(path: str) -> Optional[str]:
    """A stored path with percent-encoded unreserved characters decoded and runs of "/" collapsed; None when it keeps
    any other "%" escape (a reserved character: ambiguous)."""
    decoded = _PCT.sub(lambda m: chr(int(m.group(1), 16)) if chr(int(m.group(1), 16)) in _UNRESERVED else m.group(0),
                       path)
    if "%" in decoded:
        return None
    return re.sub(r"/{2,}", "/", decoded)


def stored_source_key(source: str) -> Optional[str]:
    """A STORED redirect's from-path as a graph key (percent-decoded unreserved characters, "//" collapsed, case and
    a trailing slash aside), or None when it carries a query, a fragment, a backslash, a reserved escape or is not a
    plain path afterwards."""
    # no rule of its own for "?", "#", "\\" or a missing leading "/": the plain-path grammar (``_path_ok``) refuses all
    # of them after normalising, and an escaped "?" or "#" is a reserved escape (refused by the normaliser)
    path = _normalise_stored_path(source)
    return _path_key(path) if path is not None and _path_ok(path) else None


def _stored_redirects_unreadable(redirects: dict, domain: str) -> tuple:
    return tuple(sorted(src for src, tgt in redirects.items()
                        if stored_source_key(src) is None or stored_target_key(tgt, domain)[0] == "unreadable"))


def _stored_graph(redirects: dict, domain: str) -> dict:
    graph = {}
    for src, tgt in redirects.items():
        key = stored_source_key(src)
        if key is not None:
            kind, to = stored_target_key(tgt, domain)
            graph[key] = to if kind == "follow" else None
    return graph


def unreadable_redirects(store: "FixtureStore") -> tuple:
    """The store's redirects (from-paths) whose source or target cannot be read for sure: a source that is not a
    plain path after normalising, or a target that cannot be reduced to a definite path or a definite other site.
    While there is one, every redirect write in the store is refused (``store_redirects_unreadable``)."""
    return _stored_redirects_unreadable(store.redirects(), store.domain)


def _path_key(p: str) -> str:
    return p.casefold().rstrip("/") or "/"


def _protected(path: str) -> bool:
    """A path with a protected segment anywhere (any locale prefix, case aside, an extension removed)."""
    return any(seg.split(".", 1)[0] in FORBIDDEN_SEGMENTS for seg in path.casefold().split("/"))


def _target_kind(fix: dict, domain: str) -> str:
    """'forbidden', 'out_of_scope' (this fix type cannot touch this target) or 'ok'."""
    rt, rid, field, ft = fix["resource_type"], fix["resource_id"], fix["field"], fix["fix_type"]
    if any(w in rt for w in FORBIDDEN_WORDS):
        return "forbidden"
    rid_folded = rid.casefold()
    if rt == "theme_asset" and (rid_folded.startswith("config/") or any(w in rid_folded for w in FORBIDDEN_WORDS)):
        return "forbidden"
    if rt == "redirect":
        if _protected(rid):
            return "forbidden"
        kind, path = canonical_target(fix["new_value"], domain)
        if path is not None and _protected(path):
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


_JSONLD_BANNED = ("{{", "}}", "{%", "%}", "<", ">", "&")


def _jsonld_valid(text: str) -> bool:
    if text.endswith("\n"):
        text = text[:-1]
    if not (text.startswith(JSONLD_OPEN) and text.endswith(JSONLD_CLOSE)) or len(text) < len(JSONLD_OPEN + JSONLD_CLOSE):
        return False
    body = text[len(JSONLD_OPEN):len(text) - len(JSONLD_CLOSE)]
    if any(b in body for b in _JSONLD_BANNED):          # literal JSON only: no Liquid, no markup, no entities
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


def _robots_literal(text: str) -> Optional[str]:
    """The literal (non-Liquid) lines of a robots.txt.liquid file, or None when the file cannot be read for sure."""
    literal, reason = _robots_read(text)
    return literal if reason is None else None


def _robots_read(text: str) -> tuple:
    """(literal lines, None), or (None, the refusal reason)."""
    unreadable = (None, "robots_unverifiable")
    lines = text.split("\n")
    if len(lines) > MAX_ROBOTS_LINES:
        return unreadable
    liquid = [i for i, line in enumerate(lines) if any(t in line for t in ("{%", "%}", "{{", "}}"))]
    if liquid:
        first, last = liquid[0], liquid[-1]
        if tuple(lines[i].strip() for i in liquid) != SHOPIFY_DEFAULT_ROBOTS:
            return unreadable
        if any(lines[i].strip() for i in range(first, last + 1) if i not in liquid):
            return unreadable
        if any(line.split("#", 1)[0].strip() for line in lines[last + 1:]):
            # Shopify renders the default groups first; a rule after them may join the last default group
            return (None, "robots_rule_after_default_block")
        lines = lines[:first]
        directives = [ln.split("#", 1)[0].strip() for ln in lines if ln.split("#", 1)[0].strip()]
        if directives and directives[-1].partition(":")[0].strip().casefold() not in ("allow", "disallow"):
            # a User-agent (or any other directive) right before the block, with no rule after it: Shopify's first
            # default "User-agent" line would join that group
            dangling = True
        else:
            dangling = False
    else:
        dangling = False
    group_open = False
    for raw in lines:
        if len(raw) > MAX_ROBOTS_LINE:
            return unreadable
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, colon, value = line.partition(":")
        key = key.strip().casefold()
        if not colon or key not in ("user-agent", "allow", "disallow", "sitemap"):
            return unreadable
        if key == "user-agent":
            token = value.split("/", 1)[0].strip()
            if token != "*" and _CRAWLER.fullmatch(token) is None:
                return unreadable
            group_open = True
        elif key in ("allow", "disallow") and not group_open:
            return unreadable
    literal = "\n".join(lines)
    if robots_mod.parse(literal).lines_ignored:
        return unreadable
    return (None, "robots_dangling_group") if dangling else (literal, None)


def _agent_rules(literal: str) -> dict:
    out: dict = {}
    for g in robots_mod.parse(literal).groups:
        for a in g.agents:
            out.setdefault(a.casefold(), []).extend(g.rules)
    return out


def _pure_removal(base: Optional[str], new_literal: str) -> bool:
    """True when the change only removes Disallow rules: the same crawlers, the same Allow rules for each, and each
    crawler's Disallow rules a sub-multiset of what it had (a removal that regroups crawlers is not pure)."""
    if base is None:
        return False
    base_literal = _robots_literal(base)
    if base_literal is None:
        return False
    old, new = _agent_rules(base_literal), _agent_rules(new_literal)
    if set(old) != set(new):
        return False
    for agent in old:
        if [r for r in new[agent] if r[0]] != [r for r in old[agent] if r[0]]:
            return False
        if Counter(r for r in new[agent] if not r[0]) - Counter(r for r in old[agent] if not r[0]):
            return False
    return Counter(r for v in new.values() for r in v) != Counter(r for v in old.values() for r in v)


def _matches_root(pattern: str) -> bool:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    rx = "".join(".*" if c == "*" else re.escape(c) for c in body) + ("$" if anchored else "")
    return re.match(rx, "/") is not None


def _related(agent: str, wanted: tuple) -> bool:
    a = agent.casefold()
    return any(w.casefold() in a or a in w.casefold() for w in wanted)


def _robots_reasons(text: str, wanted: tuple, base: Optional[str]) -> list:
    literal, reason = _robots_read(text)
    if reason is not None:
        return [reason]
    if _pure_removal(base, literal):
        return []
    out = set()
    for g in robots_mod.parse(literal).groups:
        star = "*" in g.agents
        related = any(_related(a, wanted) for a in g.agents if a != "*")
        if not (star or related):
            continue                    # a group only for crawlers the client does not want
        for allow, pattern in g.rules:
            if allow or pattern == "" or _NON_CONTENT.fullmatch(pattern):
                continue
            if star:
                out.add("robots_blocks_site" if _matches_root(pattern) else "robots_blocks_content")
            if related:
                out.add("robots_blocks_wanted_crawler")
    return sorted(out)


def _redirect_reasons(fix: dict, graph: dict, store: "FixtureStore") -> list:
    return _redirect_check(fix["resource_id"], fix["new_value"], graph, store.redirects(), store.domain)


def _redirect_check(src: str, target: str, graph: dict, stored: dict, domain: str) -> list:
    if not _path_ok(src):
        return ["redirect_invalid"]
    kind, path = canonical_target(target, domain)
    if kind == "off":
        return ["redirect_off_domain"]
    if kind == "ambiguous":
        return ["redirect_target_ambiguous"]
    if kind == "invalid":
        return ["redirect_invalid"]
    out = []
    me = _path_key(src)
    if any(other != src and stored_source_key(other) == me for other in stored):
        out.append("redirect_duplicate")
    nxt = _path_key(path)
    if nxt == me:
        return sorted(out + ["redirect_loop"])
    chained, seen, cur = False, {me}, nxt
    while cur in graph and cur not in seen:
        chained = True
        seen.add(cur)
        cur = graph[cur]
        if cur is None:
            break
        if cur == me:
            return sorted(out + ["redirect_loop"])
    if any(frm != me and tgt == me for frm, tgt in graph.items()):
        chained = True
    return sorted(out + (["redirect_chain"] if chained else []))


def _value_reasons(fix: dict, graph: dict, store: "FixtureStore") -> list:
    v, ft = fix["new_value"], fix["fix_type"]
    multi = ft in ("json_ld", "robots")
    if _unsafe(v, multi):
        return ["value_unsafe_chars"]
    if len(v) > (MAX_FILE if multi else MAX_SINGLE_LINE):
        return ["value_too_long"]
    if ft == "redirect":
        return _redirect_reasons(fix, graph, store)
    if ft == "json_ld":
        return [] if _jsonld_valid(v) else ["jsonld_invalid"]
    if ft == "robots":
        return _robots_reasons(v, store.wanted_crawlers, fix["approval"]["base"] if fix["approval"] else None)
    return []


def _named(approver: str) -> bool:
    """A name a person can read: its NFKC form is printable ASCII with at least one letter or digit."""
    folded = unicodedata.normalize("NFKC", approver)
    return all(" " <= c <= "~" for c in folded) and any(c.isalnum() for c in folded)


def _target(fix: dict) -> tuple:
    return (fix["resource_type"], fix["resource_id"], fix["field"])


def _graph_key(target: str, domain: str) -> Optional[str]:
    """Where a redirect leads, as a path key, for the graph: own and ambiguous targets are followed (an ambiguous one
    may be this store), other sites and unreadable targets are not."""
    kind, path = canonical_target(target, domain)
    return _path_key(path) if path is not None and kind in ("path", "ambiguous") else None


def _spent(store: "FixtureStore", evidence: list) -> list:
    """(approval_id, fix_id, diff_sha256) of every write already made or bundled: the caller's apply evidence plus
    every bundle this store has saved (the store's own history counts whatever the caller passes)."""
    out = [(e["approval_id"], e["fix_id"], e["diff_sha256"]) for e in evidence
           if e["kind"] == "apply" and e["store_id"] == store.store_id]
    for b in store.saved_bundles:
        if b.get("store_id") == store.store_id:
            out += [(e.get("approval_id"), e.get("fix_id"), e.get("diff_sha256")) for e in b.get("entries", [])]
    return out


@_guarded
def _decide(store: "FixtureStore", fixes: list, now: datetime, evidence: list) -> list:
    """(status, reasons) per fix: would_apply / refused / already_applied. Pure: reads the store, writes nothing."""
    spent = _spent(store, evidence)
    spent_ids = {s[0] for s in spent}
    batch_ids = [f["approval"]["approval_id"] for f in fixes if f["approval"] is not None]
    keys = [(f["resource_type"], _path_key(f["resource_id"]) if f["resource_type"] == "redirect" else f["resource_id"],
             f["field"]) for f in fixes]
    graph = _stored_graph(store.redirects(), store.domain)
    blocked = bool(unreadable_redirects(store))
    for f in fixes:
        if f["fix_type"] == "redirect" and f["resource_type"] == "redirect" and f["field"] == "target":
            graph[_path_key(f["resource_id"])] = _graph_key(f["new_value"], store.domain)
    out = []
    for i, f in enumerate(fixes):
        a, target = f["approval"], _target(f)
        kind = _target_kind(f, store.domain)
        current = store.read(*target)
        if a is not None and kind == "ok" and current == f["new_value"] == a["new"]:
            d = diff_sha256(store.store_id, f["fix_type"], target, a["base"], a["new"])
            if (a["approval_id"], f["fix_id"], d) in spent:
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
            if a["approval_id"] in spent_ids or batch_ids.count(a["approval_id"]) > 1:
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
        if blocked and (f["fix_type"] == "redirect" or f["resource_type"] == "redirect"):
            reasons.add("store_redirects_unreadable")
        if not reasons:
            # prove the rollback first: restoring this field's current value must pass rollback's own checks (the
            # state a rollback produces is the store as it is now)
            entry = {"fix_type": f["fix_type"], "resource_type": target[0], "resource_id": target[1],
                     "field": target[2], "original": current}
            if _restore_problems(store.resources_view(), store.domain, store.wanted_crawlers, [entry]):
                reasons.add("rollback_not_possible")
        out.append(("refused", tuple(sorted(reasons))) if reasons else ("would_apply", ()))
    return out


def _restore_problems(resources: dict, domain: str, wanted: tuple, entries: list) -> set:
    """The must-never checks apply runs, run on the state a rollback would produce (``resources``) for each restored
    entry: forbidden resource and scope on its target and restored value; apply's value rules on the restored value
    (unsafe characters, length, and for JSON-LD the full JSON-LD rules); for a restored redirect target, the redirect
    rules on the graph of that state (chain, loop, off-domain, ambiguous, invalid, duplicate) and no unreadable
    stored redirect; for a restored robots file, the robots rules. Empty when the restore is safe. A restore that
    removes the field (nothing was there before) is checked for target and scope only."""
    out = set()
    redirects = {src: f["target"] for src, f in resources.get("redirect", {}).items() if "target" in f}
    for e in entries:
        value = e["original"]
        kind = _target_kind({"fix_type": e["fix_type"], "resource_type": e["resource_type"],
                             "resource_id": e["resource_id"], "field": e["field"],
                             "new_value": value if value is not None else "/"}, domain)
        if kind == "forbidden":
            out.add("forbidden_resource")
            continue
        if kind == "out_of_scope":
            out.add("out_of_scope")
            continue
        if value is None:
            continue
        # apply's value rules, on the exact value a rollback would write back
        multi = e["fix_type"] in ("json_ld", "robots")
        if _unsafe(value, multi):
            out.add("value_unsafe_chars")
            continue
        if len(value) > (MAX_FILE if multi else MAX_SINGLE_LINE):
            out.add("value_too_long")
            continue
        if e["fix_type"] == "json_ld" and not _jsonld_valid(value):
            out.add("jsonld_invalid")
        if e["fix_type"] == "redirect":
            graph = _stored_graph({s: v for s, v in redirects.items() if s != e["resource_id"]}, domain)
            graph[_path_key(e["resource_id"])] = _graph_key(value, domain)
            others = {s: v for s, v in redirects.items() if s != e["resource_id"]}
            out.update(_redirect_check(e["resource_id"], value, graph, others, domain))
            if _stored_redirects_unreadable(others, domain):
                out.add("store_redirects_unreadable")
        elif e["fix_type"] == "robots":
            out.update(_robots_reasons(value, wanted, None))
    return out


# ------------------------------------------------------------------------------------------------ bundle
_ENTRY_KEYS = frozenset({"store_id", "fix_id", "approval_id", "fix_type", "resource_type", "resource_id", "field",
                         "original", "resource_existed", "type_existed", "original_sha256", "applied_sha256",
                         "diff_sha256"})


def _bundle_entry(store: "FixtureStore", fix: dict) -> dict:
    a, target = fix["approval"], _target(fix)
    original = store.read(*target)
    return {"store_id": store.store_id, "fix_id": fix["fix_id"], "approval_id": a["approval_id"],
            "fix_type": fix["fix_type"], "resource_type": target[0], "resource_id": target[1], "field": target[2],
            "original": original, "resource_existed": store.exists(target[0], target[1]),
            "type_existed": store.type_exists(target[0]),
            "original_sha256": sha256_text(original), "applied_sha256": sha256_text(fix["new_value"]),
            "diff_sha256": diff_sha256(store.store_id, fix["fix_type"], target, a["base"], a["new"])}


def _make_bundle(store: "FixtureStore", fixes: list) -> dict:
    body = {"store_id": store.store_id, "entries": [_bundle_entry(store, f) for f in fixes]}
    return json.loads(_canonical({**body, "bundle_id": _bundle_id(body)}))


def _restore_into(resources: dict, entry: dict) -> None:
    """Undo one entry on a plain resources dict (the same steps a FixtureStore restore takes)."""
    rt, rid, field = entry["resource_type"], entry["resource_id"], entry["field"]
    if entry["original"] is not None:
        resources.setdefault(rt, {}).setdefault(rid, {})[field] = entry["original"]
        return
    _remove(resources, rt, rid, field, not entry["resource_existed"], not entry["type_existed"])


def _bundle_restores_exactly(store: "FixtureStore", bundle: dict, fixes: list) -> bool:
    before = store._resources_copy()
    trial = copy.deepcopy(before)
    for fix in fixes:
        rt, rid, field = _target(fix)
        trial.setdefault(rt, {}).setdefault(rid, {})[field] = fix["new_value"]
    for entry in reversed(bundle["entries"]):
        _restore_into(trial, entry)
    return trial == before


@_guarded
def _read_bundle(bundle: object) -> list:
    b = _plain_dict(bundle, "a bundle")
    if set(b) != {"bundle_id", "store_id", "entries"}:
        raise ValueError("a bundle must have exactly bundle_id, store_id and entries")
    out, seen = [], set()
    for e in _plain_list(b["entries"], "bundle entries", MAX_FIXES):
        e = _plain_dict(e, "a bundle entry")
        if set(e) != _ENTRY_KEYS:
            raise ValueError("a bundle entry must have exactly " + ", ".join(sorted(_ENTRY_KEYS)))
        original = None if e["original"] is None else _text(e["original"], "bundle original")
        if type(e["resource_existed"]) is not bool or type(e["type_existed"]) is not bool:
            raise ValueError("resource_existed and type_existed must be true or false")
        if original is None and e["original_sha256"] is not None or \
                original is not None and e["original_sha256"] != sha256_text(original):
            raise ValueError("a bundle entry's original does not match its hash")
        if type(e["fix_type"]) is not str or e["fix_type"] not in FIX_TYPES:
            raise ValueError("a bundle entry's fix_type is unknown")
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
    return out


def _evidence(kind: str, now: str, entry: dict, before: Optional[str], after: Optional[str], seq: int,
              approver: Optional[str], reason: Optional[str] = None) -> dict:
    e = {"seq": seq, "kind": kind, "at": now, "store_id": entry["store_id"], "fix_id": entry["fix_id"],
         "approval_id": entry["approval_id"], "approver": approver, "resource_type": entry["resource_type"],
         "resource_id": entry["resource_id"], "field": entry["field"], "before_sha256": sha256_text(before),
         "after_sha256": sha256_text(after), "diff_sha256": entry["diff_sha256"]}
    if reason is not None:
        e["reason"] = reason
    return e


def _restore(store: "FixtureStore", written: list, now: str, evidence: list) -> bool:
    """Undo ``written`` bundle entries newest first. True when every one restored exactly; each failure gets a
    ``restore_failed`` evidence entry with the resource and the reason."""
    ok = True
    for entry in reversed(written):
        rt, rid, field = entry["resource_type"], entry["resource_id"], entry["field"]
        before = store.read(rt, rid, field)
        try:
            store.write(rt, rid, field, entry["original"], restoring=True, drop_resource=not entry["resource_existed"],
                        drop_type=not entry["type_existed"])
        except Exception as exc:
            ok = False
            evidence.append(_evidence("restore_failed", now, entry, before, store.read(rt, rid, field),
                                      len(evidence) + 1, None, f"write failed: {type(exc).__name__}"))
            continue
        after = store.read(rt, rid, field)
        if after != entry["original"] or (not entry["resource_existed"] and entry["original"] is None
                                          and store.exists(rt, rid)):
            ok = False
            evidence.append(_evidence("restore_failed", now, entry, before, after, len(evidence) + 1, None,
                                      "read-back does not match the original"))
            continue
        evidence.append(_evidence("restore", now, entry, before, after, len(evidence) + 1, None))
    return ok


# ------------------------------------------------------------------------------------------------ public
def _outcome_without_writes(decisions: list) -> str:
    if all(st == "already_applied" for st, _ in decisions):
        return "no_op"
    return "refused"


def plan(store: "FixtureStore", fixes: list, now: str, evidence=()) -> Plan:
    """The dry run: every fix's decision and the rollback bundle ``apply`` would save. Writes nothing."""
    store = _require_fixture(store)
    parsed, when, prior = _read_fixes(fixes), _time(now, "now"), _read_evidence(evidence)
    decisions = _decide(store, parsed, when, prior)
    go = [f for f, (st, _) in zip(parsed, decisions) if st == "would_apply"]
    bundle = _make_bundle(store, go) if go else None
    outcome = "would_apply" if go else _outcome_without_writes(decisions)
    return Plan(outcome, tuple(FixDecision(f["fix_id"], st, rs) for f, (st, rs) in zip(parsed, decisions)), bundle,
                unreadable_redirects(store))


def apply(store: "FixtureStore", fixes: list, now: str, evidence=()) -> ApplyResult:
    """Decide, save the rollback bundle, then write; any failed write rolls the whole batch back (``not_applied``)."""
    store = _require_fixture(store)
    parsed, when, prior = _read_fixes(fixes), _time(now, "now"), _read_evidence(evidence)
    decisions = _decide(store, parsed, when, prior)
    go = [i for i, (st, _) in enumerate(decisions) if st == "would_apply"]
    unreadable = unreadable_redirects(store)

    def result(outcome: str, go_status: str, go_reasons: tuple, bundle: Optional[dict], ev: list) -> ApplyResult:
        rows = []
        for i, (f, (st, rs)) in enumerate(zip(parsed, decisions)):
            rows.append(FixDecision(f["fix_id"], go_status, go_reasons) if i in go else FixDecision(f["fix_id"], st, rs))
        return ApplyResult(outcome, tuple(rows), bundle, tuple(ev), unreadable)

    if not go:
        return result(_outcome_without_writes(decisions), "", (), None, [])
    fixes_go = [parsed[i] for i in go]
    bundle = _make_bundle(store, fixes_go)
    if not _bundle_restores_exactly(store, bundle, fixes_go):
        return result("not_applied", "not_applied", ("rollback_not_saved",), None, [])
    try:
        store.save_bundle(bundle)
    except Exception:
        return result("not_applied", "not_applied", ("rollback_not_saved",), None, [])
    if store.saved_bundle(bundle["bundle_id"]) != bundle:
        return result("not_applied", "not_applied", ("rollback_not_saved",), None, [])
    ev: list = []
    written: list = []
    for fix, entry in zip(fixes_go, bundle["entries"]):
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
    store.mark_bundle(bundle["bundle_id"], "applied")
    return result("applied", "applied", (), bundle, ev)


@_guarded
def _same_bundle(passed: object, saved: dict) -> bool:
    return _canonical(passed) == _canonical(saved)


def rollback(store: "FixtureStore", bundle, now: str) -> RollbackResult:
    """Restore a bundle this store saved, newest entry first (see the module docstring): a saved, unchanged bundle
    only (``bundle_unknown``), the store's newest applied one only (``rollback_not_latest``), every field still
    holding its applied value (``rollback_stale``), and a post-rollback state that passes apply's must-never checks
    (``rollback_would_violate``). Any failure refuses the whole rollback and writes nothing."""
    store = _require_fixture(store)
    _time(now, "now")
    _plain_dict(bundle, "a bundle")
    saved = store.saved_bundle(bundle.get("bundle_id"))
    if saved is None or not _same_bundle(bundle, saved):
        return RollbackResult("refused", ("bundle_unknown",), ())
    entries = _read_bundle(saved)
    reasons = set()
    if store.latest_applied_bundle() != saved["bundle_id"]:      # store-wide last in, first out
        reasons.add("rollback_not_latest")
    if saved["store_id"] != store.store_id:
        reasons.add("rollback_wrong_store")
    for e in entries:
        restored = e["original"] if e["original"] is not None else "/"
        kind = _target_kind({"fix_type": e["fix_type"], "resource_type": e["resource_type"],
                             "resource_id": e["resource_id"], "field": e["field"], "new_value": restored},
                            store.domain)
        if kind == "forbidden":
            reasons.add("forbidden_resource")
        elif kind == "out_of_scope":
            reasons.add("out_of_scope")
        if e["store_id"] != store.store_id:
            reasons.add("rollback_wrong_store")
        elif sha256_text(store.read(e["resource_type"], e["resource_id"], e["field"])) != e["applied_sha256"]:
            reasons.add("rollback_stale")
    if not reasons:
        trial = store._resources_copy()
        for e in reversed(entries):
            _restore_into(trial, e)
        problems = _restore_problems(trial, store.domain, store.wanted_crawlers, entries)
        if problems:
            reasons |= problems | {"rollback_would_violate"}
    if reasons:
        return RollbackResult("refused", tuple(sorted(reasons)), ())
    ev: list = []
    ok = _restore(store, entries, now, ev)
    if ok:
        store.mark_bundle(saved["bundle_id"], "rolled_back")
    return RollbackResult("restored" if ok else "rollback_failed", () if ok else ("rollback_failed",), tuple(ev))
