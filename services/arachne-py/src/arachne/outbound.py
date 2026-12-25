"""The one door to the network. Every request of Arachne (page, robots.txt, sitemap, status check, a rendered page's
sub-request) is made by ``Outbound``: kill switches, robots.txt, the host's turn, the crawl's budget, then the certified
fetcher, which vets and pins the address. No other module opens a connection (tests/test_outbound.py reads the imports).

Redirects are not followed here: the target is handed back, and goes through this door like any other address."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache

import httpx

from arachne import robots_rules
from arachne.control import Control
from arachne.urls import BadUrl, Url, parse
from primitives import Killed
from primitives.fetch import ROBOTS_MAX_BYTES, Fetcher, FetchResult, default_policy, system_resolver

HEADERS = ("content-type", "content-length", "content-encoding", "content-language", "location", "x-robots-tag",
           "last-modified", "etag", "link", "cache-control", "vary", "retry-after", "refresh",
           "strict-transport-security", "server", "access-control-allow-origin", "access-control-allow-credentials")
READABLE = ("text/", "application/xhtml+xml", "application/xml", "application/rss+xml", "application/atom+xml")
HARD = ("TIMEOUT", "CONNECT_FAILED", "PROTOCOL_ERROR")
ROBOTS_HOPS = 5
ROBOTS_TRIES = 3


@dataclass(frozen=True)
class Loopback:
    """Test sites on this machine: ``{"shop.test": port}`` makes http://shop.test/ mean 127.0.0.1:port. Only names in
    ``.test`` (reserved, never on the internet), only the names given. With it set no other name is resolved at all, so
    a test cannot reach the internet; every other private address is refused as always."""

    sites: dict[str, int]

    def __post_init__(self):
        if not all(name.endswith(".test") and 0 < port < 65536 for name, port in self.sites.items()):
            raise ValueError("local test sites need a name ending in .test and a port")

    def resolve(self, host: str, port: int) -> list[str]:
        if host in self.sites:
            return ["127.0.0.1"]
        if host == "localhost" or ":" in host or host.replace(".", "").isdigit():
            return system_resolver(host, port)
        raise OSError("local test run: no names are looked up")

    def allow(self, host: str, ip: str, port: int) -> bool:
        return (host in self.sites and ip == "127.0.0.1" and port == 80) or default_policy(host, ip, port)


@dataclass
class Answer:
    state: str                                 # OK, or why there is no answer
    status: int | None = None
    headers: dict = field(default_factory=dict)
    body: bytes | None = None
    redirect_to: str | None = None
    ms: int = 0
    ttfb_ms: int | None = None
    wire_bytes: int = 0
    wait: float = 0.0                          # for WAIT: ask again after this many seconds


class _Counted(httpx.SyncByteStream):
    def __init__(self, inner: httpx.SyncByteStream, tap: _Tap):
        self.inner, self.tap = inner, tap

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.inner:
            self.tap.wire += len(chunk)
            yield chunk

    def close(self) -> None:
        self.inner.close()


class _Tap(httpx.HTTPTransport):
    """The certified fetcher's transport for one request: adds validators, notes status, headers, first byte and bytes
    on the wire, and leaves the body of an answer nobody will read on the server."""

    def __init__(self, verify: object, extra: dict, readable: tuple[str, ...] | None, loopback: Loopback | None):
        super().__init__(verify=verify, trust_env=False)
        self.extra, self.readable, self.loopback = extra, readable, loopback
        self.wire, self.status, self.headers, self.ttfb = 0, None, {}, None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.headers.update(self.extra)
        port = (self.loopback.sites if self.loopback else {}).get(request.headers["host"])
        if port is not None and request.url.host == "127.0.0.1":
            request.url = request.url.copy_with(port=port)
        began = time.monotonic()
        resp = super().handle_request(request)
        self.ttfb = round((time.monotonic() - began) * 1000)
        self.status = resp.status_code
        self.headers = {k: resp.headers[k][:2000] for k in HEADERS if k in resp.headers}
        kind = resp.headers.get("content-type", "text/html").split(";")[0].strip().lower()
        if self.readable is None or kind.startswith(self.readable):
            return httpx.Response(resp.status_code, headers=resp.headers, stream=_Counted(resp.stream, self))
        resp.close()
        kept = {k: v for k, v in self.headers.items() if k in ("content-type", "location")}
        return httpx.Response(resp.status_code, headers=kept, stream=httpx.ByteStream(b""))


def retry_after(value: str | None, now: float) -> float | None:
    """Seconds, or an HTTP date."""
    if not value:
        return None
    if value.strip().isdecimal():
        return float(value.strip()[:9])
    try:
        when: datetime = parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - now)
    except (ValueError, TypeError, OverflowError):
        return None


@lru_cache(maxsize=256)
def _rules(text: str) -> robots_rules.Rules:
    return robots_rules.read(text)


class Outbound:
    def __init__(self, control: Control, *, min_delay: float = 1.0, timeout_s: float = 10, backoff: float = 5.0,
                 robots_ttl: float = 3600.0, loopback: Loopback | None = None, bot_info_url: str | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if min_delay < 1.0 and loopback is None:
            raise ValueError("less than one second between requests is for local test sites only")
        self.control, self.min_delay, self.timeout_s, self.backoff = control, min_delay, timeout_s, backoff
        self.robots_ttl, self.loopback, self.bot_info_url, self.sleep = robots_ttl, loopback, bot_info_url, sleep
        self.verify = httpx.create_ssl_context()

    # ---------------------------------------------------------------------------------------------------- turns

    def reserve(self, gate: str, delay: float | None = None) -> float:
        """``delay``: the pace the owner of this host agreed to; without one, ours. The crawl-delay holds for both."""
        return self.control.reserve(gate, self.min_delay if delay is None else delay, hold=2 * self.timeout_s + 5)

    def _turn(self, gate: str, guard: Callable, limit: float) -> bool:
        """Wait for a turn, at most ``limit`` seconds; the kill switches are read while waiting."""
        end = time.monotonic() + limit
        while (wait := self.reserve(gate)) > 0:
            if time.monotonic() + wait > end:
                return False
            guard()
            self.sleep(min(wait, 0.25))
        return True

    def _guard(self, tenant: str, crawl: str, gate: str, render: bool) -> Callable:
        def guard(**_: object) -> None:
            self.control.check(tenant=tenant, crawl=crawl, host=gate, render=render)
        return guard

    # -------------------------------------------------------------------------------------------------- requests

    def get(self, url: Url, *, tenant: str, crawl: str, count: Callable[[str], bool], purpose: str = "page",
            reserved: bool = False, readable: tuple[str, ...] | None = READABLE, validators: dict | None = None,
            max_bytes: int = 5 * 1024 * 1024, accept: str | None = None, ua: str = "bot", render: bool = False,
            wait_s: float = 0.0, delay: float | None = None) -> Answer:
        """One request, or the reason why none was made. ``reserved``: the caller holds this host's turn (it is always
        given up here). ``count(purpose)`` is asked right before anything is sent; False means no budget is left.
        WAIT means nothing was sent for this address: ask again after ``wait`` seconds."""
        guard = self._guard(tenant, crawl, url.gate, render)
        holding = reserved
        try:
            guard()
            if not holding:
                if not self._turn(url.gate, guard, wait_s):
                    return Answer("WAIT", wait=max(0.01, self._ahead(url.gate)))
                holding = True
            origin = url.url[:url.url.index("/", 8)]
            row = self.control.robots(origin)
            if row is None or row["expires"] <= self.control.clock():
                holding = False                        # reading robots.txt uses up this turn
                if not self._read_robots(origin, url.gate, guard, count, row["fails"] if row else 0):
                    return Answer("BUDGET")
                return Answer("WAIT", wait=max(0.001, self._ahead(url.gate)))
            verdict = self._robots(row, url.url[len(origin):])
            if verdict is not None:
                return verdict
            if not count(purpose):
                return Answer("BUDGET")
            holding = False
            return self._send(url, guard, readable, validators, max_bytes, accept, ua, delay)
        except Killed as killed:
            return Answer("KILLED", headers={"switch": killed.code})
        finally:
            if holding:
                self.control.give_back(url.gate)

    def _ahead(self, gate: str) -> float:
        row = self.control.host(gate)
        return row["next_at"] - self.control.clock() if row else 0.0

    def _send(self, url: Url, guard: Callable, readable: tuple[str, ...] | None, validators: dict | None,
              max_bytes: int, accept: str | None, ua: str, delay: float | None = None) -> Answer:
        tap = _Tap(self.verify, validators or {}, readable, self.loopback)
        where = {"resolver": self.loopback.resolve, "policy": self.loopback.allow} if self.loopback else {}
        fetcher = Fetcher(timeout_s=self.timeout_s, max_bytes=max_bytes, max_redirects=0, transport=tap,
                          bot_info_url=self.bot_info_url, **where)
        began = time.monotonic()
        verdict = "hard"
        try:
            wanted = {"accept": accept} if accept else {}
            got = fetcher.fetch(url.url, ua=ua, honor_robots=False, guard=guard, **wanted)
            out = self._answer(got, tap)
            out.ms = round((time.monotonic() - began) * 1000)
            if out.state == "KILLED" or (out.state != "OK" and out.state not in HARD):
                verdict = "ok"                         # our refusal, or a page we cannot take: not the host's strain
            elif out.state != "OK" and out.status is not None:
                verdict = "soft"                       # it answered, and then dripped or broke off: this page's fault
            elif out.state == "OK":
                verdict = "hard" if out.status in (429, 503) else "soft" if out.status >= 500 else "ok"
        finally:
            asked = retry_after(tap.headers.get("retry-after"), self.control.clock()) if verdict != "ok" else None
            self.control.finish(url.gate, self.min_delay if delay is None else delay, verdict, self.backoff, asked)
        return out

    @staticmethod
    def _answer(got: FetchResult, tap: _Tap) -> Answer:
        out = Answer(got.state, tap.status, tap.headers, got.body, None, 0, tap.ttfb, tap.wire)
        if got.redirects:                              # one hop was answered; max_redirects=0 names it "too many"
            out.state, out.redirect_to = "OK", got.final_url
        elif got.state == "REFUSED_URL" and tap.status is not None:
            out.state = "OK"                           # answered with a Location that is no address: kept as a header
        return out

    # ------------------------------------------------------------------------------------------------ robots.txt

    def rules(self, origin: str) -> robots_rules.Rules | None:
        row = self.control.robots(origin)
        return _rules(row["text"]) if row and row["state"] == "READ" else None

    def open_to_us(self, url: Url) -> bool | None:
        """What the robots.txt read last says of this address; None when it has to be read first."""
        origin = url.url[:url.url.index("/", 8)]
        row = self.control.robots(origin)
        if row is None or row["expires"] <= self.control.clock():
            return None
        return self._robots(row, url.url[len(origin):]) is None

    def _robots(self, row: sqlite3.Row, path: str) -> Answer | None:
        """None: robots.txt leaves this address open."""
        if row["state"] == "ABSENT":
            return None
        if row["state"] == "READ":
            return None if _rules(row["text"]).allowed(path) else Answer("BLOCKED_BY_ROBOTS")
        if row["fails"] < ROBOTS_TRIES:
            return Answer("WAIT", wait=max(0.01, row["expires"] - self.control.clock()))
        return Answer("ROBOTS_" + row["state"], status=row["status"])

    def _read_robots(self, origin: str, gate: str, guard: Callable, count: Callable[[str], bool], fails: int) -> bool:
        """RFC 9309: 2xx is read, 4xx means no rules, anything else means do not crawl. 429 is a refusal, not an
        absent file. Every redirect hop takes a turn at its own host."""
        here, out = parse(origin + "/robots.txt"), Answer("TOO_MANY_REDIRECTS")
        for hop in range(ROBOTS_HOPS + 1):
            if hop and not self._turn(here.gate, guard, 60):
                out = Answer("TIMEOUT")
                break
            if not count("robots"):
                self.control.give_back(here.gate)
                return False
            out = self._send(here, guard, None, None, ROBOTS_MAX_BYTES, "text/plain,*/*;q=0.5", "bot")
            if out.state == "KILLED":
                raise Killed(out.headers.get("switch", "ALL"))
            if out.redirect_to is None:
                break
            try:
                here = parse(out.redirect_to)
            except BadUrl:
                out = Answer("REFUSED_URL")
                break
            out = Answer("TOO_MANY_REDIRECTS")
        if out.state == "OK" and out.status < 300:
            text = (out.body or b"").decode("utf-8-sig", errors="replace")
            self.control.keep_robots(origin, "READ", out.status, text, self.robots_ttl, 0, here.url)
            self.control.set_delay(gate, _rules(text).delay)
        elif out.state == "OK" and 300 <= out.status < 500 and out.status != 429:
            self.control.keep_robots(origin, "ABSENT", out.status, "", self.robots_ttl, 0, here.url)
            self.control.set_delay(gate, 0)
        else:
            state = "REFUSED" if out.state == "OK" else out.state
            fails = fails % ROBOTS_TRIES + 1           # after a full round of tries the count starts again
            if state not in (*HARD, "REFUSED"):
                fails = ROBOTS_TRIES                   # a dead name or a private address does not get better
            ttl = self.robots_ttl if fails == ROBOTS_TRIES else min(self.backoff * 2 ** fails, self.robots_ttl)
            self.control.keep_robots(origin, state, out.status, "", ttl, fails, here.url)
        return True
