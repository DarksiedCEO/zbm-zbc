"""Before anybody pays: can this service do what a client's audit needs of it, as it is set up now?

A setting that is only missed after the payment costs a client his money's worth. So the launcher (serve.py) asks
``faults`` first and does not start with one, when the audit job is let in here at all: DETECTION_SVCID_KEYS holds a key
for ``audit_desk``. Where it does not, no audit is sold and nothing is demanded. ``hints`` are about one client, or about
something that is refused before the payment anyway: they are printed and stop nothing. No text here holds a secret.

A key can also run out while the service runs: ``POST /stores/measure`` and the paid read ask ``scan_can_ask`` each time.
"""

from __future__ import annotations

from collections.abc import Mapping

import svc_identity
from store_connector import service
from store_connector.config import CATALOG_READS_ENV, load_connections
from store_connector.progress import FOLDER_ENV
from store_connector.reasons import StoreError

JOB, SCANNER = "audit_desk", "orchestrator"
DEADLINE_ENV = "RR_STORE_SYNC_DEADLINE_SECONDS"
MOST_DEADLINE_S = 200.0             # audit-py stops listening after 240 s (net_detection.SYNC_S) and asks for a new read
SALE_TAKES_S = 24 * 3600.0          # from a yes to the scan of a client who pays the same day


def scan_can_ask(mode: svc_identity.Mode, ring: svc_identity.Keyring | None, at: float) -> bool:
    """Whether orchestrator-go can call the checks at this time. The shared token counts wherever it is taken; whether
    the orchestrator holds the same key as we do is its own to find out."""
    return mode is not svc_identity.Mode.ON or (ring is not None and ring.holds(SCANNER, at))


def _switch(env: Mapping[str, str], name: str, on: bool, what: str) -> str | None:
    if on:
        return None
    state = "is set, but not to 1, which counts as off" if (env.get(name) or "").strip() else "is not set"
    return f"{name} {state}: {what}"


def _connections_file(env: Mapping[str, str]) -> str | None:
    return (env.get("RR_STORE_CONNECTIONS_FILE") or "").strip() or None


def faults(env: Mapping[str, str], now: float) -> list[str]:
    """What makes every audit fail after it was paid for, in one sentence each; empty when nothing does."""
    mode = svc_identity.mode_from_env(env)
    if mode is svc_identity.Mode.OFF:
        return []                                       # the job signs its calls: with this off it is not let in
    ring = svc_identity.Keyring.from_env(env, now)
    if not ring.holds(JOB, now):
        return []
    out = [_switch(env, service.PAYMENT_CHECKS_ENV, service.payment_checks_enabled(env),
                   "without the payment check no client report can be made"),
           _switch(env, CATALOG_READS_ENV, service.catalog_reads_enabled(env),
                   "without the store's products and menus four of the audit's six questions have no answer")]
    if not scan_can_ask(mode, ring, now + SALE_TAKES_S):
        out.append(f"{svc_identity.KEYS_ENV} holds no key for {SCANNER} that is good for another day: "
                   "a paid store would be read and then not be scanned")
    deadline = service.sync_deadline(env)
    if deadline > MOST_DEADLINE_S:
        out.append(f"{DEADLINE_ENV} is {deadline:.0f}, the most for an audit is {MOST_DEADLINE_S:.0f}: the audit job stops "
                   "listening before such a step ends, and begins the read again and again")
    return [x for x in out if x is not None]


def hints(env: Mapping[str, str]) -> list[str]:
    """What a person should see at the start. Each of these is refused by POST /stores/measure, before the payment."""
    out = []
    if not _connections_file(env):
        out.append("RR_STORE_CONNECTIONS_FILE is not set: no store is connected")
    else:
        try:
            without = sorted(c.client_id for c in load_connections(_connections_file(env)).values()
                             if not c.catalog_reads)
        except StoreError as e:
            out.append(f"RR_STORE_CONNECTIONS_FILE: {e} ({e.code})")
        else:
            if without:
                out.append(f'no audit can be sold to {", ".join(without)}: "catalog_reads": true is missing in the '
                           "connection")
    if service.StoreService.from_env(env).killed():
        out.append("a store kill switch is on: no store is read")
    if (env.get(FOLDER_ENV) or "").strip():
        out.append(f"{FOLDER_ENV} is set: unfinished store reads go to the disk, which ADR 0020 does not allow")
    return out
