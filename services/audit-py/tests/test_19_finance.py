"""The real Finance client: every answer it can get, and the job over it against finance-py's REAL app in a process of its
own (finance_program.py), with a line between them that can break in the middle of a call."""

import json
import re
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from importlib.util import find_spec
from pathlib import Path

import httpx
import net_finance as F
import pytest
from errors import Refused
from net_finance import HttpFinance
from ports import No, NotYet, Silent
from standins import ANDRE, START, World, correct, order, pay_tokens, tap
from test_03_walks import STRAIGHT, mails

HERE = Path(__file__).resolve().parent
FINANCE_SRC = HERE.parents[1] / "finance-py" / "src"
BODY = {"client_id": "shop-1", "lines": []}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """In place of conftest's: these programs speak over 127.0.0.1. Any other address is refused."""
    real = socket.socket.connect

    def only_here(sock, address):
        if not isinstance(address, tuple) or address[0] != "127.0.0.1":
            raise RuntimeError("network access attempted in a test (not allowed)")
        return real(sock, address)

    monkeypatch.setattr(socket.socket, "connect", only_here)


# ---- every answer
def client(status, body=None, raw=None):
    content = raw if raw is not None else json.dumps(body).encode()
    return HttpFinance("http://finance.example", "t" * 40, "c" * 40, httpx.MockTransport(
        lambda req: httpx.Response(status, content=content)))


CALLS = {
    "draft": lambda f: f.draft("r-1", BODY),
    "page": lambda f: f.page("r-1", "inv-1"),
    "replace": lambda f: f.replace("r-1", "inv-1"),
    "status": lambda f: f.status("inv-1"),
    "find": lambda f: f.find("r-1"),
    "close": lambda f: f.close_pages("r-1", "inv-1"),
}


def reasons(*said):
    return {"detail": "words", "reasons": [{"code": c, "message": "words"} for c in said]}


def says(call, *answer, **kw):
    with pytest.raises((No, NotYet, Silent)) as e:
        CALLS[call](client(*answer, **kw))
    return type(e.value), e.value.code


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("status", [500, 502, 503, 301, 307])
def test_a_finance_in_trouble_is_no_answer(call, status):
    assert says(call, status, {"detail": "words", "took_effect": False}) == (Silent, "NO_ANSWER")


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("raw", [b"", b"[]", b"null", b"{", b"\xff", b'{"invoice": {"invoice_id": "inv', b"{}", b" " * 300_000])
def test_a_200_that_cannot_be_read_is_never_a_yes(call, raw):
    if raw == b"{}" and call in ("status", "find"):
        assert CALLS[call](client(200, raw=raw)) == {}  # the worker takes it whole or not at all
    else:
        assert says(call, 200, raw=raw)[0] is Silent


@pytest.mark.parametrize("call", CALLS)
def test_an_answer_without_end_is_cut_off(call):
    assert says(call, 200, {"more": "x" * F.ANSWER_MAX}) == (Silent, "TOO_LONG")


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("status", [400, 401, 403, 404, 405, 408, 413, 415, 429, 431])
def test_a_wrong_setting_says_nothing_about_money(call, status):
    assert says(call, status, {"detail": "words"}) == (Silent, f"FINANCE_ANSWERS_{status}")


@pytest.mark.parametrize("call", ["status", "find"])
@pytest.mark.parametrize("status", [409, 422])
def test_a_refused_read_is_never_a_no(call, status):
    assert says(call, status, reasons("LEGAL_NOT_CURRENT")) == (Silent, f"FINANCE_ANSWERS_{status}")


@pytest.mark.parametrize("call", ["draft", "page", "replace"])
@pytest.mark.parametrize("status", [409, 422])
def test_the_three_groups_of_reasons(call, status):
    for word in F.FINAL:
        assert says(call, status, reasons(word)) == (No, word)
    for word in F.ANDRE:
        assert says(call, status, reasons(word)) == (NotYet, word)
    for word in F.BY_ITSELF:
        assert says(call, status, reasons(word)) == (Silent, word)
    assert says(call, status, reasons("DEPENDENCY_UNAVAILABLE:stripe")) == (Silent, "DEPENDENCY_UNAVAILABLE")
    assert says(call, status, reasons("A_WORD_OF_TOMORROW")) == (Silent, "A_WORD_OF_TOMORROW")
    # several: the one that needs the most
    assert says(call, status, reasons("DISPUTE_OPEN", "CARD_DISABLED", "LEGAL_NOT_CURRENT")) == (No, "LEGAL_NOT_CURRENT")
    assert says(call, status, reasons("DISPUTE_OPEN", "CARD_DISABLED")) == (NotYet, "CARD_DISABLED")
    assert says(call, status, reasons("CARD_DISABLED", "NEW")) == (Silent, "NEW")


@pytest.mark.parametrize("body", [{"detail": "money was already seen"}, [{"msg": "words"}], {"reasons": "x"}, {"reasons": [1]}])
def test_a_refusal_in_words_only_is_not_read(body):
    assert says("draft", 409, body) == (No, "DRAFT_REFUSED_BY_FINANCE")
    assert says("page", 409, body) == says("replace", 409, body) == (Silent, "PAGE_REFUSED_FOR_NOW")
    assert says("close", 409, body) == (No, "REFUSED_BY_FINANCE")


def test_the_groups_share_no_word_and_are_words_of_finance():
    assert not (F.FINAL & F.ANDRE or F.FINAL & F.BY_ITSELF or F.ANDRE & F.BY_ITSELF)
    catalog = (FINANCE_SRC / "reasons.py").read_text()
    assert [w for w in F.FINAL | F.ANDRE | F.BY_ITSELF if f'"{w}":' not in catalog] == []


@pytest.mark.parametrize(
    "call,body",
    [
        ("draft", {"request_id": "r-1", "invoice": {"client_id": "another", "invoice_id": "i", "content_sha256": "s"}}),
        ("draft", {"request_id": "r-2", "invoice": {"client_id": "shop-1", "invoice_id": "i", "content_sha256": "s"}}),
        ("page", {"request_id": "r-1", "checkout": {"invoice_id": "inv-2", "status": "open", "url": "u"}}),
        ("page", {"request_id": "r-2", "checkout": {"invoice_id": "inv-1", "status": "open", "url": "u"}}),
        ("replace", {"request_id": "r-1", "checkout": {"invoice_id": "inv-1", "status": "expired", "url": "u"}}),
        ("close", {"request_id": "r-1", "invoice_id": "inv-2", "pages": "closed"}),
    ],
)
def test_an_answer_to_another_question_is_no_answer(call, body):
    assert says(call, 200, body) == (Silent, "UNREADABLE")


def test_what_is_sent_and_what_is_passed_on():
    seen = []

    def finance(req):
        seen.append((req.method, req.url.raw_path.decode(), json.loads(req.content or b"null"), dict(req.headers)))
        path = req.url.path
        page = {"invoice_id": "inv-1", "status": "open", "url": "https://checkout.stripe.com/x", "total": "750.00"}
        out = {"request_id": "r:1", "invoice_id": "inv-1", "pages": "closed"}
        out |= {"checkout": page, "found": False}
        if path == "/fin/v1/invoices":
            out["invoice"] = {"client_id": "shop-1", "invoice_id": "inv-1", "content_sha256": "s", "total": "1.00"}
        return httpx.Response(201 if path == "/fin/v1/invoices" else 200, json=out)

    f = HttpFinance("http://finance.example/", "t" * 40, "c" * 40, httpx.MockTransport(finance))
    assert f.draft("r:1", BODY) == {"invoice_id": "inv-1", "content_sha256": "s"}  # no figure: those are the status's
    assert f.page("r:1", "inv-1") == f.replace("r:1", "inv-1") == {"url": "https://checkout.stripe.com/x"}
    f.status("inv-1"), f.find("r:1")
    assert f.close_pages("r:1", "inv-1") == {"pages": "closed"}
    f.close()
    assert [s[:3] for s in seen] == [
        ("POST", "/fin/v1/invoices", {"request_id": "r:1", **BODY}),
        ("POST", "/fin/v1/invoices/inv-1/stripe-checkout", {"request_id": "r:1"}),
        ("POST", "/fin/v1/invoices/inv-1/stripe-checkout/replace", {"request_id": "r:1", "reason": "WRONG_ADDRESS"}),
        ("POST", "/fin/v1/invoices/inv-1/audit-status", {}),
        ("GET", "/fin/v1/audit-desk/drafts/r:1", None),
        ("POST", "/fin/v1/invoices/inv-1/stripe-checkout/close", {"request_id": "r:1"}),
    ]
    for *_, headers in seen:
        assert headers["authorization"] == "Bearer " + "t" * 40 and headers["x-fin-caller-token"] == "c" * 40
        assert not [k for k in headers if "andre" in k or "second" in k]


# ---- the real app
PACKAGES = ("fastapi", "starlette", "pydantic", "uvicorn", "httpx")  # what finance-py's app and its test set-up import


class Program:
    def __init__(self, folder: Path, now: str):
        missing = [p for p in PACKAGES if find_spec(p) is None]
        if missing:  # a failure, never a skip: nothing else runs the job against the real Finance
            pytest.fail(f"no {', '.join(missing)}: install services/finance-py/requirements.txt for this file", pytrace=False)
        self._errors = (folder / "finance.err").open("w+")
        self._run = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "finance_program.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._errors, text=True, cwd=folder,
        )
        self.facts = self._say({"folder": str(folder), "now": now})

    def _say(self, what):
        self._run.stdin.write(json.dumps(what) + "\n")
        self._run.stdin.flush()
        line = self._run.stdout.readline()
        if not line:
            self._errors.seek(0)
            raise RuntimeError("finance stopped:\n" + self._errors.read()[-3000:])
        return json.loads(line)

    def __getattr__(self, act):
        def ask(**kw):
            answer = self._say([act, kw])
            assert "error" not in answer, (act, answer)
            return answer["said"]

        return ask

    def stop(self):
        self._run.kill()
        self._run.wait()
        for pipe in (self._run.stdin, self._run.stdout, self._errors):
            pipe.close()


class Line(threading.Thread):
    """The wire between the job and Finance, a real socket. ``breaks``: a path's end -> how its next answers are lost:
    ``before`` (the request never arrives), ``after`` (Finance has done it, nothing comes back), ``half``."""

    def __init__(self, url: str):
        super().__init__(daemon=True)
        self.to = ("127.0.0.1", int(url.rsplit(":", 1)[1]))
        self.door = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.door.getsockname()[1]}"
        self.breaks: dict[str, list[str]] = {}
        self.moments: dict[str, Callable] = {}  # a path's end -> what happens once, while such a request is on the wire
        self.seen: list[tuple[str, str]] = []
        self.start()

    def run(self):
        while True:
            try:
                threading.Thread(target=self._one, args=(self.door.accept()[0],), daemon=True).start()
            except OSError:
                return

    def _one(self, near):
        with near:
            data = b""
            while b"\r\n\r\n" not in data:
                data += near.recv(65536) or b"\r\n\r\n"
            head, _, body = data.partition(b"\r\n\r\n")
            if not head:
                return
            size = re.search(rb"(?i)content-length: (\d+)", head)
            while size and len(body) < int(size[1]):
                body += near.recv(65536)
            path = head.split(b" ")[1].decode()
            how = next((h.pop(0) for end, h in self.breaks.items() if path.endswith(end) and h), "")
            self.seen.append((path, how))
            for end in [e for e in self.moments if path.endswith(e)]:
                self.moments.pop(end)()
            if how == "before":
                return
            head = re.sub(rb"(?i)\r\nconnection: [^\r]*", b"", head) + b"\r\nConnection: close"
            with socket.create_connection(self.to, timeout=60) as far:
                far.sendall(head + b"\r\n\r\n" + body)
                answer = b""
                while part := far.recv(65536):
                    answer += part
            if how != "after":
                top, _, rest = answer.partition(b"\r\n\r\n")
                near.sendall(answer if not how else top + b"\r\n\r\n" + rest[: len(rest) // 2])


class FinanceWorld(World):
    """Everybody but Finance is a stand-in."""

    def __init__(self, folder: Path, program: Program, card: str = "1"):
        super().__init__(folder / "data")
        self.real = program
        self.real.new(now=self.clock.at.isoformat(), card=card)
        self.line = Line(self.real.facts["url"])
        self.client = HttpFinance(self.line.url, self.real.facts["token"], self.real.facts["caller"])

    def desk(self):
        out = super().desk()
        object.__setattr__(out.near, "finance", self.client)
        object.__setattr__(out.near, "stripe_test", True)  # its Finance has Stripe's test keys
        return out

    def stop(self):
        self.line.door.close()
        self.client.close()

    def passes(self, desk, turns=1, minutes=61):
        for _ in range(turns):
            desk.tick()
            assert desk.worker.errors == {}, desk.worker.errors
            self.clock.advance(minutes=minutes)
            self.real.time(now=self.clock.at.isoformat())

    # ---- steps
    def drafted(self):
        """The order is taken, signed, allowed and connected."""
        desk = self.desk()
        job = desk.take(order())
        self.accept(desk, job)
        self.real.accepted(acceptance=f"acc-{job[-6:]}", price="750.00")
        self.allow["shop-1"] = self.connected["shop-1"] = True
        self.passes(desk)
        return desk, job

    def billed(self):
        desk, job = self.drafted()
        assert self.real.andre(invoice=desk.book.jobs[job].invoice, what="approve") == 200
        self.passes(desk, 2)
        assert desk.book.jobs[job].state == "PAYMENT" and len(pay_tokens(self)) == 1
        return desk, job

    def paid(self, **how):
        desk, job = self.billed()
        word, url = self.press(desk, job)
        assert word == "page" and url.startswith("https://checkout.stripe.com/")
        return desk, job, self.real.pay(url=url, **how)


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    made = Program(tmp_path_factory.mktemp("finance"), START.isoformat())
    yield made
    made.stop()


@pytest.fixture
def w(tmp_path, program):
    made = FinanceWorld(tmp_path, program)
    yield made
    made.stop()


def released(w, desk, job):
    for _ in range(6):
        w.passes(desk)
        j = desk.book.jobs[job]
        if j.state == "RELEASE" and not j.act:
            tap(desk, "release", job, j.n, sha256=j.report_sha)
    return desk.book.jobs[job]


def test_the_straight_way(w):
    desk, job = w.drafted()
    j, (inv,) = desk.book.jobs[job], w.real.invoices()
    assert (j.state, inv["status"], inv["total"], inv["invoice_id"]) == ("INVOICE", "draft", "750.00", j.invoice)
    assert "INVOICE_NEEDS_ANDRE" in desk.view(job)["waits_for"] and w.press(desk, job) == (None, None)
    w.real.andre(invoice=j.invoice, what="approve")
    w.passes(desk, 2)
    word, url = w.press(desk, job)
    assert word == "page" and w.press(desk, job) == (word, url) and w.real.pages() == ["open"]
    w.real.pay(url=url)
    assert w.press(desk, job) == ("received", None)
    assert released(w, desk, job).state == "DELIVERED" and w.states_of(desk, job) == STRAIGHT[:-1]
    assert len(w.real.invoices()) == 1 and len(mails(w, "report_is_ready")) == 1


def test_a_bank_payment_on_its_way(w):
    desk, job, payment = w.paid(method="us_bank_account", settle=False)
    assert w.press(desk, job) == ("on_its_way", None)
    w.passes(desk, 3)
    assert desk.book.jobs[job].state == "PAYMENT"
    w.real.settles(payment=payment)
    w.passes(desk)
    assert desk.book.jobs[job].state != "PAYMENT" and desk.book.jobs[job].money_seen


def test_part_of_it_went_back(w):
    desk, job, payment = w.paid()
    w.real.refund(payment=payment, cents=10000)
    assert w.press(desk, job) == ("part", None)
    w.passes(desk, 2)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, w.live) == ("PAYMENT", "PARTLY_TAKEN_BACK", [])


@pytest.mark.parametrize("won", [True, False])
def test_disputed_then_decided(w, won):
    desk, job, payment = w.paid()
    w.passes(desk)
    case = w.real.dispute(payment=payment)
    assert w.press(desk, job) == ("disputed", None)
    released(w, desk, job)
    j = desk.book.jobs[job]
    assert j.hold == "DISPUTE_OPEN" and w.live == []
    w.real.decided(case=case, won=won)
    assert released(w, desk, job).state == ("DELIVERED" if won else "CHARGED_BACK") and bool(w.live) == won


def test_refunded_is_never_delivered(w):
    desk, job, payment = w.paid()
    w.passes(desk)
    w.real.refund(payment=payment)
    assert released(w, desk, job).state == "REFUNDED" and w.live == []
    assert w.press(desk, job) == ("ended", None)


EFFECTS = {"draft": "/invoices", "page": "/stripe-checkout", "replace": "/replace", "status": "/audit-status"}


@pytest.mark.parametrize("how", ["before", "after", "half"])
@pytest.mark.parametrize("call", EFFECTS)
def test_the_line_breaks_in_the_middle_of_each_call_with_an_effect(w, call, how):
    """Whatever became of the first try: one invoice, one page open, one mail to each address, and it goes on by itself."""
    w.line.breaks[EFFECTS[call]] = [how]
    if call == "draft":
        desk, job = w.drafted()
        assert desk.book.jobs[job].invoice is None and len(w.real.invoices()) == (how != "before")
        w.passes(desk)
    else:
        w.line.breaks = {}
        desk, job = w.drafted()
    w.real.andre(invoice=desk.book.jobs[job].invoice, what="approve")
    w.passes(desk, 2)
    w.line.breaks = {EFFECTS[call]: [how]}
    first = w.press(desk, job)
    if call in ("page", "status"):
        assert first == ("not_now", None)
        assert w.real.pages() == (["open"] if (call, how) in (("page", "after"), ("page", "half")) else [])
        first = w.press(desk, job)
    assert first[0] == "page" and w.real.pages() == ["open"]
    correct(desk, job, desk.book.jobs[job].n, "right@example.com", "TYPING_ERROR")
    w.passes(desk, 3)
    assert w.real.pages() == ["expired", "open"] and len(pay_tokens(w)) == 2
    word, url = w.press(desk, job)
    w.real.pay(url=url)
    assert released(w, desk, job).state == "DELIVERED" and len(w.real.invoices()) == 1
    if call != "draft":  # its fault was used up before
        assert how in [h for _, h in w.line.seen]


def test_a_lost_draft_and_a_stop(w):
    w.line.breaks["/invoices"] = ["after"]
    desk, job = w.drafted()
    tap(desk, "stop", job, desk.book.jobs[job].n)
    w.passes(desk, 2)
    assert desk.book.jobs[job].invoice == w.real.invoices()[0]["invoice_id"]  # found by its request id, not drafted again
    assert len(w.real.invoices()) == 1


# ---- refusals of the real app
def test_a_sow_with_another_price_stands_until_andre_continues(w):
    desk = w.desk()
    job = desk.take(order())
    w.accept(desk, job)
    w.real.accepted(acceptance=f"acc-{job[-6:]}", price="749.00")
    w.allow["shop-1"] = w.connected["shop-1"] = True
    w.passes(desk, 3)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("INVOICE", "INVOICE_REFUSED", "AMOUNT_OUT_OF_RANGE")
    assert [p for p, _ in w.line.seen].count("/fin/v1/invoices") == 1 and w.real.invoices() == []


def test_without_cards_andre_hears_the_setting_and_it_goes_on_by_itself(tmp_path, program):
    w = FinanceWorld(tmp_path, program, card="0")
    try:
        desk, job = w.drafted()
        j = desk.book.jobs[job]
        assert (j.state, j.hold) == ("INVOICE", None) and "CARD_DISABLED" in j.alerts and w.real.invoices() == []
        assert "FIN_CARD_PREPAYMENTS" in desk.view(job)["ways_out"]["CARD_DISABLED"]["needs"]
    finally:
        w.stop()


def test_legal_silent_at_finance_goes_on_by_itself(w):
    w.real.legal_answers(yes=False)
    desk, job = w.drafted()
    assert desk.book.jobs[job].hold is None and w.real.invoices() == []
    w.real.legal_answers(yes=True)
    w.passes(desk)
    assert len(w.real.invoices()) == 1


def test_stripe_down_at_the_press_is_not_now_and_andre_hears_when_it_lasts(w):
    desk, job = w.billed()
    w.real.stripe_down(times=50)
    assert w.press(desk, job) == ("not_now", None)
    w.passes(desk, 3)
    j = desk.book.jobs[job]
    assert j.hold is None and "PAYMENT_PAGE_NOT_GIVEN" in j.alerts
    w.real.stripe_down(times=0)
    assert w.press(desk, job)[0] == "page"
    w.passes(desk)
    assert "PAYMENT_PAGE_NOT_GIVEN" not in desk.view(job)["waits_for"] and w.real.pages() == ["open"]


def test_a_sow_that_is_no_longer_in_force_gives_no_page(w):
    desk, job = w.billed()
    w.real.accepted(acceptance=f"acc-{job[-6:]}", price="750.00", in_force=False)
    assert w.press(desk, job) == ("not_now", None)
    w.passes(desk)
    j = desk.book.jobs[job]
    assert (j.hold, j.hold_detail) == ("PAGE_REFUSED", "LEGAL_NOT_CURRENT") and w.real.pages() == []


def test_a_wrong_caller_token_stops_the_job_and_names_finance(w):
    desk, job = w.billed()
    wrong = HttpFinance(w.line.url, w.real.facts["token"], w.real.facts["other"])
    object.__setattr__(desk.near, "finance", wrong)
    assert w.press(desk, job) == ("not_now", None)
    w.passes(desk, 26)
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("PAYMENT", "PROVIDER_SILENT", "finance")
    wrong.close()


# ---- an order that is over: Finance really closes its page
OVER = {
    "stop": lambda w, desk, job: tap(desk, "stop", job, desk.book.jobs[job].n),
    "cancel": lambda w, desk, job: desk.cancel(job),
    "kill": lambda w, desk, job: w.killed_jobs.add(job),
    "no ALLOW": lambda w, desk, job: (w.allow.update({"shop-1": False}), desk.nudge(job)),
}
ENDS = ("stop", "cancel")


def closing(desk):
    """What the job wrote down of its calls to close: the intents, and the answers."""
    mine = [r["data"] for r in desk.log.records if ":close" in r["data"].get("key", "")]
    return [d["key"] for d in mine if "answer" not in d], [d["facts"].get("pages") for d in mine if "answer" in d]


def opened(w):
    desk, job = w.billed()
    word, url = w.press(desk, job)
    assert word == "page" and w.real.pages() == ["open"]
    return desk, job, url


@pytest.mark.parametrize("why", OVER)
def test_the_page_of_an_order_that_is_over_is_closed_at_stripe_in_the_same_round(w, why):
    desk, job, _ = opened(w)
    OVER[why](w, desk, job)
    desk.tick()
    assert w.real.pages() == ["expired"] and closing(desk)[1] == ["closed"]
    w.passes(desk, 2)
    assert w.press(desk, job)[1] is None and len(closing(desk)[0]) == 1
    assert desk.book.jobs[job].state == ("CLOSING" if why in ENDS else "PAYMENT")


def test_a_page_asked_for_on_the_last_day_is_closed_at_the_deadline(w):
    desk, job = w.billed()
    since = desk.book.jobs[job].since
    w.clock.advance(minutes=60 * 24 * 14 - 30 - (w.clock.now() - since).total_seconds() / 60)
    w.passes(desk, minutes=5)
    assert w.press(desk, job)[0] == "page"
    w.passes(desk, 4, minutes=5)
    assert w.real.pages() == ["open"] and desk.book.jobs[job].state == "PAYMENT"
    w.passes(desk, 2, minutes=5)
    assert w.real.pages() == ["expired"] and desk.book.jobs[job].state == "CLOSING"


@pytest.mark.parametrize("why", OVER)
@pytest.mark.parametrize("bank", [False, True])
def test_a_payment_in_the_moment_before_the_close(w, why, bank):
    """He pays while the request to close is on the wire. The money is never lost and never brings an audit."""
    desk, job, url = opened(w)
    how = {"method": "us_bank_account", "settle": False} if bank else {}
    paid = []
    w.line.moments["/close"] = lambda: paid.append(w.real.pay(url=url, **how))
    OVER[why](w, desk, job)
    w.passes(desk, 2)
    j = desk.book.jobs[job]
    assert len(paid) == 1 and closing(desk)[1] == ["being_paid" if bank else "paid"] and w.live == []
    if bank:
        assert (j.state, j.money_seen) == ("CLOSING" if why in ENDS else "PAYMENT", False)
        w.real.settles(payment=paid[0])
        w.passes(desk, 2)
    assert j.money_seen and "detection.sync" not in w.count
    if why in ENDS:
        assert j.state == "REFUND_DUE" and "REFUND_IS_DUE" in j.alerts
        w.real.refund(payment=paid[0])
        w.passes(desk, 2)
        assert j.state == "REFUNDED"
    else:
        assert (j.state, j.hold) == ("PAYMENT", "KILL_SWITCH" if why == "kill" else "NOT_ALLOWED")


@pytest.mark.parametrize("how", ["before", "after", "half"])
def test_the_line_breaks_in_the_middle_of_the_close(w, how):
    desk, job, _ = opened(w)
    w.line.breaks["/close"] = [how]
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    assert w.real.pages() == (["open"] if how == "before" else ["expired"]) and closing(desk)[1] == []
    w.passes(desk, 2)
    assert w.real.pages() == ["expired"] and len(closing(desk)[0]) == 1
    assert closing(desk)[1] == (["closed"] if how == "before" else [])  # else the status had said already that it is over


def test_stripe_silent_at_the_close_is_not_sure_and_asked_again_under_the_same_id(w):
    desk, job, _ = opened(w)
    w.real.stripe_down(times=50)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    w.passes(desk, 3)
    assert w.real.pages() == ["open"] and closing(desk) == ([closing(desk)[0][0]], [])
    assert "PROVIDER_SILENT" in desk.book.jobs[job].alerts
    w.real.stripe_down(times=0)
    w.passes(desk, 2)
    assert w.real.pages() == ["expired"] and closing(desk)[1] == ["closed"] and len(closing(desk)[0]) == 1


def test_the_kill_switch_set_back_gives_a_new_page_under_the_same_link(w):
    desk, job, _ = opened(w)
    for n in (1, 2):
        w.killed_jobs.add(job)
        desk.tick()
        assert w.real.pages() == ["expired"] * n and w.press(desk, job) == ("not_now", None)
        w.killed_jobs.clear()
        w.passes(desk)
        word, url = w.press(desk, job)
        assert word == "page" and w.real.pages() == ["expired"] * n + ["open"]
    w.real.pay(url=url)
    assert released(w, desk, job).state == "DELIVERED" and len(pay_tokens(w)) == 1


def test_a_client_who_is_turned_away_is_told_to_andre_whatever_page_he_had_before(w):
    """Red team, BLK-3: he had a page and closed it; then Finance cannot get Legal's word."""
    desk, job, _ = opened(w)
    w.real.legal_answers(yes=False)
    j = desk.book.jobs[job]
    assert w.press(desk, job) == ("not_now", None)
    desk.tick()
    assert "PAYMENT_PAGE_NOT_GIVEN" not in j.alerts
    for _ in range(4):
        w.passes(desk)
        w.press(desk, job)
    assert "PAYMENT_PAGE_NOT_GIVEN" in j.alerts and "PAYMENT_PAGE_NOT_GIVEN" in desk.view(job)["waits_for"]
    assert len([r for r in desk.log.records if r["kind"] == "turned_away"]) == 1  # one record for all of them
    w.real.legal_answers(yes=True)
    assert w.press(desk, job)[0] == "page"
    desk.tick()
    assert j.turned_away is None and "PAYMENT_PAGE_NOT_GIVEN" not in desk.view(job)["waits_for"]


def test_when_stripe_reports_nothing_no_page_is_given_until_a_report_comes(w):
    """Seen by the real Finance: a page ended more than an hour ago, and Stripe's word about it never came."""
    desk, job, _ = opened(w)
    w.real.stripe_reports(yes=False)
    w.killed_jobs.add(job)
    desk.tick()
    w.killed_jobs.clear()
    w.passes(desk, 2)
    assert w.press(desk, job) == ("our_side", None) and w.real.pages() == ["expired"]
    w.passes(desk, 3)
    j = desk.book.jobs[job]
    assert j.hold_detail == "STRIPE_EVENTS_SILENT" and j.state == "PAYMENT"
    w.real.stripe_reports(yes=True)  # Andre mends the endpoint and has the last report sent again
    w.passes(desk, 3)
    assert j.hold is None and w.press(desk, job)[0] == "page" and w.real.pages() == ["expired", "open"]


@pytest.mark.parametrize("before_the_end", [True, False])
def test_andre_voids_the_invoice_whose_page_was_closed_and_the_job_sees_it(w, before_the_end):
    """With ``close_pages`` (ADR 0061, a draft that waits for his approval by name). The job ends with or without it."""
    desk, job, _ = opened(w)
    tap(desk, "stop", job, desk.book.jobs[job].n)
    desk.tick()
    j = desk.book.jobs[job]
    if not before_the_end:
        w.connected["shop-1"] = False
        w.passes(desk, 2)
        assert j.state == "CLOSED_UNPAID"
    assert list(desk.view(job)["left"]) == ["INVOICE_STAYS_ISSUED"]
    assert w.real.andre(invoice=j.invoice, what="void") == 409  # without the flag, as ever
    assert w.real.andre(invoice=j.invoice, what="void with pages") == 200
    w.connected["shop-1"] = False
    w.passes(desk, 2, minutes=60 * 25)
    assert j.state == "CLOSED_UNPAID" and desk.view(job)["left"] == {} and w.real.invoices()[0]["status"] == "void"


# ---- a second payment
@pytest.mark.parametrize("arrives", [True, False])
def test_the_audit_does_not_start_while_a_second_payment_is_on_its_way(w, arrives):
    """The price came by wire while his bank debit on our page is still running. Finance says yes; the job waits."""
    desk, job, url = opened(w)
    debit = w.real.pay(url=url, method="us_bank_account", settle=False)
    j = desk.book.jobs[job]
    w.real.wire(invoice=j.invoice)
    assert w.press(desk, job) == ("received", None)
    w.passes(desk, 3)
    said = w.client.status(j.invoice)
    assert (said["deliver_ok"], said["second_payment_on_its_way"], said["settled"]) == (True, True, False)
    assert j.state == "PAYMENT" and "SECOND_PAYMENT_ON_ITS_WAY" in j.alerts and "detection.sync" not in w.count
    assert "SECOND_PAYMENT_ON_ITS_WAY" in desk.view(job)["waits_for"]
    if arrives:
        w.real.settles(payment=debit)
        w.passes(desk, 2)
        assert (j.state, j.hold, j.hold_detail) == ("PAYMENT", "PARTLY_TAKEN_BACK", "EXTRA_MONEY_IS_WITH_US")
        w.real.refund(payment=debit)
    else:
        w.real.fails(payment=debit)
    assert released(w, desk, job).state == "DELIVERED"


@pytest.mark.parametrize("word", sorted(F.ANDRE))
def test_a_close_that_waits_for_a_setting_is_a_no_like_the_others(word):
    assert says("close", 409, reasons(word)) == (No, word)
    assert says("close", 409, reasons("DEPENDENCY_UNAVAILABLE:stripe")) == (Silent, "DEPENDENCY_UNAVAILABLE")


# ---- after the desk's disk came back from a backup
def test_the_real_finance_gives_the_same_page_after_a_restore(w):
    from test_26_restored import lose_the_disk, night

    desk, job = w.billed()
    saved = night(w)
    word, url = w.press(desk, job)
    assert word == "page"
    desk = lose_the_disk(w, desk, saved)
    w.passes(desk, 2)
    assert w.press(desk, job) == ("page", url)
    desk.cancel(job)
    w.passes(desk, 2)
    saved = night(w)
    w.passes(desk, 1)
    desk = lose_the_disk(w, desk, saved, said="cold-" + "b" * 32)
    w.passes(desk, 2)
    assert w.press(desk, job)[0] == "ended"


def test_an_order_lost_with_the_disk_finds_its_invoice_at_the_real_finance(w):
    from test_26_restored import lose_the_disk, night

    desk = w.desk()
    desk.tick()
    saved = night(w)
    desk.close()
    desk, job = w.billed()
    invoice = desk.book.jobs[job].invoice
    desk = lose_the_disk(w, desk, saved)
    assert list(desk.book.lost.orders) == [job]
    with pytest.raises(Refused, match="LOST_ORDER_HAS_AN_INVOICE"):
        desk.settle_lost(ANDRE, job)
    assert desk.take(order()) == job
    w.passes(desk, 4)
    j = desk.book.jobs[job]
    assert (j.state, j.invoice) == ("PAYMENT", invoice) and len(w.real.invoices()) == 1
    assert j.hold_detail == "MAIL_BEFORE_THE_RESTORE"
    tap(desk, "continue", job, j.n)
    w.passes(desk, 2)
    assert w.press(desk, job)[0] == "page"
