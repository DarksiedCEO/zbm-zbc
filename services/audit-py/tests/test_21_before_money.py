"""What only shows once a client has paid, asked before he gets an invoice: with the real portal and the real private
route of this desk, on no network."""

import asyncio
import importlib
import json
import sys
import threading
from pathlib import Path

import before_money as B
import httpx
import link_tag
import net_portal as N
import pytest
from net_portal import HttpPortal, Knock
from pay_desk import PortalDesk
from ports import NotYet, Silent
from report_desk import ReportDesk

ORIGIN = "https://accept.zbm.example"
KEY, TOKEN = b"test-report-link-key-do-not-use-0123456789", "test-portal-token-do-not-use-0123456789"
PORTAL_PY = Path(__file__).resolve().parents[2] / "client-portal-py"
SHARED = ("config", "link_tag", "report_page")  # names this service has too


class NoLinks:
    """This desk's links: none may be asked about by a test of ours."""

    asked = 0

    def open(self, token, count):
        self.asked += 1


async def _through(app, scope, body):
    sent = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(m):
        sent.append(m)

    await app(scope, receive, send)
    data = b"".join(m.get("body", b"") for m in sent[1:])
    return httpx.Response(sent[0]["status"], headers=sent[0]["headers"], content=data)


def through(app):
    def answer(req: httpx.Request) -> httpx.Response:
        scope = {
            "type": "http", "http_version": "1.1", "method": req.method, "path": req.url.path, "query_string": b"",
            "raw_path": req.url.raw_path, "client": ("127.0.0.1", 1), "scheme": "https",
            "headers": [(k.lower().encode(), v.encode()) for k, v in req.headers.items()],
        }  # fmt: skip
        return asyncio.run(_through(app, scope, req.content))

    return httpx.MockTransport(answer)


@pytest.fixture
def portal_py(monkeypatch):
    """The portal's own modules, beside ours of the same names."""
    before = {k: v for k, v in sys.modules.items()}
    for name in SHARED:
        sys.modules.pop(name, None)
    monkeypatch.syspath_prepend(str(PORTAL_PY / "src"))
    got = {n: importlib.import_module(n) for n in ("config", "app", "pay", "report_client")}
    yield got
    for k in [k for k in sys.modules if k not in before]:
        if str(PORTAL_PY) in str(getattr(sys.modules[k], "__file__", "")):
            del sys.modules[k]
    sys.modules.update({n: before[n] for n in SHARED if n in before})


@pytest.fixture
def world(portal_py):
    """``ask(portal settings, desk's address answers)``: the desk's check through a real portal and a real desk."""

    def build(*, on=True, key=KEY, token=TOKEN, reach=True, between=None, front=None):
        knock, links = Knock(), NoLinks()
        desk = through(PortalDesk(links, None, TOKEN, knock))
        if between:
            real = desk
            desk = httpx.MockTransport(lambda req: between(req, real))
        if not reach:
            desk = httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("no such host")))
        env = {
            "PORTAL_LEGAL_URL": "http://legal.railway.internal:8420", "PORTAL_LEGAL_SERVICE_TOKEN": "s" * 40,
            "PORTAL_LEGAL_CALLER_TOKEN": "c" * 40, "PORTAL_EVIDENCE_KEY": "e" * 40, "PORTAL_PUBLIC_ORIGIN": ORIGIN,
            "PORTAL_LINK_TAG_KEY": "l" * 40,
        }  # fmt: skip
        url, more = "http://audit.railway.internal:8490", {}
        if on:
            env |= {"PORTAL_REPORT_URL": url, "PORTAL_REPORT_TOKEN": token, "PORTAL_REPORT_LINK_KEY": key.decode()}
            more = {
                "reports": portal_py["report_client"].ReportClient(url, token, transport=desk),
                "pay": portal_py["pay"].PayClient(url, token, transport=desk),
            }
        app = portal_py["app"].PortalApp(portal_py["config"].load(env), None, **more)
        there = through(app)
        if front:
            shown = there
            there = httpx.MockTransport(lambda req: front(req, shown))
        return HttpPortal(ORIGIN, KEY, knock, transport=there), links, knock

    return build


def test_a_portal_set_up_right_asks_this_desk_and_no_link_of_anybody_is_touched(world):
    portal, links, knock = world()
    assert portal.wrong() == [] and portal.wrong() == []
    assert links.asked == 0 and knock._out == {}


@pytest.mark.parametrize(
    "how, word",
    [
        ({"on": False}, "PORTAL_PAGES_OFF"),
        ({"key": b"another-key-do-not-use-0123456789-0123456"}, "PORTAL_LINK_KEY_DIFFERS"),
        ({"token": "x" * 40}, "PORTAL_CANNOT_ASK_THE_DESK"),
        ({"reach": False}, "PORTAL_CANNOT_ASK_THE_DESK"),
    ],
)
def test_each_wrong_setting_has_its_word(world, how, word):
    portal, links, knock = world(**how)
    assert portal.wrong() == [word] and word in N.PORTAL_WRONG
    assert links.asked == 0 and knock._out == {}


@pytest.mark.parametrize("status", [200, 302, 429, 500, 502])
def test_anything_else_is_no_answer_and_never_a_yes(status):
    for path in ("/pay/back", "/report/"):
        def answer(req, path=path):
            return httpx.Response(status if req.url.path.startswith(path) else 200)

        if (status, path) == (200, "/pay/back"):
            continue
        with pytest.raises(Silent):
            HttpPortal(ORIGIN, KEY, Knock(), transport=httpx.MockTransport(answer)).wrong()


def test_a_portal_that_is_not_there_is_silent():
    def answer(req):
        raise httpx.ConnectError("no")

    with pytest.raises(Silent):
        HttpPortal(ORIGIN, KEY, Knock(), transport=httpx.MockTransport(answer)).wrong()


def ask_desk(app, token, bearer=TOKEN):
    with httpx.Client(transport=through(app), base_url="http://desk", timeout=5) as c:
        return c.post(
            "/audit/v1/portal/reports/open",
            json={"token": token, "opened": True},
            headers={"Authorization": f"Bearer {bearer}"},
        )


def test_only_the_portal_can_answer_a_knock_and_only_for_the_link_that_was_made():
    knock, links = Knock(), NoLinks()
    app = ReportDesk(links, TOKEN, knock)
    token = knock.made(KEY)
    assert ask_desk(app, token, "x" * 40).status_code == 401
    assert knock.came(token) is False
    token = knock.made(KEY)
    assert ask_desk(app, link_tag.mint(KEY)).json() == {"final": False} and links.asked == 1
    said = ask_desk(app, token)
    assert (said.status_code, said.content) == (404, b'{"final": true}') and links.asked == 1
    assert knock.came(token) is True
    assert knock.came(token) is False  # once
    assert ask_desk(app, token).json() == {"final": False} and links.asked == 2  # over: like any unknown link


def test_a_knock_that_nobody_fetched_does_not_pile_up():
    knock = Knock()
    first = knock.made(KEY)
    for _ in range(Knock.MOST):
        last = knock.made(KEY)
    assert len(knock._out) == Knock.MOST and not knock.is_ours(first) and knock.is_ours(last)


BACK = ORIGIN + "/pay/back"
RIGHT = {"stripe_incoming": True, "livemode": True, "events": "ok", "success_url": BACK, "cancel_url": BACK}


@pytest.mark.parametrize(
    "change, words",
    [
        ({}, []),
        ({"events": "never"}, []),
        ({"events": "refused"}, ["STRIPE_EVENTS_REFUSED"]),
        ({"events": "silent"}, ["STRIPE_EVENTS_SILENT"]),
        ({"success_url": "https://zbm.example/thanks"}, ["STRIPE_RETURN_ADDRESS_WRONG"]),
        ({"cancel_url": BACK + "/"}, ["STRIPE_RETURN_ADDRESS_WRONG"]),
        ({"cancel_url": None, "events": "silent"}, ["STRIPE_RETURN_ADDRESS_WRONG", "STRIPE_EVENTS_SILENT"]),
        ({"livemode": False}, ["STRIPE_TEST_KEYS"]),
        ({"stripe_incoming": False, "events": None, "success_url": None, "cancel_url": None}, ["STRIPE_IS_OFF"]),
    ],
)
def test_finances_answer_is_judged_against_the_portals_address(change, words):
    assert B.money_wrong({**RIGHT, **change}, ORIGIN + "/") == words and set(words) <= B.MONEY_WRONG


@pytest.mark.parametrize("bad", [None, [], {}, {**RIGHT, "events": "fine"}, {**RIGHT, "events": []}, {**RIGHT, "stripe_incoming": "yes"}, {**RIGHT, "livemode": None},
                                 {k: v for k, v in RIGHT.items() if k != "events"}])  # fmt: skip
def test_an_answer_that_is_not_understood_is_never_a_yes(bad):
    with pytest.raises(Silent):
        B.money_wrong(bad, ORIGIN)


class Near:
    """Ready but for what the test says; it writes down how long each may take."""

    stripe_test = False

    def __init__(self, portal, setup=RIGHT, scan=()):
        self.portal, self.finance, self.audits, self.limits = portal, self, {"store_audit": self}, []
        self._setup, self._scan = setup, scan

    def ready(self, limit=None):
        self.limits.append(limit)
        return list(self._scan)

    def setup(self, limit=None):
        self.limits.append(limit)
        if isinstance(self._setup, Exception):
            raise self._setup
        return self._setup


def test_all_faults_are_said_at_once(world):
    portal, _, _ = world(on=False)
    got = B.are_we_ready(Near(portal, {**RIGHT, "events": "silent"}, ["LEDGER_REFUSED"]), "store_audit")
    assert got.faults == ["LEDGER_REFUSED", "STRIPE_EVENTS_SILENT", "PORTAL_PAGES_OFF"] and got.silent is None
    assert set(got.faults) <= B.FAULTS and not any(w in json.dumps(got.faults) for w in ("http", ORIGIN))
    portal, _, _ = world()
    assert B.are_we_ready(Near(portal), "store_audit") == ([], None)


@pytest.mark.parametrize(
    "near, who, code",
    [
        ({"setup": Silent()}, "finance", "NO_ANSWER"),
        ({"setup": NotYet("RULES_NOT_IN_FORCE")}, "finance", "RULES_NOT_IN_FORCE"),
        ({"scan": ["LEDGER_SILENT"]}, "ledger", "LEDGER_SILENT"),
    ],
)
def test_a_silence_has_its_name_and_hides_no_fault(world, near, who, code):
    portal, _, _ = world(on=False)
    faults, silent = B.are_we_ready(Near(portal, **near), "store_audit")
    assert faults == ["PORTAL_PAGES_OFF"] and silent.args == (code, who)


def test_the_time_is_for_all_of_it_and_who_comes_through_the_portal_proves_it(world, monkeypatch):
    now = [5.0]
    monkeypatch.setattr(B.time, "monotonic", lambda: now[0])
    portal, _, _ = world(on=False)
    near = Near(portal)
    setup = near.setup

    def slow(limit=None):
        now[0] += 12
        return setup(limit)

    near.setup = slow
    assert B.are_we_ready(near, "store_audit", limit=20, portal=False) == ([], None) and near.limits == [20, 20]
    assert B.are_we_ready(near, "store_audit", limit=12.5).silent.args == ("NO_ANSWER", "portal")


@pytest.mark.parametrize("status", [404, 503])
def test_the_host_in_front_of_the_portal_says_nothing_about_our_settings(status):
    """While a new version of the portal starts, its host may answer in its place: that must close no payment page."""
    for path in ("/pay/back", "/report/"):
        def answer(req, path=path):
            return httpx.Response(status if req.url.path.startswith(path) else 200, json={"message": "not found"})

        with pytest.raises(Silent):
            HttpPortal(ORIGIN, KEY, Knock(), transport=httpx.MockTransport(answer)).wrong()


def test_the_page_stripe_sends_clients_to_is_the_portals_own(portal_py):
    assert portal_py["pay"].BACK == N.BACK


# ---- the whole round (red team, CF-6)
def lost(req, desk):
    desk.handle_request(req)
    raise httpx.ReadTimeout("the answer did not come")


def only_reports(req, desk):
    return httpx.Response(403) if "/payments/" in req.url.path else desk.handle_request(req)


def only_looks(req, desk):
    return httpx.Response(502) if req.url.path.endswith("/start") else desk.handle_request(req)


@pytest.mark.parametrize("between", [lost, only_reports, only_looks])
def test_the_answer_must_come_back_and_the_payment_routes_must_answer_too(world, between):
    portal, links, knock = world(between=between)
    assert portal.wrong() == ["PORTAL_CANNOT_ASK_THE_DESK"] and links.asked == 0 and knock._out == {}


def test_a_sandbox_says_so_itself(world):
    portal, _, _ = world()
    near = Near(portal, {**RIGHT, "livemode": False})
    assert B.are_we_ready(near, "store_audit").faults == ["STRIPE_TEST_KEYS"]
    near.stripe_test = True
    assert B.are_we_ready(near, "store_audit") == ([], None)


# ---- the page Stripe sends clients back to (red team, MUT-1)
def only_the_way_back(status, times=99):
    left = [times]

    def front(req, portal):
        if req.url.path == N.BACK and left[0]:
            left[0] -= 1
            return httpx.Response(status)
        return portal.handle_request(req)

    return front


@pytest.mark.parametrize("status", [302, 403, 404, 429, 500, 503])
def test_only_the_way_back_is_broken_and_that_is_a_fault(world, status):
    portal, links, knock = world(front=only_the_way_back(status))
    assert portal.wrong() == ["PORTAL_BACK_PAGE_BROKEN"] and "PORTAL_BACK_PAGE_BROKEN" in B.FAULTS
    assert links.asked == 0 and knock._out == {}


def test_a_way_back_without_an_answer_is_a_fault_but_not_while_we_cut_the_question_short(world):
    def hangs(req, portal):
        if req.url.path == N.BACK:
            raise httpx.ReadTimeout("nothing came")
        return portal.handle_request(req)

    portal, *_ = world(front=hangs)
    assert portal.wrong() == ["PORTAL_BACK_PAGE_BROKEN"]
    portal._cut = threading.Event()
    portal._cut.set()
    with pytest.raises(Silent):
        portal.wrong()


def test_one_bad_answer_while_the_portal_starts_is_no_fault(world):
    assert world(front=only_the_way_back(502, times=1))[0].wrong() == []
