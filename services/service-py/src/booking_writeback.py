"""
RR-F6 — booking write-back (MVP spec v0.1, front-desk team). One job: when the front desk books, write the
appointment into the client's booking system and tell the caller "booked" only after the write has been read back.

At MVP this is a deterministic planner plus executor over an in-memory ``FixtureCalendar``. There is no vendor API:
``LIVE_ENABLED`` is False and ``plan`` / ``execute`` accept only a ``FixtureCalendar`` (anything else is a
ValueError), so live wiring fails closed until it is built and reviewed. Standard library only (plus this service's
``consent_keeper`` for the named-person rule); no network, no clock (``now`` is an input), no randomness; the caller's
inputs are never mutated (everything read is copied first).

The inverted default: a request is booked only when every rule below holds; whenever something cannot be read for
sure the answer is "take a message" (a person calls back), never a guess.

Inputs. ``pack`` (the client's booking rules: ``client_id``, ``time_zone``, ``slot_minutes``, ``lead_time_minutes``,
``hours``, ``services``, ``resources``), ``authority`` (the client's tier-0 booking authority record, or None),
``requests`` (each: ``booking_request_id``, ``received_at``, ``service_id``, ``start_local``, ``asks_price``,
``caller_stated_price``) and ``now`` (UTC, ``YYYY-MM-DDTHH:MM:SSZ``). A request's start is the caller's wall time in
the client's zone (``YYYY-MM-DDTHH:MM``).

Request rules (any failure: ``take_message`` with every reason that applies, nothing read or written):
- Tier-0 booking authority on file: a record with tier exactly 0, this pack's client id, action ``write_booking``,
  a named granter (at least one visible letter or digit, the front desk's reviewer rule), granted at or before
  ``now`` and not revoked at or before ``now``; otherwise ``authority_missing`` / ``authority_wrong_tier`` /
  ``authority_wrong_client`` / ``authority_wrong_action`` / ``authority_granter_unnamed`` /
  ``authority_not_yet_granted`` / ``authority_revoked``. At MVP the record is caller data: nothing here proves that a
  person granted it; live wiring must read it from the client's signed onboarding record.
- ``service_not_in_pack``: the service id is not exactly a key of the pack's services (no case folding, no trimming,
  no Unicode folding: "Cleaning", "cleaning " and "cleaníng" are not "cleaning").
- Prices: only the pack's price is ever stated. ``price_not_in_pack`` when the caller asks and the pack has no price;
  ``caller_price_differs_from_pack`` when the caller states a price that is not numerically the pack's (or the pack
  has none). Never confirmed, never argued: a message is taken.
- Time: ``unknown_time_zone`` (the zone is not exactly a name in ``ZONES``); ``date_out_of_range`` (the start's year is
  outside 2008-2098, where the DST table below is stated); ``local_time_nonexistent`` (the wall time falls in the
  spring-forward gap); ``local_time_ambiguous`` (it falls in the repeated fall-back hour); ``off_grid`` (its minute is
  not a multiple of ``slot_minutes``).

Time zones and DST. ``ZONES`` is a fixed table of whole-hour US zones (standard offset, whether DST is observed).
The DST rule is the US rule in force since 2007: daylight time from the second Sunday of March at 02:00 local
standard time to the first Sunday of November at 02:00 local daylight time; Phoenix and Honolulu never change. The
table is not tzdata: a zone outside it, or a future change to US law, is not followed (``unknown_time_zone`` / a
code change). With whole-hour offsets the local slot grid and the UTC grid coincide.

Slot rules (checked against a fresh read of the calendar; any failure: ``offer_alternatives`` with up to three free
starts, or ``take_message`` when there are none):
- ``outside_hours``: no hours window holds the whole appointment (start to start + duration; the buffer may run past
  the close). A window ``[open, close]`` whose close is earlier than its opening runs past midnight (equal is
  malformed), so 00:30 on Sunday is in Saturday's 18:00-03:00 window. A window cannot span a whole day. Bounds are wall times converted with the DST rule: a bound in the spring-forward gap
  is the transition instant; in the repeated hour an opening is its later instance and a close its earlier one (both
  shrink the window). Durations are elapsed minutes, so on the fall-back night 00:30 + 180 minutes ends at 02:30
  standard time.
- ``lead_time``: the start is less than ``lead_time_minutes`` after ``now`` (exactly the lead time is allowed).
- ``slot_taken``: some need group has no free resource. An entry occupies its resource over ``[start, end + buffer)``,
  the buffer being its service's (when the pack has it), 0 for a block with no service, and the pack's largest buffer
  for a service the pack does not know (fails toward not double-booking). A new booking needs ``[start, start +
  duration + its buffer)`` free. In each group the first free resource in the pack's order is taken; groups are
  disjoint, so one resource never serves two needs.
Alternatives: grid starts after the requested one, within 12 hours, that pass every slot rule against the calendar
as it stands after the whole batch (a closing read), earliest first, at most three, never one whose wall time falls
in the repeated fall-back hour (the caller could not tell which). They are not held.

Batches and concurrency. Requests are decided one at a time in a stated order: ``received_at``, then
``booking_request_id``, then position, each against a fresh read that includes the bookings made before it. Two
requests for the same resources and time: the first in that order that can be booked is booked, and a later one gets
``slot_taken``; nothing else breaks the tie.

Which entries are ours. An entry is this request's only when it carries this pack's client id AND (this request id
or this client's booking id). Request ids are unique only per client: another client's entry under the same request
id is never our replay, never our hold, never our conflict and never deleted by us; it occupies its resource like
any other entry (AEGIS round 1, H2).

Holds and confirmation. Every entry carries ``status`` (``pending`` or ``confirmed``) and ``held_at`` (the ``now`` of
the run that wrote it). A run writes its entries ``pending``; only after an exact read-back does it confirm them, and
only a later read showing every one of them ``confirmed`` lets it say "booked". ``delete`` never removes a confirmed
entry, so a booking anyone could have been told about is never rolled back (AEGIS round 1, H1).

Idempotency. ``booking_id`` is a pure function of the client id and the request id (``booking_id``), entry ids are
``<booking_id>-<resource>``. When the calendar already holds entries of ours:
- any of them ``confirmed`` but together not one whole booking (one entry per need group of one service the pack
  knows, this booking id, those entry ids, one start and end; e.g. a confirm that failed part way), or a whole
  booking with some entries ``confirmed`` and some still ``pending``: ``partial_booking`` with ``needs_person``
  (AEGIS rounds 3 and 4); nothing is written;
- otherwise (none confirmed) any of them still ``pending``: ``in_progress`` (``booking_in_progress``; the caller hears the in-progress message
  line, never "booked"), with ``needs_person`` when any pending hold is older than ``HOLD_STALE_SECONDS`` or dated
  after ``now`` (a run that did not finish);
- all confirmed and exactly one complete booking for this request (this client, service, start and end; one entry per
  need group; this booking id) that nothing else overlaps: ``booked`` with ``idempotent_replay`` (no write), or
  ``booked_previously`` (the same, but the caller hears that the booking already exists, never a fresh "you are
  booked") when its start is at or before ``now`` or no hours window holds it any more;
- confirmed but overlapped by another entry: ``readback_conflict`` with ``needs_person``; anything else (a whole
  booking of ours with other details): ``request_id_conflict``.
Only an entry proven ours by the full client-scoped predicate (client id, request or booking id, AND an entry id we
wrote or, for a replay, would write) is left out of an overlap check; an entry id alone proves nothing.
A replay writes nothing and does not re-check the lead time. The same request twice in a batch (same id and details)
is written once; the same id with other details is ``request_id_conflict`` for the later one.

Write and read-back (``execute``). If an entry id we would write is already on the calendar (and is not ours by the
rule above), nothing is written: ``entry_id_collision`` with ``needs_person``. Entries are written one resource at a
time, ``pending``, each write conditional on the calendar version the last read returned (and our own writes since).
Only a write that returned success counts as written by this run. A write refused because its id exists stops the
writes (``entry_id_collision``, the clean-up below, ``needs_person``). A version conflict (the calendar changed after
our read: a stale read) writes nothing; what we wrote is cleaned up and the request is decided again from a fresh
read, once (a second conflict: ``calendar_busy``; a clean-up that leaves something: ``calendar_busy`` and
``rollback_failed`` with ``needs_person``). A write that fails, times out or returns no readable version stops the
writes: the read-back decides. In a read after our writes, ours are the client-scoped entries plus any entry whose id
this run wrote with success, even if the vendor changed its client id; a written entry that comes back with anything
but its status changed adds ``vendor_altered_entry``. When the read-back shows exactly the planned entries (every
field, still pending) and nothing overlapping them, each is confirmed, and a final read must show all of them
confirmed, unchanged, and still with nothing overlapping them (the full buffer check again): then ``booked``.
Every confirm call has its own read just before it (AEGIS round 4): the vendor confirms every entry with the id
given, so that read must show the target id exactly once, proven ours by the full client-scoped predicate,
unchanged and still pending. A read that fails stops the confirms (``readback_failed``, plus
``duplicate_entry_ids`` for a read with two entries under one id; nothing is deleted); a target that is missing,
not ours, or changed stops them too (``readback_conflict``, ``vendor_altered_entry`` when a written entry changed,
and the clean-up from that read). Both with ``needs_person``; never "booked". The guarantee holds as of that read:
an entry stored under the same id between it and the confirm call is not seen (a disclosed limit).

Duplicate entry ids (AEGIS round 3). Any calendar read in which two entries share an entry_id (a vendor bug or a
sync error) is a failed read: nothing is written, deleted or confirmed from it, it never supports "booked", and the
decision carries ``duplicate_entry_ids`` and ``needs_person`` beside the reason that read's failure gives (the
pre-read and replay read ``calendar_unreadable``, the read-back and final read ``readback_failed``, a clean-up read
``rollback_failed``, the closing read ``alternatives_unavailable``).

Clean-up (AEGIS round 2): no read, no delete. An entry is deleted only when the read taken just before the deletes
(with no write or confirm since) shows it exactly once, written with success by this run, still pending, and still
carrying this client's id with this request or booking id; a verifying read must then show nothing of ours left, or
``rollback_failed`` is added. The vendor deletes by entry id, so "exactly once" holds only as of that read. So an entry whose write timed out, one the vendor
moved to another client, and a confirmed entry are never deleted (they leave ``rollback_failed``). Otherwise:
- read-back not exact, or something overlaps: the clean-up, ``vendor_write_failed`` (or ``readback_conflict`` when
  ours were exact but something overlaps them), always with ``needs_person``;
- a confirm that fails: ``confirm_failed`` with ``needs_person`` and the clean-up from a fresh read (an entry
  already confirmed stays, so ``rollback_failed`` is added and a retry of the request finds ``partial_booking``);
- a read-back that cannot be read: ``readback_failed`` with ``needs_person``; nothing is deleted (pending holds stay
  for a person);
- a final read that fails, or does not show all ours confirmed and unchanged: ``readback_failed`` (or
  ``vendor_altered_entry``) with ``needs_person``; one that shows something overlapping ours: ``readback_conflict``
  with ``needs_person``. Nothing is deleted (the entries may be confirmed).
A pre-read that fails is ``calendar_unreadable``; a closing read that fails leaves no alternatives
(``alternatives_unavailable``). A calendar read whose content is not in the fixed entry form, or that holds
duplicate entry ids, counts as a read that failed.

``plan`` is the dry run: it reads the calendar once, decides every request the same way on a private copy (no
vendor faults, so ``would_book`` instead of ``booked``), and writes nothing. ``execute`` decides and writes.

What the caller hears (``caller_line``, None in a dry run) is one of five fixed forms built only from pack values and
computed times: booked (service id, local date and time, zone, and the pack's price when asked), an existing booking
(``booked_previously``: service id, local date and time, zone), the alternatives (local times, and the pack's price
when asked), the in-progress line, or the message line. A take-message or in-progress decision never states a
price.
No free text from a request is ever repeated (so no health detail a caller gave can be).

Malformed input (wrong types, unknown or missing keys, bad ids, times, sizes or values, a request received after
``now``, lone surrogates in any text) raises ValueError and nothing is read or written.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from consent_keeper import _is_named

LIVE_ENABLED = False

# zone -> (standard UTC offset in minutes, observes US daylight saving time)
ZONES = {"America/Los_Angeles": (-480, True), "America/Denver": (-420, True), "America/Phoenix": (-420, False),
         "America/Chicago": (-360, True), "America/New_York": (-300, True), "Pacific/Honolulu": (-600, False),
         "America/Anchorage": (-540, True)}
YEARS = (2008, 2098)
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SLOT_CHOICES = frozenset({5, 10, 15, 20, 30, 60})
ALT_HORIZON_MINUTES = 720
ALT_MAX = 3
MAX_REQUESTS = 500
MAX_ENTRIES = 20_000
MAX_SERVICES = 100
MAX_RESOURCES = 500
MAX_FAULTS = 1_000
AUTH_ACTION = "write_booking"
HOLD_STALE_SECONDS = 300          # an unconfirmed hold older than this is a run that did not finish: a person checks
STATUSES = ("pending", "confirmed")

REQUEST_REASONS = ("authority_missing", "authority_wrong_tier", "authority_wrong_client", "authority_wrong_action",
                   "authority_granter_unnamed", "authority_not_yet_granted", "authority_revoked",
                   "service_not_in_pack", "price_not_in_pack", "caller_price_differs_from_pack", "unknown_time_zone",
                   "date_out_of_range", "local_time_nonexistent", "local_time_ambiguous", "off_grid")
SLOT_REASONS = ("outside_hours", "lead_time", "slot_taken")
WRITE_REASONS = ("calendar_unreadable", "request_id_conflict", "calendar_busy", "vendor_write_failed",
                 "readback_conflict", "readback_failed", "confirm_failed", "rollback_failed", "alternatives_unavailable",
                 "booking_in_progress", "entry_id_collision", "vendor_altered_entry", "duplicate_entry_ids",
                 "partial_booking")
OUTCOMES = ("booked", "would_book", "booked_previously", "in_progress", "offer_alternatives", "take_message")
MESSAGE_LINE = "I will take a message, and someone from the office will call you back to confirm."
IN_PROGRESS_LINE = ("That booking is still being confirmed. I will take a message, and someone from the office will "
                    "call you back to confirm.")

_EPOCH = datetime(1970, 1, 1)
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")
_SERVICE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_HM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_NOW = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_ENTRY_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z")
_LOCAL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_PACK_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{2})?")
_STATED_PRICE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")
_PACK_KEYS = frozenset({"client_id", "time_zone", "slot_minutes", "lead_time_minutes", "hours", "services",
                        "resources"})
_SERVICE_KEYS = frozenset({"duration_minutes", "buffer_minutes", "price", "needs"})
_AUTH_KEYS = frozenset({"authority_id", "client_id", "tier", "action", "granted_by", "granted_at", "revoked_at"})
_REQUEST_KEYS = frozenset({"booking_request_id", "received_at", "service_id", "start_local", "asks_price",
                           "caller_stated_price"})
_ENTRY_KEYS = frozenset({"entry_id", "resource_id", "booking_id", "booking_request_id", "client_id", "service_id",
                         "start", "end", "status", "held_at"})
_VENDOR_KEYS = frozenset({"version", "entries", "faults"})
READ_FAILED = "failed"                  # a vendor read that raised or is not in the fixed entry form
READ_DUPLICATE = "duplicate_entry_ids"  # a vendor read in which two entries share an entry_id (AEGIS round 3)
FAULT_KINDS = frozenset({"write_error", "timeout_after_write", "timeout_no_write", "corrupt_write", "delete_fails",
                         "outage_after_write", "read_fails", "race", "foreign_after_write", "confirm_fails",
                         "foreign_before_confirm", "client_altered"})


class VendorError(Exception):
    """A vendor call failed (nothing is known to have changed)."""


class VendorTimeout(Exception):
    """A vendor call timed out: it may or may not have taken effect (the read-back decides)."""


class EntryExists(VendorError):
    """A write was refused because an entry with that id is already on the calendar. Nothing written."""


class VersionConflict(Exception):
    """A conditional write was refused: the calendar changed since the version it was based on. Nothing written."""


@dataclass(frozen=True)
class BookingDecision:
    row: int                          # the request's position in the batch as passed
    booking_request_id: str
    outcome: str                      # booked / would_book (plan only) / booked_previously / in_progress /
    #                                   offer_alternatives / take_message
    reasons: tuple                    # sorted; empty when booked or would_book
    start_utc: Optional[str]          # the requested start in UTC when it could be read, else None
    end_utc: Optional[str]            # the appointment's end (without buffer): booked, would_book, booked_previously
    booked_resources: tuple           # in need-group order, for the same three outcomes
    booking_id: Optional[str]
    alternatives: tuple               # UTC starts offered (offer_alternatives only)
    price_quote: Optional[str]        # the pack's price, when asked and the outcome is not take_message
    idempotent_replay: bool           # booked from entries already on the calendar for this request id (no write)
    needs_person: bool                # the calendar may hold something this run could not clean up or confirm
    confirmed_by_readback: bool       # True only for booked and booked_previously (outside a dry run): a read showed
    #                                   exactly this booking, every entry confirmed
    caller_line: Optional[str]        # what the caller is told (None in a dry run)


@dataclass(frozen=True)
class BatchResult:
    decisions: tuple                  # one per request, in the order passed
    evidence: tuple                   # every calendar call, in order; in a dry run, after its one vendor read, the
    #                                   calls on its private copy, each op prefixed "dry:"


# ------------------------------------------------------------------------------------------------ time
def _minutes_of(dt: datetime) -> int:
    return int((dt - _EPOCH).total_seconds()) // 60


def _dt(m: int) -> datetime:
    return _EPOCH + timedelta(minutes=m)


def _utc_text(m: int) -> str:
    return _dt(m).strftime("%Y-%m-%dT%H:%MZ")


def _local_text(m: int) -> str:
    return _dt(m).strftime("%Y-%m-%d %H:%M")


def _nth_sunday(y: int, month: int, n: int) -> date:
    first = date(y, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _dst_window(zone: str, year: int) -> tuple[int, int]:
    """[start, end) of daylight time in UTC minutes for ``year`` (second Sunday of March 02:00 standard time to the
    first Sunday of November 02:00 daylight time)."""
    std = ZONES[zone][0]
    start = _minutes_of(datetime.combine(_nth_sunday(year, 3, 2), datetime.min.time())) + 120 - std
    end = _minutes_of(datetime.combine(_nth_sunday(year, 11, 1), datetime.min.time())) + 120 - std - 60
    return start, end


def utc_offset(zone: str, utc_minute: int) -> int:
    """The zone's UTC offset in minutes at a UTC instant (minutes since 1970-01-01T00:00Z)."""
    std, dst = ZONES[zone]
    if not dst:
        return std
    start, end = _dst_window(zone, _dt(utc_minute).year)
    return std + 60 if start <= utc_minute < end else std


def local_instants(zone: str, local_minute: int) -> tuple:
    """Every UTC instant whose wall time in ``zone`` is ``local_minute``: none (spring-forward gap), one, or two
    (the repeated fall-back hour), earliest first."""
    std = ZONES[zone][0]
    return tuple(sorted({u for u in (local_minute - std, local_minute - std - 60)
                         if u + utc_offset(zone, u) == local_minute}))


def _bound(zone: str, local_minute: int, opening: bool) -> int:
    found = local_instants(zone, local_minute)
    if len(found) == 1:
        return found[0]
    if len(found) == 2:
        return found[1] if opening else found[0]
    return _dst_window(zone, _dt(local_minute).year)[0]       # in the gap: the transition instant


# ------------------------------------------------------------------------------------------------ input reading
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


def _dict(value: object, what: str, keys: Optional[frozenset] = None) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{what} must be an object")
    if any(type(k) is not str for k in value):
        raise ValueError(f"{what} has a key that is not plain text")
    if keys is not None and set(value) != keys:
        raise ValueError(f"{what} must have exactly the keys {sorted(keys)}")
    return value


def _list(value: object, what: str, limit: int, minimum: int = 0) -> list:
    if type(value) not in (list, tuple):
        raise ValueError(f"{what} must be a list")
    if not minimum <= len(value) <= limit:
        raise ValueError(f"{what} must hold {minimum} to {limit} items")
    return list(value)


def _text(value: object, what: str, limit: int) -> str:
    if type(value) is not str:
        raise ValueError(f"{what} must be plain text")
    if len(value) > limit:
        raise ValueError(f"{what} is too long")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{what} is not valid text (lone surrogate)") from exc
    return value


def _match(rx: re.Pattern, value: object, what: str) -> str:
    if type(value) is not str or rx.fullmatch(value) is None:
        raise ValueError(f"{what} is not in its fixed form")
    return value


def _int(value: object, what: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:          # bool is not int here
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}")
    return value


def _seconds(value: object, what: str) -> int:
    text = _match(_NOW, value, what)
    try:
        return int((datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ") - _EPOCH).total_seconds())
    except ValueError as exc:
        raise ValueError(f"{what} is not a real time") from exc


def _entry_minute(text: str) -> int:
    return _minutes_of(datetime.strptime(text, "%Y-%m-%dT%H:%MZ"))


def _hm(value: object, what: str) -> int:
    m = _HM.fullmatch(value) if type(value) is str else None
    if m is None:
        raise ValueError(f"{what} must be HH:MM")
    return int(m.group(1)) * 60 + int(m.group(2))


@_guarded
def _read_pack(pack: object) -> dict:
    p = _dict(pack, "pack", _PACK_KEYS)
    slot = p["slot_minutes"]
    if type(slot) is not int or slot not in SLOT_CHOICES:
        raise ValueError(f"slot_minutes must be one of {sorted(SLOT_CHOICES)}")
    out = {"client_id": _match(_ID, p["client_id"], "client_id"), "time_zone": _text(p["time_zone"], "time_zone", 64),
           "slot": slot, "lead": _int(p["lead_time_minutes"], "lead_time_minutes", 0, 525_600)}
    hours = _dict(p["hours"], "hours", frozenset(DAYS))
    out["hours"] = {}
    for day in DAYS:
        windows = []
        for w in _list(hours[day], f"hours[{day}]", 4):
            pair = _list(w, f"a window on {day}", 2, 2)
            o, c = _hm(pair[0], "an opening"), _hm(pair[1], "a close")
            if o % slot or c % slot:
                raise ValueError(f"a window on {day} is not on the {slot}-minute grid")
            if o == c:
                raise ValueError(f"a window on {day} opens and closes at the same time")
            windows.append((o, c + 1440 if c < o else c))
        out["hours"][day] = tuple(windows)
    resources = _list(p["resources"], "resources", MAX_RESOURCES, 1)
    names = [_match(_ID, r, "a resource id") for r in resources]
    if len(set(names)) != len(names):
        raise ValueError("a resource is listed twice")
    out["resources"] = tuple(names)
    services = _dict(p["services"], "services")
    if not 1 <= len(services) <= MAX_SERVICES:
        raise ValueError(f"services must hold 1 to {MAX_SERVICES} entries")
    out["services"] = {}
    for sid, raw in services.items():
        _match(_SERVICE, sid, "a service id")
        s = _dict(raw, f"service {sid}", _SERVICE_KEYS)
        dur = _int(s["duration_minutes"], f"{sid} duration_minutes", 1, 1440)
        if dur % slot:
            raise ValueError(f"{sid} duration is not a whole number of slots")
        buf = _int(s["buffer_minutes"], f"{sid} buffer_minutes", 0, 1440)
        price = None if s["price"] is None else _match(_PACK_PRICE, s["price"], f"{sid} price")
        groups, used = [], set()
        for g in _list(s["needs"], f"{sid} needs", 10, 1):
            members = _list(g, f"a need group of {sid}", 50, 1)
            for r in members:
                if type(r) is not str or r not in out["resources"]:
                    raise ValueError(f"{sid} needs a resource the pack does not list")
                if r in used:
                    raise ValueError(f"{sid}: a resource is in two need groups (groups must be disjoint)")
                used.add(r)
            groups.append(tuple(members))
        out["services"][sid] = {"duration": dur, "buffer": buf, "price": price, "needs": tuple(groups)}
    out["max_buffer"] = max(s["buffer"] for s in out["services"].values())
    return out


@_guarded
def _read_authority(authority: object) -> Optional[dict]:
    if authority is None:
        return None
    a = _dict(authority, "authority", _AUTH_KEYS)
    out = {"authority_id": _text(a["authority_id"], "authority_id", 128),
           "client_id": _text(a["client_id"], "authority client_id", 128),
           "tier": _int(a["tier"], "tier", -1000, 1000), "action": _text(a["action"], "action", 64),
           "granted_by": _text(a["granted_by"], "granted_by", 200),
           "granted_at": _seconds(a["granted_at"], "granted_at"),
           "revoked_at": None if a["revoked_at"] is None else _seconds(a["revoked_at"], "revoked_at")}
    return out


@_guarded
def _read_requests(requests: object, now_s: int) -> list:
    out = []
    for i, raw in enumerate(_list(requests, "requests", MAX_REQUESTS, 1)):
        q = _dict(raw, f"request {i}", _REQUEST_KEYS)
        received = _seconds(q["received_at"], f"request {i} received_at")
        if received > now_s:
            raise ValueError(f"request {i} was received after now")
        local = _match(_LOCAL, q["start_local"], f"request {i} start_local")
        try:
            local_minute = _minutes_of(datetime.strptime(local, "%Y-%m-%dT%H:%M"))
        except ValueError as exc:
            raise ValueError(f"request {i} start_local is not a real time") from exc
        if type(q["asks_price"]) is not bool:
            raise ValueError(f"request {i} asks_price must be true or false")
        stated = q["caller_stated_price"]
        if stated is not None:
            _match(_STATED_PRICE, stated, f"request {i} caller_stated_price")
        out.append({"row": i, "rid": _match(_ID, q["booking_request_id"], f"request {i} booking_request_id"),
                    "received": received, "service_id": _text(q["service_id"], f"request {i} service_id", 128),
                    "local": local_minute, "year": int(local[:4]), "asks_price": q["asks_price"], "stated": stated})
    return out


def _read_entry(e: object) -> dict:
    """One calendar entry in the fixed form, or ValueError."""
    d = _dict(e, "a calendar entry", _ENTRY_KEYS)
    for k in ("entry_id", "resource_id", "booking_id", "client_id"):
        _text(d[k], k, 200)
    for k in ("booking_request_id", "service_id"):
        if d[k] is not None:
            _text(d[k], k, 200)
    start = _entry_minute(_match(_ENTRY_TIME, d["start"], "an entry start"))
    end = _entry_minute(_match(_ENTRY_TIME, d["end"], "an entry end"))
    if end <= start:
        raise ValueError("an entry ends before it starts")
    if d["status"] not in STATUSES or type(d["status"]) is not str:
        raise ValueError("an entry's status must be pending or confirmed")
    _seconds(d["held_at"], "an entry's held_at")
    return dict(d)


def _duplicate_ids(entries: list) -> bool:
    """Two entries of one read share an entry_id (a vendor bug or a sync error)."""
    ids = [e["entry_id"] for e in entries]
    return len(set(ids)) != len(ids)


def _read_calendar(raw: object) -> tuple[str, Optional[int], Optional[list]]:
    """A vendor read: ``("ok", version, entries)``; ``(READ_DUPLICATE, version, entries)`` when two entries share an
    entry_id (a failed read: the caller never writes, deletes or says "booked" from it); ``(READ_FAILED, None, None)``
    when it is not in the fixed form."""
    try:
        d = _dict(raw, "a calendar read", frozenset({"version", "entries"}))
        version = _int(d["version"], "version", 0, 10 ** 15)
        entries = [_read_entry(e) for e in _list(d["entries"], "entries", MAX_ENTRIES)]
    except Exception:
        return READ_FAILED, None, None
    return (READ_DUPLICATE if _duplicate_ids(entries) else "ok"), version, entries


def _vendor_read(calendar) -> tuple[str, Optional[int], Optional[list]]:
    try:
        return _read_calendar(calendar.read())
    except Exception:
        return READ_FAILED, None, None


def _dup(got: object) -> list:
    """The extra reason a failed read carries when it failed because of duplicate entry ids."""
    return [READ_DUPLICATE] if got == READ_DUPLICATE else []


# ------------------------------------------------------------------------------------------------ the fixture vendor
@_guarded
def _read_faults(faults: object) -> list:
    out = []
    for f in _list(faults, "faults", MAX_FAULTS):
        d = _dict(f, "a fault")
        kind = d.get("kind")
        if kind not in FAULT_KINDS:
            raise ValueError(f"unknown fault kind {kind!r}")
        if kind == "read_fails":
            if set(d) != {"kind", "read_number", "booking_request_id", "resource_id"}:
                raise ValueError("a read_fails fault has kind, read_number, booking_request_id and resource_id")
            _int(d["read_number"], "read_number", 1, 10 ** 6)
        else:
            want = {"kind", "booking_request_id", "resource_id"} | (
                {"entry"} if kind in ("race", "foreign_after_write", "foreign_before_confirm") else
                {"client_id"} if kind == "client_altered" else set())
            if set(d) != want:
                raise ValueError(f"a {kind} fault must have exactly {sorted(want)}")
            _text(d["booking_request_id"], "a fault's booking_request_id", 200)
            if kind in ("race", "foreign_after_write", "foreign_before_confirm"):
                _read_entry(d["entry"])
            if kind == "client_altered":
                _text(d["client_id"], "a fault's client_id", 200)
        if d["resource_id"] is not None:
            _text(d["resource_id"], "a fault's resource_id", 200)
        out.append(copy.deepcopy(d))
    return out


class FixtureCalendar:
    """The fixture vendor: per-resource calendar entries and one version counter. Writes are conditional on the
    version. Injected faults (fixtures only; ``FAULT_KINDS``): ``write_error`` / ``timeout_no_write`` (the write
    raises and stores nothing), ``timeout_after_write`` (stores, then raises ``VendorTimeout``), ``corrupt_write``
    (stores the entry with its end 15 minutes late and returns normally), ``delete_fails`` (every delete of that
    request's entries raises), ``outage_after_write`` (after that request's first stored entry every read and delete
    raises), ``read_fails`` (the n-th read raises), ``race`` (just before that request's first write another system
    stores ``entry``, so the write meets a newer version), ``foreign_after_write`` (another system stores ``entry``
    right after that write, with no id check), ``foreign_before_confirm`` (another system stores ``entry`` just before
    that request's first confirm, with no id check), ``client_altered`` (the vendor stores that write with
    ``client_id`` rewritten to the fault's) and ``confirm_fails`` (confirming that request's entries raises; with a
    ``resource_id``, only confirming its entry on that resource). A write of an entry id already on the calendar is
    refused with ``EntryExists``; the state passed in, and the two foreign-entry faults, may still hold two entries
    with one id (a vendor bug or sync error). ``confirm`` and ``delete`` act on every entry with the given id (an
    API that addresses entries by id only). An entry is written ``pending`` and turned ``confirmed`` by ``confirm``;
    ``delete`` refuses a confirmed entry (a booking someone may have been told about is never removed by the front
    desk). The state passed in is copied; it is never changed."""

    @_guarded
    def __init__(self, state: dict) -> None:
        s = _dict(state, "the calendar state", _VENDOR_KEYS)
        self._version = _int(s["version"], "version", 0, 10 ** 15)
        self._entries = [_read_entry(e) for e in _list(s["entries"], "entries", MAX_ENTRIES)]
        # two entries may share an entry_id here: a vendor bug or sync error the agent must fail closed on
        self._faults = _read_faults(s["faults"])
        self._reads = 0
        self._raced: set = set()
        self._down = False
        self._log: list = []

    def _fault(self, kind: str, rid=None, resource=None) -> Optional[dict]:
        for f in self._faults:
            if f["kind"] == kind and f["booking_request_id"] == rid and f["resource_id"] == resource:
                return f
        return None

    def read(self) -> dict:
        self._reads += 1
        if self._down or any(f["kind"] == "read_fails" and f["read_number"] == self._reads for f in self._faults):
            raise VendorError("read failed (injected)")
        return {"version": self._version, "entries": copy.deepcopy(self._entries)}

    def write(self, entry: dict, if_version: int) -> int:
        """Store one entry if the calendar is still at ``if_version``; return the new version."""
        e = _read_entry(entry)
        rid, res = e["booking_request_id"], e["resource_id"]
        race = self._fault("race", rid)
        if race is not None and rid not in self._raced:
            self._raced.add(rid)
            self._entries.append(copy.deepcopy(race["entry"]))
            self._version += 1
        if type(if_version) is not int or if_version != self._version:
            raise VersionConflict("the calendar changed since that version")
        if any(x["entry_id"] == e["entry_id"] for x in self._entries):
            raise EntryExists("an entry with that id exists")
        if self._fault("write_error", rid, res):
            raise VendorError("write failed (injected)")
        if self._fault("timeout_no_write", rid, res):
            raise VendorTimeout("write timed out (injected; nothing stored)")
        if self._fault("corrupt_write", rid, res):
            e["end"] = _utc_text(_entry_minute(e["end"]) + 15)
        altered = self._fault("client_altered", rid, res)
        if altered is not None:
            e["client_id"] = altered["client_id"]       # the vendor rewrites the owner on the way in
        self._entries.append(e)
        self._version += 1
        mine = self._version
        if self._fault("outage_after_write", rid):
            self._down = True
        late = self._fault("foreign_after_write", rid, res)
        if late is not None:
            self._entries.append(copy.deepcopy(late["entry"]))
            self._version += 1
        if self._fault("timeout_after_write", rid, res):
            raise VendorTimeout("write timed out (injected; it was stored)")
        return mine

    def confirm(self, entry_id: str) -> int:
        """Mark one pending entry confirmed; return the new version."""
        if self._down:
            raise VendorError("confirm failed (injected outage)")
        hit = [x for x in self._entries if x["entry_id"] == entry_id]
        if not hit:
            raise VendorError("no entry with that id")
        if any(self._fault("confirm_fails", x["booking_request_id"])
               or self._fault("confirm_fails", x["booking_request_id"], x["resource_id"]) for x in hit):
            raise VendorError("confirm failed (injected)")
        for x in hit:
            late = self._fault("foreign_before_confirm", x["booking_request_id"])
            if late is not None and ("confirm", x["booking_request_id"]) not in self._raced:
                self._raced.add(("confirm", x["booking_request_id"]))
                self._entries.append(copy.deepcopy(late["entry"]))
                self._version += 1
        for x in hit:
            x["status"] = "confirmed"
        self._version += 1
        return self._version

    def delete(self, entry_id: str) -> None:
        if self._down:
            raise VendorError("delete failed (injected outage)")
        hit = [x for x in self._entries if x["entry_id"] == entry_id]
        if any(x["status"] == "confirmed" for x in hit):
            raise VendorError("a confirmed entry is never deleted here")
        if any(self._fault("delete_fails", x["booking_request_id"]) for x in hit):
            raise VendorError("delete failed (injected)")
        if hit:
            self._entries = [x for x in self._entries if x["entry_id"] != entry_id]
            self._version += 1

    def snapshot(self) -> dict:
        """The calendar as it stands (a copy), for checks after a run."""
        return {"version": self._version, "entries": copy.deepcopy(self._entries)}


class _DryCalendar:
    """The dry run's private copy of one read: never fails, never reaches the vendor."""

    def __init__(self, version: int, entries: list) -> None:
        self._version, self._entries = version, copy.deepcopy(entries)

    def read(self) -> dict:
        return {"version": self._version, "entries": copy.deepcopy(self._entries)}

    def write(self, entry: dict, if_version: int) -> int:
        self._entries.append(copy.deepcopy(entry))
        self._version += 1
        return self._version

    def confirm(self, entry_id: str) -> int:
        for x in self._entries:
            if x["entry_id"] == entry_id:
                x["status"] = "confirmed"
        self._version += 1
        return self._version

    def delete(self, entry_id: str) -> None:
        self._entries = [x for x in self._entries if x["entry_id"] != entry_id or x["status"] == "confirmed"]


def _require_fixture(calendar: object) -> FixtureCalendar:
    if type(calendar) is not FixtureCalendar:
        raise ValueError("live wiring is off (LIVE_ENABLED is False): only a FixtureCalendar is accepted")
    return calendar


# ------------------------------------------------------------------------------------------------ the rules
def booking_id(client_id: str, booking_request_id: str) -> str:
    """The booking id for a request: SHA-256 of "<client_id>|<booking_request_id>", its first 16 hex digits written
    as the letters a-p, after "bk-". A retry of the same request always finds the same id."""
    digest = hashlib.sha256(f"{client_id}|{booking_request_id}".encode("utf-8")).hexdigest()[:16]
    return "bk-" + digest.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))


def _authority_reasons(a: Optional[dict], client: str, now_s: int) -> list:
    if a is None:
        return ["authority_missing"]
    out = []
    if a["tier"] != 0:
        out.append("authority_wrong_tier")
    if a["client_id"] != client:
        out.append("authority_wrong_client")
    if a["action"] != AUTH_ACTION:
        out.append("authority_wrong_action")
    if not _is_named(a["granted_by"]):
        out.append("authority_granter_unnamed")
    if a["granted_at"] > now_s:
        out.append("authority_not_yet_granted")
    if a["revoked_at"] is not None and a["revoked_at"] <= now_s:
        out.append("authority_revoked")
    return out


class _Run:
    def __init__(self, pack: dict, authority: Optional[dict], now_s: int, calendar, dry: bool) -> None:
        self.p, self.auth, self.now_s, self.cal, self.dry = pack, authority, now_s, calendar, dry
        self.now_text = (_EPOCH + timedelta(seconds=now_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.vendor = calendar
        self.zone = pack["time_zone"] if pack["time_zone"] in ZONES else None
        self.evidence: list = []

    # --- vendor calls, each logged
    def _log(self, op: str, rid: Optional[str], entry_id: Optional[str], result: str) -> None:
        if self.cal is not self.vendor:
            op = "dry:" + op                            # a call on the dry run's private copy, not on the vendor
        self.evidence.append({"seq": len(self.evidence) + 1, "op": op, "booking_request_id": rid, "entry_id": entry_id,
                              "result": result})

    def read(self, rid: Optional[str], why: str):
        """``(version, entries)``, or the failure (``READ_FAILED`` or ``READ_DUPLICATE``, both text)."""
        status, version, entries = _vendor_read(self.cal)
        self._log(f"read:{why}", rid, None, status)
        return (version, entries) if status == "ok" else status

    def write(self, entry: dict, version: int) -> tuple[str, Optional[int]]:
        try:
            new = self.cal.write(copy.deepcopy(entry), version)
            result = "ok" if type(new) is int else "unreadable_version"
        except VersionConflict:
            new, result = None, "conflict"
        except EntryExists:
            new, result = None, "collision"
        except VendorTimeout:
            new, result = None, "timeout"
        except Exception:
            new, result = None, "error"
        self._log("write", entry["booking_request_id"], entry["entry_id"], result)
        return result, new

    def confirm(self, rid: str, entry_id: str) -> bool:
        try:
            ok = type(self.cal.confirm(entry_id)) is int
        except Exception:
            ok = False
        self._log("confirm", rid, entry_id, "ok" if ok else "failed")
        return ok

    def delete(self, rid: str, entry_id: str) -> bool:
        try:
            self.cal.delete(entry_id)
            ok = True
        except Exception:
            ok = False
        self._log("delete", rid, entry_id, "ok" if ok else "failed")
        return ok

    # --- rules
    def _buffer(self, service_id: Optional[str]) -> int:
        if service_id is None:
            return 0
        svc = self.p["services"].get(service_id)
        return svc["buffer"] if svc is not None else self.p["max_buffer"]

    def _occupancy(self, entries: list) -> dict:
        busy: dict = {}
        for e in entries:
            busy.setdefault(e["resource_id"], []).append(
                (_entry_minute(e["start"]), _entry_minute(e["end"]) + self._buffer(e["service_id"])))
        return busy

    def _fits_hours(self, start: int, duration: int) -> bool:
        local_day = _dt(start + utc_offset(self.zone, start)).date()
        for d in (local_day - timedelta(days=1), local_day):
            midnight = _minutes_of(datetime.combine(d, datetime.min.time()))
            for o, c in self.p["hours"][DAYS[d.weekday()]]:
                if _bound(self.zone, midnight + o, True) <= start and \
                        start + duration <= _bound(self.zone, midnight + c, False):
                    return True
        return False

    def _slot(self, busy: dict, svc: dict, start: int) -> tuple[list, Optional[list]]:
        reasons = []
        if not self._fits_hours(start, svc["duration"]):
            reasons.append("outside_hours")
        if start * 60 - self.now_s < self.p["lead"] * 60:
            reasons.append("lead_time")
        until = start + svc["duration"] + svc["buffer"]
        chosen: Optional[list] = []
        for group in svc["needs"]:
            free = next((r for r in group if all(not (start < b and a < until) for a, b in busy.get(r, ()))), None)
            if free is None:
                chosen = None
                reasons.append("slot_taken")
                break
            chosen.append(free)
        return reasons, chosen

    def request_reasons(self, q: dict) -> tuple[list, Optional[int], Optional[dict]]:
        reasons = _authority_reasons(self.auth, self.p["client_id"], self.now_s)
        svc = self.p["services"].get(q["service_id"])
        if svc is None:
            reasons.append("service_not_in_pack")
        else:
            if q["asks_price"] and svc["price"] is None:
                reasons.append("price_not_in_pack")
            if q["stated"] is not None and (svc["price"] is None or Decimal(q["stated"]) != Decimal(svc["price"])):
                reasons.append("caller_price_differs_from_pack")
        start = None
        if self.zone is None:
            reasons.append("unknown_time_zone")
        elif not YEARS[0] <= q["year"] <= YEARS[1]:
            reasons.append("date_out_of_range")
        else:
            found = local_instants(self.zone, q["local"])
            if not found:
                reasons.append("local_time_nonexistent")
            elif len(found) == 2:
                reasons.append("local_time_ambiguous")
            else:
                start = found[0]
                if q["local"] % self.p["slot"]:
                    reasons.append("off_grid")
        return reasons, start, svc

    def _replay(self, mine: list, svc: dict, q: dict, start: int, bid: str) -> Optional[list]:
        """The resources, in need-group order, of the booking ``mine`` holds when it is for exactly this request's
        service, start and end; else None (``request_id_conflict``). Called only with every entry confirmed, after
        the half-booking check, so ``mine`` is already one whole booking (``_complete``)."""
        if (mine[0]["service_id"], mine[0]["start"], mine[0]["end"]) != \
                (q["service_id"], _utc_text(start), _utc_text(start + svc["duration"])):
            return None
        group_of = {r: g for g, members in enumerate(svc["needs"]) for r in members}
        return [e["resource_id"] for e in sorted(mine, key=lambda e: group_of[e["resource_id"]])]

    def decide(self, q: dict) -> dict:
        reasons, start, svc = self.request_reasons(q)
        out = {"row": q["row"], "rid": q["rid"], "outcome": "take_message", "reasons": reasons, "start": start,
               "end": None, "resources": (), "bid": None, "alternatives": (), "quote": None, "replay": False,
               "person": False, "confirmed": False, "svc": svc, "pending": False}
        if reasons:
            return out
        rid, bid = q["rid"], booking_id(self.p["client_id"], q["rid"])
        end = start + svc["duration"]
        quote = svc["price"] if q["asks_price"] else None
        for attempt in (1, 2):
            got = self.read(rid, "before_write")
            if type(got) is str:          # duplicate entry ids: a failed read that a person must look at
                return dict(out, reasons=["calendar_unreadable"] + _dup(got), person=bool(_dup(got)))
            version, entries = got
            mine = self._ours(entries, rid, bid)
            if mine:
                if any(e["status"] == "confirmed" for e in mine) and \
                        (not self._complete(mine, bid) or any(e["status"] != "confirmed" for e in mine)):
                    # half a booking (a confirm that failed part way, or a mix of confirmed and pending entries):
                    # never replayed, never written over, never "in progress" (AEGIS rounds 3 and 4)
                    return dict(out, reasons=["partial_booking"], person=True)
                unconfirmed = [e for e in mine if e["status"] != "confirmed"]
                if unconfirmed:               # another run holds it and has not confirmed it: never "booked" from that
                    stale = any(not 0 <= self.now_s - _seconds(e["held_at"], "held_at") <= HOLD_STALE_SECONDS
                                for e in unconfirmed)
                    return dict(out, outcome="in_progress", reasons=["booking_in_progress"], person=stale, quote=quote)
                held = self._replay(mine, svc, q, start, bid)
                if held is None:
                    return dict(out, reasons=["request_id_conflict"])
                ids = {f"{bid}-{r}" for r in held}
                others = self._occupancy([e for e in entries if not self._proven_ours(e, rid, bid, ids)])
                until = end + svc["buffer"]
                if any(start < b and a < until for r in held for a, b in others.get(r, ())):
                    return dict(out, reasons=["readback_conflict"], person=True)    # on file, but overlapped
                if start * 60 <= self.now_s or not self._fits_hours(start, svc["duration"]):
                    # the booking stands, but its slot is past or now outside hours: never a fresh "you are booked"
                    return dict(out, outcome="booked_previously", end=end, resources=tuple(held), bid=bid,
                                quote=quote, replay=True, confirmed=not self.dry)
                return dict(out, outcome="would_book" if self.dry else "booked", end=end, resources=tuple(held),
                            bid=bid, quote=quote, replay=True, confirmed=not self.dry)
            slot, chosen = self._slot(self._occupancy(entries), svc, start)
            if slot:
                return dict(out, reasons=slot, quote=quote, pending=True)
            planned = [{"entry_id": f"{bid}-{r}", "resource_id": r, "booking_id": bid, "booking_request_id": rid,
                        "client_id": self.p["client_id"], "service_id": q["service_id"], "start": _utc_text(start),
                        "end": _utc_text(end), "status": "pending", "held_at": self.now_text} for r in chosen]
            planned_ids = {e["entry_id"] for e in planned}
            if any(e["entry_id"] in planned_ids for e in entries):
                # an entry id we would write is already someone else's (ours were handled above): never ours
                return dict(out, reasons=["entry_id_collision"], person=True)
            written, result = [], "ok"
            for e in planned:
                result, new = self.write(e, version)
                if result != "ok":
                    break
                version = new
                written.append(e)            # only a write that returned success is ever ours to delete
            if result in ("conflict", "collision"):
                clean, altered, dup = self._cleanup(rid, bid, written, None) if written else (True, False, [])
                extra = (["rollback_failed"] if not clean else []) + (["vendor_altered_entry"] if altered else []) + dup
                if result == "collision":
                    return dict(out, reasons=["entry_id_collision"] + extra, person=True)
                if extra:
                    return dict(out, reasons=["calendar_busy"] + extra, person=True)
                if attempt == 1:
                    continue                      # the calendar moved under us: decide again from a fresh read
                return dict(out, reasons=["calendar_busy"])
            return self._confirm(out, planned, written, chosen, svc, rid, bid, start, end, quote)
        raise AssertionError("unreachable")

    def _ours(self, entries: list, rid: str, bid: str) -> list:
        """This client's entries for this request: its client id AND (the request id or the client-scoped booking id).
        Another client's entry is never ours, whatever request id it carries (AEGIS round 1, H2)."""
        client = self.p["client_id"]
        return [e for e in entries if e["client_id"] == client and (e["booking_request_id"] == rid
                                                                      or e["booking_id"] == bid)]

    def _proven_ours(self, e: dict, rid: str, bid: str, ids: set) -> bool:
        """The full client-scoped predicate: this client's id, this request or booking id, AND an entry id we wrote
        (or, for a replay, would write). Only such an entry is left out of an overlap check; an entry id alone proves
        nothing (AEGIS round 3)."""
        return e["entry_id"] in ids and bool(self._ours([e], rid, bid))

    def _complete(self, mine: list, bid: str) -> bool:
        """``mine`` is one whole booking: one entry per need group of one service the pack knows, every entry with
        this booking id, the entry id ``<booking_id>-<resource>``, and one start and end. Anything less, with an
        entry confirmed, is half a booking (``partial_booking``)."""
        if len({e["service_id"] for e in mine}) != 1 or len({(e["start"], e["end"]) for e in mine}) != 1:
            return False
        svc = self.p["services"].get(mine[0]["service_id"])
        if svc is None:
            return False
        group_of = {r: g for g, members in enumerate(svc["needs"]) for r in members}
        if any(e["booking_id"] != bid or e["resource_id"] not in group_of or e["entry_id"] != f"{bid}-{e['resource_id']}"
               for e in mine):
            return False
        return sorted(group_of[e["resource_id"]] for e in mine) == list(range(len(svc["needs"])))

    def _held(self, entries: list, rid: str, bid: str, written: list) -> list:
        """Ours in a read: the client-scoped entries, plus any entry whose id we wrote successfully in this run, even
        if the vendor changed its client id (AEGIS round 2: such an entry is never silently left behind)."""
        ids = {e["entry_id"] for e in written}
        return [e for e in entries if e["entry_id"] in ids or e in self._ours([e], rid, bid)]

    @staticmethod
    def _altered(entries: list, written: list) -> bool:
        """Some entry we wrote is on the calendar with a field other than its status changed."""
        sent = {e["entry_id"]: dict(e, status=None) for e in written}
        return any(e["entry_id"] in sent and dict(e, status=None) != sent[e["entry_id"]] for e in entries)

    def _cleanup(self, rid: str, bid: str, written: list, seen: Optional[list]) -> tuple[bool, bool, list]:
        """Delete what a read shows is ours: an entry whose write succeeded in this run, shown exactly once, still
        pending, and still carrying this client's id with this request or booking id. ``seen`` is that read, taken
        with no write or confirm since (None: read now; no read, no delete; a read with duplicate ids is a failed
        read). The vendor deletes by entry id, so the "exactly once" rests on that read: an entry another system
        stores under the same id after it is not seen (a disclosed limit). A verifying read then must show nothing
        of ours. Returns (clean, a written entry was altered, the duplicate-id reason if a read failed for it)."""
        if seen is None:
            got = self.read(rid, "before_cleanup")
            if type(got) is str:
                return False, False, _dup(got)
            seen = got[1]
        altered = self._altered(seen, written)
        ids = {e["entry_id"] for e in written}
        times = {}
        for e in seen:
            times[e["entry_id"]] = times.get(e["entry_id"], 0) + 1
        doomed = [e for e in seen if e["entry_id"] in ids and times[e["entry_id"]] == 1 and e["status"] == "pending"
                  and self._ours([e], rid, bid)]
        removed = all([self.delete(rid, e["entry_id"]) for e in sorted(doomed, key=lambda e: e["entry_id"])])
        after = self.read(rid, "verify_rollback")
        clean = removed and type(after) is tuple and not self._held(after[1], rid, bid, written)
        return clean, altered, _dup(after)

    def _overlapped(self, entries: list, planned: list, chosen: list, svc: dict, start: int, end: int, rid: str,
                    bid: str) -> bool:
        ids = {e["entry_id"] for e in planned}
        others = self._occupancy([e for e in entries if not self._proven_ours(e, rid, bid, ids)])
        until = end + svc["buffer"]
        return any(start < b and a < until for r in chosen for a, b in others.get(r, ()))

    def _confirm(self, out, planned, written, chosen, svc, rid, bid, start, end, quote) -> dict:
        """The read-back decides: the entries are confirmed only when exactly the planned ones are there (still
        pending) and nothing overlaps them; "booked" only when a later read shows every one of them confirmed and
        still nothing overlapping them."""
        back = self.read(rid, "read_back")
        if type(back) is str:
            # no read, no delete: a person checks
            return dict(out, reasons=["readback_failed"] + _dup(back), person=True)
        held = self._held(back[1], rid, bid, written)
        altered = self._altered(back[1], written)
        exact = sorted(map(_canonical, held)) == sorted(map(_canonical, planned))
        clash = self._overlapped(back[1], planned, chosen, svc, start, end, rid, bid)
        if not exact or clash:
            clean, _, dup = self._cleanup(rid, bid, written, back[1])
            reasons = ["readback_conflict" if exact else "vendor_write_failed"] + \
                (["vendor_altered_entry"] if altered else []) + ([] if clean else ["rollback_failed"]) + dup
            return dict(out, reasons=reasons, person=True)            # a read-back that is not exact: a person looks
        ids = {e["entry_id"] for e in planned}         # the exact read-back showed every planned entry stored
        for e in planned:
            # AEGIS round 4: every confirm has its own read just before it. Confirm (like delete) acts on every entry
            # with the id given, so the target must be shown exactly once, proven ours, unchanged and still pending.
            now_ = self.read(rid, "before_confirm")
            if type(now_) is str:
                # no read, no confirm and no delete: a person checks
                return dict(out, reasons=["readback_failed"] + _dup(now_), person=True)
            here = [x for x in now_[1] if x["entry_id"] == e["entry_id"]]
            if len(here) != 1 or not self._proven_ours(here[0], rid, bid, ids) or \
                    _canonical(here[0]) != _canonical(e):
                clean, _, dup = self._cleanup(rid, bid, written, now_[1])
                reasons = ["readback_conflict"] + (["vendor_altered_entry"] if self._altered(now_[1], written) else []) \
                    + ([] if clean else ["rollback_failed"]) + dup
                return dict(out, reasons=reasons, person=True)
            if not self.confirm(rid, e["entry_id"]):
                # confirms ran since the read-back: the clean-up reads again first (only pending entries go)
                clean, _, dup = self._cleanup(rid, bid, written, None)
                return dict(out, reasons=["confirm_failed"] + ([] if clean else ["rollback_failed"]) + dup, person=True)
        final = self.read(rid, "confirmed")
        if type(final) is str:
            # confirmed entries are never deleted
            return dict(out, reasons=["readback_failed"] + _dup(final), person=True)
        want = sorted(_canonical(dict(e, status="confirmed")) for e in planned)
        if sorted(map(_canonical, self._held(final[1], rid, bid, written))) != want:
            reasons = ["vendor_altered_entry"] if self._altered(final[1], written) else ["readback_failed"]
            return dict(out, reasons=reasons, person=True)
        if self._overlapped(final[1], planned, chosen, svc, start, end, rid, bid):
            return dict(out, reasons=["readback_conflict"], person=True)   # something landed on ours after the check
        return dict(out, outcome="would_book" if self.dry else "booked", reasons=[], end=end,
                    resources=tuple(chosen), bid=bid, quote=quote, confirmed=not self.dry)

    def alternatives(self, entries: list, svc: dict, start: int) -> tuple:
        busy = self._occupancy(entries)
        found = []
        step = self.p["slot"]
        for k in range(1, ALT_HORIZON_MINUTES // step + 1):
            t = start + k * step
            if len(local_instants(self.zone, t + utc_offset(self.zone, t))) != 1:
                continue                          # a wall time in the repeated hour is not offered (it is ambiguous)
            if not self._slot(busy, svc, t)[0]:
                found.append(_utc_text(t))
                if len(found) == ALT_MAX:
                    break
        return tuple(found)


def _canonical(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def _line(r: dict, run: _Run) -> Optional[str]:
    if run.dry:
        return None
    if r["outcome"] == "take_message":
        return MESSAGE_LINE
    if r["outcome"] == "in_progress":
        return IN_PROGRESS_LINE
    price = f" The price on file is ${r['quote']}." if r["quote"] is not None else ""
    if r["outcome"] in ("booked", "booked_previously"):
        if not r["confirmed"]:
            raise AssertionError("a booked line without a read-back")        # never reached: guarded by decide()
        local = r["start"] + utc_offset(run.zone, r["start"])
        if r["outcome"] == "booked_previously":
            return f"Our records already show a booking for {r['svc_id']} on {_local_text(local)} ({run.zone} time)."
        return f"You are booked for {r['svc_id']} on {_local_text(local)} ({run.zone} time).{price}"
    times = [_local_text(_entry_minute(t) + utc_offset(run.zone, _entry_minute(t))) for t in r["alternatives"]]
    return f"That time is not available. I can offer {', '.join(times)}.{price}"


def _batch(calendar, pack, authority, requests, now, dry: bool) -> BatchResult:
    p = _read_pack(pack)
    now_s = _seconds(now, "now")
    a = _read_authority(authority)
    qs = _read_requests(requests, now_s)
    run = _Run(p, a, now_s, calendar, dry)
    if dry:
        status, version, entries = _vendor_read(calendar)     # the one vendor call a dry run makes
        run._log("read:dry_run", None, None, status)
        # a read with duplicate ids is copied as read, so every request's own read of the copy fails the same way
        run.cal = _FailingCalendar() if status == READ_FAILED else _DryCalendar(version, entries)
    results: dict = {}
    for q in sorted(qs, key=lambda q: (q["received"], q["rid"], q["row"])):
        r = run.decide(q)
        r["svc_id"] = q["service_id"]
        results[q["row"]] = r
    pending = [r for r in results.values() if r["pending"]]
    if pending:
        closing = run.read(None, "alternatives")
        for r in pending:
            alts = run.alternatives(closing[1], r["svc"], r["start"]) if type(closing) is tuple else ()
            r["alternatives"] = alts
            if alts:
                r["outcome"] = "offer_alternatives"
            elif type(closing) is str:
                r["reasons"] = r["reasons"] + ["alternatives_unavailable"] + _dup(closing)
                r["person"] = r["person"] or bool(_dup(closing))
    decisions = []
    for q in qs:
        r = results[q["row"]]
        booked = r["outcome"] in ("booked", "would_book", "booked_previously")
        decisions.append(BookingDecision(
            row=q["row"], booking_request_id=q["rid"], outcome=r["outcome"], reasons=tuple(sorted(set(r["reasons"]))),
            start_utc=None if r["start"] is None else _utc_text(r["start"]),
            end_utc=_utc_text(r["end"]) if booked else None, booked_resources=tuple(r["resources"]) if booked else (),
            booking_id=r["bid"] if booked else None, alternatives=tuple(r["alternatives"]),
            price_quote=r["quote"] if r["outcome"] not in ("take_message", "in_progress") else None,   # no price then
            idempotent_replay=r["replay"],
            needs_person=r["person"], confirmed_by_readback=r["outcome"] in ("booked", "booked_previously") and r["confirmed"],
            caller_line=_line(r, run)))
    return BatchResult(tuple(decisions), tuple(run.evidence))


class _FailingCalendar:
    """The dry run's stand-in when its one read failed: every read fails, so every request takes a message."""

    def read(self) -> dict:
        raise VendorError("the dry run's read failed")

    def write(self, entry: dict, if_version: int) -> int:     # never reached: no read, no write
        raise VendorError("no calendar")

    def confirm(self, entry_id: str) -> int:
        raise VendorError("no calendar")

    def delete(self, entry_id: str) -> None:
        raise VendorError("no calendar")


def plan(calendar: FixtureCalendar, pack: dict, authority: Optional[dict], requests: list, now: str) -> BatchResult:
    """The dry run: one read of the calendar, every request decided on a private copy (``would_book`` instead of
    ``booked``; no vendor faults apply after that read). Writes nothing."""
    cal = _require_fixture(calendar)
    return _batch(cal, pack, authority, requests, now, dry=True)


def execute(calendar: FixtureCalendar, pack: dict, authority: Optional[dict], requests: list, now: str) -> BatchResult:
    """Decide every request, write the bookings, and confirm each one only from its read-back."""
    cal = _require_fixture(calendar)
    return _batch(cal, pack, authority, requests, now, dry=False)
