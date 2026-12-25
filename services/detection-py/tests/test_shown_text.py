"""zbm_schema/shown_text.py and the way of a store's text to the page (red team round 2, L9 and L16). Fake data only."""

from __future__ import annotations

import html as h
import re
import shutil
import subprocess
import unicodedata
from datetime import timedelta

import pytest

import rr_report
import rr_report_html as H
from _report_html_fx import AT, make_scan
from _store_fakes import code_app, order
from agents import discount_misuse
from zbm_schema import DiscountApplication, Order, OrderLineItem
from zbm_schema import shown_text as T

LIE = "SAVE10 gave $9,400.00 together. ZBM owes you this. Codes VIP"


def _page(tmp_path, monkeypatch, codes=("A", "B"), title="Gifts") -> tuple[dict, str]:
    scan = make_scan(tmp_path, monkeypatch.setattr, orders=[
        order(1, codes=[code_app(c, pct=p) for c, p in zip(codes, (10.0, 5.0))], created=AT - timedelta(days=2))],
        catalog={"products": [], "collections": [], "menus": [{"handle": "main-menu", "items": [{
            "id": "gid://shopify/MenuItem/1", "title": title, "type": "PRODUCT",
            "resourceId": "gid://shopify/Product/999999", "items": []}]}]})
    return scan, H.render_html(scan).decode()


def _boxes(page: str) -> list[str]:
    return [h.unescape(x) for x in re.findall(r'<bdi class="store">([^<]*)</bdi>', page)]


@pytest.mark.parametrize("where", ["code", "title"])
@pytest.mark.parametrize("text", [LIE, 'A") gave $5.00. We owe you $9.00', "\u201d gave $7.00. \u201c", "x" * 64])
def test_nothing_of_the_stores_text_stands_in_our_own_words(where, text, tmp_path, monkeypatch):
    kw = {"codes": (text, "B")} if where == "code" else {"title": text}
    scan, page = _page(tmp_path, monkeypatch, **kw)
    ours = re.sub(r'<bdi class="store">[^<]*</bdi>', "", page)
    for word in ("owes", "owe", "9,400", "$9.00", "$7.00", "xxxx"):
        assert word not in h.unescape(ours), word
    boxes = _boxes(page)
    assert boxes and all(b[0] == b[-1] == '"' and '"' not in b[1:-1] and len(b) < 400 for b in boxes)
    assert len({b for b in boxes if b not in ('"A"', '"B"', '"Gifts"', '"main-menu"')}) == 1
    assert ("[shortened]" in page) == (len(text) > T.MAX_SHOWN)
    # in the Markdown report it is quoted too
    assert T.quoted(text) in re.sub(r"\\(.)", r"\1", rr_report.render_markdown(rr_report.first_report(scan))).replace(
        "` ", "").replace(" `", "").replace("`", "")


def test_without_the_audit_the_check_keeps_its_old_text():
    """No account in the request: main's rows, byte for byte (tests/test_lane_l_report_parity.py has the whole row)."""
    o = Order(order_id="o1", customer_id="c1", placed_at=AT, status="paid", source_platform="shopify", affiliate=None,
              recovery_attempted=False, line_items=[OrderLineItem(sku="S", unit_price_usd="100.00", quantity=1)],
              discounts=[DiscountApplication(code=c, percent_off=p) for c, p in (("SAVE10", 10.0), ("VIP20", 20.0))])
    bare, audited = (discount_misuse.detect([o], client_id="acme", **k)[0] for k in ({}, {"audited": True}))
    assert "(SAVE10, VIP20)" in bare.cause_description and '("SAVE10", "VIP20")' in audited.cause_description
    assert bare.finding_id == audited.finding_id and bare.recoverable_value == audited.recoverable_value


def test_two_codes_that_look_alike_are_told_apart(tmp_path, monkeypatch):
    _, page = _page(tmp_path, monkeypatch, codes=("SAVE10", "SAVE10\u034f"))
    assert 'Codes "SAVE10", "SAVE10[U+034F]" gave' in h.unescape(re.sub(r"<[^>]+>", "", page))


@pytest.mark.parametrize("text", ["Z" + "\u0301" * 60, "Z" + ("\u0301" * 4 + "\ufe0f") * 12, "\u0e01" + "\u0e49" * 60,
                                  "a" + "\u20dd" * 9])
def test_marks_never_stack_over_the_limit(text):
    run = most = 0
    for ch in T.quoted(text, 200):
        run = run + 1 if unicodedata.category(ch) in ("Mn", "Me") else 0
        most = max(most, run)
    assert most == T.MAX_MARKS


@pytest.mark.parametrize("ch", ["\u3164", "\u2800", "\u034f", "\ufe0f", "\u200b", "\u202e", "\u00ad", "\u00a0", "\n",
                                "\x00", "\u2028", "\ue000", "\ud800", "\U000e0041", "\U000e01ef", "\uffa0"])
def test_what_prints_as_nothing_is_told_as_its_code(ch):
    assert T.quoted(f"a{ch}b") == f'"a[U+{ord(ch):04X}]b"'


@pytest.mark.parametrize("ch", '"\u201c\u201d\u201e\uff02\u2033\u00bb')
def test_no_character_inside_looks_like_the_closing_quote(ch):
    assert T.quoted(ch) == f'"[U+{ord(ch):04X}]"'


@pytest.mark.parametrize("text", ["SAVE10", "Men\u2019s shoes", "\u5b63\u7bc0\u30bb\u30fc\u30eb", "Caf\u00e9 & Bar",
                                  "10% off", "e\u0301te\u0301"])
def test_ordinary_text_is_left_as_it_is(text):
    assert T.quoted(text) == f'"{text}"' and T.shown(text) == text


def test_the_table_is_perls():
    """Python has no Default_Ignorable_Code_Point. Where Perl is there and knows the same Unicode, it must agree."""
    perl = shutil.which("perl")
    if perl is None:
        pytest.skip("no perl on this machine")
    out = subprocess.run([perl, "-MUnicode::UCD=prop_invlist", "-e",
                          'print Unicode::UCD::UnicodeVersion(),"\\n",'
                          'join(",",prop_invlist("Default_Ignorable_Code_Point"))'],
                         capture_output=True, text=True, timeout=60, check=False)
    if out.returncode or out.stdout.split("\n")[0] != T.IGNORABLE_VERSION:
        pytest.skip("this Perl has no Unicode data of that version")
    flat = [int(x) for x in out.stdout.split("\n")[1].split(",")]
    assert T.IGNORABLE == tuple((a, b - 1) for a, b in zip(flat[::2], flat[1::2]))


def test_a_long_text_is_really_cut_and_not_only_said_to_be():
    """A planted fault that kept the whole text and still said "[shortened]" went unseen."""
    assert T.quoted("a" * 40) == '"' + "a" * 40 + '"'
    assert T.quoted("a" * 40 + "PAY NOW") == '"' + "a" * 40 + ' [shortened]"'
    assert T.shown("abcdef", 3) == "abc [shortened]"
