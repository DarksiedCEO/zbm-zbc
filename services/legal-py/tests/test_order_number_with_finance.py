"""Red team P35 (order_number_lost.py) through both real services: while Legal cannot read an order number, nothing is billed;
once it can, the same order is still billed once and another order is billed as usual."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from helpers import Harness
from test_accepted_documents import read, take
from test_client_acceptance_portal import determine_cq19, docs_of, msa, sow_fill

SOW = "sow_revenue_recovery"


def test_an_unreadable_order_number_bills_nothing_and_works_again_once_it_can_be_read(tmp_path):
    x = Harness(data_dir=str(tmp_path / "d"))
    x.approve_rules()
    determine_cq19(x)
    take(x, docs_of(msa(x), sow_fill(x, fee="750.00", doc_id=SOW)), sow_number="AJ-7")
    for number in ("AJ-7", "AJ-8"):                                             # a corrected SOW of the order; another order
        x.clock.advance(minutes=1)
        take(x, docs_of(sow_fill(x, fee="750.00", doc_id=SOW)), sow_number=number)
    before = read(x, caller="finance_31")
    other, corrected, first = ({k: s[k] for k in ("doc_id", "version", "doc_sha256", "acceptance_id")} for s in before["sows"])
    link = x.svc.client_invitations[x.svc.acceptances[corrected["acceptance_id"]]["invitation_id"]]
    file = tmp_path / "d" / "blobs" / link["display_sha256"]
    good = file.read_bytes()
    file.write_bytes(b"XX" + good[2:])
    damaged = read(x, caller="finance_31", code=503)
    assert damaged["detail"].startswith("ORDER_NUMBER_UNREADABLE") and "sows" not in damaged
    file.write_bytes(good)
    assert read(x, caller="finance_31") == before

    answers = {"before": {"code": 200, "body": before}, "damaged": {"code": 503, "body": damaged}}
    asks = [["before", first], ["damaged", corrected], ["damaged", other], ["before", corrected], ["before", other]]
    p = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("contract_order_number_finance.py"))],
                       input=json.dumps({"answers": answers, "asks": asks}), capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-3000:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert [(o["code"], o["invoices"]) for o in out] == [(201, 1), (503, 1), (503, 1), (409, 1), (201, 2)]
    for refused in out[1:3]:
        assert refused["detail"] == "Legal (37) cannot say what this client accepted; nothing was drafted"
