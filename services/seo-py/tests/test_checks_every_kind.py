"""What holds for every check, whatever module is behind it. A new kind without a sample body fails here."""

from __future__ import annotations

import pytest

from checks.registry import CHECKS
from checks_support import SAMPLES, opened, report, run

KINDS = sorted(CHECKS)


def test_every_kind_has_a_sample():
    assert sorted(SAMPLES) == KINDS


@pytest.mark.parametrize("kind", KINDS)
def test_the_door_is_shut_from_the_start(h, kind):
    h.refused(run(h, kind, SAMPLES[kind](), tid="zbm", andre=False, caller="seo_agent"), 403, "KILLED_CAPABILITY")
    assert not h.svc.checks


@pytest.mark.parametrize("kind", KINDS)
def test_a_check_is_recorded_read_after_a_restart_and_nobody_elses(hd, kind):
    o = opened(hd)
    o.refused(run(o, kind, SAMPLES[kind](), andre=False, caller="seo_agent"), 403, "ANDRE_APPROVAL_REQUIRED")
    got = o.ok(run(o, kind, SAMPLES[kind]()), 201)
    assert o.ledger.of_type("check_recorded")[-1]["_payload"]["kind"] == kind
    o = o.restart()
    assert o.ok(o.get(f"/tenants/acme/checks/{got['check_id']}")) == got
    o.refused(o.get(f"/tenants/globex/checks/{got['check_id']}"), 404, "CHECK_NOT_FOUND")
    o.refused(report(o, [got["check_id"]], tid="globex"), 404, "CHECK_NOT_FOUND")


@pytest.mark.parametrize("kind", KINDS)
def test_the_document_names_every_kind_it_does_not_cover(hd, kind):
    o = opened(hd)
    cid = o.ok(run(o, kind, SAMPLES[kind]()), 201)["check_id"]
    for fmt in ("markdown", "html"):
        doc = o.ok(report(o, [cid], fmt=fmt), 201)["content"]
        rest = doc[doc.index("NOT CHECKED. This is not a clean result."):]
        assert all(c.title in rest for k, c in CHECKS.items() if k != kind)
        assert CHECKS[kind].title not in rest and CHECKS[kind].title in doc


@pytest.mark.parametrize("kind", KINDS)
def test_every_finding_has_words_a_client_can_act_on(kind):
    assert all(title and action.endswith(".") for title, action in CHECKS[kind].texts.values())
