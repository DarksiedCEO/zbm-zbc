"""The audit job's read says when a rule of OURS is over, or will be within 14 days: the same for every client, nothing about
any of them (order of 2026-12-25, after US-OFAC-04 ended for everybody and read like a refusal of the client)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

import readiness
from helpers import Harness
from test_aegis14 import seed_row
from test_audit_desk_activation import ask, attest, harness, read

BOTH = ("rules_over", "rules_soon_over")
OFAC = {"id": "US-OFAC-04", "over_from": "2026-12-25"}


def at(month, day, hour=20):
    return harness(at=datetime(2026, month, day, hour, tzinfo=timezone.utc))


def dates(h, client="acme-1"):
    return [read(h, client)[k] for k in BOTH]


@pytest.mark.parametrize("when,over,soon", [
    ((10, 30), [], []), ((12, 10, 23), [], []), ((12, 11, 0), [], [OFAC]), ((12, 24, 23), [], [OFAC]),
    ((12, 25, 0), ["US-OFAC-04"], [])])
def test_a_rule_is_named_from_14_days_before_and_from_its_day_on(when, over, soon):
    assert dates(at(*when)) == [over, soon]


def test_it_is_the_same_for_every_client_and_says_nothing_of_a_match():
    h = at(12, 25)
    before = dates(h)
    attest(h, "acme-1", result="potential_match")
    attest(h, "globex-2")
    ask(h, client="acme-1")
    ask(h, client="globex-2")
    assert dates(h, "acme-1") == dates(h, "globex-2") == dates(h, "nobody") == before == [["US-OFAC-04"], []]


def test_a_refusal_of_the_client_alone_names_no_rule():
    h = harness()
    attest(h, "acme-1", result="potential_match")
    ask(h)
    assert read(h)["decision"] == "REFUSE" and dates(h) == [[], []]


def test_the_renewal_empties_the_list_and_brings_the_yes_back():
    h = at(12, 24)
    attest(h, "acme-1")
    assert ask(h)["allowed"] is True
    h.clock.advance(hours=6)
    h.run_controls()
    assert (read(h)["decision"], dates(h)) == ("REFUSE", [["US-OFAC-04"], []])
    row = {**seed_row("US-OFAC-04"), "status": "verified", "verified_at": "2026-12-25", "expires_at": None}
    evidence = {"source_url": row["source_url"], "fetched_at": "2026-12-25T01:00:00Z", "snapshot_sha256": "a" * 64,
                "normalized_text_sha256": "b" * 64, "quoted_excerpt": "it still holds", "doc_number": None}
    p = h.propose({"kind": "reverify", "target_id": "US-OFAC-04", "proposed_row": row, "evidence": evidence})
    h.approve(p.json()["proposal"])
    assert (read(h)["decision"], dates(h)) == ("ALLOW", [[], []])


def test_rules_that_a_us_web_client_never_meets_are_not_named():
    h = at(12, 25)
    expired = {e["id"] for e in h.svc.readiness()["expired"]}
    assert len(expired) > 5 and dates(h)[0] == ["US-OFAC-04"]


def test_no_other_caller_gets_the_two_fields_and_no_register_is_two_empty_lists():
    h = at(12, 25)
    for who in ("finance_31", "seo_02", "revenue_recovery", "onboarding"):
        out = h.get("/compliance/v1/clients/acme-1/activation", caller=who).json()
        assert not set(BOTH) & set(out), who
    empty = Harness()
    out = empty.get("/compliance/v1/audit-desk/clients/acme-1/activation", caller="audit_desk").json()
    assert out["decision"] == "REFUSE" and [out[k] for k in BOTH] == [[], []]


def test_several_rules_come_by_date_and_an_unverified_one_is_not_over():
    base = {**seed_row("US-OFAC-04"), "status": "verified"}
    rows = [{**base, "id": i, "expires_at": d, **more} for i, d, more in (
        ("B", "2027-01-05", {}), ("A", "2027-01-05", {}), ("C", "2027-01-02", {}), ("D", "2026-12-31", {}),
        ("E", None, {"status": "unverified"}), ("F", "2026-12-01", {"status": "superseded"}))]
    got = readiness.rule_dates(rows, datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert got["rules_over"] == ["D"] and [r["id"] for r in got["rules_soon_over"]] == ["C", "A", "B"]
