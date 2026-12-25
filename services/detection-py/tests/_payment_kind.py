"""How the failed-payment tests read a finding since Dec 24 2026 (zbm_schema/money_moved.py: no figure on money that
never moved). The check still decides which attempt stands for a purchase and what is known about it; that is now in
the methodology id alone, so the tests read it there:

  open     fp_auth_uncaptured: can still be captured, nothing says it is already paid (was: an OBSERVED figure)
  lowered  fp_auth_maybe_paid / fp_auth_maybe_same_cart: may already be paid, or be another's cart (was: ESTIMATED)
  none     every other method (was: no figure)
"""

from __future__ import annotations

KINDS = {"fp_auth_uncaptured": "open", "fp_auth_maybe_paid": "lowered", "fp_auth_maybe_same_cart": "lowered"}


def _get(f, name):
    return f[name] if isinstance(f, dict) else getattr(f, name)


def kind(f) -> str:
    """The finding's kind; asserts on the way that it carries no dollar figure, in no field and no sentence."""
    assert _get(f, "recoverable_value") is None
    assert str(getattr(_get(f, "evidence_class"), "value", _get(f, "evidence_class"))) == "UNKNOWN"
    assert "$" not in _get(f, "cause_description") + _get(f, "methodology")
    return KINDS.get(_get(f, "methodology_id"), "none")


def no_figure_in(row: dict) -> bool:
    """The report row of the check holds no figure in any column."""
    return all(row[k] is None for k in ("observed_usd_in_window", "estimated_usd_in_window", "modeled_usd_in_window"))
