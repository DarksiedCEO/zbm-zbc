"""The client's HTML report (rr_report_html.py). The scans come from the real connector and detectors on a made-up
store (_report_html_fx.py). No network."""

from __future__ import annotations

import copy
import hashlib
import json
import random
import re
import subprocess
import sys
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path

import pytest

import rr_report
import rr_report_html as H
from _report_html_fx import make_scan, refit
from zbm_schema.shown_text import quoted

DISC, BSF, PAY = "discount-misuse-v1", "broken-store-flows-v1", "failed-payments-v1"


@pytest.fixture(scope="module")
def _scans(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    try:
        yield {"leaks": make_scan(tmp_path_factory.mktemp("leaks"), mp.setattr),
               "clean": make_scan(tmp_path_factory.mktemp("clean"), mp.setattr, clean=True)}
    finally:
        mp.undo()


@pytest.fixture
def scan(_scans):
    return copy.deepcopy(_scans["leaks"])


@pytest.fixture
def clean(_scans):
    return copy.deepcopy(_scans["clean"])


class Page(HTMLParser):
    VOID = {"meta", "br", "hr", "img", "link", "input", "base"}

    def __init__(self, data: bytes):
        super().__init__(convert_charrefs=True)
        self.tags, self.attrs, self.stack, self.parts, self.bad = [], [], [], [], []
        self.feed(data.decode("utf-8"))
        self.close()
        self.text = re.sub(r"\s+", " ", " ".join(self.parts))

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += [(tag, k, v) for k, v in attrs]
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.bad.append(tag)

    def handle_data(self, data):
        if not self.stack or self.stack[-1] not in ("style", "title"):
            self.parts.append(data)


def section(page: bytes, title: str) -> str:
    """The text of one <section> by its heading."""
    m = re.search(rf"<section><h2>{re.escape(title)}</h2>(.*?)</section>", page.decode(), re.DOTALL)
    return Page(m.group(1).encode()).text if m else ""


def finding(scan: dict, agent: str) -> dict:
    return next(f for f in scan["findings"] if f["agent_id"] == agent)


# ---- same result, same bytes ------------------------------------------------------------------------------------

def test_same_result_gives_the_same_bytes_whatever_the_order_of_lists_and_keys(scan):
    first = H.render_html(scan)
    assert H.render_html(copy.deepcopy(scan)) == first
    shuffled = json.loads(json.dumps(scan, sort_keys=True))
    random.Random(7).shuffle(shuffled["findings"])
    assert H.render_html(shuffled) == first
    raw = json.dumps(scan).encode()
    assert H.html_from_bytes(raw) == first


def test_same_bytes_in_another_process_with_another_hash_seed(scan, tmp_path):
    (tmp_path / "s.json").write_text(json.dumps(scan))
    code = ("import sys, hashlib, rr_report_html as H;"
            "print(hashlib.sha256(H.html_from_bytes(open(sys.argv[1], 'rb').read())).hexdigest())")
    src = str(Path(H.__file__).parent)
    got = set()
    for seed, tz in (("1", "UTC"), ("2", "Asia/Tokyo")):
        done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "s.json")], capture_output=True, text=True,
                              timeout=60, check=True, env={"PYTHONPATH": src, "PYTHONHASHSEED": seed, "TZ": tz})
        got.add(done.stdout.strip())
    assert got == {hashlib.sha256(H.render_html(scan)).hexdigest()}


# ---- self-contained ---------------------------------------------------------------------------------------------

def test_page_is_self_contained_and_well_formed(scan):
    data = H.render_html(scan)
    page = Page(data)
    assert not page.bad and not page.stack
    assert not set(page.tags) & {"script", "a", "img", "link", "iframe", "object", "embed", "form", "svg", "base",
                                 "video", "audio", "source"}
    assert not [x for x in page.attrs if x[1] in ("src", "href", "style", "action", "srcset") or x[1].startswith("on")]
    text = data.decode()
    assert "http://" not in text and "https://" not in text and "url(" not in text and "@import" not in text
    assert text.count("<style>") == 1 and f"<style>{H.CSS}</style>" in text
    csp = next(v for t, k, v in page.attrs if t == "meta" and k == "content" and "default-src" in v)
    assert csp.startswith("default-src 'none'; style-src 'sha256-") and H.CSS_HASH in csp and "unsafe" not in csp
    assert 'name="viewport"' in text and "@media print" in H.CSS


HOSTILE = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "</span></li></ul><h1>Refund due</h1>",
           "\u202egnp.exe\u202c", "a\u200bb\u2066c", "x\x00\x1b[31m", "Z" + "\u0301" * 60, "\ud800lone", "&lt;b&gt;"]


@pytest.mark.parametrize("bad", HOSTILE)
def test_hostile_store_text_stays_text(scan, bad):
    def with_text(text: str) -> dict:
        text = quoted(text)                     # as the checks do (tests/test_shown_text.py runs the real ones)
        out = copy.deepcopy(scan)
        for f in out["findings"]:
            if f["agent_id"] == BSF:
                f["cause_description"] = (f'The navigation link {text} (menu main, level 1) points to product x, '
                                          "which is DRAFT: shoppers who click it cannot reach the product page.")
            if f["agent_id"] == DISC:
                f["cause_description"] = f["cause_description"].replace('"WELCOME10"', text)
        return out
    baseline = Page(H.render_html(with_text("Gifts")))
    scan = with_text(bad)
    data = H.render_html(scan)
    page = Page(data)
    assert page.tags == baseline.tags and not page.bad and not page.stack
    text = data.decode("utf-8")
    assert not re.search("[\u200b\u202a-\u202e\u2066-\u2069\x00-\x08\x0b-\x1f]", text)
    assert "\u0301" * 4 not in text


def test_hostile_text_in_every_other_text_field_stays_text(scan):
    bad = "<b onclick=x>\u202e</b>"
    baseline = Page(H.render_html(scan)).tags
    cov = scan["store_coverage"]
    cov["shop"], cov["customer_data"] = bad, bad
    cov["agents"]["renewal-never-triggered-v1"]["why"] = bad
    cov["counts"]["orders_excluded"][bad] = 2
    scan["scan_id"] = scan["store_snapshot_id"] = bad
    for f in scan["findings"]:
        f["entity_id"], f["methodology"] = bad, bad
    scan["overlapping_claims"] = {}
    page = Page(H.render_html(scan))
    assert page.tags == baseline and page.text.count("<b onclick=x>") > 8


# ---- money --------------------------------------------------------------------------------------------------------

def test_the_only_amounts_shown_are_the_checks_own_totals_and_figures(scan):
    page = H.render_html(scan)
    disc = [Decimal(f["recoverable_value"]["amount_usd"]) for f in scan["findings"] if f["agent_id"] == DISC]
    assert len(disc) == 14
    total = f"est. ${sum(disc):,.2f}"
    assert total in section(page, "The short answer") and total in section(page, "What we found")
    assert re.findall(r"\$[0-9,.]+[0-9]", section(page, "The short answer")) == [total[5:], "$0.00"]
    assert "a year (" not in Page(page).text                       # no projection
    rep = rr_report.build_report(scan)
    assert rep["projections"] and all(rr_report._fmt(Decimal(p["amount_usd"])) not in page.decode()
                                      for p in rep["projections"])
    # every estimate says so
    for m in re.finditer(r'class="amt">([^<]*)<', page.decode()):
        assert m.group(1) == "" or m.group(1).startswith("est. $")


def test_failed_payments_show_a_count_and_never_a_dollar(scan):
    f = next(f for f in scan["findings"] if f["methodology_id"] == "fp_auth_uncaptured")
    assert f["recoverable_value"] is None and "77.77" not in f["cause_description"]
    page = H.render_html(scan)
    assert "3 orders get no dollar figure in any check" in section(page, "What we did not check")
    # and a scan kept from before Dec 24 2026, when the check still gave the amount
    f.update(evidence_class="OBSERVED", cause_description=f["cause_description"] + " Amount: $77.77.",
             recoverable_value={"amount_usd": "77.77", "classification": "observed", "confidence": "medium"})
    page = H.render_html(scan)
    assert "77.77" not in page.decode()
    text = section(page, "What we found")
    pay = text[text.index("Payments that never completed"):] + section(page, "Full list").split(
        "Payments that never completed")[1]
    assert "$" not in pay and "count and no dollar figure" in pay and pay.count("Order ") >= 3
    assert "Payments that never completed 3 unpaid orders no dollar figure" in section(page, "The short answer")


def test_kinds_of_figure_are_never_added(scan):
    fs = [f for f in scan["findings"] if f["agent_id"] == DISC][:2]
    scan["findings"] = fs
    for f, (cls, amount, label, conf) in zip(fs, (("OBSERVED", "100.01", "observed", "high"),
                                                  ("ESTIMATED", "20.02", "attributed", "medium"))):
        f["evidence_class"] = cls
        f["recoverable_value"] = {"amount_usd": amount, "classification": label, "confidence": conf}
    page = H.render_html(refit(scan))
    short = section(page, "The short answer")
    assert "$100.01 read from your store's records" in short and "est. $20.02 " in short
    assert "est. $100.01" not in short and "120.03" not in page.decode() and "no overall total" in short


def test_only_two_amounts_on_one_order_say_do_not_add(scan):
    """L15: it was said wherever two checks named one order, also where one of them gives no amount at all."""
    f = finding(scan, DISC)
    other = next(f for f in scan["findings"] if f["agent_id"] == PAY)
    other["entity_id"] = f["entity_id"]                        # an unpaid order never has an amount
    assert "Do not add the two amounts." not in Page(H.render_html(scan)).text
    rep = rr_report.first_report(scan)
    flow = next(r for r in rep["findings"] if r["agent_id"] == BSF)
    flow.update(entity_type="order", entity_id=f["entity_id"], amount_usd="1.00", evidence_class="ESTIMATED")
    text = Page(H._render({**rep, "taken_at": scan["as_of"], "paid_later": []}, {},
                          {a: [] for a in (DISC, BSF, PAY)}, 100, False,
                          rr_report.scan_accounts(scan)).encode()).text
    assert "Do not add the two amounts." in text


# ---- what was and was not checked ------------------------------------------------------------------------------------

def test_a_check_outside_this_audit_gets_one_line_and_no_reason(scan):
    page = H.render_html(scan)
    text = section(page, "What we did not check")
    outside = [aid for aid in scan["store_coverage"]["agents"] if aid not in rr_report.FIRST_REPORT_AGENTS]
    line = text[text.index("Not part of this first audit:"):].split(". ")[0]
    assert len(outside) == 7 and all(H.CHECK_TEXT[aid][0] in line for aid in outside)
    assert not any(c["why"] in Page(page).text for c in scan["store_coverage"]["agents"].values())


def test_a_clean_result_is_said_plainly_and_only_for_what_was_judged(clean):
    page = H.render_html(clean)
    assert not clean["findings"] and H.complete(json.dumps(clean).encode()) == "yes"
    assert "We looked for 6 kinds of problem and found none. That is a real result" in section(page, "The short answer")
    assert not section(page, "What we found")
    ok = section(page, "What we could judge")
    assert ok.count("Nothing found in ") == 6 and "Affiliate" not in ok and "Not judged" not in ok


def _without(scan: dict, agent: str) -> dict:
    scan["agents_run"].remove(agent)
    scan["accounts"] = [a for a in scan["accounts"] if a["question"] not in H.questions_of(agent)]
    scan["findings"] = [f for f in scan["findings"] if f["agent_id"] != agent]
    return scan


@pytest.mark.parametrize("change", [
    lambda s: s.pop("accounts"), lambda s: s.update(accounts=[]), lambda s: s["accounts"].pop(),
    lambda s: s["accounts"].append(s["accounts"][0]), lambda s: s["accounts"][0].update(found=None, listed=None),
    lambda s: s["accounts"][0].update(read=10**5), lambda s: s["accounts"][0].update(listed=0),
    lambda s: s["accounts"][0]["left_out"].append({"word": "a_new_reason", "n": 1}),
    lambda s: s["agents_run"].remove(DISC), lambda s: s["findings"].pop()])
def test_a_result_whose_accounts_do_not_fit_is_refused(scan, change):
    H.render_html(scan)
    change(scan)
    with pytest.raises(rr_report.ReportInputError):
        H.render_html(scan)


@pytest.mark.parametrize("agent, title", [(DISC, "Discount codes used together"), (BSF, "Dead ends in your store"),
                                          (PAY, "Payments that never completed")])
def test_a_promised_check_that_never_ran_is_named(clean, agent, title):
    page = H.render_html(_without(clean, agent))
    assert f"{title}. Not checked. We did not read this part" in section(page, "What we could judge")
    assert "this is not an all-clear" in section(page, "The short answer") and "real result" not in Page(page).text
    assert H.complete(json.dumps(clean).encode()) == "partly"


def test_nothing_ran_is_refused(clean):
    clean["agents_run"], clean["accounts"] = [], []
    with pytest.raises(rr_report.ReportInputError):
        H.render_html(clean)


def test_no_orders_is_said_not_called_clean(clean):
    for a in clean["accounts"]:
        a.update(read=0, looked_at=0)
    page = H.render_html(clean)
    text = section(page, "What we could judge")
    assert "There were no orders to look at." in text and "othing found" not in text
    assert "We could not judge anything in it" in section(page, "The short answer")
    assert H.complete(json.dumps(clean).encode()) == "no"


def test_a_store_read_for_its_orders_only(scan):
    page = H.render_html(_without(_without(scan, BSF), PAY))
    short = section(page, "The short answer")
    assert "We read 44 orders. We looked for 6 kinds of problem and found 1 of them." in short
    assert "This audit read your orders. It does not test" in section(page, "What we did not check")


def test_a_read_cut_short_is_said(scan):
    scan["store_coverage"]["window"].update(truncated_by="max_orders", lookback_limited_by_scope=True)
    scan["store_coverage"]["payments"].update(customer_matching_not_covered="customer_field_access_denied")
    for a in scan["accounts"]:
        a["cut_by"] = {"stacked_codes": "max_orders", "unpaid_orders": "max_orders"}.get(a["question"], "max_items")
    page = H.render_html(scan)
    assert section(page, "What we could judge").count("so we did not read all of them.") == 6
    text = section(page, "What we did not check")
    assert "last 60 days only" in text and "did not let us compare customers" in text
    assert "Some things we could judge only in part" in section(page, "The short answer")
    assert "Orders from October 4, 2026 to December 1, 2026" in Page(page).text
    assert H.complete(json.dumps(scan).encode()) == "partly"


def test_the_page_takes_no_count_from_the_coverage_note(scan):
    """Every number about a check comes from its account: change every other count and no word of the page moves."""
    page = H.render_html(scan)
    cov = scan["store_coverage"]
    cov["counts"].update(orders_read=77_701, orders_analysed=77_702, orders_excluded={"cancelled": 77_703})
    cov["payments"].update(orders_checked=77_704, matched_to_paid={"authorized": 77_705},
                           left_out={"cancelled": 77_706})
    cov["catalog"].update(products_read=77_707, menu_items_read=77_708, menu_items_unresolved=77_709)
    assert H.render_html(scan) == page


# ---- refusals and limits ---------------------------------------------------------------------------------------------

def _set(path, value):
    def change(s):
        *head, last = path
        for k in head:
            s = s[k]
        s[last] = value
    return change


@pytest.mark.parametrize("change", [
    _set(("ledger_verify",), {"valid": False}), _set(("data_source",), "fixtures"),
    _set(("non_live_data_source",), True), _set(("findings", 0, "client_id"), "someone-else"),
    _set(("findings", 0, "recoverable_value"), None), _set(("agents_run",), None), _set(("scan_id",), None),
    _set(("store_snapshot_id",), ""), _set(("store_coverage", "shop"), None),
    _set(("store_coverage", "taken_at"), "yesterday"), _set(("store_coverage", "agents", DISC), {"covered": "no"}),
    _set(("findings",), 7), _set(("findings", 0, "entity_id"), 5), _set(("store_coverage", "window"), "x")])
def test_a_result_no_report_may_be_made_from_is_refused(scan, change):
    change(scan)
    with pytest.raises(rr_report.ReportInputError):
        H.html_from_bytes(json.dumps(scan).encode())


@pytest.mark.parametrize("raw", [b"", b"[]", b"null", b"{", b"\xff\xfe", b'{"a":1,"a":2}', b"[" * 200_000, b"{}"])
def test_bytes_that_are_not_a_scan_are_refused(raw):
    with pytest.raises(rr_report.ReportInputError):
        H.html_from_bytes(raw)


def many(scan: dict, n: int) -> dict:
    f = finding(scan, DISC)
    scan["findings"] = [{**f, "finding_id": f"rrf1-{i:040x}", "entity_id": f"shopify-order-{i}",
                         "recoverable_value": {**f["recoverable_value"], "amount_usd": "1.00"}} for i in range(n)]
    return scan


def test_a_long_list_is_cut_and_the_report_says_so_while_totals_cover_all(scan):
    page = H.render_html(refit(many(scan, H.MAX_LIST_ROWS + 123)))
    text = Page(page).text
    assert "123 more lines are not shown" in text and f"est. ${H.MAX_LIST_ROWS + 123:,}.00" in text
    assert section(page, "Full list").count("est. $1.00") == H.MAX_LIST_ROWS


def test_a_report_over_its_size_limit_drops_lines_never_the_limit(scan):
    many(scan, 1500)
    for f in scan["findings"]:
        f["cause_description"] = "&" * 1024
    big = len(H.render_html(refit(scan)))
    small = H.render_html(refit(scan), max_bytes=big // 3)
    assert len(small) <= big // 3 and "not shown, to keep this report readable" in small.decode()
    assert "est. $1,500.00" in small.decode()
    with pytest.raises(rr_report.ReportInputError):
        H.render_html(refit(scan), max_bytes=1000)


def test_sample_is_marked_and_a_real_report_is_not(scan):
    assert "Sample with made-up data" in H.render_html(scan, sample=True).decode()
    assert "Sample" not in H.render_html(scan).decode()


# ---- plain words, weight, order -------------------------------------------------------------------------------------

LINK = 'The navigation link "{}" (menu main-menu, level 2) points to {}'
PLAIN = [
    ("bsf_dead_menu_link", LINK.format("Gifts", "product blue-mug, which is DRAFT: shoppers who click it cannot reach "
                                       "the product page."), "Gifts", "a product that is still a draft"),
    ("bsf_dead_menu_link", LINK.format("Gifts", "product blue-mug, which is ARCHIVED: shoppers who click it cannot "
                                       "reach the product page."), "Gifts", "a product that is archived"),
    ("bsf_dead_menu_link", LINK.format("Gifts", "product blue-mug, which is not published to the Online Store: "
                                       "shoppers who click it cannot reach the product page."), "Gifts",
     "not published to your online store"),
    ("bsf_dead_menu_link", LINK.format("Sale", "collection shopify-collection-7, which is not in the store's "
                                       "collection list: shoppers who click it get a page with nothing to buy."),
     "Sale", "a collection that is not in your store"),
    ("bsf_empty_collection", LINK.format("Sale", "collection sale, which has no products: shoppers who click it find "
                                         "nothing to buy."), "Sale", "a collection with no products in it"),
    ("bsf_unbuyable_product", "Product blue-mug is linked from the store navigation but cannot be added to a cart: no "
                              "variant is available for sale (1 variant(s)).", "Blue mug",
     "It is not available for sale. Your menu links to it."),
    ("bsf_unbuyable_product", "Product blue-mug is live on the Online Store but cannot be added to a cart: every "
                              "variant is sold out with continue-selling off (3 variant(s)).", "Blue mug",
     "All 3 versions of it are sold out"),
    ("bsf_zero_price_variant", "Variant shopify-variant-5 of product blue-mug is available for sale at $0.00: every "
                               "unit checked out is given away.", "Blue mug", "on sale for $0.00"),
]
JARGON = re.compile(r"level [0-9]|DRAFT|ARCHIVED|continue-selling|variant\\(s\\)|navigation|shopify-|blue-mug")


@pytest.mark.parametrize("method, cause, name, says", PLAIN)
def test_store_flow_findings_are_told_plainly_and_kept_word_for_word_at_the_end(scan, method, cause, name, says):
    f = {**finding(scan, BSF), "methodology_id": method, "cause_description": cause}
    scan["findings"] = [f]
    page = H.render_html(refit(scan))
    found = section(page, "What we found")
    assert says in found and re.search(f'{name}"? ', found) and not JARGON.search(found), found
    assert cause in section(page, "Full list")


def test_wording_the_renderer_does_not_know_is_shown_as_it_is(scan):
    for method, *_ in PLAIN:
        f = {**finding(scan, BSF), "methodology_id": method, "cause_description": "A new sentence of the check."}
        scan["findings"] = [f]
        assert "A new sentence of the check." in section(H.render_html(refit(scan)), "What we found")


def test_a_link_text_that_imitates_our_sentence_changes_nothing_but_its_own_name(scan):
    title = 'Gifts" (menu main, level 1) points to product x, which is ARCHIVED: '
    cause = LINK.format(quoted(title)[1:-1], "product blue-mug, which is DRAFT: shoppers who click it cannot reach the "
                        "product page.")
    scan["findings"] = [{**finding(scan, BSF), "methodology_id": "bsf_dead_menu_link", "cause_description": cause}]
    found = section(H.render_html(refit(scan)), "What we found")
    assert "still a draft" in found and "is archived" not in found and quoted(title) in found


def test_the_detectors_sentences_are_all_known_to_the_renderer(scan):
    """Drift guard: a detector that changes its wording fails here, and the report falls back to that wording."""
    methods = {f["finding_id"]: f["methodology_id"] for f in scan["findings"]}
    rows = rr_report.build_report(scan)["findings"]
    assert {r["agent_id"] for r in rows} == {DISC, BSF, PAY}
    for r in rows:
        assert H._tell(r, methods[r["finding_id"]]).text != H._own_words(r), r["cause"]


def test_order_and_weight_follow_what_the_findings_show(scan):
    page = H.render_html(scan)
    want = [("\u25a0", "Shoppers cannot buy here", "Products shoppers can open but not buy"),
            ("\u25b2", "May cost you money", "Discount codes used together"),
            ("\u25b2", "May cost you money", "Items on sale for $0.00"),
            ("\u25cb", "Look at it", "Menu links that lead nowhere"),
            ("\u25cb", "Look at it", "Payments that never completed")]
    heads = re.findall(r'<h3>([^<]*)</h3><p class="weight"><span aria-hidden="true">(.)</span> ([^<]*)</p>',
                       page.decode())
    assert [(shape, words, title) for title, shape, words in heads] == want
    short = section(page, "The short answer")
    assert [short.index(t) for *_, t in want] == sorted(short.index(t) for *_, t in want)
    assert "The order: first where shoppers cannot buy" in short and "It is not a score." in short


def test_a_check_with_no_figure_and_no_rule_is_only_a_thing_to_look_at(scan):
    scan["findings"] = [f for f in scan["findings"] if f["agent_id"] == PAY]
    found = section(H.render_html(refit(scan)), "What we found")
    assert "Look at it" in found and "May cost" not in found and "cannot buy" not in found


def _luminance(colour: str) -> float:
    colour = "".join(c * 2 for c in colour) if len(colour) == 3 else colour
    v = [int(colour[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in v)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("text", ["ink", "soft", "deep"])
def test_every_text_colour_meets_wcag_aa_on_every_ground(text):
    colours = dict(re.findall(r"--([a-z]+):#([0-9a-f]{6})", H.CSS))
    for ground in ("ffffff", colours["wash"], "fff3c4"):
        a, b = sorted((_luminance(colours[text]), _luminance(ground)))
        assert (b + 0.05) / (a + 0.05) >= 4.5, (text, ground)
