"""Independent re-derivation of the RR-F6 answers from each batch's pack, authority, vendor calendar and requests.

It shares nothing with the generator beyond ``common``: the clock comes from ``zoneinfo`` (the system tz database,
read through aware datetimes and ``fold``) rather than the generator's fixed DST rule, occupancy is computed on
aware datetimes, and the fixture vendor's behaviour (conditional writes, injected faults) is replayed by its own
event loop. Every field of every answer row is rebuilt except ``class`` (a label, bounded to the known classes).
"""

from __future__ import annotations

import copy
import hashlib
import unicodedata
from datetime import datetime, timedelta, timezone
from collections import Counter
from decimal import Decimal
from zoneinfo import ZoneInfo

from . import common

UTC = timezone.utc
TABLE = frozenset({"America/Los_Angeles", "America/Denver", "America/Phoenix", "America/Chicago", "America/New_York",
                   "Pacific/Honolulu", "America/Anchorage"})
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CLASSES = frozenset({"clean", "multi_resource", "buffer", "hours", "lead_time", "overnight", "dst",
                     "service_not_in_pack", "price", "authority", "duplicate_id", "concurrent", "vendor_fault",
                     "stale_read", "off_grid", "unknown_zone", "readback_conflict", "in_progress",
                     "booked_previously", "cross_client_id", "confirm_fault", "id_collision", "late_overlap",
                     "vendor_altered", "duplicate_read", "partial_confirm", "confirm_twin"})
FIELDS = ("scenario_id", "row", "booking_request_id", "outcome", "reasons", "start_utc", "booked_resources", "booking_id",
          "alternatives", "price_quote", "idempotent_replay", "needs_person")


def _t(text: str) -> datetime:
    fmt = "%Y-%m-%dT%H:%M:%SZ" if len(text) == 20 else "%Y-%m-%dT%H:%MZ"
    return datetime.strptime(text, fmt).replace(tzinfo=UTC)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _bid(client: str, rid: str) -> str:
    h = hashlib.sha256(f"{client}|{rid}".encode("utf-8")).hexdigest()[:16]
    return "bk-" + "".join("abcdefghijklmnop"["0123456789abcdef".index(c)] for c in h)


def readable_name(name: str) -> bool:
    """At least one character a person reads as part of a name. Only these general categories count: upper, lower and
    title-case letters, other letters, and decimal, letter and other numbers. Modifier letters (Lm: U+30FC, U+0640)
    do not, nor do the four Hangul filler letters, which render blank."""
    blank = {0x115F, 0x1160, 0x3164, 0xFFA0}
    return any(unicodedata.category(ch) in {"Lu", "Ll", "Lt", "Lo", "Nd", "Nl", "No"} and ord(ch) not in blank
               for ch in name)


def instants(zone: ZoneInfo, wall: datetime) -> list:
    """The UTC instants that show ``wall`` (naive) on the zone's clock, earliest first."""
    out = set()
    for fold in (0, 1):
        u = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if u.astimezone(zone).replace(tzinfo=None) == wall:
            out.add(u)
    return sorted(out)


def bound(zone: ZoneInfo, wall: datetime, opening: bool) -> datetime:
    got = instants(zone, wall)
    if len(got) == 2:
        return got[1] if opening else got[0]
    if got:
        return got[0]
    lo = wall.replace(tzinfo=zone, fold=1).astimezone(UTC)      # inside a gap: find the instant the offset changes
    hi = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
    lo, hi = min(lo, hi), max(lo, hi)
    probe = lo
    first = probe.astimezone(zone).utcoffset()
    while probe <= hi:
        if probe.astimezone(zone).utcoffset() != first:
            return probe
        probe += timedelta(minutes=1)
    raise AssertionError("no transition found inside a gap")


class World:
    def __init__(self, batch: dict) -> None:
        self.b = batch
        self.pack = batch["pack"]
        self.zone = ZoneInfo(self.pack["time_zone"]) if self.pack["time_zone"] in TABLE else None
        self.now = _t(batch["now"])
        v = batch["vendor"]
        self.cal = copy.deepcopy(v["entries"])
        self.ver = v["version"]
        self.faults = v["faults"]
        self.nreads = 0
        self.raced: set = set()
        self.outage = False
        self.top_buffer = max(x["buffer_minutes"] for x in self.pack["services"].values())

    # --- the vendor
    def _f(self, kind, rid=None, res=None):
        return next((f for f in self.faults if f["kind"] == kind and f["booking_request_id"] == rid
                     and f["resource_id"] == res), None)

    def read(self):
        """(version, entries); None when the read fails; "twin" when one entry id appears twice in it (AEGIS round 3:
        such a read is a failed read and a person must look)."""
        self.nreads += 1
        bad = self.outage or any(f["kind"] == "read_fails" and f["read_number"] == self.nreads for f in self.faults)
        if bad:
            return None
        seen = Counter(e["entry_id"] for e in self.cal)
        if seen and max(seen.values()) > 1:
            return "twin"
        return self.ver, copy.deepcopy(self.cal)

    def write(self, e, if_ver):
        rid, res = e["booking_request_id"], e["resource_id"]
        r = self._f("race", rid)
        if r and rid not in self.raced:
            self.raced.add(rid)
            self.cal.append(copy.deepcopy(r["entry"]))
            self.ver += 1
        if if_ver != self.ver:
            return "conflict", None
        if e["entry_id"] in {x["entry_id"] for x in self.cal}:
            return "taken", None
        if self._f("write_error", rid, res) or self._f("timeout_no_write", rid, res):
            return "error", None
        put = dict(e)
        if self._f("corrupt_write", rid, res):
            put["end"] = _fmt(_t(put["end"]) + timedelta(minutes=15))
        rewrite = self._f("client_altered", rid, res)
        if rewrite:
            put["client_id"] = rewrite["client_id"]
        self.cal.append(put)
        self.ver += 1
        mine = self.ver
        if self._f("outage_after_write", rid):
            self.outage = True
        late = self._f("foreign_after_write", rid, res)
        if late:
            self.cal.append(copy.deepcopy(late["entry"]))
            self.ver += 1
        return ("error", None) if self._f("timeout_after_write", rid, res) else ("ok", mine)

    def confirm(self, eid) -> bool:
        hit = [e for e in self.cal if e["entry_id"] == eid]
        if self.outage or not hit:
            return False
        if any(self._f("confirm_fails", e["booking_request_id"], None) or
               self._f("confirm_fails", e["booking_request_id"], e["resource_id"]) for e in hit):
            return False
        intruder = self._f("foreign_before_confirm", hit[0]["booking_request_id"])
        if intruder and ("before-confirm", hit[0]["booking_request_id"]) not in self.raced:
            self.raced.add(("before-confirm", hit[0]["booking_request_id"]))
            self.cal.append(copy.deepcopy(intruder["entry"]))
            self.ver += 1
        for e in hit:
            e["status"] = "confirmed"
        self.ver += 1
        return True

    def delete(self, eid) -> bool:
        if self.outage:
            return False
        hit = [e for e in self.cal if e["entry_id"] == eid]
        if any(e["status"] == "confirmed" or self._f("delete_fails", e["booking_request_id"]) for e in hit):
            return False                     # a confirmed entry is never removed
        if hit:
            self.cal = [e for e in self.cal if e["entry_id"] != eid]
            self.ver += 1
        return True

    # --- the rules
    def buffer_of(self, sid) -> timedelta:
        if sid is None:
            return timedelta(0)
        known = self.pack["services"].get(sid)
        return timedelta(minutes=known["buffer_minutes"] if known else self.top_buffer)

    def busy(self, entries, resource, start, until) -> bool:
        return any(e["resource_id"] == resource and _t(e["start"]) < until
                   and start < _t(e["end"]) + self.buffer_of(e["service_id"]) for e in entries)

    def open_at(self, start: datetime, minutes: int) -> bool:
        stop = start + timedelta(minutes=minutes)
        day = start.astimezone(self.zone).date()
        for d in (day - timedelta(days=1), day):
            for o, c in self.pack["hours"][WEEK[d.weekday()]]:
                ow = datetime(d.year, d.month, d.day, int(o[:2]), int(o[3:]))
                cw = datetime(d.year, d.month, d.day, int(c[:2]), int(c[3:]))
                if cw <= ow:
                    cw += timedelta(days=1)
                if bound(self.zone, ow, True) <= start and stop <= bound(self.zone, cw, False):
                    return True
        return False

    def judge(self, entries, svc, start):
        why = []
        if not self.open_at(start, svc["duration_minutes"]):
            why.append("outside_hours")
        if start - self.now < timedelta(minutes=self.pack["lead_time_minutes"]):
            why.append("lead_time")
        until = start + timedelta(minutes=svc["duration_minutes"] + svc["buffer_minutes"])
        picks = []
        for group in svc["needs"]:
            free = [r for r in group if not self.busy(entries, r, start, until)]
            if not free:
                why.append("slot_taken")
                picks = None
                break
            picks.append(free[0])
        return why, picks

    def request_problems(self, q):
        why = []
        a = self.b["authority"]
        if a is None:
            why.append("authority_missing")
        else:
            why += [name for name, bad in (
                ("authority_wrong_tier", a["tier"] != 0), ("authority_wrong_client", a["client_id"] != self.pack["client_id"]),
                ("authority_wrong_action", a["action"] != "write_booking"),
                ("authority_not_yet_granted", _t(a["granted_at"]) > self.now),
                ("authority_revoked", a["revoked_at"] is not None and _t(a["revoked_at"]) <= self.now),
                ("authority_granter_unnamed", not readable_name(a["granted_by"]))) if bad]
        svc = self.pack["services"].get(q["service_id"])
        if svc is None:
            why.append("service_not_in_pack")
        else:
            if q["asks_price"] and svc["price"] is None:
                why.append("price_not_in_pack")
            said = q["caller_stated_price"]
            if said is not None and (svc["price"] is None or Decimal(said) != Decimal(svc["price"])):
                why.append("caller_price_differs_from_pack")
        start = None
        if self.zone is None:
            why.append("unknown_time_zone")
        else:
            wall = datetime.strptime(q["start_local"], "%Y-%m-%dT%H:%M")
            got = instants(self.zone, wall)
            if not got:
                why.append("local_time_nonexistent")
            elif len(got) > 1:
                why.append("local_time_ambiguous")
            else:
                start = got[0]
                if wall.minute % self.pack["slot_minutes"]:
                    why.append("off_grid")
        return why, start, svc

    def answer(self, q):
        """(row fields, (svc, start) when alternatives are still to be found)."""
        why, start, svc = self.request_problems(q)
        base = {"outcome": "take_message", "reasons": sorted(set(why)),
                "start_utc": _fmt(start) if start else None, "booked_resources": [], "booking_id": None,
                "alternatives": [], "price_quote": None, "idempotent_replay": False, "needs_person": False}
        if why:
            return base, None
        rid, client = q["booking_request_id"], self.pack["client_id"]
        bid = _bid(client, rid)
        stop = start + timedelta(minutes=svc["duration_minutes"])
        quote = svc["price"] if q["asks_price"] else None
        tries = 0
        while True:
            tries += 1
            got = self.read()
            if got is None:
                return dict(base, reasons=["calendar_unreadable"]), None
            if got == "twin":
                return dict(base, reasons=["calendar_unreadable", "duplicate_entry_ids"], needs_person=True), None
            ver, entries = got
            prior = [e for e in entries if self.is_ours(e, rid, bid)]
            statuses = {e["status"] for e in prior}
            if "confirmed" in statuses and ("pending" in statuses or not self.whole_booking(prior, bid)):
                return dict(base, reasons=["partial_booking"], needs_person=True), None
            if prior and any(e["status"] == "pending" for e in prior):
                age_ok = all(timedelta(0) <= self.now - _t(e["held_at"]) <= timedelta(seconds=300)
                             for e in prior if e["status"] == "pending")
                return dict(base, outcome="in_progress", reasons=["booking_in_progress"], needs_person=not age_ok), None
            if prior:
                gi = {r: k for k, grp in enumerate(svc["needs"]) for r in grp}
                good = all(e["booking_id"] == bid and e["client_id"] == client and e["service_id"] == q["service_id"]
                           and _t(e["start"]) == start and _t(e["end"]) == stop and e["resource_id"] in gi
                           and e["entry_id"] == f"{bid}-{e['resource_id']}" for e in prior) \
                    and sorted(gi[e["resource_id"]] for e in prior) == list(range(len(svc["needs"])))
                ours_ids = {f"{bid}-{e['resource_id']}" for e in prior}
                rest = [e for e in entries if not (self.is_ours(e, rid, bid) and e["entry_id"] in ours_ids)]
                until = stop + timedelta(minutes=svc["buffer_minutes"])
                if good and any(self.busy(rest, e["resource_id"], start, until) for e in prior):
                    return dict(base, reasons=["readback_conflict"], needs_person=True), None
                if good:
                    res = [e["resource_id"] for e in sorted(prior, key=lambda e: gi[e["resource_id"]])]
                    gone = start <= self.now or not self.open_at(start, svc["duration_minutes"])
                    return dict(base, outcome="booked_previously" if gone else "booked", booked_resources=res,
                                booking_id=bid, price_quote=quote, idempotent_replay=True), None
                return dict(base, reasons=["request_id_conflict"]), None
            why, picks = self.judge(entries, svc, start)
            if why:
                return dict(base, outcome="pending", reasons=sorted(why), price_quote=quote), (svc, start)
            plan = [{"entry_id": f"{bid}-{r}", "resource_id": r, "booking_id": bid, "booking_request_id": rid,
                     "client_id": client, "service_id": q["service_id"], "start": _fmt(start), "end": _fmt(stop),
                     "status": "pending", "held_at": self.b["now"]} for r in picks]
            if {e["entry_id"] for e in plan} & {e["entry_id"] for e in entries}:
                return dict(base, reasons=["entry_id_collision"], needs_person=True), None
            done, state = [], "ok"
            for e in plan:
                state, nv = self.write(e, ver)
                if state != "ok":
                    break
                ver = nv
                done.append(e)
            as_set = lambda xs: sorted(repr(sorted(x.items())) for x in xs)            # noqa: E731
            if state in ("conflict", "taken"):
                ok, moved, twin = self.clean_up(done, rid, bid, None) if done else (True, False, False)
                tail = ([] if ok else ["rollback_failed"]) + (["vendor_altered_entry"] if moved else []) \
                    + (["duplicate_entry_ids"] if twin else [])
                if state == "taken":
                    return dict(base, reasons=sorted(["entry_id_collision"] + tail), needs_person=True), None
                if tail:
                    return dict(base, reasons=sorted(["calendar_busy"] + tail), needs_person=True), None
                if tries < 2:
                    continue
                return dict(base, reasons=["calendar_busy"]), None
            back = self.read()
            if back is None or back == "twin":
                return dict(base, reasons=sorted(["readback_failed"] + (["duplicate_entry_ids"] if back else [])),
                            needs_person=True), None
            seen = back[1]
            mine = self.mine_in(seen, rid, bid, done)
            moved = self.moved(seen, done)
            same = as_set(mine) == as_set(plan)
            until = stop + timedelta(minutes=svc["buffer_minutes"])
            plan_ids = {e["entry_id"] for e in plan}

            def overlapped(entries_now):
                rest = [e for e in entries_now if not (e["entry_id"] in plan_ids and self.is_ours(e, rid, bid))]
                return any(self.busy(rest, r, start, until) for r in picks)

            if same and not overlapped(seen):
                for e in plan:
                    look = self.read()                   # a read before each confirm (AEGIS round 4)
                    if look is None or look == "twin":
                        return dict(base, reasons=sorted(["readback_failed"] + (["duplicate_entry_ids"] if look else [])),
                                    needs_person=True), None
                    hits = [x for x in look[1] if x["entry_id"] == e["entry_id"]]
                    if not (len(hits) == 1 and self.is_ours(hits[0], rid, bid) and hits[0] == e):
                        ok, _m, twin = self.clean_up(done, rid, bid, look[1])
                        return dict(base, reasons=sorted(["readback_conflict"]
                                                         + (["vendor_altered_entry"] if self.moved(look[1], done) else [])
                                                         + ([] if ok else ["rollback_failed"])
                                                         + (["duplicate_entry_ids"] if twin else [])),
                                    needs_person=True), None
                    if not self.confirm(e["entry_id"]):
                        ok, _m, twin = self.clean_up(done, rid, bid, None)   # the confirms ran: read again first
                        return dict(base, reasons=sorted(["confirm_failed"] + ([] if ok else ["rollback_failed"])
                                                         + (["duplicate_entry_ids"] if twin else [])),
                                    needs_person=True), None
                last = self.read()
                if last is None or last == "twin":
                    return dict(base, reasons=sorted(["readback_failed"] + (["duplicate_entry_ids"] if last else [])),
                                needs_person=True), None
                if as_set(self.mine_in(last[1], rid, bid, done)) != as_set([dict(e, status="confirmed") for e in plan]):
                    why = "vendor_altered_entry" if self.moved(last[1], done) else "readback_failed"
                    return dict(base, reasons=[why], needs_person=True), None
                if overlapped(last[1]):
                    return dict(base, reasons=["readback_conflict"], needs_person=True), None
                return dict(base, outcome="booked", booked_resources=list(picks), booking_id=bid,
                            price_quote=quote), None
            ok, _m, twin = self.clean_up(done, rid, bid, seen)
            why = ["readback_conflict" if same else "vendor_write_failed"] + (["vendor_altered_entry"] if moved else []) \
                + ([] if ok else ["rollback_failed"]) + (["duplicate_entry_ids"] if twin else [])
            return dict(base, reasons=sorted(why), needs_person=True), None

    def is_ours(self, e, rid, bid) -> bool:
        """Client-scoped: this client's entry under this request id or this client's booking id."""
        if e["client_id"] != self.pack["client_id"]:
            return False
        return e["booking_request_id"] == rid or e["booking_id"] == bid

    def mine_in(self, entries, rid, bid, done) -> list:
        """Ours in a read: client-scoped, or an id this run wrote with success (whatever the vendor did to it)."""
        wrote = {e["entry_id"] for e in done}
        return [e for e in entries if self.is_ours(e, rid, bid) or e["entry_id"] in wrote]

    @staticmethod
    def moved(entries, done) -> bool:
        """An entry this run wrote is back with something other than its status changed."""
        for e in entries:
            for w in done:
                if e["entry_id"] == w["entry_id"] and {k: v for k, v in e.items() if k != "status"} != \
                        {k: v for k, v in w.items() if k != "status"}:
                    return True
        return False

    def clean_up(self, done, rid, bid, seen):
        """(calendar left clean, a written entry was changed, a read failed on a twin id). Deletes only entries a
        read shows once, as this client's, for this request, still pending, and written with success by this run;
        without a good read, nothing."""
        if seen is None:
            got = self.read()
            if got is None or got == "twin":
                return False, False, got == "twin"
            seen = got[1]
        wrote = {e["entry_id"] for e in done}
        once = Counter(e["entry_id"] for e in seen)
        targets = sorted((e for e in seen if e["entry_id"] in wrote and once[e["entry_id"]] == 1
                          and self.is_ours(e, rid, bid) and e["status"] == "pending"), key=lambda e: e["entry_id"])
        ok = all([self.delete(e["entry_id"]) for e in targets])
        after = self.read()
        good = after is not None and after != "twin"
        ok = ok and good and not self.mine_in(after[1], rid, bid, done)
        return ok, self.moved(seen, done), after == "twin"

    def whole_booking(self, prior, bid) -> bool:
        """The entries of ours make one booking: a service the pack lists, one span, this booking id, its entry ids,
        and exactly one entry for each need group."""
        svc = self.pack["services"].get(prior[0]["service_id"])
        if svc is None:
            return False
        if len({(e["service_id"], e["start"], e["end"], e["booking_id"]) for e in prior}) != 1 or prior[0]["booking_id"] != bid:
            return False
        if any(e["entry_id"] != f"{bid}-{e['resource_id']}" for e in prior):
            return False
        hits = Counter()
        for e in prior:
            k = [n for n, grp in enumerate(svc["needs"]) if e["resource_id"] in grp]
            if not k:
                return False
            hits[k[0]] += 1
        return sorted(hits.elements()) == list(range(len(svc["needs"])))

    def run(self) -> list:
        qs = self.b["requests"]
        rows: dict = {}
        later = []
        for i in sorted(range(len(qs)), key=lambda i: (_t(qs[i]["received_at"]), qs[i]["booking_request_id"], i)):
            rows[i], need = self.answer(qs[i])
            if need:
                later.append((i, need))
        if later:
            got = self.read()
            twin = got == "twin"
            if twin:
                got = None
            for i, (svc, start) in later:
                alts = []
                step = self.pack["slot_minutes"]
                for k in range(1, 720 // step + 1):
                    t = start + timedelta(minutes=k * step)
                    if len(instants(self.zone, t.astimezone(self.zone).replace(tzinfo=None))) != 1:
                        continue
                    if got is not None and not self.judge(got[1], svc, t)[0]:
                        alts.append(_fmt(t))
                    if len(alts) == 3:
                        break
                rows[i]["alternatives"] = alts
                rows[i]["outcome"] = "offer_alternatives" if alts else "take_message"
                if not alts:
                    rows[i]["price_quote"] = None
                if got is None:
                    rows[i]["reasons"] = sorted(rows[i]["reasons"] + ["alternatives_unavailable"]
                                                + (["duplicate_entry_ids"] if twin else []))
                    rows[i]["needs_person"] = rows[i]["needs_person"] or twin
        return [{"scenario_id": self.b["scenario_id"], "row": i, "booking_request_id": q["booking_request_id"], **rows[i]}
                for i, q in enumerate(qs)]


def check(batches: list[dict], key: list[dict]) -> list[str]:
    errors = []
    want = {}
    for b in batches:
        for r in World(b).run():
            want[(r["scenario_id"], r["row"])] = r
    got = {(k.get("scenario_id"), k.get("row")): k for k in key}
    if len(got) != len(key) or set(got) != set(want):
        errors.append("answer rows do not match the requests one to one")
    for k, w in want.items():
        g = got.get(k)
        if g is None:
            continue
        if set(g) != set(FIELDS) | {"class"} or g["class"] not in CLASSES:
            errors.append(f"{k}: unexpected fields or class {sorted(g)}")
            continue
        if common.differs({f: g[f] for f in FIELDS}, w):
            errors.append(f"{k}: key {[g[f] for f in FIELDS[3:]]} vs re-derived {[w[f] for f in FIELDS[3:]]}")
    return errors
