"""The audit job at Compliance (rr-audit-path, INTERFACES C3): it may ask for one client's activation and read it. The
same gate judges it; the OFAC search is Compliance's own record; a refusal never says why it is a sanctions matter."""

from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from helpers import CALLERS, SERVICE_TOKEN, client_facts, rid
from test_service_area_gate import MSA, attest, harness

ASK = "/compliance/v1/audit-desk/activations"


def facts(**over):
    return {**client_facts(targets=("US",), platforms=("web",), region="US-CA"), "legal_documents": [dict(MSA)], **over}


def ask(h, client="acme-1", request_id=None, code=200, caller="audit_desk", **over):
    r = h.post(ASK, {"request_id": request_id or rid("aj"), "client_id": client, "facts": facts(**over)}, caller=caller)
    assert r.status_code == code, r.text
    return r.json()


def read(h, client="acme-1"):
    r = h.get(f"/compliance/v1/audit-desk/clients/{client}/activation", caller="audit_desk")
    assert r.status_code == 200, r.text
    return r.json()


def test_no_until_andre_recorded_the_search_then_yes_for_the_same_request():
    h = harness()
    first = ask(h, request_id="aj-1-clearance")
    assert first["allowed"] is False and read(h)["decision"] == "REFUSE"
    h.clock.advance(hours=20)                                                   # the job may ask again next day
    h.run_controls()
    assert attest(h, "acme-1").status_code == 200
    again = ask(h, request_id="aj-1-clearance")
    assert again["allowed"] is True and again["ruling_id"] != first["ruling_id"]
    out = read(h)
    assert (out["decision"], out["current"], out["seed_pinned"], out["client_id"], out["lane"]) == \
        ("ALLOW", True, True, "acme-1", "client") and out["ruling_id"] == again["ruling_id"]
    assert ask(h, request_id="aj-1-clearance")["ruling_id"] == again["ruling_id"]
    ask(h, request_id="aj-1-clearance", code=409, client_category="finance")


def test_the_newest_search_is_judged_and_the_caller_cannot_name_one():
    from datetime import timedelta
    h = harness()
    old = attest(h, "acme-1", searched_at=h.clock.at - timedelta(days=400)).json()["attestation_id"]
    assert ask(h)["allowed"] is False
    ask(h, code=422, sanctions_attestation_id=old)
    new = attest(h, "acme-1").json()["attestation_id"]
    attest(h, "acme-1", searched_at=h.clock.at - timedelta(days=399))           # recorded last, but searched long ago
    r = ask(h)
    assert r["allowed"] is True and h.svc.rulings[r["ruling_id"]]["profile"]["sanctions_attestation_id"] == new


def test_the_search_of_another_client_or_lane_does_not_count():
    h = harness()
    attest(h, "globex-2")
    attest(h, "acme-1", lane="zbc_brand")
    assert ask(h)["allowed"] is False
    attest(h, "acme-1")
    h.clock.advance(minutes=1)
    attest(h, "globex-2")                                                       # newer, and still not this client's
    assert ask(h)["allowed"] is True


def test_every_other_rule_is_judged_as_for_anyone():
    h = harness()
    attest(h, "acme-1")
    assert ask(h, legal_documents=[{**MSA, "doc_id": "sow"}])["allowed"] is False
    f = facts()
    f.pop("flags")
    r = h.post(ASK, {"request_id": rid(), "client_id": "acme-1", "facts": f}, caller="audit_desk").json()
    assert r["allowed"] is False                                                # a flag not stated is never a "no"
    assert ask(h)["allowed"] is True
    r = h.post(ASK, {"request_id": rid(), "client_id": "acme-1", "facts": facts(), "lane": "zbc_creator"},
               caller="audit_desk")
    assert r.status_code == 422


def test_a_sanctions_hit_closes_it_and_the_job_is_not_told_why():
    h = harness()
    attest(h, "acme-1")
    ask(h)
    assert read(h)["decision"] == "ALLOW"
    attest(h, "acme-1", result="potential_match")
    out, ruling = read(h), ask(h)
    assert out["decision"] == "REFUSE" and ruling["allowed"] is False
    for text in (str(out).lower(), str(ruling).lower()):
        assert not any(w in text for w in ("ofac", "hr-14", "match", "sanctions_match", "hold_open"))
    assert out["sanctions_grounded"] is None and out["ruling_id"] is None


def test_an_old_request_gives_the_decision_as_it_is_now_and_never_replaces_the_newer_ruling():
    """Red team M15 (revenant): r1 yes, r2 no; r1 again used to answer the old yes."""
    h = harness()
    attest(h, "acme-1")
    a = ask(h, request_id="r1")
    assert a["allowed"] is True and a["superseded"] is False
    h.clock.advance(minutes=20)
    b = ask(h, request_id="r2", legal_documents=[{**MSA, "doc_id": "sow"}])
    assert b["allowed"] is False and read(h)["decision"] == "REFUSE"
    h.clock.advance(hours=1)
    rulings = len(h.svc.rulings)
    for forget in (False, True):
        if forget:
            h.svc.idem.clear()                                                  # evicted: the ruling itself remembers
        old = ask(h, request_id="r1")
        assert old["allowed"] is False and old["superseded"] is True and old["ruling_id"] == b["ruling_id"]
    assert len(h.svc.rulings) == rulings and read(h)["decision"] == "REFUSE"
    ask(h, request_id="r3")
    assert read(h)["decision"] == "ALLOW" and ask(h, request_id="r2", legal_documents=[{**MSA, "doc_id": "sow"}])[
        "allowed"] is True                                                      # as it is now, both ways


def test_one_request_judged_no_yes_no_yes_always_ends_as_the_current_decision():
    h = harness()
    assert ask(h, request_id="r1")["allowed"] is False                           # no search yet
    attest(h, "acme-1")
    seen = set()
    for step in range(4):
        out = ask(h, request_id="r1")
        assert out["allowed"] is True and read(h)["decision"] == "ALLOW", step
        assert ask(h, request_id="r1")["ruling_id"] == out["ruling_id"]          # nothing changed: the same ruling
        seen.add(out["ruling_id"])
        h.clock.advance(hours=1)
        h.svc.attestations.clear()                                              # the search no longer counts
        assert ask(h, request_id="r1")["allowed"] is False and read(h)["decision"] == "REFUSE"
        attest(h, "acme-1")
    assert len(seen) == 4


@pytest.mark.parametrize("who", sorted(set(CALLERS) - {"audit_desk"}))
def test_the_two_routes_are_the_desks_alone(who):
    h = harness()
    ask(h, caller=who, code=403)
    assert h.get("/compliance/v1/audit-desk/clients/acme-1/activation", caller=who).status_code == 403


CONTROL = {"request_id": "ctl-1", "result": "pass", "tested_at": "2026-10-30T12:00:00Z",
           "evidence": [{"kind": "report", "ref": "r-1", "sha256": "a" * 64}]}


def kinds(out):
    assert out["allowed"] is False
    for u in out["unmet"]:
        assert u["obligation_id"] is u["obligation_title"] is u["source_url"] is u["row_status"] is None
    assert [ln.split("/")[2].split(":")[0] for ln in out["unmet_lines"]] == [u["code"] for u in out["unmet"]]
    return [u["code"] for u in out["unmet"]]


def test_a_refusal_says_only_what_kind_it_is():
    """Red team P41 (r7_refusal_reason.py): the answer named the rule and the fact while the README said it gives no reason."""
    h = harness()
    assert kinds(ask(h)) == ["andre_review"]                                    # no search on file
    attest(h, "acme-1")
    assert kinds(ask(h, legal_documents=[{**MSA, "doc_id": "sow"}])) == ["order_incomplete"]
    f = facts()
    f.pop("flags")
    r = h.post(ASK, {"request_id": rid(), "client_id": "acme-1", "facts": f}, caller="audit_desk")
    assert kinds(r.json()) == ["order_incomplete"] and "flags" not in r.text and "HR-" not in r.text
    assert kinds(ask(harness(), legal_documents=[{**MSA, "doc_id": "sow"}])) == ["order_incomplete", "andre_review"]


def test_documents_legal_does_not_confirm_are_something_of_the_order():
    from fakes import PassingLegal
    from ports import ClientDocument

    class NotAccepted(PassingLegal):
        def client_document(self, *a):
            return ClientDocument(True, True, False)

    h = harness(legal=NotAccepted())
    attest(h, "acme-1")
    assert kinds(ask(h)) == ["order_incomplete"]


def test_a_place_a_screening_and_a_hold_read_the_same():
    said = []
    for case in ("place", "match"):
        h = harness()
        attest(h, "acme-1", **({"result": "potential_match"} if case == "match" else {}))
        out = ask(h, **({"target_jurisdictions": ["IR"]} if case == "place" else {}))
        said.append((kinds(out), out["unmet"], out["unmet_lines"]))
    assert said[0] == said[1] and said[0][0] == ["andre_review"]


def test_no_request_reads_a_yes_after_a_match_whichever_ruling_it_gets():
    """Red team gap 7 (cs-allowed-now): the older request is handed the newer ruling, an ALLOW from before the match."""
    h = harness()
    attest(h, "acme-1")
    assert ask(h, request_id="r1")["allowed"] is True and ask(h, request_id="r2")["allowed"] is True
    assert attest(h, "acme-1", result="potential_match").status_code == 200
    old = ask(h, request_id="r1")
    assert old["superseded"] is True and h.svc.rulings[old["ruling_id"]]["allowed"] is True
    assert old["allowed"] is False and read(h)["decision"] == "REFUSE"
    assert ask(h, request_id="r2")["allowed"] is False and ask(h, request_id="r3")["allowed"] is False


def test_an_old_request_whose_newer_yes_was_closed_since_still_names_a_kind():
    h = harness()
    attest(h, "acme-1")
    ask(h, request_id="r1")
    ask(h, request_id="r2")
    attest(h, "acme-1", result="potential_match")
    assert kinds(ask(h, request_id="r1")) == ["andre_review"]


@pytest.mark.parametrize("control", ["C-01", "C-03", "C-06", "C-99"])
def test_a_control_result_is_refused_by_the_callers_name_before_anything_else(control):
    """Red team P16: only the owner check behind the route refused it, and an unknown control answered 404."""
    h = harness()
    if control == "C-01":
        h.svc.owner_caller = lambda cid: "audit_desk"                           # not even as the owner
    before = len(h.ledger.events)
    r = h.post(f"/compliance/v1/controls/{control}/results", CONTROL, caller="audit_desk")
    assert r.status_code == 403 and r.json()["detail"] == "this caller is not authorized for this route"
    assert len(h.ledger.events) == before


def test_audit_desk_reaches_nothing_else():
    h = harness()
    own = {ASK, "/compliance/v1/audit-desk/clients/{client_id}/activation"}
    seen = 0
    for r in h.app.routes:
        if not isinstance(r, APIRoute) or r.path == "/health":
            continue
        for method in sorted(r.methods - {"HEAD", "OPTIONS"}):
            path = r.path.replace("{control_id}", "C-01")
            a = h.client.request(method, re.sub(r"\{[^}]+\}", "x-1", path),
                                 headers={"Authorization": f"Bearer {SERVICE_TOKEN}",
                                          "X-Compliance-Caller-Token": CALLERS["audit_desk"]},
                                 json=CONTROL if path.endswith("C-01/results") else {"request_id": rid()}
                                 if method in ("POST", "PUT") else None)
            assert (a.status_code != 403) == (r.path in own), (method, r.path, a.status_code)
            seen += 1
    assert seen > 20
