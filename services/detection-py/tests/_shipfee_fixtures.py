"""Lane N fake stores for the shipping-fee check (docs/rr/shipping-and-fee-leaks.md). Fake data only: no real store,
order, customer or rate. ``planted()`` holds seven planted leaks among noise that must not fire; ``clean()`` holds
none, including near misses (a two-order threshold pattern, rates at the floor, conversions at the reference rate).

Every order is a fake Shopify node as ``ORDERS_QUERY_SHIPPING_FEE`` returns it (``_store_fakes.order`` plus the three
Lane N selections)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from _store_fakes import code_app, money, order

RULES = {
    "paid_rate_floors": [{"code": "standard-ground", "floor_usd": "7.99"}],
    "free_shipping_threshold_usd": "75.00",
    "threshold_band_usd": "10.00",
    "threshold_min_orders": 3,
    "standard_shipping_usd": "8.95",
    "fx_reference_rates": [{"currency": "CAD", "date": "2026-10-20", "usd_per_unit": "0.7300"},
                           {"currency": "EUR", "date": "2026-10-21", "usd_per_unit": "1.0800"}],
    "fx_min_loss_usd": "1.00",
    "fx_min_loss_bps": 200,
}
DAY_CAD = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)
DAY_EUR = datetime(2026, 10, 21, 9, 30, tzinfo=timezone.utc)
DAY_OTHER = datetime(2026, 10, 22, 9, 30, tzinfo=timezone.utc)

# entity_id -> (evidence class, amount or None, methodology id) for every planted leak
EXPECTED_PLANTED = {
    "shopify-order-5101": ("ESTIMATED", "7.99", "ship_below_floor"),      # standard rate priced at zero
    "shopify-order-5102": ("ESTIMATED", "3.00", "ship_below_floor"),      # 4.99 against a 7.99 floor
    "shopify-order-5103": ("ESTIMATED", "8.95", "free_ship_threshold"),   # free rate; standard rate is the estimate
    "shopify-order-5104": ("ESTIMATED", "8.95", "free_ship_threshold"),
    "shopify-order-5105": ("OBSERVED", "7.99", "free_ship_threshold"),    # waived by a shipping discount
    "shopify-order-5106": ("ESTIMATED", "6.00", "fx_below_reference"),    # CAD 200.00 x 0.73 = 146.00, got 140.00
    "shopify-order-5107": ("ESTIMATED", "7.99", "ship_below_floor"),      # also EUR below reference (named, no figure)
}


def _lines(*items: tuple[str, int, str, int]) -> list:
    """(sku, quantity, unit price, current quantity) -> Shopify line nodes."""
    return [{"sku": sku, "quantity": q, "currentQuantity": cur, "originalUnitPriceSet": money(price)}
            for sku, q, price, cur in items]


def node(n: int, *, lines: list, ship: list[tuple[str | None, str, str]] | None = None, status: str = "PAID",
         created: datetime | None = None, refunded: str = "0.00", presentment: tuple[str, str] | None = None,
         shop_total: str | None = None, codes: list | None = None, more_shipping: bool = False, **kw) -> dict:
    """A fake order node with the Lane N fields. ``ship``: (rate code, pre-discount price, charged price) per line.
    ``presentment``: (currency, total in it); the shop total defaults to the item value plus charged shipping."""
    ship = ship if ship is not None else [("standard-ground", "7.99", "7.99")]
    base = order(n, lines=lines, status=status, created=created, refunded=refunded, codes=codes, **kw)
    items = sum((Decimal(li["originalUnitPriceSet"]["shopMoney"]["amount"]) * li["quantity"] for li in lines),
                Decimal("0.00"))
    total = Decimal(shop_total) if shop_total is not None else items + sum((Decimal(c) for _, _, c in ship),
                                                                           Decimal("0.00"))
    cur, amount = presentment if presentment else ("USD", str(total))
    base.update({
        "presentmentCurrencyCode": cur,
        "totalPriceSet": {"shopMoney": {"amount": str(total), "currencyCode": "USD"},
                          "presentmentMoney": {"amount": amount, "currencyCode": cur}},
        "shippingLines": {"pageInfo": {"hasNextPage": more_shipping},
                          "nodes": [{"code": code, "originalPriceSet": money(orig), "discountedPriceSet": money(chg)}
                                    for code, orig, chg in ship]},
    })
    return base


def _gamed(n: int, *, ship: tuple[str, str, str], codes: list | None = None) -> dict:
    """80.00 of items (just over the 75.00 threshold), free shipping, one of two units refunded: kept 40.00."""
    return node(n, lines=_lines((f"SKU-G{n}", 2, "40.00", 1)), ship=[ship], status="PARTIALLY_REFUNDED",
                refunded="40.00", codes=codes)


def _regular(n: int) -> dict:
    return node(n, lines=_lines((f"SKU-R{n}", 1, "30.00", 1)))


def planted() -> list[dict]:
    """Seven planted leaks (EXPECTED_PLANTED) among noise that must not fire."""
    freeship = [code_app("FREESHIP", pct=100.0, target="SHIPPING_LINE")]
    out = [
        node(101, lines=_lines(("SKU-A", 1, "40.00", 1)), ship=[("standard-ground", "0.00", "0.00")]),
        node(102, lines=_lines(("SKU-B", 1, "25.00", 1)), ship=[("standard-ground", "4.99", "4.99")]),
        _gamed(103, ship=("free-over-75", "0.00", "0.00")),
        _gamed(104, ship=("free-over-75", "0.00", "0.00")),
        _gamed(105, ship=("standard-ground", "7.99", "0.00"), codes=freeship),
        node(106, lines=_lines(("SKU-C", 2, "65.00", 2)), created=DAY_CAD, presentment=("CAD", "200.00"),
             shop_total="140.00"),
        node(107, lines=_lines(("SKU-D", 1, "100.00", 1)), ship=[("standard-ground", "0.00", "0.00")],
             created=DAY_EUR, presentment=("EUR", "100.00"), shop_total="100.00"),
        # noise: none of these may fire
        node(110, lines=_lines(("SKU-N", 1, "40.00", 1)), ship=[("standard-ground", "0.00", "0.00")],
             cancelled=True),                                                       # cancelled
        node(111, lines=_lines(("SKU-N", 1, "40.00", 1)), ship=[("standard-ground", "0.00", "0.00")],
             test=True),                                                            # test order: left out
        node(112, lines=_lines(("SKU-N", 1, "40.00", 1)), ship=[("express-2day", "0.00", "0.00")]),  # not listed
        node(113, lines=_lines(("SKU-N", 1, "60.00", 1)), ship=[("standard-ground", "9.99", "0.00")],
             codes=freeship),                                                       # discounted, not mispriced
        node(114, lines=_lines(("SKU-N", 1, "60.00", 1)), created=DAY_OTHER, presentment=("CAD", "90.00"),
             shop_total="50.00"),                                                   # no reference rate that day
        node(115, lines=_lines(("SKU-N", 1, "60.00", 1)), created=DAY_CAD, presentment=("CAD", "100.00"),
             shop_total="72.50"),                                                   # 0.50 below: under the minimum
        node(116, lines=_lines(("SKU-N", 1, "40.00", 1)), ship=[("standard-ground", "0.00", "0.00")],
             status="PENDING"),                                                     # no money taken
        node(117, lines=_lines(("SKU-N", 2, "40.00", 1)), ship=[("free-over-75", "0.00", "0.00")],
             status="PARTIALLY_REFUNDED", refunded="40.00", edited=True),          # edited: not a customer return
        node(118, lines=_lines(("SKU-N", 1, "40.00", 1)), ship=[("standard-ground", "0.00", "0.00")],
             more_shipping=True),                                                   # shipping incomplete
    ]
    out += [_regular(n) for n in range(130, 150)]
    return out


def clean() -> list[dict]:
    """A store with no leak, including near misses of every rule."""
    out = [_regular(n) for n in range(200, 225)]
    out += [
        node(230, lines=_lines(("SKU-F", 1, "20.00", 1)), ship=[("standard-ground", "7.99", "7.99")]),  # at floor
        # only two threshold orders refunded under it: below the three-order pattern gate
        _gamed(231, ship=("free-over-75", "0.00", "0.00")),
        _gamed(232, ship=("free-over-75", "0.00", "0.00")),
        # subtotal 85.00 is outside the 75.00 + 10.00 band
        node(233, lines=_lines(("SKU-H", 2, "42.50", 1)), ship=[("free-over-75", "0.00", "0.00")],
             status="PARTIALLY_REFUNDED", refunded="42.50"),
        # refunded but the kept items (80.00) are still over the threshold
        node(234, lines=_lines(("SKU-I", 3, "40.00", 2)), ship=[("free-over-75", "0.00", "0.00")],
             status="PARTIALLY_REFUNDED", refunded="40.00"),
        # converted at exactly the reference rate, and 1.00 below on 0.73 x 400 (0.34%: under 2%)
        node(235, lines=_lines(("SKU-J", 1, "100.00", 1)), created=DAY_CAD, presentment=("CAD", "200.00"),
             shop_total="146.00"),
        node(236, lines=_lines(("SKU-K", 1, "300.00", 1)), created=DAY_CAD, presentment=("CAD", "400.00"),
             shop_total="291.00"),
        node(237, lines=_lines(("SKU-L", 1, "100.00", 1)), created=DAY_EUR, presentment=("EUR", "100.00"),
             shop_total="108.00"),
    ]
    return out
