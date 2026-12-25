"""The client's Revenue Recovery report as one self-contained HTML file (audit job, state DOCUMENT; PLAN piece 4).

Input: one scan result. ``rr_report.build_report`` reads it first, so everything it refuses is refused here too (a
fixture scan, another client's finding, a ledger that did not verify, a check of unknown coverage).

Rules of this file:
  - Same result, same bytes: no clock, no random value, no order taken from a dict or from the scan's own list order.
    A change to the wording or layout changes the bytes, so it must change ``HTML_VERSION`` with it.
  - Self-contained: one inline stylesheet, no script, no link out, no picture, no font. The page's own
    Content-Security-Policy says the same, for the copy a client saves.
  - Store text (codes, titles, handles) is data: control, invisible and direction-changing characters are shown as
    their codes (zbm_schema/shown_text.py), it stands in quotes and in its own box,
    everything is escaped, and it only ever appears inside an element's text.
  - Money: figures of different kinds are never added, and there is no grand total. No yearly projection: a year's
    figure is more than the money that moved in the window. A check in ``NO_DOLLAR_AGENTS`` shows a count only:
    money that was never captured has not moved.
  - Plain words first: a finding the renderer knows is told in a shop owner's words; the check's own sentence stays,
    unchanged but for the money rule above, in the full list. A product is named by its web address, because the store
    read holds no product title.
  - Weight (``WEIGHTS``) is only what the finding itself shows: shoppers cannot buy there, or it has a dollar figure or
    a price of $0.00, or neither. It is no score.
  - Every sentence about what a check judged, left out or found comes from the check's account
    (docs/rr/contracts/check-account.md) and from no other count. The promised checks are a fixed list, so one that did
    not run is named. "Nothing found" stands without a warning only where enough was judged and the read was not cut.
  - Bounded: ``MAX_HTML_BYTES``. A very long list is cut, and the report says how many lines are missing; totals
    always cover every finding.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import timezone, tzinfo
from decimal import Decimal

import rr_report as R
from agents.discount_misuse import ASSUMPTION as ONE_CODE_ASSUMPTION
from zbm_schema.revenue import resolve_timezone
from zbm_schema.shown_text import shown
from zbm_schema.account import CUTS, QUESTIONS, Account, NotListed, questions_of

HTML_VERSION = "rr-html-3"
MAX_HTML_BYTES = 5 * 1024 * 1024        # DESIGN-audit-job.md section 6: the report's limit
MAX_LIST_ROWS = 2000                    # lines in the full list, all checks together
SHOWN_ROWS = 5                          # lines per group before the reader is sent to the full list
MAX_TEXT_CHARS = 1100                   # longer than any cause or method text the schema allows
NO_DOLLAR_AGENTS = frozenset(R.PAYMENT_AGENT_TITLES)
PROTECTED = frozenset({"failed-payments-v1", "broken-store-flows-v1"})     # never cut first (H3); not $0.00 items

# check -> (name for a shop owner, what it means, what the owner can do)
CHECK_TEXT: dict[str, tuple[str, str, str]] = {
    "discount-misuse-v1": (
        "Discount codes used together",
        "These orders used two or more discount codes at once. The amount is what customers got beyond the single "
        "best code. It is an estimate: it counts as lost money only if you meant to allow one code per order. Your "
        "store's settings did allow the codes to combine.",
        "Decide whether customers may combine codes. If not, open each discount in Shopify and turn off combining "
        "with other discounts."),
    "broken-store-flows-v1": (
        "Dead ends in your store",
        "These are places where a shopper cannot buy, or gets an item for nothing. We can see the fault, but not how "
        "many shoppers met it, so we give no dollar figure.",
        "Open each one in your store and see what a shopper sees."),
    "failed-payments-v1": (
        "Payments that never completed",
        "Customers placed these orders, but by the day of our check the store had not received the full payment. If "
        "you "
        "agreed on a later payment, such as an invoice or a deposit, it may not be due yet: we do not read payment "
        "terms. We give a count and no dollar figure, because money that was not collected has not moved.",
        "Open each order in Shopify. Where a payment was approved but not taken, capture it before the approval runs "
        "out. Where it is due, ask the customer to pay."),
    "refund-anomalies-v1": (
        "Unusual refunds",
        "These refunds stand out from the rest of your store. An amount here is an estimate of the part above your "
        "store's usual level. It does not say why it happened.",
        "Look at the orders behind each line before you change anything."),
    "coupon-leaks-v1": (
        "Discount codes used far more than usual",
        "These codes were suddenly used much more often than before. That can be a campaign that worked, or a code "
        "that was shared where you did not want it.",
        "If you did not plan the rise, end the code or limit how often it can be used."),
    "revenue-anomalies-v1": (
        "Days that broke your store's pattern",
        "On these days, orders or sales were far from your store's own recent level. This is a signal to look at, "
        "not a measured loss, so there is no dollar figure.",
        "Check what changed in the store on those days."),
    "shipping-fee-leaks-v1": (
        "Shipping and currency",
        "These orders were charged less for shipping or currency conversion than the limits you gave us.",
        "Compare your shipping rates and currency settings with those limits."),
    "affiliate-coupon-extension-v1": ("Affiliate commissions", "", ""),
    "abandoned-cart-coverage-v1": ("Abandoned carts", "", ""),
    "renewal-never-triggered-v1": ("Subscription renewals", "", ""),
    "server-side-attribution-v1": ("Sales missing from server-side ad tracking", "", ""),
    "cross-channel-attribution-v1": ("Which marketing led to which sale", "", ""),
    "platform-integration-v1": ("Connections between your tools", "", ""),
    "contract-pricing-term-drift-v1": ("Prices agreed in contracts", "", ""),
}
_UNSEEN = "We can see the fault, but not how many shoppers met it, so we give no dollar figure."
# weight -> (shape, words). The shapes differ, so the weight never rests on colour.
BLOCKS, COSTS, LOOK = 0, 1, 2
WEIGHTS = {BLOCKS: ("\u25a0", "Shoppers cannot buy here"), COSTS: ("\u25b2", "May cost you money"),
           LOOK: ("\u25cb", "Look at it")}
# method of a finding -> (heading, what it means, what the owner can do, one, many, weight)
GROUP_TEXT: dict[str, tuple[str, str, str, str, str, int]] = {
    "bsf_unbuyable_product": (
        "Products shoppers can open but not buy", f"The page opens, but nothing on it can be bought. {_UNSEEN}",
        "Restock them, allow sales while out of stock, or take them off the store.", "product", "products", BLOCKS),
    "bsf_dead_menu_link": (
        "Menu links that lead nowhere", "Shoppers who follow these links cannot get to what they point to. We read "
        f"every menu in your store, also one your theme no longer shows, so look at the menu's name first. {_UNSEEN}",
        "Point each link to a live page, or remove it from the menu.", "link", "links", LOOK),
    "bsf_empty_collection": (
        "Menu links to empty collections", "The page opens, but there is nothing on it to buy. We read every menu in "
        f"your store, also one your theme no longer shows, so look at the menu's name first. {_UNSEEN}",
        "Add products to the collection, or remove the link.", "link", "links", LOOK),
    "bsf_zero_price_variant": (
        "Items on sale for $0.00", "Anyone can order these for nothing. We do not know how many were ordered this "
        "way, so we give no dollar figure.",
        "Set the right price, unless you give the item away on purpose.", "item", "items", COSTS),
}
ENTITY_NAMES = {"order": "Order", "product": "Product", "product_variant": "Variant", "menu_item": "Menu link",
                "sku": "SKU", "discount_code": "Code", "platform": "Platform", "subscription": "Subscription",
                "contract_term": "Contract term"}
CLASS_WORDS = {"OBSERVED": "read from your store's records", "ESTIMATED": "",
               "MODELED": "from a statistical model"}
_CLASS_FIELDS = (("OBSERVED", "observed_usd_in_window"), ("ESTIMATED", "estimated_usd_in_window"),
                 ("MODELED", "modeled_usd_in_window"))

CSS = (
    ":root{color-scheme:light;--ink:#17242e;--soft:#4c5b66;--rule:#ccd5da;--deep:#0b4f5c;--wash:#eef4f5}"
    "*{box-sizing:border-box}"
    "html{-webkit-text-size-adjust:100%;text-size-adjust:100%}"
    "body{margin:0;background:#fff;color:var(--ink);font:1.0625rem/1.55 'Avenir Next',Avenir,'Segoe UI',Roboto,"
    "'Helvetica Neue',Arial,sans-serif}"
    "main{max-width:44rem;margin:0 auto;padding:2rem 1.125rem 4rem}"
    "h1,h2,h3{line-height:1.25;text-wrap:balance}"
    "h1{font-size:1.875rem;margin:.25rem 0 .5rem;overflow-wrap:anywhere}"
    "h2{font-size:1.375rem;color:var(--deep);margin:3rem 0 .75rem;padding-top:1rem;border-top:2px solid var(--deep)}"
    "h3{font-size:1.125rem;margin:2rem 0 .375rem}h4{font-size:1rem;margin:1.5rem 0 .25rem}"
    "p{margin:0 0 .75rem}ul{margin:0 0 .75rem;padding:0;list-style:none}"
    ".by{font-weight:600;color:var(--deep);margin:0}.soft{color:var(--soft)}"
    ".sample{background:#fff3c4;border:2px solid #8a6100;padding:.75rem 1rem;margin:0 0 1.5rem;font-weight:600}"
    ".lead{font-size:1.1875rem;line-height:1.5}"
    ".sum{background:var(--wash);padding:.25rem 1.125rem;margin:1.25rem 0}"
    ".sum li,.rows li{display:flex;flex-wrap:wrap;justify-content:space-between;column-gap:1.5rem}"
    ".sum li{padding:.875rem 0;border-bottom:1px solid var(--rule)}.sum li:last-child{border-bottom:0}"
    ".sum .name{font-weight:600;flex:1 1 15rem}.sum .name span,.amt span{display:block;font-weight:400;"
    "font-size:.9375rem;color:var(--soft)}"
    ".amt{font-weight:600;font-variant-numeric:tabular-nums}.sum .amt{font-size:1.125rem;text-align:right}"
    ".do{border-left:4px solid var(--deep);padding-left:.875rem;margin:.75rem 0 1rem}"
    ".rows li{padding:.625rem 0;border-top:1px solid var(--rule)}"
    ".rows .what{flex:1 1 100%;color:var(--soft);font-size:.9375rem;overflow-wrap:anywhere}"
    ".id{font-weight:600;overflow-wrap:anywhere;min-width:0}.id small{font-weight:400;font-size:.875rem;"
    "color:var(--soft);display:inline-block}"
    ".weight{font-weight:600;color:var(--deep);margin:0 0 .375rem}.sum .weight{flex:1 1 100%}"
    ".list li{padding:.5rem 0;border-top:1px solid var(--rule);overflow-wrap:anywhere}"
    ".store{display:inline-block;max-width:100%;overflow:hidden;vertical-align:bottom;overflow-wrap:anywhere;"
    "background:var(--wash);padding:0 .25rem}"
    ".check ul{margin:.25rem 0 0;font-size:.9375rem;color:var(--soft)}.check ul li{border:0;padding:.125rem 0}"
    ".small{font-size:.9375rem;color:var(--soft);overflow-wrap:anywhere}"
    "@media (max-width:34rem){.sum .amt{text-align:left}}"
    "@media print{@page{margin:16mm}html{font-size:10pt}body{font-size:1rem}main{max-width:none;padding:0}"
    "h1{font-size:20pt}"
    "h2{font-size:14pt;margin-top:1.5rem}h3{font-size:12pt}.sum,.sample{print-color-adjust:exact;"
    "-webkit-print-color-adjust:exact}h2,h3,h4{break-after:avoid}li,.do,.sum{break-inside:avoid}}"
)
CSS_HASH = "sha256-" + base64.b64encode(hashlib.sha256(CSS.encode("utf-8")).digest()).decode("ascii")

_STORE_TEXT = re.compile(r'"[^"]*"')         # zbm_schema.shown_text.quoted: every quote in a cause is ours


def _order_numbers(ids: list[str]) -> str:
    return ", ".join(re.sub("^shopify-order-(?=[0-9]+$)", "", i) for i in ids)


def _t(value: object, limit: int = MAX_TEXT_CHARS) -> str:
    """Text for the inside of an element: made visible, bounded, escaped."""
    return html.escape(shown(value, limit), quote=True)


def _rich(text: str) -> str:
    """Our sentence, with every quoted piece of the store's own text in a box of its own that it cannot paint out of."""
    out, pos = [], 0
    for m in _STORE_TEXT.finditer(text):
        out += [_t(text[pos:m.start()]), f'<bdi class="store">{_t(m[0])}</bdi>']
        pos = m.end()
    return "".join([*out, _t(text[pos:])])


def _count(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else many or one + 's'}"


def _zone(cov: dict) -> tuple[tzinfo, str]:
    """(the zone every date of the page is told in, the sentence that says so). The store's own when the read gives it
    (``store_timezone``, an IANA name we know); else UTC, and the reader is told what that can do to a date (L11)."""
    name = cov.get("store_timezone")
    zone = resolve_timezone(name) if isinstance(name, str) else None
    if zone is not None:
        return zone, f"All dates are in your store's time zone ({name})."
    return timezone.utc, ("All dates are in UTC, because we did not read your store's time zone. A date can be one day "
                          "off from the one you see in Shopify.")


def _day(ts: object, zone: tzinfo = timezone.utc) -> str | None:
    d = R._dt(ts)
    d = d.astimezone(zone) if d else None
    return f"{d:%B} {d.day}, {d.year}" if d else None


def _name(agent_id: str) -> str:
    return CHECK_TEXT[agent_id][0] if agent_id in CHECK_TEXT else R._title(agent_id)


def _sentence(text: str) -> str:
    text = str(text).strip()
    return (text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")) if text else ""


def _plain(md_line: str) -> str:
    """One of rr_report's own Markdown lines as plain text (its escapes undone)."""
    return re.sub(r"\\([\\`*_\[\]<>|~&])", r"\1", md_line.removeprefix("- "))


# --- one finding -----------------------------------------------------------------------------------------------------

_STACKED = re.compile(r'[0-9]+ discount codes on one order \(("[^"]*"(?:, "[^"]*")*)\)\. '
                      r"The store recorded (\$[0-9,.]+) of discount from "
                      r"them; the most valuable code alone would have given at most (\$[0-9,.]+), so \$[^$]*",
                      re.DOTALL)
# broken_store_flows.py's sentences. The link's text is the store's own and may hold anything, so it is taken up to
# the LAST place our own words can start: what follows it is only handles, ids and our words.
_LINK = re.compile(r'The navigation link "([^"]*)" \(menu ([^",]*), level [0-9]\) points to (product|collection) '
                   r"([A-Za-z0-9-]+), which ([^\"]*)", re.DOTALL)
_UNBUYABLE = re.compile(r"Product ([a-z0-9-]+) is (live on the Online Store|linked from the store navigation) but "
                        r"cannot be added to a cart: (.*) \(([0-9]+) variant\(s\)\)\.")
_FREE = re.compile(r"Variant [a-z0-9-]+ of product ([a-z0-9-]+) is available for sale at \$0\.00: .*")
_PLACED = re.compile(r"\(placed ([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}) UTC, [0-9]+ days before the store "
                     r"read\)")
_PAID_TOO = re.compile(r"a paid order of the same items placed ([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}) UTC "
                       r"was matched")
_ALSO_UNPAID = re.compile(r" Also unpaid, with the same items: ([0-9]+(?:, [0-9]+)*)\.")
_LINK_STATE = (("is DRAFT:", "is still a draft"), ("is ARCHIVED:", "is archived"),
               ("is not published to the Online Store:", "is not published to your online store"))
_PAYMENT_TEXT = {
    "Payment authorized but never captured": "The payment was approved but never taken.",
    "Order still waiting for payment": "Still waiting for payment.",
    "Order only partly paid": "Only part of it was paid. The rest was never collected.",
    "Payment authorization expired": "The payment was approved but never taken, and the approval has run out.",
    "Payment authorization voided": "The payment approval was cancelled, but the order was not. That can be on "
                                     "purpose.",
}
_PAYMENT_NOTE = {
    "fp_auth_likely_lapsed": "The approval has probably run out.",
    "fp_auth_maybe_paid": "Another paid order may already have settled this purchase.",
    "fp_auth_maybe_same_cart": "It may be the same purchase as another unpaid order.",
}


@dataclass(frozen=True)
class Told:
    """A finding in a shop owner's words: its name, its id (small, behind the name) and one or two sentences."""
    name: str
    ident: str
    text: str


def _own_words(row: dict) -> str:
    """The check's own sentence, without the assumption the report states next to the amount, and without any dollar
    amount for a check that must not show one."""
    text = row["cause"].replace(ONE_CODE_ASSUMPTION, "").strip()
    if row["agent_id"] in NO_DOLLAR_AGENTS and "$" in text:
        text = " ".join(s for s in re.split(r"(?<=[.;]) ", text) if "$" not in s) or "The payment never completed."
    return text


def _ident(row: dict) -> str:
    if row["agent_id"] in R.REVENUE_AGENT_TITLES:
        return f"Store days from {row.get('period_label')}"
    number = re.sub(r"^shopify-[a-z-]+-(?=[0-9]+$)", "", row["entity_id"])
    return f"{ENTITY_NAMES.get(row.get('entity_type') or 'order', 'Item')} {number}"


def _from_address(handle: str) -> str | None:
    """A readable name from a product's web address; None for a bare id."""
    if re.fullmatch(r"shopify-(product|collection)-[0-9]+", handle):
        return None
    return re.sub("-+", " ", handle).strip().capitalize() or None


def _told_payment(cause: str, method: str, zone: tzinfo) -> str | None:
    known = next((v for k, v in _PAYMENT_TEXT.items() if cause.startswith(k)), None)
    placed = _PLACED.search(cause)
    if not known or not placed:
        return None
    # Without the store's own zone every date names UTC itself: one line at the top of the page is easily missed.
    utc = " (UTC)" if zone is timezone.utc else ""
    out = [f"Ordered {_day(placed.group(1).replace(' ', 'T') + ':00Z', zone)}{utc}.", known]
    out += [v for k, v in _PAYMENT_NOTE.items() if method.startswith(k)]
    more = _ALSO_UNPAID.search(cause)
    if more:
        out.append(f"Also unpaid, with the same items: {more[1]}.")
    paid = _PAID_TOO.search(cause)
    if paid:
        when = _day(paid.group(1).replace(" ", "T") + ":00Z", zone)
        out.append(f"The same items were paid for in an order of {when}{utc}, so check "
                   "before you act.")
    return " ".join(out)


def _tell(row: dict, method: str) -> Told:
    """The finding in plain words. Anything this file does not know keeps the check's own sentence."""
    cause, ident = row["cause"], _ident(row)
    own = Told(ident, "", _own_words(row))
    if row["agent_id"] == "discount-misuse-v1":
        m = _STACKED.fullmatch(own.text)
        return Told(ident, "", f"Codes {m[1]} gave {m[2]} together. The best single code would have given {m[3]} at "
                               "most.") if m else own
    if row["agent_id"] in R.PAYMENT_AGENT_TITLES:
        text = _told_payment(cause, method, row.get("zone", timezone.utc))
        return Told(ident, "", text) if text else own
    if method in ("bsf_dead_menu_link", "bsf_empty_collection"):
        m = _LINK.fullmatch(cause)
        if not m:
            return own
        name = f'"{m[1]}"' if m[1].strip() else "A link without text"
        kind, rest = m[3], m[5]
        where = f'in the menu "{m[2]}"' if m[2] != "(unnamed menu)" else "in a menu without a name"
        state = next((v for k, v in _LINK_STATE if rest.startswith(k)), None)
        if method == "bsf_empty_collection":
            text = f"This link {where} points to a collection with no products in it."
        elif rest.startswith("is not in the store's"):
            text = f"This link {where} points to a {kind} that is not in your store, so there is nothing to buy."
        elif state:
            text = f"This link {where} points to a {kind} that {state}, so shoppers cannot open it."
        else:
            return own
        return Told(name, ident, text)
    if method == "bsf_unbuyable_product":
        m = _UNBUYABLE.fullmatch(cause)
        if not m:
            return own
        k = int(m[4])
        which = "It" if k == 1 else f"All {k} versions of it"
        why = (f"{which} {'is' if k == 1 else 'are'} sold out, and your store is set not to sell it without stock."
               if m[3].startswith("every variant is sold out") else
               f"{'It is' if k == 1 else f'None of its {k} versions is'} {'not ' if k == 1 else ''}available for sale.")
        menu = " Your menu links to it." if m[2].startswith("linked") else ""
        return Told(_from_address(m[1]) or ident, ident if _from_address(m[1]) else "", why + menu)
    if method == "bsf_zero_price_variant":
        m = _FREE.fullmatch(cause)
        if not m or not _from_address(m[1]):
            return own
        return Told(_from_address(m[1]), ident, "A version of this product is on sale for $0.00, so every one ordered "
                                                "is given away.")
    return own


def _amount(row: dict) -> str | None:
    if row["amount_usd"] is None or row["agent_id"] in NO_DOLLAR_AGENTS:
        return None
    return R._amount_text(row)


def _row_html(row: dict, told: Told) -> str:
    amount = _amount(row)
    both = " Another check also gives an amount for this one. Do not add the two amounts." if row["two_amounts"] else ""
    small = f" <small>{_t(told.ident, 300)}</small>" if told.ident else ""
    return (f'<li><bdi class="id">{_rich(told.name)}{small}</bdi>'
            + (f'<span class="amt">{_t(amount)}</span>' if amount else "")
            + f'<span class="what" dir="ltr">{_rich(told.text)}{both}</span></li>')


def _sort_key(row: dict) -> tuple:
    amount = Decimal(row["amount_usd"]) if _amount(row) else Decimal(0)
    return (-amount, row["entity_id"], row["finding_id"])


# --- the sections ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Group:
    """What the reader sees as one kind of finding: one method of the store-flow check, or one whole other check."""
    agent: dict
    title: str
    meaning: str
    action: str
    things: str                     # "14 orders"
    weight: int
    rank: int                       # among groups of the same weight
    totals: list[tuple[str, str]]
    rows: list[dict]
    beyond: NotListed | None = None     # found, counted in every total, and not among the rows


def _totals(agent: dict) -> list[tuple[str, str]]:
    """[(amount text, kind of figure)]: one entry per evidence class, never added together."""
    if agent["agent_id"] in NO_DOLLAR_AGENTS:
        return []
    return [(("" if c == "OBSERVED" else "est. ") + R._fmt(Decimal(agent[k])), CLASS_WORDS[c])
            for c, k in _CLASS_FIELDS if agent.get(k)]


def _things(rows: list[dict], account: Account) -> str:
    if rows[0]["agent_id"] in R.PAYMENT_AGENT_TITLES:
        orders = _n(account.found, "unpaid order")
        if account.found_beyond:
            return f"{orders}, the first {account.found - account.found_beyond:,} shown as {_n(len(rows), 'group')}"
        return orders + (f", shown as {_n(len(rows), 'group')}" if account.found != len(rows) else "")
    kinds = {r.get("entity_type") or "order" for r in rows}
    words = {"order": "order", "discount_code": "code"}
    if len(kinds) == 1 and kinds <= set(words):
        return _n(len({r["entity_id"] for r in rows}) + account.found_beyond, words[kinds.pop()])
    return _n(len(rows), "finding")


def _on(g: Group) -> str:
    """What an amount is about: only the findings that have one (L10)."""
    with_one, rest = _with_amount(g)
    things = g.things
    if not rest:
        return f"on {things}"
    return f"on {with_one:,} of {things}; {rest:,} {'has' if rest == 1 else 'have'} no amount"


def _with_amount(g: Group) -> tuple[int, int]:
    """(findings with an amount, findings without one), those that are not listed too."""
    one, every = sum(1 for r in g.rows if _amount(r)), len(g.rows)
    if g.beyond is not None:
        one, every = one + g.beyond.with_amount, every + g.beyond.found
    return one, every - one


def _groups(rep: dict, methods: dict[str, str], accounts: dict[str, Account]) -> list[Group]:
    """Every finding, in groups: first where shoppers cannot buy, then what may cost money (dollar figures first),
    then the rest."""
    out = []
    for agent in rep["agents"]:
        by: dict[str, list[dict]] = {}
        for r in rep["findings"]:
            if r["agent_id"] == agent["agent_id"]:
                m = methods.get(r["finding_id"], "")
                by.setdefault(m if m in GROUP_TEXT and r["amount_usd"] is None else "", []).append(r)
        for m, rows in by.items():
            rows.sort(key=_sort_key)
            if m:
                title, meaning, action, one, many, weight = GROUP_TEXT[m]
                things = _n(accounts[R.FLOW_QUESTIONS[m]].found, one, many)
                out.append(Group(agent, title, meaning, action, things, weight,
                                 list(GROUP_TEXT).index(m), [], rows))
                continue
            title, meaning, action = CHECK_TEXT.get(agent["agent_id"], (_name(agent["agent_id"]), "", ""))
            totals = _totals(agent)
            question = questions_of(agent["agent_id"])
            account = accounts[question[0]] if question else None
            things = _things(rows, account) if account is not None else _n(len(rows), "finding")
            out.append(Group(agent, title, meaning, action, things, COSTS if totals else LOOK,
                             len(GROUP_TEXT), totals, rows,
                             account.not_listed if account is not None and account.found_beyond else None))
    return sorted(out, key=lambda g: (g.weight, not g.totals, g.rank, g.title))


def _fill(needs: list[int], budget: int) -> list[int]:
    """``budget`` shared evenly: nobody gets more than it needs, and what one leaves goes to the others."""
    got = [0] * len(needs)
    while budget and (open_ := [i for i, n in enumerate(needs) if got[i] < n]):
        each = max(budget // len(open_), 1)
        for i in open_[:budget]:
            more = min(each, needs[i] - got[i])
            got[i] += more
            budget -= more
    return got


def _shares(groups: list[Group], rows: int) -> list[int]:
    """How many lines of the full list each group gets (H3). Each has a right to an even part, so a flood in one check
    pushes no other out. What is left over goes first to unpaid orders and dead ends, so they are never cut first."""
    if not groups:
        return []
    needs = [len(g.rows) for g in groups]
    got = [min(n, rows // len(groups)) for n in needs]
    first = [g.agent["agent_id"] in PROTECTED and g.weight != COSTS for g in groups]
    for turn in (True, False):
        more = _fill([n - k if f is turn else 0 for n, k, f in zip(needs, got, first)], rows - sum(got))
        got = [k + m for k, m in zip(got, more)]
    return got


def _weight_html(weight: int, tag: str) -> str:
    shape, words = WEIGHTS[weight]
    return f'<{tag} class="weight"><span aria-hidden="true">{shape}</span> {words}</{tag}>'


def _summary(groups: list[Group]) -> str:
    items = []
    for i, g in enumerate(groups):
        amt = "".join(f'<div class="amt">{_t(text)}{f"<span>{_t(kind)}</span>" if kind else ""}</div>'
                      for text, kind in g.totals) or '<div class="amt"><span>no dollar figure</span></div>'
        partly = bool(g.totals) and _with_amount(g)[1] > 0
        things = f"{g.things}, amount {_on(g)}" if partly else g.things
        head = _weight_html(g.weight, "div") if not i or groups[i - 1].weight != g.weight else ""
        items.append(f'<li>{head}<div class="name">{_t(g.title)}<span>{_t(things)}</span></div><div>{amt}</div></li>')
    return (f'<ul class="sum">{"".join(items)}</ul><p class="soft">The order: first where shoppers cannot buy, then '
            "what may cost you money, then what only needs a look. It is not a score.</p>")


def _first(g: Group) -> str:
    """Which of its findings a cut list holds."""
    which = ("the approvals that can still be captured, then the newest orders"
             if g.agent["agent_id"] in R.PAYMENT_AGENT_TITLES else "those with the largest amounts")
    return (f"This report lists only the first {len(g.rows):,}: {which}. The numbers and amounts above are for all of "
            "them.")


def _found_section(g: Group, methods: dict[str, str], in_list: int) -> str:
    out = [f"<h3>{_t(g.title)}</h3>", _weight_html(g.weight, "p")]
    if g.meaning:
        out.append(f"<p>{_t(g.meaning)}</p>")
    for text, kind in g.totals:
        out.append(f'<p><span class="amt">{_t(text)}</span> {_t(_on(g))}'
                   f'{f" ({_t(kind)})" if kind else ""}.</p>')
    if g.action:
        out.append(f'<p class="do"><strong>What you can do.</strong> {_t(g.action)}</p>')
    shown = g.rows[:SHOWN_ROWS]
    if g.beyond is not None:
        out.append(f"<p>{_t(_first(g))}</p>")
    out.append('<ul class="rows">'
               + "".join(_row_html(r, _tell(r, methods.get(r["finding_id"], ""))) for r in shown) + "</ul>")
    if in_list > SHOWN_ROWS:
        out.append(f'<p class="soft">{_n(in_list - SHOWN_ROWS, "more is", "more are")} in the full list at '
                   "the end of this report.</p>")
    return "".join(out)


# --- what the checks judged: from their accounts only ----------------------------------------------------------------

NOT_READ = "Not checked. We did not read this part of your store, so we cannot say anything about it."


def _judged(a: Account) -> str:
    """One account in words."""
    spec = QUESTIONS[a.question]
    unit = spec.one if a.in_scope == 1 else spec.many
    of = f"{a.looked_at:,} of {a.in_scope:,} {unit}"
    if a.nothing_to_check:
        text = f"Nothing to check. Your menus have no {spec.one.replace('menu link', 'link')}."
    elif not a.in_scope:
        text = f"Could not check. There were no {spec.many} to look at."
    elif not a.looked_at:
        text = f"Could not check. We could not judge any of the {a.in_scope:,} {unit}."
    elif a.found:
        groups = ""
        if a.question == "unpaid_orders" and a.found_beyond:
            groups = (f", of which this report lists the first {a.found - a.found_beyond:,}, shown as "
                      f"{_n(a.listed, 'group')}")
        elif a.question == "unpaid_orders" and a.listed < a.found:
            groups = f", shown as {_n(a.listed, 'group')}"
        cut = f", of which this report lists {a.listed:,}" if not groups and a.listed < a.found else ""
        text = f"We could judge {of}. Found {a.found:,}{groups}{cut}."
    elif a.enough:
        text = f"Nothing found in {of}."
    else:
        text = f"Nothing found in the {of} we could judge. This is not an all-clear."
    text += f" {CUTS[a.cut_by]}." if a.cut_by else ""
    if a.not_covered and a.question == "dead_links":            # said once: the other question is about the same links
        text += (" Your menus also have " + _n(
            a.not_covered, "link to another page, such as", "links to other pages, such as")
            + " a text page, your home page or another site. This check does not cover "
            + ("it." if a.not_covered == 1 else "those."))
    return text


def _judged_section(accounts: dict[str, Account]) -> str:
    items = []
    for agent_id in R.FIRST_REPORT_AGENTS:
        mine = [accounts[q] for q in questions_of(agent_id) if q in accounts]
        if not mine:
            items.append(f'<li class="check"><strong>{_t(_name(agent_id))}.</strong> {NOT_READ}</li>')
        for a in mine:
            why = "".join(f"<li>{_t(text)}: {n:,}.</li>" for text, n in a.reasons())
            title = _t(QUESTIONS[a.question].title)
            items.append(f'<li class="check"><strong>{title}.</strong> {_t(_judged(a))}'
                         + (f" Not judged:<ul>{why}</ul>" if why else "") + "</li>")
    return ('<section><h2>What we could judge</h2><p>For each thing we looked for: how much of your store we could '
            f'judge, and what we had to leave out.</p><ul class="list">{"".join(items)}</ul></section>')


# store_coverage.order_fields_refused and catalog_fields_refused (store_connector/orders_query.AUDIT_GROUPS,
# shopify_models.MENU_ADDRESS) -> what that means for the reader
REFUSED_FIELDS = {
    "line_variant": "Shopify did not tell us which product each order line is. So unpaid orders are shown one by one, "
                    "and we could not see whether a later paid order has the same items.",
    "line_gift_card": "Shopify did not tell us which order lines are gift cards. So orders with two or more discount "
                      "codes were left out.",
    "order_gateways": "Shopify did not tell us how each order was paid. An order can be paid with a gift card or store "
                      "credit, which is not money, so we give no dollar figure for any order.",
    "menu_item_url": "Shopify did not tell us the addresses of the menu links that were typed in. So we could not "
                     "judge any of them.",
    "order_changed": "Shopify did not tell us when each order last changed. So an order that came twice with different "
                     "content was left out.",
}


def _not_checked(rep: dict, accounts: dict[str, Account]) -> str:
    out, notes = [], R.without_figure_lines(rep)
    if rep["window"].get("lookback_limited_by_scope"):
        notes.append("Shopify gives us orders from the last 60 days only. Older orders were not read.")
    if (rep.get("payment_counts") or {}).get("customer_matching_not_covered"):
        notes.append("Shopify did not let us compare customers between orders, so unpaid and paid orders were matched "
                     "by their items only.")
    notes += [REFUSED_FIELDS.get(g, "Shopify did not give us one of the facts we asked for.")
              for g in rep.get("refused", ())]
    if notes:
        out.append(f'<ul class="list">{"".join(f"<li>{_t(n)}</li>" for n in notes)}</ul>')
    others = [_name(a["agent_id"]) for a in rep["agents"] if a["agent_id"] not in R.FIRST_REPORT_AGENTS]
    if others:
        out.append(f"<p>Not part of this first audit: {_t('; '.join(others))}.</p>")
    parts = [w for w, asked in (("orders", ("stacked_codes", "unpaid_orders")), ("products", ("unbuyable_products",)),
                                ("menus", ("dead_links",))) if any(q in accounts for q in asked)]
    out.append(f"<p>This audit read your {_and(parts)}. It does not test your checkout, your ads, your emails or your "
               "site's speed.</p>")
    return "".join(out)


def _and(parts: list[str]) -> str:
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]


def _period(rep: dict, zone: tzinfo) -> str:
    w = rep["window"]
    first = w.get("requested_start") if rep["window_basis"] == "requested_window" else w.get("oldest_order_read")
    start = _day(first, zone)
    end = _day(rep["taken_at"], zone)
    if start and end:
        return f"Orders from {start} to {end}" + (f" ({_n(rep['window_days'], 'day')})" if rep["window_days"] else "")
    return f"Store read on {end}" if end else "The dates of the orders read are not known"


def _answer(accounts: dict[str, Account]) -> str:
    read: dict[str, str] = {}
    for a in accounts.values():
        spec = QUESTIONS[a.question]
        read[spec.many] = _n(a.in_scope, spec.one, spec.many)
    found = [a for a in accounts.values() if a.found]
    whole = R.completeness(accounts)
    more = " See \u201cWhat we could judge\u201d below."
    if whole == "no":
        text = "We could not judge anything in it, so this report cannot say whether anything is wrong." + more
    elif found:
        text = f"We looked for {len(QUESTIONS)} kinds of problem and found {len(found)} of them."
        text += "" if whole == "yes" else " Some things we could judge only in part, or not at all." + more
    elif whole == "yes":
        text = (f"We looked for {len(QUESTIONS)} kinds of problem and found none. That is a real result: we could "
                "judge enough of your store for each of them.")
    else:
        text = ("We found nothing, but this is not an all-clear: some things we could judge only in part, or not at "
                "all." + more)
    return f'<p class="lead">{_t(f"We read {_and(list(read.values()))}. {text}")}</p>'


def _render(rep: dict, methods: dict[str, str], methodologies: dict[str, list[str]], row_cap: int,
            sample: bool, accounts: dict[str, Account]) -> str:
    rows: dict[str, list[dict]] = {}
    amounts: dict[tuple, int] = {}
    for r in rep["findings"]:
        rows.setdefault(r["agent_id"], []).append(r)
        if _amount(r):
            key = (r.get("entity_type") or "order", r["entity_id"])
            amounts[key] = amounts.get(key, 0) + 1
    zone, zone_text = _zone(rep.get("coverage_zone") or {})
    for r in rep["findings"]:
        r["zone"] = zone
        r["two_amounts"] = bool(_amount(r)) and amounts[(r.get("entity_type") or "order", r["entity_id"])] > 1
    found = [a for a in rep["agents"] if a["agent_id"] in rows]
    shop = f"{_t(rep['shop'], 200)}.myshopify.com"

    out = []
    if sample:
        out.append('<p class="sample">Sample with made-up data. This is not a real store, and none of these amounts '
                   "are real.</p>")
    out.append(f'<header><p class="by">Z Best Media store audit</p><h1><bdi>{shop}</bdi></h1>'
               f'<p class="soft">{_t(_period(rep, zone))}</p><p class="soft">{_t(zone_text)}</p></header>')
    groups = _groups(rep, methods, accounts)
    shares = _shares(groups, row_cap)
    out.append("<section><h2>The short answer</h2>" + _answer(accounts))
    if found:
        out.append(_summary(groups))
        if sum(len(g.totals) for g in groups) > 1:
            out.append('<p class="soft">There is no overall total on purpose. The amounts are of different kinds, or '
                       "can count the same order twice.</p>")
    out.append("</section>")
    if found:
        found_html = "".join(_found_section(g, methods, k) for g, k in zip(groups, shares))
        out.append(f"<section><h2>What we found</h2>{found_html}</section>")
    out.append(_judged_section(accounts))
    out.append(f"<section><h2>What we did not check</h2>{_not_checked(rep, accounts)}</section>")

    out.append("<section><h2>How to read the amounts</h2>"
               "<p>An amount without a mark is read directly from your store's records. An amount marked "
               "<strong>est.</strong> is an estimate. It rests on an assumption that we state with it, and it is only "
               "right if that assumption is.</p>"
               "<p>We never add up amounts from different checks, and we do not stretch them to a year. Where the "
               "data cannot support an amount, we give none.</p>"
               "<p>Shopify calls an order paid also when somebody marked it as paid by hand. We cannot tell that from "
               "money that came in, so an amount here can be about such an order.</p>")
    notes = [f"<li><strong>{_t(_name(a['agent_id']))}.</strong> {' '.join(_t(m) for m in methodologies[a['agent_id']])}"
             "</li>" for a in found if _totals(a)]
    if notes:
        out.append(f'<h3>How we worked it out</h3><ul class="list small">{"".join(notes)}</ul>')
    out.append("</section>")
    out.append("<section><h2>Your store and your customers</h2>"
               "<p>We only read. We made no change to your store, and we refuse any access that would let us.</p>"
               f"<p>Customer data: {_t(rep['customer_data'] or 'not stated')}.</p>"
               "<p>To open an order from this report in Shopify, look for the order whose web address ends with the "
               "number shown here. It is Shopify's own number, not the short one on the receipt. We name a product by "
               "its web address in your store, because we do not read product titles.</p>"
               "<p>To keep this report, print it or save it. Your private link stops working after a time.</p>"
               f'<p class="small">Proof of this audit: scan {_t(rep["scan_id"], 200)}, store read '
               f'{_t(rep["snapshot_id"], 200)}, taken {_t(_day(rep["taken_at"]) or "on an unknown date")} (UTC), '
               f'{_n(rep["ledger"]["scan_events"], "entry", "entries")} on our tamper-evident record, checked and '
               "unbroken.</p></section>")

    later = rep.get("paid_later", ())                       # render_html sets it, from the accounts and the note
    if found or later:
        out.append("<section><h2>Full list</h2><p>With Shopify's own number and in the check's own words.</p>")
        for g, share in zip(groups, shares):
            shown = g.rows[:share]
            every = (f"{len(g.rows):,}" if g.beyond is None
                     else g.things if g.agent["agent_id"] in R.PAYMENT_AGENT_TITLES
                     else f"the first {len(g.rows):,} of {g.things}")
            out.append(f"<h3>{_t(g.title)} ({_t(every)})</h3>")
            if shown:
                out.append('<ul class="rows">'
                           + "".join(_row_html(r, Told(_ident(r), "", _own_words(r))) for r in shown) + "</ul>")
            if len(shown) < len(g.rows):
                out.append(f"<p><strong>{_n(len(g.rows) - len(shown), 'more line is', 'more lines are')} not shown, "
                           "to keep this report readable.</strong> The amounts above include them. Ask us for the "
                           "complete list.</p>")
        if later:
            out.append(f"<h3>Unpaid orders with a later paid order ({len(later):,})</h3><p>We do not list these as "
                       "findings, because a later paid order has the same items. It may be the same buyer, or another "
                       f'one, so check them.</p><p class="small">{_t(_order_numbers(later), 10**6)}</p>')
        out.append("</section>")

    title = ("Sample: " if sample else "") + "Store audit"
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'{CSS_HASH}\'; '
            "base-uri 'none'; form-action 'none'\">"
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer">'
            '<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">'
            f'<meta name="generator" content="{HTML_VERSION}">'
            f"<title>{title}</title><style>{CSS}</style></head><body><main>" + "\n".join(out)
            + "</main></body></html>\n")


def render_html(scan: dict, *, sample: bool = False, max_bytes: int = MAX_HTML_BYTES) -> bytes:
    """The report's bytes for one scan result. Raises ``rr_report.ReportInputError`` for a result no client report
    may be made from. ``sample``: marks the page as made-up data (the CLI only; no route sets it)."""
    rep = R.first_report(scan)
    accounts = R.scan_accounts(scan)
    rep["coverage_zone"] = {"store_timezone": scan["store_coverage"].get("store_timezone")}
    refused = [scan["store_coverage"].get(k) or [] for k in ("order_fields_refused", "catalog_fields_refused")]
    if not all(isinstance(r, list) and all(isinstance(g, str) for g in r) for r in refused):
        raise R.ReportInputError("the list of refused fields is not readable")
    rep["refused"] = sorted({g for r in refused for g in r})
    rep["paid_later"] = R.paid_later(scan, accounts)
    rep["taken_at"] = scan["store_coverage"].get("taken_at")
    if not all(isinstance(rep[k], str) and rep[k] for k in ("scan_id", "shop", "snapshot_id")):
        raise R.ReportInputError("the scan does not name itself, its store or its store read")
    methods, texts = {}, {}
    for f in scan.get("findings") or []:
        methods[f["finding_id"]] = str(f.get("methodology_id") or "")
        texts.setdefault(f["agent_id"], set()).add(f["methodology"])
    methodologies = {a: sorted(v) for a, v in texts.items()}
    cap = MAX_LIST_ROWS
    while True:
        data = _render(rep, methods, methodologies, cap, sample, accounts).encode("utf-8")
        if len(data) <= max_bytes:
            return data
        if not cap:
            raise R.ReportInputError("the report does not fit its size limit")
        cap //= 2


def html_from_bytes(raw: bytes, *, client_id: str | None = None, sample: bool = False) -> bytes:
    """The report for the exact stored bytes of a scan result (of ``client_id``, when given). Every fault of the
    input is a ReportInputError."""
    try:
        scan = json.loads(raw, object_pairs_hook=R._no_duplicate_keys)
        if not isinstance(scan, dict):
            raise R.ReportInputError("the scan is not an object")
        if client_id is not None and scan.get("client_id") != client_id:
            raise R.ReportInputError("the scan belongs to another client")
        return render_html(scan, sample=sample)
    except R.ReportInputError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, IndexError, RecursionError) as exc:
        raise R.ReportInputError(f"the scan is not a scan result ({type(exc).__name__})") from None


def complete(raw: bytes) -> str:
    """``yes``, ``partly`` or ``no`` for the bytes ``html_from_bytes`` made a page of: how much of the audit's questions
    the store let us judge (rr_report.completeness). The person who releases the report sees it beside the page."""
    return R.completeness(R.scan_accounts(json.loads(raw)))
