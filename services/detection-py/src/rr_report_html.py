"""The client's Revenue Recovery report as one self-contained HTML file (audit job, state DOCUMENT; PLAN piece 4).

Input: one scan result. ``rr_report.build_report`` reads it first, so everything it refuses is refused here too (a
fixture scan, another client's finding, a ledger that did not verify, a check of unknown coverage).

Rules of this file:
  - Same result, same bytes: no clock, no random value, no order taken from a dict or from the scan's own list order.
    A change to the wording or layout changes the bytes, so it must change ``HTML_VERSION`` with it.
  - Self-contained: one inline stylesheet, no script, no link out, no picture, no font. The page's own
    Content-Security-Policy says the same, for the copy a client saves.
  - Store text (codes, titles, handles) is data: control, invisible and direction-changing characters are shown as
    U+FFFD, everything is escaped, and it only ever appears inside an element's text.
  - Money: figures of different kinds are never added, and there is no grand total. No yearly projection: a year's
    figure is more than the money that moved in the window. A check in ``NO_DOLLAR_AGENTS`` shows a count only:
    money that was never captured has not moved.
  - What was not checked is said, on the first screen and in its own section. "Found nothing" is only ever said of a
    check that ran.
  - Bounded: ``MAX_HTML_BYTES``. A very long list is cut, and the report says how many lines are missing; totals
    always cover every finding.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import unicodedata
from decimal import Decimal

import rr_report as R
from agents.discount_misuse import ASSUMPTION as ONE_CODE_ASSUMPTION
from zbm_schema.catalog import catalog_gaps

HTML_VERSION = "rr-html-1"
MAX_HTML_BYTES = 5 * 1024 * 1024        # DESIGN-audit-job.md section 6: the report's limit
MAX_LIST_ROWS = 2000                    # lines in the full list, all checks together
SHOWN_ROWS = 5                          # lines per group before the reader is sent to the full list
MAX_TEXT_CHARS = 1100                   # longer than any cause or method text the schema allows
NO_DOLLAR_AGENTS = frozenset(R.PAYMENT_AGENT_TITLES)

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
        "many shoppers met it, so we give no dollar figure.", ""),
    "failed-payments-v1": (
        "Payments that never completed",
        "Customers placed these orders, but the store never received the full payment. We give a count and no dollar "
        "figure, because money that was never collected has not moved.",
        "Open each order in Shopify. Where a payment is only authorized, capture it before it lapses. Otherwise ask "
        "the customer to pay, or cancel the order."),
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
# method of a finding -> (sub-heading, what the owner can do)
GROUP_TEXT: dict[str, tuple[str, str]] = {
    "bsf_dead_menu_link": ("Menu links that lead nowhere",
                           "Point each link to a live page, or remove it from the menu."),
    "bsf_empty_collection": ("Menu links to empty collections",
                             "Add products to the collection, or remove the link."),
    "bsf_unbuyable_product": ("Products shoppers can open but not buy",
                              "Restock them, allow sales while out of stock, or take them off the store."),
    "bsf_zero_price_variant": ("Items on sale for $0.00",
                               "Set the right price, unless you give the item away on purpose."),
}
ENTITY_NAMES = {"order": "Order", "product": "Product", "product_variant": "Variant", "menu_item": "Menu link",
                "sku": "SKU", "discount_code": "Code", "platform": "Platform", "subscription": "Subscription",
                "contract_term": "Contract term"}
EXCLUDED_TEXT = {
    "test_order": "test orders", "cancelled": "cancelled orders",
    "duplicate_in_read": "orders that appeared twice in the read",
    "money_format_or_currency": "orders not in US dollars, or with an amount we could not read",
    "partially_refunded": "orders with a partial refund", "refund_recorded": "orders with a refund",
    "line_items_over_cap": "orders with too many lines to read in full",
    "discount_applications_over_cap": "orders with too many discounts to read in full",
    "order_edited": "orders edited after they were placed",
    "line_items_refunded_or_removed": "orders with items refunded or removed",
    "non_code_discount_present": "orders with an automatic or manual discount",
    "shipping_discount_code_not_modelled": "orders with a shipping discount code",
    "targeted_discount_code_not_modelled": "orders with a code for selected items only",
    "per_item_fixed_discount_not_modelled": "orders with a fixed discount per item",
    "financial_status_authorized": "orders whose payment was only authorized",
    "financial_status_pending": "orders still waiting for payment",
    "financial_status_refunded": "refunded orders", "financial_status_voided": "orders with a voided payment",
    "financial_status_expired": "orders whose payment authorization expired",
}
CLASS_WORDS = {"OBSERVED": "read from your store's records", "ESTIMATED": "estimate",
               "MODELED": "estimate from a statistical model"}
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
    ".id{font-weight:600;overflow-wrap:anywhere;min-width:0}"
    ".list li{padding:.5rem 0;border-top:1px solid var(--rule);overflow-wrap:anywhere}"
    ".small{font-size:.9375rem;color:var(--soft);overflow-wrap:anywhere}"
    "@media (max-width:34rem){.sum .amt{text-align:left}}"
    "@media print{@page{margin:16mm}html{font-size:10pt}body{font-size:1rem}main{max-width:none;padding:0}"
    "h1{font-size:20pt}"
    "h2{font-size:14pt;margin-top:1.5rem}h3{font-size:12pt}.sum,.sample{print-color-adjust:exact;"
    "-webkit-print-color-adjust:exact}h2,h3,h4{break-after:avoid}li,.do,.sum{break-inside:avoid}}"
)
CSS_HASH = "sha256-" + base64.b64encode(hashlib.sha256(CSS.encode("utf-8")).digest()).decode("ascii")

_ZWJ = "\u200d"
_MARKS = "[\u0300-\u036f\u0483-\u0489\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]"
_MARK_RUN = re.compile(f"({_MARKS}{{4}}){_MARKS}+")        # at most four marks on one letter: text stays on its line
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def _t(value: object, limit: int = MAX_TEXT_CHARS) -> str:
    """Text for the inside of an element: made visible, bounded, escaped."""
    s = _MARK_RUN.sub(r"\1", str(value))
    cut = len(s) > limit
    s = "".join("\ufffd" if ch != _ZWJ and unicodedata.category(ch) in _HIDDEN else ch for ch in s[:limit])
    return html.escape(s, quote=True) + (" [shortened]" if cut else "")


def _count(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else many or one + 's'}"


def _day(ts: object) -> str | None:
    d = R._dt(ts)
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

_STACKED = re.compile(r"[0-9]+ discount codes on one order \((.*)\)\. The store recorded (\$[0-9,.]+) of discount from "
                      r"them; the most valuable code alone would have given at most (\$[0-9,.]+), so \$[^$]*",
                      re.DOTALL)


def _what(row: dict) -> str:
    """A finding's own sentence, without the assumption the check's text already states, and without any dollar
    amount for a check that must not show one."""
    text = row["cause"].replace(ONE_CODE_ASSUMPTION, "").strip()
    stacked = _STACKED.fullmatch(text) if row["agent_id"] == "discount-misuse-v1" else None
    if stacked:
        codes, given, best = stacked.groups()
        return f"Codes {codes} gave {given} together. The best single code would have given {best} at most."
    if row["agent_id"] in NO_DOLLAR_AGENTS and "$" in text:
        text = " ".join(s for s in re.split(r"(?<=[.;]) ", text) if "$" not in s) or "The payment never completed."
    return text


def _label(row: dict) -> str:
    kind = row.get("entity_type") or "order"
    if row["agent_id"] in R.REVENUE_AGENT_TITLES:
        return f"Store days from {row.get('period_label')}"
    ident = re.sub(r"^shopify-[a-z-]+-(?=[0-9]+$)", "", row["entity_id"])
    return f"{ENTITY_NAMES.get(kind, 'Item')} {ident}"


def _amount(row: dict) -> str | None:
    if row["amount_usd"] is None or row["agent_id"] in NO_DOLLAR_AGENTS:
        return None
    return R._amount_text(row)


def _row_html(row: dict) -> str:
    amount = _amount(row)
    both = (" Another check also flagged this one. Do not add the two amounts."
            if row["also_claimed_by_another_agent"] else "")
    return (f'<li><bdi class="id">{_t(_label(row), 300)}</bdi>'
            + (f'<span class="amt">{_t(amount)}</span>' if amount else "")
            + f'<span class="what" dir="ltr">{_t(_what(row))}{both}</span></li>')


def _sort_key(row: dict) -> tuple:
    amount = Decimal(row["amount_usd"]) if _amount(row) else Decimal(0)
    return (-amount, row["entity_id"], row["finding_id"])


# --- the sections ----------------------------------------------------------------------------------------------------

def _totals(agent: dict) -> list[tuple[str, str]]:
    """[(amount text, kind of figure)]: one entry per evidence class, never added together."""
    if agent["agent_id"] in NO_DOLLAR_AGENTS:
        return []
    return [(("" if c == "OBSERVED" else "est. ") + R._fmt(Decimal(agent[k])), CLASS_WORDS[c])
            for c, k in _CLASS_FIELDS if agent.get(k)]


def _things(rows: list[dict]) -> str:
    kinds = {r.get("entity_type") or "order" for r in rows}
    if kinds == {"order"}:
        return _n(len({r["entity_id"] for r in rows}), "order")
    if kinds == {"discount_code"}:
        return _n(len({r["entity_id"] for r in rows}), "code")
    return _n(len(rows), "place" if {r["agent_id"] for r in rows} <= set(R.CATALOG_AGENT_TITLES) else "finding")


def _summary(agents: list[dict], rows: dict[str, list[dict]]) -> str:
    items = []
    for a in agents:
        totals = _totals(a)
        amt = "".join(f'<div class="amt">{_t(text)}<span>{_t(kind)}</span></div>' for text, kind in totals) \
            or '<div class="amt"><span>no dollar figure</span></div>'
        items.append(f'<li><div class="name">{_t(_name(a["agent_id"]))}<span>{_things(rows[a["agent_id"]])}</span>'
                     f"</div><div>{amt}</div></li>")
    return f'<ul class="sum">{"".join(items)}</ul>'


def _groups(rows: list[dict], methods: dict[str, str]) -> list[tuple[str, list[dict]]]:
    by: dict[str, list[dict]] = {}
    for r in rows:
        m = methods.get(r["finding_id"], "")
        by.setdefault(m if m in GROUP_TEXT else "", []).append(r)
    order = [*GROUP_TEXT, ""]
    return [(m, sorted(by[m], key=_sort_key)) for m in order if m in by]


def _found_section(agent: dict, rows: list[dict], methods: dict[str, str]) -> str:
    aid = agent["agent_id"]
    _, meaning, action = CHECK_TEXT.get(aid, ("", "", ""))
    out = [f"<h3>{_t(_name(aid))}</h3>"]
    if meaning:
        out.append(f"<p>{_t(meaning)}</p>")
    for text, kind in _totals(agent):
        out.append(f'<p><span class="amt">{_t(text)}</span> on {_things(rows)} ({_t(kind)}).</p>')
    if not agent["covered"]:
        out.append(f"<p><strong>We saw only part of your store for this check.</strong> "
                   f"{_t(_sentence(agent['why']))}</p>")
    if action:
        out.append(f'<p class="do"><strong>What you can do.</strong> {_t(action)}</p>')
    for method, group in _groups(rows, methods):
        if method:
            title, fix = GROUP_TEXT[method]
            out.append(f'<h4>{_t(title)} ({len(group):,})</h4><p class="do"><strong>What you can do.</strong> '
                       f"{_t(fix)}</p>")
        out.append(f'<ul class="rows">{"".join(_row_html(r) for r in group[:SHOWN_ROWS])}</ul>')
        if len(group) > SHOWN_ROWS:
            out.append(f'<p class="soft">{_n(len(group) - SHOWN_ROWS, "more is", "more are")} in the full list at '
                       "the end of this report.</p>")
    return "".join(out)


def _payment_notes(pc: dict | None) -> list[str]:
    if not pc:
        return []
    out = []
    matched = sum(_count(v) for v in (pc.get("matched_to_paid") or {}).values())
    if matched:
        out.append(f"{_n(matched, 'unpaid order')} had a later paid order for the same items. Where that order came "
                   "soon after, we took the purchase as completed and did not list it. The later order may be another "
                   "customer's.")
    left = pc.get("left_out") if isinstance(pc.get("left_out"), dict) else {}
    unread = sum(_count(left.get(k)) for k in R.UNREAD_PAYMENT_REASONS)
    if unread:
        out.append(f"{_n(unread, 'unpaid order')} could not be read (not in US dollars, or an unreadable record). A "
                   "failed payment among them is not in this report.")
    if isinstance(pc.get("customer_matching_not_covered"), str) and pc["customer_matching_not_covered"]:
        out.append("Shopify did not let us compare customers between orders, so unpaid and paid orders were matched "
                   "by their items only.")
    return out


def _not_checked(rep: dict, missing: list[dict]) -> str:
    w, c = rep["window"], rep["counts"]
    out = []
    if missing:
        items = "".join(f"<li><strong>{_t(_name(a['agent_id']))}.</strong> {_t(_sentence(a['why']))}</li>"
                        for a in missing)
        out.append("<p>These checks had no data from your store, or only part of it. Where they found nothing, that is "
                   f'because we could not look, not because all is well.</p><ul class="list">{items}</ul>')
    notes = []
    if w.get("truncated_by"):
        notes.append("Your store has more orders than one read takes, so older orders were not read. The dates at the "
                     "top show what was.")
    if w.get("lookback_limited_by_scope"):
        notes.append("Shopify gives us orders from the last 60 days only. Older orders were not read.")
    excluded = c.get("orders_excluded") if isinstance(c.get("orders_excluded"), dict) else {}
    parts = [(_count(v), EXCLUDED_TEXT.get(k, str(k).replace("_", " "))) for k, v in sorted(excluded.items())
             if _count(v)]
    if parts:
        total = sum(k for k, _ in parts)
        notes.append(f"{_n(total, 'order')} left out of the discount check. "
                     + " ".join(f"{_sentence(text)[:-1]}: {k:,}." for k, text in parts))
    gaps = catalog_gaps(rep["catalog_counts"]) if rep["catalog_counts"] else []
    notes += [_sentence(g) for g in gaps]
    notes += _payment_notes(rep["payment_counts"])
    notes += [_plain(line) for fn, key in ((R._refund_lines, "refund_counts"), (R._revenue_lines, "revenue_counts"),
                                           (R._shipping_fee_lines, "shipping_fee_counts"))
              for line in fn(rep.get(key))]
    if notes:
        out.append("<h3>Left out of the checks that did run</h3>"
                   f'<ul class="list">{"".join(f"<li>{_t(n)}</li>" for n in notes)}</ul>')
    out.append("<p>This audit reads orders, products and menus. It does not test your checkout, your ads, your "
               "emails or your site's speed.</p>")
    return "".join(out)


def _period(rep: dict) -> str:
    w = rep["window"]
    start = _day(w.get("requested_start") if rep["window_basis"] == "requested_window" else w.get("oldest_order_read"))
    end = _day(rep["taken_at"])
    if start and end:
        return f"Orders from {start} to {end}" + (f" ({_n(rep['window_days'], 'day')})" if rep["window_days"] else "")
    return f"Store read on {end}" if end else "The dates of the orders read are not known"


def _answer(rep: dict, ran: list[dict], found: list[dict], missing: list[dict]) -> str:
    c, cc = rep["counts"], rep["catalog_counts"]
    read = []
    if "orders_read" in c:
        read.append(_n(_count(c["orders_read"]), "order"))
    if cc:
        read.append(_n(_count(cc.get("products_read")), "product"))
        read.append(_n(_count(cc.get("menu_items_read")), "menu link"))
    seen = f"We read {', '.join(read[:-1]) + ' and ' if len(read) > 1 else ''}{read[-1]}. " if read else ""
    if not ran and not found:
        text = "None of our checks could run on your store, so this report cannot say whether anything is wrong."
    elif not found:
        text = (f"We ran {_n(len(ran), 'check')} and found nothing wrong. That is a real result: where we could "
                "look, we saw no problem.")
    else:
        k = len({a["agent_id"] for a in ran + found})
        text = ("The one check we ran found something." if k == 1 else
                f"{'All' if len(found) == k else len(found)} {'' if len(found) == k else 'of the '}{k} checks we ran "
                "found something.")
    gap = (f" {_n(len(missing), 'check')} could not run on your full store. See "
           "\u201cWhat we did not check\u201d below." if missing else "")
    return f'<p class="lead">{_t(seen + text + gap)}</p>'


def _render(rep: dict, methods: dict[str, str], methodologies: dict[str, list[str]], row_cap: int,
            sample: bool) -> str:
    rows: dict[str, list[dict]] = {}
    for r in rep["findings"]:
        rows.setdefault(r["agent_id"], []).append(r)
    found = [a for a in rep["agents"] if a["agent_id"] in rows]
    ran = [a for a in rep["agents"] if a["covered"]]
    clean = [a for a in ran if a["agent_id"] not in rows]
    missing = [a for a in rep["agents"] if not a["covered"]]
    shop = f"{_t(rep['shop'], 200)}.myshopify.com"

    out = []
    if sample:
        out.append('<p class="sample">Sample with made-up data. This is not a real store, and none of these amounts '
                   "are real.</p>")
    out.append(f'<header><p class="by">Z Best Media store audit</p><h1><bdi>{shop}</bdi></h1>'
               f'<p class="soft">{_t(_period(rep))}</p></header>')
    out.append("<section><h2>The short answer</h2>" + _answer(rep, ran, found, missing))
    if found:
        out.append(_summary(found, rows))
        if sum(len(_totals(a)) for a in found) > 1:
            out.append('<p class="soft">There is no overall total on purpose. The amounts are of different kinds, or '
                       "can count the same order twice.</p>")
    out.append("</section>")
    if found:
        out.append("<section><h2>What we found</h2>"
                   + "".join(_found_section(a, rows[a["agent_id"]], methods) for a in found) + "</section>")
    if clean:
        no_orders = "orders_analysed" in rep["counts"] and not _count(rep["counts"]["orders_analysed"])
        items = "".join(
            f"<li><strong>{_t(_name(a['agent_id']))}.</strong> "
            + ("There were no orders to check." if no_orders and a["agent_id"] in R.AGENT_TITLES else "Nothing found.")
            + "</li>" for a in clean)
        out.append(f'<section><h2>Checked, nothing found</h2><ul class="list">{items}</ul></section>')
    out.append(f"<section><h2>What we did not check</h2>{_not_checked(rep, missing)}</section>")

    out.append("<section><h2>How to read the amounts</h2>"
               "<p>An amount without a mark is read directly from your store's records. An amount marked "
               "<strong>est.</strong> is an estimate. It rests on an assumption that we state next to it, and it is "
               "only right if that assumption is.</p>"
               "<p>We never add up amounts from different checks, and we do not stretch them to a year. Where the "
               "data cannot support an amount, we give none.</p>")
    notes = [f"<li><strong>{_t(_name(a['agent_id']))}.</strong> {' '.join(_t(m) for m in methodologies[a['agent_id']])}"
             "</li>" for a in found if _totals(a)]
    if notes:
        out.append(f'<h3>How we worked it out</h3><ul class="list small">{"".join(notes)}</ul>')
    out.append("</section>")
    out.append("<section><h2>Your store and your customers</h2>"
               "<p>We only read. We made no change to your store, and we refuse any access that would let us.</p>"
               f"<p>Customer data: {_t(rep['customer_data'] or 'not stated')}.</p>"
               "<p>To open an order from this report in Shopify, look for the order whose web address ends with the "
               "number shown here. It is Shopify's own number, not the short one on the receipt.</p>"
               "<p>To keep this report, print it or save it. Your private link stops working after a time.</p>"
               f'<p class="small">Proof of this audit: scan {_t(rep["scan_id"], 200)}, store read '
               f'{_t(rep["snapshot_id"], 200)}, taken {_t(_day(rep["taken_at"]) or "on an unknown date")} (UTC), '
               f'{_n(rep["ledger"]["scan_events"], "entry", "entries")} on our tamper-evident record, checked and '
               "unbroken.</p></section>")

    long_ = [a for a in found if any(len(g) > SHOWN_ROWS for _, g in _groups(rows[a["agent_id"]], methods))]
    if long_:
        out.append("<section><h2>Full list</h2>")
        left = row_cap
        for a in long_:
            all_rows = [r for _, g in _groups(rows[a["agent_id"]], methods) for r in g]
            shown = all_rows[:left]
            left -= len(shown)
            out.append(f"<h3>{_t(_name(a['agent_id']))} ({len(all_rows):,})</h3>")
            if shown:
                out.append(f'<ul class="rows">{"".join(_row_html(r) for r in shown)}</ul>')
            if len(shown) < len(all_rows):
                out.append(f"<p><strong>{_n(len(all_rows) - len(shown), 'more line is', 'more lines are')} not shown, "
                           "to keep this report readable.</strong> The amounts above include them. Ask us for the "
                           "complete list.</p>")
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
    rep = R.build_report(scan)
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
        data = _render(rep, methods, methodologies, cap, sample).encode("utf-8")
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
