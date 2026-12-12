"""Evidence ledger client for store reads (ADR 0020 section 7; BUILD_CONTRACTS section 2, after seo-py ledger.py).

Record-first: ``rr_store_read_requested`` is on the ledger BEFORE the first outbound byte to a store; without it the
sync stops with LEDGER_UNAVAILABLE and nothing is read. The outcome is recorded as ``rr_store_read_completed`` (the
snapshot is kept only once this is recorded) or ``rr_store_read_failed`` (best effort, with the reason code).

Department ``rr_store`` (not ``revenue_recovery``: that department's ids and formats belong to orchestrator-go, ADR
0003 section 13). Event ids are deterministic (``rrs.<sync_id>.<step>``), so a retried append is the ledger's 200,
never a duplicate. Payloads hold counts, codes, the shop handle and the snapshot digest: never a token, a secret
path, an order line or a customer field. The ledger stores only the payload's SHA-256 and the summary.

One client writes one department: ``rr_store`` by default; the re-check pipeline (``rr_recheck``) builds its own
client for department ``rr_recheck`` (docs/rr/wiring-lane-c.md).

Configuration: ``DETECTION_LEDGER_URL`` and ``DETECTION_LEDGER_TOKEN_FILE`` (``*_FILE`` rules). Unset: every record
fails, so no store can be read (fail closed).

Every call (``record``, ``read_events``) has ONE overall deadline across its tries, 10 s by default (AEGIS
rt-blackout, Dec 11 2026): httpx's timeout is per operation, so a ledger that dripped its answer one byte every 2 s
held a call for as long as it liked. Each try gets the per-operation timeout or what is left of the deadline, whichever
is less, and at the deadline a watchdog shuts the try's connection down whatever it is doing once it is connected
(sending, the TLS handshake, reading headers or body; over http and https). A call cut at its deadline fails like an
unreachable ledger (``LedgerNotRecorded`` / ``LedgerUnreadable``). The request bytes are unchanged. Not bounded by the
deadline: resolving the ledger's host name (the system resolver, before any socket exists); a host name stuck in DNS
holds a try for as long as the resolver takes. Configure the ledger URL with an IP address or a name the resolver
answers locally.

A caller with its own overall deadline (the fixer's per-request deadline, the re-check flight's sync deadline) passes
``budget``: the seconds it has left. It can only shorten the call's own deadline, never lengthen it; no budget left:
the call fails at once without connecting. No ``budget``: the call is exactly as before. ``call_within`` passes it
only to a method that has a ``budget`` parameter (``takes_budget``).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import re
import socket
import threading
import time
from typing import Optional, Protocol

import httpx

from .config import Secret, read_secret_file
from .reasons import StoreError

DEPARTMENT = "rr_store"
ACTOR = "detection_py"
SUMMARY_MAX = 280
_EVENT_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_NAME = re.compile(r"[a-z0-9_]{1,64}")
_SUMMARY = re.compile(r"[\x20-\x7e]{1,280}")


class LedgerNotRecorded(Exception):
    pass


class LedgerConflict(LedgerNotRecorded):
    """The ledger holds this event id with other content (ledger-rust 409): not recorded, and a retry never will be."""


class LedgerUnreadable(Exception):
    """The ledger's entries could not be read (unreachable, refused, or an answer that is not an entry list)."""


READ_PAGE_MAX = 10_000                        # ledger-rust MAX_PAGE (server.rs)


def payload_sha256(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
                          .encode("utf-8")).hexdigest()


class Ledger(Protocol):
    def record(self, event_id: str, event_type: str, subject_id: str, payload: dict, summary: str) -> None: ...


def _check(event_id: str, event_type: str, subject_id: str, summary: str) -> None:
    if not (_EVENT_ID.fullmatch(event_id) and _NAME.fullmatch(event_type) and _EVENT_ID.fullmatch(subject_id)
            and _SUMMARY.fullmatch(summary)):
        raise LedgerNotRecorded("ledger event fails the contract")


def _shut(sock) -> bool:
    """Shut ``sock`` down for both directions; False when it could not be (closed, detached by an ssl wrap)."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        return False
    return True


class _Watchdog:
    """One try's deadline: after ``seconds`` it shuts down every connection the try opened, and any connection the try
    opens later (a connect that completes after the deadline). ``trace`` is httpcore's trace extension: it reports each
    TCP connection's socket and, for https, the TLS socket start_tls wraps it in. ssl's wrap_socket DETACHES the plain
    socket object (AEGIS rt-blackout bx1, Dec 11 2026), so the watchdog keeps its own duplicate of the connection's file
    descriptor (shutdown acts on the connection, not on one descriptor): the cut reaches the connection during the TLS
    handshake and after it. A connection none of whose handles could be shut down is closed instead (best effort) and
    recorded in ``cut_failed``. ``expired`` tells the body reader to stop. ``cancel`` when the try is over: it closes
    the duplicates."""

    def __init__(self, seconds: float) -> None:
        self.expired = threading.Event()
        self.cut_failed = False
        self._socks: list = []
        self._dups: list[socket.socket] = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self.expire)
        self._timer.daemon = True                  # a pending watchdog never keeps the process alive

    def start(self) -> None:
        self._timer.start()

    def cancel(self) -> None:
        self._timer.cancel()
        with self._lock:
            dups = list(self._dups)
        for dup in dups:
            dup.close()

    def track(self, sock) -> None:
        with self._lock:
            self._socks.append(sock)
            late = self.expired.is_set()
        if late:
            self._cut([sock])

    def _cut(self, socks: list) -> None:
        if socks and not any([_shut(s) for s in socks]):
            self.cut_failed = True
            for s in socks:
                try:
                    s.close()
                except OSError:
                    pass

    def expire(self) -> None:
        with self._lock:
            self.expired.set()
            socks = list(self._socks)
        self._cut(socks)

    def trace(self, event: str, info: dict) -> None:
        if event in ("connection.connect_tcp.complete", "connection.start_tls.complete") \
                and info.get("return_value") is not None:
            sock = info["return_value"].get_extra_info("socket")
            if sock is None:
                return
            if event == "connection.connect_tcp.complete" and hasattr(sock, "dup"):
                try:
                    dup = sock.dup()           # survives the ssl wrap that detaches ``sock``
                except OSError:                # no descriptor to spare: the plain socket alone (http still cut)
                    dup = None
                if dup is not None:
                    with self._lock:
                        self._dups.append(dup)
                    self.track(dup)
            self.track(sock)


class HttpLedger:
    def __init__(self, base_url: str, token: Secret, timeout: float = 5.0,
                 transport: Optional[httpx.BaseTransport] = None, department: str = DEPARTMENT,
                 deadline: Optional[float] = None):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("ledger URL must be http(s)")
        if not _NAME.fullmatch(department):
            raise ValueError("ledger department must be [a-z0-9_]{1,64}")
        self._base = base_url.rstrip("/")
        self._department = department
        self._token = token
        self._timeout = timeout
        self._deadline = 2 * timeout if deadline is None else deadline     # one call, all its tries
        if not self._deadline > 0:
            raise ValueError("ledger deadline must be positive")
        self._transport = transport

    def __repr__(self) -> str:
        return f"HttpLedger({self._base!r})"

    @property
    def deadline_s(self) -> float:
        """One call's overall deadline across its tries (seconds)."""
        return self._deadline

    def _end(self, budget: Optional[float]) -> float:
        """The monotonic time this call must end by: its own deadline, shortened by the caller's ``budget``."""
        if budget is not None and (type(budget) not in (int, float) or not math.isfinite(budget)):
            raise ValueError("budget must be a finite number of seconds")
        allowed = self._deadline if budget is None else min(self._deadline, budget)
        return time.monotonic() + allowed

    def _try(self, method: str, path: str, end: float, **kwargs) -> Optional[tuple[int, bytes]]:
        """One try of a call whose deadline is ``end`` (``time.monotonic``): (status, body), or None when the try
        failed (a transport error, or the deadline: the watchdog shut the socket, or the body was still arriving)."""
        remaining = end - time.monotonic()
        if remaining <= 0:
            return None
        watchdog = _Watchdog(remaining)
        watchdog.start()
        try:
            with httpx.Client(timeout=min(self._timeout, remaining), transport=self._transport,
                              trust_env=False) as c:
                with c.stream(method, f"{self._base}{path}", extensions={"trace": watchdog.trace}, **kwargs) as r:
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        if watchdog.expired.is_set() or time.monotonic() > end:
                            return None
                        body += chunk
                    return r.status_code, bytes(body)
        except httpx.HTTPError:
            return None
        finally:
            watchdog.cancel()

    def record(self, event_id, event_type, subject_id, payload, summary, budget: Optional[float] = None) -> None:
        _check(event_id, event_type, subject_id, summary)
        end = self._end(budget)
        body = {"event_id": event_id, "department": self._department, "event_type": event_type, "actor": ACTOR,
                "subject_id": subject_id, "payload_sha256": payload_sha256(payload), "summary": summary}
        for _ in range(2):                        # deterministic id: a retry is idempotent on the ledger
            got = self._try("POST", "/ledger/events", end, json=body,
                            headers={"Authorization": f"Bearer {self._token.reveal()}"})
            if got is None:
                continue
            status = got[0]
            if status in (200, 201):
                return
            if status == 409:
                raise LedgerConflict("the ledger holds this event id with other content")
            if status < 500:
                break
        raise LedgerNotRecorded("the ledger did not record the event")

    def read_events(self, after_seq: Optional[int], limit: int, budget: Optional[float] = None) -> list:
        """One page of this client's department: ``GET /ledger/entries?department=&limit=[&after_seq=]`` (ledger-rust
        sweep F-2: entries with seq > after_seq, in seq order; fewer than ``limit`` means the end). LedgerUnreadable
        on anything but a 200 with a JSON list, within the call's overall deadline."""
        if type(limit) is not int or not 1 <= limit <= READ_PAGE_MAX:
            raise ValueError("limit must be 1-10000")
        if after_seq is not None and (type(after_seq) is not int or after_seq < 0):
            raise ValueError("after_seq must be a non-negative integer")
        end = self._end(budget)
        params = {"department": self._department, "limit": str(limit)}
        if after_seq is not None:
            params["after_seq"] = str(after_seq)
        for _ in range(2):                        # a read has no side effect: one retry on a transport error
            got = self._try("GET", "/ledger/entries", end, params=params,
                            headers={"Authorization": f"Bearer {self._token.reveal()}"})
            if got is None:
                continue
            status, raw = got
            if status != 200:
                break
            try:
                page = json.loads(raw)            # what httpx's Response.json() does with the body
            except ValueError:
                break
            if isinstance(page, list):
                return page
            break
        raise LedgerUnreadable("the ledger's entries could not be read")


def takes_budget(method) -> bool:
    """True when the ledger client's ``method`` has a ``budget`` parameter (``HttpLedger``; not a fake, not a
    subclass that overrides the method without it)."""
    try:
        return "budget" in inspect.signature(method).parameters
    except (TypeError, ValueError):
        return False


def call_within(method, budget: float, *args):
    """Call a ledger client's ``method`` with the caller's ``budget`` (seconds left) when it takes one
    (``takes_budget``), otherwise without it (a fake or an unconfigured ledger: not cut short)."""
    if takes_budget(method):
        return method(*args, budget=budget)
    return method(*args)


class UnconfiguredLedger:
    def __repr__(self) -> str:
        return "UnconfiguredLedger()"

    def record(self, event_id, event_type, subject_id, payload, summary) -> None:
        raise LedgerNotRecorded("evidence ledger not configured")

    def read_events(self, after_seq: Optional[int], limit: int) -> list:
        """No ledger, nothing can be read (fail closed)."""
        raise LedgerUnreadable("evidence ledger not configured")


def ledger_from_env(env, department: str = DEPARTMENT) -> Ledger:
    """The ledger client for ``department`` (default ``rr_store``) from ``DETECTION_LEDGER_URL`` and
    ``DETECTION_LEDGER_TOKEN_FILE``; unset or unreadable: an ``UnconfiguredLedger`` (every record fails closed)."""
    url = (env.get("DETECTION_LEDGER_URL") or "").strip()
    token_file = (env.get("DETECTION_LEDGER_TOKEN_FILE") or "").strip()
    if not url or not token_file:
        return UnconfiguredLedger()
    try:
        return HttpLedger(url, read_secret_file(token_file), department=department)
    except (StoreError, ValueError):
        return UnconfiguredLedger()
