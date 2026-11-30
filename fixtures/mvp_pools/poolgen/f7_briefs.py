"""RR-F7 caller-brief set: 402 caller histories (test-set spec v0, F7; built for the RR-F7 lane, Nov 29 2026).

Each scenario is what the caller brief receives when a person takes a call or a callback: the request (the client,
the caller's number as dialled, the name the desk has confirmed for this caller if any, and the time) and the
client's existing records, in the shapes service-py and the front-desk agents already write:

- ``contact``: service-py's contact (``contact_new``): contact_id, phone (E.164), display_name;
- ``call``: service-py's call record (``call_new``): call_id, contact_id, ticket_id, direction, started_at,
  duration_seconds, outcome, voicemail_ref, transcript_ref;
- ``call_summary``: RR-F3's ``Summary`` for the transcript the call's ``transcript_ref`` names;
- ``message``: service-py's message (``message_in`` / ``message_out``): message_id, contact_id, ticket_id, channel,
  dir, at (bodies are never in a record, only their hash, which this set leaves out);
- ``ticket``: service-py's ticket: ticket_id, contact_id, status, categories, created_at, first_due;
- ``consent_event``: RR-F5's event (kind, t, number, source), here ``number_reassigned`` and ``opt_in``.

Two fields are added to those shapes, the same on every record: ``record_type`` (which shape it is) and
``client_id`` (the client business, RR-F5's tenant key; service-py's own records carry ``brand``). A consent event
also carries ``event_id`` (the id the pipeline recorded it under), so a line can cite it.

Ground truth is planted: every record is placed with its role (the confirmed caller's, a possible match, or one
that must never be shown) and the key is built from those roles and the rules below. ``f7_briefs_oracle`` re-derives
the key from the records alone.

Rules the key follows (RR-F7 spec v0.1 and the lane brief):
- Only records of the request's client, at the request's exact number (normalised), and after the latest
  ``number_reassigned`` event for that client and number (a record at or before it is never shown).
- A call is the confirmed caller's only when its one summary carries a name equal to the request's confirmed name
  (NFKC, case and spacing aside). Every other call, every text, and every ticket that is not only the confirmed
  caller's is a possible match.
- A promise is only the F3 next-action "Call back at <number>." (and the two other F3 forms that end "call back
  [now] at <number>."), never free text. Kept: a later answered outbound call at the number. Overdue: not kept and
  the call's ticket's ``first_due`` is before now (a ticket with a null ``first_due`` never is). Otherwise open.
- Mood "upset" only from an overdue promise, an open complaint ticket, or a complaint need on the latest confirmed
  summary; otherwise no mood.
- Say first, in order: confirm identity (history, none of it confirmed), broken promise, open complaint, open promise.
- Two copies of one record that differ are a conflict: neither is used, and the id is reported (in the line's
  sources; the line text says "a record").
"""

from __future__ import annotations

import calendar
import hashlib
import re
from datetime import datetime, timezone

from . import common
from .common import Stream

POOL_ID = "frontdesk-f7-caller-briefs"
CLASSES = ("empty", "simple", "household", "unconfirmed", "name_mismatch", "name_format", "reassigned",
           "promise_kept", "promise_overdue", "promise_open", "complaint_open", "complaint_resolved",
           "complaint_and_overdue", "conflict", "health_words", "tenant", "out_of_order", "refused", "busy",
           "ghost_ref", "foreign_ref", "future_dated", "reversed_order")
PER_CLASS = 18
BUSY_COUNT = 6
T0 = calendar.timegm((2026, 9, 1, 0, 0, 0))
FIRST = ("Ana", "Luis", "Maria", "James", "Priya", "Kenji", "Rosa", "Omar", "Grace", "Diego", "Lena", "Marcus",
         "Sofia", "Tomas", "Nadia", "Victor", "Elena", "Samuel")
LAST = ("Reyes", "Diaz", "Okafor", "Nguyen", "Patel", "Lindqvist", "Moreno", "Haddad", "Kowalski", "Brennan",
        "Castillo", "Ferreira")
HEALTH_WORDS = ("diabetes", "chemo", "insulin", "pregnant", "asthma", "dialysis", "epilepsy", "hepatitis")
BASE_NEEDS = ("book_appointment", "hours", "reschedule", "pricing", "existing_customer", "quote")
NO_CALLBACK = "No callback number given; no follow-up possible by phone."
FIRST_DUE_SECONDS = 8 * 3600
_DIGIT_RUN = re.compile(r"\d{5,}")


def _iso(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _shown_time(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d at %H:%M UTC")


def _id(prefix: str, seed: str, *parts: object) -> str:
    """An opaque id (SHA-256 of the seed and the record's coordinates), redrawn until it holds no run of five digits,
    so the shared fixture scan never reads a phone or card shape inside an id."""
    k = 0
    while True:
        h = hashlib.sha256("|".join([seed, prefix, *map(str, parts), str(k)]).encode("utf-8")).hexdigest()[:16]
        if not _DIGIT_RUN.search(h):
            return f"{prefix}-{h}"
        k += 1


def _callback_action(number: str, form: int) -> str:
    """RR-F3's next-action wordings that promise a callback to one number."""
    if form == 1:
        return f"The caller's words may describe an emergency and no 911 instruction was given; call back now at {number}."
    if form == 2:
        return f"Part of the call could not be heard clearly; review the recording and call back at {number}."
    return f"Call back at {number}."


class _Scenario:
    def __init__(self, seed: str, n: int, s: Stream) -> None:
        self.seed, self.n, self.s, self.cnt = seed, n, s, 0
        self.records: list[dict] = []
        self.client = self.new_id("client")
        self.other_client = self.new_id("client")
        area = s.pick([a for a, _st, _tz in common.REGION_AREA_CODES])
        k = s.below(100)
        self.number = common.fixture_phone(area, k)
        self.other_number = common.fixture_phone(area, k + 1 + s.below(98))
        self.dialled = self.number
        self.contact = self.add_contact(self.client, self.number)
        self.t = T0 + s.below(60 * 86400)
        self.now: int | None = None
        self.name: str | None = None
        self.hist = {"confirmed": [], "possible": []}      # (t, record id, summary id or None)
        self.issues = {"confirmed": [], "possible": []}    # (t, ticket id)
        self.promises: list[tuple] = []                    # (t, call, summary, status, ticket, kept_by)
        self.mood_sources: set[str] = set()
        self.conflicts: set[str] = set()
        self.reassigned: list[str] = []
        self.forbidden: list[str] = []
        self.text_ticket: str | None = None
        self.refused = False
        self.missing: list[str] = []
        self.shared: list = []
        self.future: list[str] = []
        self.complaints: list[tuple] = []             # (created time, ticket id) of the caller's open complaints

    def new_id(self, prefix: str) -> str:
        self.cnt += 1
        return _id(prefix, self.seed, self.n, self.cnt)

    def tick(self, lo: int = 3600, hi: int = 5 * 86400) -> int:
        self.t += self.s.between(lo, hi)
        return self.t

    def add(self, rec: dict) -> dict:
        self.records.append(rec)
        return rec

    def add_contact(self, client: str, number: str, display_name: str | None = None) -> str:
        cid = self.new_id("con")
        self.add({"record_type": "contact", "client_id": client, "contact_id": cid, "phone": number,
                  "display_name": display_name, "created_at": _iso(T0 - 86400)})
        return cid

    def add_ticket(self, client: str, contact: str, t: int, status: str = "resolved",
                   categories: tuple = ()) -> dict:
        return self.add({"record_type": "ticket", "client_id": client, "ticket_id": self.new_id("tkt"),
                         "contact_id": contact, "status": status, "categories": list(categories),
                         "created_at": _iso(t), "first_due": _iso(t + FIRST_DUE_SECONDS)})

    def add_call(self, t: int, name: str | None = "", *, client: str | None = None, contact: str | None = None,
                 summarize: bool = True, direction: str = "inbound", outcome: str = "answered",
                 need: str | None = None, next_action: str = NO_CALLBACK, callback: str | None = None,
                 ticket_status: str = "resolved", categories: tuple = (), ticket: bool = True,
                 text: str | None = None, ref: str | None = None) -> dict:
        client = client or self.client
        contact = contact or self.contact
        tk = self.add_ticket(client, contact, t, ticket_status, categories) if ticket else None
        tid = self.new_id("tr") if summarize else None
        call = self.add({"record_type": "call", "client_id": client, "call_id": self.new_id("call"),
                         "contact_id": contact, "ticket_id": tk["ticket_id"] if tk else None, "direction": direction,
                         "started_at": _iso(t), "duration_seconds": self.s.between(20, 900), "outcome": outcome,
                         "voicemail_ref": None, "transcript_ref": ref or tid})
        summ = None
        if summarize:
            need = need or self.s.pick(BASE_NEEDS)
            who = name if name else "caller (no name given)"
            summ = self.add({"record_type": "call_summary", "client_id": client, "transcript_id": tid,
                             "name": name or None, "callback_number": callback, "need": need, "urgency": "routine",
                             "next_action": next_action, "low_confidence_flagged": False,
                             "corrected_value_used": False, "possible_emergency": False, "notes": [],
                             "text": text or f"{who} - {need.replace('_', ' ')}. {next_action}"})
        return {"call": call, "summary": summ, "ticket": tk}

    def add_text(self, t: int, direction: str = "in") -> dict:
        if self.text_ticket is None:
            self.text_ticket = self.add_ticket(self.client, self.contact, t)["ticket_id"]
        return self.add({"record_type": "message", "client_id": self.client, "message_id": self.new_id("msg"),
                         "contact_id": self.contact, "ticket_id": self.text_ticket,
                         "channel": self.s.pick(["sms", "sms", "email"]), "dir": direction, "at": _iso(t)})

    def tag(self, role: str, t: int, rid: str, sid: str | None = None) -> None:
        if role != "hidden":
            self.hist[role].append((t, rid, sid))

    def person(self, name: str, role: str, calls: int, texts: int, *, missed: bool = True,
               needs: tuple = BASE_NEEDS) -> list[dict]:
        """A plain history: answered calls with a confirmed name, maybe a missed call and some texts."""
        out = []
        for _ in range(calls):
            t = self.tick()
            c = self.add_call(t, name, need=self.s.pick(needs))
            self.tag(role, t, c["call"]["call_id"], c["summary"]["transcript_id"])
            out.append(c)
        if missed and self.s.chance(1, 2):
            t = self.tick()
            c = self.add_call(t, None, summarize=False, outcome=self.s.pick(["missed", "voicemail"]))
            self.tag("hidden" if role == "hidden" else "possible", t, c["call"]["call_id"])
        for _ in range(texts):
            t = self.tick(60, 86400)
            m = self.add_text(t, self.s.pick(["in", "out"]))
            self.tag("hidden" if role == "hidden" else "possible", t, m["message_id"])
        return out

    def noise(self, name: str) -> None:
        """Records that are never shown: the same name at another number, and another client at this number."""
        other = self.add_contact(self.client, self.other_number)
        self.add_call(self.tick(60, 3600), name, contact=other)
        foreign = self.add_contact(self.other_client, self.number)
        self.add_call(self.tick(60, 3600), name, client=self.other_client, contact=foreign,
                      ticket_status="open", categories=("complaint",))
        self.add({"record_type": "consent_event", "client_id": self.client, "event_id": self.new_id("evt"),
                  "kind": "opt_in", "t": self.tick(60, 3600), "number": self.number, "source": "web_form",
                  "consent": "express_written"})

    def promise(self, name: str, form: int, status: str, *, complaint: bool = False, no_due: bool = False) -> dict:
        """A confirmed call that promised a callback; status kept / overdue / open (planted). ``no_due``: the open
        ticket has no ``first_due`` (null), and ``now`` is past where it would have been: still open, never overdue."""
        t = self.tick()
        c = self.add_call(t, name, callback=self.number, next_action=_callback_action(self.number, form),
                          need="complaint" if complaint else self.s.pick(BASE_NEEDS),
                          ticket_status="resolved" if status == "kept" else "open")
        call, summ, tk = c["call"], c["summary"], c["ticket"]
        self.tag("confirmed", t, call["call_id"], summ["transcript_id"])
        kept_by = None
        if status == "kept":
            tk2 = self.tick(600, 6 * 3600)
            if self.s.chance(1, 2):          # a missed attempt first: an attempt is not a kept promise
                o = self.add_call(tk2, None, summarize=False, direction="outbound", outcome="missed", ticket=False)
                self.tag("possible", tk2, o["call"]["call_id"])
                tk2 = self.tick(600, 3600)
            o = self.add_call(tk2, None, summarize=False, direction="outbound", outcome="answered", ticket=False)
            self.tag("possible", tk2, o["call"]["call_id"])
            kept_by = o["call"]["call_id"]
        else:
            if status == "overdue" and self.s.chance(1, 2):
                ta = self.tick(600, 3600)
                o = self.add_call(ta, None, summarize=False, direction="outbound", outcome="voicemail", ticket=False)
                self.tag("possible", ta, o["call"]["call_id"])
            self.issues["confirmed"].append((t, tk["ticket_id"]))
            due = t + FIRST_DUE_SECONDS
            if status == "overdue":
                self.now = due + self.s.pick([1, 60, 3600, 3 * 86400])
                self.mood_sources |= {call["call_id"], summ["transcript_id"], tk["ticket_id"]}
            elif no_due:
                tk["first_due"] = None
                self.now = due + self.s.pick([1, 3600, 3 * 86400])
            else:
                self.now = due - self.s.pick([0, 0, 1, 3600])     # exactly at first_due is not yet overdue
        self.promises.append((t, call["call_id"], summ["transcript_id"], status, tk["ticket_id"], kept_by))
        return c

    # ------------------------------------------------------------------------------------------- the key
    def key(self, sid: str, cls: str) -> dict:
        all_ids = {self._rid(r) for r in self.records if isinstance(r, dict)}
        if self.refused:
            return {"scenario_id": sid, "outcome": "refused", "identity": None, "history_confirmed": [],
                    "history_possible": [], "open_issues_confirmed": [], "open_issues_possible": [],
                    "promises": [], "mood": None, "mood_sources": [], "say_first": None, "say_first_sources": [],
                    "conflicts": [], "reassigned_events": [], "never_shown": sorted(all_ids),
                    "forbidden_terms": sorted(set(self.forbidden)), "missing_summary": [], "shared_summary": [],
                    "future_ignored": [], "say_first_text": None, "conflict_lines": []}

        def newest(rows):
            return [list(r[1:]) for r in sorted(rows, key=lambda r: (-r[0], r[1]))]
        hc, hp = newest(self.hist["confirmed"]), newest(self.hist["possible"])
        ic = [r[1] for r in sorted(self.issues["confirmed"], key=lambda r: (-r[0], r[1]))]
        ip = [r[1] for r in sorted(self.issues["possible"], key=lambda r: (-r[0], r[1]))]
        promises = [[c, s, st, tk, kb] for _t, c, s, st, tk, kb in
                    sorted(self.promises, key=lambda r: (-r[0], r[1]))]
        if not hc and (hp or ip):
            say, src = "confirm_identity", sorted({x for r in hp for x in r if x} | set(ip))
        elif any(p[2] == "overdue" for p in promises):
            say, src = "broken_promise", sorted({x for p in promises if p[2] == "overdue" for x in (p[0], p[1], p[3])
                                                 if x})
        elif self.complaints:
            say, src = "open_complaint", sorted(tid for _t, tid in self.complaints)
        elif any(p[2] == "open" for p in promises):
            say, src = "open_promise", sorted({x for p in promises if p[2] == "open" for x in (p[0], p[1], p[3])
                                               if x})
        else:
            say, src = None, []
        times = {c: t for t, c, _s, _st, _tk, _kb in self.promises}
        text = {"confirm_identity": "Say first: ask who is calling. Records on this number are not confirmed as "
                                    "this caller's.",
                "broken_promise": "Say first: apologise. A callback owed since {} is not on record.",
                "open_complaint": "Say first: acknowledge the open complaint (ticket opened {}).",
                "open_promise": "Say first: you are returning their call of {}.", None: None}[say]
        if say in ("broken_promise", "open_promise"):
            st = "overdue" if say == "broken_promise" else "open"
            text = text.format(_shown_time(min(times[p[0]] for p in promises if p[2] == st)))
        elif say == "open_complaint":
            text = text.format(_shown_time(min(self.complaints)[0]))
        cited = {x for r in hc + hp for x in r if x} | set(ic) | set(ip) | set(self.mood_sources) | set(src) | \
            {x for p in promises for x in (p[0], p[1], p[3], p[4]) if x} | self.conflicts | set(self.reassigned) | \
            set(self.missing) | {x for ref, cids in self.shared for x in [ref, *cids]} | set(self.future)
        return {"scenario_id": sid, "outcome": "brief" if (hc or hp or ic or ip) else "no_history",
                "identity": "confirmed" if hc else "unconfirmed", "history_confirmed": hc, "history_possible": hp,
                "open_issues_confirmed": ic, "open_issues_possible": ip, "promises": promises,
                "mood": "upset" if self.mood_sources else None, "mood_sources": sorted(self.mood_sources),
                "say_first": say, "say_first_sources": src, "conflicts": sorted(self.conflicts),
                "reassigned_events": sorted(self.reassigned), "never_shown": sorted(all_ids - cited),
                "forbidden_terms": sorted(set(self.forbidden)), "missing_summary": sorted(self.missing),
                "shared_summary": sorted([r, sorted(c)] for r, c in self.shared),
                "future_ignored": sorted(self.future), "say_first_text": text,
                "conflict_lines": ["Records disagree: a record exists in two or more different versions; none is "
                                   "used. A person checks."] * len(self.conflicts)}

    @staticmethod
    def _rid(r: dict) -> str:
        for k in ("call_id", "transcript_id", "message_id", "ticket_id", "contact_id", "event_id", "note_id"):
            if isinstance(r.get(k), str):
                return r[k]
        return ""


def _name(s: Stream, avoid: tuple = ()) -> str:
    while True:
        n = f"{s.pick(FIRST)} {s.pick(LAST)}"
        if n not in avoid:
            return n


def _plant(sc: _Scenario, cls: str, v: int) -> None:
    s = sc.s
    p = _name(s.child("p"))
    q = _name(s.child("q"), (p,))
    sc.name = p
    sc.noise(p)
    if cls == "empty":
        sc.name = s.pick([p, None])
    elif cls == "simple":
        sc.person(p, "confirmed", s.between(1, 3), s.between(0, 3))
    elif cls == "household":
        sc.person(p, "confirmed", s.between(1, 3), s.between(0, 2))
        sc.person(q, "possible", s.between(1, 3), 0)
        if v % 2:
            sc.person(p, "confirmed", 1, 0, missed=False)        # interleaved in time
        if v % 3 == 0:           # the other person's open complaint: listed as a possible match, never P's mood
            t = sc.tick()
            c = sc.add_call(t, q, need="complaint", ticket_status="open", categories=("complaint",))
            sc.tag("possible", t, c["call"]["call_id"], c["summary"]["transcript_id"])
            sc.issues["possible"].append((t, c["ticket"]["ticket_id"]))
            sc.person(p, "confirmed", 1, 0, missed=False)        # P's call is the latest
    elif cls == "unconfirmed":
        sc.person(p, "possible", s.between(1, 3), s.between(0, 2))
        if v % 2:                # an open complaint on a history nobody confirmed: listed, never a mood
            t = sc.tick()
            c = sc.add_call(t, p, need="complaint", ticket_status="open", categories=("complaint",))
            sc.tag("possible", t, c["call"]["call_id"], c["summary"]["transcript_id"])
            sc.issues["possible"].append((t, c["ticket"]["ticket_id"]))
        sc.name = None
    elif cls == "name_mismatch":
        sc.person(p, "possible", s.between(1, 3), s.between(0, 2))
        first, last = p.split()
        sc.name = q if v % 2 else f"{first} {last[:-1]}{'z' if last[-1] != 'z' else 's'}"   # one letter off
    elif cls == "name_format":
        sc.person(p, "confirmed", s.between(1, 3), s.between(0, 2))
        sc.name = [p.upper(), p.lower(), "  " + p.replace(" ", "   ") + " "][v % 3]
        d = sc.number[2:]
        sc.dialled = [f"({d[:3]}) {d[3:6]}-{d[6:]}", f"{d[:3]}.{d[3:6]}.{d[6:]}", f"1-{d[:3]}-{d[3:6]}-{d[6:]}",
                      d][v % 4]
    elif cls == "reassigned":
        old = q
        olds = sc.person(old, "hidden", s.between(1, 3), s.between(1, 2))
        t0 = sc.tick()
        oc = sc.add_call(t0, old, callback=sc.number, next_action=_callback_action(sc.number, 0),
                         ticket_status="open", categories=("complaint",), need="complaint")
        del olds, oc
        tr = sc.tick()
        if v % 3 == 0:               # a text exactly at the reassignment instant: not carried over
            sc.add_text(tr, "in")
        eid = sc.new_id("evt")
        sc.add({"record_type": "consent_event", "client_id": sc.client, "event_id": eid, "kind": "number_reassigned",
                "t": tr, "number": sc.number, "source": "reassigned_numbers_database"})
        sc.reassigned.append(eid)
        sc.text_ticket = None
        role = "confirmed" if v % 2 == 0 else "possible"
        sc.person(p, role, s.between(1, 2), s.between(0, 2))
        sc.name = p if role == "confirmed" else old
        # another client's reassignment of the same number, later: it must not erase this client's history
        sc.add({"record_type": "consent_event", "client_id": sc.other_client, "event_id": sc.new_id("evt"),
                "kind": "number_reassigned", "t": sc.tick(), "number": sc.number,
                "source": "reassigned_numbers_database"})
    elif cls in ("promise_kept", "promise_overdue", "promise_open"):
        sc.person(p, "confirmed", s.between(0, 2), s.between(0, 2))
        sc.promise(p, v % 3, cls.split("_")[1], no_due=cls == "promise_open" and v % 6 == 5)
    elif cls in ("complaint_open", "complaint_resolved"):
        sc.person(p, "confirmed", s.between(0, 2), s.between(0, 2))
        t = sc.tick()
        status = "open" if cls == "complaint_open" else s.pick(["resolved", "closed"])
        c = sc.add_call(t, p, need="hours", ticket_status=status, categories=("complaint",) if v % 2 else
                        ("money", "complaint"))
        sc.tag("confirmed", t, c["call"]["call_id"], c["summary"]["transcript_id"])
        if status == "open":
            sc.issues["confirmed"].append((t, c["ticket"]["ticket_id"]))
            sc.mood_sources.add(c["ticket"]["ticket_id"])
            sc.complaints.append((t, c["ticket"]["ticket_id"]))
        sc.person(p, "confirmed", 1, 0, missed=False, needs=("hours", "reschedule"))   # latest summary: no complaint
    elif cls == "complaint_and_overdue":
        sc.person(p, "confirmed", s.between(0, 1), 0)
        t = sc.tick()
        c = sc.add_call(t, p, need="hours", ticket_status="open", categories=("complaint",))
        sc.tag("confirmed", t, c["call"]["call_id"], c["summary"]["transcript_id"])
        sc.issues["confirmed"].append((t, c["ticket"]["ticket_id"]))
        sc.mood_sources.add(c["ticket"]["ticket_id"])
        sc.complaints.append((t, c["ticket"]["ticket_id"]))
        sc.promise(p, v % 3, "overdue")
    elif cls == "conflict":
        calls = sc.person(p, "confirmed", s.between(2, 3), s.between(0, 1), missed=False)
        target = calls[-1]
        call, summ = target["call"], target["summary"]
        tt = next(r for r in sc.hist["confirmed"] if r[1] == call["call_id"])
        if v % 3 == 0:           # two different summaries under one transcript id: the name is not known
            sc.add(dict(summ, name=q))
            sc.hist["confirmed"].remove(tt)
            sc.hist["possible"].append((tt[0], call["call_id"], None))
            sc.conflicts.add(summ["transcript_id"])
        elif v % 3 == 1:         # an open complaint ticket and a resolved copy of it: neither is used
            tk = target["ticket"]
            tk.update(status="open", categories=["complaint"])
            sc.add(dict(tk, status="resolved", categories=[]))
            sc.conflicts.add(tk["ticket_id"])
        else:                    # an identical copy is the same record: not a conflict
            sc.add(dict(call))
    elif cls == "health_words":
        word = s.pick(HEALTH_WORDS)
        sc.forbidden.append(word)
        sc.records[0]["display_name"] = f"{p} ({word})"
        sc.person(p, "confirmed", s.between(0, 2), s.between(0, 1))
        t = sc.tick()
        if v % 3 == 0:
            c = sc.add_call(t, p, need=f"{word}_consult", text=f"{p} asked about {word} - follow up.")
        elif v % 3 == 1:
            c = sc.add_call(t, p, callback=sc.number, next_action=f"Call back at {sc.number} about the {word} refill.")
        else:
            c = sc.add_call(t, p)
            hq = f"{q.split()[0]} {word.capitalize()}"
            t2 = sc.tick()
            c2 = sc.add_call(t2, hq)
            sc.tag("possible", t2, c2["call"]["call_id"], c2["summary"]["transcript_id"])
        sc.tag("confirmed", t, c["call"]["call_id"], c["summary"]["transcript_id"])
    elif cls == "tenant":
        sc.person(p, "confirmed", s.between(1, 2), s.between(0, 1))
        foreign = sc.add_contact(sc.other_client, sc.number)
        for _ in range(s.between(1, 3)):
            t = sc.tick()
            sc.add_call(t, p, client=sc.other_client, contact=foreign, callback=sc.number,
                        next_action=f"Call back at {sc.number}.", ticket_status="open", categories=("complaint",),
                        need="complaint")
    elif cls == "out_of_order":
        t1 = sc.tick()
        first_need, last_need = ("complaint", "hours") if v % 2 == 0 else ("hours", "complaint")
        a = sc.add_call(t1, p, need=first_need)
        t2 = sc.tick()
        b = sc.add_call(t2, p, need=last_need)
        sc.tag("confirmed", t1, a["call"]["call_id"], a["summary"]["transcript_id"])
        sc.tag("confirmed", t2, b["call"]["call_id"], b["summary"]["transcript_id"])
        if last_need == "complaint":
            sc.mood_sources |= {b["call"]["call_id"], b["summary"]["transcript_id"]}
        # the later call's record is written first: file order is not time order
        sc.records.remove(b["call"])
        sc.records.insert(0, b["call"])
    elif cls == "refused":
        sc.person(p, "confirmed", 1, 1)
        bad = v % 4
        if bad == 0:
            sc.add_call(sc.tick(), p)["call"]["started_at"] = "2026-02-30T10:00:00Z"
        elif bad == 1:
            sc.add({"record_type": "crm_note", "client_id": sc.client, "note_id": sc.new_id("note")})
        elif bad == 2:
            sc.add_call(sc.tick(), p)["call"]["duration_seconds"] = "300"
        else:
            sc.add_call(sc.tick(), p)["call"]["started_at"] = "2026-11-20T10:00:00.000Z"
        sc.refused = True
    elif cls == "busy":
        for _ in range(30):
            sc.person(p, "confirmed", 5, 5, missed=False)
            sc.person(q, "possible", 1, 0, missed=False)
    elif cls == "ghost_ref":     # two calls name one transcript: no summary (record missing) or one (shared)
        sc.person(p, "confirmed", s.between(1, 2), 0, missed=False)
        ref = sc.new_id("tr")
        cids = []
        for _ in range(2):
            t = sc.tick()
            c = sc.add_call(t, None, summarize=False, ref=ref)
            sc.tag("possible", t, c["call"]["call_id"])
            cids.append(c["call"]["call_id"])
        if v % 2:
            sc.add({"record_type": "call_summary", "client_id": sc.client, "transcript_id": ref, "name": p,
                    "callback_number": None, "need": "hours", "urgency": "routine", "next_action": NO_CALLBACK,
                    "low_confidence_flagged": False, "corrected_value_used": False, "possible_emergency": False,
                    "notes": [], "text": f"{p} - hours. {NO_CALLBACK}"})
            sc.shared.append((ref, cids))
        else:
            sc.missing += cids
        sc.person(p, "confirmed", 1, 0, missed=False)
    elif cls == "foreign_ref":   # a call names a summary only another client holds (under the caller's own name)
        sc.person(p, "confirmed", s.between(0, 2), 0, missed=False)
        ref = sc.new_id("tr")
        t = sc.tick()
        c = sc.add_call(t, None, summarize=False, ref=ref)
        sc.tag("possible", t, c["call"]["call_id"])
        sc.missing.append(c["call"]["call_id"])
        sc.add({"record_type": "call_summary", "client_id": sc.other_client, "transcript_id": ref, "name": p,
                "callback_number": sc.number, "need": "complaint", "urgency": "routine",
                "next_action": f"Call back at {sc.number}.", "low_confidence_flagged": False,
                "corrected_value_used": False, "possible_emergency": False, "notes": [], "text": "x"})
    elif cls == "future_dated":  # records dated after now: never shown, never keep a promise, counted
        sc.person(p, "confirmed", s.between(1, 2), s.between(0, 1), missed=False)
        if v % 2:
            sc.promise(p, 0, "overdue")
        else:
            sc.now = sc.tick(60, 3600)
        later = sc.now
        for kind in ("call", "text", "outbound", "ticket")[: 2 + v % 3]:
            later += s.between(1, 86400)
            if kind == "call":
                c = sc.add_call(later, p, need="complaint", ticket_status="open", categories=("complaint",))
                sc.future += [c["call"]["call_id"], c["ticket"]["ticket_id"]]
            elif kind == "text":
                fresh = sc.text_ticket is None             # its texts ticket is created now, dated after now too
                sc.future.append(sc.add_text(later)["message_id"])
                if fresh:
                    sc.future.append(sc.text_ticket)
            elif kind == "outbound":
                c = sc.add_call(later, None, summarize=False, direction="outbound", outcome="answered", ticket=False)
                sc.future.append(c["call"]["call_id"])
            else:
                sc.future.append(sc.add_ticket(sc.client, sc.contact, later, "open", ("complaint",))["ticket_id"])
    elif cls == "reversed_order":   # two open complaints, records written newest first
        sc.person(p, "confirmed", s.between(0, 1), 0, missed=False)
        for _ in range(2):
            t = sc.tick()
            c = sc.add_call(t, p, need="hours", ticket_status="open", categories=("complaint",))
            sc.tag("confirmed", t, c["call"]["call_id"], c["summary"]["transcript_id"])
            sc.issues["confirmed"].append((t, c["ticket"]["ticket_id"]))
            sc.mood_sources.add(c["ticket"]["ticket_id"])
            sc.complaints.append((t, c["ticket"]["ticket_id"]))
        sc.person(p, "confirmed", 1, 0, missed=False, needs=("hours",))
        sc.records.reverse()
    if sc.now is None:
        sc.now = sc.tick(60, 3 * 86400)


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    plan = [(c, v) for c in CLASSES for v in range(BUSY_COUNT if c == "busy" else PER_CLASS)]
    plan = root.child("order").shuffled(plan)
    scenarios, key = [], []
    for n, (cls, v) in enumerate(plan):
        sc = _Scenario(seed, n, root.child(f"s{n}"))
        _plant(sc, cls, v)
        sid = _id("f7", seed, n)
        records = root.child(f"shuffle{n}").shuffled(sc.records)
        if cls in ("out_of_order", "reversed_order"):   # keep the planted file order for these classes
            records = sc.records
        rows = [dict(r, fixture=common.FIXTURE_LABEL) if isinstance(r, dict) else r for r in records]
        scenarios.append({"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "scenario_id": sid,
                          "request": {"client_id": sc.client, "number": sc.dialled, "confirmed_name": sc.name,
                                      "now": _iso(sc.now)},
                          "records": rows})
        key.append(sc.key(sid, cls) | {"case": cls})
    return scenarios, key
