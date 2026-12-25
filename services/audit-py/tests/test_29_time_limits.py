"""A time limit is for the whole call, whatever the neighbour does with it (red team, BLK-1)."""

import re
import socket
import threading
import time
from pathlib import Path

import httpx
import net
import pytest
from ledger import LedgerSilent
from net import Net
from net_compliance import HttpCompliance
from net_detection import HttpDetection
from net_finance import HttpFinance
from net_ledger import HttpLedger
from net_legal import HttpLegal
from net_mail import HttpMail
from net_orchestrator import HttpOrchestrator
from net_portal import HttpPortal, Knock
from ports import Silent
from standins import World, order



@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Instead of conftest's: this machine alone."""
    real = socket.socket.connect

    def connect(self, address):
        if address[0] != "127.0.0.1":
            raise RuntimeError("network access attempted in a test (not allowed)")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


HEAD = b"HTTP/1.1 200 OK\r\nContent-Length: 90\r\n"
WAYS = {  # what comes at once, and what then comes byte by byte
    "headers": (b"HTTP/1.1 200 OK\r\nX-Slow: ", b"a"),
    "status line": (b"HTTP/1.1 200 ", b"O"),
    "body": (HEAD + b"\r\n", b"a"),
    "nothing": (b"", b""),
}


class Slow:
    """A neighbour that answers a byte at a time, on a real socket. ``open``: the lines that still stand."""

    def __init__(self, way):
        self.first, self.drop = WAYS[way]
        self.open, self.door = 0, socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.door.getsockname()[1]}"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                threading.Thread(target=self._one, args=(self.door.accept()[0],), daemon=True).start()
            except OSError:
                return

    def _one(self, c):
        self.open += 1
        try:
            c.settimeout(0.05)
            c.recv(65536)
            c.sendall(self.first)
            while True:
                c.sendall(self.drop)
                try:
                    if c.recv(65536) == b"":
                        return
                except TimeoutError:
                    pass
        except OSError:
            pass
        finally:
            c.close()
            self.open -= 1


@pytest.fixture
def slow():
    made = []

    def make(way):
        made.append(Slow(way))
        return made[-1]

    yield make
    for s in made:
        s.door.close()


def took(fn):
    at = time.monotonic()
    with pytest.raises(Silent) as e:
        fn()
    return time.monotonic() - at, e.value.code


@pytest.mark.parametrize("cut", [None, "event"])
@pytest.mark.parametrize("way", WAYS)
def test_a_dripping_answer_ends_at_the_limit_and_leaves_no_line_open(slow, way, cut):
    there = slow(way)
    n = Net(there.url, {}, cut=threading.Event() if cut else None)
    seconds, code = took(lambda: n.ask("GET", "/x", limit=0.5))
    assert 0.4 < seconds < 1.5 and code == "NO_ANSWER"
    until = time.monotonic() + 3
    while (there.open or any(t.name == "question" for t in threading.enumerate())) and time.monotonic() < until:
        time.sleep(0.02)
    assert there.open == 0 and not [t for t in threading.enumerate() if t.name == "question"]


def test_a_request_that_nobody_takes_ends_at_the_limit():
    """A big body, and the other side does not read."""
    with socket.create_server(("127.0.0.1", 0)) as door:
        n = Net(f"http://127.0.0.1:{door.getsockname()[1]}", {})
        seconds, _ = took(lambda: n.ask("POST", "/x", body="x" * 30_000_000, limit=0.5))
    assert seconds < 2.5


def test_another_question_to_the_same_neighbour_is_not_cut_with_it(slow):
    there = slow("headers")
    n, got = Net(there.url, {}), []

    def longer():
        got.append(took(lambda: n.ask("GET", "/x", limit=1.5))[0])

    t = threading.Thread(target=longer)
    t.start()
    took(lambda: n.ask("GET", "/x", limit=0.3))
    t.join(5)
    assert 1.4 < got[0] < 2.5


NEIGHBOURS = {
    "legal": lambda u: HttpLegal(u, "t" * 40, "c" * 40).accepted("shop-1"),
    "compliance": lambda u: HttpCompliance(u, "t" * 40, "c" * 40).read("shop-1"),
    "finance": lambda u: HttpFinance(u, "t" * 40, "c" * 40).status("inv-1"),
    "detection": lambda u: HttpDetection(u, "desk-a", "5a" * 32).status("shop-1"),
    "orchestrator": lambda u: HttpOrchestrator(u, "t" * 40).scan("shop-1"),
    "portal": lambda u: HttpPortal(u, b"k" * 40, Knock()).wrong(),
    "ledger": lambda u: HttpLedger(u, "t" * 40).time(),
    "mail": lambda u: _mail(u),
}


def _mail(url):
    m = HttpMail(url, "k" * 20, "Z <a@example.com>", "https://portal.example.com", "a@example.com")
    return m.send("k", {"from": "a", "reply_to": "b", "subject": "s", "text": "t", "to": "c@example.com"})


@pytest.mark.parametrize("who", NEIGHBOURS)
def test_every_neighbour_has_that_limit(slow, monkeypatch, who):
    there, ask = slow("headers"), Net.ask
    monkeypatch.setattr(Net, "ask", lambda self, *a, **k: ask(self, *a, **{**k, "limit": 0.4}))
    at = time.monotonic()
    with pytest.raises((Silent, LedgerSilent)):
        NEIGHBOURS[who](there.url)
    assert time.monotonic() - at < 2


def test_nobody_goes_out_past_this_one_place():
    src = Path(net.__file__).parent
    found = {
        p.name
        for p in src.glob("*.py")
        if re.search(r"httpx\.(Client|AsyncClient|get|post|put|request|stream)\(|urlopen|HTTPConnection", p.read_text())
    }
    assert found == {"net.py"}


def test_a_dripping_neighbour_of_one_client_does_not_hold_the_paid_order_of_another(slow, tmp_path, monkeypatch):
    """The red team's case: Legal drips, and a paid order stands second in the round."""
    monkeypatch.setattr("net_legal.READ_S", 0.5)
    w = World(tmp_path / "d")
    desk = w.desk()
    paid = desk.take(order("order-0002", client="shop-2"))
    w.walk(desk, paid, to="AUDIT")
    late = desk.take(order("order-0001", client="shop-1"))
    w.walk(desk, late, to="CONTRACT")
    object.__setattr__(desk.near, "legal", HttpLegal(slow("headers").url, "t" * 40, "c" * 40))
    desk.worker.next_look.clear()
    desk.worker._misses[paid] = 1
    at = time.monotonic()
    desk.tick()
    assert time.monotonic() - at < 5 and desk.book.jobs[paid].state != "AUDIT"
    assert desk.book.jobs[late].silent == "legal"


def test_an_answer_in_time_is_an_answer_as_before():
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"a": 1}))
    assert Net("http://x.example", {}, ok).ask("GET", "/", limit=5).object() == {"a": 1}
