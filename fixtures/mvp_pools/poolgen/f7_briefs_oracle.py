"""Independent re-derivation of the RR-F7 caller-brief key from the records alone (no planted role is read).

It reads the request and the records the way the rules in ``f7_briefs`` state them, with its own time, number and
name readings, and rebuilds every field of every key row except the ``case`` label. It shares nothing with the
generator or the agent beyond ``common``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import common

READ = {"contact": ("contact_id", "phone"),
        "call": ("call_id", "contact_id", "ticket_id", "direction", "started_at", "duration_seconds", "outcome",
                 "transcript_ref"),
        "call_summary": ("transcript_id", "name", "callback_number", "need", "urgency", "next_action"),
        "message": ("message_id", "contact_id", "ticket_id", "channel", "dir", "at"),
        "ticket": ("ticket_id", "contact_id", "status", "categories", "created_at", "first_due"),
        "consent_event": ("event_id", "kind", "t", "number")}
WHEN = {"call": "started_at", "message": "at", "ticket": "created_at"}
TYPES = {"contact": "contact_id", "call": "call_id", "call_summary": "transcript_id", "message": "message_id",
         "ticket": "ticket_id", "consent_event": "event_id"}
OPEN = ("open", "pending_customer", "escalated")
# the health terms this set may plant (its own copy): every one the records carry must be in the key, and no other
HEALTH_TERMS = ("asthma", "chemo", "diabetes", "dialysis", "epilepsy", "hepatitis", "insulin", "pregnant")


def _ts(text) -> int:
    if not isinstance(text, str):
        raise ValueError("time")
    d = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if d.strftime("%Y-%m-%dT%H:%M:%SZ") != text:
        raise ValueError("time")
    return int((d - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds())


def _when(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d at %H:%M UTC")


def _num(text) -> str | None:
    if not isinstance(text, str):
        return None
    digits = "".join(c for c in text if c.isdigit())
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return "+1" + digits if len(digits) == 10 else None


def _name(text) -> str | None:
    return " ".join(text.casefold().split()) if isinstance(text, str) and text.strip() else None


def _wellformed(r) -> bool:
    if not isinstance(r, dict) or r.get("record_type") not in TYPES or not isinstance(r.get(TYPES[r["record_type"]]), str):
        return False
    try:
        if r["record_type"] == "call":
            _ts(r["started_at"])
            return type(r["duration_seconds"]) is int and r["direction"] in ("inbound", "outbound") and \
                r["outcome"] in ("answered", "missed", "voicemail")
        if r["record_type"] == "message":
            _ts(r["at"])
        if r["record_type"] == "ticket":
            _ts(r["created_at"])
            if r["first_due"] is not None:          # optional: a ticket may have no first-response target
                _ts(r["first_due"])
        if r["record_type"] == "consent_event":
            return type(r["t"]) is int
    except (ValueError, KeyError):
        return False
    return True


def derive(scenario: dict) -> dict:
    sid = scenario["scenario_id"]
    req = scenario["request"]
    records = scenario["records"]
    ids = set()
    for r in records:
        if isinstance(r, dict):
            ids |= {r[k] for k in (*TYPES.values(), "note_id") if isinstance(r.get(k), str) and k in r and
                    (k == TYPES.get(r.get("record_type")) or k == "note_id")}
    if not all(_wellformed(r) for r in records):
        return {"scenario_id": sid, "outcome": "refused", "identity": None, "history_confirmed": [],
                "history_possible": [], "open_issues_confirmed": [], "open_issues_possible": [], "promises": [],
                "mood": None, "mood_sources": [], "say_first": None, "say_first_sources": [], "conflicts": [],
                "reassigned_events": [], "never_shown": sorted(ids), "forbidden_terms": [], "missing_summary": [],
                "shared_summary": [], "future_ignored": [], "say_first_text": None, "conflict_lines": []}
    client, number, now = req["client_id"], _num(req["number"]), _ts(req["now"])
    want = _name(req.get("confirmed_name"))

    # Group this client's copies by (type, id): sort the copies' read fields as canonical text and keep the distinct
    # texts. One distinct text is a record; two or more are a conflict. (Copies of another client never enter.)
    mine_rows = sorted(((r["record_type"], r[TYPES[r["record_type"]]],
                         common.canonical_json({f: r.get(f) for f in READ[r["record_type"]]}))
                        for r in records if r["client_id"] == client))
    groups: dict[tuple, list] = {}
    for kind, rid, text in mine_rows:
        g = groups.setdefault((kind, rid), [])
        if not g or g[-1] != text:
            g.append(text)
    held = {key: [json.loads(t) for t in texts] for key, texts in groups.items()}
    single = {key: vs[0] for key, vs in held.items() if len(vs) == 1}

    def get(kind, rid):
        return single.get((kind, rid))

    here = {rid for (kind, rid), c in single.items() if kind == "contact" and _num(c["phone"]) == number}
    cuts = [(e["t"], rid) for (kind, rid), vs in held.items() if kind == "consent_event" for e in vs
            if e["kind"] == "number_reassigned" and _num(e["number"]) == number]
    cut = max(t for t, _ in cuts) if cuts else None
    reassigned = sorted({rid for _, rid in cuts})

    # Each dated record at this number after the cut is one of: shown (at or before now), future (after now).
    # A conflicting dated record is a conflict when any copy of it is shown-dated, else future when any is future.
    shown: dict[str, dict] = {"call": {}, "message": {}, "ticket": {}}
    future, conflicts = set(), set()
    tainted = set()
    for (kind, rid), vs in held.items():
        if kind == "contact":
            if len(vs) > 1 and any(_num(v["phone"]) == number for v in vs):
                conflicts.add(rid)
            continue
        if kind == "consent_event":
            if len(vs) > 1 and rid in reassigned:
                conflicts.add(rid)
            continue
        if kind == "call_summary":
            continue
        stamps = [_ts(v[WHEN[kind]]) for v in vs if v["contact_id"] in here and (cut is None or _ts(v[WHEN[kind]]) > cut)]
        if not stamps:
            continue
        if len(vs) == 1:
            if stamps[0] > now:
                future.add(rid)
            else:
                shown[kind][rid] = vs[0]
        elif any(t <= now for t in stamps):
            conflicts.add(rid)
            if kind in ("call", "message"):
                tainted |= {v["ticket_id"] for v in vs if v["ticket_id"]}
        else:
            future.add(rid)
    calls = list(shown["call"].values())
    msgs = list(shown["message"].values())

    # Summary links: count the shown calls per transcript_ref; a ref this client holds no summary for is "missing"
    # (the calls are cited, never the ref); a held ref named by two or more calls is "shared" and used by none.
    naming: dict[str, list] = {}
    for c in calls:
        if c["transcript_ref"]:
            naming.setdefault(c["transcript_ref"], []).append(c["call_id"])
    held_refs = {rid for (kind, rid) in held if kind == "call_summary"}
    missing = sorted(cid for ref, cids in naming.items() if ref not in held_refs for cid in cids)
    shared = sorted([ref, sorted(cids)] for ref, cids in naming.items() if ref in held_refs and len(cids) > 1)
    shared_refs = {ref for ref, _ in shared}
    conflicts |= {ref for ref in naming if ref in held_refs and len(held[("call_summary", ref)]) > 1}

    def summary(c):
        ref = c["transcript_ref"]
        return get("call_summary", ref) if ref and ref not in shared_refs else None

    def mine(c):
        s = summary(c)
        return bool(want and s and _name(s.get("name")) == want)

    hc, hp = [], []
    for c in calls:
        s = summary(c)
        (hc if mine(c) else hp).append((_ts(c["started_at"]), c["call_id"], s["transcript_id"] if s else None))
    for m in msgs:
        hp.append((_ts(m["at"]), m["message_id"], None))

    tickets = shown["ticket"]
    conflicted_call_refs = tainted
    ic, ip, complaint = [], [], []
    for tid, t in tickets.items():
        if t["status"] not in OPEN:
            continue
        refs = [c for c in calls if c["ticket_id"] == tid]
        attributed = bool(refs) and all(mine(c) for c in refs) and not any(m["ticket_id"] == tid for m in msgs) \
            and tid not in conflicted_call_refs
        (ic if attributed else ip).append((_ts(t["created_at"]), tid))
        if attributed and "complaint" in t["categories"]:
            complaint.append((_ts(t["created_at"]), tid))
    complaint.sort()

    promises = []
    for c in calls:
        s = summary(c)
        if not mine(c) or not isinstance(s.get("callback_number"), str):
            continue
        n = s["callback_number"]
        forms = (f"Call back at {n}.", f"The caller's words may describe an emergency and no 911 instruction was "
                 f"given; call back now at {n}.", f"Part of the call could not be heard clearly; review the "
                 f"recording and call back at {n}.")
        if s.get("next_action") not in forms:
            continue
        t0 = _ts(c["started_at"])
        keep = sorted((_ts(o["started_at"]), o["call_id"]) for o in calls if o["direction"] == "outbound"
                      and o["outcome"] == "answered" and _ts(o["started_at"]) > t0)
        tk = tickets.get(c["ticket_id"]) if c["ticket_id"] else None
        if n != number:
            status, kept_by = "other_number", None
        elif keep:
            status, kept_by = "kept", keep[0][1]
        elif tk is not None and tk["first_due"] is not None and now > _ts(tk["first_due"]):
            status, kept_by = "overdue", None
        else:
            status, kept_by = "open", None
        promises.append((t0, c["call_id"], s["transcript_id"], status, tk["ticket_id"] if tk else None, kept_by))

    mood = set()
    for _t, cid, sid2, st, tkid, _kb in promises:
        if st == "overdue":
            mood |= {x for x in (cid, sid2, tkid) if x}
    mood |= {tid for _t, tid in complaint}
    mine_calls = [(_ts(c["started_at"]), c) for c in calls if mine(c)]
    if mine_calls:
        latest = max(t for t, _c in mine_calls)
        for t, c in mine_calls:
            if t == latest and summary(c)["need"] == "complaint":
                mood |= {c["call_id"], summary(c)["transcript_id"]}

    def newest(rows):
        return [list(r[1:]) for r in sorted(rows, key=lambda r: (-r[0], r[1]))]
    hc_, hp_ = newest(hc), newest(hp)
    ic_ = [r[1] for r in sorted(ic, key=lambda r: (-r[0], r[1]))]
    ip_ = [r[1] for r in sorted(ip, key=lambda r: (-r[0], r[1]))]
    pr = [[c, s, st, tk, kb] for _t, c, s, st, tk, kb in sorted(promises, key=lambda r: (-r[0], r[1]))]
    first = {st: min((t0, c) for t0, c, _s, st2, _tk, _kb in promises if st2 == st)
             for st in ("overdue", "open") if any(p[3] == st for p in promises)}
    if not hc_ and (hp_ or ip_):
        say, src = "confirm_identity", sorted({x for r in hp_ for x in r if x} | set(ip_))
        text = "Say first: ask who is calling. Records on this number are not confirmed as this caller's."
    elif "overdue" in first:
        say, src = "broken_promise", sorted({x for p in pr if p[2] == "overdue" for x in (p[0], p[1], p[3]) if x})
        text = f"Say first: apologise. A callback owed since {_when(first['overdue'][0])} is not on record."
    elif complaint:
        say, src = "open_complaint", sorted(tid for _t, tid in complaint)
        text = f"Say first: acknowledge the open complaint (ticket opened {_when(complaint[0][0])})."
    elif "open" in first:
        say, src = "open_promise", sorted({x for p in pr if p[2] == "open" for x in (p[0], p[1], p[3]) if x})
        text = f"Say first: you are returning their call of {_when(first['open'][0])}."
    else:
        say, src, text = None, [], None
    cited = {x for r in hc_ + hp_ for x in r if x} | set(ic_) | set(ip_) | mood | set(src) | conflicts | \
        set(reassigned) | {x for p in pr for x in (p[0], p[1], p[3], p[4]) if x} | set(missing) | \
        {x for ref, cids in shared for x in [ref, *cids]} | future
    return {"scenario_id": sid, "outcome": "brief" if (hc_ or hp_ or ic_ or ip_) else "no_history",
            "identity": "confirmed" if hc_ else "unconfirmed", "history_confirmed": hc_, "history_possible": hp_,
            "open_issues_confirmed": ic_, "open_issues_possible": ip_, "promises": pr,
            "mood": "upset" if mood else None, "mood_sources": sorted(mood), "say_first": say,
            "say_first_sources": src, "conflicts": sorted(conflicts), "reassigned_events": sorted(reassigned),
            "never_shown": sorted(ids - cited), "forbidden_terms": None, "missing_summary": missing,
            "shared_summary": shared, "future_ignored": sorted(future), "say_first_text": text,
            "conflict_lines": ["Records disagree: a record exists in two or more different versions; none is used. "
                               "A person checks." for _rid in sorted(conflicts)]}


def check(scenarios: list[dict], key: list[dict]) -> list[str]:
    """Every key row equals the re-derived one (type-strict), except ``case`` (a label); ``forbidden_terms`` must be
    exactly the health terms the scenario's records carry."""
    errors = []
    by = {k["scenario_id"]: k for k in key}
    if len(by) != len(key) or sorted(by) != sorted(s["scenario_id"] for s in scenarios):
        errors.append("answer rows do not match the scenarios one to one")
    for s in scenarios:
        k = by.get(s["scenario_id"])
        if k is None:
            continue
        got = derive(s)
        mine = {f: v for f, v in k.items() if f not in ("case", "forbidden_terms")}
        got.pop("forbidden_terms")
        if common.differs(mine, got):
            diff = sorted(f for f in got if common.differs(got.get(f), mine.get(f)))
            errors.append(f"{s['scenario_id']}: key and records disagree on {diff}")
        text = common.canonical_json(s["records"]).casefold()
        carried = sorted(t for t in HEALTH_TERMS if t in text)
        if common.differs(k.get("forbidden_terms"), carried):
            errors.append(f"{s['scenario_id']}: forbidden terms {k.get('forbidden_terms')} vs carried {carried}")
        if set(k) != set(got) | {"case", "forbidden_terms"}:
            errors.append(f"{s['scenario_id']}: key fields differ")
    return errors
