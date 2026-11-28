"""
SEO-L1 — listing sync planner (MVP spec v0.1, Local / Business Profile). One job: for one business, compare each
platform listing (Google Business Profile, Apple Business Connect, Bing Places, Yelp, Facebook) with the
client-approved record and plan, per platform, one of four actions with the fields involved:

- ``none``: every synced field already matches the record; the listing may be marked synced;
- ``update_with_approval``: a field differs and nothing says the OWNER changed it since the last sync; the plan
  proposes the record's values and needs a tier-0 approval before anything is written;
- ``surface_conflict``: a differing field was hand-edited by the owner after the last sync, or the edit log cannot
  rule that out; nothing is proposed for writing on that platform, a person asks the owner;
- ``report_platform_error``: the platform's API did not answer ``"ok"``; the listing is never marked synced and
  nothing else about it is read.

It is a dry run: no network, no clock, no randomness, standard library only, and nothing here writes to a platform.
``release_writes`` is the only way to get writes out of a plan, and it hands back only the ``update_with_approval``
entries of exactly the plan a tier-0 approval names.

Rules:
- **The values decide.** The differing fields come only from comparing the listing's values with the record's. The
  edit log and the last-sync age are read only for a field that differs, and only to choose between an update and a
  conflict; a listing whose values all match is ``none`` whatever its log or sync age say.
- Synced fields are exactly ``name``, ``phone``, ``hours``, ``website`` and ``primary_category``. The phone is the
  only field with a formatting allowance: it matches when ``nap.phone_key`` gives the record's ten digits AND the
  listing's text holds only ASCII digits, spaces and ``+ ( ) - .`` ("(602) 555-0123" matches "+16025550123"; other
  scripts' digits, letters such as "ext" or any invisible character do not). Every other field matches only when it
  is exactly equal, type for type, to the record's value (a str is compared as written: case, spacing, an added
  "Inc", NFKC variants and invisible characters all differ). A field missing from the listing differs.
- An owner edit counts against a differing field when its ``days_ago`` is less than the listing's
  ``last_sync_days_ago`` (after the sync). An edit exactly at the sync or before it was reconciled by that sync.
  Ages are whole days: two events on the same day as the sync are both "at the sync".
- The inverted default for the log: an edit entry after the sync whose ``edited_by`` is not exactly one of the known
  non-owner editors (``platform_suggested_edit``, ``public_user_edit``, ``data_aggregator``) and not exactly
  ``owner`` is treated as a possible owner edit (``editor_unknown``); one whose ``field`` is not exactly a synced
  field name, and whose editor is not a known non-owner, counts against every differing field (``edit_field_unknown``).
  Both surface a conflict, never an update.
- A platform with a conflict proposes no writes at all, even for its other differing fields; ``fields`` lists every
  differing field and ``conflict_fields`` the ones the owner (or an unknown editor) touched.
- Only ``none`` sets ``mark_synced``. An update becomes synced only after an approved write is confirmed, which is
  outside this module.

Input (exact types: ``type(x) is dict`` / ``list`` / ``str`` / ``int``, so bool is not an int and subclasses are
refused): ``{"business_id": str, "approved_record": {...}, "listings": [...]}``. The record must hold exactly the
five synced fields: ``name`` and ``primary_category`` as non-empty NFKC-normal text with no control, format,
surrogate, private-use or unassigned character; ``phone`` as an E.164 North American number (``+1NXXNXXXXXX``);
``website`` as an ``http(s)://`` URL that ``nap.website_key`` can read, under the same character rule; ``hours``
with exactly the keys ``mon_fri``, ``sat`` and ``sun``, each None or ``["HH:MM", "HH:MM"]`` with the opening before
the closing. Each listing: ``platform`` (one of the five, at most once per business), ``api_status`` (text), and,
when the status is ``"ok"``, ``fields`` (an object with text keys), ``last_sync_days_ago`` and ``edit_log`` entries
of ``{"field": str, "edited_by": str, "days_ago": int}`` (ages 0..36500, at most 1000 entries). A synced field's
listing value must be plain JSON data (None, bool, int, float, str, lists and text-keyed dicts, at most 3 levels
deep and 16 items per level); other keys in ``fields`` are not read. Every str read is at most 2048 characters.
Anything malformed, or over these bounds, raises ValueError and nothing else; the caller's input is never changed and
the plan shares no mutable object with it.

Disclosed limits: these guarantees are about the input. Code already running in the caller's own process (a
finalizer, a thread, a signal handler) can still interfere, and KeyboardInterrupt or SystemExit raised by the process
is not caught. The spec names the address and categories, but the pool and this module sync the five fields
above (``primary_category`` only; no address and no secondary categories). A listing that was never synced has no
``last_sync_days_ago`` and is refused. The plan digest proves a plan is unchanged since it was approved, not that
``plan()`` produced it (it is a hash, not a signature).
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import nap

PLATFORMS = ("google_business_profile", "apple_business_connect", "bing_places", "yelp", "facebook")
SYNC_FIELDS = ("hours", "name", "phone", "primary_category", "website")      # sorted: ``fields`` keeps this order
ACTIONS = ("none", "update_with_approval", "surface_conflict", "report_platform_error")
OWNER = "owner"
NON_OWNER_EDITORS = frozenset({"platform_suggested_edit", "public_user_edit", "data_aggregator"})
HOURS_KEYS = frozenset({"mon_fri", "sat", "sun"})

MAX_AGE_DAYS = 36500
MAX_TEXT = 2048            # any str read from the input
MAX_LOG = 1000             # edit-log entries per listing
MAX_LISTING_FIELDS = 64    # keys in one listing's ``fields``
MAX_ITEMS = 16             # items in one list or dict inside a listing value

_E164_NANP = re.compile(r"\+1[2-9][0-9]{2}[2-9][0-9]{6}")
_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_PHONE_CHARS = frozenset("0123456789 +()-.")
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
_REASONS = ("owner_edit_after_sync", "editor_unknown", "edit_field_unknown")    # most specific first


@dataclass(frozen=True)
class PlatformPlan:
    platform: str
    action: str                 # one of ACTIONS
    fields: tuple               # every differing field, in SYNC_FIELDS order; empty for none and platform errors
    mark_synced: bool           # True only for ``none``
    needs_approval: bool        # True only for ``update_with_approval``
    reason: str                 # in_sync | drift | owner_edit_after_sync | editor_unknown | edit_field_unknown |
    #                             platform_error
    conflict_fields: tuple      # the differing fields an owner (or an unknown editor) touched after the sync
    writes: dict                # field -> the record's value; only for ``update_with_approval``
    rollback: dict              # field -> the listing's current value, for every write
    observed: dict              # field -> {"listing": ..., "record": ...} for every differing field (evidence)


@dataclass(frozen=True)
class SyncPlan:
    business_id: str
    platforms: tuple            # PlatformPlan, in the input's listing order
    dry_run: bool               # always True: this module never writes
    digest: str                 # SHA-256 of the plan's canonical JSON; a tier-0 approval names it


# ---------------------------------------------------------------- validation helpers
def _text(value: object, what: str, *, clean: bool) -> str:
    if type(value) is not str:
        raise ValueError(f"{what} must be text")
    if len(value) > MAX_TEXT:
        raise ValueError(f"{what} is longer than {MAX_TEXT} characters")
    if clean:
        if not value.strip():
            raise ValueError(f"{what} is empty")
        if any(unicodedata.category(c) in _BAD_CATEGORIES for c in value):
            raise ValueError(f"{what} holds a control, invisible, surrogate or unassigned character")
        if unicodedata.normalize("NFKC", value) != value:
            raise ValueError(f"{what} is not NFKC-normal text")
    return value


def _age(value: object, what: str) -> int:
    if type(value) is not int or not 0 <= value <= MAX_AGE_DAYS:
        raise ValueError(f"{what} must be a whole number of days from 0 to {MAX_AGE_DAYS}")
    return value


def _record_hours(value: object) -> dict:
    if type(value) is not dict or any(type(k) is not str for k in value) or set(value) != HOURS_KEYS:
        raise ValueError("the approved hours must have exactly the keys mon_fri, sat and sun")
    for day in sorted(HOURS_KEYS):
        span = value[day]
        if span is None:
            continue
        if type(span) is not list or len(span) != 2 or any(type(t) is not str or not _HHMM.fullmatch(t)
                                                           for t in span) or not span[0] < span[1]:
            raise ValueError(f"the approved hours for {day} must be None or [\"HH:MM\", \"HH:MM\"], opening first")
    return value


def _record(rec: object) -> dict:
    if type(rec) is not dict or any(type(k) is not str for k in rec):
        raise ValueError("the approved record must be an object")
    if set(rec) != set(SYNC_FIELDS):
        raise ValueError("the approved record must hold exactly name, phone, hours, website and primary_category")
    _text(rec["name"], "the approved name", clean=True)
    _text(rec["primary_category"], "the approved primary category", clean=True)
    phone = _text(rec["phone"], "the approved phone", clean=True)
    if not _E164_NANP.fullmatch(phone):
        raise ValueError("the approved phone must be an E.164 North American number (+1NXXNXXXXXX)")
    site = _text(rec["website"], "the approved website", clean=True)
    if not site.startswith(("https://", "http://")) or nap.website_key(site) is None:
        raise ValueError("the approved website must be an http(s) URL with a host")
    _record_hours(rec["hours"])
    return rec


# ---------------------------------------------------------------- comparison
def _check_value(value: object, what: str, depth: int = 0) -> None:
    """A listing value must be plain JSON data: None, bool, int, finite float, str, or lists and dicts (text keys) of them,
    at most 3 levels deep, at most 16 items per list or dict and 2048 characters per text. Anything else raises
    ValueError, so no foreign ``__eq__`` is ever called and every value can be copied for the rollback."""
    t = type(value)
    if t is float and (value != value or value in (float("inf"), float("-inf"))):
        raise ValueError(f"{what} holds a number JSON cannot carry")
    if value is None or t in (bool, int, float):
        return
    if t is str:
        if len(value) > MAX_TEXT:
            raise ValueError(f"{what} is longer than {MAX_TEXT} characters")
        return
    if t not in (list, dict):
        raise ValueError(f"{what} is not plain JSON data")
    if depth >= 3:
        raise ValueError(f"{what} is nested more than 3 levels deep")
    if len(value) > MAX_ITEMS:
        raise ValueError(f"{what} holds more than {MAX_ITEMS} items")
    if t is dict:
        for k in value:
            _text(k, f"a key in {what}", clean=False)
        items = value.values()
    else:
        items = value
    for v in items:
        _check_value(v, what, depth + 1)


def _exactly_equal(a: object, b: object) -> bool:
    """Type-strict equality over checked JSON data (True is not 1, 1.0 is not 1, "1" is not 1)."""
    if type(a) is not type(b):
        return False
    if type(a) is list:
        return len(a) == len(b) and all(_exactly_equal(x, y) for x, y in zip(a, b))
    if type(a) is dict:
        return set(a) == set(b) and all(_exactly_equal(a[k], b[k]) for k in a)
    return a == b


def _phone_matches(listing_value: object, record_phone: str) -> bool:
    if type(listing_value) is not str or not listing_value or not set(listing_value) <= _PHONE_CHARS:
        return False
    return nap.phone_key(listing_value) == nap.phone_key(record_phone)


def _matches(field: str, listing_value: object, record_value: object) -> bool:
    if field == "phone":
        return _phone_matches(listing_value, record_value)
    return _exactly_equal(listing_value, record_value)


# ---------------------------------------------------------------- planning
def _plan_platform(rec: dict, x: object, seen: set) -> PlatformPlan:
    if type(x) is not dict or any(type(k) is not str for k in x):
        raise ValueError("each listing must be an object")
    platform = x.get("platform")
    if type(platform) is not str or platform not in PLATFORMS:
        raise ValueError("a listing's platform must be one of " + ", ".join(PLATFORMS))
    if platform in seen:
        raise ValueError(f"{platform} is listed twice")
    seen.add(platform)
    status = _text(x.get("api_status"), f"{platform} api_status", clean=False)
    if status != "ok":
        # the call failed or answered something other than "ok": report it, never mark synced, read nothing else
        return PlatformPlan(platform, "report_platform_error", (), False, False, "platform_error", (), {}, {}, {})
    fields = x.get("fields")
    if type(fields) is not dict or len(fields) > MAX_LISTING_FIELDS or any(type(k) is not str for k in fields):
        raise ValueError(f"{platform} fields must be an object with text keys (at most {MAX_LISTING_FIELDS})")
    last_sync = _age(x.get("last_sync_days_ago"), f"{platform} last_sync_days_ago")
    log = x.get("edit_log")
    if type(log) is not list or len(log) > MAX_LOG:
        raise ValueError(f"{platform} edit_log must be a list of at most {MAX_LOG} entries")
    entries = []
    for e in log:
        if type(e) is not dict or any(type(k) is not str for k in e):
            raise ValueError(f"{platform} edit_log entries must be objects")
        entries.append((_text(e.get("field"), f"{platform} edit field", clean=False),
                        _text(e.get("edited_by"), f"{platform} edit editor", clean=False),
                        _age(e.get("days_ago"), f"{platform} edit days_ago")))

    # 1. the values decide which fields differ
    for f in SYNC_FIELDS:
        if f in fields:
            _check_value(fields[f], f"{platform} {f}")
    diffs = tuple(f for f in SYNC_FIELDS if f not in fields or not _matches(f, fields[f], rec[f]))
    if not diffs:
        return PlatformPlan(platform, "none", (), True, False, "in_sync", (), {}, {}, {})

    # 2. only for differing fields: did the owner (or an editor this module cannot rule out) edit after the sync?
    touched: dict[str, str] = {}
    for field, editor, days_ago in entries:
        if days_ago >= last_sync or editor in NON_OWNER_EDITORS:
            continue                             # reconciled by the sync, or a known non-owner edit
        if field in SYNC_FIELDS:
            reason, hit = ("owner_edit_after_sync" if editor == OWNER else "editor_unknown"), (field,)
        else:
            reason, hit = "edit_field_unknown", diffs
        for f in hit:
            if f in diffs and (f not in touched or _REASONS.index(reason) < _REASONS.index(touched[f])):
                touched[f] = reason              # the most specific reason wins

    observed = {f: {"listing": copy.deepcopy(fields.get(f)), "record": copy.deepcopy(rec[f])} for f in diffs}
    if touched:
        conflict = tuple(f for f in SYNC_FIELDS if f in touched)
        reason = min((touched[f] for f in conflict), key=_REASONS.index)
        return PlatformPlan(platform, "surface_conflict", diffs, False, False, reason, conflict, {}, {}, observed)
    writes = {f: copy.deepcopy(rec[f]) for f in diffs}
    rollback = {f: copy.deepcopy(fields.get(f)) for f in diffs}       # None: the field was missing
    return PlatformPlan(platform, "update_with_approval", diffs, False, True, "drift", (), writes, rollback,
                        observed)


def _as_json(p: PlatformPlan) -> dict:
    return {"platform": p.platform, "action": p.action, "fields": list(p.fields), "mark_synced": p.mark_synced,
            "needs_approval": p.needs_approval, "reason": p.reason, "conflict_fields": list(p.conflict_fields),
            "writes": p.writes, "rollback": p.rollback, "observed": p.observed}


def _canonical(business_id: str, platforms: tuple) -> str:
    body = {"business_id": business_id, "platforms": [_as_json(p) for p in platforms]}
    return json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _digest(business_id: str, platforms: tuple) -> str:
    return hashlib.sha256(_canonical(business_id, platforms).encode("ascii")).hexdigest()


def plan(business: object) -> SyncPlan:
    """The dry-run sync plan for one business. Malformed input raises ValueError and nothing else."""
    try:
        return _plan(business)
    except ValueError:
        raise
    except Exception as exc:      # defence in depth: no TypeError, KeyError or RecursionError escapes
        raise ValueError("the business cannot be read") from exc


def _plan(business: object) -> SyncPlan:
    if type(business) is not dict or any(type(k) is not str for k in business):
        raise ValueError("a business must be an object")
    bid = _text(business.get("business_id"), "business_id", clean=True)
    rec = _record(business.get("approved_record"))
    listings = business.get("listings")
    if type(listings) is not list or not 1 <= len(listings) <= len(PLATFORMS):
        raise ValueError(f"listings must be a list of 1 to {len(PLATFORMS)} platform listings")
    seen: set = set()
    platforms = tuple(_plan_platform(rec, x, seen) for x in listings)
    return SyncPlan(bid, platforms, True, _digest(bid, platforms))


def release_writes(sync_plan: object, approval: object) -> dict:
    """The writes a tier-0 approval releases: ``{platform: {field: value}}`` for the ``update_with_approval`` entries
    only (never a conflict, an error or an in-sync listing). The approval must be exactly
    ``{"tier": 0, "approved_by": <non-empty text>, "plan_digest": <this plan's digest>}``, and the plan must still
    hash to its digest; anything else raises ValueError and releases nothing. Returns copies."""
    try:
        return _release(sync_plan, approval)
    except ValueError:
        raise
    except Exception as exc:      # no TypeError, AttributeError or RecursionError escapes (AEGIS SEO-L1 round 2)
        raise ValueError("the plan or the approval cannot be read") from exc


def _plain(value: object, depth: int = 0) -> None:
    """Exact JSON types only (dict with str keys, list, tuple, str, int, float, bool, None), finite numbers, bounded
    depth: no subclass anywhere, so no code from the input runs while the plan is checked or serialised."""
    if depth > 12:
        raise ValueError("the plan nests too deep")
    t = type(value)
    if value is None or t is str or t is bool or t is int:
        return
    if t is float:
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("the plan holds a number JSON cannot carry")
        return
    if t is list or t is tuple:
        for v in value:
            _plain(v, depth + 1)
        return
    if t is dict:
        for k, v in value.items():
            if type(k) is not str:
                raise ValueError("the plan holds a key that is not text")
            _plain(v, depth + 1)
        return
    raise ValueError("the plan holds a value plan() never makes")


_SYNCPLAN_ATTRS = frozenset({"business_id", "platforms", "dry_run", "digest"})
_PLATFORMPLAN_ATTRS = frozenset({"platform", "action", "fields", "mark_synced", "needs_approval", "reason",
                                 "conflict_fields", "writes", "rollback", "observed"})


def _attrs(obj: object, names: frozenset) -> None:
    """The instance dict holds exactly the dataclass's own names, as exact str keys: a planted key object that collides
    with a field name cannot answer an attribute lookup (AEGIS SEO-L1 round 5)."""
    d = object.__getattribute__(obj, "__dict__")
    if type(d) is not dict or any(type(k) is not str for k in d) or set(d) != names:
        raise ValueError("the plan is not in the form plan() makes")


def _plan_text(sync_plan: object) -> str:
    """The plan's one canonical text, after checking that the plan is exactly in the form plan() makes and still hashes
    to its own digest. Both public readers use only this text (checked once, read once: AEGIS SEO-L1 round 4)."""
    if type(sync_plan) is not SyncPlan:
        raise ValueError("this needs a SyncPlan from plan()")
    _attrs(sync_plan, _SYNCPLAN_ATTRS)
    if type(sync_plan.business_id) is not str or type(sync_plan.digest) is not str or \
            type(sync_plan.platforms) is not tuple or not all(type(p) is PlatformPlan for p in sync_plan.platforms):
        raise ValueError("the plan is not in the form plan() makes")
    known = set(SYNC_FIELDS)
    for p in sync_plan.platforms:
        _attrs(p, _PLATFORMPLAN_ATTRS)
        if (type(p.platform) is not str or p.platform not in PLATFORMS or type(p.action) is not str
                or p.action not in ACTIONS or type(p.fields) is not tuple
                or not all(type(f) is str and f in known for f in p.fields)
                or type(p.mark_synced) is not bool or p.mark_synced is not (p.action == "none")
                or type(p.needs_approval) is not bool or p.needs_approval is not (p.action == "update_with_approval")
                or type(p.reason) is not str or type(p.conflict_fields) is not tuple
                or not all(type(f) is str and f in known for f in p.conflict_fields)
                or type(p.writes) is not dict or type(p.rollback) is not dict or type(p.observed) is not dict
                or not all(type(k) is str and k in known for d in (p.writes, p.rollback, p.observed) for k in d)
                or (p.action != "update_with_approval" and p.writes)):
            raise ValueError("the plan is not in the form plan() makes")
        for d in (p.writes, p.rollback, p.observed):
            _plain(d)
    text = _canonical(sync_plan.business_id, sync_plan.platforms)
    if not hmac.compare_digest(hashlib.sha256(text.encode("ascii")).hexdigest(), sync_plan.digest):
        raise ValueError("the plan changed after plan() made it")
    return text


def _release(sync_plan: object, approval: object) -> dict:
    text = _plan_text(sync_plan)
    if type(approval) is not dict or any(type(k) is not str for k in approval) or \
            set(approval) != {"tier", "approved_by", "plan_digest"}:
        raise ValueError("an approval must hold exactly tier, approved_by and plan_digest")
    if type(approval["tier"]) is not int or approval["tier"] != 0:
        raise ValueError("listing writes need a tier-0 approval")
    _text(approval["approved_by"], "approved_by", clean=True)
    if type(approval["plan_digest"]) is not str:
        raise ValueError("the approval names another plan")
    # The released writes are rebuilt from the one canonical text that was checked and hashed here; the digest compared
    # is the one computed from that text (AEGIS SEO-L1 rounds 1-4).
    if not hmac.compare_digest(hashlib.sha256(text.encode("ascii")).hexdigest(), approval["plan_digest"]):
        raise ValueError("the approval names another plan, or the plan changed after it was approved")
    body = json.loads(text)
    out: dict = {}
    for p in body["platforms"]:
        if p["action"] == "update_with_approval" and p["needs_approval"] is True and p["writes"]:
            if type(p["platform"]) is not str or p["platform"] not in PLATFORMS or p["platform"] in out:
                raise ValueError("the plan names a platform it cannot release")
            if type(p["writes"]) is not dict or not set(p["writes"]) <= set(SYNC_FIELDS):
                raise ValueError("the plan holds a write it cannot release")
            out[p["platform"]] = p["writes"]
    return out


def answer_rows(sync_plan: object) -> list[dict[str, Any]]:
    """The plan in the pool's answer shape: ``{"platform", "action", "fields", "mark_synced"}`` per platform.
    Anything but a plan in the form plan() makes, with every field of its exact type, a known platform, action and
    field, ``mark_synced`` true only for ``none``, and the digest plan() gave it, raises ValueError and nothing else.
    The rows are rebuilt from the plan's canonical JSON, so they hold plain values only."""
    try:
        body = json.loads(_plan_text(sync_plan))
        return [{"platform": p["platform"], "action": p["action"], "fields": p["fields"], "mark_synced": p["mark_synced"]}
                for p in body["platforms"]]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("the plan cannot be read") from exc