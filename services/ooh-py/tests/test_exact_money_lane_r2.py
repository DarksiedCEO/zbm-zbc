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
