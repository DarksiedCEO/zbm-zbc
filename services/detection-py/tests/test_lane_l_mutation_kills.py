"""Lane L mutation kills (eng-leak-26): tests for the 25 survivors of GitHub run 48283151519 at lane head 8191d59
(docs/rr/mutation-lane-l.md on claude/rr-mutation-3-20261209; MUT-L-01..25 in /home/claude/briefs/coupon-findings.md).

Written from docs/rr/coupon-leaks.md, not from the mutants: each test states the documented behaviour and drives a
real entrypoint (fake Shopify -> POST /stores/sync -> POST /stores/snapshot -> POST /agents/coupon-leaks/detect ->
rr_report) wherever the behaviour is visible there. Tests only; no production code is changed (Lane L is at its
3-round AEGIS cap). Fake data only: no real shop, code, customer or amount; no network.

Equivalent mutants (argued, not tested): MUT-L-04, MUT-L-05, MUT-L-10 -- see the note at the end of this file.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api
import rr_report
from _store_fakes import NOW, TOKEN, AllowCompliance, Clock, FakeShopify, MemoryLedger, conn, write_connections, \
    write_secret
from agents import coupon_leaks as cl
from conftest import TEST_SERVICE_TOKEN
from store_connector import coupons as sc
from store_connector.service import StoreService
from test_lane_l_support import Nodes, at, flat, pct, use
from zbm_schema.coupons import CouponLeakRules, CouponUse


@pytest.fixture(autouse=True)
def _coupon_claim_ledger(monkeypatch):
    """docs/rr/coupon-leaks.md section 6: the route reports only through the claim book; one in-memory ledger."""
    from _coupon_ledger import use_memory_claim_book
    return use_memory_claim_book(monkeypatch, api)


AUTH = {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
ROUTE = "/agents/coupon-leaks/detect"
AGENT = "coupon-leaks-v1"
# A baseline the defaults accept: 6 uses on days 10..60 (>= 21 baseline days, >= 5 uses).
BASE_DAYS = (60, 50, 40, 30, 20, 10)


@pytest.fixture
def client() -> TestClient:
    return TestClient(api.app)


def _snapshot(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, nodes: list[dict]) -> dict:
    """Sync and snapshot a fake Shopify store with the coupon-check switch on; the snapshot JSON."""
    fake = FakeShopify(orders=nodes, any_age=True)
    tok = write_secret(tmp_path, "t", TOKEN)
    svc = StoreService(connections_file=write_connections(tmp_path, [conn("acme", "acme-store", tok)]),
                       ledger=MemoryLedger(), transport=fake.transport, monotonic=Clock().monotonic,
                       sleep=Clock().sleep, now=lambda: NOW, compliance=AllowCompliance(), coupon_checks_enabled=True)
    monkeypatch.setattr(api, "STORE", svc)
    r = client.post("/stores/sync", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    r = client.post("/stores/snapshot", json={"client_id": "acme"}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def _detect(client: TestClient, rows: list[dict], *, as_of: str | None = None, rules: dict | None = None):
    body: dict = {"client_id": "acme", "as_of": as_of or NOW.isoformat(), "coupon_uses": rows}
    if rules is not None:
        body["rules"] = rules
    return client.post(ROUTE, json=body, headers=AUTH)


def _findings(client: TestClient, rows: list[dict], **kw) -> list[dict]:
    r = _detect(client, rows, **kw)
    assert r.status_code == 200, r.text
    return r.json()["findings"]


def _rows(records: list[CouponUse]) -> list[dict]:
    return [r.model_dump(mode="json") for r in records]


def _report_row(snap_or_none: dict | None, findings: list[dict]) -> dict:
    scan = {"scan_id": "c" * 32, "client_id": "acme", "data_source": "shopify:snap-test", "as_of": NOW.isoformat(),
            "findings": findings, "overlapping_claims": {}, "non_live_data_source": False,
            "ledger_events_created": len(findings), "ledger_events_already_present": 0,
            "ledger_verify": {"valid": True}}
    if snap_or_none is not None:
        scan["store_snapshot_id"] = snap_or_none["snapshot_id"]
        scan["store_coverage"] = snap_or_none["coverage"]
        scan["agents_run"] = list(snap_or_none["coverage"]["agents"])
    rep = rr_report.build_report(scan)
    return next(a for a in rep["agents"] if a["agent_id"] == AGENT)


def _surge_store(code: str, *, surge_codes, surge_n: int = 25, **surge_kw) -> Nodes:
    """Baseline: one sole-code use of ``code`` on each of BASE_DAYS. Surge: ``surge_n`` orders on days 1..5 with
    ``surge_codes`` (a list of code applications), extra node fields in ``surge_kw``."""
    nb = Nodes()
    for d in BASE_DAYS:
        nb.add(at(d, hour=9), [pct(code)])
    for i in range(surge_n):
        nb.add(at(1 + i % 5, hour=1 + i // 5), surge_codes(), **surge_kw)
    return nb


# ---- 1. MUT-L-11: an order with more discount applications than one page holds is left out and disclosed --------

def _over_cap(node: dict) -> dict:
    node["discountApplications"]["pageInfo"]["hasNextPage"] = True
    return node


def test_order_with_more_discount_applications_than_one_page_is_left_out_and_disclosed(client, monkeypatch, tmp_path):
    # 25 surge orders of LEAKY whose discountApplications page says "there are more": their full code list is not
    # in the read, so none of their codes may be counted (spec section 4: counts are only of what was read whole).
    nb = _surge_store("LEAKY", surge_codes=lambda: [pct("LEAKY")])
    for node in nb.nodes[len(BASE_DAYS):]:
        _over_cap(node)
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    cov = snap["coverage"]["coupon_uses"]
    assert cov["left_out"] == {"discount_applications_over_cap": 25}
    assert cov["uses"] == len(snap["coupon_uses"]) == len(BASE_DAYS)
    assert cov["orders_with_codes"] == len(BASE_DAYS)
    # Not counted, so the six baseline uses alone are no surge: no finding, and the report row says covered, 0.
    findings = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    assert findings == []
    row = _report_row(snap, findings)
    assert row["covered"] and row["findings"] == 0


# ---- 2. continue -> break: one bad record must not stop the scan of every record after it ----------------------

def test_a_bad_code_before_a_good_one_on_one_order_does_not_hide_the_good_one(client, monkeypatch, tmp_path):
    # MUT-L-15. One order carries a 65-char code (over DISCOUNT_CODE_MAX_CHARS), then a non-printable one, then a
    # good one. Both bad codes are counted as discount_code_format; the good code is still read as a use.
    nb = Nodes()
    nb.add(at(2), [flat("X" * 65, "1.00"), flat("BAD\u0007", "1.00"), pct("GOODCODE")])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    cov = snap["coverage"]["coupon_uses"]
    assert cov["left_out"] == {"discount_code_format": 2}
    assert [r["code"] for r in snap["coupon_uses"]] == ["GOODCODE"]


def test_a_bad_code_on_every_surge_order_still_lets_the_surge_be_found(client, monkeypatch, tmp_path):
    # MUT-L-15 end to end: every surge order leads with a malformed code. The real code's surge is still found.
    nb = _surge_store("STEADYLEAK", surge_codes=lambda: [flat("Y" * 65, "2.00"), pct("STEADYLEAK")])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    assert snap["coverage"]["coupon_uses"]["left_out"] == {"discount_code_format": 25}
    findings = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    assert [(f["entity_id"], f["period_label"]) for f in findings] == [("STEADYLEAK", "2026-10-19")]
    assert "redeemed 25 times" in findings[0]["cause_description"]


def _surge_records(code: str, tag: str | None = None) -> list[CouponUse]:
    """Six baseline uses (BASE_DAYS) and 25 surge uses on days 1..5: the onset is day 5, 2026-10-19."""
    t = tag or code.strip()
    base = [use(code, d, oid=f"ll26-{t}-b{d}") for d in BASE_DAYS]
    return base + [use(code, 1 + i % 5, hour=1 + i // 5, oid=f"ll26-{t}-s{i}") for i in range(25)]


@pytest.mark.parametrize("first", [
    pytest.param(lambda: use("FUTURE", -2, oid="ll26-future"), id="future_dated_same_code"),
    pytest.param(lambda: use("FUTURE", 401, oid="ll26-ancient"), id="older_than_400_days"),
])
def test_an_ignored_use_listed_first_does_not_stop_the_scan(client, first):
    # Spec section 2: uses after as_of, or more than 400 days before it, are ignored -- that one record only.
    records = [first()] + _surge_records("FUTURE")
    findings = _findings(client, _rows(records))
    assert [(f["entity_id"], f["period_label"]) for f in findings] == [("FUTURE", "2026-10-19")]
    assert "redeemed 25 times" in findings[0]["cause_description"]
    assert "against 6 times" in findings[0]["cause_description"]


def test_a_blank_code_listed_first_does_not_stop_the_scan_of_other_codes():
    # MUT-L-08 (coupon_leaks.py:308, the `if not key: continue`; the mutation note's "future-dated" reading is the
    # line above). A whitespace-only code passes the connector's checks (printable, 1..64 chars) and groups under
    # the empty key, which detect() skips. A caller passing a whole read to detect() must still get every other
    # code's findings. The route groups per code key before calling detect(), so it cannot show this.
    records = [use("   ", 1, oid="ll26-blank")] + _surge_records("AFTERBLANK")
    findings = cl.detect(records, client_id="acme", as_of=NOW)
    assert [(f.entity_id, f.period_label) for f in findings] == [("AFTERBLANK", "2026-10-19")]


# ---- 3. MUT-L-09: sole-code amounts of $1.00 or less are kept (the spec has no $1 floor) -----------------------

def test_sole_code_amounts_at_99_cents_one_dollar_and_101_cents_are_all_kept(client, monkeypatch, tmp_path):
    # docs/rr/coupon-leaks.md section 3: the figure uses "the discount Shopify recorded for this code" on sole-code,
    # fully attributable orders. Any positive recorded amount counts; nothing says amounts of $1.00 or less drop.
    nb = Nodes()
    for i, amount in enumerate(("0.99", "1.00", "1.01")):
        nb.add(at(3, hour=1 + i), [flat(f"EDGE{i}", amount)])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    got = {r["code"]: r["sole_code_discount_usd"] for r in snap["coupon_uses"]}
    assert got == {"EDGE0": "0.99", "EDGE1": "1.00", "EDGE2": "1.01"}
    assert snap["coverage"]["coupon_uses"]["uses_with_exact_amount"] == 3


def test_a_surge_of_one_dollar_discounts_gets_its_estimated_figure(client, monkeypatch, tmp_path):
    # 25 sole-code $1.00 uses in the episode; the figure is the recorded $25.00 times the share above the earlier
    # rate, (k*d - b*L)/(k*d), floored to the cent. Recomputed here from the k, b, d, L the cause states.
    nb = _surge_store("DOLLAR", surge_codes=lambda: [flat("DOLLAR", "1.00")])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    findings = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    (f,) = findings
    assert f["evidence_class"] == "ESTIMATED" and f["recoverable_value"] is not None
    text = f["cause_description"]
    assert "25 of the 25 uses were the order's only discount" in text
    k = 25
    span = int(text.split(" times in the ")[1].split(" day")[0])
    b = int(text.split(", against ")[1].split(" times")[0])
    d = int(text.split(" times in the ")[2].split(" days before")[0])
    cents = (2500 * (k * d - b * span)) // (k * d)
    assert Decimal(f["recoverable_value"]["amount_usd"]) == Decimal(cents) / 100
    row = _report_row(snap, findings)
    assert Decimal(row["estimated_usd_in_window"]) == Decimal(cents) / 100


# ---- 4. the 64/65-character code edge (MUT-L-12, -13, -14) -----------------------------------------------------

def test_a_64_character_code_is_a_use_and_a_65_character_code_is_a_format_refusal(client, monkeypatch, tmp_path):
    c64, c65 = "A" * 64, "B" * 65
    nb = Nodes()
    nb.add(at(2, hour=1), [pct(c64)])
    nb.add(at(2, hour=2), [pct(c65)])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    cov = snap["coverage"]["coupon_uses"]
    assert [r["code"] for r in snap["coupon_uses"]] == [c64]
    # Refused by the connector's own format check and counted under that reason, never as a schema refusal.
    assert cov["left_out"] == {"discount_code_format": 1}
    assert cov["uses"] == 1 and cov["codes"] == 1


def test_a_64_character_code_surge_is_found_through_the_route(client, monkeypatch, tmp_path):
    code = "Z" * 64
    nb = _surge_store(code, surge_codes=lambda: [pct(code)])
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    findings = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    assert [(f["entity_id"], f["period_label"]) for f in findings] == [(code, "2026-10-19")]


# ---- schema_refused counter (MUT-L-16, -17): unreachable with today's pre-checks, so fault-injected ------------

def test_each_schema_refusal_is_counted_once_and_never_cut(monkeypatch):
    # "a code the schema cannot hold is counted, never cut" (translate_coupon_uses docstring). Today every field is
    # pre-checked, so CouponUse never refuses a record the connector builds; a stricter schema later would. Inject
    # that: the record model refuses one code. Each refusal counts exactly 1 and the other codes are still read.
    real = sc.CouponUse

    def strict(**kw: object) -> CouponUse:
        if kw["code"] == "REFUSEME":
            raise ValueError("refused by a stricter schema")
        return real(**kw)

    monkeypatch.setattr(sc, "CouponUse", strict)
    from _store_fakes import order
    from store_connector import shopify_models as m
    from store_connector.translate import translate
    raw = [order(1, codes=[pct("REFUSEME"), pct("KEPT")], created=at(2)),
           order(2, codes=[pct("REFUSEME")], created=at(3))]
    nodes = [m.OrderNode.model_validate_json(json.dumps(n)) for n in raw]
    records, counts = sc.translate_coupon_uses(nodes, translate(nodes)[0])
    assert counts["left_out"] == {"schema_refused": 2}
    assert [r.code for r in records] == ["KEPT"]


# ---- MUT-L-01: a use exactly 400 days before as_of is kept; 401 is ignored --------------------------------------

def test_a_use_exactly_400_days_back_is_in_the_baseline_and_401_is_not(client):
    records = ([use("OLDEST", 400, oid="ll26-d400"), use("OLDEST", 401, oid="ll26-d401")]
               + [use("OLDEST", d, oid=f"ll26-ob{d}") for d in (60, 50, 40, 30, 20)]
               + [use("OLDEST", 1 + i % 5, hour=1 + i // 5, oid=f"ll26-os{i}") for i in range(25)])
    (f,) = _findings(client, _rows(records))
    onset = (NOW.date() - date.fromisoformat(f["period_label"])).days
    # Baseline = day 400 (kept) + days 60..20 = 6 uses over the days from day 400 to the day before the onset.
    assert f", against 6 times in the {400 - onset} days before" in f["cause_description"]


# ---- MUT-L-02: entity ids when short ids collide (the _digest seam) --------------------------------------------

def test_colliding_short_ids_get_the_long_hash_and_long_collisions_get_a_rank(client, monkeypatch):
    # Spec section 3: keys whose ids collide get the longest hash that fits an id, and, past that, the key's rank.
    # Non-ASCII keys take the hash path. Seam: every key shares the short (24-hex) prefix; 'ä' and 'ö' keys differ
    # in the long hash, 'ü' and 'ÿ' share it too.
    def digest(key: str) -> str:
        tail = {"äcode": "a", "öcode": "b"}.get(key, "c")
        return "0" * 24 + tail * 40

    monkeypatch.setattr(cl, "_digest", digest)
    records = [r for i, k in enumerate(("äcode", "öcode", "ücode", "ÿcode")) for r in _surge_records(k, f"k{i}")]
    ids = {f["cause_description"].split(" was redeemed")[0]: f["entity_id"] for f in _findings(client, _rows(records))}
    long_a = cl.HASH_PREFIX + ("0" * 24 + "a" * 40)[:cl.HASH_HEX_LONG]
    long_b = cl.HASH_PREFIX + ("0" * 24 + "b" * 40)[:cl.HASH_HEX_LONG]
    long_c = cl.HASH_PREFIX + ("0" * 24 + "c" * 40)[:cl.HASH_HEX_LONG]
    assert ids["Code äcode"] == long_a and ids["Code öcode"] == long_b      # alone on its long id: no rank
    assert ids["Code ücode"] == f"{long_c[:60]}-000" and ids["Code ÿcode"] == f"{long_c[:60]}-001"
    assert len(set(ids.values())) == 4


# ---- MUT-L-03: one order carrying the code in two spellings keeps the smallest spelling ------------------------

def test_one_order_with_two_spellings_keeps_the_smallest_spelling(client, monkeypatch, tmp_path):
    # Spec section 2 (LL11-F3) / _dedupe: rows of one order differing only in case are one use; "The display text is
    # the smallest spelling." Every order here carries both 'SPRING' and 'spring', so the cause must say 'SPRING'.
    nb = _surge_store("SPRING", surge_codes=lambda: [pct("SPRING", 10.0), pct("spring", 10.0)])
    for node in nb.nodes[:len(BASE_DAYS)]:
        node["discountApplications"]["nodes"].append({**pct("spring"), "index": 1})
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    assert len(snap["coupon_uses"]) == 2 * 31
    (f,) = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    assert f["cause_description"].startswith("Code SPRING was redeemed 25 times")


# ---- MUT-L-06: a figure of exactly one cent is a figure ----------------------------------------------------------

def test_a_figure_of_exactly_one_cent_is_reported(client, monkeypatch, tmp_path):
    # Only one surge use carries an exact sole-code amount: a $0.02 fixed code on a paid order. Every other use is
    # on a refunded order (a use, no exact amount). Share above the earlier rate > 1/2, so floor(2 cents x share)
    # = 1 cent: ESTIMATED $0.01, not "no figure" (spec section 3: no figure only when it rounds to $0.00).
    nb = Nodes()
    for d in BASE_DAYS:
        nb.add(at(d, hour=9), [pct("PENNY")], status="REFUNDED", refunded="60.00")
    nb.add(at(1, hour=1), [flat("PENNY", "0.02")])
    for i in range(24):
        nb.add(at(1 + i % 5, hour=2 + i // 5), [pct("PENNY")], status="REFUNDED", refunded="60.00")
    snap = _snapshot(client, monkeypatch, tmp_path, nb.newest_first())
    assert snap["coverage"]["coupon_uses"]["uses_with_exact_amount"] == 1
    (f,) = _findings(client, snap["coupon_uses"], as_of=snap["coverage"]["taken_at"])
    assert f["evidence_class"] == "ESTIMATED"
    assert f["recoverable_value"]["amount_usd"] == "0.01"
    assert "$0.01" in f["cause_description"]
    assert _report_row(snap, [f])["estimated_usd_in_window"] == "0.01"


# ---- MUT-L-07: a one-day episode reads "1 day" ------------------------------------------------------------------

def test_a_one_day_episode_says_one_day(client):
    # All 25 surge uses on the as-of day itself; days 1..9 are empty, so the as-of day is the only hot day: the
    # episode is that one day.
    records = [use("ONEDAY", d, oid=f"ll26-1b{d}") for d in BASE_DAYS]
    records += [use("ONEDAY", 0, hour=1 + i % 10, oid=f"ll26-1s{i}") for i in range(25)]
    (f,) = _findings(client, _rows(records))
    assert f["period_label"] == "2026-10-24"
    assert "redeemed 25 times in the 1 day 2026-10-24 to 2026-10-24," in f["cause_description"]
    assert "1 days" not in f["cause_description"]


# ---- 4. rule bounds and defaults (MUT-L-18..22, -25) ------------------------------------------------------------

DEFAULTS = {"surge_window_days": 7, "min_baseline_days": 21, "min_baseline_uses": 5, "min_surge_uses": 20,
            "min_rate_multiple": 4}
BOUNDS = {"surge_window_days": (1, 30), "min_baseline_days": (7, 365), "min_baseline_uses": (1, 1000),
          "min_surge_uses": (2, 1000), "min_rate_multiple": (2, 100)}


def test_default_rules_are_the_documented_ones():
    assert CouponLeakRules().model_dump() == DEFAULTS


@pytest.mark.parametrize("field", sorted(BOUNDS))
def test_rule_bounds_accept_the_edges_and_refuse_one_past_them(client, field):
    lo, hi = BOUNDS[field]
    for value, status in ((lo - 1, 422), (lo, 200), (hi, 200), (hi + 1, 422)):
        r = _detect(client, [], rules={**DEFAULTS, field: value})
        assert r.status_code == status, (field, value, r.text)


# ---- frozen records and rules (MUT-L-23, -24) ---------------------------------------------------------------------

def test_coupon_use_records_and_rules_are_immutable():
    u = use("FROZEN", 1)
    with pytest.raises(ValidationError):
        u.code = "OTHER"
    rules = CouponLeakRules()
    with pytest.raises(ValidationError):
        rules.min_surge_uses = 2
    assert CouponLeakRules().min_surge_uses == 20


# ---- Equivalent mutants (argued) ---------------------------------------------------------------------------------
# MUT-L-04 coupon_leaks.py:170 `break` -> `continue` in _breaking_starts: baseline_days = oldest - (s + w) + 1 falls
#   by one per step of s, so once it is under min_baseline_days it stays under for every later s; `continue` skips
#   the same remaining iterations (it returns before indexing suffix), only slower (<= 401 steps). Same output.
# MUT-L-05 coupon_leaks.py:206 range stop -1 -> -2 in _episodes: the extra i = -1 step writes suffix[-1], i.e. the
#   sentinel suffix[oldest + 1]. Every read is suffix[x] with x <= oldest - 6: _breaking_starts reads s + w only when
#   oldest - (s + w) + 1 >= min_baseline_days >= 7 (schema floor), and _episodes reads first + w (same bound) and
#   onset + 1 <= first + w. The sentinel is never read. Same output.
# MUT-L-10 store_connector/coupons.py:40 discounts[0] -> discounts[-1]: guarded by len(o.discounts) == 1, so both
#   name the one element. Same output.
