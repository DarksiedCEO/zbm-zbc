"""audit-py's real client (``net_legal.py``) against this service's REAL app, and the answers audit-py's own tests use
(``audit-py/tests/office_programs.py``) compared with the real ones, field by field."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

import config
from helpers import CALLERS, SERVICE_TOKEN, Harness
from test_client_acceptance_portal import DISPLAY, accept, determine_cq19, docs_of, invite, msa, sow_fill

if "audit_desk" not in config.CALLER_NAMES:
    pytest.skip("the route comes with claude/rr-finance-1-20261224", allow_module_level=True)

AUDIT = Path(__file__).resolve().parents[2] / "audit-py"


def of_audit(*names: str) -> list:
    """audit-py's modules; both services have a ``ports``, so this one's are put back afterwards."""
    mine, path = {n: sys.modules.pop(n) for n in ("ports", "net") if n in sys.modules}, list(sys.path)
    sys.path[:0] = [str(AUDIT / "src"), str(AUDIT / "tests")]
    try:
        return [importlib.import_module(n) for n in names]
    finally:
        sys.path[:] = path
        for n in ("ports", "net"):
            sys.modules.pop(n, None)
        sys.modules.update(mine)


net_legal, office, theirs = of_audit("net_legal", "office_programs", "ports")


@pytest.fixture
def h():
    x = Harness()
    x.approve_rules()
    determine_cq19(x)
    return x


def client(h, caller=CALLERS.get("audit_desk"), token=SERVICE_TOKEN):
    return net_legal.HttpLegal("http://testserver", token, caller, h.client._transport)


def test_nothing_accepted_and_then_both_documents(h):
    legal = client(h)
    assert legal.accepted("acme-1") == {"client_id": "acme-1", **office.NOTHING}
    docs = docs_of(msa(h), sow_fill(h, fee="750.00", doc_id="sow_revenue_recovery"))
    link = invite(h, docs, display={**DISPLAY, "sow_number": "AJ-0123456789AB"})
    h.ok(accept(h, link["token"], docs), 201)
    got = legal.accepted("acme-1")
    assert set(got) == {"client_id", *office.NOTHING} and got["rules_pinned"] is True
    assert set(got["msa"]) == office.MSA_FIELDS and [set(s) for s in got["sows"]] == [office.SOW_FIELDS]
    sow = got["sows"][0]
    assert (sow["sow_number"], sow["price"], sow["currency"], sow["in_force"]) == ("AJ-0123456789AB", "750.00", "USD",
                                                                                   True)
    assert legal.accepted("globex-2")["sows"] == []


def test_a_wrong_token_or_name_is_no_answer_and_never_a_no(h):
    for legal, status in ((client(h, token="x" * 40), 401), (client(h, caller="x" * 40), 403),
                          (client(h, caller=CALLERS["hub"]), 403)):
        with pytest.raises(theirs.Silent) as e:
            legal.accepted("acme-1")
        assert e.value.code == f"LEGAL_ANSWERS_{status}"
