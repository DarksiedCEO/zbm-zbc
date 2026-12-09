"""The re-check's durable state, read back from the evidence ledger (Lane C, AEGIS fix round 1, Dec 9 2026).

ledger-rust is the system of record. It keeps, per event, the payload's SHA-256 and a summary of at most 280
printable ASCII characters (services/ledger-rust/src/event.rs), never the payload itself. Every fact a later re-check
needs is therefore written into the summary of the re-check's own event, in a fixed machine-readable form, and read
back with ``GET /ledger/entries?department=rr_recheck&after_seq=<n>&limit=<n>`` (server.rs ``parse_entries_query``,
``entries_selected``: entries with seq > after_seq, in seq order; fewer than ``limit`` means the end was reached).
No other store holds re-check state: process memory is a cache of what the ledger says.

Result event (``rr_recheck_recorded``, id ``rrc.<key40>.result``, one per (finding, fix, snapshot)):

    rrc2 <status> c=<client16> f=<fixkey16>.<fix32> v=<snap32> q=<req32> t=<taken> e=<evidence> r=<code> a=<after>
         s=<snapshot_id>

- ``c``: the client (hash); ``f``: the fix id's binding key (client, fix id) and its content (finding id, mode, plan,
  applied by, applied at); ``v``: the snapshot's content; ``q``: the request's content. Hashes are SHA-256 prefixes:
  16 hex (64 bits) for keys, 32 hex (128 bits) for contents.
- ``t``: the snapshot's ``taken_at``; ``e``: when the leak evidence happened (the earliest piece), ``?`` when any
  piece carries no time, ``-`` when the leak was not seen. Times are base 36 microseconds since 0001-01-01 UTC (exact).
- ``r``: how a leak-present status was decided: ``P`` the re-detector's own reason (no earlier ``fixed``), ``U`` time
  unknown, ``M`` missed by an earlier re-check, ``B`` back after an earlier ``fixed``; ``-`` otherwise.
- ``a``: the earlier ``fixed`` snapshot a recurrence is counted after (hash of its id), else ``-``.

Supersession event (``rr_recheck_superseded``, id ``rrc.<key40>.v<n>``, n >= 2): a stored leak-present result that
an earlier-dated ``fixed`` re-check, recorded later, changes. Summary ``rrc2s <status> n=<n> r=<code> a=<after>``.
The original event is never rewritten; the latest version is the re-check's current result.

An rr_recheck entry this build cannot read (another format, a gap in versions, the same event id with other content)
stops the reader: ``LedgerStateError``. The caller fails closed.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

EVENT_RESULT = "rr_recheck_recorded"
EVENT_SUPERSEDED = "rr_recheck_superseded"
SUMMARY_MAX = 280
PRESENT_STATUSES = ("not_fixed", "recurred")
REASON_OF_CODE = {"U": "leak_present_time_unknown", "M": "leak_missed_by_earlier_recheck",
                  "B": "leak_back_after_fixed_recheck"}
CODE_OF_REASON = {v: k for k, v in REASON_OF_CODE.items()}
_EPOCH = datetime(1, 1, 1, tzinfo=timezone.utc)
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_SID = r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}"
_T36 = r"[0-9a-z]{1,13}"
_RESULT_SUMMARY = re.compile(
    rf"rrc2 (fixed|not_fixed|recurred|inconclusive) c=([0-9a-f]{{16}}) f=([0-9a-f]{{16}})\.([0-9a-f]{{32}}) "
    rf"v=([0-9a-f]{{32}}) q=([0-9a-f]{{32}}) t=({_T36}) e=(-|\?|{_T36}) r=([-PUMB]) a=(-|[0-9a-f]{{12}}) s=({_SID})")
_SUPERSEDE_SUMMARY = re.compile(r"rrc2s (not_fixed|recurred) n=([1-9][0-9]{0,5}) r=([UMB]) a=(-|[0-9a-f]{12})")
_RESULT_ID = re.compile(r"rrc\.([0-9a-f]{40})\.result")
_VERSION_ID = re.compile(r"rrc\.([0-9a-f]{40})\.v([1-9][0-9]{0,5})")
_SHA = re.compile(r"[0-9a-f]{64}")


class LedgerStateError(Exception):
    """An rr_recheck ledger entry this build cannot read, or one that contradicts what was already read."""


class Unknown:
    """The evidence time is unknown (a piece of evidence carries no time)."""

    def __repr__(self) -> str:
        return "UNKNOWN"


UNKNOWN = Unknown()
EvidenceAt = Union[None, Unknown, datetime]     # None: no leak seen


def sha(obj: object) -> str:
    """SHA-256 hex of the canonical JSON of ``obj``."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def after_hash(snapshot_id: Optional[str]) -> str:
    """The summary's reference to the earlier ``fixed`` snapshot a recurrence counts after (``-`` for none)."""
    return "-" if snapshot_id is None else sha(["after", snapshot_id])[:12]


def encode_time(t: datetime) -> str:
    """Exact base 36 microseconds since 0001-01-01 UTC."""
    n = (t.astimezone(timezone.utc) - _EPOCH) // timedelta(microseconds=1)
    out = ""
    while True:
        n, d = divmod(n, 36)
        out = _DIGITS[d] + out
        if n == 0:
            return out


def decode_time(text: str) -> datetime:
    """The inverse of ``encode_time``; out-of-range values raise LedgerStateError."""
    try:
        return _EPOCH + timedelta(microseconds=int(text, 36))
    except (ValueError, OverflowError):
        raise LedgerStateError("a re-check time on the ledger is out of range") from None


def encode_evidence(at: EvidenceAt) -> str:
    """``-`` (no leak seen), ``?`` (a piece of evidence has no time) or the earliest evidence time."""
    if at is None:
        return "-"
    if isinstance(at, Unknown):
        return "?"
    return encode_time(at)


def _decode_evidence(text: str) -> EvidenceAt:
    if text == "-":
        return None
    if text == "?":
        return UNKNOWN
    return decode_time(text)


@dataclass(frozen=True)
class Version:
    """One version of a re-check's result on the ledger (1: the original; n >= 2: a supersession)."""
    event_id: str
    payload_sha256: str
    status: str
    code: str               # P / U / M / B for a leak-present status, ``-`` otherwise
    after: str              # after_hash of the earlier fixed snapshot, ``-`` for none

    def decision(self) -> tuple[str, str, str]:
        """(status, code, after): what a supersession compares."""
        return self.status, self.code, self.after


@dataclass(frozen=True)
class Facts:
    """What the result event of one re-check fixes for good (the summary's fields)."""
    key40: str
    subject_id: str         # the finding id
    client: str
    fix_key: str
    fix_content: str
    snapshot_content: str
    request: str
    taken_at: datetime
    evidence_at: EvidenceAt
    snapshot_id: str


@dataclass
class Record:
    """One re-check on the ledger: its fixed facts and its versions, oldest first."""
    facts: Facts
    versions: list = field(default_factory=list)

    @property
    def current(self) -> Version:
        """The latest version: the re-check's current result."""
        return self.versions[-1]


def result_summary(f: Facts, status: str, code: str, after: str) -> str:
    """The result event's summary (module docstring); always parses back to the same facts."""
    text = (f"rrc2 {status} c={f.client} f={f.fix_key}.{f.fix_content} v={f.snapshot_content} q={f.request} "
            f"t={encode_time(f.taken_at)} e={encode_evidence(f.evidence_at)} r={code} a={after} s={f.snapshot_id}")
    if len(text) > SUMMARY_MAX or not _RESULT_SUMMARY.fullmatch(text):
        raise LedgerStateError("a re-check summary does not fit the ledger's summary contract")
    return text


def supersede_summary(n: int, status: str, code: str, after: str) -> str:
    """The supersession event's summary."""
    text = f"rrc2s {status} n={n} r={code} a={after}"
    if not _SUPERSEDE_SUMMARY.fullmatch(text):
        raise LedgerStateError("a supersession summary does not fit its contract")
    return text


def result_event_id(key40: str) -> str:
    """The result event's id: one per (finding, fix, snapshot)."""
    return f"rrc.{key40}.result"


def version_event_id(key40: str, n: int) -> str:
    """The id of version ``n`` (>= 2) of a re-check."""
    return f"rrc.{key40}.v{n}"


def _consistent(status: str, code: str, after: str, evidence: str) -> bool:
    if status in ("fixed", "inconclusive"):
        return code == "-" and after == "-"
    if status == "not_fixed":
        return code in ("P", "U", "M") and after == "-" and evidence != "-"
    return code == "B" and after != "-" and evidence not in ("-", "?")


def parse_result(event_id: str, subject_id: str, summary: str, payload_sha256: str) -> tuple[Facts, Version]:
    """The facts and first version of a result event, or LedgerStateError."""
    m_id = _RESULT_ID.fullmatch(event_id)
    m = _RESULT_SUMMARY.fullmatch(summary)
    if m_id is None or m is None or not _SHA.fullmatch(payload_sha256):
        raise LedgerStateError("an rr_recheck result event is not in a format this build reads")
    status, client, fix_key, fix_content, snap, req, t, e, code, after, sid = m.groups()
    if not _consistent(status, code, after, e):
        raise LedgerStateError("an rr_recheck result event contradicts itself")
    facts = Facts(m_id.group(1), subject_id, client, fix_key, fix_content, snap, req, decode_time(t),
                  _decode_evidence(e), sid)
    return facts, Version(event_id, payload_sha256, status, code, after)


def parse_supersede(event_id: str, summary: str, payload_sha256: str) -> tuple[str, int, Version]:
    """(key40, n, version) of a supersession event, or LedgerStateError."""
    m_id = _VERSION_ID.fullmatch(event_id)
    m = _SUPERSEDE_SUMMARY.fullmatch(summary)
    if m_id is None or m is None or not _SHA.fullmatch(payload_sha256) or m_id.group(2) != m.group(2):
        raise LedgerStateError("an rr_recheck supersession event is not in a format this build reads")
    status, n, code, after = m.groups()
    if int(n) < 2 or not _consistent(status, code, after, "x"):
        raise LedgerStateError("an rr_recheck supersession event contradicts itself")
    return m_id.group(1), int(n), Version(event_id, payload_sha256, status, code, after)


@dataclass
class Index:
    """Every rr_recheck record read from the ledger (or written by this process), by key and by pair.

    Not thread-safe: the caller holds its lock around every call."""
    cursor: Optional[int] = None                               # seq of the last ledger entry applied
    records: dict = field(default_factory=dict)                # key40 -> Record
    pairs: dict = field(default_factory=dict)                  # fix_key -> [key40]
    fix_content: dict = field(default_factory=dict)           # fix_key -> fix content hash
    snapshots: dict = field(default_factory=dict)              # (client, snapshot_id) -> snapshot content hash
    per_client: dict = field(default_factory=dict)             # client -> records
    seen: dict = field(default_factory=dict)                   # event_id -> (summary, payload_sha256)

    def apply_entry(self, entry: object) -> None:
        """Apply one ``GET /ledger/entries`` entry of department rr_recheck, or raise LedgerStateError."""
        if not isinstance(entry, dict) or entry.get("kind") != "event":
            raise LedgerStateError("an rr_recheck ledger entry is not an event")
        seq = entry.get("seq")
        if type(seq) is not int or seq < 0 or (self.cursor is not None and seq <= self.cursor):
            raise LedgerStateError("rr_recheck ledger entries are not in seq order")
        fields = [entry.get(k) for k in ("event_id", "event_type", "subject_id", "summary", "payload_sha256")]
        if not all(isinstance(v, str) for v in fields) or entry.get("department") != "rr_recheck":
            raise LedgerStateError("an rr_recheck ledger entry is malformed")
        event_id, event_type, subject_id, summary, payload_sha = fields
        if event_type == EVENT_RESULT:
            self.add_result(*parse_result(event_id, subject_id, summary, payload_sha), summary=summary)
        elif event_type == EVENT_SUPERSEDED:
            key40, n, version = parse_supersede(event_id, summary, payload_sha)
            self.add_version(key40, n, version, summary=summary)
        else:
            raise LedgerStateError("an rr_recheck ledger entry has an event type this build does not read")
        self.cursor = seq

    def _known(self, event_id: str, summary: str, payload_sha: str) -> bool:
        had = self.seen.get(event_id)
        if had is None:
            return False
        if had != (summary, payload_sha):
            raise LedgerStateError("an rr_recheck event id is on the ledger with other content")
        return True

    def add_result(self, facts: Facts, version: Version, *, summary: str) -> None:
        """Add a result event (idempotent for the same event and content)."""
        if self._known(version.event_id, summary, version.payload_sha256):
            return
        if facts.key40 in self.records:
            raise LedgerStateError("two rr_recheck result events for one re-check")
        # The first binding in ledger order stands. One process refuses a contradicting one before it writes
        # (rr_recheck.RecheckService._admit); two processes racing on one id can both write: the later record is
        # kept as recorded (it is on the ledger) and every later request is judged against the first binding.
        self.fix_content.setdefault(facts.fix_key, facts.fix_content)
        self.snapshots.setdefault((facts.client, facts.snapshot_id), facts.snapshot_content)
        self.records[facts.key40] = Record(facts, [version])
        self.pairs.setdefault(facts.fix_key, []).append(facts.key40)
        self.per_client[facts.client] = self.per_client.get(facts.client, 0) + 1
        self.seen[version.event_id] = (summary, version.payload_sha256)

    def add_version(self, key40: str, n: int, version: Version, *, summary: str) -> None:
        """Add a supersession (idempotent for the same event and content); it must be the next version."""
        if self._known(version.event_id, summary, version.payload_sha256):
            return
        rec = self.records.get(key40)
        if rec is None or n != len(rec.versions) + 1 or rec.current.status not in PRESENT_STATUSES:
            raise LedgerStateError("an rr_recheck supersession does not follow its re-check's last version")
        rec.versions.append(version)
        self.seen[version.event_id] = (summary, version.payload_sha256)

    def pair_records(self, fix_key: str) -> list:
        """The records of one (finding, fix), ordered by snapshot time."""
        recs = [self.records[k] for k in self.pairs.get(fix_key, ())]
        return sorted(recs, key=lambda r: (r.facts.taken_at, r.facts.snapshot_id))
