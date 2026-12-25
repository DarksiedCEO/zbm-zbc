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
  client's ``snapshot_max_age_hours`` (from the end of a read of many steps; dropped: that is the retention rule),
  and dropped (NOT_SYNCED) when the client's current registration names another shop, credential reference or approval
  than the snapshot was read under (``status`` drops it the same way).

Catalog reads (docs/adr/0020-amendment-draft-read-catalog.md): only when the service was built with
``catalog_reads_enabled`` (environment ``RR_STORE_CATALOG_READS_ENABLED=1``) AND the connection says
``catalog_reads: true``. Then the same session, after the orders, reads products, collections and menus within the
same deadline and cost budget; the snapshot gains a ``catalog`` object and the coverage note lists
``broken-store-flows-v1`` as covered. Otherwise nothing changes: no catalog query is sent, the token must hold only
the order scopes, and the snapshot has no ``catalog``.

Refund checks (docs/rr/refund-anomalies.md): only when the service was built with ``refund_checks_enabled``
(environment ``RR_STORE_REFUND_CHECKS_ENABLED=1``; default off). No new scope and no new query field: the orders
already read are also turned into refund records (``store_connector.refunds``); the snapshot gains a ``refunds``
list, the coverage note a ``refunds`` count object and ``refund-anomalies-v1`` as covered. If the records would
push the snapshot over its size cap they are dropped and the check is listed NOT COVERED with the reason (the other
checks keep their data). Off, the snapshot is exactly as before.

Coupon checks (docs/rr/coupon-leaks.md): only when the service was built with ``coupon_checks_enabled`` (environment
``RR_STORE_COUPON_CHECKS_ENABLED=1``; default off). No new scope and no new query field: the orders already read are
also turned into discount-code use records (``store_connector.coupons``); the snapshot gains a ``coupon_uses`` list,
the coverage note a ``coupon_uses`` count object and ``coupon-leaks-v1`` (covered, or not with the reason), and the
status a ``coupon_checks: true`` key. Off, the snapshot and the status are exactly as before.

Revenue-anomaly check (docs/rr/revenue-anomalies.md): only when the service was built with
``revenue_anomaly_checks_enabled`` (environment ``RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED=1``; default off). No new
scope and no new query field: the orders already read are also turned into per-order revenue records
(``store_connector.revenue``); the snapshot gains a ``revenue_orders`` list, the coverage note a ``revenue`` object
(counts, ``complete_from``, the store time zone, how many store days the read lets the check judge) and
``revenue-anomalies-v1`` (NOT covered, with the reason, when the registered time zone cannot be resolved or no store
day can be judged). Off, the snapshot is exactly as before.

Shipping-fee checks (Lane N, docs/rr/shipping-and-fee-leaks.md): only when the service was built with
``shipping_fee_checks_enabled`` (environment ``RR_STORE_SHIPPING_FEE_CHECKS_ENABLED=1``; default off) AND for a client
whose connection entry configures at least one shipping-fee rule (the second switch). Then the orders are read with
``ORDERS_QUERY_SHIPPING_FEE`` (PROPOSED ADR 0020 amendment), each order also becomes a shipping-fee record
(``store_connector.shipping_fee``), and the snapshot gains ``shipping_fee`` (the records), ``shipping_fee_rules`` (the
client's rules) and the coverage note ``shipping_fee`` (counts) and the agent's row. With the environment switch on,
the rules are part of the registration a snapshot is read under (adding, changing or removing them drops it). For a
client without a configured rule, or with the switch off, the query, snapshot and ledger payload are exactly as
before.


Payment checks (docs/rr/failed-payments.md): only when the service was built with ``payment_checks_enabled``
(environment ``RR_STORE_PAYMENT_CHECKS_ENABLED=1``; default off). No new scope and no new query field: the orders
already read are also turned into payment-state records (``store_connector.payments``); the snapshot gains a
``payments`` list, the coverage note a ``payments`` count object and ``failed-payments-v1`` as covered. Off, the
snapshot is exactly as before.

The audit's own order fields (red team round 2: L7, L8, L14): with the payment or the catalog checks on, the orders
query also asks when an order last changed (``updatedAt``), which variant a line is and whether it is a gift card. Each
of the three may be refused by Shopify without the others: what is missing is named in the coverage note
(``order_fields_refused``) and every rule that needs it has its safe answer (order_view.py, payments.py, translate.py).

Customer matching for the payment checks (Andre's approval, Dec 9 2026): only when the service was ALSO built with
``payment_customer_matching_enabled`` (environment ``RR_STORE_PAYMENT_CUSTOMER_MATCHING_ENABLED=1``; default off; it
does nothing while the payment checks are off). The orders query then adds ``customer { id }`` and nothing else; the id
is compared during translation only, so a paid order completes only the same customer's attempt, and is never kept
(store_connector/payments.py). Off, every request body, the snapshot, the status and the ledger records are exactly as
before. If Shopify refuses the customer field (an error answer to the customer form: unverified, needs a docs check
which), the read goes on with the plain query, no customer is compared for that read, and the payment counts carry
``customer_matching_not_covered`` with a fixed reason code (the report lists customer matching NOT COVERED).

Long reads (docs/rr/contracts/store-read.md): one sync is one step of a read. A step that reaches its deadline keeps
every page it got (progress.py) and answers STORE_READ_NOT_FINISHED; the next sync goes on from there, as the same read:
one snapshot, one budget of points and orders, one read of the day. The snapshot's ``taken_at`` is the moment the read
was opened.

Tenancy: every map is keyed by client_id; a sync uses only that client's registration and credential; the
connections file refuses one shop under two clients. Snapshots live in process memory only (no disk, nothing
personal in them) and are lost on restart; the pages of a read that is not finished too, unless a folder and a key are
set for them (progress.py).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx

from zbm_schema import Order
from zbm_schema.account import NAMES_FIELD
from zbm_schema.money_moved import orders_without_figure
from zbm_schema.revenue import resolve_timezone, timezone_well_formed
from zbm_schema.shipping_fee import ShippingFeeRules

from . import accounts as check_accounts
from . import hand_over
from . import order_view
from . import orders_query as oq
from . import shopify_models as m
from .compliance import NotConfiguredCompliance, compliance_from_env
from zbm_schema.catalog import (MAX_CATALOG_COLLECTIONS, MAX_CATALOG_MENUS, MAX_CATALOG_PRODUCTS, StoreCatalog,
                                catalog_gaps)

from .catalog import translate_catalog
from .config import (HARD_MAX_SNAPSHOT_AGE_HOURS, ClientCredentialsRef, Connection, StaticTokenRef,
                     catalog_reads_enabled, load_connections, read_secret_file)
from .coupons import AGENT_ID as COUPON_AGENT_ID
from .coupons import COVERAGE_WHY as COUPON_COVERAGE_WHY
from .coupons import COVERAGE_WHY_OVER_CAP as COUPON_COVERAGE_WHY_OVER_CAP
from .coupons import translate_coupon_uses
from .ledger import Ledger, LedgerNotRecorded, UnconfiguredLedger
from .payments import AGENT_ID as PAYMENTS_AGENT_ID
from .payments import COVERAGE_WHY as PAYMENTS_COVERAGE_WHY
from .payments import COVERAGE_WHY_CUSTOMER as PAYMENTS_COVERAGE_WHY_CUSTOMER
from .payments import COVERAGE_WHY_CUSTOMER_NONE as PAYMENTS_COVERAGE_WHY_CUSTOMER_NONE
from .payments import COVERAGE_WHY_CUSTOMER_REFUSED as PAYMENTS_COVERAGE_WHY_CUSTOMER_REFUSED
from .payments import translate_payments
from .progress import MemoryShelf, OpenRead, shelf_from_env
from .net import DnsGate, system_resolve
from .reasons import StoreError
from .refunds import AGENT_ID as REFUNDS_AGENT_ID
from .refunds import COVERAGE_WHY as REFUNDS_COVERAGE_WHY
from .refunds import TOO_LARGE_WHY as REFUNDS_TOO_LARGE_WHY
from .refunds import translate_refunds
from .revenue import AGENT_ID as REVENUE_AGENT_ID
from .revenue import complete_from, revenue_facts, translate_revenue, unusable_facts
from .shipping_fee import AGENT_ID as SHIPPING_FEE_AGENT_ID
from .shipping_fee import coverage_entry as shipping_fee_coverage
from .shipping_fee import translate_shipping_fee
from .shopify_client import ShopifySession, refuse_when_most_are
from .translate import agent_coverage, payment_state, translate

# orchestrator-go caps a detection-py response at 8 MiB (ADR 0001 "Request limits"); the snapshot stays under 7.
MAX_SNAPSHOT_BYTES = 7 * 1024 * 1024
DEFAULT_SYNC_DEADLINE_S = 120.0
DATA_SOURCE = "shopify"
DEFAULT_MAX_CONCURRENT_SYNCS = 2
# orchestrator-go takes at most this many records of one kind in a snapshot (MaxSnapshotOrders), a check this many in
# one request (api.MAX_BATCH_ITEMS).
MAX_HANDED_OVER = hand_over.MAX_RECORDS
# After these a read that kept pages is still good: the next sync goes on with it. After any other word it is kept only
# if this step brought pages (one bad answer after an hour of reading), so nothing that never works is tried for ever.
GOES_ON = frozenset({"STORE_DEADLINE_EXCEEDED", "STORE_UNAVAILABLE", "STORE_THROTTLED", "STORE_READS_DISABLED",
                     "STORE_AUTH_REFUSED", "STORE_SHOP_UNAVAILABLE", "LEDGER_COMPLETION_UNRECORDED"})
ENDS = frozenset({"STORE_REGISTRATION_CHANGED", "STORE_SHOP_MISMATCH", "STORE_SNAPSHOT_TOO_LARGE",
                  "STORE_API_VERSION_MISMATCH", "STORE_CURRENCY_UNSUPPORTED"})
# What a read costs, for the answer before anybody pays (measure). No order counts as less than POINTS_PER_ORDER
# (measured with the made-up store of tests/_metered_shopify.py: about 18 points an order of two lines, 30 of five;
# pages of 2 orders, 0.3 s each). One of many lines costs more, so Shopify's own price of SAMPLE orders of this store,
# spread over the window, counts as soon as it is higher, with room for larger orders than those and for the second look
# at what changed (at most a quarter of the read). Products are priced in the same way by the first PRODUCTS_SEEN.
POINTS_PER_ORDER, SECONDS_PER_ORDER, USUAL_RATE = 40, 0.25, 100.0
SAMPLE, ROOM, PRODUCTS_SEEN = 10, 1.5, 10
MEASURES_PER_DAY = 24
STEP_PAUSE_S = 120.0                    # between two steps: what the audit job waits
MEASURE_S = 30.0                        # for one count; the audit job stops listening after 60
NEVER_READABLE = frozenset({"STORE_CURRENCY_UNSUPPORTED", "STORE_SHOP_MISMATCH", "STORE_QUERY_TOO_COSTLY"})
TOO_MANY_WHY = ("not checked: this check has to see all orders at once and takes at most "
                f"{MAX_HANDED_OVER:,} of them, and this read holds more")
CATALOG_AGENT_ID = "broken-store-flows-v1"
REFUND_CHECKS_ENV = "RR_STORE_REFUND_CHECKS_ENABLED"


def refund_checks_enabled(env) -> bool:
    """The switch for the refund-anomaly check's snapshot records. Anything but exactly "1" is off."""
    return (env.get(REFUND_CHECKS_ENV) or "").strip() == "1"


COUPON_CHECKS_ENV = "RR_STORE_COUPON_CHECKS_ENABLED"


def coupon_checks_enabled(env) -> bool:
    """The switch for the coupon-leak check's snapshot records. Anything but exactly "1" (spaces aside) is off."""
    return (env.get(COUPON_CHECKS_ENV) or "").strip() == "1"


REVENUE_CHECKS_ENV = "RR_STORE_REVENUE_ANOMALY_CHECKS_ENABLED"


def revenue_anomaly_checks_enabled(env) -> bool:
    """The switch for the revenue-anomaly check's snapshot records. Anything but exactly "1" is off."""
    return (env.get(REVENUE_CHECKS_ENV) or "").strip() == "1"


SHIPPING_FEE_CHECKS_ENV = "RR_STORE_SHIPPING_FEE_CHECKS_ENABLED"


def shipping_fee_checks_enabled(env) -> bool:
    """The switch for the shipping-fee query and records (Lane N). Anything but exactly "1" is off."""
    return (env.get(SHIPPING_FEE_CHECKS_ENV) or "").strip() == "1"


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
# Customer matching on and the field given on every page, but no order of the read named a customer (guest checkouts
# only, rt-counterfeit Dec 11 2026): nothing was compared.
CUSTOMER_DATA_ID_NONE_GIVEN = ("customer id (Order.customer.id) asked for, but no order in this read named a customer "
                               "(guest checkouts), so no customer was compared and none is kept in the snapshot, the "
                               "ledger or the findings; no name, email, phone, address or IP was requested")
# Order identity within one read (store_connector.order_view): a check whose figures compare an order with the rest of
# the store is NOT COVERED when any order's copies in the read disagree (leaving one out can raise another figure).
ORDER_COPIES_CONFLICT_WHY = ("not checked for this read (order_copies_conflict): {n} order(s) came back more than once "
                             "with copies that disagree (paged reads are not a transaction), and this check compares "
                             "each order with the rest of the store, so leaving them out could raise another figure; "
                             "no figure is given until a read is consistent")


def payment_checks_enabled(env) -> bool:
    """The switch for the failed-payments check's snapshot records. Anything but exactly "1" is off."""
    return (env.get(PAYMENT_CHECKS_ENV) or "").strip() == "1"


def payment_customer_matching_enabled(env) -> bool:
    """The customer-matching switch of the payment checks. Anything but exactly "1" is off: unset, "", "0", "false",
    and also " 1" or "1\n" (no whitespace is stripped, unlike the payment switch: when in doubt the id is not read)."""
    return env.get(PAYMENT_CUSTOMER_MATCHING_ENV) == "1"


def sync_deadline(env) -> float:
    """The seconds one step of a read may take, 10 to 600."""
    try:
        deadline = float(env.get("RR_STORE_SYNC_DEADLINE_SECONDS") or DEFAULT_SYNC_DEADLINE_S)
    except ValueError:
        deadline = DEFAULT_SYNC_DEADLINE_S
    if not math.isfinite(deadline):         # Falcon sweep C2-01: nan passes min/max; nan and inf mean the default
        deadline = DEFAULT_SYNC_DEADLINE_S
    return min(max(deadline, 10.0), 600.0)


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
    catalog_reads: bool = False  # the connection's catalog_reads flag it was read under (part of the registration)
    # docs/rr/refund-anomalies.md: the refund counts the coverage note carries (None when the switch is off)
    refund_counts: Optional[dict] = None

    # Lane N: the shipping-fee rules the snapshot's records were built for, when the switch was on (None otherwise:
    # the rules are then not part of the registration).
    shipping_fee_rules: Optional[tuple] = None
    # When the read ended: from then on it may be kept for ``snapshot_max_age_hours``. A read of many steps speaks for
    # the moment it was opened, and may take longer than that. None: ``taken_at``.
    ready_at: Optional[datetime] = None


def _registration(conn: Connection, with_rules: bool = False) -> tuple:
    base = (conn.shop, conn.credential, conn.approval.approval_ref, conn.catalog_reads)
    return base + ((conn.shipping_fee_rules,),) if with_rules else base


def _same_registration(snap: Snapshot, conn: Connection) -> bool:
    if (snap.shop, snap.credential, snap.approval_ref, snap.catalog_reads) != _registration(conn):
        return False
    return snap.shipping_fee_rules is None or snap.shipping_fee_rules == (conn.shipping_fee_rules,)


def _canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _progress(read: OpenRead) -> dict[str, int | None]:
    """How far a read is, and how many seconds of asking are left by what its own orders cost so far (without the
    caller's pauses between steps); None while Shopify has not said how many orders there are."""
    done, expected = len(read.ids), read.notes.get("expected")
    left = None
    if expected is not None:
        each = max(read.spent["cost_points"] / done if done else POINTS_PER_ORDER, 1.0)
        seconds = max(each / (read.notes.get("rate") or USUAL_RATE), SECONDS_PER_ORDER)
        left = math.ceil(max(0, expected - done) * seconds)
    return {"orders_read": done, "orders_expected": expected, "seconds_left": left}


def _known_zone(name: Optional[str]) -> bool:
    return name is not None and timezone_well_formed(name) and resolve_timezone(name) is not None


def _strict_bools(**switches) -> None:
    """C1: refuse (TypeError, naming the switch) any switch value that is not exactly True or False. Local copy: move
    to zbm_guards.strict_bool when claude/rr-guards-1-20261211 merges."""
    for name, value in switches.items():
        if type(value) is not bool:
            raise TypeError(f"StoreService switch {name} must be a bool (True or False), got {type(value).__name__}")


class StoreService:
    def __init__(self, *, connections_file: Optional[str] = None, kill_file: Optional[str] = None,
                 disabled: bool = False, ledger: Optional[Ledger] = None,
                 transport: Optional[httpx.BaseTransport] = None,
                 monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 resolve: Callable[[str, int], list] = system_resolve, dns_gate: Optional[DnsGate] = None,
                 sync_deadline_s: float = DEFAULT_SYNC_DEADLINE_S, new_sync_id: Callable[[], str] = None,
                 max_concurrent_syncs: int = DEFAULT_MAX_CONCURRENT_SYNCS, compliance=None,
                 catalog_reads_enabled: bool = False, refund_checks_enabled: bool = False,
                 coupon_checks_enabled: bool = False, revenue_anomaly_checks_enabled: bool = False,
                 shipping_fee_checks_enabled: bool = False, payment_checks_enabled: bool = False,
                 payment_customer_matching_enabled: bool = False, shelf: Optional[MemoryShelf] = None):
        if max_concurrent_syncs < 1:
            raise ValueError("max_concurrent_syncs must be at least 1")
        # C1 (round 2, rt-gremlin G2/G3): every switch must be a real bool, refused HERE with an error naming it. A
        # falsy non-bool used to reach read_orders' own check mid-sync and be reported as STORE_RESPONSE_INVALID (a
        # "bad Shopify answer"); a string meaning off ("0", "false") used to turn customer matching ON. Local strict
        # check: move to zbm_guards.strict_bool when claude/rr-guards-1-20261211 merges.
        _strict_bools(disabled=disabled, catalog_reads_enabled=catalog_reads_enabled,
                      refund_checks_enabled=refund_checks_enabled, coupon_checks_enabled=coupon_checks_enabled,
                      revenue_anomaly_checks_enabled=revenue_anomaly_checks_enabled,
                      shipping_fee_checks_enabled=shipping_fee_checks_enabled,
                      payment_checks_enabled=payment_checks_enabled,
                      payment_customer_matching_enabled=payment_customer_matching_enabled)
        # Falcon sweep C2-01 (class C2): the deadline is checked here, never first inside a sync (ShopifySession's
        # 1..900 rule), so a bad value can never fail a sync after its requested event and budget slot are spent.
        if isinstance(sync_deadline_s, bool) or not isinstance(sync_deadline_s, (int, float)) \
                or not 1.0 <= sync_deadline_s <= 900.0:
            raise ValueError("sync_deadline_s must be a number of seconds, 1..900")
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
        self._shelf = shelf if shelf is not None else MemoryShelf()      # reads that are not finished (progress.py)
        self._syncs_today: dict[tuple[str, str], int] = {}
        self._measures_today: dict[tuple[str, str], int] = {}
        # ADR 0024: Compliance's current ALLOW before every sync and every snapshot read; unset = refuse every client
        self._compliance = compliance if compliance is not None else NotConfiguredCompliance()
        # ADR 0020 section 3: the global switch for catalog reads (default off)
        self._catalog_enabled = catalog_reads_enabled
        # docs/rr/refund-anomalies.md: refund records in the snapshot (default off)
        self._refunds_enabled = refund_checks_enabled
        # docs/rr/coupon-leaks.md: discount-code use records in the snapshot (default off)
        self._coupons_enabled = coupon_checks_enabled
        # docs/rr/revenue-anomalies.md: per-order revenue records in the snapshot (default off)
        self._revenue_enabled = revenue_anomaly_checks_enabled
        # Lane N (docs/rr/shipping-and-fee-leaks.md): shipping-fee query and records (default off)
        self._ship_fee_enabled = shipping_fee_checks_enabled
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
            cap = int(env.get("RR_STORE_MAX_CONCURRENT_SYNCS") or DEFAULT_MAX_CONCURRENT_SYNCS)
        except ValueError:
            cap = DEFAULT_MAX_CONCURRENT_SYNCS
        return cls(shelf=shelf_from_env(env), max_concurrent_syncs=min(max(cap, 1), 16),
                   compliance=compliance_from_env(env),
                   connections_file=(env.get("RR_STORE_CONNECTIONS_FILE") or "").strip() or None,
                   kill_file=(env.get("RR_STORE_KILL_SWITCH_FILE") or "").strip() or None,
                   disabled=(env.get("RR_STORE_READS_DISABLED") or "").strip() == "1",
                   ledger=ledger_from_env(env), sync_deadline_s=sync_deadline(env),
                   catalog_reads_enabled=catalog_reads_enabled(env),
                   refund_checks_enabled=refund_checks_enabled(env),
                   coupon_checks_enabled=coupon_checks_enabled(env),
                   revenue_anomaly_checks_enabled=revenue_anomaly_checks_enabled(env),
                   shipping_fee_checks_enabled=shipping_fee_checks_enabled(env),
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
            self._shelf.drop(client_id)
            raise StoreError("NOT_CONNECTED",
                             because="CLIENT_NOT_REGISTERED" if self.configured else "CONNECTIONS_NOT_CONFIGURED")
        return conn

    def status(self, client_id: str) -> dict:
        out = {"client_id": client_id, "data_source": DATA_SOURCE, "kill_switch": self.killed()}
        try:
            conn = self._connection(client_id)
        except StoreError as e:
            return {**out, "connected": False, "reason": e.code, **({"because": e.because} if e.because else {})}
        with self._state:
            snap = self._current(client_id, conn)
        # gremlin off_bytes (Lane M): the key exists only when the revenue switch is on, so a switch-OFF status is
        # main's
        revenue = {"revenue_anomaly_checks": True} if self._revenue_enabled else {}
        # Lane A (9bef653): the catalog_reads key exists only with the global switch on, so switch-off status equals
        # main for it (integration X2); with the switch on it says whether THIS connection reads its catalog.
        catalog = {"catalog_reads": self._reads_catalog(conn)} if self._catalog_enabled else {}
        # integration X2 (Lane L): the key exists only when the coupon switch is on, so a switch-OFF status is main's
        coupons = {"coupon_checks": True} if self._coupons_enabled else {}
        result = {**out, "connected": True, "reason": None, "shop": conn.shop,
                  "credential_kind": conn.credential.kind, "budget": conn.budget.model_dump(),
                  **catalog, **coupons, **revenue,
                  "snapshot_id": snap.snapshot_id if snap else None,
                  "snapshot_taken_at": snap.taken_at.isoformat() if snap else None}
        if (read := self._open_read(conn, self._now())) is not None:
            result["read_open"] = {**_progress(read), "opened_at": read.opened_at.isoformat(), "steps": read.steps}
        if self._refunds_enabled:
            # AEGIS (Lane J round 1, item 5): the key exists only when the switch is on; off, the shape is main's.
            result["refund_checks"] = True
        if self._ship_fee_on(conn):         # either switch off: the same keys and bytes as main (Lane N, SN-4)
            result["shipping_fee_checks"] = True
        if self._payments_enabled:
            result["payment_checks"] = True     # off: the status is exactly what it was before Lane I (AEGIS r1)
        if self._customer_matching:
            result["payment_customer_matching"] = True  # off: absent
        return result

    @property
    def configured(self) -> bool:
        """Whether a connections file is configured (unset: every client is NOT_CONNECTED, nothing can be read)."""
        return self._connections_file is not None

    def held_snapshot_id(self, client_id: str) -> Optional[str]:
        """The id of the snapshot held for ``client_id`` under its CURRENT registration, or None. Reads process
        memory and the local connections file only: no Compliance call, no store call, no snapshot data (the
        re-check uses it to confirm its snapshot is still the held one around its ledger write)."""
        try:
            conn = self._connection(client_id)
        except StoreError:
            return None
        with self._state:
            snap = self._current(client_id, conn)
            return snap.snapshot_id if snap else None

    def snapshot(self, client_id: str) -> bytes:
        if self.killed():
            raise StoreError("STORE_READS_DISABLED")
        conn = self._connection(client_id)
        self._require_activation(conn.client_id)
        with self._state:
            snap = self._current(client_id, conn)
            if snap is None:
                raise StoreError("NOT_SYNCED")
            age_h = (self._now() - (snap.ready_at or snap.taken_at)).total_seconds() / 3600.0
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

    def _reads_catalog(self, conn: Connection) -> bool:
        """Catalog reads happen only with the global switch AND the connection's own flag (both default off)."""
        return self._catalog_enabled and conn.catalog_reads

    def _registration_unchanged(self, conn: Connection) -> bool:
        try:
            now = load_connections(self._connections_file).get(conn.client_id)
        except StoreError:
            return False
        with_rules = self._ship_fee_enabled
        return now is not None and _registration(now, with_rules) == _registration(conn, with_rules)

    # ---- the read that is not finished ----------------------------------------------------------------------

    def _binding(self, conn: Connection) -> str:
        """What a kept read belongs to: the registration and everything that decides what is asked. Another one is
        another read. The limits (orders, points) are not in it: they may be raised while a read goes on."""
        groups = oq.groups_for_switches(shipping_fee=self._ship_fee_on(conn), customer=self._customer_matching,
                                        audit=self._payments_enabled or self._reads_catalog(conn))
        return hashlib.sha256(repr((conn.shop, conn.credential, conn.approval.approval_ref, conn.budget.lookback_days,
                                    self._reads_catalog(conn), m.API_VERSION, m.orders_form(groups)[0],
                                    m.CATALOG_QUERIES)).encode()).hexdigest()

    def _open_read(self, conn: Connection, now: datetime) -> Optional[OpenRead]:
        """The client's unfinished read, if it is still of use: under this registration, and going on. One that brings
        pages is never thrown away for its age (red team SIP-2): it ends at its limits of orders and points. One that
        brought none for ``snapshot_max_age_hours`` is deleted: its caller may read many stores in turn, so the wait
        between two steps is not the store's."""
        read = self._shelf.get(conn.client_id)
        if read is None:
            return None
        age_h = (now - read.moved_at).total_seconds() / 3600.0
        if read.head["binding"] != self._binding(conn) or not -0.02 <= age_h <= conn.budget.snapshot_max_age_hours:
            self._shelf.drop(conn.client_id)
            return None
        return read

    def _after_failure(self, conn: Connection, code: str) -> StoreError:
        """What the caller is told, and whether the pages read so far stay."""
        read = self._shelf.get(conn.client_id)
        if read is None:
            return StoreError(code)
        if not any(p.pages for p in read.parts.values()) or code in ENDS or (code not in GOES_ON and not read.fresh):
            self._shelf.drop(conn.client_id)
            return StoreError(code)
        if code == "STORE_DEADLINE_EXCEEDED" and read.fresh:
            return StoreError("STORE_READ_NOT_FINISHED", _progress(read))
        return StoreError(code)

    # ---- the size of a store, before anybody pays ----------------------------------------------------------

    def measure(self, client_id: str, *, scan_ready: bool = True) -> dict:
        """How many orders the window holds and whether one read can take them all. ``readable``: "yes"; "no", with the
        limit in the way, or because a check that the audit needs is off here (``checks`` names those that are on)
        or the scan after the read could not call the checks (``scan_ready`` False, audit_ready.scan_can_ask);
        "unknown" with the reason, which is never a yes. When the size fits, a few orders, products and menus
        are asked for exactly as the read will ask, and dropped: what Shopify refuses then, it refuses before anybody
        has paid; what they cost says whether the whole read fits; and a store without a real order, a product or a menu
        link is a "no", NOTHING_TO_AUDIT, because a question of the report would have nothing to look at (``missing``
        names which). Every rule before the first call to the store is the sync's: kill switch,
        registration, Compliance, ledger first."""
        said = {"client_id": client_id, "orders_in_window": None, "exact": False, "limit": None, "readable": "unknown",
                "reason": None, "read_seconds": None, "steps": None, "checks": [], "missing": []}
        try:
            return {**said, **self._measured(client_id, scan_ready)}
        except StoreError as e:
            return {**said, "readable": "no" if e.code in NEVER_READABLE else "unknown", "reason": e.code}

    def _sized(self, conn: Connection, count: int, exact: bool, rate: Optional[float],
               measured: float = 0.0) -> dict:
        """What the number of orders says. ``measured``: the points of the whole read, by what a few of it cost."""
        limit = conn.budget.max_orders
        points = max(count * POINTS_PER_ORDER, measured)
        seconds = math.ceil(max(points / (rate or USUAL_RATE), count * SECONDS_PER_ORDER))
        steps = max(1, math.ceil(seconds / self._deadline))
        why = ("MORE_ORDERS_THAN_LIMIT" if count > limit
               else "MORE_POINTS_THAN_LIMIT" if points > conn.budget.max_cost_points
               # by its own time alone, without the wait behind other stores: nobody is sold a read of half a day
               else "MORE_TIME_THAN_LIMIT"
               if seconds + (steps - 1) * STEP_PAUSE_S > conn.budget.snapshot_max_age_hours * 1800
               else None if exact else "COUNT_NOT_EXACT")
        return {"orders_in_window": count, "exact": exact, "limit": limit, "reason": why,
                "readable": "yes" if why is None else "unknown" if why == "COUNT_NOT_EXACT" else "no",
                "read_seconds": seconds, "steps": steps}

    def _look_at_a_few(self, session: ShopifySession, conn: Connection, now: datetime, count: int) -> dict:
        """A few of each list with the read's own queries. What would leave a question of the report with nothing to
        look at (``missing``), or without its amounts (``reason``), and what the read costs; any other trouble raises,
        as in the read."""
        most = conn.budget.max_cost_points
        orders = session.sample_orders(now=now, lookback_days=conn.budget.lookback_days, count=count, most=SAMPLE,
                                       max_cost_points=most, shipping_fee=self._ship_fee_on(conn),
                                       with_customer=self._customer_matching)
        before = session.stats.cost_points
        lists = session.read_catalog(max_products=PRODUCTS_SEEN, max_collections=1, max_menus=MAX_CATALOG_MENUS,
                                     max_cost_points=most)
        refuse_when_most_are(len(orders.refused), len(orders.orders) + len(orders.refused))     # the read's own rules
        products, spent = len(translate_catalog(lists)[0].products), session.stats.cost_points - before
        expected = products if lists.products.truncated_by is None else MAX_CATALOG_PRODUCTS
        missing = [name for name, there in (
            ("orders", any(not n.test and n.cancelledAt is None for n in orders.orders)), ("products", products),
            ("menus", any(menu.items for menu in lists.menus.nodes))) if not there]
        return {"missing": missing, "points": count * ROOM * (orders.points_per_order or 0)
                + spent * max(1.0, expected / max(products, 1)),
                "reason": "PAYMENT_METHODS_REFUSED" if oq.ORDER_GATEWAYS in orders.fields_refused else None}

    def audit_checks(self, conn: Connection) -> list[str]:
        """The checks of the client's audit that a read of this store feeds now. Without the payment and the catalog
        checks the report would be refused or lack what was sold (rr_report.scan_accounts)."""
        return [check_accounts.STACKED, *([check_accounts.UNPAID] if self._payments_enabled else ()),
                *([check_accounts.FLOWS] if self._reads_catalog(conn) else ())]

    def _measured(self, client_id: str, scan_ready: bool) -> dict:
        if not self.configured:
            raise StoreError("CONNECTIONS_NOT_CONFIGURED")
        if self.killed():
            raise StoreError("STORE_READS_DISABLED")
        conn = self._connection(client_id)
        checks = self.audit_checks(conn)
        if not scan_ready or set(checks) != set(check_accounts.AUDIT_CHECKS):
            return {"readable": "no", "reason": "AUDIT_CHECKS_OFF", "checks": checks}
        self._require_activation(conn.client_id)
        now = self._now()
        day = (conn.client_id, now.date().isoformat())
        if not self._sync_slots.acquire(blocking=False):
            raise StoreError("STORE_SYNC_CAPACITY")
        try:
            secrets_held = self._secrets(conn)
            with self._state:
                if self._measures_today.get(day, 0) >= MEASURES_PER_DAY:
                    raise StoreError("STORE_BUDGET_EXHAUSTED")
                self._measures_today = {k: n for k, n in self._measures_today.items() if k[1] == day[1]}
                self._measures_today[day] = self._measures_today.get(day, 0) + 1
            measure_id = self._new_sync_id()
            payload = {"measure_id": measure_id, "client_id": conn.client_id, "shop": conn.shop,
                       "approval_ref": conn.approval.approval_ref, "requested_at": now.isoformat()}
            try:
                self._ledger.record(f"rrs.{measure_id}.measured", "rr_store_measure_requested", conn.client_id, payload,
                                    f"rrs1 measure client={conn.client_id} shop={conn.shop}")
            except LedgerNotRecorded:
                raise StoreError("LEDGER_UNAVAILABLE") from None
            session = self._session(conn, self._reads_catalog(conn), min(self._deadline, MEASURE_S))
            failure = None
            try:
                self._sign_in(session, conn, secrets_held)
                counted = session.count_window(now=now, lookback_days=conn.budget.lookback_days,
                                               limit=conn.budget.max_orders + 1)
                said = self._sized(conn, *counted)
                if said["readable"] == "yes":
                    few = self._look_at_a_few(session, conn, now, counted[0])
                    said = self._sized(conn, *counted, measured=few["points"])
                    if few["missing"]:
                        said |= {"readable": "no", "reason": "NOTHING_TO_AUDIT", "missing": few["missing"]}
                    elif said["readable"] == "yes" and few["reason"]:
                        said |= {"readable": "no", "reason": few["reason"]}
            except StoreError as e:
                failure = e.code
            except Exception:  # noqa: BLE001 - as in a sync: anything else is a malformed answer
                failure = "STORE_RESPONSE_INVALID"
            if failure is not None:
                raise StoreError(failure)      # new, outside the except block: nothing of the answer in it
            return said | {"checks": checks}
        finally:
            self._sync_slots.release()

    @staticmethod
    def _secrets(conn: Connection) -> tuple:
        cred = conn.credential
        if isinstance(cred, StaticTokenRef):
            return (read_secret_file(cred.token_file),)
        assert isinstance(cred, ClientCredentialsRef)
        return read_secret_file(cred.client_id_file), read_secret_file(cred.client_secret_file)

    def _session(self, conn: Connection, with_catalog: bool, deadline_s: float) -> ShopifySession:
        return ShopifySession(conn.shop, deadline_s=deadline_s, transport=self._transport, monotonic=self._mono,
                              sleep=self._sleep, resolve=self._resolve, dns_gate=self._dns_gate, clock=self._now,
                              kill_check=self.killed, catalog_reads=with_catalog)

    @staticmethod
    def _sign_in(session: ShopifySession, conn: Connection, secrets_held: tuple, *, zone: bool = False) -> None:
        if isinstance(conn.credential, StaticTokenRef):
            session.use_static_token(secrets_held[0])
        else:
            session.exchange_client_credentials(secrets_held[0], secrets_held[1])
        session.preflight(**({"zone": True} if zone else {}))

    # ---- the sync --------------------------------------------------------------------------------------------

    def sync(self, client_id: str, *, for_audit: bool = False, scan_ready: bool = True) -> dict:
        """One step of a read. ``for_audit``: a client has paid for its report, so a read without all of the audit's
        checks is refused before it costs anything (AUDIT_CHECKS_OFF), and so is one that no scan could follow
        (``scan_ready``, see measure); once that is mended it goes on."""
        if self.killed():
            raise StoreError("STORE_READS_DISABLED")
        conn = self._connection(client_id)
        if for_audit and not (scan_ready and set(self.audit_checks(conn)) == set(check_accounts.AUDIT_CHECKS)):
            raise StoreError("AUDIT_CHECKS_OFF")
        self._require_activation(conn.client_id)
        with self._state:
            lock = self._client_locks.setdefault(conn.client_id, threading.Lock())
        if not lock.acquire(blocking=False):
            raise StoreError("STORE_SYNC_IN_PROGRESS")
        try:
            if not self._sync_slots.acquire(blocking=False):
                raise StoreError("STORE_SYNC_CAPACITY")
            try:
                return self._sync_locked(conn, for_audit)
            finally:
                self._sync_slots.release()
        finally:
            lock.release()

    def _sync_locked(self, conn: Connection, for_audit: bool) -> dict:
        now = self._now()
        self._shelf.tidy(load_connections(self._connections_file),
                         now - timedelta(hours=HARD_MAX_SNAPSHOT_AGE_HOURS))
        going_on = self._open_read(conn, now)
        paid_for = going_on is not None and going_on.fresh > 0   # the step before brought pages: the same read
        day = (conn.client_id, now.date().isoformat())
        with self._state:
            if not paid_for and self._syncs_today.get(day, 0) >= conn.budget.syncs_per_day:
                raise StoreError("STORE_BUDGET_EXHAUSTED")
        secrets_held = self._secrets(conn)
        sync_id = self._new_sync_id()
        base = {"sync_id": sync_id, "client_id": conn.client_id, "platform": "shopify", "shop": conn.shop,
                "api_version": m.API_VERSION, "credential_kind": conn.credential.kind,
                "approval_ref": conn.approval.approval_ref, "requested_at": now.isoformat()}
        if going_on is not None:
            base |= {"read_id": going_on.head["read_id"], "step": going_on.steps + 1}
        try:
            self._ledger.record(f"rrs.{sync_id}.requested", "rr_store_read_requested", conn.client_id, base,
                                f"rrs1 requested client={conn.client_id} shop={conn.shop} v={m.API_VERSION}")
        except LedgerNotRecorded:
            raise StoreError("LEDGER_UNAVAILABLE") from None
        if going_on is not None:
            going_on.begin_step()                    # before the first call: a step that gets nowhere is not free twice
        with self._state:
            self._syncs_today[day] = self._syncs_today.get(day, 0) + (not paid_for)
            for k in [k for k in self._syncs_today if k[1] != day[1]]:
                del self._syncs_today[k]

        with_catalog = self._reads_catalog(conn)
        session = self._session(conn, with_catalog, self._deadline)
        session.count_first = for_audit
        failure: Optional[str] = None
        try:
            snap, counts, truncated_by, payments, extra = self._read(conn, now, secrets_held, session, with_catalog,
                                                                          sync_id)
        except StoreError as e:
            failure = e.code
        except Exception:  # noqa: BLE001 - anything else from the read is a malformed answer
            failure = "STORE_RESPONSE_INVALID"
        if failure is not None:
            # A NEW error, raised outside the except block: no __cause__ / __context__, and no frame of the read on its
            # traceback, so nothing the read held (a customer id, a response's text) is reachable from what sync
            # raises (rt-gremlin, Dec 11 2026: re-raising the client's error kept the pydantic error as __context__).
            told = self._after_failure(conn, failure)
            self._record_failed(sync_id, conn, told.code, session)
            raise told
        if not self._registration_unchanged(conn):
            # AEGIS M1: re-registered (another shop, credential or approval) or deregistered while reading
            self._shelf.drop(conn.client_id)
            self._record_failed(sync_id, conn, "STORE_REGISTRATION_CHANGED", session)
            raise StoreError("STORE_REGISTRATION_CHANGED")
        st = session.stats
        done = {**base, "snapshot_id": snap.snapshot_id, "snapshot_sha256": hashlib.sha256(snap.body).hexdigest(),
                "orders_read": counts["orders_read"], "orders_analysed": counts["orders_analysed"],
                "requests": st.requests, "pages": st.pages, "cost_points": round(st.cost_points, 2),
                "throttle_waits": st.throttle_waits, "granted_scopes": st.granted_scopes,
                "truncated_by": truncated_by}
        # catalog, refunds, coupon_uses, revenue, shipping_fee: present only for the checks switched on (as before)
        done.update(extra)
        if payments is not None:
            done["payments"] = payments[1]
        try:
            self._ledger.record(f"rrs.{sync_id}.completed", "rr_store_read_completed", conn.client_id, done,
                                f"rrs1 completed client={conn.client_id} snap={snap.snapshot_id} "
                                f"read={counts['orders_read']} analysed={counts['orders_analysed']} "
                                f"pages={st.pages} cost={int(st.cost_points)}")
        except LedgerNotRecorded:
            # AEGIS L1: requests WERE made; there is no snapshot because its completion is not on the ledger. The pages
            # stay with the open read, so the next sync asks the store for nothing it already gave.
            self._record_failed(sync_id, conn, "LEDGER_COMPLETION_UNRECORDED", session)
            raise StoreError("LEDGER_COMPLETION_UNRECORDED") from None
        with self._state:
            stored = self._registration_unchanged(conn)
            if stored:
                self._snapshots[conn.client_id] = snap
        self._shelf.drop(conn.client_id)         # the snapshot stands (or never will): the pages have done their part
        if not stored:
            # the completion is on the ledger but the snapshot was discarded: say so (best effort, outside the lock)
            self._record_failed(sync_id, conn, "STORE_REGISTRATION_CHANGED", session)
            raise StoreError("STORE_REGISTRATION_CHANGED")
        return {"client_id": conn.client_id, "sync_id": sync_id, "snapshot_id": snap.snapshot_id,
                "orders_read": counts["orders_read"], "orders_analysed": counts["orders_analysed"],
                "orders_excluded": counts["orders_excluded"], "truncated_by": truncated_by,
                "pages": st.pages, "cost_points": round(st.cost_points, 2), "throttle_waits": st.throttle_waits,
                **({"catalog": extra["catalog"]} if "catalog" in extra else {})}

    def _ship_fee_on(self, conn: Connection) -> bool:
        """Both switches: the environment, and at least one shipping-fee rule configured for this client (no rule, no
        reason to read the extra fields)."""
        return self._ship_fee_enabled and conn.shipping_fee_rules is not None and bool(
            conn.shipping_fee_rules.configured())

    def _read(self, conn: Connection, now: datetime, secrets_held: tuple, session: ShopifySession,
              with_catalog: bool, sync_id: str,
              ) -> tuple[Snapshot, dict, Optional[str], Optional[tuple[list, dict]], dict]:
        """Token, preflight, the orders pages (and the catalog, switch on), translation and the snapshot:
        (snapshot, counts, truncated_by, payments, extra). ``extra`` holds the switched-on checks' counts for the
        completion record, in the order they were always written (catalog, refunds, coupon_uses, revenue,
        shipping_fee). The nodes read (with a customer id, switch on) live only in this frame."""
        audit = self._payments_enabled or with_catalog
        self._sign_in(session, conn, secrets_held, zone=audit)
        granted = session.stats.granted_scopes
        kept = self._open_read(conn, now)
        if kept is None or kept.head["facts"]["granted"] != granted:         # what the shop shows us has changed
            kept = self._shelf.start(conn.client_id, OpenRead.opening(
                client_id=conn.client_id, binding=self._binding(conn), read_id=sync_id, opened_at=now,
                facts={"granted": granted}))
            kept.begin_step()
        session.carry(kept)
        now = kept.opened_at                         # the moment the whole read speaks for
        ship_fee_on = self._ship_fee_on(conn)
        read = session.read_orders(kept=kept, now=now, lookback_days=conn.budget.lookback_days,
                                   max_orders=conn.budget.max_orders,
                                   max_cost_points=conn.budget.max_cost_points,
                                   shipping_fee=ship_fee_on,
                                   # what the client's audit needs beyond main's fields; off, the call is main's
                                   **({"audit_fields": True} if audit else {}),
                                   # the decided bool itself, never a literal (rt-gremlin G3); off: the call is main's
                                   **({"with_customer": self._customer_matching} if self._customer_matching else {}))
        # Every check reads ONLY the order view (docs/rr/contracts/order-identity.md): one node per order id, the latest
        # copy where copies differ, and an order whose copies do not say which is later left out (for payments kept as a
        # possible payer only). main's translate is unchanged; what the view took away is added to its counts.
        refuse_when_most_are(len(read.refused), len(read.orders) + len(read.refused))
        view = order_view.build(read.orders)
        methods_refused = oq.ORDER_GATEWAYS in read.fields_refused
        orders, counts = translate(list(view.orders),
                                   **({"gift_cards": True, "methods_refused": methods_refused} if audit else {}))
        accounts = {}
        counts["orders_read"] = len(read.orders) + len(read.refused)
        counts["orders_excluded"] = view.disclose({"left_out": counts["orders_excluded"]})["left_out"]
        if read.refused:                    # GRE-1: left out, counted, and told on the page through the accounts
            counts["orders_excluded"] = dict(sorted({**counts["orders_excluded"],
                                                     check_accounts.UNREADABLE: len(read.refused)}.items()))
        catalog = catalog_counts = None
        if with_catalog:
            cread = session.read_catalog(max_products=MAX_CATALOG_PRODUCTS, max_collections=MAX_CATALOG_COLLECTIONS,
                                         max_menus=MAX_CATALOG_MENUS, kept=kept,
                                         max_cost_points=conn.budget.max_cost_points)
            catalog, catalog_counts = translate_catalog(cread)
        refunds = coupons = revenue = ship_fee = payments = None
        # Not part of the audit, and without an account to say what is missing: with an order nobody could read these
        # do not run, so they are not covered.
        others = not read.refused
        ship_fee_on = ship_fee_on and others
        if self._refunds_enabled or self._coupons_enabled or self._revenue_enabled or ship_fee_on or \
                self._payments_enabled:
            rr = list(view.orders)
            conflict = len(view.conflicted)
            if self._refunds_enabled and others:
                refunds = self._fail_closed(translate_refunds(rr), view)
            if self._coupons_enabled and others:
                coupons = self._fail_closed(translate_coupon_uses(rr, orders), view)
            if self._revenue_enabled and others:
                revenue = self._revenue(conn, now, read, rr, view)
            if ship_fee_on:
                ship_fee = translate_shipping_fee(rr)
                ship_fee = ship_fee[0], view.disclose(ship_fee[1])
            if self._payments_enabled:
                # Customer matching: only when the read kept the customer form on every page (a refused form: no
                # compare)
                compare = self._customer_matching and read.customer_form_refused is None
                payments = translate_payments(rr, **({"customers": True} if compare else {}),
                                              **({"conflicted": view.conflicted} if conflict else {}))
                payments = payments[0], view.disclose(payments[1])
                if read.customer_form_refused is not None:
                    payments[1]["customer_matching_not_covered"] = read.customer_form_refused
        if audit:                                           # both switches off: the snapshot is main's
            accounts[check_accounts.STACKED] = check_accounts.stacked(view, counts["orders_excluded"],
                                                                      read.truncated_by, len(read.refused))
        if payments is not None:
            accounts[check_accounts.UNPAID] = check_accounts.unpaid(view, payments[0], read.truncated_by,
                                                                    len(read.refused))
        if catalog is not None:
            accounts[check_accounts.FLOWS] = check_accounts.flows(catalog_counts)
        snap = self._build(conn, now, orders, counts, read, catalog, catalog_counts, refunds, coupons,
                           revenue, ship_fee, payments, accounts, cread.fields_refused if with_catalog else ())
        extra: dict = {}
        if catalog_counts is not None:
            extra["catalog"] = catalog_counts
        if snap.refund_counts is not None:
            extra["refunds"] = snap.refund_counts
        if coupons is not None:
            extra["coupon_uses"] = coupons[1]
        if revenue is not None:
            extra["revenue"] = revenue[1]
        if ship_fee is not None:
            extra["shipping_fee"] = ship_fee[1]
        return snap, counts, read.truncated_by, payments, extra

    def _record_failed(self, sync_id: str, conn: Connection, code: str, session: ShopifySession) -> None:
        payload = {"sync_id": sync_id, "client_id": conn.client_id, "reason": code,
                   "requests": session.stats.requests, "pages": session.stats.pages}
        try:
            self._ledger.record(f"rrs.{sync_id}.failed", "rr_store_read_failed", conn.client_id, payload,
                                f"rrs1 failed client={conn.client_id} reason={code} "
                                f"requests={session.stats.requests}")
        except Exception:  # noqa: BLE001, S110 - best effort: the sync already failed; its requested record stands
            pass

    @staticmethod
    def _fail_closed(result: tuple[list, dict], view) -> tuple[list, dict]:
        """A cross-order check's (records, counts) with the view's disclosures; when any order's copies conflict, no
        records and ``order_copies_conflict`` in the counts (the coverage entry then says NOT COVERED, in _build)."""
        records, counts = result
        counts = view.disclose(counts)
        return ([], counts) if view.conflicted else (records, counts)

    @staticmethod
    def _revenue(conn: Connection, now: datetime, read, nodes: Optional[list] = None,
                 view=None) -> tuple[list, dict, dict]:
        """(revenue records, their counts for the ledger and the coverage note, the check's coverage facts with
        ``covered`` and ``why``). Gremlin sync_probe: an optional check never takes the other checks' snapshot away,
        so anything that fails here marks only revenue-anomalies-v1 NOT COVERED, with the reason, and the snapshot
        carries no revenue records."""
        try:
            records, counts = translate_revenue(nodes if nodes is not None else list(read.orders))
            if view is not None:
                counts = view.disclose(counts)
                if view.conflicted:                  # order identity: day totals cannot be trusted, no day is judged
                    return [], counts, {**unusable_facts(registered=conn.store_timezone, error="OrderCopiesConflict"),
                                        "reason_not_judged": order_view.CONFLICT_REASON,
                                        "why": ORDER_COPIES_CONFLICT_WHY.format(n=len(view.conflicted))}
            facts = revenue_facts(records, as_of=now, complete_from=complete_from(read),
                                  registered=conn.store_timezone, truncated_by=read.truncated_by)
        except Exception as e:  # noqa: BLE001 - fail closed for this one check only; the class name is the reason
            error = type(e).__name__
            return [], {"orders_recorded": 0, "error": error}, unusable_facts(registered=conn.store_timezone,
                                                                              error=error)
        return records, counts, facts

    def _build(self, conn: Connection, now: datetime, orders: list[Order], counts: dict, read,
               catalog: Optional[StoreCatalog] = None, catalog_counts: Optional[dict] = None,
               refunds: Optional[tuple[list, dict]] = None,
               coupons: Optional[tuple[list, dict]] = None,
               revenue: Optional[tuple[list, dict, dict]] = None,
               ship_fee: Optional[tuple[list, dict]] = None,
               payments: Optional[tuple[list, dict]] = None, accounts: Optional[dict] = None,
               catalog_refused: tuple = ()) -> Snapshot:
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
        if read.over_time is not None:      # from when to when, and whether what changed meanwhile was seen
            window["over_time"] = read.over_time
        # a read in which no order named a customer compared nothing (payments counts say so; rt-counterfeit Dec 11)
        none_given = (payments is not None and refused is None
                      and payments[1].get("no_customer_named") is True)
        customer_data = (CUSTOMER_DATA_NONE if not self._customer_matching
                         else CUSTOMER_DATA_ID_REFUSED if refused is not None
                         else CUSTOMER_DATA_ID_NONE_GIVEN if none_given else CUSTOMER_DATA_ID_ONLY)
        agents = agent_coverage()
        coverage = {"data_source": DATA_SOURCE, "shop": conn.shop, "api_version": m.API_VERSION,
                    "taken_at": now.isoformat(), "window": window, "counts": counts, "agents": agents,
                    "customer_data": customer_data}
        methods_refused = oq.ORDER_GATEWAYS in read.fields_refused
        without_figure = orders_without_figure(order_view.build(read.orders).orders, **(
            {"state": lambda n: payment_state(n, methods_refused)} if accounts else {}))
        if without_figure:                  # absent when every order may have a figure (the note is then main's)
            coverage["orders_without_figure"] = without_figure
        if zone := next((z for z in (read.shop_timezone, conn.store_timezone) if accounts and _known_zone(z)), None):
            coverage["store_timezone"] = zone       # the shop's own, else the registered one; absent: neither known
        if read.fields_refused:             # the audit's fields Shopify did not give (orders_query.AUDIT_GROUPS)
            coverage["order_fields_refused"] = list(read.fields_refused)
        hashed_extra: dict = {}
        if catalog is not None:
            complete = catalog.products_complete and catalog.collections_complete and catalog.menus_complete
            agents[CATALOG_AGENT_ID] = {"covered": complete, "why": _catalog_why(catalog, catalog_counts)}
            coverage["catalog"] = catalog_counts
            if catalog_refused:             # then every typed link leads to "unknown"
                coverage["catalog_fields_refused"] = list(catalog_refused)
            hashed_extra["catalog"] = catalog.model_dump(mode="json")
        if coupons is not None:
            records, coupon_counts = coupons
            over = coupon_counts["over_request_cap"]
            conflict = coupon_counts["left_out"].get(order_view.CONFLICT_REASON, 0)
            coverage["agents"][COUPON_AGENT_ID] = (
                {"covered": False, "why": ORDER_COPIES_CONFLICT_WHY.format(n=conflict)} if conflict else
                {"covered": not over, "why": COUPON_COVERAGE_WHY_OVER_CAP if over else COUPON_COVERAGE_WHY})
            coverage["coupon_uses"] = coupon_counts
            hashed_extra["coupon_uses"] = [] if over else [r.model_dump(mode="json") for r in records]
        if revenue is not None:
            records, revenue_counts, facts = revenue
            facts = dict(facts)
            coverage["agents"][REVENUE_AGENT_ID] = {"covered": facts.pop("covered"), "why": facts.pop("why")}
            if len(records) > MAX_HANDED_OVER:
                records = []
                coverage["agents"][REVENUE_AGENT_ID] = {"covered": False, "why": TOO_MANY_WHY}
            coverage["revenue"] = {**revenue_counts, **facts}
            hashed_extra["revenue_orders"] = [r.model_dump(mode="json") for r in records]
        # Lane N: with the environment switch on, the rules (even none) are part of the registration the snapshot holds.
        rules_key = (conn.shipping_fee_rules,) if self._ship_fee_enabled else None
        if ship_fee is not None:
            ship_records, ship_counts = ship_fee
            rules = conn.shipping_fee_rules or ShippingFeeRules()
            coverage["agents"][SHIPPING_FEE_AGENT_ID] = shipping_fee_coverage(rules)
            if len(ship_records) > MAX_HANDED_OVER:
                ship_records = []
                coverage["agents"][SHIPPING_FEE_AGENT_ID] = {"covered": False, "why": TOO_MANY_WHY}
            coverage["shipping_fee"] = ship_counts
            hashed_extra["shipping_fee"] = [r.model_dump(mode="json") for r in ship_records]
            hashed_extra["shipping_fee_rules"] = rules.model_dump(mode="json")
        if payments is not None:
            payment_records, payment_counts = payments
            why = (PAYMENTS_COVERAGE_WHY if not self._customer_matching
                   else PAYMENTS_COVERAGE_WHY_CUSTOMER_REFUSED if refused is not None
                   else PAYMENTS_COVERAGE_WHY_CUSTOMER_NONE if none_given
                   else PAYMENTS_COVERAGE_WHY_CUSTOMER)
            coverage["agents"][PAYMENTS_AGENT_ID] = {"covered": True, "why": why}
            coverage["payments"] = payment_counts
        records_of = {} if payments is None else {check_accounts.UNPAID: payments[0]}
        order_json, snapshot_id, body = self._fitting(conn, now, orders, records_of, accounts or {}, coverage,
                                                      hashed_extra)
        refund_counts = None
        if refunds is not None:
            records, refund_counts = refunds
            conflict = refund_counts["left_out"].get(order_view.CONFLICT_REASON, 0)
            entry = ({"covered": False, "why": ORDER_COPIES_CONFLICT_WHY.format(n=conflict)} if conflict
                     else {"covered": True, "why": REFUNDS_COVERAGE_WHY})
            if len(records) > MAX_HANDED_OVER:
                records, entry = [], {"covered": False, "why": TOO_MANY_WHY}
            with_refunds = {**coverage, "agents": {**coverage["agents"], REFUNDS_AGENT_ID: entry},
                            "refunds": refund_counts}
            full_id, full = self._encode(conn, with_refunds, order_json,
                                         {**hashed_extra, "refunds": [r.model_dump(mode="json") for r in records]})
            if len(full) <= MAX_SNAPSHOT_BYTES:
                snapshot_id, body = full_id, full
            else:
                snapshot_id, body, refund_counts = self._drop_refunds(conn, coverage, order_json, refund_counts,
                                                                      snapshot_id, body, hashed_extra)
        if len(body) > MAX_SNAPSHOT_BYTES:
            raise StoreError("STORE_SNAPSHOT_TOO_LARGE")
        return Snapshot(client_id=conn.client_id, snapshot_id=snapshot_id, taken_at=now, body=body, shop=conn.shop,
                        credential=conn.credential, approval_ref=conn.approval.approval_ref,
                        catalog_reads=conn.catalog_reads, refund_counts=refund_counts,
                        shipping_fee_rules=rules_key, ready_at=self._now() if read.over_time is not None else None)

    def _fitting(self, conn: Connection, now: datetime, orders: list[Order], records_of: dict, accounts: dict,
                 coverage: dict, extra: dict) -> tuple[list, str, bytes]:
        """(the orders handed over, snapshot id, body), with ``extra`` completed. Without accounts (main's switches) the
        records go whole, and too many are refused. With them a large read hands over the records of its first findings
        and the account tells the whole (hand_over.py); should even those not fit the size limit, half as many."""
        stacked_id, unpaid_id = check_accounts.STACKED, check_accounts.UNPAID
        unpaid = records_of.get(unpaid_id)
        if not accounts and max(len(orders), len(unpaid or ())) > MAX_HANDED_OVER:
            raise StoreError("STORE_SNAPSHOT_TOO_LARGE")
        opened, handed = dict(accounts), orders
        most = hand_over.MAX_LISTED if any(hand_over.is_large(a.read) for q in (stacked_id, unpaid_id)
                                           for a in opened.get(q, ())) else None
        while True:
            if most is not None:
                handed, account = hand_over.stacked(orders, accounts[stacked_id][0], most=most,
                                                    client_id=conn.client_id)
                opened[stacked_id] = [account]
                if records_of:
                    unpaid, account, names = hand_over.unpaid(records_of[unpaid_id], accounts[unpaid_id][0], most=most,
                                                              as_of=now)
                    opened[unpaid_id] = [account]
                    coverage.pop(NAMES_FIELD, None)
                    if names:
                        coverage[NAMES_FIELD] = names
            if opened:
                extra["accounts"] = {k: [a.model_dump(mode="json") for a in v] for k, v in opened.items()}
            if unpaid is not None:
                extra["payments"] = [r.model_dump(mode="json") for r in unpaid]
            order_json = [o.model_dump(mode="json") for o in handed]
            snapshot_id, body = self._encode(conn, coverage, order_json, extra)
            if len(body) <= MAX_SNAPSHOT_BYTES or not opened or most == 1:
                return order_json, snapshot_id, body
            most = hand_over.MAX_LISTED if most is None else most // 2

    def _drop_refunds(self, conn: Connection, coverage: dict, order_json: list, refund_counts: dict,
                      off_id: str, off_body: bytes, hashed_extra: Optional[dict] = None) -> tuple[str, bytes, dict]:
        """RF-2: the refund records do not fit, so they are dropped and the check is listed NOT COVERED with the
        reason. AEGIS (Lane J round 1, item 4): the coverage note that says so adds bytes of its own, so it is
        sized too; when even the note does not fit, the snapshot is exactly the switch-off one (the check is then
        not listed at all, never listed as covered) and the ledger's refund counts still say what was dropped.
        Either way the switch can never cost the store its other checks: the result is never larger than the
        switch-off body unless it fits the cap. (Integration: ``hashed_extra`` carries the other switches' parts,
        e.g. Lane A's catalog, which stay as they are.)"""
        counts = {**refund_counts, "records_dropped": "snapshot_size_limit"}
        dropped = {**coverage, "agents": {**coverage["agents"], REFUNDS_AGENT_ID:
                                          {"covered": False, "why": REFUNDS_TOO_LARGE_WHY}},
                   "refunds": counts}
        snapshot_id, body = self._encode(conn, dropped, order_json, hashed_extra)
        if len(body) <= MAX_SNAPSHOT_BYTES:
            return snapshot_id, body, counts
        return off_id, off_body, {**counts, "coverage_note_dropped": "snapshot_size_limit"}

    @staticmethod
    def _encode(conn: Connection, coverage: dict, order_json: list,
                extra: Optional[dict] = None) -> tuple[str, bytes]:
        """(snapshot_id, body). The id hashes client, orders, coverage and, when present, each switch's own part
        (``extra``: Lane A's ``catalog``, Lane J's ``refunds``, ...). With every switch off it is main's encoding."""
        hashed = {"client_id": conn.client_id, "orders": order_json, "coverage": coverage, **(extra or {})}
        snapshot_id = f"snap-{hashlib.sha256(_canonical(hashed)).hexdigest()[:24]}"
        return snapshot_id, _canonical({**hashed, "snapshot_id": snapshot_id, "data_source": DATA_SOURCE})


def _catalog_why(catalog: StoreCatalog, counts: Optional[dict] = None) -> str:
    """The coverage reason for broken-store-flows-v1 (LA-05): the check is covered only when every part of the catalog
    was read to its end; otherwise it is NOT COVERED and the reason says which part was cut short, so a partial or
    empty read is never shown as a clean result. Findings from what was read are still real and still reported.

    A covered read can still have items no check could judge (AEGIS Gremlin ec2abca R1): every gap counter in
    ``zbm_schema.catalog.CATALOG_GAP_SPECS`` that is non-zero is named in the reason, from the same list the client
    report's "Not checked" line uses, so the reason never reads as clean while something was left unchecked."""
    if catalog.products_complete and catalog.collections_complete and catalog.menus_complete:
        base = "products, variants, collections and navigation menus are read from the store"
        gaps = catalog_gaps(counts)
        if not gaps:
            return base
        return f"{base}; not checked: {'; '.join(gaps)}"
    cut = [name for name, done in (("products", catalog.products_complete),
                                   ("collections", catalog.collections_complete),
                                   ("navigation menus", catalog.menus_complete)) if not done]
    return (f"the store's {', '.join(cut)} could not be read to the end (read cap or query-cost budget), so this "
            "check did not see the whole store; any finding listed is real, but no finding does not mean no leak")
