#!/usr/bin/env python3
"""Andre's acts at the audit desk from a command line, until the admin console has its screens.

  andre.py list                        every open order, those that need you first
  andre.py show ORDER                  one order, and what you can do with it
  andre.py report ORDER [--out FILE]   the report, to read before you release it
  andre.py settled ORDER               a lost order that nobody will enter again
  andre.py release ORDER | reject ORDER | continue ORDER | seen ORDER
  andre.py release_empty ORDER         sends a report that could judge nothing, all the same
  andre.py link ORDER                  a new link to a report whose link has ended
  andre.py stop ORDER WHY...           WHY in a few words, without names: it is kept
  andre.py close ORDER WHY...          ends a stopped order whatever its payment does; gives nothing back
  andre.py address ORDER               asks for the right mail address
  andre.py new FILE.json               a new order

You release the report that you saved with "report" and no other. An act that got no answer is kept: the same command
sends the very same request again, so it is never done twice. Both are remembered in ~/.audit-desk.json (or where
AUDIT_DESK_MEMORY says): order numbers, acts and digests; no address and no token.

Before it changes anything it says what, and waits for "yes". ORDER is the number in your mails: AJ-1F2E3D4C5B6A.
It needs three settings: AUDIT_DESK_URL, AUDIT_SERVICE_TOKEN and AUDIT_ANDRE_APPROVAL_TOKEN. The two tokens are read
from the environment or asked for, never taken from the command line and never shown."""

from __future__ import annotations

import argparse
import getpass
import hashlib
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
    "release_empty": "The client gets this report, although it could judge nothing.",
    "link": "The client gets a new link to his report.",
    "stop": "The order stops for good.",
    "close": "The order ends here, whatever its payment does. Nothing is given back by that.",
    "continue": "The order goes on.",
    "seen": "It leaves your list.",
    "address": "Every mail goes to the new address.",
    "settled": "The lost order leaves your list. It cannot come back.",
}


class NoAnswer(Exception):
    pass


class Memory:
    """What this tool has to know the next time: which report was saved, and which act got no answer."""

    def __init__(self) -> None:
        self.path = Path(os.environ.get("AUDIT_DESK_MEMORY") or Path.home() / ".audit-desk.json")
        try:
            got = json.loads(self.path.read_text())
        except (OSError, ValueError):
            got = {}
        got = got if isinstance(got, dict) else {}
        self.read, self.open = ({**v} if isinstance(v := got.get(k), dict) else {} for k in ("read", "open"))

    def keep(self) -> None:
        new = self.path.with_name(self.path.name + ".new")
        try:
            fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"read": self.read, "open": self.open}, f)
            os.replace(new, self.path)
        except OSError:
            print(f"(This cannot be remembered: {self.path} cannot be written.)")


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
    if o.get("money"):
        print(f"  The money: {o['money']}")
    said = {"yes": "everything", "partly": "only a part", "no": "nothing"}.get(o.get("report_complete"))
    if said:
        print(f"  The report says of itself that it could judge {said}.")
    print("  You can: " + (", ".join(o["acts"]) or "nothing now"))


def _once(pairs: list) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("a name is there twice")
    return dict(pairs)


def _read(status: int, raw: bytes) -> dict:
    """What came back may be from something in between, and not from the desk."""
    try:
        got = json.loads(raw)
    except (ValueError, RecursionError):
        got = None
    if isinstance(got, dict) and isinstance(got.get("said", ""), str):
        return got
    said = (
        f"What came back is not from the desk (status {status}). Whether something was done is not certain: try again."
    )
    return {"ok": False, "said": said, "code": "NOT_THE_DESK"}


def _is_answer(status: int, said: dict) -> bool:
    """The desk itself said yes or no to this act. Anything else leaves it open."""
    return said.get("code") != "NOT_THE_DESK" and (status == 200 or status in (404, 409, 422))


def ask(call, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """The same request, with the same id, up to five times when no answer comes."""
    for left in range(4, -1, -1):
        try:
            status, raw = call(method, path, body)
            if status != 503 or not left:
                return status, _read(status, raw)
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
        if status != 200 or not said.get("orders"):
            print(said.get("said", "No open orders."))
        return 0 if status == 200 else 1
    if a.what == "new":
        try:
            order = json.loads(Path(a.order).read_text(), object_pairs_hook=_once)
        except OSError:
            print(f"This file cannot be read: {a.order}")
            return 1
        except ValueError:
            print(f"This file holds no order that can be read, or a name is in it twice: {a.order}")
            return 1
        status, said = ask(call, "POST", "/orders", order)
        print(said.get("said", ""))
        return 0 if status == 200 and said.get("ok") else 1
    number, memory = a.order.strip().upper(), Memory()
    path = f"/orders/{number}"
    if a.what == "report":
        try:
            status, raw = call("GET", path + "/report", None)
        except NoAnswer as e:
            print(e)
            return 1
        if status != 200:
            print(_read(status, raw).get("said", ""))
            return 1
        out = Path(a.out or f"{number}.html")
        try:
            out.write_bytes(raw)
        except OSError:
            print(f"The report cannot be written there: {out}")
            return 1
        memory.read[number] = hashlib.sha256(raw).hexdigest()
        memory.keep()
        print(f"Open this file in your browser: {out}")
        return 0
    status, o = ask(call, "GET", path)
    if status != 200 or "acts" not in o:
        print(o.get("said", ""))
        return 1
    show(o)
    if a.what == "show":
        return 0
    why = re.sub(r"[^A-Z]+", "_", " ".join(a.why).upper()).strip("_")[:40].strip("_")
    if a.what in ("stop", "close") and (a.why or a.what == "close") and len(why) < 3:
        print("\nSay why, in at least three letters, for example: client asked. Nothing was done.")
        return 1
    email = input("The right mail address: ").strip() if a.what == "address" else None
    same = hashlib.sha256(json.dumps([number, a.what, why, email]).encode()).hexdigest()[:16]
    body = memory.open.get(same)
    if body:
        print("\nThis got no answer before. The very same request goes out again: it is not done twice.")
    elif a.what not in o["acts"]:
        print(f"\n'{a.what}' is not possible for this order now.")
        if "release_empty" in o["acts"] and a.what == "release":
            print("Its report could judge nothing. To send it all the same: andre.py release_empty " + number)
        return 1
    else:
        body = {**o["acts"][a.what], "request_id": "andre-" + secrets.token_hex(12)}
        if a.what in ("release", "release_empty") and memory.read.get(number) != body["sha256"]:
            other = (
                "It is another one than the report you saved."
                if number in memory.read
                else "You have not saved it yet."
            )
            print(f"\nRead the report first: andre.py report {number}. {other} Nothing was done.")
            return 1
        if why and a.what in ("stop", "close"):
            body["reason"] = why
        if "sum" in body:
            body["sum"] = input("Its price, as it stands in the invoice (for example 100.00): ").strip()
    if input(f"\n{SURE[a.what]} Type yes to do it: ").strip().lower() != "yes":
        print("Nothing was done.")
        return 1
    memory.open[same] = body  # before it goes out: this process may end while it waits
    memory.keep()
    status, said = ask(call, "POST", path + "/acts", body if email is None else {**body, "email": email})
    if _is_answer(status, said):
        del memory.open[same]
        memory.keep()
    print(said.get("said", ""))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
