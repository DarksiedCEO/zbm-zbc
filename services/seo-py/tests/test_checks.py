"""The checks door (svc_checks.py) end to end through the real app, with the directory-listings check as its load."""

from __future__ import annotations

import copy

import pytest

import svc_checks
from checks_support import RECORD, fields, found, opened, report, run, supplied
from helpers import rid

KIND = "directory-listings"


def listing(ref: str = "yelp", status: str = "open", **over) -> dict:
    return {"listing_id": ref, "status": status, "fields": fields(**over)}


def body(*listings, business_open: bool = True, **over) -> dict:
    return supplied(business_open=business_open, listings=list(listings) or [listing()], **over)


@pytest.fixture
def o(hd):
    return opened(hd)


# ------------------------------------------------------------------------------------------------ the module's answer

def test_each_listing_is_judged_against_the_clients_own_record_and_the_answer_is_stored(o):
    got = o.ok(run(o, KIND, body(listing("same", name="OWNED EXAMPLE, LLC", telephone="(202) 555-0100"),
                                 listing("shut", status="closed"), listing("phone", telephone="202-555-0199"),
                                 listing("moved", street_address="7 Other Road"), listing("bare", telephone=None))),
               201)
    assert found(got) == {"shut": "closed_listing", "phone": "wrong_phone", "moved": "wrong_address",
                          "bare": "unreadable"}
    assert (got["result"]["outcome"], got["result"]["items"], got["result"]["judged"]) == ("PARTIAL", 5, 4)
    phone = next(f for f in got["result"]["findings"] if f["ref"] == "phone")
    assert phone["detail"] == {"differs": ["telephone"], "proposed": {"telephone": RECORD["telephone"]}}
    assert o.ok(o.get(f"/tenants/acme/checks/{got['check_id']}")) == got
    again = o.restart()
    assert again.ok(again.get(f"/tenants/acme/checks/{got['check_id']}")) == got


def test_nothing_readable_is_never_a_clean_result(o):
    got = o.ok(run(o, KIND, body(listing(telephone=None))), 201)
    assert got["result"]["outcome"] == "INSUFFICIENT_EVIDENCE"
    doc = o.ok(report(o, [got["check_id"]]), 201)["content"]
    assert "NOT CHECKED. 0 of 1 items judged" in doc and "Nothing to correct" not in doc


def test_a_record_without_a_first_party_postal_code_refuses_and_names_the_gap(o):
    o.ok(o.post("/entities/ent-acme/fields", {
        "request_id": rid(), "field": "postal_code", "value": "90002", "source": "directory", "provenance": "A guess",
        "authority": "inferred", "expected_version": 1}, andre=True))
    assert o.refused(run(o, KIND, body()), 409, "CHECK_RECORD_INCOMPLETE")["missing"] == ["postal_code"]
    zbm = o.refused(run(o, KIND, body(), tid="zbm", andre=False, caller="seo_agent"), 409, "CHECK_RECORD_INCOMPLETE")
    assert zbm["missing"] == ["postal_code"]            # Andre never stated one, and none is made up


@pytest.mark.parametrize("value", ["9000", "90001-12", "ABCDE", "900011"])
def test_a_postal_code_must_be_one(o, value):
    o.refused(o.post("/entities/ent-acme/fields", {
        "request_id": rid(), "field": "postal_code", "value": value, "source": "client_statement",
        "provenance": "Synthetic", "authority": "first_party", "expected_version": 1}, andre=True), 422,
        "ENTITY_VALUE_INVALID")


def test_a_record_not_confirmed_for_half_a_year_says_so(o):
    o.clock.advance(days=200)
    got = o.ok(run(o, KIND, body(observed_on=o.svc.today())), 201)
    assert any("not been confirmed for 180 days" in x for x in got["result"]["limits"])


# ------------------------------------------------------------------------------------------------ who may

def test_the_door_is_shut_until_andre_opens_it(h):
    assert h.ok(h.get("/kill-switches"))["capabilities"]["checks"] is True
    h.refused(run(h, KIND, body(), tid="zbm", andre=False, caller="seo_agent"), 403, "KILLED_CAPABILITY")
    h.refused(h.switch("capability:checks", engaged=False), 403, "ANDRE_APPROVAL_REQUIRED")
    h.refused(run(h, KIND, body(), tid="zbm", andre=False, caller="seo_agent"), 403, "KILLED_CAPABILITY")


def test_the_release_and_a_new_stop_survive_a_restart(o):
    again = o.restart()
    assert again.ok(again.get("/kill-switches"))["capabilities"]["checks"] is False
    again.ok(again.switch("capability:checks"))
    last = again.restart()
    last.refused(run(last, KIND, body()), 403, "KILLED_CAPABILITY")


@pytest.mark.parametrize(("switch", "code"), [("global", "KILLED_GLOBAL"), ("write", "KILLED_WRITE"),
                                              ("tenant:acme", "KILLED_TENANT"),
                                              ("capability:checks", "KILLED_CAPABILITY")])
def test_every_stop_switch_stops_a_check(o, switch, code):
    o.ok(o.switch(switch))
    o.refused(run(o, KIND, body()), 403, code)
    assert not o.svc.checks


def test_a_client_check_needs_andre_a_bound_client_and_compliance(o):
    o.refused(run(o, KIND, body(), andre=False, caller="seo_agent"), 403, "ANDRE_APPROVAL_REQUIRED")
    o.ports.compliance.refuse.add("fc-acme")
    o.refused(run(o, KIND, body()), 409, "COMPLIANCE_NOT_ACTIVATED")
    o.tenant("newco")
    o.refused(run(o, KIND, body(), tid="newco"), 409, "TENANT_FINANCE_CLIENT_UNBOUND")
    assert not o.svc.checks and not o.ledger.of_type("check_recorded")


@pytest.mark.parametrize("caller", ["hub", "scheduler", "finance_31", "compliance_38"])
def test_other_callers_cannot_run_a_check(o, caller):
    o.refused(run(o, KIND, body(), andre=False, caller=caller), 403, "CALLER_NOT_ALLOWED")


def test_a_client_reads_no_raw_check_through_the_hub(o):
    o.ok(run(o, KIND, body()), 201)
    o.refused(o.get("/tenants/acme/checks", caller="hub", tenant="acme"), 403, "CALLER_NOT_ALLOWED")


def test_one_clients_check_does_not_exist_for_another(o):
    got = o.ok(run(o, KIND, body(listing(telephone="202-555-0199"))), 201)
    o.refused(o.get(f"/tenants/globex/checks/{got['check_id']}"), 404, "CHECK_NOT_FOUND")
    assert o.ok(o.get("/tenants/globex/checks")) == []
    o.refused(report(o, [got["check_id"]], tid="globex"), 404, "CHECK_NOT_FOUND")
    assert not o.ledger.of_type("check_report_rendered")


# ------------------------------------------------------------------------------------------------ record first

def test_the_ledger_holds_the_check_before_the_answer_leaves(o):
    b = body()
    o.ledger.fail = True
    assert run(o, KIND, b).status_code == 503 and not o.svc.checks
    o.ledger.fail = False
    o.svc.verify_integrity(force=True, always=True)
    got = o.ok(run(o, KIND, b), 201)
    payload = o.ledger.of_type("check_recorded")[-1]["_payload"]
    assert payload["result_sha256"] == got["result_sha256"] and payload["outcome"] == "OK"
    assert RECORD["telephone"] not in str(payload)
    assert o.ledger.of_type("compliance_activation_confirmed")[-1]["subject_id"] == f"check:{got['check_id']}"


def test_the_supplied_listing_is_not_kept(o):
    o.ok(run(o, KIND, body(listing(telephone="202-555-0177"))), 201)
    assert "555-0177" not in str(list(o.svc.log.iter_records()))


def test_a_replay_answers_the_record_and_a_changed_body_is_refused(o):
    b = body()
    first = o.ok(run(o, KIND, b), 201)
    n = len(o.ledger.events)
    assert o.ok(run(o, KIND, b), 201) == first and len(o.ledger.events) == n
    o.refused(run(o, KIND, b | {"business_open": False}), 409, "REQUEST_ID_REUSED")


def test_a_record_changed_while_the_check_ran_records_nothing(o, monkeypatch):
    real = o.ports.compliance.activation

    def edited_meanwhile(client_id):
        o.svc.update_entity_field("ent-acme", {
            "request_id": rid(), "field": "name", "value": "New Name", "source": "client_statement",
            "provenance": "Synthetic", "authority": "first_party", "expected_version": 1})
        return real(client_id)
    monkeypatch.setattr(o.ports.compliance, "activation", edited_meanwhile)
    o.refused(run(o, KIND, body()), 409, "ENTITY_VERSION_STALE")
    assert not o.svc.checks


def test_a_client_bound_to_someone_else_meanwhile_records_nothing(o, monkeypatch):
    real = o.ports.compliance.activation

    def rebound(client_id):
        o.svc.set_finance_client("acme", {"request_id": rid(), "finance_client_id": "fc-other"})
        return real(client_id)
    monkeypatch.setattr(o.ports.compliance, "activation", rebound)
    o.refused(run(o, KIND, body()), 409, "TENANT_FINANCE_CLIENT_CHANGED")


def test_the_daily_cap_is_per_client_and_ends(o, monkeypatch):
    monkeypatch.setattr(svc_checks, "PER_DAY", 2)
    for _ in range(2):
        o.ok(run(o, KIND, body()), 201)
    o.refused(run(o, KIND, body()), 429, "CHECK_DAILY_LIMIT")
    o.ok(run(o, KIND, body(), tid="globex"), 201)
    o.clock.advance(days=1, seconds=1)
    o.ok(run(o, KIND, body()), 201)


# ------------------------------------------------------------------------------------------------ the input

@pytest.mark.parametrize("day", ["2026-10-10", "2026-09-08", "2026-02-30"])
def test_input_from_the_future_or_too_old_is_refused(o, day):
    o.refused(run(o, KIND, body(observed_on=day)), 422, "CHECK_INPUT_INVALID")


def test_input_thirty_days_old_is_taken(o):
    o.ok(run(o, KIND, body(observed_on="2026-09-09")), 201)


def test_malformed_input_is_refused(o):
    o.refused(run(o, KIND, body(listing("a"), listing("a"))), 422, "CHECK_INPUT_INVALID")
    twice = listing(postal_code=None)
    twice["fields"].append({"field": "name", "value": "Another"})
    o.refused(run(o, KIND, body(twice)), 422, "CHECK_INPUT_INVALID")
    assert run(o, KIND, supplied(business_open=True, listings=[])).status_code == 422
    assert run(o, KIND, body() | {"extra": 1}).status_code == 422
    assert run(o, "no-such-check", body()).status_code in (404, 405)


# ------------------------------------------------------------------------------------------------ the client document

@pytest.mark.parametrize("fmt", ["markdown", "html"])
def test_the_document_shows_the_fix_and_is_recorded_first(o, fmt):
    got = o.ok(run(o, KIND, body(listing("yelp", name="Wrong Name"))), 201)
    doc = o.ok(report(o, [got["check_id"]], fmt=fmt), 201)
    assert "Wrong business name (yelp)" in doc["content"].replace("\\", "") and RECORD["name"] in doc["content"]
    assert "This service did not look it up" in doc["content"]
    assert o.ledger.of_type("check_report_rendered")[-1]["_payload"]["document_sha256"] == doc["document_sha256"]
    o.ledger.fail = True
    assert report(o, [got["check_id"]], fmt=fmt).status_code == 503


def test_only_andre_releases_a_document_and_compliance_must_still_allow_it(o):
    got = o.ok(run(o, KIND, body()), 201)
    b = {"request_id": rid(), "format": "html", "check_ids": [got["check_id"]]}
    assert o.post("/tenants/acme/check-reports", b, caller="dashboard").status_code == 403
    o.ports.compliance.refuse.add("fc-acme")
    o.refused(report(o, [got["check_id"]]), 409, "COMPLIANCE_NOT_ACTIVATED")


@pytest.mark.parametrize("switch", ["capability:reports", "capability:checks", "tenant:acme", "write"])
def test_the_switches_stop_the_document(o, switch):
    got = o.ok(run(o, KIND, body()), 201)
    o.ok(o.switch(switch))
    assert report(o, [got["check_id"]]).status_code == 403


def test_a_replaced_check_is_not_released_but_an_old_document_can_be_read_again(o):
    first = o.ok(run(o, KIND, body()), 201)["check_id"]
    key = rid()
    doc = o.ok(report(o, [first], request_id=key), 201)
    second = o.ok(run(o, KIND, body()), 201)["check_id"]
    o.refused(report(o, [first]), 409, "CHECK_SUPERSEDED")
    o.refused(report(o, [first, second]), 422)
    assert o.ok(report(o, [first], request_id=key), 201)["content"] == doc["content"]


def test_a_document_that_would_differ_from_its_recorded_hash_is_not_handed_out(o, monkeypatch):
    cid = o.ok(run(o, KIND, body()), 201)["check_id"]
    key = rid()
    o.ok(report(o, [cid], request_id=key), 201)
    monkeypatch.setattr(svc_checks.checks_report, "LIMITS", ("Another sentence.",))
    o.refused(report(o, [cid], request_id=key), 409, "REPORT_CHANGED")


def test_hostile_record_text_stays_text(o):
    o.ok(o.post("/entities/ent-acme/fields", {
        "request_id": rid(), "field": "name", "value": "<script>alert(1)</script> [x](http://evil.test)",
        "source": "client_statement", "provenance": "Synthetic", "authority": "first_party", "expected_version": 1},
        andre=True))
    cid = o.ok(run(o, KIND, body(listing())), 201)["check_id"]
    page = o.ok(report(o, [cid], fmt="html"), 201)["content"]
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "` [x](http://evil.test `" in o.ok(report(o, [cid]), 201)["content"]       # in a code span: never a link


def test_no_port_but_compliance_is_touched(o, monkeypatch):
    class Refusing:
        def __getattr__(self, name):
            raise AssertionError(f"a check asked for {name}")
    ports = copy.copy(o.ports)
    for name in vars(ports):
        if name != "compliance":
            setattr(ports, name, Refusing())
    monkeypatch.setattr(o.svc, "ports", ports)
    o.ok(run(o, KIND, body()), 201)
