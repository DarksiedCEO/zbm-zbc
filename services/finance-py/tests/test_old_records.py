"""F6 of round 2: a log written by 756734b0, before one account of the money existed. The new code starts on it, reads
every invoice rightly or as unclear, never as a yes, and each unclear one has a way out with the real routes.

The fixture was written by the code of that commit with made-up data: its log file, its ledger and the simulated Stripe."""

from __future__ import annotations

import base64
import gzip
import json
from decimal import Decimal
from pathlib import Path

import pytest

from clock import FixedClock
from fakes import FakeLedgerClient
from helpers import NOW, Harness
from ports import SowPrice
from stripe_incoming import StripeIncoming
from stripe_sim import TEST_KEY, TEST_WHSEC, SimStripe
from test_audit_desk_status import status
from test_stripe_incoming import CANCEL, SUCCESS, keys  # noqa: F401  (keys: a fixture)

OLD = Path(__file__).parent / "fixtures" / "finance_log_756734b0.json.gz"
# what the simulated Stripe and bank really hold for each invoice, in the state's words
TRUTH = {"issued": "none", "page_open": "none", "paid": "here", "refunded": "gone", "two_part_refunds": "part",
         "bounced_and_again": "here", "lost": "gone", "lost_and_paid_again": "here", "disputed": "disputed",
         "overturned": "here", "by_wire": "here", "refund_not_heard": "gone"}


@pytest.fixture
def old(tmp_path, keys):  # noqa: F811
    doc = json.loads(gzip.decompress(OLD.read_bytes()))
    for name, data in doc["files"].items():
        (tmp_path / "fin").mkdir(mode=0o700, exist_ok=True)
        f = tmp_path / "fin" / name
        f.write_bytes(base64.b64decode(data))
        f.chmod(0o600)
    ledger = FakeLedgerClient(events=doc["ledger"])
    ledger.by_id = {e["event_id"]: e for e in doc["ledger"]}
    clock = FixedClock(NOW)
    sim = SimStripe(clock)
    for k, v in doc["stripe"].items():
        setattr(sim, k, v)
    # that commit's simulator had no list of refunds: made from its own transactions, as Stripe lists them
    for t in list(sim.txns.values()):
        if t["type"] == "refund":
            ch = sim.charges[t["source"]]
            re_ = "re_" + t["id"][4:]
            sim.refunds[re_] = {"id": re_, "object": "refund", "amount": -t["amount"], "currency": "usd", "charge": ch["id"],
                                "payment_intent": next(p["id"] for p in sim.pis.values() if p["latest_charge"] == ch["id"]),
                                "status": "succeeded", "_out": t, "_back": None}
        elif t["type"] == "refund_failure":
            last = [r for r in sim.refunds.values() if r["charge"] == t["source"]][-1]
            last.update(status="failed", _back=t)
    for ch in sim.charges.values():
        ch["disputed"] = any(d["charge"] == ch["id"] for d in sim.disputes.values())
    port = StripeIncoming(TEST_KEY, TEST_WHSEC, False, SUCCESS, CANCEL, transport=sim.transport(), clock=clock)
    hr = Harness(env={**keys, "FIN_CARD_PREPAYMENTS": "1"}, clock=clock, stripe_in=port, data_dir=str(tmp_path / "fin"),
                 ledger=ledger)
    hr.sim, hr.cases = sim, doc["cases"]
    hr.f["legal"].sow_prices = {i["legal_ref"]["acceptance_id"]: SowPrice(True, True, True, "750.00")
                                for i in hr.svc.db["invoices"].values()}
    yield hr
    hr.svc.close()


def test_every_old_invoice_reads_rightly_or_unclear_and_never_as_a_false_yes(old):
    assert set(old.cases) == set(TRUTH)
    got = {name: status(old, iid) for name, iid in old.cases.items()}
    for name, s in got.items():
        assert s["state"] in (TRUTH[name], "unclear"), (name, s)
        assert not s["deliver_ok"] or TRUTH[name] == "here", (name, s)
    # asked once, Stripe's own list settles every one of them: nothing old stays unclear
    again = {name: status(old, iid) for name, iid in old.cases.items()}
    assert {n: s["state"] for n, s in again.items()} == TRUTH, again
    assert {n for n, s in again.items() if s["deliver_ok"]} == {n for n, t in TRUTH.items() if t == "here"}
    assert old.svc.bal("1060", entity="zbm") == Decimal(old.sim.balance_cents()) / 100
    assert not [b for b in old.svc.db["breaks"].values() if b["leg"] == "invoice_unclear" and b["status"] == "open"]


def test_with_stripe_down_no_old_stripe_payment_is_a_yes(old):
    old.sim.fail_next = [500] * 200
    for name, iid in old.cases.items():
        s = status(old, iid)
        assert s["deliver_ok"] is (name == "by_wire"), (name, s)
