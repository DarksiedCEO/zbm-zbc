"""Lane L rule tests for the ledger-capped claim book (Falcon rule 1; docs/rr/coupon-leaks.md section 9).

C8: no dollar figure, across any sequence of scans or finding ids, exceeds the money recorded. Two rounds broke C8
through a stateless ``detect`` (an earlier-onset re-claim; back-filled data). The claim book removes the class by
construction: before a figure is reported, the book reads what Lane L already claimed on the evidence ledger for
that client and code, and caps the figure by the dollars recorded on the days of its connected group of ids minus
what the other ids of that group already claim.

The randomised oracle here follows the AEGIS red team's own_oracle.py (rt-2026-12-11/lane-l-888b276): every use
has a known recorded amount, a UTC day and an arrival time (late, back-filled data); duplicates arrive again later;
reads have random time zones, partial days and windows of 7..365 days, and run in shuffled order. For each code,
every connected group of finding ids whose day spans overlap must hold, summed over the LARGEST figure each id was
ever reported with, no more than the dollars recorded on the union of their days."""

from __future__ import annotations

import random
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from _coupon_ledger import MemoryLedger, RecordOnlyLedger
from agents import coupon_claims as cc
from agents import coupon_leaks as cl
from zbm_schema.coupons import CouponLeakRules, CouponUse

DAY0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
SPAN = re.compile(r"(\d{4}-\d\d-\d\d) to (\d{4}-\d\d-\d\d)")


def history(rnd: random.Random, late: bool = True, dup: bool = True) -> tuple[list[tuple[CouponUse, datetime]], int]:
    """(uses with their arrival times, horizon days): the red team's generator (own_oracle.history)."""
    uses = []
    codes = rnd.choice([["A"], ["A", "B"], ["A", "a ", "B"]])
    n = 0
    horizon = 0
    for code in codes:
        base_every = rnd.choice([1, 1, 2, 3, 5])
        horizon = rnd.randint(60, 160)
        surges = [(rnd.randint(20, horizon), rnd.randint(2, 30), rnd.randint(1, 9)) for _ in range(rnd.randint(1, 3))]
        for d in range(horizon):
            k = 1 if d % base_every == 0 else 0
            for s0, ln, rate in surges:
                if s0 <= d < s0 + ln:
                    k += rnd.randint(0, rate) if rnd.random() < 0.8 else rate * 3
            for _ in range(k):
                n += 1
                t = DAY0 + timedelta(days=d, seconds=rnd.randint(0, 86399))
                amt = rnd.choice(["10.00", "10.00", "4.99", "0.01", "25.00", "12.34", None])
                arrive_late = rnd.random() >= 0.85
                delay = timedelta(days=rnd.randint(0, 20), hours=rnd.randint(0, 23)) if arrive_late and late \
                    else timedelta(0)
                tz = timezone(timedelta(hours=rnd.choice([0, -8, -7, 5, 14, -12])))
                again = rnd.random() < 0.03 and dup
                u = CouponUse(order_id=f"o{n}", code=code, placed_at=t.astimezone(tz),
                              sole_code_discount_usd=Decimal(amt) if amt else None)
                uses.append((u, t + delay))
                if again:
                    uses.append((u, t + delay + timedelta(days=rnd.randint(0, 5))))
    return uses, horizon


def rules_for(rnd: random.Random, mode: str) -> CouponLeakRules | None:
    if mode == "default":
        return None
    return CouponLeakRules(surge_window_days=rnd.choice([1, 2, 7, 14]), min_baseline_days=rnd.choice([7, 8, 21]),
                           min_baseline_uses=rnd.choice([1, 2, 5]), min_surge_uses=rnd.choice([2, 3, 20]),
                           min_rate_multiple=rnd.choice([2, 3, 4]))


def reads_for(rnd: random.Random, horizon: int, ordered: str) -> list[tuple[datetime, datetime]]:
    reads = []
    for _ in range(rnd.randint(30, 90)):
        as_of = DAY0 + timedelta(days=rnd.randint(25, horizon + 25), seconds=rnd.randint(0, 86399))
        win = rnd.choice([7, 30, 60, 60, 90, 365])
        start = as_of - timedelta(days=win, seconds=rnd.randint(-43200, 43200))
        reads.append((as_of.astimezone(timezone(timedelta(hours=rnd.choice([0, -8, 9])))), start))
    if ordered == "shuffled":
        rnd.shuffle(reads)
    else:
        reads.sort(key=lambda r: r[0])
    return reads


def over_claims(uses, reported: list) -> list[tuple]:
    """Violations of C8 among ``reported`` (finding, ...) lists: OVER_SINGLE / OVER per connected group."""
    spans: dict[tuple, list] = {}
    best: dict[tuple, Decimal] = {}
    for f in reported:
        m = SPAN.search(f.cause_description)
        lo, hi = sorted(datetime.strptime(x, "%Y-%m-%d").date() for x in m.groups())
        key = (f.entity_id, f.finding_id)
        s = spans.setdefault(key, [lo, hi])
        s[0], s[1] = min(s[0], lo), max(s[1], hi)
        v = f.recoverable_value.amount_usd if f.recoverable_value else Decimal(0)
        best[key] = max(best.get(key, Decimal(0)), v)
    rec: dict[tuple, Decimal] = {}
    seen_orders = set()
    for u, _arrived in uses:
        if u.order_id in seen_orders:
            continue
        seen_orders.add(u.order_id)
        k = (cl.code_key(u.code), u.placed_at.astimezone(timezone.utc).date())
        rec[k] = rec.get(k, Decimal(0)) + (u.sole_code_discount_usd or Decimal(0))
    inv = {v: k for k, v in cl.entity_ids_for(frozenset(cl.code_key(u.code) for u, _ in uses)).items()}
    by_entity: dict[str, list] = {}
    for key in spans:
        by_entity.setdefault(key[0], []).append(key)
    out = []
    for ent, keys in by_entity.items():
        ck = inv.get(ent)
        keys.sort(key=lambda k: spans[k][0])

        def recorded(lo, hi, ck=ck):
            return sum((v for (c, d), v in rec.items() if c == ck and lo <= d <= hi), Decimal(0))

        for x in keys:
            if best[x] > recorded(*spans[x]):
                out.append(("OVER_SINGLE", x, best[x]))
        groups, cur = [], []
        for k in keys:
            if cur and spans[k][0] <= max(spans[c][1] for c in cur):
                cur.append(k)
            else:
                if cur:
                    groups.append(cur)
                cur = [k]
        if cur:
            groups.append(cur)
        for g in groups:
            lo, hi = min(spans[k][0] for k in g), max(spans[k][1] for k in g)
            total = sum(best[k] for k in g)
            if total > recorded(lo, hi):
                out.append(("OVER", [k[1] for k in g], total, recorded(lo, hi)))
    return out


def run_seed(seed: int, mode: str = "default", ordered: str = "shuffled", late: bool = True, dup: bool = True,
             report=None) -> tuple[list, int]:
    """(violations, findings reported) for one seed, every read through one claim book on one ledger."""
    rnd = random.Random(seed)
    uses, horizon = history(rnd, late=late, dup=dup)
    rules = rules_for(rnd, mode)
    book = cc.ClaimBook(MemoryLedger())
    reported = []
    for as_of, start in reads_for(rnd, horizon, ordered):
        seen = [u for u, arrived in uses if start <= u.placed_at <= as_of and arrived <= as_of]
        if not seen:
            continue
        reported.extend((report or book.report)(seen, client_id="acme", as_of=as_of, rules=rules))
    return over_claims(uses, reported), len(reported)


# ---------------------------------------------------------------- the C8 property (randomised)

@pytest.mark.parametrize("mode,ordered,seeds", [
    ("default", "shuffled", range(0, 150)),
    ("default", "chronological", range(0, 60)),
    ("bounds", "shuffled", range(0, 60)),
])
def test_c8_no_group_of_ids_ever_claims_more_than_was_recorded_on_its_days(mode, ordered, seeds):
    bad, n = [], 0
    for seed in seeds:
        v, k = run_seed(seed, mode, ordered)
        n += k
        bad += [(seed, x) for x in v]
    assert n > 100, "the oracle must see findings, or it proves nothing"
    assert bad == []


def test_c8_red_team_backfill_seeds_21_and_35_hold():
    for seed in (21, 35):
        v, n = run_seed(seed, "default", "chronological", dup=True)
        assert n and v == []
        v, n = run_seed(seed, "default", "shuffled")
        assert v == []


def test_c8_the_oracle_fails_on_the_stateless_detect():
    """C7: the same oracle, fed the stateless detect (what 888b276 reported), finds the red team's over-claims."""
    bad = 0
    for seed in range(0, 150):
        rnd = random.Random(seed)
        uses, horizon = history(rnd)
        rules = rules_for(rnd, "default")
        reported = []
        for as_of, start in reads_for(rnd, horizon, "shuffled"):
            seen = [u for u, arrived in uses if start <= u.placed_at <= as_of and arrived <= as_of]
            if seen:
                reported.extend(cl.detect(seen, client_id="acme", as_of=as_of, rules=rules))
        bad += any(x[0] == "OVER" for x in over_claims(uses, reported))
    assert bad >= 5


def test_c8_holds_by_the_ledger_cap_alone_without_the_replay_certification(monkeypatch):
    """The cap carries C8 by itself: with the per-read certification switched off (every episode passes), no group
    ever claims more than was recorded, and the same run without the book over-claims."""
    monkeypatch.setattr(cl, "_certified", lambda per_day, counts, episodes, rules: set(episodes))
    bad, n = [], 0
    for seed in range(0, 120):
        v, k = run_seed(seed)
        n += k
        bad += [(seed, x) for x in v]
    assert n > 100 and bad == []
    stateless = []
    for seed in range(0, 120):
        v, _k = run_seed(seed, report=lambda seen, **kw: cl.detect(seen, **kw))
        stateless += [x for x in v if x[0] == "OVER"]
    assert stateless, "with the certification off the stateless detect must over-claim (else this proves nothing)"


# ---------------------------------------------------------------- fail closed (C2)

def _surge_uses() -> tuple[list[CouponUse], datetime]:
    """One code: a use every other day for 40 days, then 6 a day for 5 days, each $10.00 exact."""
    as_of = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    out, n = [], 0
    for d in range(6, 46, 2):
        n += 1
        out.append(CouponUse(order_id=f"o{n}", code="LEAK", placed_at=as_of - timedelta(days=d),
                             sole_code_discount_usd=Decimal("10.00")))
    for d in range(0, 5):
        for s in range(6):
            n += 1
            out.append(CouponUse(order_id=f"o{n}", code="LEAK", placed_at=as_of - timedelta(days=d, minutes=s + 1),
                                 sole_code_discount_usd=Decimal("10.00")))
    return out, as_of


def test_the_surge_fixture_is_reported_and_recorded_with_a_working_ledger():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    out = cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert len(out) == 1 and out[0].recoverable_value is not None
    assert len(led.entries) == 1 and led.entries[0]["event_type"] == cc.EVENT_TYPE
    assert out[0].recoverable_value.amount_usd == cl.detect(uses, client_id="acme", as_of=as_of)[0] \
        .recoverable_value.amount_usd


@pytest.mark.parametrize("ledger,code", [
    (RecordOnlyLedger(), "COUPON_LEDGER_UNREADABLE"),
    (None, "COUPON_LEDGER_UNREADABLE"),
])
def test_a_ledger_that_cannot_be_read_reports_nothing(ledger, code):
    uses, as_of = _surge_uses()
    if ledger is None:
        ledger = MemoryLedger()
        ledger.fail_read = True
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(ledger).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == code
    assert getattr(ledger, "records", 0) == 0


def test_a_claim_the_ledger_did_not_record_is_not_reported():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    led.fail_record = True
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_CLAIM_NOT_RECORDED"


@pytest.mark.parametrize("bad", [
    {"kind": "finding"},
    {"summary": "ll1 claim garbage"},
    {"event_type": "rr_coupon_other"},
    {"department": "rr_store"},
    {"seq": -1},
])
def test_an_entry_the_book_cannot_read_refuses_the_report(bad):
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    led.entries[0].update(bad)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


def test_unpriced_reports_need_the_ledger_too():
    """Fail closed means nothing at all for the code, not 'only the figure dropped'."""
    uses, as_of = _surge_uses()
    uses = [u.model_copy(update={"sole_code_discount_usd": None}) for u in uses]
    led = MemoryLedger()
    led.fail_read = True
    with pytest.raises(cc.ClaimsUnavailable):
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)


# ---------------------------------------------------------------- the cap itself

def test_a_second_id_over_claimed_days_is_capped_to_what_is_left():
    """Two reads give one surge two onsets (the back-fill shape): the second id is capped by what the first id
    already claims on the days they share."""
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    uses, as_of = _surge_uses()
    first = book.report(uses, client_id="acme", as_of=as_of)
    # a back-filled read: two more surge days arrive before the old onset, so the onset (the id) moves earlier
    extra = [CouponUse(order_id=f"late{i}", code="LEAK", placed_at=as_of - timedelta(days=5 + i // 6, minutes=i + 1),
                       sole_code_discount_usd=Decimal("10.00")) for i in range(12)]
    second = book.report(uses + extra, client_id="acme", as_of=as_of)
    assert first and second and first[0].finding_id != second[0].finding_id
    v1 = first[0].recoverable_value.amount_usd
    v2 = second[0].recoverable_value.amount_usd if second[0].recoverable_value else Decimal(0)
    assert v1 + v2 <= Decimal("420.00")          # the recorded dollars on the union of the two spans
    uncapped = cl.detect(uses + extra, client_id="acme", as_of=as_of)[0].recoverable_value.amount_usd
    assert v2 < uncapped                         # the cap acted (C7: an uncapped book fails the line above)
    assert "already claimed" in second[0].cause_description


def test_the_same_id_is_never_capped_by_its_own_earlier_claim():
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    uses, as_of = _surge_uses()
    a = book.report(uses, client_id="acme", as_of=as_of)
    b = book.report(uses, client_id="acme", as_of=as_of)
    assert a[0].recoverable_value == b[0].recoverable_value
    assert len(led.entries) == 1                 # nothing new to record: the same claim


def test_claims_are_kept_apart_per_client_and_per_code():
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    uses, as_of = _surge_uses()
    a = book.report(uses, client_id="acme", as_of=as_of)
    b = book.report(uses, client_id="other", as_of=as_of)
    other_code = [u.model_copy(update={"code": "LEAK2", "order_id": "x" + u.order_id}) for u in uses]
    c = book.report(other_code, client_id="acme", as_of=as_of)
    assert a[0].recoverable_value == b[0].recoverable_value == c[0].recoverable_value


def test_a_racing_writer_is_capped_by_ledger_order():
    """rt-splitsecond: book B reads the ledger, then book A records an overlapping claim before B records its own.
    Ledger order decides: B's figure is what is left after A's earlier claim, read back from the ledger."""
    led = MemoryLedger()
    uses, as_of = _surge_uses()
    extra = [CouponUse(order_id=f"late{i}", code="LEAK", placed_at=as_of - timedelta(days=5 + i // 6, minutes=i + 1),
                       sole_code_discount_usd=Decimal("10.00")) for i in range(12)]
    book_a, book_b = cc.ClaimBook(led), cc.ClaimBook(led)
    real_record = led.record
    fired = []

    def record_after_a(*args):
        if not fired:
            fired.append(1)
            book_a.report(uses, client_id="acme", as_of=as_of)
        real_record(*args)

    led.record = record_after_a
    b = book_b.report(uses + extra, client_id="acme", as_of=as_of)
    led.record = real_record
    a = book_a.report(uses, client_id="acme", as_of=as_of)
    va = a[0].recoverable_value.amount_usd
    vb = b[0].recoverable_value.amount_usd if b[0].recoverable_value else Decimal(0)
    assert va + vb <= Decimal("420.00")


def test_hostile_ledger_entries_never_raise_the_effective_claim_above_the_cap():
    """Whatever claims the ledger holds, the effective figure of each is at most its own figure, at most the
    recorded dollars it names minus the other claims of its group, and never below zero."""
    rnd = random.Random(7)
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    for i in range(300):
        lo = rnd.randint(0, 40)
        hi = lo + rnd.randint(0, 10)
        ulo, uhi = lo - rnd.randint(0, 5), hi + rnd.randint(0, 5)
        claim = cc.Claim(client_id="acme", key=cc.key_digest(rnd.choice(["a", "b"])), finding_id=f"rrf1-{i % 9:040x}",
                         lo=DAY0.date() + timedelta(days=lo), hi=DAY0.date() + timedelta(days=hi),
                         ulo=DAY0.date() + timedelta(days=ulo), uhi=DAY0.date() + timedelta(days=uhi),
                         rec_cents=rnd.randint(0, 5000), cents=rnd.randint(0, 9000))
        led.record(claim.event_id(), cc.EVENT_TYPE, claim.finding_id, claim.payload(), claim.summary())
    book.sync()
    for entry in led.entries:
        eff = book.effective(entry["event_id"])
        claim = cc.Claim.parse(entry["summary"])
        assert 0 <= eff <= claim.cents and eff <= claim.rec_cents


def test_the_summary_round_trips_and_fits_the_ledger_contract():
    c = cc.Claim(client_id="c" * 64, key=cc.key_digest("x"), finding_id="rrf1-" + "f" * 40,
                 lo=DAY0.date(), hi=DAY0.date() + timedelta(days=9), ulo=DAY0.date() - timedelta(days=3),
                 uhi=DAY0.date() + timedelta(days=12), rec_cents=10 ** 15 - 1, cents=10 ** 15 - 1)
    s = c.summary()
    assert len(s) <= 280 and s.isascii() and s.isprintable()
    assert cc.Claim.parse(s) == c
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", c.event_id())
