"""A recovery that is tried again (docs/runbooks/cold-backup.md): what a try booked goes away with its store, Stripe sends the event again, and in the store
that is opened in the end it is booked once. With the real store on disk, the real signature check and the real Stripe adapter."""

import copy
import shutil

from stripe_incoming import StripeIncoming
from stripe_sim import TEST_KEY, TEST_WHSEC, SimStripe
from clock import FixedClock
from helpers import NOW, Harness, rid
from test_stripe_incoming import CANCEL, SUCCESS, checkout, keys, memos, rr_invoice  # noqa: F401  (keys: a fixture)


def test_an_event_of_a_try_that_was_thrown_away_is_booked_once(tmp_path, keys):  # noqa: F811
    clock = FixedClock(NOW)
    sim = SimStripe(clock)
    port = StripeIncoming(TEST_KEY, TEST_WHSEC, False, SUCCESS, CANCEL, transport=sim.transport(), clock=clock)

    def on(folder, ledger, fakes=None):
        hr = Harness(env={**keys, "FIN_CARD_PREPAYMENTS": "1"}, data_dir=str(folder), clock=clock, stripe_in=port, ledger=ledger, fakes=fakes)
        hr.sim = sim
        return hr

    before = on(tmp_path / "original", None).ready()
    invoice = rr_invoice(before)
    session = before.ok(checkout(before, invoice["invoice_id"]))["checkout"]["session_id"]
    before.svc.close()
    shutil.copytree(tmp_path / "original", tmp_path / "backup")
    ledger = copy.deepcopy(before.ledger)
    sim.pay(session)  # after the backup: only Stripe knows of it
    body, _ = sim.event("checkout.session.completed", {"id": session, "object": "checkout.session"})

    def stripe_sends(hr):
        """The very same event; Stripe signs each delivery anew."""
        answer = hr.post("/fin/v1/stripe/events", {"request_id": rid(), "payload": body, "signature": sim.sign(body)}, caller="rail_gateway")
        return hr.ok(answer)["status"]

    for number in (1, 2):  # the first try books it, and is thrown away as a whole; so does the second one, which is opened
        store = tmp_path / ("try-%d" % number)
        shutil.copytree(tmp_path / "backup", store)
        hr = on(store, copy.deepcopy(ledger), before.f)
        assert "F13" not in memos(hr)
        assert stripe_sends(hr) == "matched"
        assert memos(hr).count("F13") == 1
        entries = len(hr.svc.entries)
        if number == 1:
            hr.svc.close()
            shutil.rmtree(store)

    clock.advance(hours=1)  # Stripe heard no 200 during the recovery: it comes again after the opening, with a new signature
    assert stripe_sends(hr) == "duplicate"
    after = on(store, hr.ledger, before.f)  # and after a restart
    assert stripe_sends(after) == "duplicate"
    assert (len(after.svc.entries), memos(after).count("F13")) == (entries, 1)
