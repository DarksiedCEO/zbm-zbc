"""RR-F6 booking write-back pool: booking requests against a fixture vendor calendar (test-set spec v0 style).

Each subject row is one batch for one client business: the client's booking pack (time zone, hours, lead time, slot
grid, services with duration, buffer, price and the resources each needs), the tier-0 booking authority on file (or
none), the fixture vendor calendar (its entries, its version and the faults it is told to inject), ``now``, and one
to three booking requests. The answer key has one row per request: booked (and on which resources), offer
alternatives (and which free starts), or take a message, with every reason.

Ground truth is planted: every request is built for a class with an intended outcome and reasons (``INTENT``), and
the generator refuses to emit a batch whose simulated outcome differs from the plan. The details (which resource of
a group, which alternative starts) come from this module's own simulation of the planted calendar.
``f6_bookings_oracle`` re-derives every field independently (its own interval logic, and ``zoneinfo`` for the clock
instead of the fixed DST rule this module uses).

The rules both sides encode (they are the RR-F6 contract; ``services/service-py/src/booking_writeback.py`` states
them in full):
- Times: ``now`` and ``received_at`` are UTC to the second; a request's start is the caller's local wall time
  (``YYYY-MM-DDTHH:MM``) in the pack's zone; calendar entries are UTC to the minute.
- Zones: a fixed table of whole-hour US zones; DST is the US rule in force since 2007 (second Sunday of March 02:00
  local standard time to first Sunday of November 02:00 local daylight time) for the zones that observe it.
- A start in the spring-forward gap or the repeated fall-back hour is not booked (take a message).
- An hours window ``[open, close]`` with ``close <= open`` runs past midnight into the next day. A window bound in
  the gap is the transition instant; in the repeated hour an opening is its later instance and a close its earlier.
- A booking fits when one window holds its whole appointment (start to start + duration; the buffer may run past
  the close), the start is at least the lead time after ``now``, and every need group has a free resource.
- Occupancy of an entry on a resource is ``[start, end + buffer)``: the buffer of the entry's service when the pack
  has it, 0 for a block (no service), the pack's largest buffer for a service the pack does not know.
- Requests in a batch are processed by (received_at, booking_request_id, position); in a group the first free
  resource in the pack's order is taken.
- A read in which two entries share an entry_id is a failed read (``duplicate_entry_ids``, a person checks); confirmed
  entries of ours that are not one whole booking are ``partial_booking`` (AEGIS round 3).
- Every confirm has its own read just before it; that read must show the target entry id exactly once, client-scoped
  ours and identical to the planned entry (still pending), else the confirms stop; any mix of confirmed and pending
  entries of ours on file is ``partial_booking`` with a person, never ``in_progress`` (AEGIS round 4).
"""

from __future__ import annotations

import copy
import hashlib
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal

from . import common
from .common import Stream

POOL_ID = "f6-booking"
SLOT = 15
ALT_HORIZON = 720           # minutes scanned after the requested start for alternatives
ALT_MAX = 3
HOLD_STALE = 300            # seconds: an unconfirmed hold older than this needs a person
CONFIRMED_AT = "2025-12-01T09:00:00Z"   # when the planted, already-confirmed entries were made
EPOCH = datetime(1970, 1, 1)
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# zone -> (standard offset in minutes, observes US DST)
ZONES = {"America/Los_Angeles": (-480, True), "America/Denver": (-420, True), "America/Phoenix": (-420, False),
         "America/Chicago": (-360, True), "America/New_York": (-300, True), "Pacific/Honolulu": (-600, False),
         "America/Anchorage": (-540, True)}
DST_ZONES = tuple(z for z, (_o, d) in ZONES.items() if d)


def _w(*pairs):
    return [list(p) for p in pairs]


TEMPLATES = {
    "dental": {
        "lead": 120,
        "hours": {"mon": _w(("08:00", "12:00"), ("13:00", "17:00")), "tue": _w(("08:00", "12:00"), ("13:00", "17:00")),
                  "wed": _w(("08:00", "12:00"), ("13:00", "17:00")), "thu": _w(("08:00", "12:00"), ("13:00", "17:00")),
                  "fri": _w(("08:00", "12:00"), ("13:00", "17:00")), "sat": _w(("09:00", "13:00")), "sun": []},
        "services": {
            "cleaning": {"duration_minutes": 60, "buffer_minutes": 15, "price": "129",
                         "needs": [["hyg-a", "hyg-b"], ["room-a", "room-b"]]},
            "exam": {"duration_minutes": 45, "buffer_minutes": 15, "price": "89", "needs": [["dr-a"], ["room-a", "room-b"]]},
            "whitening": {"duration_minutes": 90, "buffer_minutes": 30, "price": None, "needs": [["dr-a"], ["room-c"]]},
        },
        "resources": ["hyg-a", "hyg-b", "dr-a", "room-a", "room-b", "room-c"],
    },
    "auto": {
        "lead": 60,
        "hours": {d: _w(("07:00", "18:00")) for d in DAYS[:5]} | {"sat": _w(("08:00", "16:00")), "sun": []},
        "services": {
            "oil_change": {"duration_minutes": 30, "buffer_minutes": 10, "price": "79", "needs": [["bay-a", "bay-b"]]},
            "tire_rotation": {"duration_minutes": 45, "buffer_minutes": 15, "price": "39", "needs": [["bay-a", "bay-b"]]},
            "inspection": {"duration_minutes": 60, "buffer_minutes": 0, "price": "0",
                           "needs": [["bay-c"], ["tech-a", "tech-b"]]},
        },
        "resources": ["bay-a", "bay-b", "bay-c", "tech-a", "tech-b"],
    },
    "lounge": {
        "lead": 30,
        "hours": {d: _w(("18:00", "02:00")) for d in ("sun", "mon", "tue", "wed", "thu")}
        | {"fri": _w(("18:00", "03:00")), "sat": _w(("18:00", "03:00"))},
        "services": {
            "table": {"duration_minutes": 120, "buffer_minutes": 15, "price": "50", "needs": [["table-a", "table-b"]]},
            "private_room": {"duration_minutes": 180, "buffer_minutes": 30, "price": "250",
                             "needs": [["room-p"], ["host-a", "host-b"]]},
            "late_table": {"duration_minutes": 150, "buffer_minutes": 0, "price": None, "needs": [["table-c"]]},
            "bar_seat": {"duration_minutes": 60, "buffer_minutes": 0, "price": "20", "needs": [["seat-a", "seat-b"]]},
        },
        "resources": ["table-a", "table-b", "table-c", "room-p", "host-a", "host-b", "seat-a", "seat-b"],
    },
    "medspa": {
        "lead": 240,
        "hours": {d: _w(("09:00", "19:00")) for d in DAYS[:5]} | {"sat": _w(("10:00", "16:00")), "sun": []},
        "services": {
            "hydrafacial": {"duration_minutes": 60, "buffer_minutes": 15, "price": "199",
                            "needs": [["room-a", "room-b"], ["esth-a", "esth-b"]]},
            "botox_consult": {"duration_minutes": 30, "buffer_minutes": 0, "price": "150", "needs": [["np-a"]]},
            "laser": {"duration_minutes": 45, "buffer_minutes": 15, "price": None, "needs": [["room-l"], ["np-a"]]},
        },
        "resources": ["room-a", "room-b", "esth-a", "esth-b", "np-a", "room-l"],
    },
}


# ------------------------------------------------------------------------------------------------ ids and times
def letters_id(prefix: str, *parts: object) -> str:
    """An opaque id written in the letters a-p only (hex digits mapped to letters), so no id holds a digit run."""
    digest = hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).hexdigest()[:16]
    return prefix + "-" + digest.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))


def booking_id(client_id: str, request_id: str) -> str:
    """The contract's booking id: a pure function of the client and the request id (so a retry finds its own)."""
    return letters_id("bk", client_id, request_id)


def entry_id(bid: str, resource: str) -> str:
    return f"{bid}-{resource}"


def _minutes(dt: datetime) -> int:
    return int((dt - EPOCH).total_seconds()) // 60


def _dt(m: int) -> datetime:
    return EPOCH + timedelta(minutes=m)


def utc_text(m: int) -> str:
    return _dt(m).strftime("%Y-%m-%dT%H:%MZ")


def utc_text_s(sec: int) -> str:
    return (EPOCH + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_text(m: int) -> str:
    return _dt(m).strftime("%Y-%m-%dT%H:%M")


def _nth_sunday(y: int, month: int, n: int) -> date:
    d = date(y, month, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(days=7 * (n - 1))


def spring(y: int) -> date:
    return _nth_sunday(y, 3, 2)


def fall(y: int) -> date:
    return _nth_sunday(y, 11, 1)


def _dst_utc(zone: str, y: int) -> tuple[int, int]:
    std = ZONES[zone][0]
    s = _minutes(datetime.combine(spring(y), datetime.min.time())) + 120 - std
    e = _minutes(datetime.combine(fall(y), datetime.min.time())) + 120 - (std + 60)
    return s, e


def offset(zone: str, utc_m: int) -> int:
    std, dst = ZONES[zone]
    if not dst:
        return std
    s, e = _dst_utc(zone, _dt(utc_m).year)
    return std + 60 if s <= utc_m < e else std


def to_utc(zone: str, local_m: int) -> list[int]:
    """Every UTC minute whose local wall time is ``local_m`` (0, 1 or 2 of them)."""
    std = ZONES[zone][0]
    return sorted({c for c in (local_m - std, local_m - std - 60) if c + offset(zone, c) == local_m})


def bound_utc(zone: str, local_m: int, opening: bool) -> int:
    c = to_utc(zone, local_m)
    if len(c) == 1:
        return c[0]
    if len(c) == 2:
        return c[1] if opening else c[0]
    return _dst_utc(zone, _dt(local_m).year)[0]          # in the spring-forward gap: the transition instant


def local_of(zone: str, utc_m: int) -> int:
    return utc_m + offset(zone, utc_m)


def _hm(text: str) -> int:
    return int(text[:2]) * 60 + int(text[3:])


# ------------------------------------------------------------------------------------------------ the vendor model
class VendorError(Exception):
    pass


class VendorTimeout(Exception):
    pass


class IdTaken(Exception):
    pass


class VersionConflict(Exception):
    pass


class Vendor:
    """The fixture vendor calendar as the generator understands it (the agent has its own implementation)."""

    def __init__(self, v: dict) -> None:
        self.version = v["version"]
        self.entries = copy.deepcopy(v["entries"])
        self.faults = v["faults"]
        self.reads = 0
        self.raced: set = set()
        self.down = False

    def _fault(self, kind: str, rid=None, resource=None):
        for f in self.faults:
            if f["kind"] == kind and f.get("booking_request_id") == rid and f.get("resource_id") == resource:
                return f
        return None

    def read(self) -> tuple[int, list]:
        self.reads += 1
        if self.down or any(f["kind"] == "read_fails" and f["read_number"] == self.reads for f in self.faults):
            raise VendorError("read failed")
        return self.version, copy.deepcopy(self.entries)

    def write(self, entry: dict, if_version: int) -> int:
        rid, res = entry["booking_request_id"], entry["resource_id"]
        race = self._fault("race", rid)
        if race is not None and rid not in self.raced:
            self.raced.add(rid)
            self.entries.append(copy.deepcopy(race["entry"]))
            self.version += 1
        if if_version != self.version:
            raise VersionConflict()
        if any(e["entry_id"] == entry["entry_id"] for e in self.entries):
            raise IdTaken()
        if self._fault("write_error", rid, res):
            raise VendorError("write failed")
        if self._fault("timeout_no_write", rid, res):
            raise VendorTimeout()
        stored = copy.deepcopy(entry)
        if self._fault("corrupt_write", rid, res):
            stored["end"] = utc_text(_minutes(datetime.strptime(stored["end"], "%Y-%m-%dT%H:%MZ")) + SLOT)
        owner = self._fault("client_altered", rid, res)
        if owner is not None:
            stored["client_id"] = owner["client_id"]
        self.entries.append(stored)
        self.version += 1
        mine = self.version
        if self._fault("outage_after_write", rid):
            self.down = True
        foreign = self._fault("foreign_after_write", rid, res)
        if foreign is not None:
            self.entries.append(copy.deepcopy(foreign["entry"]))
            self.version += 1
        if self._fault("timeout_after_write", rid, res):
            raise VendorTimeout()
        return mine

    def confirm(self, eid: str) -> None:
        hit = [e for e in self.entries if e["entry_id"] == eid]
        if self.down or not hit or any(self._fault("confirm_fails", e["booking_request_id"])
                                       or self._fault("confirm_fails", e["booking_request_id"], e["resource_id"])
                                       for e in hit):
            raise VendorError("confirm failed")
        rid = hit[0]["booking_request_id"]
        late = self._fault("foreign_before_confirm", rid)
        if late is not None and ("c", rid) not in self.raced:
            self.raced.add(("c", rid))
            self.entries.append(copy.deepcopy(late["entry"]))
            self.version += 1
        for e in hit:
            e["status"] = "confirmed"
        self.version += 1

    def delete(self, eid: str) -> None:
        if self.down:
            raise VendorError("delete failed")
        for e in self.entries:
            if e["entry_id"] == eid and (e["status"] == "confirmed" or self._fault("delete_fails", e["booking_request_id"])):
                raise VendorError("delete failed")
        before = len(self.entries)
        self.entries = [e for e in self.entries if e["entry_id"] != eid]
        if len(self.entries) != before:
            self.version += 1


# ------------------------------------------------------------------------------------------------ the simulation
AUTH_REASONS = ("authority_missing", "authority_wrong_tier", "authority_wrong_client", "authority_wrong_action",
                "authority_not_yet_granted", "authority_revoked", "authority_granter_unnamed")


def _sec(text: str) -> int:
    return int((datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ") - EPOCH).total_seconds())


def _em(text: str) -> int:
    return _minutes(datetime.strptime(text, "%Y-%m-%dT%H:%MZ"))


_HANGUL_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")


def named(text: str) -> bool:
    """A granter name a person can read: some letter (not a modifier letter) or digit that is not a Hangul filler,
    once format characters, the combining grapheme joiner and variation selectors are set aside."""
    for c in text:
        cat = unicodedata.category(c)
        if cat == "Cf" or c == "\u034f" or "\ufe00" <= c <= "\ufe0f" or "\U000e0100" <= c <= "\U000e01ef":
            continue
        if cat in ("Lu", "Ll", "Lt", "Lo", "Nd", "Nl", "No") and c not in _HANGUL_FILLERS:
            return True
    return False


def authority_reasons(auth, client: str, now_s: int) -> list:
    if auth is None:
        return ["authority_missing"]
    out = []
    if auth["tier"] != 0:
        out.append("authority_wrong_tier")
    if auth["client_id"] != client:
        out.append("authority_wrong_client")
    if auth["action"] != "write_booking":
        out.append("authority_wrong_action")
    if _sec(auth["granted_at"]) > now_s:
        out.append("authority_not_yet_granted")
    if auth["revoked_at"] is not None and _sec(auth["revoked_at"]) <= now_s:
        out.append("authority_revoked")
    if not named(auth["granted_by"]):
        out.append("authority_granter_unnamed")
    return out


DUP = "duplicate_entry_ids"


def sim_read(vendor: Vendor):
    """(version, entries), or None for a read that failed, or DUP for a read holding one entry id twice."""
    try:
        version, entries = vendor.read()
    except VendorError:
        return None
    ids = [e["entry_id"] for e in entries]
    return DUP if len(ids) != len(set(ids)) else (version, entries)


def dup_of(got) -> list:
    return [DUP] if got == DUP else []


class Sim:
    def __init__(self, row: dict) -> None:
        self.row, self.pack = row, row["pack"]
        self.zone = self.pack["time_zone"]
        self.now_s = _sec(row["now"])
        self.max_buf = max(s["buffer_minutes"] for s in self.pack["services"].values())

    def buf(self, sid) -> int:
        if sid is None:
            return 0
        svc = self.pack["services"].get(sid)
        return svc["buffer_minutes"] if svc is not None else self.max_buf

    def fits_hours(self, s: int, dur: int) -> bool:
        day = _dt(local_of(self.zone, s)).date()
        for d in (day - timedelta(days=1), day):
            base = _minutes(datetime.combine(d, datetime.min.time()))
            for o, c in self.pack["hours"][DAYS[d.weekday()]]:
                om, cm = base + _hm(o), base + _hm(c)
                if cm <= om:
                    cm += 1440
                ou, cu = bound_utc(self.zone, om, True), bound_utc(self.zone, cm, False)
                if ou <= s and s + dur <= cu:
                    return True
        return False

    def allocate(self, entries: list, svc: dict, s: int):
        end = s + svc["duration_minutes"] + svc["buffer_minutes"]
        chosen = []
        for group in svc["needs"]:
            for r in group:
                if all(not (e["resource_id"] == r and s < _em(e["end"]) + self.buf(e["service_id"])
                            and _em(e["start"]) < end) for e in entries):
                    chosen.append(r)
                    break
            else:
                return None
        return chosen

    def slot_reasons(self, entries: list, svc: dict, s: int) -> tuple[list, object]:
        out = []
        if not self.fits_hours(s, svc["duration_minutes"]):
            out.append("outside_hours")
        if s * 60 - self.now_s < self.pack["lead_time_minutes"] * 60:
            out.append("lead_time")
        chosen = self.allocate(entries, svc, s)
        if chosen is None:
            out.append("slot_taken")
        return out, chosen

    def alternatives(self, entries: list, svc: dict, s: int) -> list:
        out = []
        for k in range(1, ALT_HORIZON // SLOT + 1):
            t = s + k * SLOT
            if len(to_utc(self.zone, local_of(self.zone, t))) != 1:
                continue                          # never offer a wall time in the repeated hour
            reasons, _ = self.slot_reasons(entries, svc, t)
            if not reasons:
                out.append(utc_text(t))
                if len(out) == ALT_MAX:
                    break
        return out

    def stage_a(self, req: dict) -> tuple[list, object]:
        reasons = list(authority_reasons(self.row["authority"], self.pack["client_id"], self.now_s))
        svc = self.pack["services"].get(req["service_id"])
        if svc is None:
            reasons.append("service_not_in_pack")
        else:
            if req["asks_price"] and svc["price"] is None:
                reasons.append("price_not_in_pack")
            if req["caller_stated_price"] is not None and (
                    svc["price"] is None or Decimal(req["caller_stated_price"]) != Decimal(svc["price"])):
                reasons.append("caller_price_differs_from_pack")
        start = None
        if self.zone not in ZONES:
            reasons.append("unknown_time_zone")
        else:
            local_m = _minutes(datetime.strptime(req["start_local"], "%Y-%m-%dT%H:%M"))
            c = to_utc(self.zone, local_m)
            if not c:
                reasons.append("local_time_nonexistent")
            elif len(c) == 2:
                reasons.append("local_time_ambiguous")
            else:
                start = c[0]
                if local_m % SLOT:
                    reasons.append("off_grid")
        return reasons, start

    def run(self) -> list[dict]:
        reqs = self.row["requests"]
        vendor = Vendor(self.row["vendor"])
        order = sorted(range(len(reqs)), key=lambda i: (reqs[i]["received_at"], reqs[i]["booking_request_id"], i))
        out: dict = {}
        pending = []
        for i in order:
            res, alt = self.one(vendor, reqs[i])
            out[i] = res
            if alt is not None:
                pending.append((i, alt))
        if pending:
            got = sim_read(vendor)
            entries = got[1] if type(got) is tuple else None
            for i, (svc, s) in pending:
                alts = self.alternatives(entries, svc, s) if entries is not None else []
                out[i]["alternatives"] = alts
                out[i]["outcome"] = "offer_alternatives" if alts else "take_message"
                if not alts:
                    out[i]["price_quote"] = None         # a message is taken: no price is stated
                if entries is None:
                    out[i]["reasons"] = sorted(out[i]["reasons"] + ["alternatives_unavailable"] + dup_of(got))
                    out[i]["needs_person"] = out[i]["needs_person"] or bool(dup_of(got))
        rows = []
        for i, req in enumerate(reqs):
            r = out[i]
            rows.append({"scenario_id": self.row["scenario_id"], "row": i, "booking_request_id": req["booking_request_id"],
                         **r})
        return rows

    def _result(self, outcome, reasons=(), start=None, resources=(), bid=None, price=None, replay=False,
                person=False) -> dict:
        return {"outcome": outcome, "reasons": sorted(set(reasons)), "start_utc": None if start is None else utc_text(start),
                "booked_resources": list(resources), "booking_id": bid, "alternatives": [], "price_quote": price,
                "idempotent_replay": replay, "needs_person": person}

    def one(self, vendor: Vendor, req: dict):
        reasons, s = self.stage_a(req)
        if reasons:
            return self._result("take_message", reasons, s), None
        svc = self.pack["services"][req["service_id"]]
        price = svc["price"] if req["asks_price"] else None
        rid, client = req["booking_request_id"], self.pack["client_id"]
        bid = booking_id(client, rid)
        e_end = s + svc["duration_minutes"]
        for attempt in (1, 2):
            got = sim_read(vendor)
            if type(got) is not tuple:
                return self._result("take_message", ["calendar_unreadable"] + dup_of(got), s,
                                    person=got == DUP), None
            version, entries = got
            mine = self.ours(entries, rid, bid)
            if mine:
                if any(e["status"] == "confirmed" for e in mine) and \
                        (not self._whole(mine, bid) or any(e["status"] == "pending" for e in mine)):
                    return self._result("take_message", ["partial_booking"], s, person=True), None
                waiting = [e for e in mine if e["status"] != "confirmed"]
                if waiting:
                    stale = any(not 0 <= self.now_s - _sec(e["held_at"]) <= HOLD_STALE for e in waiting)
                    return self._result("in_progress", ["booking_in_progress"], s, person=stale), None
                if self._replay_matches(mine, svc, s, e_end, bid, client):
                    res = [e["resource_id"] for e in self._group_sorted(mine, svc)]
                    ids = {entry_id(bid, r) for r in res}
                    if any(o["resource_id"] == r and not self.proven(o, rid, bid, ids)
                           and s < _em(o["end"]) + self.buf(o["service_id"])
                           and _em(o["start"]) < e_end + svc["buffer_minutes"] for r in res for o in entries):
                        return self._result("take_message", ["readback_conflict"], s, person=True), None
                    if s * 60 <= self.now_s or not self.fits_hours(s, svc["duration_minutes"]):
                        return self._result("booked_previously", (), s, res, bid, price, replay=True), None
                    return self._result("booked", (), s, res, bid, price, replay=True), None
                return self._result("take_message", ["request_id_conflict"], s), None
            slot, chosen = self.slot_reasons(entries, svc, s)
            if slot:
                r = self._result("pending", slot, s, price=price)
                return r, (svc, s)
            planned = [{"entry_id": entry_id(bid, r), "resource_id": r, "booking_id": bid, "booking_request_id": rid,
                        "client_id": client, "service_id": req["service_id"], "start": utc_text(s),
                        "end": utc_text(e_end), "status": "pending", "held_at": self.row["now"]} for r in chosen]
            pids = {e["entry_id"] for e in planned}
            if any(e["entry_id"] in pids for e in entries):
                return self._result("take_message", ["entry_id_collision"], s, person=True), None
            written, stop = [], None
            for e in planned:
                try:
                    version = vendor.write(e, version)
                    written.append(e)
                except VersionConflict:
                    stop = "conflict"
                    break
                except IdTaken:
                    stop = "collision"
                    break
                except (VendorError, VendorTimeout):
                    break                   # stop writing: the read-back decides what happened
            if stop:
                clean, changed, dup = self._undo(vendor, written, rid, bid, None) if written else (True, False, [])
                more = ([] if clean else ["rollback_failed"]) + (["vendor_altered_entry"] if changed else []) + dup
                if stop == "collision":
                    return self._result("take_message", ["entry_id_collision"] + more, s, person=True), None
                if more:
                    return self._result("take_message", ["calendar_busy"] + more, s, person=True), None
                if attempt == 1:
                    continue
                return self._result("take_message", ["calendar_busy"], s), None
            got = sim_read(vendor)
            if type(got) is not tuple:
                return self._result("take_message", ["readback_failed"] + dup_of(got), s, person=True), None
            back = got[1]
            held = self.held(back, rid, bid, written)
            changed = self.changed(back, written)
            exact = sorted(map(_key, held)) == sorted(map(_key, planned))
            if exact and not self.clash(back, planned, svc, rid, bid):
                wrote_ids = {w["entry_id"] for w in planned}     # the exact read-back showed them all stored
                for e in planned:
                    got = sim_read(vendor)                  # every confirm has its own read just before it
                    if type(got) is not tuple:
                        return self._result("take_message", ["readback_failed"] + dup_of(got), s, person=True), None
                    same_id = [x for x in got[1] if x["entry_id"] == e["entry_id"]]
                    if len(same_id) != 1 or not self.proven(same_id[0], rid, bid, wrote_ids) \
                            or _key(same_id[0]) != _key(e):
                        clean, _c, dup = self._undo(vendor, written, rid, bid, got[1])
                        why = ["readback_conflict"] + (["vendor_altered_entry"] if self.changed(got[1], written) else [])
                        return self._result("take_message", why + ([] if clean else ["rollback_failed"]) + dup, s,
                                            person=True), None
                    try:
                        vendor.confirm(e["entry_id"])
                    except VendorError:
                        clean, _c, dup = self._undo(vendor, written, rid, bid, None)     # read again after confirms
                        return self._result("take_message", ["confirm_failed"] + ([] if clean else ["rollback_failed"])
                                            + dup, s, person=True), None
                got = sim_read(vendor)
                if type(got) is not tuple:
                    return self._result("take_message", ["readback_failed"] + dup_of(got), s, person=True), None
                final = got[1]
                if sorted(map(_key, self.held(final, rid, bid, written))) != sorted(_key(dict(e, status="confirmed"))
                                                                                  for e in planned):
                    why = "vendor_altered_entry" if self.changed(final, written) else "readback_failed"
                    return self._result("take_message", [why], s, person=True), None
                if self.clash(final, planned, svc, rid, bid):
                    return self._result("take_message", ["readback_conflict"], s, person=True), None
                return self._result("booked", (), s, chosen, bid, price), None
            why = ["readback_conflict" if exact else "vendor_write_failed"] + (["vendor_altered_entry"] if changed else [])
            clean, _c, dup = self._undo(vendor, written, rid, bid, back)
            return self._result("take_message", why + ([] if clean else ["rollback_failed"]) + dup, s, person=True), None
        raise AssertionError("unreachable")

    def ours(self, entries: list, rid: str, bid: str) -> list:
        """This client's entries for the request (client id and request id, or client id and booking id)."""
        return [e for e in entries if e["client_id"] == self.pack["client_id"]
                and (e["booking_request_id"] == rid or e["booking_id"] == bid)]

    def held(self, entries: list, rid: str, bid: str, written: list) -> list:
        """Ours in a read: client-scoped matches, plus any entry whose id we wrote successfully in this run."""
        ids = {e["entry_id"] for e in written}
        mine = {e["entry_id"] for e in self.ours(entries, rid, bid)}
        return [e for e in entries if e["entry_id"] in ids or e["entry_id"] in mine]

    @staticmethod
    def changed(entries: list, written: list) -> bool:
        sent = {e["entry_id"]: _key(dict(e, status="-")) for e in written}
        return any(e["entry_id"] in sent and _key(dict(e, status="-")) != sent[e["entry_id"]] for e in entries)

    def proven(self, e: dict, rid: str, bid: str, ids: set) -> bool:
        """Left out of an overlap check only when client-scoped ours AND under an entry id we wrote or would write."""
        return e["entry_id"] in ids and bool(self.ours([e], rid, bid))

    def _whole(self, mine: list, bid: str) -> bool:
        """One whole booking: one service of the pack, one start and end, this booking id, one entry per need group."""
        first = mine[0]
        svc = self.pack["services"].get(first["service_id"])
        if svc is None:
            return False
        groups = []
        for e in mine:
            if (e["service_id"], e["start"], e["end"], e["booking_id"]) != (first["service_id"], first["start"],
                                                                           first["end"], bid):
                return False
            if e["entry_id"] != entry_id(bid, e["resource_id"]):
                return False
            g = [k for k, grp in enumerate(svc["needs"]) if e["resource_id"] in grp]
            if not g:
                return False
            groups.append(g[0])
        return sorted(groups) == list(range(len(svc["needs"])))

    def clash(self, entries: list, planned: list, svc: dict, rid: str, bid: str) -> bool:
        ids = {p["entry_id"] for p in planned}
        return any(o["resource_id"] == p["resource_id"] and not self.proven(o, rid, bid, ids)
                   and _em(p["start"]) < _em(o["end"]) + self.buf(o["service_id"])
                   and _em(o["start"]) < _em(p["end"]) + svc["buffer_minutes"]
                   for p in planned for o in entries)

    def _undo(self, vendor: Vendor, written: list, rid: str, bid: str, seen) -> tuple[bool, bool, list]:
        """Delete only what a read shows as ours: written successfully in this run, shown once, pending,
        client-scoped. A read with one id twice is a failed read."""
        if seen is None:
            got = sim_read(vendor)
            if type(got) is not tuple:
                return False, False, dup_of(got)
            seen = got[1]
        changed = self.changed(seen, written)
        ids = {e["entry_id"] for e in written}
        mine = {e["entry_id"] for e in self.ours(seen, rid, bid)}
        clean = True
        for e in sorted(seen, key=lambda x: x["entry_id"]):
            if e["entry_id"] in ids and e["entry_id"] in mine and e["status"] == "pending" \
                    and sum(1 for x in seen if x["entry_id"] == e["entry_id"]) == 1:
                try:
                    vendor.delete(e["entry_id"])
                except VendorError:
                    clean = False
        got = sim_read(vendor)
        if type(got) is not tuple or self.held(got[1], rid, bid, written):
            clean = False
        return clean, changed, dup_of(got)

    @staticmethod
    def _group_sorted(mine, svc):
        idx = {r: g for g, grp in enumerate(svc["needs"]) for r in grp}
        return sorted(mine, key=lambda e: idx.get(e["resource_id"], 99))

    def _replay_matches(self, mine, svc, s, e_end, bid, client) -> bool:
        groups = []
        for e in mine:
            if (e["booking_id"], e["client_id"], e["start"], e["end"]) != (bid, client, utc_text(s), utc_text(e_end)):
                return False
            if e["entry_id"] != entry_id(bid, e["resource_id"]):
                return False
            if e["service_id"] not in self.pack["services"] or self.pack["services"][e["service_id"]] is not svc:
                return False
            g = [k for k, grp in enumerate(svc["needs"]) if e["resource_id"] in grp]
            if not g:
                return False
            groups.append(g[0])
        return sorted(groups) == list(range(len(svc["needs"])))


def _key(e: dict) -> tuple:
    return (e["entry_id"], e["resource_id"], e["booking_id"], e["booking_request_id"], e["client_id"],
            e["service_id"], e["start"], e["end"], e["status"], e["held_at"])


# ------------------------------------------------------------------------------------------------ planting
CLASSES = (
    ("clean", 40), ("multi_resource", 20), ("buffer", 30), ("hours", 30), ("lead_time", 16), ("overnight", 12),
    ("dst", 20), ("service_not_in_pack", 15), ("price", 20), ("authority", 20), ("duplicate_id", 10),
    ("concurrent", 12), ("vendor_fault", 30), ("stale_read", 12), ("off_grid", 5), ("unknown_zone", 5),
    ("readback_conflict", 3), ("in_progress", 12), ("booked_previously", 8), ("cross_client_id", 10),
    ("confirm_fault", 6), ("id_collision", 6), ("late_overlap", 6), ("vendor_altered", 4),
    ("duplicate_read", 12), ("partial_confirm", 9), ("confirm_twin", 6),
)


class Ctx:
    """One batch under construction."""

    def __init__(self, seed: str, uid: int, variant: int, s: Stream, template: str, zone: str) -> None:
        self.seed, self.uid, self.variant, self.s, self.template, self.zone = seed, uid, variant, s, template, zone
        t = TEMPLATES[template]
        self.client = common.opaque_id("client", seed, POOL_ID, uid)
        self.other = common.opaque_id("client", seed, POOL_ID, "foreign", uid)     # another client of the vendor
        self.pack = {"client_id": self.client, "time_zone": zone, "slot_minutes": SLOT, "lead_time_minutes": t["lead"],
                     "hours": copy.deepcopy(t["hours"]), "services": copy.deepcopy(t["services"]),
                     "resources": list(t["resources"])}
        self.authority = {"authority_id": letters_id("auth", seed, uid), "client_id": self.client, "tier": 0,
                          "action": "write_booking", "granted_by": "Owner (fixture)", "granted_at": "2025-06-01T09:00:00Z",
                          "revoked_at": None}
        self.entries: list = []
        self.faults: list = []
        self.requests: list = []
        self.intent: list = []
        self.now_s: int | None = None

    def rid(self, k: int) -> str:
        return letters_id("breq", self.seed, POOL_ID, self.uid, k)

    def block(self, resource: str, start: int, end: int, service=None, client=None, rid=None, bid=None,
              status: str = "confirmed", held_at: str = CONFIRMED_AT) -> None:
        k = len(self.entries)
        eid = entry_id(bid, resource) if bid else letters_id("ent", self.seed, self.uid, k)
        self.entries.append({"entry_id": eid, "resource_id": resource, "booking_id": bid or letters_id("bk", self.seed,
                                                                                                         self.uid, "x", k),
                             "booking_request_id": rid, "client_id": client or self.other, "service_id": service,
                             "start": utc_text(start), "end": utc_text(end), "status": status, "held_at": held_at})

    def request(self, service: str, local_m: int, received_s: int, *, intent: tuple, k=None, asks_price=False,
                stated=None, rid=None) -> str:
        rid = rid or self.rid(len(self.requests) if k is None else k)
        self.requests.append({"booking_request_id": rid, "received_at": utc_text_s(received_s), "service_id": service,
                              "start_local": local_text(local_m), "asks_price": asks_price, "caller_stated_price": stated})
        self.intent.append(intent)
        return rid

    def row(self) -> dict:
        order = self.s.child("order").shuffled(range(len(self.requests)))
        self.requests = [self.requests[i] for i in order]
        self.intent = [self.intent[i] for i in order]
        return {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID,
                "scenario_id": letters_id("fsix", self.seed, POOL_ID, self.uid), "now": utc_text_s(self.now_s),
                "pack": self.pack, "authority": self.authority,
                "vendor": {"version": 1 + self.s.below(40), "entries": self.s.child("entries").shuffled(self.entries),
                           "faults": self.faults},
                "requests": self.requests}


def _pick_date(s: Stream, weekdays: tuple, avoid_dst: bool = True) -> date:
    while True:
        d = date(2026, 1, 5) + timedelta(days=s.below(700))
        if d.weekday() not in weekdays:
            continue
        if avoid_dst and any(abs((d - x(y)).days) <= 2 for y in (d.year,) for x in (spring, fall)):
            continue
        return d


def _lm(d: date, hm: str) -> int:
    return _minutes(datetime.combine(d, datetime.min.time())) + _hm(hm)


def _start_utc(ctx: Ctx, local_m: int) -> int:
    c = to_utc(ctx.zone, local_m)
    assert len(c) == 1
    return c[0]


def _set_now(ctx: Ctx, earliest_start_utc: int, slack_lo: int = 30, slack_hi: int = 4000) -> int:
    """now = the earliest start minus the lead time minus some slack (minutes), plus some seconds."""
    lead = ctx.pack["lead_time_minutes"]
    ctx.now_s = (earliest_start_utc - lead - ctx.s.between(slack_lo, slack_hi)) * 60 - ctx.s.below(60)
    return ctx.now_s


def _received(ctx: Ctx, k: int = 0) -> int:
    return ctx.now_s - 600 + 7 * k - ctx.s.below(5)


def _zone(s: Stream) -> str:
    return s.pick(tuple(ZONES))


OPEN_DAYS = {"dental": (0, 1, 2, 3, 4, 5), "auto": (0, 1, 2, 3, 4, 5), "medspa": (0, 1, 2, 3, 4, 5),
             "lounge": (0, 1, 2, 3, 4, 5, 6)}


def _daytime_slot(ctx: Ctx, d: date, svc: dict) -> int:
    """A local start inside one of the day's windows with room for the appointment."""
    windows = ctx.pack["hours"][DAYS[d.weekday()]]
    o, c = ctx.s.pick(windows)
    lo, hi = _hm(o), _hm(c) + (1440 if _hm(c) <= _hm(o) else 0) - svc["duration_minutes"]
    return _lm(d, "00:00") + lo + SLOT * ctx.s.below((hi - lo) // SLOT + 1)


def b_clean(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, OPEN_DAYS[ctx.template][:6])
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    for g in svc["needs"]:                       # noise: the same resources busy on other days
        if s.chance(1, 2):
            day = s.pick((-1, 1, 2))
            ctx.block(s.pick(g), st + day * 1440, st + day * 1440 + 60)
    asks = svc["price"] is not None and s.chance(1, 3)
    ctx.request(sid, lm, _received(ctx), intent=("booked", ()), asks_price=asks)


def b_multi(ctx: Ctx) -> None:
    s = ctx.s
    sid = {"dental": "cleaning", "medspa": "hydrafacial", "auto": "inspection"}[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, OPEN_DAYS[ctx.template][:5])
    first = ctx.pack["hours"][DAYS[d.weekday()]][0][0]
    lm = _lm(d, first) + SLOT * s.below(3)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    variant = ctx.variant % 5
    g1, g2 = svc["needs"]
    if variant == 0:                       # the first choice of a two-resource group is busy: the second is taken
        ctx.block((g1 if len(g1) > 1 else g2)[0], st, st + 30)
        intent = ("booked", ())
    elif variant == 1:
        ctx.block(g2[-1] if len(g2) > 1 else g2[0], st - 120, st - 60)
        ctx.block(g2[0], st + 15, st + 45)
        intent = ("booked", ())
    elif variant == 2:
        for r in g1:
            ctx.block(r, st, st + 15)
        intent = ("offer_alternatives", ("slot_taken",))
    elif variant == 3:
        for r in g2:
            ctx.block(r, st - 15, st + 15)
        intent = ("offer_alternatives", ("slot_taken",))
    else:
        intent = ("booked", ())
    ctx.request(sid, lm, _received(ctx), intent=intent)


def b_buffer(ctx: Ctx) -> None:
    """On the line and one slot past it, for an existing entry's buffer and for the new booking's own."""
    s = ctx.s
    sid = {"dental": "whitening", "medspa": "laser", "auto": "tire_rotation"}[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, OPEN_DAYS[ctx.template][:5])
    wopen, wclose = ctx.pack["hours"][DAYS[d.weekday()]][-1]
    variant = ctx.variant % 6
    res = [g[0] for g in svc["needs"]]
    ebuf = svc["buffer_minutes"]                   # the existing entry is the same service: its buffer applies
    if variant in (0, 1, 2, 5):
        e_start = _lm(d, wopen)
        e_end_l = e_start + svc["duration_minutes"]
        e_s = _start_utc(ctx, e_start)
        e_e = e_s + svc["duration_minutes"]
        for r in res:
            ctx.block(r, e_s, e_e, service=None if variant == 5 else sid)
            if ctx.template == "auto":
                ctx.block("bay-b", e_s, e_e, service=None if variant == 5 else sid)
        gap = {0: 0, 1: -(-ebuf // SLOT) * SLOT, 2: (ebuf // SLOT) * SLOT - (SLOT if ebuf % SLOT == 0 else 0),
               5: 0}[variant]
        lm = e_end_l + gap
        booked = variant in (1, 5)
    else:
        lm = _lm(d, wopen)
        st = _start_utc(ctx, lm)
        nxt = st + svc["duration_minutes"] + svc["buffer_minutes"] + (0 if variant == 3 else -SLOT)
        for r in res:
            ctx.block(r, nxt, nxt + 30, service=None)
            if ctx.template == "auto":
                ctx.block("bay-b", nxt, nxt + 30)
        booked = variant == 3
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    intent = ("booked", ()) if booked else ("offer_alternatives", ("slot_taken",))
    ctx.request(sid, lm, _received(ctx), intent=intent)


def b_hours(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    dur = svc["duration_minutes"]
    variant = ctx.variant % 7
    if variant == 5:                              # a closed day
        d = _pick_date(s, (6,))
        lm = _lm(d, "10:00")
        intent = ("not_booked", ("outside_hours",))
    else:
        d = _pick_date(s, (0, 1, 2, 3, 4))
        ws = ctx.pack["hours"][DAYS[d.weekday()]]
        o, c = ws[0][0], ws[-1][1]
        if variant == 0:
            lm, intent = _lm(d, o), ("booked", ())
        elif variant == 1:
            lm, intent = _lm(d, o) - SLOT, ("offer_alternatives", ("outside_hours",))
        elif variant == 2:
            lm, intent = _lm(d, c) - dur, ("booked", ())
        elif variant == 3:
            lm, intent = _lm(d, c) - dur + SLOT, ("not_booked", ("outside_hours",))
        elif variant == 4:
            if len(ws) > 1:                       # across the lunch closure
                lm, intent = _lm(d, ws[0][1]) - SLOT, ("offer_alternatives", ("outside_hours",))
            else:
                lm, intent = _lm(d, c), ("not_booked", ("outside_hours",))
        else:
            lm, intent = _lm(d, c) + 60, ("not_booked", ("outside_hours",))
    st = _start_utc(ctx, lm)
    _set_now(ctx, st, 200, 3000)
    ctx.request(sid, lm, _received(ctx), intent=intent)


def b_lead(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, OPEN_DAYS[ctx.template][:5], avoid_dst=False)
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    lead = ctx.pack["lead_time_minutes"] * 60
    variant = ctx.variant % 4
    ctx.now_s = st * 60 - lead + {0: 0, 1: 60, 2: 1, 3: -60}[variant]
    intent = ("booked", ()) if variant in (0, 3) else ("not_booked", ("lead_time",))
    ctx.request(sid, lm, ctx.now_s - s.below(30), intent=intent)


def b_overnight(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 6
    # (local weekday of the start, start, service, intent)
    plan = {0: (6, "23:30", "table", ("booked", ())),        # Saturday night window, closes 03:00 Sunday
            1: (0, "01:00", "table", ("not_booked", ("outside_hours",))),     # Sunday's window closed at 02:00
            2: (1, "00:00", "table", ("booked", ())),       # Monday night window ends exactly at 02:00
            3: (2, "17:00", "table", ("not_booked", ("outside_hours",))),
            4: (6, "00:30", "table", ("booked", ())),       # early Sunday belongs to Saturday's window (03:00)
            5: (5, "23:45", "private_room", ("booked", ()))}[variant]
    wd, hm, sid, intent = plan
    d = _pick_date(s, (wd,))
    lm = _lm(d, hm)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st, 40, 2000)
    ctx.request(sid, lm, _received(ctx), intent=intent)


def b_dst(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 10
    y = s.pick((2026, 2027))
    f, sp = fall(y), spring(y)
    if variant == 0:      # fall back: the 180-minute room fits only because the clock repeats an hour
        lm, sid, intent = _lm(f, "00:30"), "private_room", ("booked", ())
    elif variant == 1:    # spring forward: 120 minutes from 00:30 ends 03:30 on the wall, past the 03:00 close
        lm, sid, intent = _lm(sp, "00:30"), "table", ("not_booked", ("outside_hours",))
    elif variant == 2:
        lm, sid, intent = _lm(sp, "02:30"), "table", ("take_message", ("local_time_nonexistent",))
    elif variant == 3:
        lm, sid, intent = _lm(f, "01:30"), "table", ("take_message", ("local_time_ambiguous",))
    elif variant == 4:    # spring: 00:15 + 120 elapsed ends 03:15 on the wall
        lm, sid, intent = _lm(sp, "00:15"), "table", ("not_booked", ("outside_hours",))
    elif variant == 5:    # spring: 00:00 + 120 elapsed ends exactly at the 03:00 close
        lm, sid, intent = _lm(sp, "00:00"), "table", ("booked", ())
    elif variant == 6:    # fall: 00:45 + 150 elapsed ends 02:15 standard, before 03:00
        lm, sid, intent = _lm(f, "00:45"), "late_table", ("booked", ())
    else:
        lm, sid, intent = None, None, None
    if variant <= 6:
        ctx.zone = ctx.pack["time_zone"] = s.pick(DST_ZONES)
        if variant in (2, 3):
            ctx.now_s = (_lm(sp if variant == 2 else f, "00:00") - ZONES[ctx.zone][0] - 600) * 60
        else:
            _set_now(ctx, _start_utc(ctx, lm), 40, 600)
        ctx.request(sid, lm, _received(ctx), intent=intent)
        return
    if variant in (7, 8):  # no DST in Phoenix or Honolulu: 01:30 (fall) and 02:00 (spring) are single instants
        ctx.zone = ctx.pack["time_zone"] = s.pick(("America/Phoenix", "Pacific/Honolulu"))
        lm = _lm(f, "01:30") if variant == 7 else _lm(sp, "02:00")
        _set_now(ctx, _start_utc(ctx, lm), 40, 600)
        ctx.request("bar_seat", lm, _received(ctx), intent=("booked", ()))
        return
    # variant 9: a summer daytime start exactly at the lead time (a fixed standard offset would be an hour off)
    ctx.zone = ctx.pack["time_zone"] = s.pick(DST_ZONES)
    lm = _lm(date(y, 7, 4), "19:00")
    st = _start_utc(ctx, lm)
    ctx.now_s = (st - ctx.pack["lead_time_minutes"]) * 60
    ctx.request("table", lm, ctx.now_s - 30, intent=("booked", ()))


def b_unknown_service(ctx: Ctx) -> None:
    s = ctx.s
    real = s.pick(tuple(ctx.pack["services"]))
    other = [x for t, v in TEMPLATES.items() if t != ctx.template for x in v["services"] if x not in ctx.pack["services"]]
    fake = {0: s.pick(other), 1: real.capitalize(), 2: real + " ", 3: real.replace("a", "á", 1) if "a" in real
            else real + "ñ", 4: ""}[ctx.variant % 5]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    svc = ctx.pack["services"][real]
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    ctx.request(fake, lm, _received(ctx), asks_price=s.chance(1, 2),
                intent=("take_message", ("service_not_in_pack",)))


def b_price(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 5
    priced = [k for k, v in ctx.pack["services"].items() if v["price"] is not None]
    unpriced = [k for k, v in ctx.pack["services"].items() if v["price"] is None] or priced
    sid = s.pick(unpriced if variant in (1, 4) else priced)
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    if variant == 0:
        ctx.request(sid, lm, _received(ctx), asks_price=True, intent=("booked", ()))
    elif variant == 1:
        ctx.request(sid, lm, _received(ctx), asks_price=True, intent=("take_message", ("price_not_in_pack",)))
    elif variant == 2:
        ctx.request(sid, lm, _received(ctx), asks_price=s.chance(1, 2), stated=svc["price"] + ".00",
                    intent=("booked", ()))
    elif variant == 3:
        wrong = str(int(svc["price"]) + s.pick((-20, -10, 5, 30)) if int(svc["price"]) > 20 else 25)
        ctx.request(sid, lm, _received(ctx), stated=wrong, intent=("take_message", ("caller_price_differs_from_pack",)))
    else:
        ctx.request(sid, lm, _received(ctx), asks_price=True, stated="99",
                    intent=("take_message", ("caller_price_differs_from_pack", "price_not_in_pack")))


def b_authority(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    a = ctx.authority
    variant = ctx.variant % 10
    now_text = utc_text_s(ctx.now_s)
    reasons: tuple = ()
    if variant == 0:
        ctx.authority = None
        reasons = ("authority_missing",)
    elif variant == 1:
        a["tier"] = 1
        reasons = ("authority_wrong_tier",)
    elif variant == 2:
        a["client_id"] = common.opaque_id("client", ctx.seed, POOL_ID, "other", ctx.uid)
        reasons = ("authority_wrong_client",)
    elif variant == 3:
        a["action"] = "read_calendar"
        reasons = ("authority_wrong_action",)
    elif variant == 4:
        a["revoked_at"] = utc_text_s(ctx.now_s - 3600)
        reasons = ("authority_revoked",)
    elif variant == 5:
        a["granted_at"] = utc_text_s(ctx.now_s + 60)
        reasons = ("authority_not_yet_granted",)
    elif variant == 6:
        a["granted_by"] = "  - "
        reasons = ("authority_granter_unnamed",)
    elif variant == 7:                  # revoked later than now: still on file
        a["revoked_at"] = utc_text_s(ctx.now_s + 86400)
    elif variant == 8:                  # granted at exactly now: on file
        a["granted_at"] = now_text
    else:                               # revoked exactly at now: gone
        a["revoked_at"] = now_text
        reasons = ("authority_revoked",)
    intent = ("take_message", reasons) if reasons else ("booked", ())
    ctx.request(sid, lm, _received(ctx), intent=intent)


def b_duplicate(ctx: Ctx) -> None:
    s = ctx.s
    sid = {"dental": "cleaning", "medspa": "hydrafacial", "auto": "inspection"}[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    variant = ctx.variant % 5
    rid = ctx.rid(0)
    bid = booking_id(ctx.client, rid)
    end = st + svc["duration_minutes"]
    if variant == 0:                    # a retry of a booking the vendor already holds in full
        for g in svc["needs"]:
            ctx.block(g[-1], st, end, service=sid, client=ctx.client, rid=rid, bid=bid)
        ctx.request(sid, lm, _received(ctx), rid=rid, intent=("booked", ()))
    elif variant == 1:                  # a whole booking under the id is on file for another time
        for g in svc["needs"]:
            ctx.block(g[0], st + 1440, end + 1440, service=sid, client=ctx.client, rid=rid, bid=bid)
        ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("request_id_conflict",)))
    elif variant == 2:                  # the same request twice in one batch: one write, both booked
        ctx.request(sid, lm, _received(ctx, 0), rid=rid, intent=("booked", ()))
        ctx.request(sid, lm, _received(ctx, 1) + 20, rid=rid, intent=("booked", ()))
    elif variant == 3:                  # the same id twice in one batch with different times
        ctx.request(sid, lm, _received(ctx, 0), rid=rid, intent=("booked", ()))
        ctx.request(sid, lm + 60, _received(ctx, 1) + 20, rid=rid, intent=("take_message", ("request_id_conflict",)))
    else:                               # half a booking on file, confirmed: a person checks (AEGIS round 3)
        ctx.block(svc["needs"][0][0], st, end, service=sid, client=ctx.client, rid=rid, bid=bid)
        ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("partial_booking",)))


def b_concurrent(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 4
    sid = {"dental": "exam", "medspa": "botox_consult", "auto": "oil_change"}[ctx.template]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    ws = ctx.pack["hours"][DAYS[d.weekday()]][0]
    lm = _lm(d, ws[0]) + 60
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    if ctx.template == "auto" and variant != 3:
        ctx.block("bay-b", st - 60, st + 120)        # one bay left
    base = _received(ctx)
    ids = [ctx.rid(k) for k in range(3)]
    if variant == 0:                  # the earlier call wins even when its id sorts later
        a, b = sorted(ids[:2])
        ctx.request(sid, lm, base + 5, rid=a, intent=("offer_alternatives", ("slot_taken",)))
        ctx.request(sid, lm, base, rid=b, intent=("booked", ()))
    elif variant == 1:                # the same second: the lower id wins
        a, b = sorted(ids[:2])
        ctx.request(sid, lm, base, rid=b, intent=("offer_alternatives", ("slot_taken",)))
        ctx.request(sid, lm, base, rid=a, intent=("booked", ()))
    elif variant == 2:                # three for one slot
        a, b, c = sorted(ids)
        ctx.request(sid, lm, base, rid=c, intent=("offer_alternatives", ("slot_taken",)))
        ctx.request(sid, lm, base + 3, rid=a, intent=("offer_alternatives", ("slot_taken",)))
        ctx.request(sid, lm, base, rid=b, intent=("booked", ()))
    else:                             # not a fault: two free resources, both booked (auto: two bays)
        if ctx.template == "dental":
            sid = "cleaning"
        elif ctx.template == "medspa":
            sid = "hydrafacial"
        ctx.request(sid, lm, base, rid=ids[0], intent=("booked", ()))
        ctx.request(sid, lm, base + 1, rid=ids[1], intent=("booked", ()))


def b_fault(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 10
    multi = {"dental": "cleaning", "medspa": "hydrafacial", "auto": "inspection"}[ctx.template]
    single = {"dental": "exam", "medspa": "botox_consult", "auto": "oil_change"}[ctx.template]
    sid = multi if variant in (1, 3, 6) else single
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    rid = ctx.rid(0)
    g0 = svc["needs"][0][0]
    last = svc["needs"][-1][0]
    f = {0: [{"kind": "write_error", "resource_id": g0}],
         1: [{"kind": "write_error", "resource_id": last}],
         2: [{"kind": "timeout_after_write", "resource_id": last}],
         3: [{"kind": "timeout_after_write", "resource_id": g0}],
         4: [{"kind": "timeout_no_write", "resource_id": g0}],
         5: [{"kind": "corrupt_write", "resource_id": g0}],
         6: [{"kind": "write_error", "resource_id": last}, {"kind": "delete_fails"}],
         7: [{"kind": "outage_after_write"}],
         8: [{"kind": "read_fails", "read_number": 1}],
         9: [{"kind": "read_fails", "read_number": 2}]}[variant]
    intent = {0: ("take_message", ("vendor_write_failed",)), 1: ("take_message", ("vendor_write_failed",)),
              2: ("booked", ()), 3: ("take_message", ("rollback_failed", "vendor_write_failed")),
              4: ("take_message", ("vendor_write_failed",)),
              5: ("take_message", ("vendor_altered_entry", "vendor_write_failed")),
              6: ("take_message", ("rollback_failed", "vendor_write_failed")),
              7: ("take_message", ("readback_failed",)), 8: ("take_message", ("calendar_unreadable",)),
              9: ("take_message", ("readback_failed",))}[variant]
    for x in f:
        if x["kind"] != "read_fails":
            x["booking_request_id"] = rid
        x.setdefault("resource_id", None)
        if x["kind"] == "read_fails":
            x["booking_request_id"] = None
    ctx.faults.extend(f)
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_stale(ctx: Ctx) -> None:
    """The calendar changes between our read and our write (another system books): the write is refused by
    version, the batch re-reads and decides again."""
    s = ctx.s
    variant = ctx.variant % 3
    sid = {"dental": "exam", "medspa": "botox_consult", "auto": "oil_change"}[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _lm(d, ctx.pack["hours"][DAYS[d.weekday()]][0][0]) + 30
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    g = svc["needs"][0]
    if variant == 0:                       # the foreign booking takes our slot: offer alternatives
        if ctx.template == "auto":
            ctx.block("bay-b", st - 60, st + 180)
        target, when, intent = g[0], st, ("offer_alternatives", ("slot_taken",))
    elif variant == 1:                     # elsewhere in the calendar: book on the second try
        target, when, intent = g[0], st + 1440 * 2, ("booked", ())
    else:                                  # the first-choice resource is taken, a second one is free
        target, when, intent = (g[0], st, ("booked", ())) if len(g) > 1 else (g[0], st + 2880, ("booked", ()))
    race = {"entry_id": letters_id("ent", ctx.seed, ctx.uid, "race"), "resource_id": target,
            "booking_id": letters_id("bk", ctx.seed, ctx.uid, "race"), "booking_request_id": None,
            "client_id": ctx.other, "service_id": None, "start": utc_text(when - 15), "end": utc_text(when + 45),
            "status": "confirmed", "held_at": CONFIRMED_AT}
    ctx.faults.append({"kind": "race", "booking_request_id": rid, "resource_id": None, "entry": race})
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_off_grid(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc) + s.pick((5, 10, 7, 1))
    _set_now(ctx, _start_utc(ctx, lm))
    ctx.request(sid, lm, _received(ctx), intent=("take_message", ("off_grid",)))


def b_unknown_zone(ctx: Ctx) -> None:
    s = ctx.s
    sid = s.pick(tuple(ctx.pack["services"]))
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    ctx.pack["time_zone"] = ("America/Los_Angles", "UTC", "US/Pacific", "Europe/London", "America/Phoenix ")[ctx.variant % 5]
    ctx.request(sid, lm, _received(ctx), intent=("take_message", ("unknown_time_zone",)))


def b_readback_conflict(ctx: Ctx) -> None:
    s = ctx.s
    sid = {"dental": "exam", "medspa": "botox_consult", "auto": "oil_change"}[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    r = svc["needs"][-1][0]                # after our last write, so no conditional write of ours sees it first
    foreign = {"entry_id": letters_id("ent", ctx.seed, ctx.uid, "late"), "resource_id": r,
               "booking_id": letters_id("bk", ctx.seed, ctx.uid, "late"), "booking_request_id": None,
               "client_id": ctx.other, "service_id": None, "start": utc_text(st), "end": utc_text(st + 30),
               "status": "confirmed", "held_at": CONFIRMED_AT}
    ctx.faults.append({"kind": "foreign_after_write", "booking_request_id": rid, "resource_id": r, "entry": foreign})
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("readback_conflict",)))


MULTI = {"dental": "cleaning", "medspa": "hydrafacial", "auto": "inspection"}
SINGLE = {"dental": "exam", "medspa": "botox_consult", "auto": "oil_change"}


def b_in_progress(ctx: Ctx) -> None:
    """Our own entries are on file but not all confirmed: another run holds them. Never "booked" from that; a hold
    older than the stale limit (or dated after now) also needs a person."""
    s = ctx.s
    sid = MULTI[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    bid = booking_id(ctx.client, rid)
    variant = ctx.variant % 6
    age = {0: 0, 1: HOLD_STALE, 2: HOLD_STALE + 1, 3: 3600, 4: -60, 5: 0}[variant]
    groups = svc["needs"] if variant != 3 else svc["needs"][:1]          # a half-written hold is in progress too
    for k, g in enumerate(groups):
        status = "confirmed" if variant == 5 and k == 0 else "pending"     # half confirmed: half a booking
        ctx.block(g[0], st, st + svc["duration_minutes"], service=sid, client=ctx.client, rid=rid, bid=bid,
                  status=status, held_at=utc_text_s(ctx.now_s - age))
    # a mix of confirmed and pending entries of ours is never "in progress" (AEGIS round 4): a person checks
    intent = ("take_message", ("partial_booking",)) if variant == 5 else ("in_progress", ("booking_in_progress",))
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_booked_previously(ctx: Ctx) -> None:
    """A confirmed booking for this request is on file but its slot is past, or now outside hours: it is reported
    as an existing booking, never as a fresh "you are booked"."""
    s = ctx.s
    sid = SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    variant = ctx.variant % 4
    windows = ctx.pack["hours"][DAYS[d.weekday()]]
    if variant == 1:                              # the hours changed: the booked start is now before opening
        lm = _lm(d, windows[0][0]) - 60
    else:
        lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    rid = ctx.rid(0)
    bid = booking_id(ctx.client, rid)
    for g in svc["needs"]:
        ctx.block(g[0], st, st + svc["duration_minutes"], service=sid, client=ctx.client, rid=rid, bid=bid)
    if variant in (0, 2):                         # the slot is in the past (2: it starts exactly now)
        ctx.now_s = st * 60 + (3600 if variant == 0 else 0)
        intent = ("booked_previously", ())
    else:                                         # 1: before opening; 3 (not a fault): ahead and inside hours
        _set_now(ctx, st)
        intent = ("booked_previously", ()) if variant == 1 else ("booked", ())
    ctx.request(sid, lm, ctx.now_s - 30, rid=rid, intent=intent)


def b_cross_client(ctx: Ctx) -> None:
    """Another client's entry carries the same request id (ids are unique only per client). It is never our replay,
    never our hold, never our conflict and never deleted by our rollback; it occupies its resource like any entry."""
    s = ctx.s
    variant = ctx.variant % 5
    sid = MULTI[ctx.template] if variant == 1 else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc) if variant != 4 else _lm(d, ctx.pack["hours"][DAYS[d.weekday()]][0][0]) + 30
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    other_bid = booking_id(ctx.other, rid)
    spare = [r for r in ctx.pack["resources"] if all(r not in g for g in svc["needs"])][0]
    if variant in (0, 1, 3):                      # elsewhere on the calendar, same request id
        ctx.block(spare, st + 1440, st + 1500, service=None, client=ctx.other, rid=rid, bid=other_bid)
    if variant == 1:                              # our second write fails: the rollback must spare theirs
        ctx.faults.append({"kind": "write_error", "booking_request_id": rid, "resource_id": svc["needs"][-1][0]})
        intent = ("take_message", ("vendor_write_failed",))
    elif variant == 2:                            # theirs is pending under our request id: not our hold
        ctx.block(spare, st + 1440, st + 1500, service=None, client=ctx.other, rid=rid, bid=other_bid,
                  status="pending", held_at=utc_text_s(ctx.now_s - 30))
        intent = ("booked", ())
    elif variant == 3:                            # theirs is written right after ours, on another resource
        late = {"entry_id": letters_id("ent", ctx.seed, ctx.uid, "twin"), "resource_id": spare, "booking_id": other_bid,
                "booking_request_id": rid, "client_id": ctx.other, "service_id": None, "start": utc_text(st + 2880),
                "end": utc_text(st + 2940), "status": "confirmed", "held_at": CONFIRMED_AT}
        ctx.faults.append({"kind": "foreign_after_write", "booking_request_id": rid,
                           "resource_id": svc["needs"][-1][0], "entry": late})
        intent = ("booked", ())
    elif variant == 4:                            # theirs overlaps our slot: it occupies the resource
        if ctx.template == "auto":
            ctx.block("bay-b", st - 60, st + 120)
        ctx.block(svc["needs"][0][0], st, st + 30, service=None, client=ctx.other, rid=rid, bid=other_bid)
        intent = ("offer_alternatives", ("slot_taken",))
    else:
        intent = ("booked", ())
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_confirm_fault(ctx: Ctx) -> None:
    s = ctx.s
    variant = ctx.variant % 3
    sid = MULTI[ctx.template] if variant == 1 else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    rid = ctx.rid(0)
    if variant in (0, 1):                         # confirming fails: still pending, so it is removed
        ctx.faults.append({"kind": "confirm_fails", "booking_request_id": rid, "resource_id": None})
        intent = ("take_message", ("confirm_failed",))
    else:                                         # confirmed, but the read that would show it fails: kept, a person checks
        # reads: the pre-read, the read-back, the read before the one confirm, then the final read (the 4th)
        ctx.faults.append({"kind": "read_fails", "read_number": 4, "booking_request_id": None, "resource_id": None})
        intent = ("take_message", ("readback_failed",))
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_id_collision(ctx: Ctx) -> None:
    """Another client's entry already carries an entry id we would write. It is never ours: nothing is written,
    nothing deleted, a person checks (AEGIS round 2)."""
    s = ctx.s
    variant = ctx.variant % 3
    sid = MULTI[ctx.template] if variant == 1 else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    target = svc["needs"][-1][0]
    eid = entry_id(booking_id(ctx.client, rid), target)
    spare = [r for r in ctx.pack["resources"] if all(r not in g for g in svc["needs"])][0]
    taken = {"entry_id": eid, "resource_id": spare, "booking_id": letters_id("bk", ctx.seed, ctx.uid, "taken"),
             "booking_request_id": letters_id("breq", ctx.seed, ctx.uid, "theirs"), "client_id": ctx.other,
             "service_id": None, "start": utc_text(st + 2880), "end": utc_text(st + 2940), "status": "pending",
             "held_at": utc_text_s(ctx.now_s - 20)}
    if variant == 2:                              # it arrives between our read and our write: refused, then seen
        ctx.faults.append({"kind": "race", "booking_request_id": rid, "resource_id": None, "entry": taken})
    else:
        ctx.entries.append(taken)
        if variant == 0:                          # the Inquisitor's probe: and the read-back would fail
            ctx.faults.append({"kind": "read_fails", "read_number": 2, "booking_request_id": None, "resource_id": None})
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("entry_id_collision",)))


def b_late_overlap(ctx: Ctx) -> None:
    """Another system stores an entry after our exact read-back, just before we confirm. On our resource and time:
    never "booked" (the final read re-checks overlaps); elsewhere: booked (not a fault)."""
    s = ctx.s
    variant = ctx.variant % 3
    sid = MULTI[ctx.template] if variant == 2 else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    when = st + (1440 * 3 if variant == 1 else 15)
    late = {"entry_id": letters_id("ent", ctx.seed, ctx.uid, "late"), "resource_id": svc["needs"][0][0],
            "booking_id": letters_id("bk", ctx.seed, ctx.uid, "late"), "booking_request_id": None,
            "client_id": ctx.other, "service_id": None, "start": utc_text(when), "end": utc_text(when + 30),
            "status": "pending", "held_at": utc_text_s(ctx.now_s)}
    ctx.faults.append({"kind": "foreign_before_confirm", "booking_request_id": rid, "resource_id": None, "entry": late})
    intent = ("booked", ()) if variant == 1 else ("take_message", ("readback_conflict",))
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_vendor_altered(ctx: Ctx) -> None:
    """The vendor stores our entry under another client id. It stays ours (we wrote that id) but no longer looks it:
    never deleted on that evidence, never silently left either (AEGIS round 2)."""
    s = ctx.s
    variant = ctx.variant % 2
    sid = MULTI[ctx.template] if variant == 1 else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    rid = ctx.rid(0)
    ctx.faults.append({"kind": "client_altered", "booking_request_id": rid, "resource_id": svc["needs"][0][0],
                       "client_id": ctx.other})
    ctx.request(sid, lm, _received(ctx), rid=rid,
                intent=("take_message", ("rollback_failed", "vendor_altered_entry", "vendor_write_failed")))


def _foreign(ctx: Ctx, eid: str, resource: str, start: int, minutes: int = 60, status: str = "confirmed") -> dict:
    """Another client's entry (another system wrote it), under the entry id given."""
    return {"entry_id": eid, "resource_id": resource, "booking_id": letters_id("bk", ctx.seed, ctx.uid, eid, start),
            "booking_request_id": None, "client_id": ctx.other, "service_id": None, "start": utc_text(start),
            "end": utc_text(start + minutes), "status": status, "held_at": CONFIRMED_AT}


def b_duplicate_read(ctx: Ctx) -> None:
    """Two entries of one read share an entry_id (a vendor bug or a sync error): that read failed. Nothing is
    written, deleted or confirmed from it, it never supports "booked", and a person checks (AEGIS round 3). One
    variant per read point: the pre-read, the read-back, the final read, a replay read, a clean-up read and the
    closing read."""
    s = ctx.s
    variant = ctx.variant % 6
    sid = MULTI[ctx.template] if variant in (4, 5) else SINGLE[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    bid = booking_id(ctx.client, rid)
    spare = [r for r in ctx.pack["resources"] if all(r not in g for g in svc["needs"])][0]
    twin_id = letters_id("ent", ctx.seed, ctx.uid, "twin")
    if variant == 0:                              # the pre-read: two foreign entries elsewhere share one id
        ctx.entries += [_foreign(ctx, twin_id, spare, st + 2880), _foreign(ctx, twin_id, spare, st + 4320)]
        intent = ("take_message", ("calendar_unreadable", "duplicate_entry_ids"))
    elif variant == 1:                            # the read-back: a twin of our last entry id, stored right after it
        last = svc["needs"][-1][0]
        ctx.faults.append({"kind": "foreign_after_write", "booking_request_id": rid, "resource_id": last,
                           "entry": _foreign(ctx, entry_id(bid, last), spare, st + 2880, status="pending")})
        intent = ("take_message", ("duplicate_entry_ids", "readback_failed"))
    elif variant == 2:                            # the final read: a twin of a foreign id lands before our confirm
        ctx.entries.append(_foreign(ctx, twin_id, spare, st + 2880))
        ctx.faults.append({"kind": "foreign_before_confirm", "booking_request_id": rid, "resource_id": None,
                           "entry": _foreign(ctx, twin_id, spare, st + 4320, status="pending")})
        intent = ("take_message", ("duplicate_entry_ids", "readback_failed"))
    elif variant == 3:                            # a replay read: our whole booking, and a twin of its id over it
        for g in svc["needs"]:
            ctx.block(g[0], st, st + svc["duration_minutes"], service=sid, client=ctx.client, rid=rid, bid=bid)
        first = svc["needs"][0][0]
        ctx.entries.append(_foreign(ctx, entry_id(bid, first), first, st, svc["duration_minutes"]))
        intent = ("take_message", ("calendar_unreadable", "duplicate_entry_ids"))
    elif variant == 4:                            # a clean-up read: the twin also moves the version, so our second
        first = svc["needs"][0][0]                # write conflicts and the clean-up's read holds the twin
        ctx.faults.append({"kind": "foreign_after_write", "booking_request_id": rid, "resource_id": first,
                           "entry": _foreign(ctx, entry_id(bid, first), spare, st + 2880, status="pending")})
        intent = ("take_message", ("calendar_busy", "duplicate_entry_ids", "rollback_failed"))
    else:                                         # the closing read: A waits for alternatives, B's write brings a twin
        single = SINGLE[ctx.template]
        for r in ctx.pack["services"][single]["needs"][0]:
            ctx.block(r, st, st + ctx.pack["services"][single]["duration_minutes"])
        theirs = ctx.entries[0]["entry_id"]
        ctx.request(single, lm, _received(ctx, 0), k=0,
                    intent=("take_message", ("alternatives_unavailable", "duplicate_entry_ids", "slot_taken")))
        rid_b = ctx.rid(1)
        ctx.faults.append({"kind": "foreign_after_write", "booking_request_id": rid_b,
                           "resource_id": svc["needs"][-1][0], "entry": _foreign(ctx, theirs, spare, st + 2880)})
        ctx.request(sid, lm, _received(ctx, 1), rid=rid_b, intent=("take_message", ("duplicate_entry_ids",
                                                                                     "readback_failed")))
        return
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=intent)


def b_partial_confirm(ctx: Ctx) -> None:
    """A per-resource confirm fault on a two-resource booking. On the second resource: the first entry is
    confirmed and stays (never deleted), so the run reports a failed clean-up, and a retry of the request finds
    half a booking: ``partial_booking`` with a person, never a replay or a fresh write (AEGIS round 3). On the
    first resource: nothing is confirmed, both holds are removed. On the second resource with every delete failing
    too: the first entry confirmed and the second still pending; the retry finds that mix: ``partial_booking`` with
    a person, never ``in_progress`` (AEGIS round 4)."""
    s = ctx.s
    variant = ctx.variant % 3
    sid = MULTI[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    _set_now(ctx, _start_utc(ctx, lm))
    rid = ctx.rid(0)
    on = svc["needs"][0][0] if variant == 1 else svc["needs"][-1][0]
    ctx.faults.append({"kind": "confirm_fails", "booking_request_id": rid, "resource_id": on})
    if variant == 2:
        ctx.faults.append({"kind": "delete_fails", "booking_request_id": rid, "resource_id": None})
    if variant in (0, 2):
        ctx.request(sid, lm, _received(ctx, 0), rid=rid, intent=("take_message", ("confirm_failed", "rollback_failed")))
        ctx.request(sid, lm, _received(ctx, 1) + 20, rid=rid, intent=("take_message", ("partial_booking",)))
    else:
        ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("confirm_failed",)))


def b_confirm_twin(ctx: Ctx) -> None:
    """A two-resource booking whose read-back is exact and clean. Another system stores an entry under one of our
    entry ids during the first confirm, so it is on file before the second. The read before the second confirm
    holds two entries under one id: a failed read. The confirms stop (the twin is never confirmed by us), nothing
    is deleted, never "booked", and a person checks (AEGIS round 4). Variants: a pending twin of our second entry
    id elsewhere (the Inquisitor's probe), a confirmed twin of it on our second resource over our slot, and a
    pending twin of our first (just confirmed) entry id elsewhere."""
    s = ctx.s
    variant = ctx.variant % 3
    sid = MULTI[ctx.template]
    svc = ctx.pack["services"][sid]
    d = _pick_date(s, (0, 1, 2, 3, 4))
    lm = _daytime_slot(ctx, d, svc)
    st = _start_utc(ctx, lm)
    _set_now(ctx, st)
    rid = ctx.rid(0)
    bid = booking_id(ctx.client, rid)
    spare = [r for r in ctx.pack["resources"] if all(r not in g for g in svc["needs"])][0]
    first, last = svc["needs"][0][0], svc["needs"][-1][0]
    if variant == 0:
        twin = _foreign(ctx, entry_id(bid, last), spare, st + 2880, status="pending")
    elif variant == 1:
        twin = _foreign(ctx, entry_id(bid, last), last, st, svc["duration_minutes"])
    else:
        twin = _foreign(ctx, entry_id(bid, first), spare, st + 2880, status="pending")
    twin["held_at"] = utc_text_s(ctx.now_s)
    ctx.faults.append({"kind": "foreign_before_confirm", "booking_request_id": rid, "resource_id": None, "entry": twin})
    ctx.request(sid, lm, _received(ctx), rid=rid, intent=("take_message", ("duplicate_entry_ids", "readback_failed")))


BUILDERS = {"confirm_twin": b_confirm_twin, "duplicate_read": b_duplicate_read, "partial_confirm": b_partial_confirm, "id_collision": b_id_collision, "late_overlap": b_late_overlap, "vendor_altered": b_vendor_altered,
            "in_progress": b_in_progress, "booked_previously": b_booked_previously, "cross_client_id": b_cross_client,
            "confirm_fault": b_confirm_fault, "clean": b_clean, "multi_resource": b_multi, "buffer": b_buffer, "hours": b_hours, "lead_time": b_lead,
            "overnight": b_overnight, "dst": b_dst, "service_not_in_pack": b_unknown_service, "price": b_price,
            "authority": b_authority, "duplicate_id": b_duplicate, "concurrent": b_concurrent, "vendor_fault": b_fault,
            "stale_read": b_stale, "off_grid": b_off_grid, "unknown_zone": b_unknown_zone,
            "readback_conflict": b_readback_conflict}
DAYTIME = ("dental", "auto", "medspa")


def _check_intent(rows: list, intent: list, cls: str) -> None:
    for r, (want, reasons) in zip(rows, intent):
        got = r["outcome"]
        ok = (got == want or (want == "not_booked" and got in ("offer_alternatives", "take_message"))) \
            and tuple(r["reasons"]) == tuple(sorted(reasons))
        if not ok:
            raise AssertionError(f"{cls}: planted {want} {reasons}, simulated {got} {r['reasons']}")


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    subject, key = [], []
    plan = [(cls, i) for cls, count in CLASSES for i in range(count)]
    for uid, (cls, variant) in enumerate(root.child("order").shuffled(plan)):
        s = root.child(f"b{uid}")
        if cls in ("overnight", "dst"):
            template = "lounge"
        elif cls == "price":
            template = s.pick(("dental", "lounge", "medspa"))
        elif cls in ("clean", "service_not_in_pack", "authority", "lead_time", "off_grid", "unknown_zone"):
            template = s.pick(tuple(TEMPLATES))
        else:
            template = s.pick(DAYTIME)
        ctx = Ctx(seed, uid, variant, s, template, _zone(s.child("zone")))
        BUILDERS[cls](ctx)
        row = ctx.row()
        rows = Sim(row).run()
        _check_intent(rows, ctx.intent, cls)
        for r in rows:
            r["class"] = cls
        subject.append(row)
        key.extend(rows)
    return subject, key
