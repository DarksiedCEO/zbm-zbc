"""Lane A, AEGIS Gremlin at 7d3687d (fix round 2 of 3): regressions for broken-store-flows-v1.

r5  each gap counter declares the checks it disables and its sentence is built from them (over-cap variants skip
    BSF-3 AND BSF-4), and the spec's gap table matches the registry;
r6  "blank" has one meaning (zbm_schema.catalog.is_blank): U+200B/U+FEFF are blank like U+3000/U+001C;
q06 a gap value of the wrong kind (negative, non-int, NaN, blank reason, non-bool flag) is refused, not read as
    "no gap" or as one gap; the report refuses such counts.

Fake Shopify only; builders shared with test_bsf_gremlin_round1.py. No network, no clock.
"""

from __future__ import annotations

import pathlib
import re

import pytest

import rr_report
from agents import broken_store_flows as bsf
from test_bsf_gremlin_round1 import _coll, _item, _not_checked, _prod, _scan, _shop, _translate, _var, client  # noqa: F401
from zbm_schema import catalog as C

SPEC = pathlib.Path(__file__).resolve().parents[3] / "docs" / "rr" / "broken-store-flows.md"


# ---- r5: the sentence names every check a gap disables ----------------------------------------------------------

def test_r5_over_cap_product_discloses_both_bsf3_and_bsf4(client, tmp_path, monkeypatch):  # noqa: F811
    product = _prod(1, variants=[_var(11 + i) for i in range(50)])
    product["variants"]["pageInfo"]["hasNextPage"] = True
    out = _scan(client, tmp_path, monkeypatch, _shop([product], [_coll(1)], []))
    (line,) = _not_checked(out["md"])
    for text in (line, out["entry"]["why"]):
        assert "1 products have more variants than were read" in text
        assert "being unbuyable (BSF-3)" in text and "a buyable $0.00 variant (BSF-4)" in text


def test_r5_the_check_list_is_the_agents_own():
    assert set(C.CATALOG_CHECKS) == set(bsf.METHODOLOGY_IDS)
    assert [C.CATALOG_CHECKS[m][0] for m in bsf.METHODOLOGY_IDS] == ["BSF-1", "BSF-2", "BSF-3", "BSF-4"]


@pytest.mark.parametrize("key", sorted(C.CATALOG_GAP_SPECS))
def test_r5_every_gap_sentence_names_exactly_the_checks_it_skips(key):
    gap = C.CATALOG_GAP_SPECS[key]
    assert gap.skips and set(gap.skips) <= set(C.CATALOG_CHECKS)
    sentence = gap.sentence(2)
    named = set(re.findall(r"\((BSF-[1-4])\)", sentence))
    assert named == {C.CATALOG_CHECKS[c][0] for c in gap.skips}


@pytest.mark.parametrize("key", sorted(C.CATALOG_GAP_SPECS))
def test_r5_the_spec_gap_table_matches_the_registry(key):
    rows = [line for line in SPEC.read_text(encoding="utf-8").splitlines() if line.startswith(f"| `{key}` |")]
    assert len(rows) == 1, key
    cells = [c.strip() for c in rows[0].strip("|").split("|")]
    assert cells[1] == C.CATALOG_GAP_SPECS[key].kind
    assert {c.strip() for c in cells[2].split(",")} == {C.CATALOG_CHECKS[c][0] for c in C.CATALOG_GAP_SPECS[key].skips}


# ---- r6: one notion of blank --------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["", " ", "\x1c", "　", "​", "﻿", "​ ﻿ "],
                         ids=["empty", "space", "u001c", "u3000", "u200b", "ufeff", "mixed"])
def test_r6_every_invisible_url_is_not_published(client, tmp_path, monkeypatch, url):  # noqa: F811
    shop = _shop([_prod(1, url=url)], [_coll(1)], [_item(1, "PRODUCT", "gid://shopify/Product/1")])
    out = _scan(client, tmp_path, monkeypatch, shop)
    assert out["snap"]["catalog"]["products"][0]["online_store_published"] is False
    assert [f["methodology_id"] for f in out["findings"]] == ["bsf_dead_menu_link"]


def test_r6_is_blank():
    for blank in ("", " \t\n", "​", "﻿", "　", "\x00\x1c"):
        assert C.is_blank(blank), repr(blank)
    for text in ("x", "https://shop.example.com/p", "​x"):
        assert not C.is_blank(text), repr(text)
    catalog, _ = _translate(_shop([_prod(1, url="​https://shop.example.com/p")], [], []))
    assert catalog.products[0].online_store_published is True


# ---- q06: wrong-kind gap values are refused ----------------------------------------------------------------------

@pytest.mark.parametrize("counts", [
    {"menu_items_unresolved": -2}, {"menu_items_unresolved": 1.5}, {"menu_items_unresolved": "3"},
    {"menu_items_unresolved": float("nan")}, {"menu_items_unresolved": True},
    {"products_truncated_by": ""}, {"products_truncated_by": " "}, {"products_truncated_by": "​"},
    {"products_truncated_by": 5}, {"products_truncated_by": True}, {"menu_items_capped": "yes"},
    {"menu_items_capped": -1}, {"menu_items_capped": None},
    {"products_read": -1}, {"collections_without_count": 1.0},
    {"new_counter": -1}, {"new_counter": 0.0}, {"new_counter": [1]}, {"new_counter": " "},
])
def test_q06_a_value_of_the_wrong_kind_is_refused(counts):
    with pytest.raises(C.CatalogCountsError):
        C.catalog_gaps(counts)


def test_q06_well_kinded_values():
    assert C.catalog_gaps({"menu_items_unresolved": 0, "products_truncated_by": None, "menu_items_capped": False}) \
        == []
    assert len(C.catalog_gaps({"products_truncated_by": "cost_budget", "menu_items_capped": True})) == 2
    assert C.catalog_gaps({"new_counter": 3}) == [C.UNRECOGNISED_GAP.format(n=1)]
    assert C.catalog_gaps({"products_truncated_by": 0, "menu_items_capped": 0}) == []
    assert C.CATALOG_GAPS["products_variants_over_cap"].format(n=4) == C.CATALOG_GAP_SPECS[
        "products_variants_over_cap"].sentence(4)


def test_q06_the_connector_and_the_report_refuse_wrong_kind_counts(client, tmp_path, monkeypatch):  # noqa: F811
    with pytest.raises(C.CatalogCountsError):
        C.check_counts_classified({"products_read": 1, "menu_items_unresolved": -1})
    out = _scan(client, tmp_path, monkeypatch, _shop([_prod(1)], [_coll(1)], []))
    scan = {"scan_id": "0" * 32, "client_id": "acme", "data_source": f"shopify:{out['snap']['snapshot_id']}",
            "as_of": out["snap"]["coverage"]["taken_at"], "findings": out["findings"], "overlapping_claims": {},
            "non_live_data_source": False, "ledger_events_created": 2, "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}, "store_snapshot_id": out["snap"]["snapshot_id"],
            "store_coverage": out["snap"]["coverage"],
            "agents_run": list(out["snap"]["coverage"]["agents"])}
    rr_report.build_report(scan)
    scan["store_coverage"]["catalog"]["products_variants_over_cap"] = -5
    with pytest.raises(rr_report.ReportInputError):
        rr_report.build_report(scan)
