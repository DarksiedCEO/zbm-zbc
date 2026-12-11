"""
A NON-PRODUCTION SMS sender for the live run (AEGIS round 2, V2-L4): it "sends" by appending one JSON line per
message to ``SVC_NONPROD_OUTBOX_FILE``, so ``outbound-tick`` can be exercised end to end (``message_sending`` on the
ledger, the provider call, ``message_sent`` on the ledger) through the production entrypoint. config.py allows it
only with ``SVC_NON_PRODUCTION=1`` and ``SVC_SMS_PROVIDER=nonprod_file``; it never reaches anyone.

``send_once`` is the front desk's adapter method (docs/rr/contracts/frontdesk-send.md, section 7): under an
exclusive lock on the outbox file it looks the idempotency key up among the lines already written (a key already
there delivers nothing and answers "sent"), then reads the fence as its last step and writes nothing ("fenced") when
the fence says False. ``send`` is unchanged (the outbound tick's line, byte for byte).
"""

from __future__ import annotations

import fcntl
import json
import os
from typing import Callable

from ports import Outbound


class NonProdFileSender:
    wired = True

    def __init__(self, path: str):
        self.path = path

    def send(self, msg: Outbound) -> str:
        line = json.dumps({"message_id": msg.message_id, "brand": msg.brand, "channel": msg.channel, "to": msg.to,
                           "sender": msg.sender, "text": msg.text}, sort_keys=True) + "\n"
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return "sent"

    def send_once(self, msg: Outbound, idempotency_key: str, fence: Callable[[], bool]) -> str:
        line = json.dumps({"message_id": msg.message_id, "brand": msg.brand, "channel": msg.channel, "to": msg.to,
                           "sender": msg.sender, "text": msg.text, "idempotency_key": idempotency_key},
                          sort_keys=True) + "\n"
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)                 # the look-up and the write are one step
            held = b""
            while True:
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    break
                held += chunk
            for raw in held.splitlines():
                try:
                    if json.loads(raw).get("idempotency_key") == idempotency_key:
                        return "sent"                      # accepted before (a restart's resend): nothing again
                except (ValueError, AttributeError):
                    continue
            if not fence():
                return "fenced"
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return "sent"
