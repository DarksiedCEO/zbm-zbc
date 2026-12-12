"""Compliance (38) activation gate for Revenue Recovery store reads (ADR 0024, founder decision Oct 30, 2026).

Andre's approved connection (``RR_STORE_CONNECTIONS_FILE``) says WHICH store may be read; Compliance says whether the
client may be served at all. Before every sync (an outbound read of the client's store) and before every snapshot
handed to the scan path, the store service asks Compliance ``GET /compliance/v1/clients/{client_id}/activation``
(caller ``revenue_recovery``). Only a current ALLOW from a Compliance on its pinned (production) seed lets the read
happen; anything else is a refusal with no store call made:

- ``COMPLIANCE_NOT_ACTIVATED`` (409): Compliance answered, and it is not a current ALLOW;
- ``COMPLIANCE_UNAVAILABLE`` (503): not configured, unreachable, a token refused, or an answer not understood.

Settings: ``DETECTION_COMPLIANCE_URL`` (https, or ``http://<service>.railway.internal[:port]``, or loopback) and the
two token FILES the image's entrypoint writes from Railway variables (``DETECTION_COMPLIANCE_TOKEN_FILE``: Compliance's
service token; ``DETECTION_COMPLIANCE_CALLER_TOKEN_FILE``: this service's caller token), read with the same strict
rules as every other secret file (config.read_secret_file). Unset: every client is refused (fail closed).

Every call has one overall deadline (default 2 x the 5 s per-operation timeout) across connect, headers, every body
read and both attempts; past it the answer is ``COMPLIANCE_UNAVAILABLE``
(tests/test_sweepfix_c3_compliance_deadline.py).
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from typing import Callable, Optional

import httpx

from .config import Secret, read_secret_file
from .net import DeadlineBackend, DnsGate, Resolver, system_resolve
from .reasons import StoreError

CALLER_HEADER = "X-Compliance-Caller-Token"
TIMEOUT_S = 5.0
MAX_RESPONSE_BYTES = 64 * 1024
# Falcon sweep C3-01 (class C3, unbounded wait): one overall deadline per require_allow call, across connect, headers,
# every body read and both attempts (default: the two attempts' per-operation timeouts, 10 s). Enforced by
# store_connector.net.DeadlineBackend, the same plumbing the Shopify session uses. Local fix; may move to the shared
# outbound-client building block (claude/rr-guards-1-20261211) once it lands.
ATTEMPTS = 2
# Compliance lookups get their own resolver threads, so a slow Compliance name never takes the store connector's.
DNS_GATE = DnsGate()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=DNS_GATE._after_fork_in_child)
_URL = re.compile(r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?|http://[a-z0-9-]{1,63}\.railway\.internal(:[0-9]{1,5})?"
                  r"|http://(127\.0\.0\.1|localhost)(:[0-9]{1,5})?")
_RULING = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_JURIS = re.compile(r"US-[A-Z]{2}|PR|GU|VI|AS|MP")


class NotConfiguredCompliance:
    connected = False

    def require_allow(self, client_id: str) -> dict:
        raise StoreError("COMPLIANCE_UNAVAILABLE")


class HttpCompliance:
    connected = True

    def __init__(self, base_url: str, service_token: Secret, caller_token: Secret,
                 transport: Optional[httpx.BaseTransport] = None, timeout_s: float = TIMEOUT_S,
                 deadline_s: Optional[float] = None, monotonic: Callable[[], float] = time.monotonic,
                 resolve: Callable[[str, int], list] = system_resolve):
        self._base = base_url.rstrip("/")
        self._service, self._caller = service_token, caller_token
        self._transport, self._timeout = transport, _seconds(timeout_s, "timeout_s")
        self._deadline = ATTEMPTS * self._timeout if deadline_s is None else _seconds(deadline_s, "deadline_s")
        self._mono = monotonic
        self._resolver = Resolver(resolve, DNS_GATE, allow_internal=True)

    def __repr__(self) -> str:
        return f"HttpCompliance({self._base!r})"

    def _bounded_transport(self, end: float) -> httpx.BaseTransport:
        """A transport whose every socket operation is bounded by the time left to ``end`` (DeadlineBackend)."""
        transport = httpx.HTTPTransport(trust_env=False)
        pool = getattr(transport, "_pool", None)
        if pool is None or not hasattr(pool, "_network_backend"):
            raise StoreError("COMPLIANCE_UNAVAILABLE")          # never call Compliance without a hard deadline
        pool._network_backend = DeadlineBackend(self._mono, end, resolver=self._resolver)
        return transport

    def _get(self, path: str) -> Optional[tuple[int, bytes]]:
        headers = {"Authorization": f"Bearer {self._service.reveal()}", CALLER_HEADER: self._caller.reveal(),
                   "Accept-Encoding": "identity", "Accept": "application/json"}
        end = self._mono() + self._deadline
        for _attempt in range(ATTEMPTS):
            left = end - self._mono()
            if left <= 0:
                return None
            transport = self._transport if self._transport is not None else self._bounded_transport(end)
            try:
                with httpx.Client(timeout=httpx.Timeout(min(self._timeout, left)), transport=transport,
                                  follow_redirects=False, trust_env=False) as c:
                    with c.stream("GET", self._base + path, headers=headers) as resp:
                        if resp.headers.get("content-encoding", "identity").strip().lower() not in ("", "identity"):
                            return None
                        buf = bytearray()
                        for chunk in resp.iter_bytes():
                            if self._mono() >= end:
                                return None
                            buf += chunk
                            if len(buf) > MAX_RESPONSE_BYTES:
                                return None
                        if resp.status_code >= 500:
                            continue
                        return resp.status_code, bytes(buf)
            except httpx.HTTPError:
                continue
        return None

    def require_allow(self, client_id: str) -> dict:
        """{ruling_id, jurisdiction} for a current ALLOW; StoreError otherwise (never a pass)."""
        got = self._get(f"/compliance/v1/clients/{client_id}/activation")
        if got is None or got[0] != 200:
            raise StoreError("COMPLIANCE_UNAVAILABLE")
        try:
            d = json.loads(got[1])
            if not isinstance(d, dict) or d.get("client_id") != client_id or d.get("lane") != "client":
                raise ValueError("not this client")
            rid, juris = d.get("ruling_id"), d.get("jurisdiction")
            if d.get("decision") not in ("ALLOW", "REFUSE") or not isinstance(d.get("current"), bool) \
                    or not isinstance(d.get("seed_pinned"), bool):
                raise ValueError("decision")
            if (rid is not None and not (isinstance(rid, str) and _RULING.fullmatch(rid))) or \
                    (juris is not None and not (isinstance(juris, str) and _JURIS.fullmatch(juris))):
                raise ValueError("fields")
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise StoreError("COMPLIANCE_UNAVAILABLE") from None
        if d["decision"] != "ALLOW" or d["current"] is not True or d["seed_pinned"] is not True or not rid or not juris:
            raise StoreError("COMPLIANCE_NOT_ACTIVATED")
        return {"ruling_id": rid, "jurisdiction": juris}


def _seconds(value, name: str) -> float:
    """A finite, positive number of seconds; anything else (nan, inf, a bool, a string) is refused (classes C1/C2)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number of seconds above 0")
    try:
        seconds = float(value)              # rt-gremlin: an int too large for a float is a ValueError, not Overflow
    except OverflowError:
        raise ValueError(f"{name} must be a finite number of seconds above 0") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} must be a finite number of seconds above 0")
    return seconds


def compliance_from_env(env):
    url = (env.get("DETECTION_COMPLIANCE_URL") or "").strip().rstrip("/")
    tok = (env.get("DETECTION_COMPLIANCE_TOKEN_FILE") or "").strip()
    call = (env.get("DETECTION_COMPLIANCE_CALLER_TOKEN_FILE") or "").strip()
    if not (url and tok and call) or not _URL.fullmatch(url):
        return NotConfiguredCompliance()
    try:
        return HttpCompliance(url, read_secret_file(tok), read_secret_file(call))
    except (StoreError, ValueError):
        return NotConfiguredCompliance()


__all__ = ["HttpCompliance", "NotConfiguredCompliance", "compliance_from_env"]
