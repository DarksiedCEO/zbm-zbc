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
    ``read_orders`` / ``read_all_orders`` is refused. A session built with ``catalog_reads=True`` (the PROPOSED ADR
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
from datetime import datetime, timedelta
from typing import Callable, Optional
from urllib.parse import urlencode

import httpx
from pydantic import ValidationError

from . import orders_query as oq
from . import shopify_models as m
from .config import Secret
from .net import DNS_GATE, DeadlineBackend, DnsGate, Resolver, system_resolve
from .reasons import StoreError
from .shop_domain import graphql_url, shop_host, token_url

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
ALLOWED_SCOPES = frozenset({"read_orders", "read_all_orders"})
REQUIRED_SCOPES = frozenset({"read_orders"})
# docs/adr/0020-amendment-draft-read-catalog.md (PROPOSED): only for a session with catalog reads switched on.
CATALOG_SCOPES = frozenset({"read_products", "read_online_store_navigation"})
READ_ORDERS_WINDOW_DAYS = 60            # S10: read_orders alone covers orders created in the last 60 days
MIN_THROTTLE_WAIT_S = 1.0               # S7: "The recommended backoff time is one second"
MAX_THROTTLE_WAIT_S = 10.0
MAX_SINGLE_QUERY_COST = 1000.0          # S6: a single query may not exceed 1,000 points
RETRY_STATUSES = frozenset({500, 502, 503, 504})


class _Retry(Exception):
    """A transport failure or 5xx a retry may cure."""


class _Throttled(Exception):
    def __init__(self, wait_s: float):
        super().__init__("throttled")
        self.wait_s = wait_s


class _TooCostly(Exception):
    def __init__(self, requested: Optional[float] = None):
        self.requested = requested          # the requestedQueryCost Shopify reported, if any


class _FormRefused(Exception):
    """A form of the orders query with a soft field group (the customer id, the audit's fields) was refused: a GraphQL
    error answer other than throttling, cost, shop state or a server error, or an envelope that does not parse. The
    read goes on with the widest form that Shopify takes (orders_query.narrower); a customer field given up makes
    customer matching NOT COVERED with ``reason`` (a fixed code of ours, never Shopify's text). Data the customer model refuses (a malformed customer node) is NOT this: the read fails
    STORE_RESPONSE_INVALID, as before (tests/test_failed_payments_leak39.py)."""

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


@dataclass
class CatalogRead:
    products: ConnectionRead
    collections: ConnectionRead
    menus: ConnectionRead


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
                 catalog_reads: bool = False):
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
                    return resp.status_code, picked, b"".join(chunks)
        except StoreError:
            raise
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            if self._left() <= 0:
                raise StoreError("STORE_DEADLINE_EXCEEDED") from None
            raise _Retry() from None
        except Exception:                                           # anything else is a malformed exchange
            raise StoreError("STORE_RESPONSE_INVALID") from None

    def _with_retries(self, once: Callable[[], object]):
        """Run ``once`` with bounded throttle waits and bounded retries of transport failures / 5xx."""
        throttles = unavailable = 0
        while True:
            try:
                return once()
            except _Throttled as t:
                throttles += 1
                self.stats.throttle_waits += 1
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

    def _graphql(self, query: str, variables: dict, model, *, soft: bool = False):
        """``soft`` (the customer form only): an error answer other than throttling, cost, shop state or a server
        error, or an envelope that does not parse, raises ``_FormRefused`` instead of failing the sync."""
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
                    raise _Throttled(_throttle_wait(cost))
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
            parsed = _parse(model, env.data, dumped=True)
            if parsed is None:
                # outside the except block, so the pydantic error (whose text quotes the input, e.g. a customer id) is
                # not this error's __context__ (rt-gremlin, Dec 11 2026)
                raise StoreError("STORE_RESPONSE_INVALID")
            return parsed, cost

        return self._with_retries(once)

    def preflight(self) -> m.PreflightData:
        """Scopes, shop identity and currency, before any order is read."""
        data, _ = self._graphql(m.PREFLIGHT_QUERY, {}, m.PreflightData)
        granted = {s.handle for s in data.currentAppInstallation.accessScopes}
        check_scopes(granted, catalog=self.catalog_reads)
        self.stats.granted_scopes = sorted(granted)
        if data.shop.myshopifyDomain.lower() != self.host:
            raise StoreError("STORE_SHOP_MISMATCH")
        if data.shop.currencyCode != "USD":
            raise StoreError("STORE_CURRENCY_UNSUPPORTED")
        return data

    def read_orders(self, *, now: datetime, lookback_days: int, max_orders: int, max_cost_points: float,
                    max_pages: int = 1000, shipping_fee: bool = False, with_customer: bool = False,
                    audit_fields: bool = False) -> OrdersRead:
        """Orders created in the lookback window, newest first, capped. ``preflight`` must have run.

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
        asked = form = oq.groups_for_switches(shipping_fee=shipping_fee, customer=with_customer, audit=audit_fields)
        next_forms: list = []                                # what is left to try since Shopify last refused a form
        refused_why = ""                                     # why the form that began this search was refused
        given_up: dict = {}                                  # group -> why, once a form without it was accepted
        safe = 1                                             # the last page size it was accepted at
        limited = False
        if lookback_days > READ_ORDERS_WINDOW_DAYS and "read_all_orders" not in self.stats.granted_scopes:
            lookback_days, limited = READ_ORDERS_WINDOW_DAYS, True
        start = (now - timedelta(days=lookback_days)).replace(microsecond=0)
        q = f"created_at:>='{start.strftime('%Y-%m-%dT%H:%M:%SZ')}'"
        orders: list = []
        after: Optional[str] = None
        size = m.ORDERS_PAGE_SIZE                            # the page size of the form in use
        drop_to: Optional[int] = None                        # plain form on its first, normal size: if refused, here
        truncated: Optional[str] = None
        if self.stats.cost_points >= max_cost_points:
            raise StoreError("STORE_COST_BUDGET_EXHAUSTED")
        for _ in range(max_pages):
            self._check_alive()
            want = min(size, max_orders - len(orders))
            query, model = m.orders_form(form)
            may_drop = any(oq.GROUPS[g].soft for g in form)
            soft = may_drop and not given_up                 # one search in a read: later errors are errors
            try:
                data, cost = self._graphql(query, {"first": want, "after": after, "q": q}, model, soft=soft)
            except _FormRefused as e:
                if not next_forms:
                    next_forms, refused_why = oq.narrower(form), e.reason
                form = next_forms.pop(0)
                size, drop_to = self._plain_start(safe, None)
                self.stats.page_size_final = size
                continue
            except _TooCostly as e:
                if size == 1 and may_drop:
                    if not next_forms:
                        next_forms, refused_why = oq.narrower(form), "customer_query_too_costly"
                    form = next_forms.pop(0)
                    size, drop_to = self._plain_start(safe, e.requested)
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
            self.stats.pages += 1
            safe, drop_to, next_forms = want, None, []
            for g in asked - form:
                given_up.setdefault(g, refused_why)
            conn = data.orders
            if len(conn.nodes) > want:
                raise StoreError("STORE_RESPONSE_INVALID")
            orders.extend(conn.nodes)
            if not conn.pageInfo.hasNextPage:
                break
            if not conn.pageInfo.endCursor or conn.pageInfo.endCursor == after:
                raise StoreError("STORE_RESPONSE_INVALID")       # a cursor that does not advance would loop
            if len(orders) >= max_orders:
                truncated = "max_orders"
                break
            if self.stats.cost_points >= max_cost_points:
                truncated = "cost_budget"
                break
            after = conn.pageInfo.endCursor
            if cost is not None and cost.requestedQueryCost is not None:
                deficit = cost.requestedQueryCost - cost.throttleStatus.currentlyAvailable
                if deficit > 0:                                   # pace before the bucket runs dry
                    self._wait(min(MAX_THROTTLE_WAIT_S, deficit / cost.throttleStatus.restoreRate))
        else:
            truncated = "max_pages"
        return OrdersRead(orders=orders, truncated_by=truncated, window_start=start, lookback_days=lookback_days,
                          lookback_limited_by_scope=limited, stats=self.stats,
                          customer_form_refused=given_up.get(oq.CUSTOMER_ID),
                          fields_refused=tuple(sorted(set(given_up) & set(oq.AUDIT_GROUPS))))

    @staticmethod
    def _plain_start(safe: int, refused_cost: Optional[float]) -> tuple[int, Optional[int]]:
        """(page size, size to drop to on a cost refusal) for a narrower form after a wider one is given up (Q-ORF-1).
        ``safe``: the size the wider form (a superset) was last accepted at, else 1. A cost refusal of the customer form at or under the documented single-query cap means Shopify's limit here
        is lower than documented: start at the known-safe size, never above (rt-siphon). Otherwise start at the normal
        size, refused at most once before dropping to the known-safe size."""
        if refused_cost is not None and refused_cost <= MAX_SINGLE_QUERY_COST:
            return safe, None
        return m.ORDERS_PAGE_SIZE, safe

    # ---- catalog and navigation (PROPOSED amendment; only with catalog_reads) -------------------------------

    def _read_connection(self, query: str, model, field_name: str, *, page_size: int, max_items: int,
                         max_cost_points: float, max_pages: int = 1000) -> ConnectionRead:
        """Every node of one paginated catalog connection, up to ``max_items`` and the cost budget. A page refused
        as too costly is retried at half the size (down to 1), as for orders. Never raises for a cap: a cap reached
        is ``truncated_by``, so the caller can mark the part incomplete."""
        nodes: list = []
        after: Optional[str] = None
        size = page_size
        for _ in range(max_pages):
            self._check_alive()
            if self.stats.cost_points >= max_cost_points:
                return ConnectionRead(nodes=nodes, truncated_by="cost_budget")
            want = min(size, max_items - len(nodes))
            try:
                data, cost = self._graphql(query, {"first": want, "after": after}, model)
            except _TooCostly:
                if size == 1:
                    raise StoreError("STORE_QUERY_TOO_COSTLY") from None
                size = max(1, size // 2)
                continue
            self.stats.pages += 1
            conn = getattr(data, field_name)
            if len(conn.nodes) > want:
                raise StoreError("STORE_RESPONSE_INVALID")
            nodes.extend(conn.nodes)
            if not conn.pageInfo.hasNextPage:
                return ConnectionRead(nodes=nodes, truncated_by=None)
            if not conn.pageInfo.endCursor or conn.pageInfo.endCursor == after:
                raise StoreError("STORE_RESPONSE_INVALID")       # a cursor that does not advance would loop
            if len(nodes) >= max_items:
                return ConnectionRead(nodes=nodes, truncated_by="max_items")
            after = conn.pageInfo.endCursor
            if cost is not None and cost.requestedQueryCost is not None:
                deficit = cost.requestedQueryCost - cost.throttleStatus.currentlyAvailable
                if deficit > 0:
                    self._wait(min(MAX_THROTTLE_WAIT_S, deficit / cost.throttleStatus.restoreRate))
        return ConnectionRead(nodes=nodes, truncated_by="max_pages")

    def read_catalog(self, *, max_products: int, max_collections: int, max_menus: int,
                     max_cost_points: float) -> CatalogRead:
        """Products (with up to 50 variants each), collections and menus. ``preflight`` must have run, and the
        session must have been built with ``catalog_reads=True`` (otherwise no catalog query is ever sent)."""
        if not self.catalog_reads or not CATALOG_SCOPES <= set(self.stats.granted_scopes):
            raise StoreError("STORE_SCOPE_MISSING")
        products = self._read_connection(m.PRODUCTS_QUERY, m.ProductsData, "products",
                                         page_size=m.PRODUCTS_PAGE_SIZE, max_items=max_products,
                                         max_cost_points=max_cost_points)
        collections = self._read_connection(m.COLLECTIONS_QUERY, m.CollectionsData, "collections",
                                            page_size=m.COLLECTIONS_PAGE_SIZE, max_items=max_collections,
                                            max_cost_points=max_cost_points)
        menus = self._read_connection(m.MENUS_QUERY, m.MenusData, "menus", page_size=m.MENUS_PAGE_SIZE,
                                      max_items=max_menus, max_cost_points=max_cost_points)
        # Each menu is read on its own (L25): one that is too long, or that is not what the docs say, loses itself and
        # marks the menus incomplete; it used to lose the whole read, the orders too.
        kept = [n for raw in menus.nodes if (n := _parse(m.MenuNode, raw, dumped=True)) is not None]
        cut = "menu_too_long" if len(kept) < len(menus.nodes) else menus.truncated_by
        return CatalogRead(products=products, collections=collections,
                           menus=ConnectionRead(nodes=kept, truncated_by=cut))


def _parse(model, raw, *, dumped: bool = False):
    """``model`` parsed from ``raw`` (JSON bytes, or a value to dump first), or None. Returning instead of raising lets
    the caller raise its StoreError outside any except block, so no exception that quotes the input is chained."""
    try:
        return model.model_validate_json(json.dumps(raw) if dumped else raw)
    except (ValidationError, ValueError, RecursionError, TypeError):
        return None


def check_scopes(granted: set, *, catalog: bool = False) -> None:
    """Refuse anything but the minimum read scopes (ADR 0020 section 4).

    ``catalog`` False (the default, and the only mode ADR 0020 approves): exactly the order scopes. ``catalog`` True
    (PROPOSED amendment, switched on per connection and globally): the order scopes plus ``read_products`` and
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
