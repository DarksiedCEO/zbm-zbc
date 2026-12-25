"""The audit job's caller through the REAL Compliance, Legal, acceptance page and Finance apps
(``contract_audit_desk_real.py``, run in a subprocess: the services share module names)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def run() -> dict:
    p = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "contract_audit_desk_real.py")],
                       capture_output=True, text=True, timeout=900, check=False,
                       env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": tempfile.gettempdir()})
    assert p.returncode == 0, (p.stdout[-2000:], p.stderr[-4000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_nothing_goes_before_the_contract(run):
    assert run["before_contract"] == [200, {"client_id": "acme-1", "msa": None, "sows": [], "rules_pinned": True}]
    assert run["clearance_before_contract"] == [200, False, "REFUSE"] and run["draft_before_contract"] == 409


def test_the_job_reads_what_the_client_accepted_on_the_page(run):
    assert run["page_submit"] == 200
    assert run["accepted"] == [200, "AJ-0123456789AB", "750.00", True, True, "1.0"] and run["accepted_is_private"]


def test_clearance_waits_for_andres_search_and_ends_with_a_hit(run):
    assert run["clearance_without_search"] == [200, False, "REFUSE"]
    assert run["clearance"] == [200, True, "ALLOW"] and run["after_a_hit"] == [200, False, "REFUSE"]


def test_the_draft_is_this_clients_sow_at_its_price_and_andre_decides(run):
    assert run["wrong_price"] == [409, 409] and run["wrong_client"] == 409 and run["wrong_hash"] == 409
    assert run["draft"] == [201, "draft", "750.00", True]
    assert run["job_cannot_approve"] == 403 and run["andre_approves"] == [200, "issued"]


def test_paid_disputed_lost_is_visible_and_nobody_is_asked_to_pay_again(run):
    assert run["page"] == [200, "open", "750.00", ["issued", "none", False, "not_needed", "none", "none",
                                                          "open"]]
    assert run["paid"] == ["paid", "here", True, "ok", "none", "none", "ended"]
    assert run["disputed"] == ["paid", "disputed", False, "ok", "open", "none", "ended"]
    assert run["lost"] == ["issued", "gone", False, "ok", "none", "lost", "ended"]
    assert run["page_after_loss"] == 409


def test_an_order_accepted_on_a_second_link_is_billed_once(run):
    assert run["second_link"] == 200 and run["second_link_billed"] == [409], run["second_link_billed"]


def test_a_retired_sow_is_not_in_force(run):
    assert run["retired_in_force"] is False
