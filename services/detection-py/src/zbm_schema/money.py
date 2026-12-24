"""
Exact money for Revenue Recovery (README gap #6, fixed Sep 24 2026).

Every dollar figure in detection-py is a `decimal.Decimal` quantized to
cents with ROUND_HALF_UP at the point it is created or computed — never a
binary float. On the wire (JSON) money is a string with exactly two
decimal places and at most 15 integer digits, matching
`^(0|[1-9][0-9]{0,14})\\.[0-9]{2}$` (build contract section 1, bounded by
docs/adr/0003-money-decimal-and-ledger-events.md section 1a).

Magnitude bound (fix wave 1, F14): every money amount is < 10^15 dollars,
i.e. at most MAX_MONEY = 999999999999999.99. Before the bound, a value like
"1" + "0"*30 + ".00" made `quantize` raise decimal.InvalidOperation (the
default context holds 28 significant digits), which pydantic does not turn
into a validation error, so the request died with 500.

Explicit context: every Decimal operation on money runs under
MONEY_CONTEXT (via `money_context()`), never the ambient thread context,
so no caller or library that changes `decimal.getcontext()` can make money
arithmetic round or raise. Why its precision (50) is enough for every
value the contract admits:
  - an amount has at most 17 significant digits (15 integer + 2 fraction);
  - a sum or difference of in-range amounts has at most 18;
  - a line product unit_price * quantity only exists for orders whose
    subtotal was already checked, in exact integer cents, to be <= MAX_MONEY
    (Order validator), so it has at most 17;
  - percent_of multiplies an amount (17 digits) by a percentage that comes
    from a float's shortest repr (at most 17 significant digits): at most 34
    digits, then an exact division by 100.
All of these fit in 50 digits exactly, so the only rounding that ever
happens is the deliberate ROUND_HALF_UP quantize to cents.

Input rules (`to_money`):
  - `str`: ONLY the canonical wire form (same verdicts as orchestrator-go,
    the dashboard and the ledger — see fixtures/money_vectors.json). No
    rounding of strings: "12.3", "12.345", "012.30", "1.00\\n" are rejected.
  - `Decimal` and `int` are accepted and quantized half-up to cents.
  - `float` is accepted ONLY by converting through `str(value)` first —
    never `Decimal(float)` — so a fixture JSON number like 49.99 becomes
    exactly Decimal("49.99"), not 49.99000000000000198951966012828052043914794921875.
  - `bool`, NaN, +/-Infinity, exponent notation, negatives and anything
    >= 10^15 (after rounding to cents) are rejected with ValueError.
  - When a model is validated from JSON text (`model_validate_json`, which
    is how the HTTP API parses every request body), a JSON number is
    rejected outright: money on the wire is a string (contract section 1),
    exactly as orchestrator-go and the ledger already enforce.
"""

from __future__ import annotations

import json  # noqa: F401  (kept: tests patch zm.json.loads to prove the body is never re-parsed)
import math
import re
from array import array
from contextlib import contextmanager
from decimal import (
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Annotated, Any, Iterator

from pydantic import BeforeValidator, Field, PlainSerializer, ValidationInfo
from pydantic_core import from_json

CENT = Decimal("0.01")
HUNDRED = Decimal(100)

# Contract bound (ADR 0003 section 1a): amounts are < 10^15 dollars.
MAX_MONEY_INTEGER_DIGITS = 15
MAX_MONEY = Decimal("999999999999999.99")
_LIMIT = Decimal(10) ** MAX_MONEY_INTEGER_DIGITS  # first value that is out of range

# The one context every money operation runs under (see module docstring
# for why 50 digits are always enough). Signals that would mean a bug —
# invalid operation, division by zero, overflow — raise instead of
# producing NaN/Infinity.
MONEY_CONTEXT = Context(
    prec=50,
    rounding=ROUND_HALF_UP,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


@contextmanager
def money_context() -> Iterator[Context]:
    """Run a block of money arithmetic under MONEY_CONTEXT."""
    with localcontext(MONEY_CONTEXT) as ctx:
        yield ctx


# Float input only: str(float) of a finite float in range, e.g. "49.99".
# fullmatch + re.ASCII: no trailing newline, no non-ASCII digits.
_FLOAT_TEXT = re.compile(r"-?[0-9]+(\.[0-9]+)?", re.ASCII)

# The canonical wire form (contract section 1 + the section 1a bound).
# Negative values never go on the wire: every serialized money field is
# constrained ge=0 or gt=0. Always use WIRE_PATTERN.fullmatch — with
# re.match, "$" would also match before a trailing "\n".
WIRE_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,14})\.[0-9]{2}$", re.ASCII)
_MAX_WIRE_LENGTH = MAX_MONEY_INTEGER_DIGITS + 3


class MoneyRangeError(ValueError):
    """A money value outside [0, MAX_MONEY] (or, for signed intermediate
    values, outside (-10^15, 10^15))."""


def _preview(value: Any) -> str:
    """A short, safe description of a rejected value for error messages
    (never repr() an arbitrarily large int or string in full)."""
    if isinstance(value, str):
        return repr(value[:32]) + ("..." if len(value) > 32 else "")
    if isinstance(value, int) and not isinstance(value, bool):
        return repr(value) if abs(value) < 10**20 else "a very large integer"
    if isinstance(value, float) and math.isfinite(value) and abs(value) < 1e20:
        return repr(value)
    if isinstance(value, Decimal) and value.is_finite() and value.adjusted() < 20:
        return repr(value)
    return f"a {type(value).__name__}"


def quantize_money(value: Decimal) -> Decimal:
    """Round an exact Decimal to cents, half-up. The one rounding rule.

    Accepts signed values (e.g. ContractTerm.drift_usd) but only within
    (-10^15, 10^15) after rounding; anything else raises MoneyRangeError
    (a ValueError) — never decimal.InvalidOperation.
    """
    if not isinstance(value, Decimal):
        raise ValueError(f"quantize_money needs a Decimal, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError("money must be a finite number (NaN/Infinity rejected)")
    with money_context():
        # Exact comparison (no precision involved) before quantize, so an
        # out-of-range value can never reach an operation that would trap.
        if value.copy_abs() >= _LIMIT:
            raise MoneyRangeError(
                f"money must be less than 10^{MAX_MONEY_INTEGER_DIGITS} dollars (max {MAX_MONEY})"
            )
        q = value.quantize(CENT)
        if q.copy_abs() > MAX_MONEY:  # e.g. 999999999999999.995 rounds up to 10^15
            raise MoneyRangeError(
                f"money must be less than 10^{MAX_MONEY_INTEGER_DIGITS} dollars (max {MAX_MONEY})"
            )
    # Never produce a signed zero: Decimal("-0.001") quantizes to
    # Decimal("-0.00"), which compares >= 0 yet would serialize as "-0.00",
    # violating the wire pattern.
    return q.copy_abs() if q.is_zero() else q


def to_money(value: Any) -> Decimal:
    """Convert an accepted input to a cent-quantized Decimal, or raise ValueError."""
    if isinstance(value, bool):  # bool is an int subclass — never money
        raise ValueError("money must be a number or decimal string, not a boolean")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)  # exact for any int; no context involved
    elif isinstance(value, float):
        # The only permitted float path: through its shortest repr string.
        text = str(value)
        if not _FLOAT_TEXT.fullmatch(text):
            raise ValueError(f"money float {text!r} is not a finite plain decimal in range")
        d = Decimal(text)
    elif isinstance(value, str):
        if len(value) > _MAX_WIRE_LENGTH or not WIRE_PATTERN.fullmatch(value):
            raise ValueError(
                f"money string {_preview(value)} is not a canonical two-decimal amount like '12.30' "
                f"(must match {WIRE_PATTERN.pattern}, max {MAX_MONEY})"
            )
        d = Decimal(value)
    else:
        raise ValueError(f"money must be Decimal, int, str or float, got {type(value).__name__}")
    if not d.is_finite():
        raise ValueError("money must be a finite number (NaN/Infinity rejected)")
    if d.is_signed():
        # Every money field on the wire is non-negative (contract section 1);
        # a negative input — including "-0.00" / "-0.001" — is rejected
        # outright rather than silently clamped. Signed intermediate values
        # (e.g. ContractTerm.drift_usd) go through quantize_money, not here.
        raise ValueError(f"money must not be negative, got {_preview(value)}")
    return quantize_money(d)


def _validate_money(value: Any, info: ValidationInfo) -> Decimal:
    # JSON text input (model_validate_json — every HTTP request body): money
    # must be a JSON string. A JSON number arrives here as int/float and is
    # rejected, so "12.345" sent as a number is not silently rounded.
    if info.mode == "json" and not isinstance(value, str):
        raise ValueError(
            f"money must be a JSON string like \"12.30\", got a JSON {type(value).__name__}"
        )
    return to_money(value)


def format_money(value: Decimal) -> str:
    """Canonical two-decimal text, e.g. Decimal('12.3') -> '12.30'.

    Used both for JSON serialization and for every dollar figure written
    into a client-facing explanation, so the Hallucination Agent compares
    like with like (see safety/hallucination_check.py).
    """
    return f"{quantize_money(value):f}"


def percent_of(amount: Decimal, percent: float | int | Decimal) -> Decimal:
    """`percent`% of a money amount, exact, quantized half-up to cents.

    `percent` may be a non-money float (e.g. DiscountApplication.percent_off);
    it is converted through str() so 15.0 is exactly 15 and 12.5 exactly 12.5.
    """
    if isinstance(percent, bool):
        raise ValueError("percent must be numeric")
    if isinstance(percent, float):
        pct = Decimal(str(percent))
    else:
        pct = Decimal(percent)
    if not pct.is_finite():
        raise ValueError("percent must be finite")
    with money_context():
        return quantize_money(amount * pct / HUNDRED)


# ---------------------------------------------------------------------------
# Exact rates on the wire (money lane r2, MQ-1). A percentage rate (e.g.
# DiscountApplication.percent_off) is a JSON number, and every JSON parser
# here (pydantic's included, even for a Decimal field) decodes it to a binary
# double before any validator sees it. A rate written with more digits than a
# double holds was silently cut ("49.9999999999999999" kept as 50.0, so
# percent_of(0.05) gave 0.03 instead of 0.02). The cut is only visible in the
# raw text, so it is checked there: a JSON number whose exact decimal value is
# not the value of the double it decodes to (its shortest repr) is refused.
# Every rate a double can carry (12.5, 33.333333333333336, 15, 1e-05) is kept
# exactly as before. Integers (JSON numbers without a fraction or exponent)
# are not checked: pydantic keeps them exact in int fields. A rate sent as a
# JSON string is refused by the field itself (ExactRate, strict).
# ---------------------------------------------------------------------------

# One single-pass scanner (money lane round 5, redesign after rt-siphon p87; Falcon "redesign rule": two C3 rounds
# in a row). The raw body (str or bytes) is read once, left to right, by ONE compiled regex run with finditer. Each
# match skips, in C, a possessive run of tokens that can never be cut:
#   - a JSON string (escapes consume the next character, so `\"` and `\\` are handled exactly as a decoder does; an
#     unterminated string runs to the end, after which nothing counts),
#   - a number that is not suspect (an integer, or a fraction with at most 15 digits and no exponent: DBL_DIG = 15,
#     so it always round-trips through a double),
#   - structure, whitespace, literals and a minus sign alone,
# and then ends with ONE of: the next SUSPECT number (a number with a fraction or exponent, and an exponent or 16+
# digits), whose start and end are kept; a malformed number (text that is not JSON only), skipped; or the end of
# the text. No match ever fails mid-text (no retry, no backtracking: every repeat is possessive), so the body is read
# once (a string with an escape, or a number that turns out suspect, twice). The scan stops after max_suspect + 1
# suspect numbers. Extra memory: 2 offsets per suspect number, at most max_suspect + 1 of them; the body
# is never copied, split, joined or decoded, and no match text is taken. No fast path, no fallback, no heuristic.
#
# Each suspect number is then checked in place from its offsets (`_exact_token`: its parts are read again with one C
# match, then leading and trailing zeros are skipped in place, at most 17 significant digits are copied, and the
# exponent is read only if it has at most _MAX_EXPONENT_DIGITS digits), so a 36 MB number costs a few C scans,
# never a 36 MB Decimal.
#
# At most `max_suspect` suspect numbers are accepted (the most a LEGAL body can hold, from the schema: every float
# and lax datetime field accepts one, while ExactInt and ExactBool refuse it; see
# api.MAX_SUSPECT_NUMBERS = request_limits.max_number_values); one more is refused (SuspectNumberLimitError, a coded
# 422) before any of them is checked.

# A number token's parts, captured by name: sign, integer digits, fraction digits, exponent digits. The trailing
# conditional makes it SUSPECT only: it needs an exponent, or a fraction ending a run of 17+ digits-or-point
# characters (16+ digits; the character before a JSON number is never a digit or a point).
_NUMBER_PARTS = r"(?P<sign>-?+)(?P<int>[0-9]++)(?:\.(?P<frac>[0-9]++))?+(?:[eE][+\-]?+(?P<exp>[0-9]++))?+"
_SUSPECT_PARTS = _NUMBER_PARTS + r"(?(exp)|(?(frac)(?<=[0-9.]{17})|(?!)))"


def _scanner(top: str) -> str:
    """The scanner's pattern text; `top` is the highest character of the alphabet (\\xff for bytes)."""
    in_string = rf"[\x00-\x21\x23-\x5b\x5d-{top}]"              # anything but " and \
    gap = rf"[\x00-\x21\x23-\x2c\x2e\x2f\x3a-{top}]"            # anything but ", - and digits
    # Each alternative starts with a literal or a class where it can, so `re` rejects it on one character; the most
    # frequent come first, and runs of simple strings or integers loop inside one alternative. Every token takes the
    # gap after it in the same step.
    skip = "|".join((
        rf'"{in_string}*+"{gap}*+(?:"{in_string}*+"{gap}*+)*+',                       # strings without escapes
        rf"[0-9][0-9]*+(?![.eE]){gap}*+(?:[0-9][0-9]*+(?![.eE]){gap}*+)*+",           # integers
        rf'"{in_string}*+(?:\\[\s\S]?+{in_string}*+)*+"?+{gap}*+',                    # any string (escapes)
        rf"-?+[0-9]{{1,15}}+\.[0-9]{{1,15}}+(?![.eE0-9])(?<![0-9.]{{17}}){gap}*+",     # a fraction, <= 15 digits
        rf"{gap}++",                                                                  # a gap
        rf"-[0-9]++(?![.eE]){gap}*+",                                                 # a negative integer
        rf"-(?![0-9]){gap}*+",                                                        # a minus sign alone
    ))
    malformed = r"-?+[0-9]++(?:\.[0-9]*+)?+(?:[eE][+\-]?+[0-9]*+)?+"
    return rf"(?:{skip})*+(?:(?P<suspect>{_SUSPECT_PARTS})|{malformed}|[\s\S]|\Z)"


_SCAN_TEXT = re.compile(_scanner(r"\U0010ffff"))
_SCAN_BYTES = re.compile(_scanner(r"\xff").encode("ascii"))

# The suspect number alone, for searching single tokens (probes and tests); same definition as the scanner's.
_SUSPECT_TEXT = re.compile(_SUSPECT_PARTS, re.ASCII)
_SUSPECT_BYTES = re.compile(_SUSPECT_PARTS.encode("ascii"))
_SUSPECT_NUMBER_TEXT, _SUSPECT_NUMBER_BYTES = _SUSPECT_TEXT, _SUSPECT_BYTES  # round-2 names (probe p61 reads them)

# Any JSON number token, read again from the offsets of a suspect number when it is checked (same groups).
_TOKEN_TEXT = re.compile(_NUMBER_PARTS, re.ASCII)
_TOKEN_BYTES = re.compile(_NUMBER_PARTS.encode("ascii"))
_NONZERO_TEXT = re.compile(r"[1-9]")
_NONZERO_BYTES = re.compile(rb"[1-9]")

# A double has at most 17 significant digits, and its decimal exponent is within about +/-343, so an exponent of
# 10 or more digits (|e| >= 10^9, beyond what any significant-digit count of a legal body can offset) can only
# mean a value a double cannot hold or a zero spelled with an absurd exponent: refused either way, before any int
# or Decimal is built from it.
_MAX_EXPONENT_DIGITS = 9
_SIGNIFICANT_DIGITS = 17

# The most suspect numbers a legal request body holds (see api.MAX_SUSPECT_NUMBERS, which is derived from the
# schema with request_limits.max_number_values and pinned equal to this by tests/test_mq1_r5_rules.py).
DEFAULT_MAX_SUSPECT_NUMBERS = 14_000


class InexactNumberError(ValueError):
    """A JSON number a binary double cannot hold exactly (it would be silently cut)."""

    code = "value_error"


class SuspectNumberLimitError(InexactNumberError):
    """More suspect JSON numbers than any legal request body holds; refused before checking any of them."""

    code = "suspect_number_limit"


def _inexact() -> InexactNumberError:
    return InexactNumberError("a JSON number has more precision or range than a binary double holds; "
                              "it would be silently changed, so it is refused")


def _exact_number(raw, m) -> float:
    """The double of the JSON number token matched by `m` (a match of _NUMBER_PARTS on `raw`), or InexactNumberError if
    the double is not exactly the token's decimal value. Bounded work and memory whatever the token's length: only
    offsets and at most _SIGNIFICANT_DIGITS digits are copied, and no Decimal or int is built from more than that.
    An absent part has the span (-1, -1), on which every search finds nothing."""
    nonzero = _NONZERO_TEXT if isinstance(raw, str) else _NONZERO_BYTES
    i1 = m.end("int")
    f0, f1 = m.span("frac")
    e0, e1 = m.span("exp")
    exponent = 0
    lead = nonzero.search(raw, e0, e1)                    # the exponent's first non-zero digit
    if lead is not None:
        if e1 - lead.start() > _MAX_EXPONENT_DIGITS:
            raise _inexact()
        exponent = int(raw[lead.start():e1])
        if raw[e0 - 1:e0] in ("-", b"-"):
            exponent = -exponent
    first = nonzero.search(raw, m.start(), i1) or nonzero.search(raw, f0, f1)
    if first is None:                                     # every digit is zero: exactly +/-0.0
        return -0.0 if m.group("sign") else 0.0
    take = _SIGNIFICANT_DIGITS
    s = first.start()
    if s < i1:                                            # the first significant digit is in the integer part
        a = min(i1, s + take)
        digits = raw[s:a]
        place = i1 - a                                    # power of ten of the last digit taken
        b = min(f1, f0 + take - (a - s))                  # no fraction: f0 = f1 = -1, so b = -1
        if b > f0:
            digits += raw[f0:b]
            place = f0 - b
        rest = ((a, i1), (b, f1))
    else:                                                 # in the fraction
        b = min(f1, s + take)
        digits = raw[s:b]
        place = f0 - b
        rest = ((b, f1),)
    if any(nonzero.search(raw, lo, hi) for lo, hi in rest):
        raise _inexact()                                  # more than 17 significant digits: no double's repr has them
    if not isinstance(digits, str):
        digits = digits.decode("ascii")
    kept = digits.rstrip("0")
    canonical = f"{'-' if m.group('sign') else ''}{kept}E{place + len(digits) - len(kept) + exponent}"
    try:                                                  # canonical has the token's exact value, in <= 17 digits
        value = float(canonical)
        exact = math.isfinite(value) and Decimal(repr(value)) == Decimal(canonical)  # both constructions are exact
    except (ArithmeticError, ValueError):                 # never expected (bounded digits and exponent): refuse
        exact = False
    if not exact:
        raise _inexact()
    return value


def _exact_token(raw, start: int, end: int) -> float:
    """The double of the JSON number token raw[start:end] (read in place), or InexactNumberError."""
    m = (_TOKEN_TEXT if isinstance(raw, str) else _TOKEN_BYTES).fullmatch(raw, start, end)
    if m is None:
        raise _inexact()
    return _exact_number(raw, m)


def _exact_json_float(token: str) -> float:
    """json.loads parse_float form of the check (probes and tests use it): the double of the JSON number `token`, or
    InexactNumberError."""
    m = _TOKEN_TEXT.fullmatch(token)
    if m is None:
        raise _inexact()
    return _exact_number(token, m)


def refuse_inexact_json_numbers(raw: Any, max_suspect: int = DEFAULT_MAX_SUSPECT_NUMBERS,
                                known_json: bool = False) -> None:
    """Raise InexactNumberError if the JSON text `raw` (str, bytes or bytearray) holds, outside strings, a number a
    double cannot hold exactly, or SuspectNumberLimitError if it holds more than `max_suspect` suspect numbers (see
    above). Text that is not JSON is left to the model's own parser (which gives its own, clearer error); pass
    known_json=True when pydantic's parser has already accepted `raw`, to skip that confirmation."""
    if isinstance(raw, str):
        scan = _SCAN_TEXT
    elif isinstance(raw, (bytes, bytearray)):
        scan = _SCAN_BYTES
    else:
        return
    starts, ends = array("q"), array("q")              # where each suspect number starts and ends, nothing else
    for m in scan.finditer(raw):
        start = m.start("suspect")
        if start >= 0:                                   # the match ended at a suspect number (it ends the match)
            starts.append(start)
            ends.append(m.end())
            if len(starts) > max_suspect:
                break
    try:
        if len(starts) > max_suspect:
            raise SuspectNumberLimitError(
                f"the body holds more than {max_suspect} numbers with a fraction or exponent and an exponent or 16+ "
                "digits, more than any valid request; refused without checking them")
        for start, end in zip(starts, ends):
            _exact_token(raw, start, end)
    except InexactNumberError:
        if not known_json:
            try:
                from_json(raw, allow_inf_nan=True)  # pydantic's own parser, as permissive as the model reads
            except ValueError:
                return                              # not JSON: the model gives its own, clearer error
        raise


# ---------------------------------------------------------------------------
# Exact helpers (Dec 11 2026, lane money-1; docs/money/exact-money-inventory.md)
#
# Integer cents are the internal summing form: two cent amounts are exactly two
# Python ints, so a sum can never drift and never depends on any Decimal
# context. The wire/storage form is unchanged (ADR 0003 section 1).
# ---------------------------------------------------------------------------

# The money contract is USD-only (every money field is *_usd). ISO 4217 code.
CURRENCY = "USD"

# Shopify's Decimal scalar as text: optional sign, 1-15 integer digits, 0-2
# fraction digits after an optional point ("10", "10.0", "10.50"). ASCII
# digits only; no whitespace, exponent, separators. A sign is only allowed so
# that "-0", "-0.0", "-0.00" can be read as zero; any other negative refuses.
# Every quantifier is bounded and fullmatch anchors at 0, so even a huge
# string is refused after at most 19 characters (no separate length check).
_DECIMAL_TEXT = re.compile(r"(-?)([0-9]{1,15})(?:\.([0-9]{1,2}))?", re.ASCII)


MAX_CENTS = 99999999999999999  # MAX_MONEY in cents


class CurrencyError(ValueError):
    """An amount in a currency other than CURRENCY (never converted, never summed)."""


def to_cents(value: Decimal) -> int:
    """Exact integer cents of a cent-quantized Decimal (signed allowed, e.g.
    a refund). Raises ValueError for anything that is not a whole number of
    cents in (-10^15, 10^15) dollars — it never rounds."""
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise ValueError(f"to_cents needs a Decimal, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError("money must be a finite number (NaN/Infinity rejected)")
    if value.copy_abs() >= _LIMIT:  # exact comparison, no context involved
        raise MoneyRangeError(f"money must be less than 10^{MAX_MONEY_INTEGER_DIGITS} dollars (max {MAX_MONEY})")
    if value.is_zero():  # 0E-100000000 and 0E+100000000 are zero: no arithmetic on the exponent at all
        return 0
    sign, digits, exponent = value.as_tuple()
    # Bounded work (money lane r2, rt-siphon): strip the coefficient's trailing zeros into the exponent first
    # (linear in the digits the caller built), so no power of ten below is ever computed from a hostile exponent.
    # Then exponent >= -2 for a whole number of cents, and the _LIMIT check above (|value| < 10^15, so
    # exponent + end <= 15) bounds 10 ** (exponent + 2) by 10^16.
    end = len(digits)
    while digits[end - 1] == 0:  # a non-zero coefficient always has a non-zero digit
        end -= 1
    exponent += len(digits) - end
    if exponent < -2:
        raise ValueError(f"{_preview(value)} is not a whole number of cents")
    cents = int("".join(map(str, digits[:end]))) * 10 ** (exponent + 2)
    return -cents if sign else cents


def from_cents(cents: int) -> Decimal:
    """Exact Decimal (two places, never a signed zero) for integer cents."""
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise ValueError(f"cents must be an int, got {type(cents).__name__}")
    if abs(cents) > MAX_CENTS:
        raise MoneyRangeError(f"money must be less than 10^{MAX_MONEY_INTEGER_DIGITS} dollars (max {MAX_MONEY})")
    # Decimal((sign, digits, exponent)) is exact and context-free.
    return Decimal((1 if cents < 0 else 0, tuple(int(c) for c in str(abs(cents))), -2))


def sum_money(values) -> Decimal:
    """Exact sum of cent amounts, computed in integer cents. Signed values
    (refunds) are allowed; the result must stay in (-10^15, 10^15)."""
    return from_cents(sum(to_cents(v) for v in values))


def parse_decimal_amount(text: Any, currency: Any) -> Decimal:
    """A platform's decimal amount text (Shopify MoneyV2.amount: "10", "10.0",
    "10.50") in `currency`, as a cent Decimal — exactly, never through float.

    Refused (ValueError): a currency other than CURRENCY (CurrencyError), a
    non-string, more than two fraction digits (never rounded), more than 15
    integer digits, any negative other than a zero ("-0.00" reads as 0.00),
    whitespace, exponent, separators, non-ASCII digits.
    """
    if not isinstance(currency, str) or currency != CURRENCY:
        raise CurrencyError(f"amount is not in {CURRENCY}")
    if not isinstance(text, str):
        raise ValueError("amount must be decimal text")
    match = _DECIMAL_TEXT.fullmatch(text)
    if match is None:
        raise ValueError(f"amount {_preview(text)} is not plain decimal text with at most two decimals")
    negative, whole, fraction = match.group(1), match.group(2), match.group(3) or ""
    cents = int(whole) * 100 + int(fraction.ljust(2, "0"))
    if negative and cents:
        raise ValueError(f"amount must not be negative, got {_preview(text)}")
    return from_cents(cents)


_serialize = PlainSerializer(format_money, return_type=str, when_used="json")

# Any money value, zero allowed (e.g. an actual billed amount of 0.00).
Money = Annotated[Decimal, BeforeValidator(_validate_money), _serialize, Field(ge=0)]

# Positive-only money: rejects "0.00" (and anything that rounds to it).
PositiveMoney = Annotated[Decimal, BeforeValidator(_validate_money), _serialize, Field(gt=0)]

# A percentage rate that feeds money math (percent_of, ValueBasis): a JSON number only. strict=True refuses a string
# ("49.9999999999999999" sent as a string was cut to 50.0 by pydantic's lax float before MQ-1 could see its text;
# rt-gremlin p80) and a boolean; ints and floats are kept. Every such field uses this one type
# (tests/test_mq1_r5_rules.py walks every route model and fails on any float field that accepts a string).
ExactRate = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]

# Every int and bool field of a request model (money lane round 6, H-1 and R-1). strict=True takes a JSON integer /
# true or false only. pydantic's lax int took an integral JSON float and kept the double's binary value (quantity
# 1.999999999999999e16 became 19,999,999,999,999,992, two more than the text says: +$0.10 on a $0.05 item), and its
# lax bool read 1e0 as True. A field adds its own bounds with Field(ge=..., le=...).
ExactInt = Annotated[int, Field(strict=True)]
ExactBool = Annotated[bool, Field(strict=True)]
