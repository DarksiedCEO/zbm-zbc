"""A random walk with fixed seeds (round 2, step 9). The world is a plain list of payments in cents kept by this file: no
line of it is shared with Finance. Finance only hears of it as in life: events that are repeated, late, out of order, lost
or not readable, a bank line, Andre's own acts; it is restarted, its ledger fails and it is killed between two writes.

After every step: never ``deliver_ok`` unless exactly the price is there and no dispute is open; never a page beside money.
After the walk, once Stripe answers: the same state and sum as the world; and from there a way out that ends clean."""

from __future__ import annotations

import os
import random
from decimal import Decimal

import pytest

from helpers import ANDRE_TOKEN, rid
from test_audit_desk_requests import issued
from test_audit_desk_replace import replace
from test_audit_desk_status import status
from test_money_ways_out import settle
from test_redteam_round2 import CENTS, durable, page
from test_stripe_incoming import keys, send  # noqa: F401  (keys: a fixture)

STEPS = 45
# each of the last four found a defect when it was first run
SEEDS = [*range(int(os.environ.get("WALK_FROM", "0")), int(os.environ.get("WALK_TO", "12"))), 27, 30, 45, 56, *range(1000, 1006), *range(2000, 2010)]


def usd(cents):
    return f"{Decimal(cents) / 100:.2f}"


class Killed(BaseException):
    pass


class World:
    """What really happened to the client's money. ``back``: cents that went back to him, for each reason."""

    def __init__(self):
        self.pay: dict = {}
        self.hand_open: list = []

    def add(self, key, cents, how):
        self.pay[key] = {"in": cents, "refunds": {}, "taken": 0, "back": 0, "dispute": None, "how": how, "on_way": False,
                         "failed": 0, "repaid": 0}

    @staticmethod
    def left(p):
        return 0 if p["on_way"] else p["in"] - sum(p["refunds"].values()) - p["taken"] - p["back"] \
            - p["failed"] + p["repaid"]

    @property
    def here(self):
        return sum(self.left(p) for p in self.pay.values())

    @property
    def open(self):
        return bool(self.hand_open) or any(p["dispute"] == "open" for p in self.pay.values())

    def on_stripe(self):
        return [(k, p) for k, p in self.pay.items() if p["how"] != "wire" and not p["on_way"]]

    def in_bank(self):
        return sum(self.left(p) if p["how"] == "wire" else p["repaid"] for p in self.pay.values())


class Walk:
    def __init__(self, tmp_path, keys, seed):
        self.r, self.tmp, self.keys = random.Random(seed), tmp_path, keys
        self.hr, self.w, self.queue, self.log = durable(tmp_path, keys), World(), [], []
        self.iid, self.replaces = issued(self.hr), seed >= 1000                 # (the earlier seeds stay as they were)
        if seed >= 2000:                                                        # taken back more than once, and paid back
            self.ACTS = (*self.ACTS, ("late_dispute", 3), ("debit_fails", 2), ("repay", 3))

    @property
    def sim(self):
        return self.hr.sim

    # --- the world ---------------------------------------------------------------------------------------------------

    def say(self, typ, obj):
        """An event Stripe will send: it waits in the queue, and may be sent twice."""
        self.queue += [(typ, obj)] * self.r.choice((1, 1, 2))

    def do_page(self):
        who = self.r.choice(("audit_desk", "onboarding", "andre"))
        before = self.w.here, self.w.open, any(p["on_way"] for p in self.w.pay.values())
        if self.replaces and who == "audit_desk":
            who = "replace"
            self.sim.fail_next = [500] * self.r.choice((0, 0, 1, 3))
            r = replace(self.hr, self.iid)
            self.sim.fail_next = []
        else:
            r = page(self.hr, self.iid, **({"andre": ANDRE_TOKEN} if who == "andre" else {"caller": who}))
        self.log[-1] += f" {who} {r.status_code}"
        if r.status_code == 200 and self.known():
            assert before == (0, False, False), ("a page beside money", before)
        live = [s for s in self.sim.sessions.values() if s["status"] == "open"
                and s["expires_at"] > self.hr.clock.now().timestamp()]
        assert len(live) <= 1, "two pages can be paid"

    def known(self):
        """Finance has been told of every payment (a payment whose word was lost cannot be known yet)."""
        ids = {(rc.get("stripe") or {}).get("payment_intent") for rc in self.hr.svc.db["receipts"].values()}
        ids |= {s.get("payment_intent") for s in self.hr.svc.db["stripe_sessions"].values()}
        return all(p["how"] == "wire" or k in ids for k, p in self.w.pay.items())

    def do_pay(self):
        live = [s for s in self.sim.sessions.values() if s["status"] == "open"
                and s["expires_at"] > self.hr.clock.now().timestamp()]
        if not live:
            return self.do_page()
        s, now = live[-1], self.r.random() < 0.7
        how = self.r.choice(s["allowed_payment_method_types"])
        pi = self.sim.pay(s["id"], method=how, settle=now or how == "card")
        self.w.add(pi, s["amount_total"], how)
        self.w.pay[pi]["on_way"] = not (now or how == "card")
        self.say("checkout.session.completed", {"id": s["id"], "object": "checkout.session"})

    def do_ach_arrives(self):
        for pi, p in self.w.pay.items():
            if p["on_way"]:
                p["on_way"] = False
                self.sim.succeed(pi)
                return self.say("payment_intent.succeeded", {"id": pi, "object": "payment_intent"})

    def charge(self, pi):
        ch = self.sim.charges[self.sim.pis[pi]["latest_charge"]]
        return {"id": ch["id"], "object": "charge", "payment_intent": pi, "amount_refunded": ch["amount_refunded"]}

    def do_refund(self, whole=False):
        can = [(k, p) for k, p in self.w.on_stripe() if self.w.left(p) > 0 and p["dispute"] != "open"]
        if can:
            pi, p = self.r.choice(can)
            cents = self.w.left(p) if whole or self.r.random() < 0.5 else self.r.randint(1, self.w.left(p))
            p["refunds"][self.sim.refund(pi, cents)] = cents
            self.say("charge.refunded", self.charge(pi))

    def do_bounce(self):
        can = [(k, p, re) for k, p in self.w.on_stripe() for re in p["refunds"]]
        if can:
            pi, p, re = self.r.choice(can)
            self.sim.bounce(re)
            del p["refunds"][re]
            self.say("refund.failed", {"id": re, "object": "refund", "payment_intent": pi})

    def do_dispute(self):
        can = [(k, p) for k, p in self.w.on_stripe() if self.w.left(p) > 0 and p["dispute"] is None]
        if can:
            pi, p = self.r.choice(can)
            p.update(dispute="open", taken=self.w.left(p))
            p["du"] = self.sim.dispute(pi, amount=p["taken"])
            self.say("charge.dispute.created", {"id": p["du"], "object": "dispute", "payment_intent": pi})

    def do_dispute_ends(self, won=None):
        for pi, p in self.w.on_stripe():
            if p["dispute"] == "open" or p["dispute"] == "lost" and self.r.random() < 0.3:
                win = p["dispute"] == "lost" or (self.r.random() < 0.5 if won is None else won)
                self.sim.close_dispute(p["du"], won=win)
                p["dispute"] = "won" if win else "lost"
                p["taken"] = 0 if win else p["taken"]
                return self.say("charge.dispute.closed", {"id": p["du"], "object": "dispute", "payment_intent": pi})

    def do_late_dispute(self):
        """The client's bank takes the whole payment, whatever was refunded before."""
        can = [(k, p) for k, p in self.w.on_stripe() if p["dispute"] is None and not p["failed"]]
        if can:
            pi, p = self.r.choice(can)
            p.update(dispute="open", taken=p["in"], du=self.sim.dispute(pi))
            self.say("charge.dispute.created", {"id": p["du"], "object": "dispute", "payment_intent": pi})

    def do_debit_fails(self):
        can = [(k, p) for k, p in self.w.on_stripe() if p["how"] == "us_bank_account" and not p["failed"]
               and p["dispute"] != "open"]
        if can:
            pi, p = self.r.choice(can)
            self.sim.fail_after_success(pi)
            p["failed"] = p["in"]
            self.say("charge.failed", {**self.charge(pi)})

    def do_repay(self, whole=False):
        """He gives back what was taken beyond a payment: Andre and the bank feed both bring the same line, in any order."""
        can = [(k, p) for k, p in self.w.on_stripe() if self.w.left(p) < 0 and p["dispute"] != "open"]
        booked = {(rc.get("stripe") or {}).get("payment_intent"): rc["receipt_id"] for rc in self.hr.svc.db["receipts"].values()}
        if not can or can[0][0] not in booked:
            return
        pi, p = can[0]
        cents = -self.w.left(p) if whole else self.r.randint(1, -self.w.left(p))
        ref, order = f"{self.r.getrandbits(256):064x}", ["hand", "feed"]
        self.r.shuffle(order)
        status(self.hr, self.iid)                                               # Finance has read what happened to it
        for who in order:
            if who == "hand":
                assert settle(self.hr, booked[pi], "in", usd(cents), bank=ref).status_code in (200, 201)
            else:
                self.hr.ok(self.hr.post("/fin/v1/bank/events", {"request_id": rid(), "lines": [{
                    "txn_ref_sha256": ref, "entity": "zbm", "account": "1010", "direction": "credit", "amount": usd(cents),
                    "value_date": "2026-10-02"}]}, caller="bank_feed"))
        p["repaid"] += cents

    def do_wire(self):
        cents = self.r.choice((CENTS, CENTS, CENTS - 1, CENTS + 100, 20000))
        self.hr.receive("zbm", "1010", usd(cents), self.iid)
        rct = [k for k, v in self.hr.svc.db["receipts"].items() if not v.get("stripe") and k not in self.w.pay][0]
        self.w.add(rct, cents, "wire")

    def do_bank_out(self, whole=False):
        can = [(k, p) for k, p in self.w.pay.items() if p["how"] == "wire" and self.w.left(p) > 0]
        if can:
            rct, p = self.r.choice(can)
            left = self.w.left(p)
            ref = f"{self.r.getrandbits(256):064x}"
            if left == p["in"] and self.r.random() < 0.5:
                self.hr.ok(self.hr.post(f"/fin/v1/receipts/{rct}/return", {
                    "request_id": rid(), "return_ref_sha256": ref, "return_code": "R10", "value_date": "2026-10-05"},
                    andre=ANDRE_TOKEN))
            else:
                left = left if whole else self.r.randint(1, left)
                self.hr.ok(settle(self.hr, rct, "out", usd(left), bank=ref), 201)
            p["back"] += left

    def do_hand_dispute(self):
        if self.w.hand_open:
            did, outcome = self.w.hand_open.pop(), self.r.choice(("won", "lost"))
            for more in ({"outcome": outcome}, *([{"outcome": "settled", "reason": "agreed with him in writing"}]
                                                 if outcome == "lost" else [])):
                self.hr.ok(self.hr.post(f"/fin/v1/disputes/{did}/outcome", {"request_id": rid(), **more}, andre=ANDRE_TOKEN))
        elif self.r.random() < 0.4:
            self.w.hand_open.append(self.hr.ok(self.hr.post("/fin/v1/disputes", {
                "request_id": rid(), "kind": "invoice_dispute", "invoice_id": self.iid, "amount": "10.00"},
                andre=ANDRE_TOKEN), 201)["dispute"]["dispute_id"])

    # --- how Finance hears of it -------------------------------------------------------------------------------------

    def do_event(self, sure=False):
        if not self.queue:
            return
        typ, obj = self.queue.pop(self.r.randrange(len(self.queue)))
        fate = "read" if sure else self.r.choice(("read",) * 6 + ("lost", "stripe", "ledger", "killed"))
        self.log[-1] += f" {typ} {fate}"
        if fate == "lost":
            return
        if fate == "stripe":
            self.sim.fail_next = [self.r.choice((404, 429, 500))] * self.r.randint(1, 6)
        if fate == "ledger":
            self.hr.ledger.fail_all = True
        if fate == "killed":
            return self.killed(typ, obj)
        r = send(self.hr, typ, obj)
        self.sim.fail_next, self.hr.ledger.fail_all = [], False
        self.log[-1] += f" {r.status_code}"
        if r.status_code == 503:                                                # Stripe sends it again
            self.queue.append((typ, obj))

    def killed(self, typ, obj):
        """The process dies right after one of its writes. (Between the ledger's record and the line on disk Finance
        refuses to start until Andre reconciles: its own tests, test_reconcile_anchor.)"""
        svc, n = self.hr.svc, [self.r.randint(0, 4)]
        real = svc.log.append_prepared

        def append(rec, line):
            out = real(rec, line)
            n[0] -= 1
            if n[0] < 0:
                raise Killed
            return out
        svc.log.append_prepared = append
        try:
            send(self.hr, typ, obj)
        except Killed:
            self.log[-1] += " died"
            self.queue.append((typ, obj))
        self.restart()

    def restart(self):
        self.hr.svc.close()
        self.hr = durable(self.tmp, self.keys, self.hr)

    do_restart = restart

    def do_card_switch(self):
        self.hr.svc.cfg.card_prepayments = not self.hr.svc.cfg.card_prepayments

    def do_time(self):
        self.hr.clock.advance(hours=self.r.choice((1, 1, 6, 25)))
        for s in self.sim.sessions.values():
            if s["status"] == "open" and s["expires_at"] <= self.hr.clock.now().timestamp():
                s["status"] = "expired"

    def look(self):
        odd = self.r.random() < 0.15
        if odd:
            self.sim.fail_next = [self.r.choice((404, 429, 500))] * self.r.randint(1, 4)
        r = self.hr.post(f"/fin/v1/invoices/{self.iid}/audit-status", {}, caller="audit_desk")
        self.sim.fail_next = []
        assert r.status_code in (200, 503), r.text
        if r.status_code == 200:
            s = r.json()
            self.log[-1] += f" -> {s['state']} {s['here']} {s['deliver_ok']}"
            if s["deliver_ok"]:
                assert (self.w.here, self.w.open) == (CENTS, False), "a false yes"
            assert not s["settled"], "money moved days ago, not months"

    # --- the walk ----------------------------------------------------------------------------------------------------

    ACTS = (("event", 9), ("pay", 5), ("page", 3), ("refund", 3), ("bounce", 2), ("dispute", 2), ("dispute_ends", 2),
            ("wire", 1), ("bank_out", 1), ("hand_dispute", 1), ("card_switch", 1), ("restart", 1), ("time", 2),
            ("ach_arrives", 2))

    def step(self, name):
        self.log.append(name)
        getattr(self, f"do_{name}")()
        self.look()

    def settled(self):
        """Every payment page is over and Stripe answers: Finance says what the world holds."""
        self.do_ach_arrives()
        self.do_ach_arrives()
        self.hr.clock.advance(hours=25)
        self.do_time()
        s = status(self.hr, self.iid)
        w, svc = self.w, self.hr.svc
        assert Decimal(s["here"]) == Decimal(w.here) / 100, (s, w.pay)
        assert svc.bal("1060", entity="zbm") == Decimal(self.sim.balance_cents()) / 100, s
        assert svc.bal("1010", entity="zbm") == Decimal(w.in_bank()) / 100, s
        assert s["unclear"] == (["MORE_WENT_BACK_THAN_CAME"] if w.here < 0 else []) and s["stripe"] in ("ok", "not_needed") and (s["dispute"] == "open") == w.open, (s, w.pay)
        if w.here < 0:
            assert s["state"] == "unclear" and not s["deliver_ok"], s
        elif w.open:
            assert s["state"] == "disputed", s
        elif w.here != CENTS:
            assert not s["deliver_ok"] and s["state"] in (("part", "extra") if w.here else ("gone", "none")), (s, w.pay)
        return s

    def run(self):
        names, weights = zip(*self.ACTS)
        for _ in range(STEPS):
            self.step(self.r.choices(names, weights)[0])
        s = self.settled()
        # from wherever it stopped: he gets everything back, and pays once on a page Andre makes
        self.log.append(f"way out from {s['state']}")
        while self.w.hand_open:
            self.do_hand_dispute()
        while any(p["dispute"] == "open" for p in self.w.pay.values()):
            self.do_dispute_ends(won=False)
        while any(self.w.left(p) > 0 for _, p in self.w.on_stripe()):
            self.do_refund(whole=True)
        while any(self.w.left(p) > 0 and p["how"] == "wire" for p in self.w.pay.values()):
            self.do_bank_out(whole=True)
        while any(self.w.left(p) < 0 for p in self.w.pay.values()):
            self.settled()
            self.do_repay(whole=True)
        assert self.settled()["state"] in ("gone", "none")
        self.do_pay() if self.hr.ok(page(self.hr, self.iid, andre=ANDRE_TOKEN)) else None
        self.do_ach_arrives()
        self.queue = self.queue[-1:]
        self.do_event(sure=True)
        s = self.settled()
        assert s["deliver_ok"] is True and s["state"] == "here", s


@pytest.mark.parametrize("seed", SEEDS)
def test_walk(tmp_path, keys, seed):  # noqa: F811
    walk = Walk(tmp_path, keys, seed)
    try:
        walk.run()
    except BaseException:
        print("\n".join(walk.log))
        raise
    finally:
        walk.hr.svc.close()
