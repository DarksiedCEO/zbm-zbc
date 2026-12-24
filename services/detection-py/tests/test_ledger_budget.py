"""The ledger client's ``budget`` (integration 8): a caller's remaining seconds cut a call, never lengthen it."""

from __future__ import annotations

import socket
import threading
import time

import pytest

from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded, LedgerUnreadable


@pytest.fixture()
def silent_url():
    """A server that accepts and never answers."""
    srv = socket.create_server(("127.0.0.1", 0))
    held: list[socket.socket] = []

    def accept() -> None:
        while True:
            try:
                held.append(srv.accept()[0])
            except OSError:
                return
    threading.Thread(target=accept, daemon=True).start()
    yield f"http://127.0.0.1:{srv.getsockname()[1]}"
    srv.close()
    for s in held:
        s.close()


@pytest.mark.parametrize("deadline,budget,want", [(30.0, 0.5, 0.5), (0.5, 30.0, 0.5), (0.5, None, 0.5)])
def test_a_call_ends_at_the_sooner_of_its_deadline_and_the_callers_budget(silent_url, deadline, budget, want):
    led = HttpLedger(silent_url, Secret("t"), timeout=20.0, deadline=deadline)
    for call, error in ((lambda: led.read_events(None, 10, budget=budget), LedgerUnreadable),
                        (lambda: led.record("e1", "rr_x", "s1", {}, "x", budget=budget), LedgerNotRecorded)):
        start = time.monotonic()
        with pytest.raises(error):
            call()
        assert want * 0.9 <= time.monotonic() - start < 10.0


@pytest.mark.parametrize("budget", [0.0, -1.0])
def test_no_time_left_sends_nothing(budget):
    led = HttpLedger("http://127.0.0.1:9", Secret("t"), transport=_Refusing())
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10, budget=budget)
    with pytest.raises(LedgerNotRecorded):
        led.record("e1", "rr_x", "s1", {}, "x", budget=budget)


class _Refusing:
    def handle_request(self, request):
        raise AssertionError("a request was sent with no time left")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None

    def close(self):
        return None
