"""Store connections for Revenue Recovery: status, sync, snapshot (ADR 0020 sections 5-7).

- ``status``: what is registered and what snapshot is held. Never makes an outbound call.
- ``sync``: reads one client's store into a minimised in-memory snapshot. Order of checks, every one before the first
  outbound byte: kill switch -> registration (NOT_CONNECTED) -> one sync at a time for this client
  (STORE_SYNC_IN_PROGRESS) -> at most ``RR_STORE_MAX_CONCURRENT_SYNCS`` syncs across clients, default 2
  (STORE_SYNC_CAPACITY) -> the client's daily budget ->
  the credential files -> ``rr_store_read_requested`` on the ledger (record-first). Then token exchange (client
  credentials only), preflight (scopes, shop identity, currency), the orders pages, translation, the size check, and
  ``rr_store_read_completed`` on the ledger; the snapshot replaces the client's previous one only after that record,
  and only if the client's registration (shop, credential reference, approval) is still the one the read used
  (STORE_REGISTRATION_CHANGED otherwise). A completion the ledger did not record is LEDGER_COMPLETION_UNRECORDED:
  the store WAS called, and the read is discarded.
- ``snapshot``: the held snapshot for orchestrator-go's scan. Never makes an outbound call. Refused when the kill
  switch is on, when the client is no longer registered (its snapshot is dropped), or when it is older than the
  client's ``snapshot_max_age_hours`` (dropped: that is the retention rule), and dropped (NOT_SYNCED) when the
  client's current registration names another shop, credential reference or approval than the snapshot was read
  under (``status`` drops it the same way).

Payment checks (docs/rr/failed-payments.md): only when the service was built with ``payment_checks_enabled``
(environment ``RR_STORE_PAYMENT_CHECKS_ENABLED=1``; default off). No new scope and no new query field: the orders
already read are also turned into payment-state records (``store_connector.payments``); the snapshot gains a
``payments`` list, the coverage note a ``payments`` count object and ``failed-payments-v1`` as covered. Off, the
snapshot is exactly as before.

Customer matching for the payment checks (Andre's approval, Dec 9 2026): only when the service was ALSO built with
``payment_customer_matching_enabled`` (environment ``RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED=1``; default off; it
does nothing while the payment checks are off). The orders query then adds ``customer { id }`` and nothing else; the id
is compared during translation only, so a paid order completes only the same customer's attempt, and is never kept
(store_connector/payments.py). Off, every request body, the snapshot, the status and the ledger records are exactly as
before. If Shopify refuses the customer field (an error answer to the customer form: unverified, needs a docs check
which), the read goes on with the plain query, no customer is compared for that read, and the payment counts carry
``customer_matching_not_covered`` with a fixed reason code (the report lists customer matching NOT COVERED).

Tenancy: every map is keyed by client_id; a sync uses only that client's registration and credential; the
connections file refuses one shop under two clients. Snapshots live in process memory only (no disk, nothing
personal in them) and are lost on restart.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

import httpx

from zbm_schema import Order

from . import shopify_models as m
from .compliance import NotConfiguredCompliance, compliance_from_env
from .config import ClientCredentialsRef, Connection, StaticTokenRef, load_connections, read_secret_file
from .ledger import Ledger, LedgerNotRecorded, UnconfiguredLedger
from .payments import AGENT_ID as PAYMENTS_AGENT_ID
from .payments import COVERAGE_WHY as PAYMENTS_COVERAGE_WHY
from .payments import COVERAGE_WHY_CUSTOMER as PAYMENTS_COVERAGE_WHY_CUSTOMER
from .payments import COVERAGE_WHY_CUSTOMER_REFUSED as PAYMENTS_COVERAGE_WHY_CUSTOMER_REFUSED
from .payments import translate_payments
from .net import DnsGate, system_resolve
from .reasons import StoreError
from .shopify_client import ShopifySession
from .translate import agent_coverage, translate

# orchestrator-go caps a detection-py response at 8 MiB (ADR 0001 "Request limits"); the snapshot stays under 7.
MAX_SNAPSHOT_BYTES = 7 * 1024 * 1024
DEFAULT_SYNC_DEADLINE_S = 120.0
DATA_SOURCE = "shopify"
DEFAULT_MAX_CONCURRENT_SYNCS = 2
PAYMENT_CHECKS_ENV = "RR_STORE_PAYMENT_CHECKS_ENABLED"
PAYMENT_CUSTOMER_MATCHING_ENV = "RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED"
CUSTOMER_DATA_NONE = "none collected: no customer, name, email, phone, address or IP was requested"
CUSTOMER_DATA_ID_ONLY = ("customer id only (Order.customer.id), compared during the read to match paid orders to the "
                         "same customer's attempts, then dropped: not kept in the snapshot, the ledger or the "
                         "findings; "
                         "no name, email, phone, address or IP was requested")
# Customer matching on, but Shopify refused the customer field during the read (shopify_client._FormRefused).
CUSTOMER_DATA_ID_REFUSED = ("customer id (Order.customer.id) asked for, but Shopify refused it during the read, so no "
                            "customer was compared; any id received before the refusal was dropped unused: not kept "
                            "in the snapshot, the ledger or the findings; no name, email, phone, address or IP was "
                            "requested")


def payment_checks_enabled(env) -> bool:
    """The switch for the failed-payments check's snapshot records. Anything but exactly "1" is off."""
    return (env.get(PAYMENT_CHECKS_ENV) or "").strip() == "1"


def payment_customer_matching_enabled(env) -> bool:
    """The customer-matching switch of the payment checks. Anything but exactly "1" is off: unset, "", "0", "false",
    and also " 1" or "1\n" (no whitespace is stripped, unlike the payment switch: when in doubt the id is not read)."""
    return env.get(PAYMENT_CUSTOMER_MATCHING_ENV) == "1"


@dataclass(frozen=True)
class Snapshot:
    client_id: str
    snapshot_id: str
    taken_at: datetime
    body: bytes                 # the JSON served to orchestrator-go (orders + coverage), built once
    # The registration the snapshot was read under (AEGIS M1). A snapshot is served only while the client's
    # current registration names the same shop, the same credential reference and the same approval.
    shop: str
    credential: object          # the StaticTokenRef / ClientCredentialsRef (file references, never a secret)
    approval_ref: str


def _registration(conn: Connection) -> tuple:
    return (conn.shop, conn.credential, conn.approval.approval_ref)


def _same_registration(snap: Snapshot, conn: Connection) -> bool:
    return (snap.shop, snap.credential, snap.approval_ref) == _registration(conn)


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


class StoreService:
    def __init__(self, *, connections_file: Optional[str] = None, kill_file: Optional[str] = None,
                 disabled: bool = False, ledger: Optional[Ledger] = None,
                 transport: Optional[httpx.BaseTransport] = None,
                 monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 resolve: Callable[[str, int], list] = system_resolve, dns_gate: Optional[DnsGate] = None,
                 sync_deadline_s: float = DEFAULT_SYNC_DEADLINE_S, new_sync_id: Callable[[], str] = None,
                 max_concurrent_syncs: int = DEFAULT_MAX_CONCURRENT_SYNCS, compliance=None,
                 payment_checks_enabled: bool = False, payment_customer_matching_enabled: bool = False):
        if max_concurrent_syncs < 1:
            raise ValueError("max_concurrent_syncs must be at least 1")
        self._connections_file = connections_file
        self._kill_file = kill_file
        self._disabled = disabled
        self._ledger = ledger if ledger is not None else UnconfiguredLedger()
        self._transport = transport
        self._mono, self._sleep, self._now = monotonic, sleep, now
        self._resolve, self._dns_gate = resolve, dns_gate
        self._deadline = sync_deadline_s
        self._new_sync_id = new_sync_id or (lambda: secrets.token_hex(16))
        # AEGIS L2: one sync at a time PER CLIENT, and at most ``max_concurrent_syncs`` across all clients, so one
        # tenant's slow store cannot hold every other tenant's sync.
        self._client_locks: dict[str, threading.Lock] = {}
        self._sync_slots = threading.BoundedSemaphore(max_concurrent_syncs)
        self.max_concurrent_syncs = max_concurrent_syncs
        self._state = threading.Lock()
        self._snapshots: dict[str, Snapshot] = {}
        self._syncs_today: dict[tuple[str, str], int] = {}
        # ADR 0024: Compliance's current ALLOW before every sync and every snapshot read; unset = refuse every client
        self._compliance = compliance if compliance is not None else NotConfiguredCompliance()
        # docs/rr/failed-payments.md: payment-state records in the snapshot (default off)
        self._payments_enabled = payment_checks_enabled
        # Lane I customer matching: Order.customer.id read only when this AND the payment checks are on (default off)
        self._customer_matching = payment_checks_enabled and payment_customer_matching_enabled

    def __repr__(self) -> str:
        return "StoreService()"

    @classmethod
    def from_env(cls, env) -> "StoreService":
        from .ledger import ledger_from_env
        try:
            deadline = float(env.get("RR_STORE_SYNC_DEADLINE_SECONDS") or DEFAULT_SYNC_DEADLINE_S)
        except ValueError:
            deadline = DEFAULT_SYNC_DEADLINE_S
        try:
            cap = int(env.get("RR_STORE_MAX_CONCURRENT_SYNCS") or DEFAULT_MAX_CONCURRENT_SYNCS)
        except ValueError:
            cap = DEFAULT_MAX_CONCURRENT_SYNCS
        return cls(max_concurrent_syncs=min(max(cap, 1), 16), compliance=compliance_from_env(env),
                   connections_file=(env.get("RR_STORE_CONNECTIONS_FILE") or "").strip() or None,
                   kill_file=(env.get("RR_STORE_KILL_SWITCH_FILE") or "").strip() or None,
                   disabled=(env.get("RR_STORE_READS_DISABLED") or "").strip() == "1",
                   ledger=ledger_from_env(env), sync_deadline_s=min(max(deadline, 10.0), 600.0),
                   payment_checks_enabled=payment_checks_enabled(env),
                   payment_customer_matching_enabled=payment_customer_matching_enabled(env))

    # ---- checks that never leave the process ---------------------------------------------------------------

    def killed(self) -> bool:
        return self._disabled or bool(self._kill_file and os.path.lexists(self._kill_file))

    def _require_activation(self, client_id: str) -> dict:
        """ADR 0024: Compliance's current ALLOW for the client, or StoreError (no store call is made)."""
        try:
            return self._compliance.require_allow(client_id)
        except StoreError:
            raise
        except Exception:  # noqa: BLE001 - any other failure of the port is "unavailable", never a pass
            raise StoreError("COMPLIANCE_UNAVAILABLE") from None

    def _connection(self, client_id: str) -> Connection:
        conns = load_connections(self._connections_file)
        conn = conns.get(client_id)
        if conn is None:
            with self._state:
                self._snapshots.pop(client_id, None)       # deregistered: its data goes too
            raise StoreError("NOT_CONNECTED")
        return conn

    def status(self, client_id: str) -> dict:
        out = {"client_id": client_id, "data_source": DATA_SOURCE, "kill_switch": self.killed()}
        try:
            conn = self._connection(client_id)
        except StoreError as e:
            return {**out, "connected": False, "reason": e.code}
        with self._state:
            snap = self._current(client_id, conn)
        out = {**out, "connected": True, "reason": None, "shop": conn.shop, "credential_kind": conn.credential.kind,
               "budget": conn.budget.model_dump(), "snapshot_id": snap.snapshot_id if snap else None,
               "snapshot_taken_at": snap.taken_at.isoformat() if snap else None}
        if self._payments_enabled:
            out["payment_checks"] = True        # off: the status is exactly what it was before Lane I (AEGIS r1)
        if self._customer_matching:
            out["payment_customer_matching"] = True     # off: absent
        return out

    def snapshot(self, client_id: str) -> bytes:
        if self.killed():
            raise StoreError("STORE_READS_DISABLED")
        conn = self._connection(client_id)
        self._require_activation(conn.client_id)
        with self._state:
            snap = self._current(client_id, conn)
            if snap is None:
                raise StoreError("NOT_SYNCED")
            age_h = (self._now() - snap.taken_at).total_seconds() / 3600.0
            if age_h > conn.budget.snapshot_max_age_hours or age_h < -0.02:
                self._snapshots.pop(client_id, None)
                raise StoreError("SNAPSHOT_STALE")
            return snap.body

    def _current(self, client_id: str, conn: Connection) -> Optional[Snapshot]:
        """The held snapshot, if it was read under the client's CURRENT registration; otherwise it is dropped (the
        shop, credential or approval changed: what was read belongs to the old registration). Caller holds _state."""
        snap = self._snapshots.get(client_id)
        if snap is not None and not _same_registration(snap, conn):
            self._snapshots.pop(client_id, None)
            return None
        return snap

    def _registration_unchanged(self, conn: Connection) -> bool:
        try:
            now = load_connections(self._connections_file).get(conn.client_id)
        except StoreError:
            return False
        return now is not None and _registration(now) == _registration(conn)

    # ---- the sync --------------------------------------------------------------------------------------------

    def sync(self, client_id: str) -> dict:
        if self.killed():
            raise StoreError("STORE_READS_DISABLED")
        conn = self._connection(client_id)
        self._require_activation(conn.client_id)
        with self._state:
            lock = self._client_locks.setdefault(conn.client_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise StoreError("STORE_SYNC_IN_PROGRESS")
        try:
            if not self._sync_slots.acquire(blocking=False):
                raise StoreError("STORE_SYNC_CAPACITY")
            try:
                return self._sync_locked(conn)
            finally:
                self._sync_slots.release()
        finally:
            lock.release()

    def _sync_locked(self, conn: Connection) -> dict:
        now = self._now()
        day = (conn.client_id, now.date().isoformat())
        with self._state:
            if self._syncs_today.get(day, 0) >= conn.budget.syncs_per_day:
                raise StoreError("STORE_BUDGET_EXHAUSTED")
        cred = conn.credential
        if isinstance(cred, StaticTokenRef):
            secrets_held = (read_secret_file(cred.token_file),)
        else:
            assert isinstance(cred, ClientCredentialsRef)
            secrets_held = (read_secret_file(cred.client_id_file), read_secret_file(cred.client_secret_file))
        sync_id = self._new_sync_id()
        base = {"sync_id": sync_id, "client_id": conn.client_id, "platform": "shopify", "shop": conn.shop,
                "api_version": m.API_VERSION, "credential_kind": cred.kind,
                "approval_ref": conn.approval.approval_ref, "requested_at": now.isoformat()}
        try:
            self._ledger.record(f"rrs.{sync_id}.requested", "rr_store_read_requested", conn.client_id, base,
                                f"rrs1 requested client={conn.client_id} shop={conn.shop} v={m.API_VERSION}")
        except LedgerNotRecorded:
            raise StoreError("LEDGER_UNAVAILABLE") from None
        with self._state:
            self._syncs_today[day] = self._syncs_today.get(day, 0) + 1
            for k in [k for k in self._syncs_today if k[1] != day[1]]:
                del self._syncs_today[k]

        session = ShopifySession(conn.shop, deadline_s=self._deadline, transport=self._transport,
                                 monotonic=self._mono, sleep=self._sleep, resolve=self._resolve,
                                 dns_gate=self._dns_gate, kill_check=self.killed)
        failure: Optional[str] = None
        try:
            snap, counts, truncated_by, payments = self._read(conn, now, secrets_held, session)
        except StoreError as e:
            failure = e.code
        except Exception:  # noqa: BLE001 - anything else from the read is a malformed answer
            failure = "STORE_RESPONSE_INVALID"
        if failure is not None:
            # A NEW error, raised outside the except block: no __cause__ / __context__, and no frame of the read on its
            # traceback, so nothing the read held (a customer id, a response's text) is reachable from what sync
            # raises (rt-gremlin, Dec 11 2026: re-raising the client's error kept the pydantic error as __context__).
            self._record_failed(sync_id, conn, failure, session)
            raise StoreError(failure)
        if not self._registration_unchanged(conn):
            # AEGIS M1: re-registered (another shop, credential or approval) or deregistered while reading
            self._record_failed(sync_id, conn, "STORE_REGISTRATION_CHANGED", session)
            raise StoreError("STORE_REGISTRATION_CHANGED")
        st = session.stats
        done = {**base, "snapshot_id": snap.snapshot_id, "snapshot_sha256": hashlib.sha256(snap.body).hexdigest(),
                "orders_read": counts["orders_read"], "orders_analysed": counts["orders_analysed"],
                "requests": st.requests, "pages": st.pages, "cost_points": round(st.cost_points, 2),
                "throttle_waits": st.throttle_waits, "granted_scopes": st.granted_scopes,
                "truncated_by": truncated_by}
        if payments is not None:
            done["payments"] = payments[1]
        try:
            self._ledger.record(f"rrs.{sync_id}.completed", "rr_store_read_completed", conn.client_id, done,
                                f"rrs1 completed client={conn.client_id} snap={snap.snapshot_id} "
                                f"read={counts['orders_read']} analysed={counts['orders_analysed']} "
                                f"pages={st.pages} cost={int(st.cost_points)}")
        except LedgerNotRecorded:
            # AEGIS L1: requests WERE made; the read is discarded because its completion is not on the ledger
            self._record_failed(sync_id, conn, "LEDGER_COMPLETION_UNRECORDED", session)
            raise StoreError("LEDGER_COMPLETION_UNRECORDED") from None
        with self._state:
            stored = self._registration_unchanged(conn)
            if stored:
                self._snapshots[conn.client_id] = snap
        if not stored:
            # the completion is on the ledger but the snapshot was discarded: say so (best effort, outside the lock)
            self._record_failed(sync_id, conn, "STORE_REGISTRATION_CHANGED", session)
            raise StoreError("STORE_REGISTRATION_CHANGED")
        return {"client_id": conn.client_id, "sync_id": sync_id, "snapshot_id": snap.snapshot_id,
                "orders_read": counts["orders_read"], "orders_analysed": counts["orders_analysed"],
                "orders_excluded": counts["orders_excluded"], "truncated_by": truncated_by,
                "pages": st.pages, "cost_points": round(st.cost_points, 2), "throttle_waits": st.throttle_waits}

    def _read(self, conn: Connection, now: datetime, secrets_held: tuple,
              session: ShopifySession) -> tuple[Snapshot, dict, Optional[str], Optional[tuple[list, dict]]]:
        """Token, preflight, the orders pages, translation and the snapshot: (snapshot, counts, truncated_by,
        payments). The nodes read (with a customer id, switch on) live only in this frame."""
        if isinstance(conn.credential, StaticTokenRef):
            session.use_static_token(secrets_held[0])
        else:
            session.exchange_client_credentials(secrets_held[0], secrets_held[1])
        session.preflight()
        read = session.read_orders(now=now, lookback_days=conn.budget.lookback_days,
                                   max_orders=conn.budget.max_orders,
                                   max_cost_points=conn.budget.max_cost_points,
                                   **({"with_customer": True} if self._customer_matching else {}))
        orders, counts = translate(read.orders)
        # Customer matching: only when the read kept the customer form on every page (a refused form: no compare)
        compare = self._customer_matching and read.customer_form_refused is None
        payments = (translate_payments(read.orders, **({"customers": True} if compare else {}))
                    if self._payments_enabled else None)
        if payments is not None and read.customer_form_refused is not None:
            payments[1]["customer_matching_not_covered"] = read.customer_form_refused
        snap = self._build(conn, now, orders, counts, read, payments)
        return snap, counts, read.truncated_by, payments

    def _record_failed(self, sync_id: str, conn: Connection, code: str, session: ShopifySession) -> None:
        payload = {"sync_id": sync_id, "client_id": conn.client_id, "reason": code,
                   "requests": session.stats.requests, "pages": session.stats.pages}
        try:
            self._ledger.record(f"rrs.{sync_id}.failed", "rr_store_read_failed", conn.client_id, payload,
                                f"rrs1 failed client={conn.client_id} reason={code} "
                                f"requests={session.stats.requests}")
        except Exception:  # noqa: BLE001, S110 - best effort: the sync already failed; its requested record stands
            pass

    def _build(self, conn: Connection, now: datetime, orders: list[Order], counts: dict, read,
               payments: Optional[tuple[list, dict]] = None) -> Snapshot:
        created = [o.placed_at for o in orders]
        window = {
            "requested_start": read.window_start.isoformat(),
            "lookback_days": read.lookback_days,
            "lookback_limited_by_scope": read.lookback_limited_by_scope,
            "truncated_by": read.truncated_by,
            "oldest_order_read": min(n.createdAt for n in read.orders).isoformat() if read.orders else None,
            "newest_order_read": max(n.createdAt for n in read.orders).isoformat() if read.orders else None,
            "oldest_order_analysed": min(created).isoformat() if created else None,
            "newest_order_analysed": max(created).isoformat() if created else None,
        }
        refused = getattr(read, "customer_form_refused", None)
        customer_data = (CUSTOMER_DATA_NONE if not self._customer_matching
                         else CUSTOMER_DATA_ID_REFUSED if refused is not None else CUSTOMER_DATA_ID_ONLY)
        coverage = {"data_source": DATA_SOURCE, "shop": conn.shop, "api_version": m.API_VERSION,
                    "taken_at": now.isoformat(), "window": window, "counts": counts, "agents": agent_coverage(),
                    "customer_data": customer_data}
        hashed = {"client_id": conn.client_id, "orders": [o.model_dump(mode="json") for o in orders],
                  "coverage": coverage}
        if payments is not None:
            records, payment_counts = payments
            why = (PAYMENTS_COVERAGE_WHY if not self._customer_matching
                   else PAYMENTS_COVERAGE_WHY_CUSTOMER_REFUSED if refused is not None
                   else PAYMENTS_COVERAGE_WHY_CUSTOMER)
            coverage["agents"][PAYMENTS_AGENT_ID] = {"covered": True, "why": why}
            coverage["payments"] = payment_counts
            hashed["payments"] = [r.model_dump(mode="json") for r in records]
        digest = hashlib.sha256(_canonical(hashed)).hexdigest()
        snapshot_id = f"snap-{digest[:24]}"
        body = _canonical({**hashed, "snapshot_id": snapshot_id, "data_source": DATA_SOURCE})
        if len(body) > MAX_SNAPSHOT_BYTES:
            raise StoreError("STORE_SNAPSHOT_TOO_LARGE")
        return Snapshot(client_id=conn.client_id, snapshot_id=snapshot_id, taken_at=now, body=body, shop=conn.shop,
                        credential=conn.credential, approval_ref=conn.approval.approval_ref)


