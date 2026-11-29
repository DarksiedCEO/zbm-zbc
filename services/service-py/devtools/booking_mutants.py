#!/usr/bin/env python3
"""
Mutation check for RR-F6 booking write-back (``src/booking_writeback.py``). Each mutant is one deliberate defect
against a must-never or a stated rule; ``tests/test_booking_writeback.py`` must fail on every one.

    cd services/service-py && python3 devtools/booking_mutants.py

It reuses the front-desk runner (``frontdesk_mutants.run``): every mutant is applied to a fresh copy of ``src/`` and
``tests/`` in a temporary directory (the checkout is never edited); a mutant whose text is gone is ``NOT_APPLIED``
and fails the run; a kill counts only when pytest exits 1. Exit 0 only when every mutant is killed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import frontdesk_mutants  # noqa: E402

M = "booking_writeback"
MUTANTS = [
    # double-booking and the buffer rules
    (M, "resource conflicts ignored", "all(not (start < b and a < until) for a, b in busy.get(r, ()))", "True", None),
    (M, "existing entry's buffer ignored", '_entry_minute(e["end"]) + self._buffer(e["service_id"])',
     '_entry_minute(e["end"])', None),
    (M, "own buffer ignored", 'until = start + svc["duration"] + svc["buffer"]\n        chosen',
     'until = start + svc["duration"]\n        chosen', None),
    (M, "unknown service has no buffer", 'svc["buffer"] if svc is not None else self.p["max_buffer"]',
     'svc["buffer"] if svc is not None else 0', None),
    (M, "read-back overlap ignored", "        if not exact or clash:", "        if not exact:", None),
    (M, "replay overlap ignored", "                if any(start < b and a < until for r in held for a, b in others.get(r, ())):",
     "                if False:", None),
    (M, "version conflict treated as written", '            if result == "conflict":', "            if False:", None),
    # hours, lead time, DST
    (M, "hours not checked", '        if not self._fits_hours(start, svc["duration"]):', "        if False:", None),
    (M, "previous day's overnight window ignored", "for d in (local_day - timedelta(days=1), local_day):",
     "for d in (local_day,):", None),
    (M, "repeated-hour close read late", "return found[1] if opening else found[0]", "return found[1]", None),
    (M, "ambiguous start booked", "            elif len(found) == 2:\n                reasons.append",
     "            elif False:\n                reasons.append", None),
    (M, "fixed standard offset (no DST)", "    return std + 60 if start <= utc_minute < end else std", "    return std", None),
    (M, "lead time not checked", '        if start * 60 - self.now_s < self.p["lead"] * 60:', "        if False:", None),
    (M, "lead time a minute short allowed", 'if start * 60 - self.now_s < self.p["lead"] * 60:',
     'if start * 60 - self.now_s < self.p["lead"] * 60 - 60:', None),
    (M, "now floored to the minute", 'if start * 60 - self.now_s < self.p["lead"] * 60:',
     'if start * 60 - self.now_s // 60 * 60 < self.p["lead"] * 60:', None),
    (M, "off-grid start booked", '                if q["local"] % self.p["slot"]:', "                if False:", None),
    # services and prices
    (M, "service id folded", 'svc = self.p["services"].get(q["service_id"])',
     'svc = self.p["services"].get(q["service_id"].strip().lower())', None),
    (M, "price ask without a pack price", '            if q["asks_price"] and svc["price"] is None:', "            if False:",
     None),
    (M, "caller's price accepted", '            if q["stated"] is not None and (svc["price"] is None or',
     '            if False and (svc["price"] is None or', None),
    (M, "price stated on a message", 'r["outcome"] not in ("take_message", "in_progress") else None',
     'r["outcome"] not in ("in_progress",) else None', None),
    (M, "ambiguous alternative offered", "            if len(local_instants(self.zone, t + utc_offset(self.zone, t))) != 1:",
     "            if False:", None),
    (M, "spring gap bound not the transition", "    return _dst_window(zone, _dt(local_minute).year)[0]       # in the gap",
     "    return local_minute - ZONES[zone][0]       # in the gap", None),
    # tier-0 authority
    (M, "missing authority accepted", '        return ["authority_missing"]', "        return []", None),
    (M, "tier 1 accepted", '    if a["tier"] != 0:', '    if a["tier"] not in (0, 1):', None),
    (M, "other client's authority accepted", '    if a["client_id"] != client:', "    if False:", None),
    (M, "revoked at now still on file", 'a["revoked_at"] <= now_s', 'a["revoked_at"] < now_s', None),
    (M, "future grant accepted", '    if a["granted_at"] > now_s:', "    if False:", None),
    (M, "unnamed granter accepted", '    if not _is_named(a["granted_by"]):', "    if False:", None),
    # read-back and all-or-nothing
    (M, "booked without an exact read-back", "        if not exact or clash:", "        if clash:", None),
    (M, "rollback skipped", '        removed = all([self.delete(rid, e["entry_id"]) for e in sorted(ours, key=lambda e: e["entry_id"])])',
     "        removed = True", None),
    (M, "rollback not verified", "        return removed and after is not None and not self._ours(after[1], rid, bid)",
     "        return removed", None),
    (M, "conflict retry keeps earlier writes", '                undone = all([self.delete(rid, e["entry_id"]) for e in written])',
     "                undone = True", None),
    (M, "failed delete not reported", '            ok = False\n        self._log("delete"', '            ok = True\n        self._log("delete"',
     None),
    # idempotency and ordering
    (M, "partial replay accepted", '        if sorted(group_of[e["resource_id"]] for e in mine) != list(range(len(svc["needs"]))):',
     "        if False:", None),
    (M, "batch order by position", 'key=lambda q: (q["received"], q["rid"], q["row"])', 'key=lambda q: (q["row"],)', None),
    (M, "no id tie-break", 'key=lambda q: (q["received"], q["rid"], q["row"])', 'key=lambda q: (q["received"], -q["row"])',
     None),
    # AEGIS round 1: holds, confirmation, client scope, past replays
    (M, "unconfirmed hold replayed as booked", "                if unconfirmed:", "                if False:", None),
    (M, "stale hold not flagged", "                    return dict(out, outcome=\"in_progress\", reasons=[\"booking_in_progress\"], person=stale,",
     "                    return dict(out, outcome=\"in_progress\", reasons=[\"booking_in_progress\"], person=False,", None),
    (M, "stale limit one second early", "self.now_s - _seconds(e[\"held_at\"], \"held_at\") <= HOLD_STALE_SECONDS",
     "self.now_s - _seconds(e[\"held_at\"], \"held_at\") < HOLD_STALE_SECONDS", None),
    (M, "ours by request id alone", "if e[\"client_id\"] == client and (e[\"booking_request_id\"] == rid",
     "if (e[\"booking_request_id\"] == rid", None),
    (M, "booked without confirming", "        for e in planned:\n            if not self.confirm(rid, e[\"entry_id\"]):",
     "        for e in ():\n            if not self.confirm(rid, e[\"entry_id\"]):", None),
    (M, "final confirmed read not checked", "        if final is None or sorted(map(_canonical, self._ours(final[1], rid, bid))) != want:",
     "        if False:", None),
    (M, "fixture deletes confirmed entries", "        if any(x[\"status\"] == \"confirmed\" for x in hit):\n            raise VendorError(\"a confirmed",
     "        if False:\n            raise VendorError(\"a confirmed", None),
    (M, "past replay confirmed afresh", "                if start * 60 <= self.now_s or not self._fits_hours(start, svc[\"duration\"]):",
     "                if False:", None),
    (M, "replay at its start confirmed afresh", "                if start * 60 <= self.now_s or",
     "                if start * 60 < self.now_s or", None),
    (M, "replay outside hours confirmed afresh", "if start * 60 <= self.now_s or not self._fits_hours(start, svc[\"duration\"]):",
     "if start * 60 <= self.now_s:", None),
    (M, "non-exact read-back without a person", "            return dict(out, reasons=reasons, person=True)            # a read-back",
     "            return dict(out, reasons=reasons, person=False)            # a read-back", None),
    (M, "in-progress states a price", "r[\"outcome\"] not in (\"take_message\", \"in_progress\") else None",
     "r[\"outcome\"] != \"take_message\" else None", None),
    # validation and wiring
    (M, "live calendar accepted", "    if type(calendar) is not FixtureCalendar:", "    if calendar is None:", None),
    (M, "bool accepted as a number", "    if type(value) is not int or not lo <= value <= hi:",
     "    if not isinstance(value, int) or not lo <= value <= hi:", None),
    (M, "need groups may overlap", "                if r in used:", "                if False:", None),
    (M, "request after now accepted", "        if received > now_s:", "        if False:", None),
]
TESTS = {M: "tests/test_booking_writeback.py"}

if __name__ == "__main__":
    frontdesk_mutants.MUTANTS = MUTANTS
    frontdesk_mutants.TESTS = TESTS
    sys.exit(frontdesk_mutants.run())
