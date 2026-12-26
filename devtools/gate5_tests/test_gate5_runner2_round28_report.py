"""Round 28, item 46 (rt-mutagen R27-MUT-1, -2, -9, -10, -11): what sends a report to a client. attempt(), _exchange() and the --worker entry run against a connection that is not there; nothing leaves this Mac.
The answers go through Python's own reader of HTTP. Synthetic data only."""
import base64
import http.client
import io
import itertools
import json
import os
import ssl
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
GATE5 = TESTS.parents[1] / "deploy/gate5"
sys.path[:0] = [str(GATE5), str(TESTS)]
import report_delivery as delivery  # noqa: E402
import report_transport as transport  # noqa: E402
import runner2_support  # noqa: E402,F401 - the leak guard
from test_report_delivery import prepared  # noqa: E402

SENDER, RECIPIENT, CREDENTIAL = "reports@zbestmedia.com", "client@example.com", "re_" + "a" * 32
OK = b'{"id":"msg_1"}'
UNKNOWN = {"outcome": "unknown"}


def answer(status=b"200 OK", body=OK, length=None, kind=b"application/json", more=b""):
    return b"HTTP/1.1 " + status + b"\r\nContent-Type: " + kind + b"\r\n" + (b"" if length is False else b"Content-Length: %d\r\n" % (len(body) if length is None else length)) + more + b"\r\n" + body


class Connection:
    """In the place of http.client.HTTPSConnection: keeps what it was asked, gives the bytes it was made with."""
    raw, seen = b"", None

    def __init__(self, host, port, **how):
        type(self).seen = {"to": (host, port), **how}

    def request(self, method, path, body, headers):
        self.seen.update(method=method, path=path, body=body, headers=headers)

    def getresponse(self):
        r = http.client.HTTPResponse(types.SimpleNamespace(makefile=lambda mode: io.BytesIO(self.raw)), method="POST")
        r.begin()
        return r

    def close(self):
        self.seen["closed"] = True


class Attempt(unittest.TestCase):
    def setUp(self):
        for name in ("_MAXLINE", "_MAXHEADERS"):  # attempt() sets both for its own process
            p = patch.object(http.client, name, getattr(http.client, name))
            p.start()
            self.addCleanup(p.stop)
        binding, report, _ = prepared()
        self.key, self.body = delivery.freeze(binding, report, SENDER, RECIPIENT)

    def go(self, raw, **changed):
        data = {"mode": "tls", "timeout": 5, "key": self.key, "credential": CREDENTIAL, "body": base64.b64encode(b"{}").decode(), **changed}
        with patch.object(http.client, "HTTPSConnection", type("C", (Connection,), {"raw": raw})) as c:
            got = transport.attempt(data)
        return got, c.seen

    def test_where_it_goes_and_over_what(self):
        got, seen = self.go(answer())
        self.assertEqual(got, {"outcome": "accepted", "message_id": "msg_1"})
        self.assertEqual((seen["to"], seen["method"], seen["path"], seen["timeout"], seen["closed"]), (("api.resend.com", 443), "POST", "/emails", 5, True))
        self.assertEqual((seen["context"].verify_mode, seen["context"].check_hostname), (ssl.CERT_REQUIRED, True))
        self.assertEqual((seen["headers"]["Idempotency-Key"], seen["headers"]["Authorization"], seen["headers"]["Accept-Encoding"], seen["body"]), (self.key, "Bearer " + CREDENTIAL, "identity", b"{}"))

    def test_only_the_whole_accepted_answer_counts(self):
        bad = {str(s): answer(status=b"%d X" % s) for s in (201, 202, 204, 301, 302, 400, 401, 409, 422, 429, 500, 503)}
        bad |= {"cut off": answer(length=len(OK) + 9), "more than said": answer(length=len(OK) - 1), "two lengths": answer(more=b"Content-Length: %d\r\n" % len(OK)), "a length that is none": answer(length=False, more=b"Content-Length: x\r\n"),
                "too long, said": answer(body=OK + b" " * transport.MAX_RESPONSE), "too long, not said": answer(body=OK + b" " * transport.MAX_RESPONSE, length=False), "packed": answer(more=b"Content-Encoding: gzip\r\n"),
                "a page": answer(kind=b"text/html"), "no JSON": answer(body=b"{"), "a key twice": answer(body=b'{"id":"a","id":"b"}'), "more keys": answer(body=b'{"id":"a","error":"b"}'), "a number": answer(body=b'{"id":1}'),
                "no id": answer(body=b"{}"), "an id with a blank": answer(body=b'{"id":"a b"}'), "nothing": b""}
        for what, raw in bad.items():
            self.assertEqual(self.go(raw)[0], UNKNOWN, what)
        self.assertEqual(self.go(answer(length=False))[0]["outcome"], "accepted")  # without a length the end of the connection is the end

    def test_what_is_wrong_in_the_order_never_opens_a_connection(self):
        for change in ({"mode": "plain"}, {"timeout": 0}, {"timeout": 31}, {"timeout": True}, {"key": "report/x"}, {"credential": "x"}, {"body": "?"}, {"body": base64.b64encode(b"x" * (transport.MAX_REQUEST + 1)).decode()}):
            self.assertEqual(self.go(answer(), **change), (UNKNOWN, None), change if len(str(change)) < 99 else "too large")


class Exchange(unittest.TestCase):
    """The owned child: a small program in the place of the worker."""

    def run_it(self, program, seconds=20, payload=b"x"):
        with patch.object(transport, "_worker_command", lambda: [sys.executable, "-I", "-B", "-c", program]):
            return transport._exchange(payload, time.monotonic() + seconds)

    def test_the_whole_payload_goes_in_and_the_answer_comes_out(self):
        big = b"y" * 300000
        self.assertEqual(self.run_it("import sys,hashlib; sys.stdout.write(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())", payload=big), delivery.sha(big).encode())
        self.assertEqual(self.run_it("import os,sys; sys.stdin.read(); print(sorted(set(os.environ)-{'LC_CTYPE'}))"), b"['PATH']\n")  # nothing of the shell goes along

    def test_a_child_that_fails_says_too_much_or_is_late(self):
        for program in ("import sys; sys.stdin.read(); print('{}'); sys.exit(3)", "import sys; sys.stdin.read(); print('z'*%d)" % (transport.MAX_OUTPUT + 1)):
            with self.assertRaises(ValueError):
                self.run_it(program)
        with tempfile.TemporaryDirectory() as d:
            pid, started = Path(d) / "pid", time.monotonic()
            with self.assertRaises(TimeoutError):
                self.run_it("import os,time; open(%r,'w').write(str(os.getpid())); time.sleep(60)" % str(pid), seconds=4)
            self.assertLess(time.monotonic() - started, 40)
            with self.assertRaises(ProcessLookupError):  # and it does not go on
                os.kill(int(pid.read_text()), 0)

    def test_the_real_worker_through_the_real_transport(self):
        """report_transport.py --worker as a process of its own; only its connection is replaced."""
        binding, report, _ = prepared()
        key, body = delivery.freeze(binding, report, SENDER, RECIPIENT)
        start = ("import sys,runpy,types,io,http.client\nclass C:\n def __init__(s,*a,**k):pass\n def request(s,*a,**k):pass\n def close(s):pass\n def getresponse(s):\n"
                 "  r=http.client.HTTPResponse(types.SimpleNamespace(makefile=lambda m:io.BytesIO(%r)),method='POST');r.begin();return r\n"
                 "http.client.HTTPSConnection=C\nsys.argv=[%r]+%r\nrunpy.run_path(%r,run_name='__main__')")
        path = str(GATE5 / "report_transport.py")
        for raw, argv, want in ((answer(), ["--worker"], {"outcome": "accepted", "message_id": "msg_1"}), (answer(status=b"500 X"), ["--worker"], UNKNOWN), (answer(), [], UNKNOWN)):
            with patch.object(transport, "_worker_command", lambda raw=raw, argv=argv: [sys.executable, "-I", "-B", "-c", start % (raw, path, argv, path)]):
                self.assertEqual(transport.Transport(CREDENTIAL, SENDER, deadline_seconds=30)(key, body), want)
        for said in ({"outcome": "rejected", "message_id": "m"}, {"outcome": "accepted"}, {"outcome": "accepted", "message_id": "m", "more": 1}, {"outcome": "accepted", "message_id": "a b"}, []):  # what a child says is not believed as it is
            with patch.object(transport, "_worker_command", lambda said=said: [sys.executable, "-I", "-B", "-c", "import sys; sys.stdin.read(); print(%r)" % json.dumps(said)]):
                self.assertEqual(transport.Transport(CREDENTIAL, SENDER, deadline_seconds=30)(key, body), UNKNOWN, said)
        self.assertEqual(transport._worker_command(), [sys.executable, "-I", "-B", path, "--worker"])
        self.assertEqual(json.loads(transport._exchange(b"{}", time.monotonic() + 30)), UNKNOWN)  # the entry as it is, with an order that is none


class Outbox(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.path = Path(held.name) / "o.sqlite3"

    def twice(self, result):
        """(status of the first send, the second try, how often it was sent)."""
        self.path.unlink(missing_ok=True)
        box, sent = delivery.Outbox.create(self.path), []
        try:
            binding, report, _ = prepared()
            key = box.enqueue(binding, report, sender=SENDER, recipient=RECIPIENT)

            def send(key, body):
                sent.append(key)
                return result
            first = box.dispatch(key, send)["status"]
            try:
                second = box.dispatch(key, send)["status"]
            except delivery.Refused as e:
                second = str(e)
            return first, second, len(sent)
        finally:
            box.close()

    def test_one_attempt_whatever_came_of_it(self):
        again = "RECONCILIATION_REQUIRED"
        self.assertEqual(self.twice({"outcome": "accepted", "message_id": "m"}), ("ACCEPTED", "ACCEPTED", 1))
        self.assertEqual(self.twice({"outcome": "rejected_before_acceptance"}), ("REJECTED", again, 1))
        for result in ({"outcome": "unknown"}, None, "accepted", {}, {"message_id": "m"}, *({"outcome": o, "message_id": "m"} for o in ("rejected", "unknown", "ACCEPTED", None, True)),
                       *({"outcome": "accepted", "message_id": m} for m in (None, 1, "", "a b", "x" * 129))):
            self.assertEqual(self.twice(result), ("UNKNOWN", again, 1), result)

    def test_an_outbox_that_others_can_read_or_write_is_not_opened(self):
        delivery.Outbox.create(self.path).close()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        for mode in (0o600 | a | b for a, b in itertools.product((0, 0o040, 0o020, 0o010), (0, 0o004, 0o002, 0o001))):
            self.path.chmod(mode)
            if mode == 0o600:
                delivery.Outbox(self.path).close()
                continue
            with self.assertRaisesRegex(delivery.Refused, "PRIVATE_OUTBOX_REQUIRED", msg=oct(mode)):
                delivery.Outbox(self.path)
        self.path.chmod(0o600)
        link = self.path.with_name("link")
        link.symlink_to(self.path)
        with self.assertRaisesRegex(delivery.Refused, "PRIVATE_OUTBOX_REQUIRED"):
            delivery.Outbox(link)


if __name__ == "__main__":
    unittest.main()
