"""The audit job's read at Legal (rr-audit-path, INTERFACES C2): which MSA and SOW this client accepted, with version,
hash, order number and price. Only for ``audit_desk`` and Finance; nothing personal in it."""

from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from helpers import Harness, rid
from test_client_acceptance_portal import (CLIENT, DISPLAY, accept, determine_cq19, docs_of, founder_approve, invite,
                                           msa, sow_fill)

PATH = "/legal/v1/clients/acme-1/accepted-documents"


@pytest.fixture
def hr():
    x = Harness()
    x.approve_rules()
    determine_cq19(x)
    return x


def read(h, client="acme-1", caller="audit_desk", code=200):
    return h.ok(h.get(f"/legal/v1/clients/{client}/accepted-documents", caller=caller), code)


def take(h, docs, **display):
    link = invite(h, docs, display={**DISPLAY, **display})
    return h.ok(accept(h, link["token"], docs), 201)


def test_nothing_accepted_is_an_empty_answer_not_a_404(hr):
    docs = docs_of(msa(hr), sow_fill(hr))
    empty = {"client_id": "acme-1", "msa": None, "sows": [], "rules_pinned": True}
    assert read(hr) == empty
    invite(hr, docs)                                                            # a link is not an acceptance
    assert read(hr) == empty


def test_the_accepted_msa_and_sow_with_version_hash_number_and_price(hr):
    m, s = msa(hr), sow_fill(hr, fee="750.00", doc_id="sow_revenue_recovery")
    done = take(hr, docs_of(m, s), sow_number="AJ-0123456789AB")
    ids = {a["doc_id"]: a["acceptance_id"] for a in done["acceptances"]}
    out = read(hr)
    assert out["msa"] == {"doc_id": "client_msa", "version": "1.0", "doc_sha256": m["sha256"],
                          "acceptance_id": ids["client_msa"], "accepted_at": done["accepted_at"], "in_force": True}
    assert out["sows"] == [{"doc_id": "sow_revenue_recovery", "version": s["version"], "doc_sha256": s["sha256"],
                            "acceptance_id": ids["sow_revenue_recovery"], "accepted_at": done["accepted_at"],
                            "in_force": True, "sow_number": "AJ-0123456789AB", "price": "750.00", "currency": "USD",
                            "msa_version": None}]
    text = str(out)
    assert not any(x in text for x in ("Acme", "legal@acme.example", "Pat", "Managing"))
    assert read(hr, caller="finance_31") == out


def test_another_client_sees_nothing_of_it(hr):
    take(hr, docs_of(msa(hr), sow_fill(hr)))
    assert read(hr, "globex-2") == {"client_id": "globex-2", "msa": None, "sows": [], "rules_pinned": True}
    assert read(hr, "acme")["sows"] == [] and read(hr, "ACME-1")["sows"] == []


def test_a_second_sow_comes_first_and_both_keep_their_own_price(hr):
    m = msa(hr)
    take(hr, docs_of(m, sow_fill(hr, fee="750.00")), sow_number="AJ-1")
    hr.clock.advance(minutes=1)
    take(hr, docs_of(sow_fill(hr, fee="900")), sow_number="AJ-2")
    assert [(s["sow_number"], s["price"]) for s in read(hr)["sows"]] == [("AJ-2", "900.00"), ("AJ-1", "750.00")]


@pytest.mark.parametrize("fee", ["1,500.00", "$750.00", "750.5", "0.00", "0750.00", "750.00 or less", "seven hundred",
                                 "-750.00", "7e2", "\u0667\u0665\u0660.00"])
def test_a_price_that_is_not_a_plain_amount_is_no_price(hr, fee):
    take(hr, docs_of(msa(hr), sow_fill(hr, fee=fee)))
    assert read(hr)["sows"][0]["price"] is None


@pytest.mark.parametrize("names,values,want", [
    (("audit_fee_usd",), ("750.00",), "750.00"), (("fee_usd", "audit_fee_usd"), ("750.00", "750.00"), None),
    (("deposit",), ("750.00",), None)])
def test_only_one_price_variable_counts(hr, names, values, want):
    text = "SOW for {{client_legal_name}}; " + " ".join("{{%s}}" % n for n in names)
    schema = {n: {"type": "string", "max_length": 200} for n in ("client_legal_name", *names)}
    t = hr.upload("sow_seo_audit", text, "1.0", "zbm", template_variables=schema)
    founder_approve(hr, "sow_seo_audit", "1.0", t["sha256"])
    f = hr.ok(hr.apost("/legal/v1/documents/sow_seo_audit/versions",
                       {"request_id": rid("fill"), "entity": "zbm", "party_ref": CLIENT,
                        "variables": {"client_legal_name": "Acme LLC", **dict(zip(names, values))}}), 201)
    founder_approve(hr, "sow_seo_audit", f["version"], f["sha256"])
    take(hr, docs_of(msa(hr), {**f, "doc_id": "sow_seo_audit"}))
    assert read(hr)["sows"][0]["price"] == want


def test_values_that_are_gone_are_no_price_and_no_number(hr):
    s = sow_fill(hr)
    take(hr, docs_of(msa(hr), s))
    v = hr.svc.doc_versions[f"sow_seo_audit@{s['version']}"]
    v["variables_sha256"] = "f" * 64
    out = read(hr)["sows"][0]
    assert out["price"] is None and out["msa_version"] is None and out["doc_sha256"] == s["sha256"]


def test_a_retired_version_is_not_in_force(hr):
    s = sow_fill(hr)
    take(hr, docs_of(msa(hr), s))
    hr.ok(hr.apost(f"/legal/v1/documents/sow_seo_audit/versions/{s['version']}/decision",
                   {"request_id": rid(), "decision": "retire", "version_sha256": s["sha256"]}))
    out = read(hr)
    assert out["sows"][0]["in_force"] is False and out["msa"]["in_force"] is True


def test_an_acceptance_that_no_longer_counts_as_evidence_is_not_listed(hr):
    take(hr, docs_of(msa(hr), sow_fill(hr)))
    for a in hr.svc.acceptances.values():
        a["evidence_sufficient"] = False
    assert read(hr) == {"client_id": "acme-1", "msa": None, "sows": [], "rules_pinned": True}


def test_who_may_read_it(hr):
    from helpers import CALLERS
    for who in CALLERS:
        assert hr.get(PATH, caller=who).status_code == (200 if who in ("audit_desk", "finance_31") else 403), who
    assert hr.client.get(PATH, headers=hr.headers()).status_code == 403
    for bad in ("a%20b", "x" * 101, "client:acme-1"):
        assert hr.get(f"/legal/v1/clients/{bad}/accepted-documents", caller="audit_desk").status_code == 422, bad


def test_audit_desk_reaches_this_route_and_nothing_else(hr):
    seen = 0
    for r in hr.app.routes:
        if not isinstance(r, APIRoute) or r.path == "/health":
            continue
        for method in sorted(r.methods - {"HEAD", "OPTIONS"}):
            a = hr.client.request(method, re.sub(r"\{[^}]+\}", "x1", r.path), headers=hr.headers(caller="audit_desk"),
                                  json={"request_id": rid()} if method in ("POST", "PUT") else None)
            own = r.path == "/legal/v1/clients/{client_id}/accepted-documents"
            assert a.status_code == (200 if own else 403), (method, r.path, a.status_code)
            seen += 1
    assert seen > 50
