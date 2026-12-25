#!/usr/bin/env python3
"""Andre's acts at the audit desk from a command line, until the admin console has its screens.

  andre.py list                        every open order, those that need you first
  andre.py show ORDER                  one order, and what you can do with it
  andre.py report ORDER [--out FILE]   the report, to read before you release it
  andre.py settled ORDER               a lost order that nobody will enter again
  andre.py release ORDER | reject ORDER | continue ORDER | seen ORDER
  andre.py stop ORDER WHY...           WHY in a few words, without names: it is kept
  andre.py address ORDER               asks for the right mail address
  andre.py new FILE.json               a new order

Before it changes anything it says what, and waits for "yes". ORDER is the number in your mails: AJ-1F2E3D4C5B6A.
It needs three settings: AUDIT_DESK_URL, AUDIT_SERVICE_TOKEN and AUDIT_ANDRE_APPROVAL_TOKEN. The two tokens are read
from the environment or asked for, never taken from the command line and never shown."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PAUSE_S = 3
SURE = {
    "release": "The client gets this report.",
    "reject": "The audit is made again.",
    "stop": "The order stops for good.",
    "continue": "The order goes on.",
    "seen": "It leaves your list.",
    "address": "Every mail goes to the new address.",
    "settled": "The lost order leaves your list. It cannot come back.",
}


class NoAnswer(Exception):
    pass


def web(url: str, service: str, andre: str):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(method: str, path: str, body: dict | None) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {service}", "X-Andre-Approval-Token": andre}
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url.rstrip("/") + "/audit/v1/andre" + path, data, headers, method=method)
        try:
            with opener.open(req, timeout=60) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()
        except (OSError, ValueError):
            raise NoAnswer("The desk does not answer.") from None

    return call


def settings():
    url = os.environ.get("AUDIT_DESK_URL", "")
    missing = [] if url.startswith(("https://", "http://")) else ["AUDIT_DESK_URL (where the desk is)"]
    tokens = []
    for name, what in (("AUDIT_SERVICE_TOKEN", "the desk's token"), ("AUDIT_ANDRE_APPROVAL_TOKEN", "your own token")):
        value = os.environ.get(name) or (getpass.getpass(f"{what}: ") if sys.stdin.isatty() else "")
        missing += [] if value else [f"{name} ({what})"]
        tokens.append(value)
    if missing:
        print("Missing: " + ", ".join(missing))
        return None
    return web(url, *tokens)


def show(o: dict) -> None:
    print(f"\n{o['order']}  {o['client']}: {o['stands']}")
    if "order_id" in o:
        print(f"  Its order id: {o['order_id']}")
    for w in o["waits"]:
        print(f"  {w['what']}\n    {w['happened']}\n    {w['do']}\n    If you do nothing: {w['otherwise']}")
    print("  You can: " + (", ".join(o["acts"]) or "nothing now"))


def ask(call, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """The same request, with the same id, up to five times when no answer comes."""
    for left in range(4, -1, -1):
        try:
            status, raw = call(method, path, body)
            if status != 503 or not left:
                return status, json.loads(raw)
        except NoAnswer as e:
            if not left:
                return 0, {"ok": False, "said": f"{e} Whether it was done is not certain: look with 'list' later."}
        time.sleep(PAUSE_S)
    raise AssertionError


def main(argv: list[str] | None = None, call=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("list", "show", "report", "new", *SURE))
    ap.add_argument("order", nargs="?")
    ap.add_argument("why", nargs="*")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.what != "list" and not a.order:
        ap.error("which order?" if a.what != "new" else "which file?")
    call = call or settings()
    if call is None:
        return 2
    if a.what == "list":
        status, said = ask(call, "GET", "/orders")
        for o in said.get("orders", []):
            show(o)
        if status != 200 or not said["orders"]:
            print(said.get("said", "No open orders."))
        return 0 if status == 200 else 1
    if a.what == "new":
        status, said = ask(call, "POST", "/orders", json.loads(Path(a.order).read_text()))
        print(said["said"])
        return 0 if status == 200 else 1
    path = f"/orders/{a.order.upper()}"
    if a.what == "report":
        status, raw = call("GET", path + "/report", None)
        if status != 200:
            print(json.loads(raw)["said"])
            return 1
        out = Path(a.out or f"{a.order.upper()}.html")
        out.write_bytes(raw)
        print(f"Open this file in your browser: {out}")
        return 0
    status, o = ask(call, "GET", path)
    if status != 200:
        print(o["said"])
        return 1
    show(o)
    if a.what == "show":
        return 0
    if a.what not in o["acts"]:
        print(f"\n'{a.what}' is not possible for this order now.")
        return 1
    body = {**o["acts"][a.what], "request_id": "andre-" + secrets.token_hex(12)}
    if a.what == "address":
        body["email"] = input("The right mail address: ").strip()
    if a.what == "stop" and a.why:
        body["reason"] = re.sub(r"[^A-Z]+", "_", " ".join(a.why).upper()).strip("_")[:40]
    if input(f"\n{SURE[a.what]} Type yes to do it: ").strip().lower() != "yes":
        print("Nothing was done.")
        return 1
    status, said = ask(call, "POST", path + "/acts", body)
    print(said["said"])
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
