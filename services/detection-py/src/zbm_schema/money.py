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
from contextlib import contextmanager
from itertools import islice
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
# are not checked: pydantic keeps them exact in int fields, and every float
# rate field is bounded to [0, 100].
# ---------------------------------------------------------------------------

# Bounded work (money lane round 4, rt-siphon p64). The old check re-parsed the whole body with json.loads and a
# Python callback per float: a 36 MB body of 1.9M floats took ~1.2-4.5 s against ~0.1-0.4 s for the model parse.
# Now the raw text is scanned with C-level `re` and bytes methods, and Python touches only suspect matches, at most
# _PARITY_SCAN_FACTOR x (max_suspect + 1) of them:
#
#   A suspect token is a JSON float (it has a fraction or an exponent; integers are never checked) that has an
#   exponent or 16+ digits. A float with at most 15 digits and no exponent always round-trips through a double
#   (DBL_DIG = 15), so only a suspect token can be cut. `_SUSPECT_TEXT` / `_SUSPECT_BYTES` match exactly the
#   suspect tokens of valid JSON, from the token's first character: that character is matched first (so `re` can
#   skip ahead by character class) and a fixed-width lookbehind refuses a start inside a token, so the scan is
#   linear even for a 30 MB number.
#
#   Strings never hide numbers and never count: escapes are neutralised with two bytes.replace calls (`\\` pairs
#   first, left to right as a JSON decoder pairs them, then every remaining `\"`), after which every `"` is a real
#   string delimiter, so quote parity (a C count over the gap since the previous match) says whether a token is
#   inside a string. That in-place scan is used only for a body with more than _FEW_QUOTES quotes and more quotes
#   than digits; any other body (or one with more than _PARITY_SCAN_FACTOR x (max_suspect + 1) suspect matches,
#   inside strings or not) is scanned only between its strings: in place between quote positions found with
#   bytes.find when it has at most _FEW_QUOTES quotes, else after one C split on quotes and join.
#
#   At most `max_suspect` suspect tokens outside strings are accepted (the most a LEGAL body can hold, from the
#   schema: api.MAX_SUSPECT_NUMBERS = 1,000 orders x (10 percent_off + 1 commission_rate_percent) = 11,000); one
#   more is refused (SuspectNumberLimitError, a coded 422) before any of them is checked, so the exact check runs on
#   at most `max_suspect` tokens.
_SUSPECT_BODY = r"[0-9]*+(?:\.[0-9]++(?:[eE][+\-]?[0-9]++|(?<=[0-9.]{17}))|[eE][+\-]?[0-9]++)"
_SUSPECT_TEXT = re.compile(r"(?:-(?<![0-9.eE+\-]-)[0-9]|[0-9](?<![0-9.eE+\-][0-9]))" + _SUSPECT_BODY)
_SUSPECT_BYTES = re.compile(_SUSPECT_TEXT.pattern.encode("ascii"))
_SUSPECT_NUMBER_TEXT, _SUSPECT_NUMBER_BYTES = _SUSPECT_TEXT, _SUSPECT_BYTES  # round-2 names (probe p61 reads them)

# The most suspect numbers a legal request body holds (see api.MAX_SUSPECT_NUMBERS, which is derived from the
# schema with request_limits.max_float_values and pinned equal to this by tests/test_mq1_bounded.py).
DEFAULT_MAX_SUSPECT_NUMBERS = 11_000


class InexactNumberError(ValueError):
    """A JSON number a binary double cannot hold exactly (it would be silently cut)."""

    code = "value_error"


class SuspectNumberLimitError(InexactNumberError):
    """More suspect JSON numbers than any legal request body holds; refused before checking any of them."""

    code = "suspect_number_limit"


def _exact_json_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value) or Decimal(repr(value)) != Decimal(token):  # both constructions are exact
        raise InexactNumberError("a JSON number has more precision or range than a binary double holds; "
                                 "it would be silently changed, so it is refused")
    return value


def _neutralize_escapes(raw, quote, backslash):
    """Remove every escaped backslash and escaped quote, so each remaining `"` is a real string delimiter."""
    if backslash in raw:
        empty = type(raw)()
        raw = raw.replace(backslash + backslash, empty).replace(backslash + quote, empty)
    return raw


# How many suspect matches (inside or outside strings) the quote-parity pass classifies, per allowed suspect token,
# before it gives up and removes the strings in one C pass instead.
_PARITY_SCAN_FACTOR = 4
_FEW_QUOTES = 100_000
_DIGITS = b"0123456789"


def _quote_positions(raw, quote, limit: int) -> list:
    """Positions of the first limit + 1 quotes (bytes.find is memchr: several times faster than bytes.count)."""
    found: list = []
    at = raw.find(quote)
    while at >= 0 and len(found) <= limit:
        found.append(at)
        at = raw.find(quote, at + 1)
    return found


def _prefer_parity(raw, quote, many_quotes: bool) -> bool:
    """Pick the cheaper scan. Removing strings costs about one C step per quote (split); scanning text costs about
    one `re` step per digit. A body with few quotes is scanned between its strings (cheap); a body with many quotes
    is scanned in place with quote parity if it has more quotes than digits (many strings, few digits)."""
    if not many_quotes:
        return False
    data = raw.encode("utf-8", "surrogatepass") if isinstance(raw, str) else raw
    return raw.count(quote) > len(data) - len(data.translate(None, _DIGITS))


def _suspects_outside_strings(raw, pattern, quote, space, max_suspect: int) -> list:
    """Up to max_suspect + 1 suspect tokens outside strings in `raw` (escapes already neutralised), in order."""
    quotes_at = _quote_positions(raw, quote, _FEW_QUOTES)
    many_quotes = len(quotes_at) > _FEW_QUOTES
    if _prefer_parity(raw, quote, many_quotes):
        budget = _PARITY_SCAN_FACTOR * (max_suspect + 1)
        found: list = []
        quotes = last = 0
        for seen, m in enumerate(pattern.finditer(raw), 1):
            if seen > budget:
                break
            quotes += raw.count(quote, last, m.start())   # a match never holds a quote, so parity is exact
            last = m.start()
            if quotes % 2 == 0:
                found.append(m.group())
                if len(found) > max_suspect:
                    return found
        else:
            return found
    if many_quotes:                                     # many strings: remove them all with one C split + join
        text = space.join(raw.split(quote)[0::2])
        spans = [(0, len(text))]
    else:                                               # few strings: scan the gaps between them in place, no copy
        text = raw
        starts = [0] + [q + 1 for q in quotes_at[1::2]]          # after each closing quote
        ends = quotes_at[0::2] + [len(raw)]                      # at each opening quote, then the end
        spans = zip(starts, ends)       # zip stops at the shorter list: after an unterminated string, nothing counts
    found = []
    for lo, hi in spans:
        found.extend(m.group() for m in islice(pattern.finditer(text, lo, hi), max_suspect + 1 - len(found)))
        if len(found) > max_suspect:
            break
    return found


def refuse_inexact_json_numbers(raw: Any, max_suspect: int = DEFAULT_MAX_SUSPECT_NUMBERS,
                                known_json: bool = False) -> None:
    """Raise InexactNumberError if the JSON text `raw` (str or bytes) holds, outside strings, a number a double
    cannot hold exactly, or SuspectNumberLimitError if it holds more than `max_suspect` suspect numbers (see
    above). Text that is not JSON is left to the model's own parser (which gives its own, clearer error); pass
    known_json=True when pydantic's parser has already accepted `raw`, to skip that confirmation."""
    if isinstance(raw, str):
        pattern, quote, backslash, space = _SUSPECT_TEXT, '"', "\\", " "
    elif isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
        pattern, quote, backslash, space = _SUSPECT_BYTES, b'"', b"\\", b" "
    else:
        return
    if pattern.search(raw) is None:  # fast path: no suspect token anywhere, not even inside a string
        return
    suspects = _suspects_outside_strings(_neutralize_escapes(raw, quote, backslash), pattern, quote, space,
                                         max_suspect)
    try:
        if len(suspects) > max_suspect:
            raise SuspectNumberLimitError(
                f"the body holds more than {max_suspect} numbers with an exponent or 16+ digits, more than any "
                "valid request; refused without checking them")
        for token in suspects:
            _exact_json_float(token if isinstance(token, str) else token.decode("ascii"))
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
