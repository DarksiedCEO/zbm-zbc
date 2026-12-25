"""Read-only Shopify GraphQL Admin API client (ADR 0020 section 4).

One ``ShopifySession`` is one sync of one store: it has ONE hard deadline that covers every request of the sync —
the client-credentials exchange, the preflight, every orders page, every throttle wait and every name lookup.

Rules:
  - host: only ``https://<handle>.myshopify.com`` (shop_domain.py); addresses must be public (net.py); no proxy from
    the environment, no redirects followed, ``Accept-Encoding: identity`` (a compressed answer is refused, so the
    size cap counts the bytes received);
  - read-only: the only operations sent are the query constants in shopify_models.py (preflight, and the ONE composed
    orders query of orders_query.py: main's text plus only the field groups whose switches are on) and the token
    exchange;
    the granted scopes are checked before any order is read, and a credential with a write scope or any scope beyond
    ``read_orders`` / ``read_all_orders`` is refused. A session built with ``catalog_reads=True`` (the accepted ADR
    0020 amendment, off by default) also allows, and then requires, ``read_products`` and
    ``read_online_store_navigation``, and may send the three catalog query constants; write scopes stay refused;
  - bounded: per-response size cap, per-request timeout within the deadline, at most ``max_throttle_retries`` waits
    per request (each 1-10 s, from ``extensions.cost``), at most ``max_unavailable_retries`` retries of a 5xx or a
    connection failure, at most ``max_orders`` orders, at most ``max_cost_points`` points per sync;
  - strict: every answer is parsed by the models in shopify_models.py; anything else is STORE_RESPONSE_INVALID;
  - secret-safe: the token lives in a ``Secret``; no exception, log line or return value carries it.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ValidationError

from zbm_schema.catalog import canonical_numeric_id

from . import orders_query as oq
from . import shopify_models as m
from .config import Secret
from .net import DNS_GATE, DeadlineBackend, DnsGate, Resolver, system_resolve
from .progress import CHANGES, ORDERS, OpenRead
from .reasons import StoreError
from .shop_domain import graphql_url, shop_host, token_url
from .typed_link import drop_addresses, own_hosts

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
ALLOWED_SCOPES = frozenset({"read_orders", "read_all_orders"})
REQUIRED_SCOPES = frozenset({"read_orders"})
# docs/adr/0020-amendment-draft-read-catalog.md: only for a session with catalog reads switched on.
CATALOG_SCOPES = frozenset({"read_products", "read_online_store_navigation"})
READ_ORDERS_WINDOW_DAYS = 60            # S10: read_orders alone covers orders created in the last 60 days
MIN_THROTTLE_WAIT_S = 1.0               # S7: "The recommended backoff time is one second"
MAX_THROTTLE_WAIT_S = 10.0
MAX_SINGLE_QUERY_COST = 1000.0          # S6: a single query may not exceed 1,000 points
MIN_CHANGES = 250                       # a long read looks at this many changed orders, or at a quarter of its own
PATIENCE = 3                            # refusals of one page before a smaller one is tried
RETRY_STATUSES = frozenset({500, 502, 503, 504})


class _Retry(Exception):
    """A transport failure or 5xx a retry may cure."""


class _Throttled(Exception):
    def __init__(self, wait_s: float, fits: float = 0.0):
        """``fits``: the share of the query's price that was free; 0 when Shopify did not say."""
        super().__init__("throttled")
        self.wait_s, self.fits = wait_s, fits


class _LessAtOnce(Exception):
    """Refused for points again and again although some are free: somebody else uses the shop's points, so waiting does
    not bring enough. ``first`` nodes would have fitted into what was free."""

    def __init__(self, first: int):
        super().__init__("less at once")
        self.first = first


class _TooCostly(Exception):
    def __init__(self, requested: Optional[float] = None):
        self.requested = requested          # the requestedQueryCost Shopify reported, if any


class _FormRefused(Exception):
    """A form of the orders query with a soft field group (the customer id, the audit's fields) was refused: a GraphQL
    error answer other than throttling, cost, shop state or a server error, or an envelope that does not parse. The
    read goes on with the widest form that Shopify takes (orders_query.narrower); a customer field given up makes
    customer matching NOT COVERED with ``reason`` (a fixed code of ours, never Shopify's text).
    Data the customer model refuses (a malformed customer node) is NOT this: the read fails STORE_RESPONSE_INVALID, as
    before (tests/test_failed_payments_leak39.py)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class ReadStats:
    requests: int = 0
    pages: int = 0
    throttle_waits: int = 0
    cost_points: float = 0.0
    page_size_final: int = m.ORDERS_PAGE_SIZE
    api_version: str = m.API_VERSION
    granted_scopes: list = field(default_factory=list)


@dataclass
class ConnectionRead:
    """The nodes of one catalog connection and whether it was read to its end (``truncated_by`` None)."""
    nodes: list
    truncated_by: Optional[str]        # None, "max_items" or "cost_budget"
    refused: tuple = ()                # the ids of the records that could not be read ("" without one)


@dataclass
class CatalogRead:
    products: ConnectionRead
    collections: ConnectionRead
    menus: ConnectionRead
    fields_refused: tuple = ()         # m.MENU_ADDRESS when Shopify did not give the addresses of typed links


@dataclass
class OrdersRead:
    orders: list                       # list[m.OrderNode], newest first
    truncated_by: Optional[str]        # None, "max_orders" or "cost_budget"
    window_start: datetime             # the lookback the query asked for
    lookback_days: int
    lookback_limited_by_scope: bool
    stats: ReadStats
    # Lane I customer matching: why the customer form was given up, if it was (None: not asked for, or every page read
    # with it). When given up, some pages were read without the id, so no customer may be compared for this read.
    customer_form_refused: Optional[str] = None
    # The audit's field groups (orders_query.AUDIT_GROUPS) asked for and given up during the read, sorted.
    fields_refused: tuple = ()
    # Only for a read of more than one step: from when to when it was read, and whether what changed was seen.
    over_time: Optional[dict] = None
    shop_timezone: Optional[str] = None                 # as Shopify gives it, unchecked; None: not asked, or refused
    refused: tuple = ()                # the ids of the orders that could not be read ("" without one)


@dataclass(frozen=True)
class OrderSample:
    """A few orders of the window, for the answer before anybody pays (service.measure). Used and dropped."""
    orders: list                       # list[m.OrderNode], each once
    points_per_order: Optional[float]  # what Shopify charged for one, on average; None: there was none
    fields_refused: tuple              # as in OrdersRead
    refused: tuple = ()                # as in OrdersRead


def refuse_when_most_are(refused: int, read: int) -> None:
    """One record that cannot be read is left out and counted. When it is more than half of a list, it is not the
    record: the answers are not what we expect, and nothing is said about this store. One rule for measure and read."""
    if 2 * refused > read:
        raise StoreError("STORE_RESPONSE_INVALID")


def _free_share(cost: Optional[m.Cost]) -> float:
    if cost is None or not cost.requestedQueryCost:
        return 0.0
    return cost.throttleStatus.currentlyAvailable / cost.requestedQueryCost


def _throttle_wait(cost: Optional[m.Cost]) -> float:
    if cost is None or cost.requestedQueryCost is None:
        return MIN_THROTTLE_WAIT_S
    deficit = cost.requestedQueryCost - cost.throttleStatus.currentlyAvailable
    wait = deficit / cost.throttleStatus.restoreRate if deficit > 0 else 0.0
    return min(MAX_THROTTLE_WAIT_S, max(MIN_THROTTLE_WAIT_S, wait))


class ShopifySession:
    def __init__(self, handle: str, *, deadline_s: float, transport: Optional[httpx.BaseTransport] = None,
                 monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 resolve: Callable[[str, int], list] = system_resolve, dns_gate: Optional[DnsGate] = None,
                 request_timeout_s: float = 30.0, max_throttle_retries: int = 8, max_unavailable_retries: int = 2,
                 kill_check: Callable[[], bool] = lambda: False, max_response_bytes: int = MAX_RESPONSE_BYTES,
                 catalog_reads: bool = False,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        if not 1.0 <= deadline_s <= 900.0:
            raise ValueError("deadline_s must be 1..900")
        self.host = shop_host(handle)
        self.handle = handle
        self._mono, self._sleep = monotonic, sleep
        self._end = monotonic() + deadline_s
        self._transport = transport
        self._resolver = Resolver(resolve, dns_gate if dns_gate is not None else DNS_GATE)
        self._timeout = request_timeout_s
        self._max_throttle = max_throttle_retries
        self._max_unavail = max_unavailable_retries
        self._kill = kill_check
        self._max_bytes = max_response_bytes
        self._token: Optional[Secret] = None
        self.catalog_reads = catalog_reads
        self._clock = clock
        self.count_first = False                             # ask how many orders there are before the first page
        self._rate: Optional[float] = None                   # points a second this shop gives back, once counted
        self._refused: list = []                             # records of the last answer that could not be read
        self._answer_s = 0.0                                 # how long the last answer took
        self._short = 0                                      # pages in a row after which the points did not reach
        self.shop_timezone: Optional[str] = None
        self.stats = ReadStats()

    def __repr__(self) -> str:
        return f"ShopifySession(host={self.host!r})"

    # ---- plumbing -------------------------------------------------------------------------------------------

    def _left(self) -> float:
        return self._end - self._mono()

    def _check_alive(self) -> None:
        if self._kill():
            raise StoreError("STORE_READS_DISABLED")
        if self._left() <= 0:
            raise StoreError("STORE_DEADLINE_EXCEEDED")

    def _wait(self, seconds: float) -> None:
        if self._mono() + seconds >= self._end:
            raise StoreError("STORE_DEADLINE_EXCEEDED")
        self._sleep(seconds)
        self._check_alive()

    def _post(self, url: str, headers: dict, body: bytes) -> tuple[int, dict, bytes]:
        """One POST bounded by the session deadline in every phase. Returns (status, selected headers, body)."""
        self._check_alive()
        transport = self._transport
        if transport is None:
            transport = httpx.HTTPTransport(trust_env=False)
            pool = getattr(transport, "_pool", None)
            if pool is None or not hasattr(pool, "_network_backend"):
                raise StoreError("STORE_CONFIG_INVALID")        # never read without a hard deadline
            pool._network_backend = DeadlineBackend(self._mono, self._end, resolver=self._resolver)
        self.stats.requests += 1
        asked_at = self._mono()
        try:
            with httpx.Client(timeout=httpx.Timeout(min(self._timeout, max(self._left(), 0.001))),
                              transport=transport, follow_redirects=False, trust_env=False) as client:
                with client.stream("POST", url, headers=headers, content=body) as resp:
                    enc = resp.headers.get("content-encoding", "identity").strip().lower()
                    if enc not in ("identity", ""):
                        raise StoreError("STORE_RESPONSE_INVALID")
                    chunks, size = [], 0
                    for chunk in resp.iter_bytes():
                        if self._mono() >= self._end:
                            raise StoreError("STORE_DEADLINE_EXCEEDED")
                        size += len(chunk)
                        if size > self._max_bytes:
                            raise StoreError("STORE_RESPONSE_INVALID")
                        chunks.append(chunk)
                    picked = {"content-type": resp.headers.get("content-type", ""),
                              "x-shopify-api-version": resp.headers.get("x-shopify-api-version")}
                    self._answer_s = self._mono() - asked_at
                    return resp.status_code, picked, b"".join(chunks)
        except StoreError:
            raise
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            if self._left() <= 0:
                raise StoreError("STORE_DEADLINE_EXCEEDED") from None
            raise _Retry() from None
        except Exception:                                           # anything else is a malformed exchange
            raise StoreError("STORE_RESPONSE_INVALID") from None

    def _with_retries(self, once: Callable[[], object], first: int = 1):
        """Run ``once`` with bounded throttle waits and bounded retries of transport failures / 5xx. ``first``: the
        nodes it asks for; from the PATIENCE-th refusal on, fewer are asked for when fewer would fit."""
        throttles = unavailable = 0
        while True:
            try:
                return once()
            except _Throttled as t:
                throttles += 1
                self.stats.throttle_waits += 1
                if throttles >= PATIENCE and 1 <= int(t.fits * first) < first:
                    raise _LessAtOnce(int(t.fits * first)) from None
                if throttles > self._max_throttle:
                    raise StoreError("STORE_THROTTLED") from None
                self._wait(t.wait_s)
            except _Retry:
                unavailable += 1
                if unavailable > self._max_unavail:
                    raise StoreError("STORE_UNAVAILABLE") from None
                self._wait(MIN_THROTTLE_WAIT_S)

    # ---- credentials ----------------------------------------------------------------------------------------

    def use_static_token(self, token: Secret) -> None:
        self._token = token

    def exchange_client_credentials(self, client_id: Secret, client_secret: Secret) -> None:
        """S2: POST /admin/oauth/access_token (form-encoded). The 24 h token is held for this session only."""
        body = urlencode({"grant_type": "client_credentials", "client_id": client_id.reveal(),
                          "client_secret": client_secret.reveal()}).encode("ascii")
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                   "Accept-Encoding": "identity"}

        def once():
            status, picked, raw = self._post(token_url(self.handle), headers, body)
            if status == 200:
                if not picked["content-type"].lower().startswith("application/json"):
                    raise StoreError("STORE_RESPONSE_INVALID")
                tok = _parse(m.TokenResponse, raw)
                if tok is None:
                    raise StoreError("STORE_RESPONSE_INVALID")     # no __context__ quoting the token response
                return tok
            if status in (400, 401, 403):
                raise StoreError("STORE_AUTH_REFUSED")
            if status in (402, 423):
                raise StoreError("STORE_SHOP_UNAVAILABLE")
            if status == 429:
                raise _Throttled(MIN_THROTTLE_WAIT_S)
            if status in RETRY_STATUSES:
                raise _Retry()
            raise StoreError("STORE_RESPONSE_INVALID")

        tok = self._with_retries(once)
        if tok.scope:
            check_scopes({s.strip() for s in tok.scope.split(",") if s.strip()}, catalog=self.catalog_reads)
        self._token = Secret(tok.access_token)

    # ---- GraphQL --------------------------------------------------------------------------------------------

    def _graphql(self, query: str, variables: dict, model, *, soft: bool = False, one_by_one: str = ""):
        """``soft`` (the customer form only): an error answer other than throttling, cost, shop state or a server
        error, or an envelope that does not parse, raises ``_FormRefused`` instead of failing the sync.
        ``one_by_one``: the list in the answer whose records are read each on its own when the answer as a whole is not
        what we expect: one that cannot be read is left out, and its id is in ``_refused``."""
        if self._token is None:
            raise StoreError("STORE_CREDENTIAL_UNREADABLE")
        body = json.dumps({"query": query, "variables": variables}, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json", "Accept-Encoding": "identity",
                   "X-Shopify-Access-Token": self._token.reveal()}
        url = graphql_url(self.handle, m.API_VERSION)

        def once():
            status, picked, raw = self._post(url, headers, body)
            if status in (401, 403):
                raise StoreError("STORE_AUTH_REFUSED")
            if status in (402, 423):
                raise StoreError("STORE_SHOP_UNAVAILABLE")
            if status == 429:
                raise _Throttled(MIN_THROTTLE_WAIT_S)
            if status in RETRY_STATUSES:
                raise _Retry()
            if status != 200:
                raise StoreError("STORE_RESPONSE_INVALID")
            if not picked["content-type"].lower().startswith("application/json"):
                raise StoreError("STORE_RESPONSE_INVALID")
            if picked["x-shopify-api-version"] != m.API_VERSION:
                raise StoreError("STORE_API_VERSION_MISMATCH")   # S4: Shopify fell forward; the schema may differ
            env = _parse(m.Envelope, raw)
            if env is None:
                # raised outside the except block: the error carries no __context__ (the input's text)
                if soft:
                    raise _FormRefused("customer_field_unparsed")
                raise StoreError("STORE_RESPONSE_INVALID")
            cost = env.extensions.cost if env.extensions else None
            if cost is not None:
                # A refused query was not run: only what Shopify says it charged counts (L22: a store whose bucket is
                # shared was cut at 114 of 300 orders by refusals nobody charged for). An ANSWERED one without its
                # price counts as what was asked, so the budget always has an end.
                self.stats.cost_points += (cost.actualQueryCost if cost.actualQueryCost is not None
                                           else 0.0 if env.errors else cost.requestedQueryCost or 0.0)
            if env.errors:
                codes = {(e.extensions.code if e.extensions else None) for e in env.errors}
                if "THROTTLED" in codes:
                    raise _Throttled(_throttle_wait(cost), _free_share(cost))
                if soft and not codes & {"SHOP_INACTIVE", "MAX_COST_EXCEEDED", "INTERNAL_SERVER_ERROR"}:
                    raise _FormRefused("customer_field_access_denied" if "ACCESS_DENIED" in codes
                                       else "customer_field_refused")
                if "ACCESS_DENIED" in codes:
                    raise StoreError("STORE_AUTH_REFUSED")
                if "SHOP_INACTIVE" in codes:
                    raise StoreError("STORE_SHOP_UNAVAILABLE")
                if "MAX_COST_EXCEEDED" in codes:
                    raise _TooCostly(cost.requestedQueryCost if cost is not None else None)
                if "INTERNAL_SERVER_ERROR" in codes:
                    raise _Retry()
                raise StoreError("STORE_RESPONSE_INVALID")       # never a partial answer
            if env.data is None:
                raise StoreError("STORE_RESPONSE_INVALID")
            parsed, self._refused = _parse(model, env.data, dumped=True), []
            if parsed is None and one_by_one:
                parsed, self._refused = _each_alone(model, one_by_one, env.data)
            if parsed is None:
                # outside the except block, so the pydantic error (whose text quotes the input, e.g. a customer id) is
                # not this error's __context__ (rt-gremlin, Dec 11 2026)
                raise StoreError("STORE_RESPONSE_INVALID")
            return parsed, cost

        return self._with_retries(once, variables.get("first", 1))

    def preflight(self, *, zone: bool = False) -> m.PreflightData:
        """Scopes, shop identity and currency, before any order is read. ``zone``: the shop's time zone too, into
        ``shop_timezone``; it stays None when Shopify refuses it."""
        try:
            data, _ = (self._graphql(m.PREFLIGHT_ZONE_QUERY, {}, m.PreflightZoneData, soft=True) if zone
                       else self._graphql(m.PREFLIGHT_QUERY, {}, m.PreflightData))
        except _FormRefused:
            data, _ = self._graphql(m.PREFLIGHT_QUERY, {}, m.PreflightData)
        self.shop_timezone = getattr(data.shop, "ianaTimezone", None)
        granted = {s.handle for s in data.currentAppInstallation.accessScopes}
        check_scopes(granted, catalog=self.catalog_reads)
        self.stats.granted_scopes = sorted(granted)
        if data.shop.myshopifyDomain.lower() != self.host:
            raise StoreError("STORE_SHOP_MISMATCH")
        if data.shop.currencyCode != "USD":
            raise StoreError("STORE_CURRENCY_UNSUPPORTED")
        return data

    def read_orders(self, *, now: datetime, lookback_days: int, max_orders: int, max_cost_points: float,
                    max_pages: Optional[int] = None, shipping_fee: bool = False, with_customer: bool = False,
                    audit_fields: bool = False, kept: Optional[OpenRead] = None) -> OrdersRead:
        """Orders created in the lookback window, newest first, capped. ``preflight`` must have run.

        ``kept`` (progress.py): the read so far. Every page goes into it before the next is asked for, so when this call
        ends early (the deadline, a kill, a store that is silent) the next one, in a new session, goes on after the
        last page. ``now`` is then the instant the read was opened, and the limits are for the whole read.

        ``shipping_fee`` (Lane N, default off): send ``ORDERS_QUERY_SHIPPING_FEE`` and parse ``OrderNodeShipFee``
        nodes instead of ``ORDERS_QUERY`` / ``OrderNode``. Off, the request is exactly today's.

        ``with_customer`` (Lane I customer matching switch): the orders query with ``customer { id }`` added; off, the
        request bodies are exactly what they were. If Shopify refuses the customer form (any GraphQL error but
        throttling, cost, shop state or a server error; an envelope that does not parse; too costly even one order per
        page), the same page is asked again without the customer field (``ORDERS_QUERY``, or
        ``ORDERS_QUERY_SHIPPING_FEE`` when ``shipping_fee`` is on) and so is every later page, and
        ``customer_form_refused`` says why. A refusal of the customer form alone never fails the read; but data the
        customer model refuses (a malformed customer node) and an answer over the size cap still fail it
        STORE_RESPONSE_INVALID, as any malformed answer does. After the fallback, every error answer is handled as
        without customer matching: it fails the read (H5, Dec 11 2026), it is never taken for another customer
        refusal. Page sizes are remembered PER FORM (Q-ORF-1, coordinator Dec 12 2026): only the form Shopify refused
        shrinks. After the fallback the plain form, never refused, starts at the normal page size and may be refused
        for cost at most once; it then goes on at the size known safe for it (the size its superset, the customer
        form, was last accepted at in this read, else one order). Exception (rt-siphon, Dec 11 2026): when Shopify
        refused the customer form at one order per page with a requested cost at or under the documented 1,000-point
        single-query cap, its limit in this read is lower than documented, so the plain form starts at the size known
        safe and never above it. With the customer switch off the plain form halves on refusal exactly as before.

        Both on (integration-7): ``ORDERS_QUERY_SHIPPING_FEE_WITH_CUSTOMER``, each switch adding only its own fields.

        ``audit_fields`` (the payment or the catalog checks on): updatedAt on the order, variant and isGiftCard on its
        lines. With more than one soft group in the form, a refused page is asked again without one of them, then
        without two (orders_query.narrower), and the first form Shopify accepts is used for the rest of the read:
        everything said above about the customer form holds for whichever form was refused.

        Every form is the ONE composed query (orders_query.compose; docs/rr/contracts/orders-query.md) for the groups
        the switches turn on, so the bytes depend only on which switches are on. Both switches must be real booleans
        (C1): anything else is a TypeError before any request."""
        asked = oq.groups_for_switches(shipping_fee=shipping_fee, customer=with_customer, audit=audit_fields)
        read = kept if kept is not None else _unkept(now)
        start, lookback_days, limited = self._window(now, lookback_days)
        q = f"created_at:>='{_instant(start)}'"
        if self.stats.cost_points >= max_cost_points and not read.part(ORDERS).pages:
            raise StoreError("STORE_COST_BUDGET_EXHAUSTED")
        limits = {"max_orders": max_orders, "max_cost_points": max_cost_points,
                  "max_pages": 2 * max_orders + 100 if max_pages is None else max_pages}
        if (read.steps > 1 or self.count_first) and "expected" not in read.notes:
            # a read that a client paid for says at once how long it will take; any other when it turns out to be long
            read.note(expected=self._expected(q, max_orders), rate=self._rate)
        self._read_order_pages(read, ORDERS, q, asked, **limits)
        main, over_time = read.part(ORDERS), None
        if read.steps > 1:
            over_time = {"steps": read.steps, "opened_at": now.isoformat(), "finished_at": main.at.isoformat(),
                         **self._look_at_changes(read, q, asked, limits)}
            if not self._sees_all_orders:        # what read_orders sees moves on while a long read goes on
                start = max(start, (main.at - timedelta(days=READ_ORDERS_WINDOW_DAYS)).replace(microsecond=0))
        given_up = read.notes.get("given_up", {})
        orders, refused = _without(_order_nodes(read), read)
        return OrdersRead(orders=orders, refused=refused, truncated_by=main.cut, window_start=start,
                          lookback_days=lookback_days, lookback_limited_by_scope=limited, stats=self.stats,
                          customer_form_refused=given_up.get(oq.CUSTOMER_ID),
                          fields_refused=tuple(sorted(set(given_up) & set(oq.AUDIT_GROUPS))), over_time=over_time,
                          shop_timezone=self.shop_timezone)

    def sample_orders(self, *, now: datetime, lookback_days: int, count: int, most: int, max_cost_points: float,
                      shipping_fee: bool = False, with_customer: bool = False) -> OrderSample:
        """``most`` of the window's ``count`` orders, one a page and spread over the window's days, or all of them when
        there are no more: asked exactly as the read will ask, for what Shopify refuses, what an order of this store
        costs, and whether it is one. ``preflight`` must have run."""
        asked = oq.groups_for_switches(shipping_fee=shipping_fee, customer=with_customer, audit=True)
        start, _, _ = self._window(now, lookback_days)
        since = f"created_at:>='{_instant(start)}'"
        places = most if count > most else 1
        nodes, unread, refused, before = {}, {}, set(), self.stats.cost_points
        brought = 0
        for k in range(places):
            q = since if k == 0 else f"{since} created_at:<='{_instant(now - (now - start) * k / places)}'"
            read = _unkept(now)
            read.part(ORDERS).size = 1
            self._read_order_pages(read, ORDERS, q, asked - refused, max_orders=1 if places > 1 else most,
                                   max_cost_points=max_cost_points, max_pages=2 * most)
            refused |= set(read.notes.get("given_up", {}))
            found, bad = _without(_order_nodes(read), read)
            brought += len(found) + len(bad)
            nodes |= {n.legacyResourceId: n for n in found}
            unread |= dict.fromkeys(i or f"place {k}" for i in bad)
        points = (self.stats.cost_points - before) / brought if brought else None
        return OrderSample(orders=list(nodes.values()), points_per_order=points, refused=tuple(unread),
                           fields_refused=tuple(sorted(refused & set(oq.AUDIT_GROUPS))))

    @property
    def _sees_all_orders(self) -> bool:
        return "read_all_orders" in self.stats.granted_scopes

    def _window(self, now: datetime, lookback_days: int) -> tuple[datetime, int, bool]:
        """(where the window begins, its days, whether the credential made it shorter than the connection asks)."""
        limited = lookback_days > READ_ORDERS_WINDOW_DAYS and not self._sees_all_orders
        days = READ_ORDERS_WINDOW_DAYS if limited else lookback_days
        return (now - timedelta(days=days)).replace(microsecond=0), days, limited

    def count_window(self, *, now: datetime, lookback_days: int, limit: int) -> tuple[int, bool, Optional[float]]:
        """(orders in the window, at most ``limit``; whether that is all of them; the points a second this shop gives
        back). One small query, no order is read. ``preflight`` must have run."""
        start, _, _ = self._window(now, lookback_days)
        try:
            node, cost = self._count(f"created_at:>='{_instant(start)}'", limit)
        except _TooCostly:
            raise StoreError("STORE_QUERY_TOO_COSTLY") from None
        return node.count, node.precision == "EXACT", cost.throttleStatus.restoreRate if cost is not None else None

    def _count(self, q: str, limit: int) -> tuple[m.CountNode, Optional[m.Cost]]:
        data, cost = self._graphql(m.ORDERS_COUNT_QUERY, {"q": q, "limit": limit}, m.OrdersCountData)
        if data.ordersCount is None:
            raise StoreError("STORE_RESPONSE_INVALID")
        return data.ordersCount, cost

    def _expected(self, q: str, max_orders: int) -> Optional[int]:
        """How many orders a long read will bring, for the people who wait; None when Shopify does not say."""
        try:
            node, cost = self._count(q, max_orders + 1)
            self._rate = cost.throttleStatus.restoreRate if cost is not None else None
            return min(node.count, max_orders)
        except _TooCostly:
            return None
        except StoreError as e:
            if e.code not in ("STORE_RESPONSE_INVALID", "STORE_AUTH_REFUSED"):
                raise
            return None                          # a dead credential shows at the next page

    def _look_at_changes(self, read: OpenRead, q: str, asked: frozenset, limits: dict) -> dict:
        """A read of many steps shows each order as it was when its page came in. So at the end everything that changed
        since the read was opened is fetched once more: the second copy goes to the order view, which takes the later
        one, or leaves the order out. ``changes``: "all" of them were seen, "part", or they were "not_seen"."""
        if CHANGES not in read.parts:
            read.note(changes_from=self._clock().isoformat())
        part = read.part(CHANGES)
        most = min(limits["max_orders"], max(MIN_CHANGES, len(read.ids) // 4))
        try:
            self._read_order_pages(read, CHANGES, f"{q} updated_at:>='{_instant(read.opened_at)}'", asked,
                                   **{**limits, "max_orders": most}, search=False)
        except StoreError as e:
            if e.code not in ("STORE_RESPONSE_INVALID", "STORE_QUERY_TOO_COSTLY"):
                raise
            self._keep(read, CHANGES, [], cursor=None, done=True, cut="refused", size=1)
        seen = "all" if part.cut is None else "not_seen" if part.cut == "refused" and not part.nodes else "part"
        return {"changes": seen, "changes_looked_at": read.notes["changes_from"]}

    def _keep(self, read: OpenRead, part: str, nodes: list, *, form: Optional[frozenset] = None, **state) -> None:
        """One page into the read, before the next is asked for. No customer id gets in (progress.py)."""
        plain = [n.model_dump(mode="json", by_alias=True) if isinstance(n, BaseModel) else n for n in nodes]
        for n in plain:
            if isinstance(n, dict) and n.get("customer") and part in (ORDERS, CHANGES):
                n["customer"] = {"id": read.nobody(n["customer"]["id"])}
        read.page(part, plain, at=self._clock(), spent=self._spent(), form=sorted(form) if form is not None else None,
                  **state)

    def _spent(self) -> dict:
        return {k: getattr(self.stats, k) for k in ("cost_points", "requests", "pages", "throttle_waits")}

    def carry(self, read: OpenRead) -> None:
        """What the earlier steps of this read used counts with what this one uses: the limits are for the read."""
        for k, v in read.spent.items():
            setattr(self.stats, k, getattr(self.stats, k) + v)

    def _read_order_pages(self, read: OpenRead, name: str, q: str, asked: frozenset, *, max_orders: int,
                          max_cost_points: float, max_pages: int, search: bool = True) -> None:
        """The pages of ``q`` from where ``read`` stopped to the end or a limit, each kept before the next is asked
        for. ``search`` False: a refusal ends it (STORE_RESPONSE_INVALID) and no narrower form is looked for."""
        part = read.part(name)
        form = asked - set(read.notes.get("given_up", {}))
        next_forms: list = []                                # what is left to try since Shopify last refused a form
        refused_why = ""                                     # why the form that began this search was refused
        known = part.size or read.part(ORDERS).size
        safe = known or 1                                    # the last page size it was accepted at
        size = known or m.ORDERS_PAGE_SIZE                   # the page size of the form in use
        drop_to: Optional[int] = None                        # plain form on its first, normal size: if refused, here
        old_cursor = part.cursor is not None                 # from an earlier step: Shopify may not know it any more
        step = size                                          # what the free points allow, at most ``size`` (_pace)
        while not part.done:
            self._check_alive()
            count = len(read.ids) if name == ORDERS else part.nodes
            want = max(1, min(step, size, max_orders - count))
            query, model = m.orders_form(form)
            may_drop = any(oq.GROUPS[g].soft for g in form)
            soft = may_drop and not read.notes.get("given_up")        # one search in a read: later errors are errors
            since = read.notes.get(f"{name}_until")
            search_text = q if since is None else f"{q} created_at:<='{since}'"
            after = None if read.notes.get(f"{name}_by_date") == part.pages else part.cursor
            try:
                data, cost = self._graphql(query, {"first": want, "after": after, "q": search_text}, model,
                                           soft=soft or old_cursor or not search,
                                           one_by_one=ORDERS if asked & set(oq.AUDIT_GROUPS) else "")
            except _FormRefused as e:
                if old_cursor and part.last is not None:
                    # Go on by date: the second of the last order is included, so none beside it is lost, and what
                    # comes twice is taken out again (_order_nodes).
                    old_cursor = False
                    read.note(**{f"{name}_until": _instant(datetime.fromisoformat(part.last)),
                                 f"{name}_by_date": part.pages})
                    continue
                if not soft or not search:
                    raise StoreError("STORE_RESPONSE_INVALID") from None
                if not next_forms:
                    next_forms, refused_why = oq.narrower(form), e.reason
                form = next_forms.pop(0)
                size, drop_to = self._plain_start(safe, None)
                step = size
                self.stats.page_size_final = size
                continue
            except _TooCostly as e:
                if size == 1 and may_drop and search:
                    if not next_forms:
                        next_forms, refused_why = oq.narrower(form), "customer_query_too_costly"
                    form = next_forms.pop(0)
                    size, drop_to = self._plain_start(safe, e.requested)
                    step = size
                    self.stats.page_size_final = size
                    continue
                if drop_to is not None:                       # the plain form's one refusal at its normal size
                    # drop_to <= the normal size the plain form started at; equal only when the customer form was
                    # accepted at the normal size, and then the plain form halves once
                    size = drop_to if drop_to < size else size // 2
                    drop_to = None
                    self.stats.page_size_final = size
                    continue
                if size == 1:
                    raise StoreError("STORE_QUERY_TOO_COSTLY") from None
                size = max(1, size // 2)
                self.stats.page_size_final = size
                continue
            except _LessAtOnce as e:
                step, self._short = e.first, PATIENCE
                continue
            old_cursor = False
            self.stats.pages += 1
            safe, drop_to, next_forms = want, None, []
            if lost := asked - form - set(read.notes.get("given_up", {})):
                read.note(given_up={**read.notes.get("given_up", {}), **dict.fromkeys(sorted(lost), refused_why)})
            conn = data.orders
            if len(conn.nodes) + len(self._refused) > want:
                raise StoreError("STORE_RESPONSE_INVALID")
            more, cursor = conn.pageInfo.hasNextPage, conn.pageInfo.endCursor
            if more and (not cursor or cursor == after):
                raise StoreError("STORE_RESPONSE_INVALID")   # a cursor that does not advance would loop
            new = {n.legacyResourceId for n in conn.nodes} - (read.ids if name == ORDERS else set())
            cut = (None if not more else "max_orders" if count + len(new) >= max_orders
                   else "cost_budget" if self.stats.cost_points >= max_cost_points
                   else "max_pages" if part.pages + 1 >= max_pages else None)
            self._keep(read, name, conn.nodes, form=form, cursor=cursor, done=not more or cut is not None, cut=cut,
                       size=size, refused=self._refused)
            if not part.done:
                step = self._pace(cost, want, size)

    def _pace(self, cost: Optional[m.Cost], want: int, size: int) -> int:
        """The size of the next page, at most ``size``, after waiting for the points it needs: before the bucket runs
        dry, not after. Shopify wants the price a page could have, twenty times what it then costs, to be free before
        it answers. When that is short once, we wait; when it is short again, somebody else uses the shop's points and
        they do not come back by waiting, so the page is the one that brings the most orders a second."""
        if cost is None or cost.requestedQueryCost is None:
            return size
        free, rate = cost.throttleStatus.currentlyAvailable, cost.throttleStatus.restoreRate

        def wait(n: int) -> float:
            return max(0.0, (cost.requestedQueryCost * n / want - free) / rate)
        self._short = self._short + 1 if wait(size) else 0
        step = size if self._short < 2 else min(range(size, 0, -1), key=lambda n: (wait(n) + self._answer_s) / n)
        if wait(step):
            self._wait(min(MAX_THROTTLE_WAIT_S, wait(step)))
        return step

    @staticmethod
    def _plain_start(safe: int, refused_cost: Optional[float]) -> tuple[int, Optional[int]]:
        """(page size, size to drop to on a cost refusal) for a narrower form after a wider one is given up (Q-ORF-1).
        ``safe``: the size the wider form (a superset) was last accepted at, else 1. A cost refusal of the customer
        form at or under the documented single-query cap means Shopify's limit here is lower than documented: start at
        the known-safe size, never above (rt-siphon). Otherwise start at the normal size, refused at most once before
        dropping to the known-safe size."""
        if refused_cost is not None and refused_cost <= MAX_SINGLE_QUERY_COST:
            return safe, None
        return m.ORDERS_PAGE_SIZE, safe

    # ---- catalog and navigation (ADR 0020 section 4; only with catalog_reads) ------------------------------

    def _read_connection(self, query: str, model, field_name: str, *, page_size: int, max_items: int,
                         max_cost_points: float, max_pages: int = 1000,
                         kept: Optional[OpenRead] = None, plainer: Optional[str] = None,
                         clean: Callable[[list], list] = list) -> ConnectionRead:
        """Every node of one paginated catalog connection, up to ``max_items`` and the cost budget, from where ``kept``
        stopped. A page refused as too costly is retried at half the size (down to 1), as for orders. Never raises for
        a cap: a cap reached is ``truncated_by``, so the caller can mark the part incomplete. ``plainer``: the query
        for the whole list when Shopify refuses this one; ``clean``: what is done to a page's nodes before they are
        kept."""
        read = kept if kept is not None else _unkept(self._clock())
        old_cursor = read.part(field_name).cursor is not None
        step = page_size
        while not (part := read.part(field_name)).done:
            self._check_alive()
            if self.stats.cost_points >= max_cost_points:
                self._keep(read, field_name, [], cursor=part.cursor, done=True, cut="cost_budget", size=page_size)
                break
            size = part.size or page_size
            want = max(1, min(step, size, max_items - part.nodes))
            may_drop = plainer is not None and not read.notes.get(f"{field_name}_plainer")
            try:
                data, cost = self._graphql(query if may_drop or plainer is None else plainer,
                                           {"first": want, "after": part.cursor}, model, soft=old_cursor or may_drop,
                                           one_by_one=field_name)
            except _FormRefused:            # the cursor of an earlier step, or a field: this list again, whole
                if not old_cursor:
                    read.note(**{f"{field_name}_plainer": True})
                old_cursor = False
                read.forget(field_name)
                continue
            except _LessAtOnce as e:
                step, self._short = e.first, PATIENCE
                continue
            except _TooCostly:
                if size == 1:
                    raise StoreError("STORE_QUERY_TOO_COSTLY") from None
                page_size = part.size = max(1, size // 2)
                continue
            old_cursor = False
            self.stats.pages += 1
            conn = getattr(data, field_name)
            if len(conn.nodes) + len(self._refused) > want:
                raise StoreError("STORE_RESPONSE_INVALID")
            more, cursor = conn.pageInfo.hasNextPage, conn.pageInfo.endCursor
            if more and (not cursor or cursor == part.cursor):
                raise StoreError("STORE_RESPONSE_INVALID")       # a cursor that does not advance would loop
            cut = (None if not more else "max_items" if part.nodes + len(conn.nodes) >= max_items
                   else "max_pages" if part.pages + 1 >= max_pages else None)
            self._keep(read, field_name, clean(conn.nodes), cursor=cursor, done=not more or cut is not None, cut=cut,
                       size=size, refused=self._refused)
            if not part.done:
                step = self._pace(cost, want, size)
        return ConnectionRead(nodes=[n for p in read.pages(field_name) for n in _parsed(model, field_name, p)],
                              truncated_by=read.part(field_name).cut, refused=tuple(read.refused(field_name)))

    def read_catalog(self, *, max_products: int, max_collections: int, max_menus: int, max_cost_points: float,
                     kept: Optional[OpenRead] = None) -> CatalogRead:
        """Products (with up to 50 variants each), collections and menus. ``preflight`` must have run, and the
        session must have been built with ``catalog_reads=True`` (otherwise no catalog query is ever sent)."""
        if not self.catalog_reads or not CATALOG_SCOPES <= set(self.stats.granted_scopes):
            raise StoreError("STORE_SCOPE_MISSING")
        same = {"max_cost_points": max_cost_points, "kept": kept}
        products = self._read_connection(m.PRODUCTS_QUERY, m.ProductsData, "products",
                                         page_size=m.PRODUCTS_PAGE_SIZE, max_items=max_products, **same)
        collections = self._read_connection(m.COLLECTIONS_QUERY, m.CollectionsData, "collections",
                                            page_size=m.COLLECTIONS_PAGE_SIZE, max_items=max_collections, **same)
        read = kept if kept is not None else _unkept(self._clock())
        own = own_hosts(self.host, (n.onlineStoreUrl for n in products.nodes))
        menus = self._read_connection(m.MENUS_QUERY, m.MenusData, "menus", page_size=m.MENUS_PAGE_SIZE,
                                      max_items=max_menus, plainer=m.MENUS_QUERY_NO_ADDRESS,
                                      clean=lambda nodes: drop_addresses(nodes, own), **{**same, "kept": read})
        # Each menu is read on its own (L25): one that is too long, or that is not what the docs say, loses itself and
        # marks the menus incomplete; it used to lose the whole read, the orders too.
        kept = [n for raw in menus.nodes if (n := _parse(m.MenuNode, raw, dumped=True)) is not None]
        cut = "menu_too_long" if len(kept) < len(menus.nodes) else menus.truncated_by
        return CatalogRead(products=products, collections=collections,
                           menus=ConnectionRead(nodes=kept, truncated_by=cut),
                           fields_refused=(m.MENU_ADDRESS,) if read.notes.get("menus_plainer") else ())


def _instant(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _unkept(now: datetime) -> OpenRead:
    """A read nobody will take up again: it lives as long as the call."""
    return OpenRead([OpenRead.opening(client_id="", binding="", read_id="", opened_at=now, facts={})])


def _without(nodes: list, read: OpenRead) -> tuple[list, tuple]:
    """(the orders that can be judged, the ids of those that could not be read). An order whose later copy could not be
    read is one of these: what it is now is not known."""
    here = {n.legacyResourceId for n in nodes}
    bad = [*read.refused(ORDERS), *(i for i in read.refused(CHANGES) if i in here)]
    known = dict.fromkeys(i for i in bad if i)
    return [n for n in nodes if n.legacyResourceId not in known], (*known, *(i for i in bad if not i))


def _parsed(model, field_name: str, page: dict) -> list:
    """The nodes of a kept page, through the same strict model they came in by."""
    data = _parse(model, {field_name: {"pageInfo": {"hasNextPage": False}, "nodes": page["nodes"]}}, dumped=True)
    if data is None:
        raise StoreError("STORE_RESPONSE_INVALID")
    return getattr(data, field_name).nodes


def _order_nodes(read: OpenRead) -> list:
    """The orders of the whole read, newest first. In a read of several steps a page can overlap the one before it (it
    went on by date) and a changed order comes twice: an exact repeat is taken out, a copy that differs stays beside the
    first for the order view. Such a read speaks for the moment it was opened: orders placed since are not in it."""
    several = read.steps > 1
    held: dict[str, list] = {}
    out: list = []
    for part in (ORDERS, CHANGES):
        for page in read.pages(part):
            for raw, node in zip(page["nodes"], _parsed(m.orders_form(frozenset(page["form"] or ()))[1], "orders",
                                                        page), strict=True):
                if several:
                    copies = held.setdefault(node.legacyResourceId, [])
                    beyond = part == CHANGES and not copies and read.part(ORDERS).cut is not None
                    if raw in copies or node.createdAt > read.opened_at or beyond:
                        continue
                    copies.append(raw)
                out.append(node)
    return out


def _each_alone(model, name: str, data) -> tuple:
    """(``data`` with only the records of list ``name`` that can be read, the ids of the others), or (None, []) when it
    is not a matter of single records: the list itself is wrong, or one holds something nobody asked for, or a customer
    id that is none. Those refuse the answer, as before."""
    conn = data.get(name)
    if set(data) != {name} or not isinstance(conn, dict) or not isinstance(conn.get("nodes"), list):
        return None, []
    good, refused = [], []
    for node in conn["nodes"]:
        try:
            model.model_validate_json(json.dumps({name: {**conn, "nodes": [node]}}))
            good.append(node)
        except ValidationError as e:
            for x in e.errors(include_url=False, include_context=False, include_input=False):
                if x["type"] == "extra_forbidden" or x["loc"][:2] != (name, "nodes") or "customer" in x["loc"]:
                    return None, []
            number = node.get("legacyResourceId") if isinstance(node, dict) else None
            refused.append((canonical_numeric_id(number) if isinstance(number, str) else None) or "")
        except (ValueError, RecursionError, TypeError):
            return None, []
    return _parse(model, {name: {**conn, "nodes": good}}, dumped=True), refused


def _parse(model, raw, *, dumped: bool = False):
    """``model`` parsed from ``raw`` (JSON bytes, or a value to dump first), or None. Returning instead of raising lets
    the caller raise its StoreError outside any except block, so no exception that quotes the input is chained."""
    try:
        return model.model_validate_json(json.dumps(raw) if dumped else raw)
    except (ValidationError, ValueError, RecursionError, TypeError):
        return None


def check_scopes(granted: set, *, catalog: bool = False) -> None:
    """Refuse anything but the minimum read scopes (ADR 0020 section 4).

    ``catalog`` False (the default): exactly the order scopes. ``catalog`` True
    (amended Dec 25 2026; switched on per connection and globally): the order scopes plus ``read_products`` and
    ``read_online_store_navigation``, both required. A ``write_`` scope is refused in both modes, before anything
    else."""
    if any(s.startswith("write_") for s in granted):
        raise StoreError("STORE_TOKEN_HAS_WRITE_SCOPE")
    allowed = ALLOWED_SCOPES | CATALOG_SCOPES if catalog else ALLOWED_SCOPES
    required = REQUIRED_SCOPES | CATALOG_SCOPES if catalog else REQUIRED_SCOPES
    if granted - allowed:
        raise StoreError("STORE_TOKEN_EXCESS_SCOPE")
    if not required <= granted:
        raise StoreError("STORE_SCOPE_MISSING")
