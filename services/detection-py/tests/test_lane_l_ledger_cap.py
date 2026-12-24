"""Lane L rule tests for the ledger-capped claim book (Falcon rule 1; docs/rr/coupon-leaks.md section 6).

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
from datetime import date, datetime, timedelta, timezone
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
    """One code: a use every other day for 80 days, and 6 a day on days 16..20 before the read (a surge that has
    ended, so no newer day can still move it), each $10.00 exact."""
    as_of = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    out, n = [], 0
    for d in range(0, 80, 2):
        if 15 < d <= 20:
            continue
        n += 1
        out.append(CouponUse(order_id=f"o{n}", code="LEAK", placed_at=as_of - timedelta(days=d),
                             sole_code_discount_usd=Decimal("10.00")))
    for d in range(16, 21):
        for s in range(6):
            n += 1
            out.append(CouponUse(order_id=f"o{n}", code="LEAK", placed_at=as_of - timedelta(days=d, minutes=s + 1),
                                 sole_code_discount_usd=Decimal("10.00")))
    return out, as_of


def _backfill(as_of: datetime) -> list[CouponUse]:
    """Late-arriving surge uses on the two days before the surge's onset: the onset (the finding id) moves earlier."""
    return [CouponUse(order_id=f"late{i}", code="LEAK", placed_at=as_of - timedelta(days=21 + i // 6, minutes=i + 1),
                      sole_code_discount_usd=Decimal("10.00")) for i in range(12)]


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
    {"department": "rr_other"},
    {"seq": -1},
    {"event_type": cc.EVENT_TYPE, "summary": "garbage"},
    {"event_id": "rrcc1-" + "0" * 48},
    {"subject_id": "rrf1-" + "0" * 40},
    {"kind": None},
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

def recorded_union(uses, findings) -> Decimal:
    """Dollars Shopify recorded (each order once) on the union of the findings' day spans."""
    spans = [sorted(datetime.strptime(x, "%Y-%m-%d").date() for x in SPAN.search(f.cause_description).groups())
             for f in findings]
    lo, hi = min(s[0] for s in spans), max(s[1] for s in spans)
    by_order = {u.order_id: u for u in uses}
    return sum((u.sole_code_discount_usd or Decimal(0) for u in by_order.values()
                if lo <= u.placed_at.astimezone(timezone.utc).date() <= hi), Decimal(0))


def test_a_second_id_over_claimed_days_is_capped_to_what_is_left():
    """Two reads give one surge two onsets (the back-fill shape): the second id is capped by what the first id
    already claims on the days they share."""
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    uses, as_of = _surge_uses()
    first = book.report(uses, client_id="acme", as_of=as_of)
    # a back-filled read: two more surge days arrive before the old onset, so the onset (the id) moves earlier
    extra = _backfill(as_of)
    second = book.report(uses + extra, client_id="acme", as_of=as_of)
    assert first and second and first[0].finding_id != second[0].finding_id
    v1 = first[0].recoverable_value.amount_usd
    v2 = second[0].recoverable_value.amount_usd if second[0].recoverable_value else Decimal(0)
    assert v1 + v2 <= recorded_union(uses + extra, first + second)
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
    extra = _backfill(as_of)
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
    assert va + vb <= recorded_union(uses + extra, a + b)
    assert vb < cl.detect(uses + extra, client_id="acme", as_of=as_of)[0].recoverable_value.amount_usd


def test_hostile_ledger_entries_never_raise_the_effective_claim_above_the_cap():
    """Whatever claims the ledger holds, the effective figure of each is at most its own figure, at most the
    recorded dollars it names minus the other claims of its group, and never below zero."""
    rnd = random.Random(7)
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    for i in range(300):
        lo = rnd.randint(0, 40)
        hi = lo + rnd.randint(0, 10)
        claim = cc.Claim(scope=cc.scope_digest("acme", rnd.choice(["a", "b"])), finding_id=f"rrf1-{i % 9:040x}",
                         lo=DAY0.date() + timedelta(days=lo), hi=DAY0.date() + timedelta(days=hi),
                         rec_cents=rnd.randint(0, 5000), cents=rnd.randint(0, 9000))
        led.record(claim.event_id(), cc.EVENT_TYPE, claim.finding_id, claim.payload(), claim.summary())
    book.sync()
    for entry in led.entries:
        eff = book.effective(entry["event_id"])
        claim = cc.Claim.parse(entry["summary"])
        assert 0 <= eff <= claim.cents and eff <= claim.rec_cents
        others: dict[str, int] = {}
        for e2 in led.entries[:entry["seq"]]:
            c2 = cc.Claim.parse(e2["summary"])
            if (c2.scope == claim.scope and c2.finding_id != claim.finding_id
                    and c2.lo <= claim.hi and claim.lo <= c2.hi):
                others[c2.finding_id] = max(others.get(c2.finding_id, 0), book.effective(e2["event_id"]))
        assert eff == max(0, min(claim.cents, claim.rec_cents - sum(others.values())))


def test_the_summary_round_trips_and_fits_the_ledger_contract():
    c = cc.Claim(scope=cc.scope_digest("c" * 64, "x"), finding_id="rrf1-" + "f" * 40,
                 lo=DAY0.date(), hi=DAY0.date() + timedelta(days=9), rec_cents=10 ** 24 - 1, cents=10 ** 24 - 1)
    s = c.summary()
    assert len(s) <= 280 and s.isascii() and s.isprintable()
    assert cc.Claim.parse(s) == c
    assert re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", c.event_id())
    assert "c" * 64 not in s and " x " not in s          # client and code only as a digest


@pytest.mark.parametrize("text", [
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-02 2026-09-01 5 5",       # lo after hi
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-01 2026-09-01 05 5",      # a leading zero
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-01 2026-09-01 -5 5",      # negative
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-01 2026-09-01 5 " + "1" + "0" * 24,  # over 24 digits
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-02-30 2026-03-01 5 5",       # not a date
    "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-01 2026-09-01 5 5 ",      # trailing text
])
def test_a_malformed_summary_is_refused(text):
    with pytest.raises(ValueError):
        cc.Claim.parse(text)


# ---------------------------------------------------------------- the shared department

def test_other_events_of_the_department_are_skipped_not_counted():
    """The book shares ``rr_store`` with the store connector's sync events: those are not claims."""
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    led.record("rr_store:sync:abc", "rr_store_sync_completed", "acme", {"n": 1}, "sync completed: 3 orders")
    out = cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert [f.model_dump(exclude={"detected_at"}) for f in out] == \
        [f.model_dump(exclude={"detected_at"}) for f in cl.detect(uses, client_id="acme", as_of=as_of)]


def test_a_claim_shaped_summary_under_another_event_type_is_refused():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    led.record("x1", "rr_store_sync_completed", "acme", {}, "ll1 " + "0" * 40 + " rrf1-" + "f" * 40
               + " 2026-09-01 2026-09-01 5 5")
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


def test_an_entry_from_another_department_is_refused():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    led.record("x1", "rr_store_sync_completed", "acme", {}, "sync")
    led.entries[0]["department"] = "finance"
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


@pytest.mark.parametrize("err", [RuntimeError("boom"), OSError("down"), TimeoutError()])
def test_any_read_error_fails_closed_with_a_code(err):
    uses, as_of = _surge_uses()
    led = MemoryLedger()

    def bad(after_seq, limit):
        raise err

    led.read_events = bad
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_UNREADABLE" and led.records == 0


def test_a_read_past_the_overall_deadline_fails_closed():
    """C3: an overall deadline across every page, not only each request's own timeout."""
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    for i in range(5):
        led.record(f"s{i}", "rr_store_sync_completed", "acme", {}, "sync")
    ticks = iter(range(0, 1000, 7))
    book = cc.ClaimBook(led, deadline_s=10.0, page=2, clock=lambda: next(ticks))
    with pytest.raises(cc.ClaimsUnavailable) as e:
        book.report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_DEADLINE" and led.records == 5     # only the five set up above


def _record_claim(led: MemoryLedger, i: int) -> None:
    """One claim on the ledger. Integration 8: the bound counts claims, not the department's other events."""
    c = cc.Claim(scope="7" * 40, finding_id=f"rrf1-{i:040x}", lo=date(2026, 1, 1), hi=date(2026, 1, 1), rec_cents=1,
                 cents=0)
    led.record(c.event_id(), cc.EVENT_TYPE, c.finding_id, c.payload(), c.summary())


def test_a_ledger_larger_than_the_bound_fails_closed():
    """rt-siphon: the book never holds more than ``max_entries`` entries; past that it refuses, never truncates
    (a dropped claim would raise later figures)."""
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    for i in range(7):
        _record_claim(led, i)
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, page=3, max_entries=6).sync()
    assert e.value.code == "COUPON_LEDGER_TOO_LARGE"
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led, page=3, max_entries=6).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_TOO_LARGE" and led.records == 7


def test_seq_must_rise_and_pages_continue_after_the_last_seq():
    led = MemoryLedger()
    for i in range(5):
        led.record(f"s{i}", "rr_store_sync_completed", "acme", {}, "sync")
    book = cc.ClaimBook(led, page=2)
    book.sync()
    assert led.reads == 3                         # 2 + 2 + 1 (a short page ends the read)
    book.sync()
    assert led.reads == 4                         # incremental: one read after the last seq
    led.entries.append(dict(led.entries[2]))      # a repeated seq
    with pytest.raises(cc.ClaimsUnavailable):
        cc.ClaimBook(led, page=10).sync()


def test_the_recorded_claim_holds_exact_cents():
    """Money exact: the claim's recorded dollars are the integer cents Shopify recorded on the episode's days."""
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    out = cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    claim = cc.Claim.parse(led.entries[0]["summary"])
    days = {u.placed_at.date() for u in uses if claim.lo <= u.placed_at.date() <= claim.hi}
    assert claim.rec_cents == 100 * 10 * sum(1 for u in uses if u.placed_at.date() in days)
    assert Decimal(claim.cents) / 100 == out[0].recoverable_value.amount_usd


# ---------------------------------------------------------------- the route (fail closed, wiring)

def _route_body(uses, as_of) -> dict:
    return {"client_id": "acme", "as_of": as_of.isoformat(),
            "coupon_uses": [u.model_dump(mode="json") for u in uses]}


def test_the_route_with_no_ledger_configured_answers_503_with_a_code_and_no_findings(monkeypatch):
    """C2 / fail closed through the real app: no DETECTION_LEDGER_URL, so the claim book cannot read prior claims."""
    from fastapi.testclient import TestClient

    import api
    from conftest import TEST_SERVICE_TOKEN
    monkeypatch.delenv("DETECTION_LEDGER_URL", raising=False)
    monkeypatch.setattr(api, "_COUPON_BOOK", None)
    uses, as_of = _surge_uses()
    r = TestClient(api.app).post("/agents/coupon-leaks/detect", json=_route_body(uses, as_of),
                                 headers={"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"})
    assert r.status_code == 503
    assert r.json() == {"detail": {"reason": "COUPON_LEDGER_UNREADABLE", "message": api.COUPON_REFUSAL_MESSAGE}}
    assert "\"findings\"" not in r.text and "$" not in r.text


def test_the_route_caps_a_back_filled_second_read_through_one_ledger(monkeypatch):
    from fastapi.testclient import TestClient

    import api
    from _coupon_ledger import use_memory_claim_book
    from conftest import TEST_SERVICE_TOKEN
    led = use_memory_claim_book(monkeypatch, api)
    c, auth = TestClient(api.app), {"Authorization": f"Bearer {TEST_SERVICE_TOKEN}"}
    uses, as_of = _surge_uses()
    first = c.post("/agents/coupon-leaks/detect", json=_route_body(uses, as_of), headers=auth).json()["findings"]
    second = c.post("/agents/coupon-leaks/detect", json=_route_body(uses + _backfill(as_of), as_of),
                    headers=auth).json()["findings"]
    assert first[0]["finding_id"] != second[0]["finding_id"] and len(led.entries) == 2
    total = sum(Decimal((f["recoverable_value"] or {"amount_usd": "0"})["amount_usd"]) for f in first + second)
    union = recorded_union(uses + _backfill(as_of), cl.detect(uses, client_id="acme", as_of=as_of)
                           + cl.detect(uses + _backfill(as_of), client_id="acme", as_of=as_of))
    assert total <= union
    uncapped = sum(f.recoverable_value.amount_usd for f in cl.detect(uses, client_id="acme", as_of=as_of)
                   + cl.detect(uses + _backfill(as_of), client_id="acme", as_of=as_of))
    assert uncapped > union                       # C7: without the book these two reads over-claim


# ---------------------------------------------------------------- edges (C7: each line below kills a planted bug)

def test_the_deadline_is_inclusive_and_a_read_at_exactly_the_deadline_goes_on():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    ticks = iter([0.0] + [10.0] * 50)
    out = cc.ClaimBook(led, deadline_s=10.0, clock=lambda: next(ticks)).report(uses, client_id="acme", as_of=as_of)
    assert len(out) == 1 and len(led.entries) == 1


def test_a_ledger_of_exactly_max_entries_is_read():
    led = MemoryLedger()
    for i in range(6):
        _record_claim(led, i)
    cc.ClaimBook(led, page=3, max_entries=6).sync()


def test_a_full_page_is_read_and_a_longer_page_refused():
    led = MemoryLedger()
    for i in range(4):
        led.record(f"s{i}", "rr_store_sync_completed", "acme", {}, "sync")
    book = cc.ClaimBook(led, page=4)
    book.sync()
    assert led.reads == 2                        # a full page means: read on
    led2 = MemoryLedger()
    led2.read_events = lambda after_seq, limit: [{"seq": i, "department": "rr_store"} for i in range(limit + 1)]
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led2, page=4).sync()
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


@pytest.mark.parametrize("page", [None, {"seq": 0}, "x"])
def test_an_answer_that_is_not_an_entry_page_is_refused(page):
    led = MemoryLedger()
    led.read_events = lambda after_seq, limit: page
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).sync()
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


@pytest.mark.parametrize("seq", [True, "1", 1.0, None, -1])
def test_a_seq_that_is_not_an_integer_is_refused(seq):
    led = MemoryLedger()
    led.read_events = lambda after_seq, limit: [{"seq": seq, "department": "rr_store"}]
    with pytest.raises(cc.ClaimsUnavailable):
        cc.ClaimBook(led).sync()


def test_seq_zero_is_a_valid_first_entry():
    led = MemoryLedger()
    led.record("s0", "rr_store_sync_completed", "acme", {}, "sync")
    assert led.entries[0]["seq"] == 0
    cc.ClaimBook(led).sync()


def test_unpriced_findings_record_nothing_and_are_the_detectors_own():
    uses, as_of = _surge_uses()
    uses = [u.model_copy(update={"sole_code_discount_usd": None}) for u in uses]
    led = MemoryLedger()
    out = cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert led.records == 0 and len(out) == 1 and out[0].recoverable_value is None
    assert out[0].model_dump(exclude={"detected_at"}) == \
        cl.detect(uses, client_id="acme", as_of=as_of)[0].model_dump(exclude={"detected_at"})


def test_a_claim_already_on_the_ledger_is_not_recorded_again():
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    book.report(uses, client_id="acme", as_of=as_of)
    book.report(uses, client_id="acme", as_of=as_of)
    assert led.records == 1


def test_no_surge_needs_no_ledger():
    uses, as_of = _surge_uses()
    quiet = [u for u in uses if u.order_id.startswith("o") and int(u.order_id[1:]) <= 30]
    led = MemoryLedger()
    led.fail_read = True
    assert cl.detect(quiet, client_id="acme", as_of=as_of) == []
    assert cc.ClaimBook(led).report(quiet, client_id="acme", as_of=as_of) == [] and led.reads == 0


def test_a_recorded_claim_the_ledger_does_not_show_refuses_the_report():
    """The ledger said 'recorded' but a read does not show the claim: never report an unchecked figure."""
    uses, as_of = _surge_uses()
    led = MemoryLedger()
    led.record = lambda *a: None
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).report(uses, client_id="acme", as_of=as_of)
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


def test_a_capped_figure_is_whole_cents_below_the_detectors_own():
    uses, as_of = _surge_uses()
    (_key, eid, display, ep), = cl.episodes(uses, as_of=as_of)
    full = cl.figure_cents(ep)
    for bad in (full, full + 1, -1, 1.0, True):
        with pytest.raises(ValueError):
            cl.capped_finding("acme", eid, display, ep, bad)
    one = cl.capped_finding("acme", eid, display, ep, full - 1)
    assert one.recoverable_value.amount_usd == Decimal(full - 1) / 100
    assert one.methodology_id == cl.METHODOLOGY_ID_CAPPED and "already claimed" in one.cause_description
    assert one.cause_description.count("$") == 1
    zero = cl.capped_finding("acme", eid, display, ep, 0)
    assert zero.recoverable_value is None and zero.methodology_id == cl.METHODOLOGY_ID_CLAIMED
    assert "$" not in zero.cause_description and zero.evidence_class.value == "UNKNOWN"
    assert one.finding_id == zero.finding_id == cl.detect(uses, client_id="acme", as_of=as_of)[0].finding_id
    assert cl.new_finding_id("acme", eid, ep) == one.finding_id


def test_a_capped_finding_for_a_long_code_keeps_its_span_in_the_text():
    """The longest legal code still gives a capped cause naming first and last day (the cap is checked by them). Its
    text stays under CAUSE_DESCRIPTION_MAX_CHARS (887 of 1024 here), so the short form is not reached by any legal
    code: mutants on that branch are equivalent (unreachable)."""
    uses, as_of = _surge_uses()
    code = "Z" * 64
    uses = [u.model_copy(update={"code": code}) for u in uses]
    (_key, eid, display, ep), = cl.episodes(uses, as_of=as_of)
    f = cl.capped_finding("acme", eid, display, ep, 1)
    assert len(f.cause_description) < 1024
    assert SPAN.search(f.cause_description).groups() == (ep.start.isoformat(), ep.end.isoformat())


def test_defaults_are_the_documented_bounds():
    """docs/rr/coupon-leaks.md section 6: pages of 10,000 (ledger-rust MAX_PAGE), 20 s, 1,000,000 entries."""
    from store_connector.ledger import READ_PAGE_MAX
    assert cc.DEFAULT_PAGE == READ_PAGE_MAX == 10_000
    assert cc.DEFAULT_MAX_ENTRIES == 1_000_000 and cc.DEFAULT_DEADLINE_S == 20.0
    book = cc.ClaimBook(MemoryLedger())
    assert (book._page, book._max_entries, book._deadline_s) == (10_000, 1_000_000, 20.0)
    assert repr(book) == "ClaimBook()"


def test_the_refusal_carries_its_code_and_message():
    e = cc.ClaimsUnavailable("COUPON_LEDGER_UNREADABLE", "the ledger's entries could not be read")
    assert e.code == "COUPON_LEDGER_UNREADABLE" and str(e) == "the ledger's entries could not be read"


def test_a_claim_is_immutable_and_its_event_id_and_payload_bind_the_summary():
    c = cc.Claim(scope="0" * 40, finding_id="rrf1-" + "1" * 40, lo=DAY0.date(), hi=DAY0.date(), rec_cents=5, cents=4)
    with pytest.raises(Exception):
        c.cents = 5
    assert re.fullmatch(r"rrcc1-[0-9a-f]{48}", c.event_id())
    assert c.payload() == {"summary": c.summary()}
    assert c.event_id() != cc.Claim(scope="0" * 40, finding_id="rrf1-" + "1" * 40, lo=DAY0.date(), hi=DAY0.date(),
                                    rec_cents=5, cents=3).event_id()


def test_a_repeated_seq_inside_one_page_is_refused():
    led = MemoryLedger()
    led.read_events = lambda after_seq, limit: [{"seq": 3, "department": "rr_store"},
                                                {"seq": 3, "department": "rr_store"}]
    with pytest.raises(cc.ClaimsUnavailable) as e:
        cc.ClaimBook(led).sync()
    assert e.value.code == "COUPON_LEDGER_STATE_UNREADABLE"


def test_a_page_another_sync_already_applied_is_skipped_not_counted_twice():
    """Two syncs of one book can overlap (no lock across the read): entries the other applied are skipped, so they
    are neither counted twice against max_entries nor read as out of order."""
    led = MemoryLedger()
    for i in range(4):
        _record_claim(led, i)
    book = cc.ClaimBook(led, page=10, max_entries=4)
    real = led.read_events
    nested = []

    def read(after_seq, limit):
        page = real(after_seq, limit)
        if not nested:
            nested.append(1)
            book.sync()                           # the other sync applies the same entries first
        return page

    led.read_events = read
    book.sync()
    assert book._entries == 4 and book._after == 3


def test_an_unpriced_finding_before_a_priced_one_does_not_stop_the_priced_claim():
    uses, as_of = _surge_uses()
    unpriced = [u.model_copy(update={"code": "AAA", "order_id": "a" + u.order_id, "sole_code_discount_usd": None})
                for u in uses]
    priced = [u.model_copy(update={"code": "BBB", "order_id": "b" + u.order_id}) for u in uses]
    led = MemoryLedger()
    out = cc.ClaimBook(led).report(unpriced + priced, client_id="acme", as_of=as_of)
    assert [f.entity_id for f in out] == ["AAA", "BBB"]
    assert out[0].recoverable_value is None and out[1].recoverable_value is not None
    assert len(led.entries) == 1


def test_a_negative_capped_figure_is_refused_by_the_guard_itself():
    uses, as_of = _surge_uses()
    (_key, eid, display, ep), = cl.episodes(uses, as_of=as_of)
    with pytest.raises(ValueError, match="whole number of cents"):
        cl.capped_finding("acme", eid, display, ep, -1)


def test_the_summary_takes_24_digit_cents_and_refuses_25_or_a_leading_zero():
    head = "ll1 " + "0" * 40 + " rrf1-" + "f" * 40 + " 2026-09-01 2026-09-01 "
    assert cc.Claim.parse(head + "9" * 24 + " " + "1" + "0" * 23).rec_cents == 10 ** 24 - 1
    assert cc.Claim.parse(head + "0 0").cents == 0 and cc.Claim.parse(head + "10 1").rec_cents == 10
    for bad in ("1" + "0" * 24 + " 1", "1 " + "1" + "0" * 24, "01 1", "1 01"):
        with pytest.raises(ValueError):
            cc.Claim.parse(head + bad)


def test_a_claim_already_on_the_ledger_does_not_stop_a_new_one_after_it():
    """Two codes: the first's claim is on the ledger from an earlier read; the second's must still be recorded."""
    uses, as_of = _surge_uses()
    a = [u.model_copy(update={"code": "AAA", "order_id": "a" + u.order_id}) for u in uses]
    b = [u.model_copy(update={"code": "BBB", "order_id": "b" + u.order_id}) for u in uses]
    led = MemoryLedger()
    book = cc.ClaimBook(led)
    book.report(a, client_id="acme", as_of=as_of)
    out = book.report(a + b, client_id="acme", as_of=as_of)
    assert len(led.entries) == 2 and [f.recoverable_value is not None for f in out] == [True, True]


def test_an_effective_figure_never_goes_below_zero_when_others_claim_more_than_recorded():
    led = MemoryLedger()
    d = DAY0.date()
    big = cc.Claim(scope="0" * 40, finding_id="rrf1-" + "1" * 40, lo=d, hi=d, rec_cents=900, cents=900)
    small = cc.Claim(scope="0" * 40, finding_id="rrf1-" + "2" * 40, lo=d, hi=d, rec_cents=100, cents=50)
    for c in (big, small):
        led.record(c.event_id(), cc.EVENT_TYPE, c.finding_id, c.payload(), c.summary())
    book = cc.ClaimBook(led)
    book.sync()
    assert book.effective(big.event_id()) == 900 and book.effective(small.event_id()) == 0
