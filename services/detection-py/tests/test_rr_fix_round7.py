"""Lane B fix round 7 (Dec 11 2026, AEGIS red team on 0e560ec): the rules, written before the fixes (falcon doctrine).

- R7a (C3, rt-blackout bx1): the ledger call's overall deadline holds over https too. httpcore's start_tls wraps the
  plain socket (ssl wrap_socket detaches it), so the watchdog must still reach the connection after the wrap: a TLS
  ledger that drips its handshake, its headers or its body, or hangs, is cut at the deadline.
- R7b (C5/C3): a cut that cannot be made is never silent: the watchdog records it (``cut_failed``) and falls back to
  closing what it holds.
- R7c (C3, rt-splitsecond sx1): a freshly started fixer asked twice at once for the same existing plan never answers
  PLAN_NOT_FOUND for it, whatever order the two catch-ups finish in (20 trials), and the slow ledger read is not under
  a lock.

Fakes only: a throwaway self-signed certificate for 127.0.0.1 made in the test (trusted in THIS process only through
certifi.where), local 127.0.0.1 servers, the ledger-rust-contract fake. No network.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import socket
import ssl
import threading
import time

import certifi
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from test_rr_fix_revenant import DEAD, World
from test_rr_fix_revenant import A as OPT_A

from rr_fix.errors import FixError
from store_connector import ledger as L
from store_connector.config import Secret
from store_connector.ledger import HttpLedger, LedgerNotRecorded, LedgerUnreadable


@pytest.fixture(scope="module")
def cert(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("tls")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
         .not_valid_after(now + dt.timedelta(days=1))
         .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
         .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    crt, kp = tmp / "c.pem", tmp / "k.pem"
    crt.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    return str(crt), str(kp)


class _TlsServer:
    """A 127.0.0.1 TLS ledger stand-in. ``mode``: ok, drip_headers, drip_body, hang (after the request), or
    drip_handshake (the server's handshake bytes, one byte per ``gap``, through a MemoryBIO). Every wait ends at
    ``close`` and handler threads are joined, so nothing outlives the test."""

    def __init__(self, cert: tuple[str, str], mode: str, gap: float = 0.3) -> None:
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(*cert)
        self.mode, self.gap = mode, gap
        self.stop = threading.Event()
        self.ls = socket.socket()
        self.ls.bind(("127.0.0.1", 0))
        self.ls.listen(16)
        self.ls.settimeout(0.1)        # closing a listener does not wake accept(): the loop polls ``stop`` instead
        self.url = f"https://127.0.0.1:{self.ls.getsockname()[1]}"
        self.threads: list[threading.Thread] = []
        self.loop = threading.Thread(target=self._accept)
        self.loop.start()

    def _accept(self) -> None:
        while not self.stop.is_set():
            try:
                c, _ = self.ls.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            c.settimeout(None)
            t = threading.Thread(target=self._handle, args=(c,))
            self.threads.append(t)
            t.start()

    def _drip(self, send, data: bytes) -> None:
        for b in data:
            if self.stop.is_set():
                return
            send(bytes([b]))
            self.stop.wait(self.gap)

    def _handshake_drip(self, c: socket.socket) -> None:
        inc, out = ssl.MemoryBIO(), ssl.MemoryBIO()
        obj = self.ctx.wrap_bio(inc, out, server_side=True)
        c.settimeout(0.2)
        while not self.stop.is_set():
            try:
                obj.do_handshake()
                return
            except ssl.SSLWantReadError:
                pass
            pending = out.read()
            if pending:
                self._drip(c.sendall, pending)
                continue
            try:
                d = c.recv(65536)
            except socket.timeout:
                continue
            if not d:
                return
            inc.write(d)

    def _handle(self, c: socket.socket) -> None:
        try:
            if self.mode == "drip_handshake":
                return self._handshake_drip(c)
            c.settimeout(5)
            s = self.ctx.wrap_socket(c, server_side=True)
            buf = b""
            while b"\r\n\r\n" not in buf:
                d = s.recv(65536)
                if not d:
                    return
                buf += d
            head, _, rest = buf.partition(b"\r\n\r\n")
            n = next((int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length")),
                     0)
            while len(rest) < n:
                rest += s.recv(65536)
            code = b"201 Created" if head.startswith(b"POST") else b"200 OK"
            body = b"{" + b" " * 40 + b"}" if head.startswith(b"POST") else b"[" + b" " * 40 + b"]"
            msg = (b"HTTP/1.1 " + code + b"\r\nContent-Type: application/json\r\nContent-Length: "
                   + str(len(body)).encode() + b"\r\n\r\n")
            if self.mode == "hang":
                self.stop.wait(10)
            elif self.mode == "drip_headers":
                self._drip(s.sendall, msg + body)
            elif self.mode == "drip_body":
                s.sendall(msg)
                self._drip(s.sendall, body)
            else:
                s.sendall(msg + body)
        except (OSError, ValueError):
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass

    def close(self) -> None:
        self.stop.set()
        self.loop.join(5)
        self.ls.close()
        for t in self.threads:
            t.join(5)
        assert not self.loop.is_alive() and not any(t.is_alive() for t in self.threads)


@pytest.fixture
def tls(cert, monkeypatch):
    monkeypatch.setattr(certifi, "where", lambda: cert[0])          # test trust for the throwaway cert only
    servers: list[_TlsServer] = []

    def make(mode: str) -> _TlsServer:
        servers.append(_TlsServer(cert, mode))
        return servers[-1]
    yield make
    for s in servers:
        s.close()


# ---- R7a (C3): the overall deadline holds over https ------------------------------------------------------------

def test_r7a_a_healthy_tls_ledger_answers_reads_and_writes(tls):
    srv = tls("ok")
    led = HttpLedger(srv.url, Secret("t"), timeout=0.8, deadline=2.0, department="rr_fix")
    assert led.read_events(None, 10) == []
    led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx7 summary")


@pytest.mark.parametrize("mode", ["drip_headers", "drip_body", "hang", "drip_handshake"])
def test_r7a_a_tls_ledger_read_is_cut_at_its_overall_deadline(tls, mode):
    srv = tls(mode)
    led = HttpLedger(srv.url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    t = time.monotonic()
    with pytest.raises(LedgerUnreadable):
        led.read_events(None, 10)
    assert time.monotonic() - t < 2.0                          # the drip alone takes far longer (>= 12 s)


@pytest.mark.parametrize("mode", ["drip_headers", "drip_handshake"])
def test_r7a_a_tls_ledger_write_is_cut_at_its_overall_deadline(tls, mode):
    srv = tls(mode)
    led = HttpLedger(srv.url, Secret("t"), timeout=0.8, deadline=1.0, department="rr_fix")
    t = time.monotonic()
    with pytest.raises(LedgerNotRecorded):
        led.record("rrx.e1", "rr_fix_plan_created", "acme", {"a": 1}, "rrx7 summary")
    assert time.monotonic() - t < 2.0


def test_r7a_the_watchdog_tracks_the_tls_stream_after_start_tls(tls):
    """The trace sees both phases: the plain socket at connect_tcp, then the TLS socket at start_tls."""
    srv = tls("ok")
    seen: list[str] = []
    orig = L._Watchdog.track

    def track(self, sock):
        seen.append(type(sock).__name__)
        return orig(self, sock)
    led = HttpLedger(srv.url, Secret("t"), timeout=0.8, deadline=2.0, department="rr_fix")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(L._Watchdog, "track", track)
        assert led.read_events(None, 10) == []
    assert seen == ["socket", "socket", "SSLSocket"]                # the dup, the plain socket, then the TLS socket


# ---- R7b (C5): a cut that fails is recorded, never silent --------------------------------------------------------

class _Sock:
    def __init__(self, shutdown_fails: bool) -> None:
        self.fails, self.shut, self.closed = shutdown_fails, 0, 0

    def shutdown(self, how) -> None:
        self.shut += 1
        if self.fails:
            raise OSError(9, "Bad file descriptor")

    def close(self) -> None:
        self.closed += 1


def test_r7b_a_failed_cut_falls_back_to_close_and_is_recorded():
    w = L._Watchdog(60)
    s = _Sock(shutdown_fails=True)
    w.track(s)
    w.expire()
    assert (s.shut, s.closed) == (1, 1)
    assert w.cut_failed is True


def test_r7b_a_successful_cut_is_not_recorded_as_failed_and_closes_nothing():
    w = L._Watchdog(60)
    s = _Sock(shutdown_fails=False)
    w.track(s)
    w.expire()
    assert (s.shut, s.closed, w.cut_failed) == (1, 0, False)


def test_r7b_one_live_handle_is_enough_a_detached_one_beside_it_is_not_a_failed_cut():
    w = L._Watchdog(60)
    dead, live = _Sock(shutdown_fails=True), _Sock(shutdown_fails=False)
    w.track(dead)
    w.track(live)
    w.expire()
    assert (dead.shut, live.shut, w.cut_failed) == (1, 1, False)


def test_r7b_a_socket_tracked_after_expiry_is_cut_at_once():
    w = L._Watchdog(60)
    w.expire()
    s = _Sock(shutdown_fails=False)
    w.track(s)
    assert s.shut == 1


def test_r7b_the_watchdog_closes_its_own_duplicates_when_the_try_ends(tls):
    srv = tls("ok")
    made: list[L._Watchdog] = []
    orig = L._Watchdog.__init__

    def init(self, seconds):
        orig(self, seconds)
        made.append(self)
    led = HttpLedger(srv.url, Secret("t"), timeout=0.8, deadline=2.0, department="rr_fix")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(L._Watchdog, "__init__", init)
        led.read_events(None, 10)
    assert made and all(d.fileno() == -1 for w in made for d in w._dups) and made[0]._dups


# ---- R7c (C3): a cold-start fixer never 404s an existing plan under concurrent first requests ---------------------

class _SlowFirst:
    """Delegates to the ledger; the FIRST read made on thread ``slow`` waits until ``release`` (at most 3 s)."""

    def __init__(self, inner) -> None:
        self.inner, self.release, self.inside = inner, threading.Event(), threading.Event()
        self._done = False

    def record(self, *a) -> None:
        self.inner.record(*a)

    def read_events(self, after_seq, limit: int) -> list:
        if threading.current_thread().name == "slow" and not self._done:
            self._done = True
            self.inside.set()
            self.release.wait(3)
        return self.inner.read_events(after_seq, limit)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.set_catalog(w.pre)
    return w


def test_r7c_two_cold_requests_for_one_existing_plan_both_find_it_20_trials(world):
    fid = world.finding(DEAD)
    plan = world.plan(fid, OPT_A).json()["plan"]
    assert world.approve(plan).status_code == 201
    base = world.ledger
    codes: list = []
    for _ in range(20):
        slow_led = _SlowFirst(base)
        world.ledger = slow_led
        world.restart()                                        # a fresh process: no client state
        fx = world.fixer
        res: dict = {}

        def run(name):
            try:
                res[name] = fx.get("acme", plan["plan_id"])["state"]
            except FixError as e:
                res[name] = e.code
            if name == "fast":
                slow_led.release.set()
        t1 = threading.Thread(name="slow", target=run, args=("slow",))
        t1.start()
        assert slow_led.inside.wait(5)
        t2 = threading.Thread(name="fast", target=run, args=("fast",))
        t2.start()
        t2.join(10)
        t1.join(10)
        codes.append((res.get("slow"), res.get("fast")))
    world.ledger = base
    assert codes == [("approved", "approved")] * 20, codes


def test_r7c_an_unknown_client_is_still_plan_not_found_after_catch_up(world):
    fid = world.finding(DEAD)
    plan = world.plan(fid, OPT_A).json()["plan"]
    world.restart()
    with pytest.raises(FixError) as e:
        world.fixer.get("beta", plan["plan_id"])
    assert e.value.code == "PLAN_NOT_FOUND"
    assert "beta" not in world.fixer._clients                  # a client id with no events leaves no state behind


class _NoFdSock(_Sock):
    def dup(self):
        raise OSError(24, "Too many open files")


class _DupSock(_Sock):
    def __init__(self) -> None:
        super().__init__(shutdown_fails=False)
        self.copy = _Sock(shutdown_fails=False)

    def dup(self):
        return self.copy


class _Stream:
    def __init__(self, sock) -> None:
        self.sock = sock

    def get_extra_info(self, name):
        return self.sock if name == "socket" else None


def test_r7b_no_descriptor_for_a_duplicate_still_tracks_and_cuts_the_plain_socket():
    w = L._Watchdog(60)
    s = _NoFdSock(shutdown_fails=False)
    w.trace("connection.connect_tcp.complete", {"return_value": _Stream(s)})
    assert w._dups == []
    w.expire()
    assert (s.shut, w.cut_failed) == (1, False)


def test_r7b_the_duplicate_is_cut_and_closed_and_only_connect_tcp_makes_one():
    w = L._Watchdog(60)
    s, tls_sock = _DupSock(), _DupSock()
    w.trace("connection.connect_tcp.complete", {"return_value": _Stream(s)})
    w.trace("connection.start_tls.complete", {"return_value": _Stream(tls_sock)})
    w.trace("connection.start_tls.started", {"return_value": _Stream(_DupSock())})   # not a stream: ignored
    assert w._dups == [s.copy] and w._socks == [s.copy, s, tls_sock]
    w.expire()
    assert (s.copy.shut, s.shut, tls_sock.shut, tls_sock.copy.shut) == (1, 1, 1, 0)
    w.cancel()
    assert s.copy.closed == 1 and s.closed == 0
