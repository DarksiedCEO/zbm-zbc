"""The desk after its disk came back from a backup (notes: BACKUP.md; ADR 0056).

The ledger holds a line of text for each record of this desk. ``told`` makes it; for the records that count it names
the order, the call or the act; never an address, a token or an amount. ``lost`` reads from it what was done after the
backup. ``Lost`` keeps that for the job, and ``stands_in_the_way`` is asked before anything is done that may have been
done already. What Finance and Compliance made is not in here: they are asked again under the same request id."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from book import Job

SET = re.compile(r"cold-[0-9a-f]{32}\Z")
MAIL, RUN = "MAIL_BEFORE_THE_RESTORE", "RUN_BEFORE_THE_RESTORE"
MAYBE_MAIL, MAYBE_RUN = "MAIL_IN_DOUBT", "RUN_IN_DOUBT"
ACTS = {
    "stop": "STOP_BEFORE_THE_RESTORE",
    "cancel": "CANCEL_BEFORE_THE_RESTORE",
    "address": "ADDRESS_BEFORE_THE_RESTORE",
}
WORDS = (MAIL, RUN, MAYBE_MAIL, MAYBE_RUN, *ACTS.values())
SEEN = "seen"
_NAME = re.compile(r"[A-Z_]+:[0-9]+:(mail-[a-z0-9-]+|run[0-9]+)\Z")
_LINK = re.compile(r"mail-(pay0|page|report)")  # the mail that brings a private link; a reminder only repeats it
_WORD = re.compile(r"[A-Za-z0-9._:-]{1,100}\Z")
_JOB = re.compile(r"aj-[0-9a-f]{32}\Z")


# ---- the text at the ledger
def told(rec: dict) -> str:
    d, more = rec["data"], ()
    kind = rec["kind"]
    if kind == "job_taken":
        more = (d["job"], d["order_id"], d["client"])
    elif kind == "moved":
        more = (d["job"], d["to"])
    elif kind == "intended" and _NAME.match(d["key"]):
        more = (d["job"], d["key"])
    elif kind == "answered" and _NAME.match(d["key"]):
        more = (d["job"], d["key"], d["answer"])
    elif kind == "act":
        more = (d["job"], d["act"])
    elif kind in ("cancel", "address"):
        more = (d["job"],)
    return " ".join((f"{kind} #{rec['seq']}", *more))


def lost(entries: list[dict]) -> dict:
    """What the lost lines say, for the ``restored`` record. ``clear``: False when one of them cannot be read."""
    calls: dict[tuple[str, str], str] = {}
    acts: dict[str, list[str]] = {}
    orders: dict[str, list[str]] = {}
    came: dict[str, str] = {}
    clear = True
    for e in entries:
        kind, _, *rest = str(e.get("summary") or "").split(" ")
        good = all(_WORD.match(x) for x in rest) and (not rest or _JOB.match(rest[0]) is not None)
        if kind == "job_taken" and len(rest) == 3 and good:
            orders[rest[0]] = rest[1:]
        elif kind == "moved" and len(rest) == 2 and good:
            came[rest[0]] = rest[1]
        elif kind == "intended" and good and len(rest) in (0, 2):
            if rest:
                calls.setdefault((rest[0], rest[1]), "")
        elif kind == "answered" and good and len(rest) in (0, 3):
            if rest:
                calls[rest[0], rest[1]] = rest[2]
        elif kind == "act" and len(rest) == 2 and good:
            if rest[1] in ACTS:
                acts.setdefault(rest[0], []).append(rest[1])
        elif kind in ("cancel", "address") and len(rest) == 1 and good:
            acts.setdefault(rest[0], []).append(kind)
        elif kind in ("job_taken", "moved", "intended", "answered", "act", "cancel", "address"):
            clear = False
    return {
        "calls": [[job, key, answer] for (job, key), answer in sorted(calls.items())],
        "acts": {job: sorted(set(what)) for job, what in sorted(acts.items())},
        "orders": {job: [*names, came.get(job, "TAKEN")] for job, names in sorted(orders.items())},
        "clear": clear,
    }


# ---- what the desk remembers of it
class Lost:
    """Of one desk, built from the log like everything else."""

    def __init__(self) -> None:
        self.sets: set[str] = set()  # the backups this log was restored from
        self.mark = ""  # after a restore: part of the name of each new mail at the provider
        self.calls: dict[str, dict[str, str]] = {}  # job -> "STATE name" -> answer
        self.acts: dict[str, list[str]] = {}
        self.orders: dict[str, list[str]] = {}  # job -> [order id, client, the state it had come to]
        self.doubt: set[str] = set()  # jobs of which nobody knows what was done
        # of these an audit may have been run. A payment of before the restore can settle days later, so this doubt ends only
      
        # with Andre's word, or with a payment page that this log gave: then the payment is a new one
        self.maybe_run: set[str] = set()
        self.same_night = False  # the newest restore: the ledger was as old, so an order can be gone without a trace

    def restored(self, d: dict, open_jobs: list[str]) -> None:
        self.sets.add(d["set"])
        self.mark = "." + d["sealed"][:8]
        for job, key, answer in d["calls"]:
            self.calls.setdefault(job, {})[_plain(key)] = answer
        for job, what in d["acts"].items():
            self.acts[job] = what
        self.orders.update(d["orders"])
        self.same_night = d["doubt"]
        if d["doubt"]:
            self.doubt |= set(open_jobs)
            self.maybe_run |= set(open_jobs)

    def decided(self, job: str, state: str) -> None:
        """Andre said continue: what this state holds back may be done once more."""
        self.acts.pop(job, None)
        self.doubt.discard(job)
        if state == "AUDIT":
            self.maybe_run.discard(job)
        self.forget(job, state)

    def forget(self, job: str, state: str) -> None:
        mine = self.calls.get(job, {})
        for name in [n for n in mine if n.startswith(state + " ")]:
            del mine[name]

    def acted(self, job: str, what: str) -> None:
        """A new act of his takes the place of the lost ones."""
        if what != "seen":
            self.acts.pop(job, None)
        if what == "release":
            self.forget(job, "DELIVERY")


def _plain(key: str) -> str:
    """Tries and numbers differ from one disk to the next; what a call is for does not."""
    state, _, name = key.split(":", 2)
    name = "run" if name.startswith("run") else re.sub(r"-to[0-9]+\Z", "", name)
    return f"{state} {re.sub('mail-report[0-9]+', 'mail-report', name)}"


def stands_in_the_way(seen: Lost, j: Job, name: str) -> str | None:
    """Before a call that this log does not know. ``SEEN``: it went out and need not again. A code: only Andre can say.
    None: go on."""
    if not name.startswith(("mail-", "run")):
        return None
    mail, held = name.startswith("mail-"), seen.calls.get(j.id, {})
    answer = held.get(_plain(j.key(name)))
    links = _LINK.match(name) is not None
    if answer is not None and answer not in ("later", "no"):
        return SEEN if mail and not links and answer == "yes" else MAIL if mail else RUN
    if mail:
        return MAYBE_MAIL if j.id in seen.doubt else None
    return MAYBE_RUN if j.id in seen.doubt | seen.maybe_run else None


def act_lost(seen: Lost, j: Job) -> str | None:
    what = seen.acts.get(j.id)
    return ACTS["stop" if "stop" in what else what[0]] if what else None
