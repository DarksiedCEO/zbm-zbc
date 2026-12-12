"""Lane L (eng-leak-45, Dec 11 2026), falcon class C4: with the coupon switch off, the client report JSON is main's.

The Dec 11 red team (rt-counterfeit, rr_report.py:186) found every report row gaining ``entity_type`` and
``period_label`` whatever the switch. This is the red team's probe (zz_aegis_report_probe.py) as a test: the same
switch-off store scan, rows compared with what main renders for it (key list, key order, and the sha256 of the rows
without finding ids, 315eb18b9af3c61d, measured on main 87e98a58 by the red team). A coupon row (switch on) still
carries both keys: the Markdown names the code and its onset day from them. Fake data only.
"""

from __future__ import annotations

import hashlib
import json

import rr_report
from test_store_api_report import AUTH, _stacked, client, order, simulate_scan, store  # noqa: F401  (fixtures)

MAIN_ROW_KEYS = ["finding_id", "agent_id", "entity_id", "evidence_class", "amount_usd", "classification",
                 "confidence", "cause", "methodology", "quotable", "also_claimed_by_another_agent"]
MAIN_ROWS_SHA = "315eb18b9af3c61d"


def test_switch_off_report_rows_are_mains_byte_for_byte(client, store):  # noqa: F811
    nodes = [_stacked(i) for i in range(1, 4)] + [order(i) for i in range(4, 40)]
    for i, n in enumerate(nodes):
        n["createdAt"] = f"2026-{'09' if i < 20 else '10'}-{(i % 20) + 1:02d}T10:00:00Z"
    store.fake.shops["acme-store"] = nodes
    assert client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH).status_code == 200
    rep = rr_report.build_report(simulate_scan(client, "acme"))
    assert rep["findings"]
    assert all(list(r) == MAIN_ROW_KEYS for r in rep["findings"])
    rows = [{k: v for k, v in r.items() if k != "finding_id"} for r in rep["findings"]]
    assert hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16] == MAIN_ROWS_SHA


def test_a_coupon_row_keeps_its_entity_type_and_onset_day():
    coupon = {"entity_type": "discount_code", "period_label": "2026-10-18"}
    assert rr_report._entity_fields(coupon) == coupon
    assert rr_report._entity_fields({"entity_type": "discount_code"}) == {"entity_type": "discount_code",
                                                                          "period_label": None}
    assert rr_report._entity_fields({"entity_type": "order", "period_label": "2026-10"}) == {}
    assert rr_report._entity_fields({"period_label": "2026-10"}) == {}
