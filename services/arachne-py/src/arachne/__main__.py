"""python -m arachne crawl | export | verify | kill | lift | site-add | site-remove | sites | run | purge | send |
notices.

What the records mean: docs/contract-v2.md."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from pathlib import Path

from arachne import retention, urls
from arachne.config import Config, permission
from arachne.control import SCOPES, Control
from arachne.coordinator import Coordinator, Schedule
from arachne.engine import Crawl, open_stores
from arachne.evidence import Evidence
from arachne.outbound import Loopback, Outbound
from arachne.reader import Reader
from arachne.readers import Reader as PageReader
from arachne.record import Recorder
from arachne.renderer import Renderer
from arachne.sender import Sender, why_not
from arachne.seo_client import SeoClient
from arachne.store import TenantStore
from ledger import UnconfiguredLedgerClient, ledger_from_env


def _site(text: str) -> tuple[str, int]:
    name, _, port = text.partition("=")
    return name, int(port)


def _crawl(a: argparse.Namespace) -> int:
    local = Loopback(dict(a.loopback_test)) if a.loopback_test else None
    client = ledger_from_env(dict(os.environ))
    recorded = not isinstance(client, UnconfiguredLedgerClient)
    if local is None and not recorded:
        print("refused: a crawl outside the local test setting needs the evidence ledger", file=sys.stderr)
        return 2
    if a.crawl is None:
        seed = urls.parse(a.seed)
        config = Config(**{"render": a.render, "check_external": a.check_external, "check_assets": a.check_assets,
                           **({"max_pages": a.max_pages} if a.max_pages else {}), **json.loads(a.config)})
        if permission(config, seed, [seed.host, *a.host]) is None:
            print("refused: a site is crawled with its owner's recorded consent (own_site_consent) or on a recorded"
                  " basis (site_basis)", file=sys.stderr)
            return 2
    folder = Path(a.data)
    lock, control = open_stores(folder)
    store = TenantStore(folder, a.tenant)
    store.recover()
    renderer = None
    door, read = Outbound(control, min_delay=a.delay, loopback=local, backoff=0.05 if local else 5.0), PageReader()
    try:
        crawl = a.crawl
        if crawl is None:
            crawl = store.create_crawl(seed, [seed.host, *a.host], config.as_dict(), a.previous)
        renderer = Renderer() if json.loads(store.crawl(crawl)["config"])["render"] else None
        evidence = Evidence(store, Recorder(client)) if recorded else None
        state = Crawl(store, door, crawl, read, evidence=evidence, renderer=renderer).run(a.workers)
        print(json.dumps({"crawl_id": crawl, "state": state}))
        return 0 if state == "COMPLETE" else 3
    finally:
        if renderer is not None:
            renderer.close()
        read.close()
        store.close()
        control.close()
        lock.close()


def _export(a: argparse.Namespace) -> int:
    r = Reader(a.data, a.tenant)
    what = {"pages": r.pages, "links": r.links, "changes": r.changes, "robots": r.robots,
            "summary": lambda c: [r.summary(c)], "links-feed": lambda c: [r.links_feed(c)]}[a.what]
    for record in what(a.crawl):
        print(json.dumps(record))
    r.close()
    return 0


def _verify(a: argparse.Namespace) -> int:
    r = Reader(a.data, a.tenant)
    faults = r.verify(a.crawl)
    r.close()
    print("\n".join(faults) or "every stored row and body gives the roots kept here")
    return 1 if faults else 0


def _switch(a: argparse.Namespace) -> int:
    control = Control(Path(a.data))
    if a.do == "kill":
        control.kill(a.scope, a.key, a.reason)
    else:
        control.lift(a.scope, a.key)
    control.close()
    return 0


def _sites(a: argparse.Namespace) -> int:
    store = TenantStore(Path(a.data), a.tenant)
    schedule = Schedule(store)
    try:
        if a.do == "site-add":
            schedule.add(a.seed, round(a.every_hours * 3600), tuple(a.host), **json.loads(a.config))
        elif a.do == "site-remove":
            schedule.remove(a.site)
        for site in schedule.sites():
            print(json.dumps(site))
    finally:
        store.close()
    return 0


def _run(a: argparse.Namespace) -> int:
    client = ledger_from_env(dict(os.environ))
    if isinstance(client, UnconfiguredLedgerClient):
        print("refused: the schedule needs the evidence ledger", file=sys.stderr)
        return 2
    client_of_seo = SeoClient.from_env(a.send_to, dict(os.environ)) if a.send_to else None
    read = PageReader()
    c = Coordinator(Path(a.data), Outbound, read, lambda store: Evidence(store, Recorder(client)),
                    Renderer() if a.render else None, retention_days=a.retention_days,
                    drop_texts_after=a.drop_texts_after, send_to=client_of_seo)
    for sign in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sign, lambda *_: c.stop.set())
    try:
        c.work(a.workers)
    finally:
        read.close()
        c.close()
    return 0


def _purge(a: argparse.Namespace) -> int:
    client = ledger_from_env(dict(os.environ))
    if isinstance(client, UnconfiguredLedgerClient):
        print("refused: a deletion is recorded on the evidence ledger", file=sys.stderr)
        return 2
    lock, control = open_stores(Path(a.data))
    store = TenantStore(Path(a.data), a.tenant)
    try:
        for told in (*retention.purge(store, Recorder(client), a.retention_days),
                     *retention.drop_unseen_texts(store, Recorder(client), a.drop_texts_after)):
            print(json.dumps(told))
    finally:
        store.close()
        control.close()
        lock.close()
    return 0


def _send(a: argparse.Namespace) -> int:
    """One crawl, as far as it goes now. The same command again goes on from there."""
    client = ledger_from_env(dict(os.environ))
    recorder = None if isinstance(client, UnconfiguredLedgerClient) else Recorder(client)
    try:
        seo = SeoClient.from_env(a.to, dict(os.environ))
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    lock, control = open_stores(Path(a.data))
    store = TenantStore(Path(a.data), a.tenant)
    try:
        sender = Sender(Path(a.data), seo, control, recorder)
        row = sender.row(store, a.crawl)
        if row is None or (a.again and row["state"] == "REFUSED"):
            if (why := why_not(store, a.crawl)) is not None:
                print(json.dumps({"upload_id": None, "status": "refused", "reason": why, "check_id": None}))
                return 3
            sender.pack(store, a.crawl)
        row = sender.send(store, a.crawl)
        print(json.dumps({"upload_id": row["upload"], "status": row["state"].lower(), "reason": row["code"],
                          "check_id": row["check_id"]}))
        return {"RECEIVED": 0, "REFUSED": 3}.get(row["state"], 4)
    finally:
        store.close()
        control.close()
        lock.close()


def _notices(a: argparse.Namespace) -> int:
    r = Reader(a.data, a.tenant)
    for told in r.notices():
        print(json.dumps(told))
    r.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="arachne")
    sub = p.add_subparsers(dest="do", required=True)
    crawl, export, verify = (sub.add_parser(n) for n in ("crawl", "export", "verify"))
    for s in (crawl, export, verify):
        s.add_argument("--data", required=True)
        s.add_argument("--tenant", required=True)
        s.add_argument("--crawl", required=s is not crawl, help="an existing crawl (crawl: go on with it)")
    crawl.add_argument("--seed")
    crawl.add_argument("--host", action="append", default=[], help="another host that belongs to the site")
    crawl.add_argument("--previous", help="the crawl to continue: only what changed is fetched again")
    crawl.add_argument("--loopback-test", action="append", type=_site, metavar="NAME.test=PORT")
    crawl.add_argument("--max-pages", type=int)
    crawl.add_argument("--config", default="{}", help="more settings as JSON, own_site_consent among them")
    crawl.add_argument("--delay", type=float, default=1.0)
    crawl.add_argument("--workers", type=int, default=2)
    for flag in ("--render", "--check-external", "--check-assets"):
        crawl.add_argument(flag, action="store_true")
    export.add_argument("--what", required=True,
                        choices=("pages", "links", "changes", "robots", "summary", "links-feed"))
    for name in ("kill", "lift"):
        s = sub.add_parser(name)
        s.add_argument("--data", required=True)
        s.add_argument("--scope", required=True, choices=SCOPES)
        s.add_argument("--key", default="")
        s.add_argument("--reason", default="")
    for name in ("site-add", "site-remove", "sites"):
        s = sub.add_parser(name)
        s.add_argument("--data", required=True)
        s.add_argument("--tenant", required=True)
        if name == "site-add":
            s.add_argument("--seed", required=True)
            s.add_argument("--every-hours", type=float, required=True)
            s.add_argument("--host", action="append", default=[])
            s.add_argument("--config", default="{}", help="settings of the crawl as JSON (arachne/config.py)")
        if name == "site-remove":
            s.add_argument("--site", required=True)
    run = sub.add_parser("run", help="crawl every tenant's sites on their schedule")
    run.add_argument("--data", required=True)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--render", action="store_true")
    run.add_argument("--send-to", metavar="URL", help="send each finished crawl of a client's own site to seo-py"
                                                      " there (default: nothing is sent)")
    send = sub.add_parser("send", help="send one finished crawl to seo-py")
    for name in ("--data", "--tenant", "--crawl"):
        send.add_argument(name, required=True)
    send.add_argument("--to", required=True, metavar="URL")
    send.add_argument("--again", action="store_true", help="also when it was refused before")
    notices = sub.add_parser("notices", help="what Andre was told about crawls that did not arrive")
    notices.add_argument("--data", required=True)
    notices.add_argument("--tenant", required=True)
    purge = sub.add_parser("purge", help="delete the pages of sites not crawled for that many days")
    purge.add_argument("--data", required=True)
    purge.add_argument("--tenant", required=True)
    for s in (run, purge):
        s.add_argument("--retention-days", type=int, default=retention.DAYS)
        s.add_argument("--drop-texts-after", type=int, metavar="CRAWLS",
                       help="also drop page texts that so many complete crawls of a site have not seen"
                            " (default: never)")
    a = p.parse_args(argv)
    if a.do == "crawl" and (a.seed is None) == (a.crawl is None):
        p.error("crawl needs --seed or --crawl")
    return {"crawl": _crawl, "export": _export, "verify": _verify, "kill": _switch, "lift": _switch, "run": _run,
            "purge": _purge, "site-add": _sites, "site-remove": _sites, "sites": _sites, "send": _send,
            "notices": _notices}[a.do](a)


if __name__ == "__main__":
    sys.exit(main())
