"""P31: a question about one invoice looks only at what is about it. The index says what a walk through all records says, whatever
was put in which order; and neither the hourly job's judgement of a page nor a status walks through all receipts."""

from __future__ import annotations

import copy
import random

import pytest

import svc_stripe
from db_index import KEYS, Indexed
from test_audit_desk_requests import issued, pay_page
from test_audit_desk_status import paid
from test_marks_and_claims import job
from test_redteam_round2 import is_ok
from test_redteam_round2 import st  # noqa: F401  (a fixture)
from test_stripe_incoming import keys  # noqa: F401  (a fixture)


def record(r: random.Random) -> dict:
    a = [None, *"abcdef"]

    def x():
        return r.choice(a)
    return {"invoice_id": x(), "reference_token": x(), "belongs_to": x(), "bank_txn_ref_sha256": x(), "payment_intent": x(),
            "stripe": r.choice([None, {"payment_intent": x(), "names_invoice_id": x(), "charge": x(), "balance_txn": x(),
                                       "refund_txns": [x(), x()]}]),
            "held_compliance": r.choice([None, {"attributed_invoice_id": x()}]),
            r.choice(["returned", "return"]): r.choice([None, {"failure_txn": x(), "return_ref_sha256": x()}])}


@pytest.mark.parametrize("seed", range(20))
@pytest.mark.parametrize("coll", KEYS)
def test_the_index_says_what_a_walk_through_all_says(coll, seed):
    r, put, ix = random.Random(seed), {}, Indexed(KEYS[coll])
    for n in range(60):
        k, rec = f"k{r.randrange(25)}", record(r)
        put[k] = ix[k] = rec
        staged = {f"k{r.randrange(35)}": record(r) for _ in range(r.randrange(4))}
        kinds = sorted({kind for rec in put.values() for kind, _ in KEYS[coll](rec)})
        asked = [(r.choice(kinds or ["invoice"]), r.choice("abcdef")) for _ in range(r.randrange(3))]
        for more in ({}, staged):
            walk = [rec for rec in {**put, **more}.values() if set(asked) & set(KEYS[coll](rec))]
            assert ix.about(asked, more or None) == walk
    assert ix == put and copy.deepcopy(ix).about([("invoice", "a")]) == ix.about([("invoice", "a")])
    for forbidden in (lambda: ix.pop("k1"), lambda: ix.update(put), lambda: ix.clear(), lambda: ix.setdefault("k1", {})):
        with pytest.raises(TypeError):
            forbidden()


class NoWalk(Indexed):
    def walk(self, *_):
        raise AssertionError("a walk through all receipts")
    values = items = keys = __iter__ = walk


def test_judging_a_page_and_asking_a_status_never_walk_through_all_receipts(st):  # noqa: F811
    iid, _, _ = paid(st)
    st.svc.db["receipts"].__class__ = NoWalk
    assert st.svc._page_refusal(iid)
    is_ok(st, iid)
    st.svc._job_close_pages("t", set())


@pytest.mark.parametrize("at_once", [1, 2, 20])
def test_the_job_judges_every_page_however_few_at_a_time(st, monkeypatch, at_once):  # noqa: F811
    monkeypatch.setattr(svc_stripe, "JUDGED_AT_ONCE", at_once)
    iid = issued(st)
    sid = pay_page(st, iid)["checkout"]["session_id"]
    db, holds = st.svc.db, []
    for n in range(4):                                                          # pages of invoices that are over
        db["stripe_sessions"][f"cs_x{n}"] = {**db["stripe_sessions"][sid], "session_id": f"cs_x{n}", "invoice_id": f"gone{n}"}
        st.sim.sessions[f"cs_x{n}"] = {**st.sim.sessions[sid], "id": f"cs_x{n}"}
    real = st.svc._page_is_over
    monkeypatch.setattr(st.svc, "_page_is_over", lambda s, r: holds.append(s) or real(s, r))
    job(st)
    assert sorted(holds) == sorted([sid, *(f"cs_x{n}" for n in range(4))])
    assert {s: st.sim.sessions[s]["status"] for s in holds} == {sid: "open", **{f"cs_x{n}": "expired" for n in range(4)}}
