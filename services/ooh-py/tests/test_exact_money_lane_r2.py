"""Exact money in OOH cash exposure, round 2 (money lane, Dec 11 2026; red team money-a24ca9d, MQ-2). Rules first.

Rules pinned here:
  R1 every OOH money sum and difference runs under policy.MONEY_CONTEXT, never the caller's ambient context:
     exposure() gives the same figures whatever context is current (probe p34_mq2: prec 10 used to lose $12.35
     and flip funding_state CLEARED_FULL -> PARTIAL).
  R2 the class, statically: in svc_campaigns.py no builtin sum() and no +/- on money exists outside the policy
     helpers (P.total / P.plus / P.minus), which run under MONEY_CONTEXT.
Fake data only.
"""

from __future__ import annotations

import ast
import decimal
import random
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

import policy as P
from svc_campaigns import CampaignsMixin

SRC = Path(__file__).resolve().parents[1] / "src"


@contextmanager
def hostile_decimal_context(prec: int = 5):
    with decimal.localcontext() as ctx:
        ctx.prec = prec
        ctx.rounding = decimal.ROUND_FLOOR
        ctx.traps[decimal.FloatOperation] = True
        yield ctx


class FakeSvc:
    def __init__(self, auths: dict | None = None):
        self.authorizations = auths or {}


def _campaign(funds: list, approved: str | None, auth_ids: list) -> dict:
    return {"funds": [{"amount": a, "source": "ANDRE_GATE"} for a in funds],
            "client_approval": {"amount": approved} if approved else None, "authorization_ids": auth_ids}


def test_mq2_exposure_is_exact_under_a_lowered_ambient_precision():
    c = _campaign(["123456789012.34", "0.01"], "123456789012.35", [])
    exact = CampaignsMixin.exposure(FakeSvc(), c)
    assert exact["client_funds_received"] == "123456789012.35" and exact["funding_state"] == "CLEARED_FULL"
    for prec in (3, 5, 10):
        with hostile_decimal_context(prec):
            assert CampaignsMixin.exposure(FakeSvc(), c) == exact


def test_property_exposure_never_depends_on_the_ambient_context():
    rng = random.Random(20261211)

    def amt() -> str:
        c = rng.randint(1, 10 ** rng.randint(1, 15))
        return f"{c // 100}.{c % 100:02d}"

    for _ in range(300):
        auths = {f"a{i}": {"authorized_amount": amt(), "submission_state": rng.choice(sorted(P.SUBMISSION_OPEN)),
                           "status": rng.choice(["AUTHORIZED", "SUBMITTED"])} for i in range(rng.randint(0, 4))}
        funds = [amt() for _ in range(rng.randint(0, 5))]
        c = _campaign(funds, amt() if rng.random() < 0.8 else None, sorted(auths))
        exact = CampaignsMixin.exposure(FakeSvc(auths), c)
        want = sum((Decimal(f) for f in funds), Decimal(0))                     # default 28 digits: exact here
        assert exact["client_funds_received"] == f"{want:.2f}"
        with hostile_decimal_context(4):
            assert CampaignsMixin.exposure(FakeSvc(auths), c) == exact


def test_exposure_figures_are_the_hand_computed_values():
    """Fixed values (not a self-comparison): which authorizations count as vendor commitment and as authorized-but-not-
    submitted, and when funding is NONE / PARTIAL / CLEARED_FULL."""
    auths = {
        "a1": {"authorized_amount": "100.00", "submission_state": "ACCEPTED", "status": "SUBMITTED"},
        "a2": {"authorized_amount": "20.00", "submission_state": "NOT_SUBMITTED", "status": "AUTHORIZED"},
        "a3": {"authorized_amount": "3.00", "submission_state": "NOT_SUBMITTED", "status": "SUBMITTED"},
        "a4": {"authorized_amount": "0.40", "submission_state": "ACCEPTED", "status": "AUTHORIZED"},
        "a5": {"authorized_amount": "0.05", "submission_state": "SUBMISSION_UNKNOWN", "status": "AUTHORIZED"},
    }
    c = _campaign(["500.00", "0.01"], "1000.00", sorted(auths))
    x = CampaignsMixin.exposure(FakeSvc(auths), c)
    assert x["client_funds_received"] == "500.01" and x["funding_state"] == "PARTIAL"
    assert x["vendor_commitment"] == "100.45"                 # a1 + a4 + a5 (submission open)
    assert x["authorized_not_submitted"] == "20.00"           # a2 only: AUTHORIZED and NOT_SUBMITTED
    assert x["client_funds_available"] == "379.56"            # 500.01 - 100.45 - 0 - 20.00
    assert x["unsecured_exposure"] == "0.00" and x["approved_client_commitment"] == "1000.00"
    none = CampaignsMixin.exposure(FakeSvc(), _campaign([], "1000.00", []))
    assert none["funding_state"] == "NONE" and none["client_funds_received"] == "0.00"
    one_cent = CampaignsMixin.exposure(FakeSvc(), _campaign(["0.01"], "1000.00", []))
    assert one_cent["funding_state"] == "PARTIAL"
    one_dollar = CampaignsMixin.exposure(FakeSvc(), _campaign(["1.00"], "1.00", []))
    assert one_dollar["funding_state"] == "CLEARED_FULL"
    short = CampaignsMixin.exposure(FakeSvc(auths), _campaign(["50.00"], "40.00", sorted(auths)))
    assert short["unsecured_exposure"] == "50.45"            # 100.45 committed - 50.00 received


def test_policy_helpers_are_exact_and_context_free():
    big = [Decimal("999999999999999.99"), Decimal("0.01"), Decimal("123456789012.34")]
    with hostile_decimal_context(3):
        assert P.total(big) == Decimal("1000123456789012.34")
        assert P.total([]) == Decimal(0)
        assert P.plus(Decimal("123456789012.34"), Decimal("0.01")) == Decimal("123456789012.35")
        assert P.minus(Decimal("123456789012.35"), Decimal("0.01"), Decimal("12.34")) == Decimal("123456789000.00")
        assert P.minus(Decimal("1.00")) == Decimal("1.00")


# ---- R2: the class, statically ---------------------------------------------------------------------------------------

MONEY_HELPERS = {"total", "plus", "minus", "apply_markup"}


def _is_money_expr(e: ast.AST, money_names: set) -> bool:
    """The expression reads money: it contains Decimal(...), a policy money helper call, or a name bound to one."""
    for n in ast.walk(e):
        if isinstance(n, ast.Call):
            f = n.func
            if getattr(f, "id", None) == "Decimal" or (isinstance(f, ast.Attribute) and f.attr in MONEY_HELPERS):
                return True
        if isinstance(n, ast.Name) and n.id in money_names:
            return True
    return False


def money_arithmetic_outside_helpers(source: str) -> list[str]:
    """Builtin sum() calls, and +/- with a money operand (Decimal(...), a money helper, or a name assigned from
    either in the same function), anywhere in the given source."""
    tree = ast.parse(source)
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        money_names: set = set()
        for _ in range(3):                                # names bound from money, transitively (short chains)
            for n in ast.walk(fn):
                if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and n.value is not None \
                        and _is_money_expr(n.value, money_names):
                    targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                    money_names |= {t.id for t in targets if isinstance(t, ast.Name)}
        for n in ast.walk(fn):
            if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "sum":
                found.append(f"{fn.name}:{n.lineno} sum()")
            elif isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)) and (
                    _is_money_expr(n.left, money_names) or _is_money_expr(n.right, money_names)):
                found.append(f"{fn.name}:{n.lineno} {type(n.op).__name__}")
            elif isinstance(n, ast.AugAssign) and isinstance(n.op, (ast.Add, ast.Sub)) and (
                    _is_money_expr(n.target, money_names) or _is_money_expr(n.value, money_names)):
                found.append(f"{fn.name}:{n.lineno} {type(n.op).__name__}=")
    return found


def test_svc_campaigns_has_no_money_arithmetic_outside_the_policy_helpers():
    assert money_arithmetic_outside_helpers((SRC / "svc_campaigns.py").read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("planted", [
    "def f(c):\n    return sum((Decimal(x) for x in c), Decimal(0))\n",
    "def f(a, b):\n    return Decimal(a) - Decimal(b)\n",
    "def f(a, b):\n    x = Decimal(a)\n    x += b\n    return x\n",
    "def f(c, b):\n    x = P.total(c)\n    y = x\n    return y - b\n",
    "def f(a):\n    return P.plus(a, a) + 1\n",
])
def test_the_static_rule_fails_on_each_planted_ambient_sum(planted):
    assert money_arithmetic_outside_helpers(planted)


def test_the_static_rule_ignores_non_money_arithmetic():
    assert money_arithmetic_outside_helpers(
        "def f(rails, m, now, d):\n    x = Decimal(m)\n    return rails - {m}, now + timedelta(days=d), x\n") == []


def test_the_static_rule_passes_helper_calls():
    assert money_arithmetic_outside_helpers(
        "def f(c):\n    return P.minus(P.total(Decimal(x) for x in c), Decimal(1))\n") == []


def test_a_purchase_funded_to_the_exact_cent_is_authorized(h):
    """Gate boundary: at markup 0 the client's funds equal the order's cost exactly (others + amount == received).
    That purchase is 100% prepaid and must be authorized, never refused as FUNDS_INSUFFICIENT (mutant R077)."""
    h.tenant("acme")
    ctx = h.to_proposal_sent(amount="4999.99", markup="0.00")
    assert ctx["sell"] == "4999.99"
    h.ok(h.approve(ctx))
    c = h.ok(h.funds(ctx, ctx["sell"]))
    assert c["state"] == "FUNDS_VERIFIED"
    ctx.update(approval_id=c["client_approval"]["approval_id"], terms_id=c["commercial"]["terms_id"])
    a = h.ok(h.authorize(ctx), 201)
    assert a["authorization_id"]


def test_r076_the_gate_counts_every_other_open_vendor_commitment(h):
    """Gate rule (round 3, red team R076, class C8): the submit-time funds gate adds every OTHER open commitment on
    the campaign to this order's amount. Funded 6000.00, this order 5000.00, another ACCEPTED order 1500.00:
    6500.00 > 6000.00 received, so the submit is refused FUNDS_INSUFFICIENT. The other order is injected into the
    in-memory records (as in probe p70); the API path to it is noted in the round-3 report."""
    h.tenant("acme")
    ctx = h.authorized()
    svc = h.svc
    c = svc.campaigns[ctx["cid"]]
    assert svc.exposure(c)["client_funds_received"] == "6000.00"
    other = dict(svc.authorizations[ctx["aid"]])
    other.update(authorization_id="auth-other-r076", authorized_amount="1500.00", submission_state="ACCEPTED",
                 status="AUTHORIZED", exact_quote_refs=[], inventory_ids=[])
    svc.authorizations[other["authorization_id"]] = other
    c["authorization_ids"].append(other["authorization_id"])
    h.refused(h.submit(ctx), 409, "FUNDS_INSUFFICIENT")
    assert svc.authorizations[ctx["aid"]]["submission_state"] not in P.SUBMISSION_OPEN


def test_x075_reconfirmation_at_exactly_the_approved_amount_is_accepted(h):
    """Reconfirm boundary (round 3, red team X075): cleared funds minus vendor commitment EQUAL to the approved amount
    cover it in full; the campaign moves to FUNDS_VERIFIED, never FUNDS_INSUFFICIENT."""
    from helpers import rid
    h.tenant("acme")
    ctx = h.funded()
    for to, andre in (("CHANGE_REQUESTED", True), ("PLAN_DRAFTED", False), ("PLAN_APPROVED", True),
                      ("AVAILS_REQUESTED", False), ("QUOTES_VALIDATED", False), ("PROPOSAL_SENT", True)):
        h.ok(h.go("acme", ctx["cid"], to, andre=andre))
    h.ok(h.approve(ctx))
    c = h.view("acme", ctx["cid"])
    x = h.svc.exposure(h.svc.campaigns[ctx["cid"]])
    assert x["client_funds_received"] == ctx["sell"] == c["client_approval"]["amount"] == "6000.00"
    assert Decimal(x["vendor_commitment"]) == 0
    c = h.ok(h.post(f"/tenants/acme/campaigns/{ctx['cid']}/funds-reconfirmations",
                    {"request_id": rid(), "expected_version": c["version"], "approved_amount": ctx["sell"],
                     "currency": "USD"}, andre=True))
    assert c["state"] == "FUNDS_VERIFIED"
    assert c["history"][-1]["reason"] == "CLEARED_FUNDS_RECONFIRMED"
