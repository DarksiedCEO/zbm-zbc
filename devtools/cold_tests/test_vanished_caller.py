"""Round 4, 9: a caller that vanishes in the middle of a body does not keep the entrance from closing, and nothing of such a request was ever sent on. Real sockets."""
import http.client
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import _runtime_path  # noqa: F401
import cold_front


class Application(BaseHTTPRequestHandler):
    got = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.got.append(self.rfile.read(int(self.headers["Content-Length"])))
        time.sleep(.3)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


class TheGate(unittest.TestCase):
    def setUp(self):
        Application.got = []
        self.app = ThreadingHTTPServer(("127.0.0.1", 0), Application)
        threading.Thread(target=self.app.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.app.shutdown(), self.app.server_close()))
        self.front = cold_front.Front({"ledger": self.app.server_port})
        self.addCleanup(lambda: [(s.shutdown(), s.server_close()) for s in self.front.servers])
        self.front.open()

    def begin(self, sent=b"ab"):
        s = socket.create_connection(("127.0.0.1", self.front.ports["ledger"]), timeout=10)
        self.addCleanup(s.close)
        s.sendall(b"POST /ledger/events HTTP/1.1\r\nHost: a\r\nContent-Length: 10\r\n\r\n" + sent)
        end = time.monotonic() + 5
        while not self.front.active and time.monotonic() < end:
            time.sleep(.01)
        return s

    def test_it_closes_whenever_the_last_byte_came(self):
        with patch.object(cold_front, "CLOSING", 1):
            for late in (None, .2, .8):
                with self.subTest(late):
                    self.front.open()
                    s = self.begin()
                    if late:
                        threading.Timer(late, s.sendall, (b"c",)).start()
                    t = time.monotonic()
                    self.front.close(4)
                    self.assertLess(time.monotonic() - t, 2)
                    self.assertIn(b"503", s.recv(4096))
        self.assertEqual((Application.got, self.front.dispatched), ([], 0))

    def test_a_whole_request_is_waited_for_and_answered(self):
        with patch.object(cold_front, "CLOSING", 1):
            s = self.begin(b"a" * 9)
            threading.Timer(.4, s.sendall, (b"b",)).start()
            self.front.close(4)
            self.assertIn(b"200 OK", s.recv(4096))
        self.assertEqual(Application.got, [b"a" * 9 + b"b"])

    def test_one_limit_for_the_whole_body_however_slowly_it_drips(self):
        with patch.object(cold_front, "BODY", 1):
            s = self.begin(b"")

            def drip():
                try:
                    for _ in range(9):
                        s.sendall(b"x")
                        time.sleep(.3)
                except OSError:
                    pass
            threading.Thread(target=drip, daemon=True).start()
            t = time.monotonic()
            self.assertIn(b"503", s.recv(4096))
            self.assertLess(time.monotonic() - t, 2)
        self.assertEqual(Application.got, [])

    def test_a_large_body_arrives_whole(self):
        c = http.client.HTTPConnection("127.0.0.1", self.front.ports["ledger"], timeout=10)
        c.request("POST", "/x", b"z" * 1048576)
        self.assertEqual((c.getresponse().status, len(Application.got[0])), (200, 1048576))
        c.close()

    def test_the_gate_waits_longer_than_a_body_gets(self):
        self.assertLess(cold_front.CLOSING, 10)  # the ten seconds of a clean stop (left_in_order.leave)
        self.assertLess(cold_front.BODY, 20)


if __name__ == "__main__":
    unittest.main()
