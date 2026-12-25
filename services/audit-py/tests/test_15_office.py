"""The real clients of legal-py and compliance-py against their answers (tests/office_programs.py)."""

import httpx
import pytest
from net_compliance import HttpCompliance
from net_legal import HttpLegal
from office_programs import CALLER, SERVICE, Office
from ports import No, Silent
from standins import ComplianceS, LegalS, World, order
from test_03_walks import STRAIGHT, mails

ACCEPTED, READ = "/legal/v1/clients/shop-1/accepted-documents", "/compliance/v1/audit-desk/clients/shop-1/activation"


def legal(transport, caller=CALLER):
    return HttpLegal("http://legal.example", SERVICE, caller, transport)


def compliance(transport, caller=CALLER):
    return HttpCompliance("http://compliance.example", SERVICE, caller, transport)


def answers(status, **kw):
    return httpx.MockTransport(lambda req: httpx.Response(status, **kw))


@pytest.mark.parametrize("status", [401, 403, 404, 405, 409, 422, 429])
def test_no_status_of_a_read_is_ever_a_no(status):
    said = answers(status, json={"detail": "words"})
    for ask, who in ((legal(said).accepted, "LEGAL"), (compliance(said).read, "COMPLIANCE")):
        with pytest.raises(Silent) as e:
            ask("shop-1")
        assert e.value.code == f"{who}_ANSWERS_{status}"


@pytest.mark.parametrize("kw", [{"status": 500}, {"status": 503}, {"status": 307}])
def test_a_server_in_trouble_is_no_answer(kw):
    said = answers(kw["status"], json={"detail": "words", "issued": False})
    for ask in (legal(said).accepted, compliance(said).read, lambda c: compliance(said).request("r", c, {})):
        with pytest.raises(Silent, match="NO_ANSWER"):
            ask("shop-1")


@pytest.mark.parametrize("body", [b"", b"[]", b"null", b"{", b"\xff"])
def test_a_200_that_cannot_be_read_is_no_answer(body):
    said = answers(200, content=body)
    for ask in (legal(said).accepted, compliance(said).read, lambda c: compliance(said).request("r", c, {})):
        with pytest.raises(Silent, match="UNREADABLE"):
            ask("shop-1")


@pytest.mark.parametrize(
    "status, kind, why",
    [
        (409, No, "REQUEST_ID_USED"),
        (422, No, "FACTS_REFUSED"),
        (413, No, "FACTS_REFUSED"),
        (401, Silent, "COMPLIANCE_ANSWERS_401"),
        (403, Silent, "COMPLIANCE_ANSWERS_403"),
    ],
)
def test_what_compliance_can_say_to_a_request(status, kind, why):
    with pytest.raises(kind) as e:
        compliance(answers(status, json={"detail": "words"})).request("r", "shop-1", {})
    assert e.value.code == why


class OfficeWorld(World):
    def desk(self):
        out = super().desk()
        self.office = Office(LegalS(self), ComplianceS(self))
        object.__setattr__(out.near, "legal", legal(self.office.transport()))
        object.__setattr__(out.near, "compliance", compliance(self.office.transport()))
        return out


@pytest.mark.parametrize("fault", ["", "lost", "silent"])
def test_the_whole_job_over_the_real_clients(tmp_path, fault):
    w = OfficeWorld(tmp_path / "d")
    desk = w.desk()
    if fault:
        for name in ("legal.accepted", "compliance.request", "compliance.read"):
            w.faults[name] = [fault]
    job = desk.take(order())
    w.walk(desk, job)
    assert w.states_of(desk, job) == STRAIGHT and len(mails(w, "report_is_ready")) == 1 and w.wrong == []
    assert {p for _, p in w.office.seen} == {ACCEPTED, READ, "/compliance/v1/audit-desk/activations"}


def test_a_refused_client_does_not_get_in_and_a_later_yes_opens(tmp_path):
    w = OfficeWorld(tmp_path / "d")
    desk = w.desk()
    job = desk.take(order())
    w.walk(desk, job, to="CLEARANCE")
    w.allow["shop-1"] = False
    desk.tick()
    j = desk.book.jobs[job]
    assert (j.state, j.hold) == ("CLEARANCE", "NOT_ALLOWED")
    w.allow["shop-1"] = True
    w.clock.advance(hours=2)
    desk.tick()
    assert desk.book.jobs[job].state != "CLEARANCE"


def test_a_wrong_caller_token_stops_the_job_and_names_the_service(tmp_path):
    w = OfficeWorld(tmp_path / "d")
    desk = w.desk()
    object.__setattr__(desk.near, "legal", legal(w.office.transport(), caller="x" * 40))
    job = desk.take(order())
    for _ in range(26):
        w.clock.advance(hours=1)
        desk.tick()
    j = desk.book.jobs[job]
    assert (j.state, j.hold, j.hold_detail) == ("CONTRACT", "PROVIDER_SILENT", "legal")
