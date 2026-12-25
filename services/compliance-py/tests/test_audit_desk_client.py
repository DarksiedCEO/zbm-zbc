"""audit-py's real client (``net_compliance.py``) against this service's REAL app, and the answers audit-py's own tests
use (``audit-py/tests/office_programs.py``) compared with the real ones, field by field."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

import config
from helpers import CALLERS, SERVICE_TOKEN, client_facts
from test_service_area_gate import MSA, attest, harness

if "audit_desk" not in config.CALLER_NAMES:
    pytest.skip("the routes come with claude/rr-finance-1-20261224", allow_module_level=True)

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


net_compliance, office, theirs = of_audit("net_compliance", "office_programs", "ports")
SAME = ("lane", "decision", "current", "reasons", "seed_pinned", "sanctions_grounded", "sanctions_ground")


def client(h, caller=CALLERS.get("audit_desk"), token=SERVICE_TOKEN):
    return net_compliance.HttpCompliance("http://testserver", token, caller, h.client._transport)


def facts(**over):
    return {**client_facts(targets=("US",), platforms=("web",), region="US-CA"), "legal_documents": [dict(MSA)], **over}


def like(got: dict, written: dict) -> None:
    assert set(got) == {"client_id", *written} and {k: got[k] for k in SAME} == {k: written[k] for k in SAME}
    assert {k: type(v) for k, v in got.items() if k != "client_id"} == {k: type(v) for k, v in written.items()}


def test_refused_then_allowed_as_written_down():
    h = harness()
    c = client(h)
    like(c.read("acme-1"), office.REFUSED)
    first = c.request("aj-1:CLEARANCE:0", "acme-1", facts())
    assert {k: type(first[k]) for k in office.JUDGED} == office.JUDGED and first["allowed"] is False
    like(c.read("acme-1"), office.REFUSED)
    assert attest(h, "acme-1").status_code == 200
    assert c.request("aj-1:CLEARANCE:0", "acme-1", facts())["allowed"] is True
    got = c.read("acme-1")
    like(got, office.ALLOWED)
    assert got["client_id"] == "acme-1"


def test_the_two_refusals_of_a_request():
    c = client(harness())
    c.request("r-1", "acme-1", facts())
    for more, why in (({"client_category": "finance"}, "REQUEST_ID_USED"),):
        with pytest.raises(theirs.No, match=why):
            c.request("r-1", "acme-1", facts(**more))
    with pytest.raises(theirs.No, match="FACTS_REFUSED"):
        c.request("r-2", "acme-1", facts(sanctions_attestation_id="x"))


def test_a_wrong_token_or_name_is_no_answer_and_never_a_no():
    h = harness()
    for c, status in ((client(h, token="x" * 40), 401), (client(h, caller="x" * 40), 403),
                      (client(h, caller=CALLERS["onboarding"]), 403)):
        for ask in (lambda: c.read("acme-1"), lambda: c.request("r", "acme-1", facts())):
            with pytest.raises(theirs.Silent) as e:
                ask()
            assert e.value.code == f"COMPLIANCE_ANSWERS_{status}"
