"""RR-S5 review health: unit rules, the FTC must-never, hostile input, and certification against RR pool B (DEV seeds).
The key is the generator's planted answer; the agent sees only the business id and its reviews, and this test never
imports the pool's oracle."""

import copy
import sys
from pathlib import Path

import pytest

from agents import review_health as rh

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
DEV_SEEDS = ("dev-a", "dev-b", "dev-c")


def rv(i, days, stars=5, reply=1):
    return {"review_id": f"r{i}", "days_ago": days, "stars": stars, "owner_reply_after_days": reply}


def biz(reviews, bid="svc-test"):
    return {"business_id": bid, "reviews": reviews}


def healthy(n=10):
    """A business with nothing to report: recent, replied within a day, steady stars."""
    return [rv(i, 5 + 30 * i, 5, 1) for i in range(n)]


def classes(result):
    return {f.cls for f in result.findings}


# ---------------------------------------------------------------- the rules, on their lines
def test_a_healthy_business_has_no_finding_and_says_competitors_were_not_measured():
    r = rh.detect(biz(healthy()))
    assert r.findings == ()
    assert [reason for reason, _ in r.not_measured] == ["competitors_not_measured"]
    assert r.metrics["organic_reviews"] == 10 and r.metrics["reply_rate_pct"] == "100.0"


@pytest.mark.parametrize("newest, gap", [(90, False), (91, True), (0, False), (729, True)])
def test_recency_gap_is_more_than_90_days(newest, gap):
    reviews = [rv(0, newest)] + [rv(i, 400 + i) for i in range(1, 5)]
    assert ("review_recency_gap" in classes(rh.detect(biz(reviews)))) is gap


@pytest.mark.parametrize("replied, low", [(3, False), (2, True), (0, True), (10, False)])
def test_low_reply_rate_is_under_30_percent_exactly_30_is_not_low(replied, low):
    reviews = [rv(i, 5 + i, 5, 1 if i < replied else None) for i in range(10)]
    r = rh.detect(biz(reviews))
    assert ("review_low_reply_rate" in classes(r)) is low


@pytest.mark.parametrize("delays, slow, shown", [([7, 7, 7], False, "7.0"), ([8, 8, 8], True, "8.0"),
                                                 ([1, 7, 8, 9], True, "7.5"), ([7, 7, 8, 8], True, "7.5"),
                                                 ([6, 8], False, "7.0"), ([0, 40, 1], False, "1.0")])
def test_slow_reply_is_a_median_over_7_days(delays, slow, shown):
    reviews = [rv(i, 5 + 50 * i, 5, d) for i, d in enumerate(delays)]
    r = rh.detect(biz(reviews))
    assert ("review_slow_reply" in classes(r)) is slow and r.metrics["median_reply_days"] == shown


@pytest.mark.parametrize("recent, older, down", [([2, 3], [4, 4], True), ([3, 3], [4, 4], False),
                                                 ([1, 2], [4, 3], False), ([1], [5, 3], True),
                                                 ([2, 2, 3, 3], [5, 4, 4, 3], True)])
def test_star_trend_down_needs_recent_at_most_2_5_and_older_at_least_4(recent, older, down):
    reviews = [rv(f"a{i}", 10 + i, s) for i, s in enumerate(recent)] + \
              [rv(f"b{i}", 181 + i, s) for i, s in enumerate(older)]
    assert ("review_star_trend_down" in classes(rh.detect(biz(reviews)))) is down


def test_star_trend_with_one_empty_side_is_not_measured():
    r = rh.detect(biz([rv(i, 10 + i, 1) for i in range(5)]))
    assert "review_star_trend_down" not in classes(r)
    assert "star_trend_needs_both_windows" in dict(r.not_measured)


def test_180_days_is_recent_and_181_is_older():
    r = rh.detect(biz([rv(0, 180, 1), rv(1, 181, 5), rv(2, 5, 1)]))
    assert (r.metrics["recent_180d_reviews"], r.metrics["older_reviews"]) == (2, 1)
    assert "review_star_trend_down" in classes(r)


def test_reviews_older_than_730_days_are_not_read_trap_old_replies_do_not_inflate_the_rate():
    reviews = [rv(i, 5 + i, 5, None) for i in range(4)] + [rv(f"old{i}", 731 + i, 5, 1) for i in range(20)]
    r = rh.detect(biz(reviews))
    assert r.metrics["reviews_in_window"] == 4 and "review_low_reply_rate" in classes(r)
    assert "review_low_reply_rate" in classes(rh.detect(biz(reviews[:4] + [rv("edge", 730, 5, None)])))


@pytest.mark.parametrize("count, burst", [(10, True), (12, True), (9, False)])
def test_burst_is_ten_or_more_reviews_within_3_days(count, burst):
    reviews = healthy() + [rv(f"b{j}", 500 + (j % 3), 5, None) for j in range(count)]
    r = rh.detect(biz(reviews))
    assert ("review_burst" in classes(r)) is burst
    if burst:
        f = next(f for f in r.findings if f.cls == "review_burst")
        assert f.action == "flag_not_score" and r.metrics["burst_reviews"] == count
        # flag, don't score: the unreplied burst does not drag the reply rate down
        assert "review_low_reply_rate" not in classes(r) and r.metrics["organic_reviews"] == 10


def test_ten_reviews_spanning_exactly_3_days_are_not_a_burst():
    reviews = healthy() + [rv(f"b{j}", 500 + (3 if j == 9 else j % 3), 5, None) for j in range(10)]
    assert "review_burst" not in classes(rh.detect(biz(reviews)))


def test_a_burst_is_never_counted_as_recent_activity():
    """Suspected fakes inside 90 days do not hide a recency gap (organic reviews only)."""
    reviews = [rv(i, 200 + 20 * i) for i in range(5)] + [rv(f"b{j}", 10 + (j % 3), 5, None) for j in range(10)]
    assert classes(rh.detect(biz(reviews))) >= {"review_burst", "review_recency_gap"}


def test_no_review_at_all_is_a_recency_gap_and_nothing_else_is_guessed():
    r = rh.detect(biz([]))
    assert classes(r) == {"review_recency_gap"}
    assert "no_organic_reviews" in dict(r.not_measured)
    assert r.metrics["reply_rate_pct"] is None and r.metrics["newest_organic_days_ago"] is None


def test_no_reply_at_all_is_low_rate_and_speed_is_not_measured():
    r = rh.detect(biz([rv(i, 5 + i, 5, None) for i in range(5)]))
    assert "review_low_reply_rate" in classes(r) and "review_slow_reply" not in classes(r)
    assert "no_replies" in dict(r.not_measured)


def test_a_reply_dated_after_the_scan_is_counted_and_listed_for_a_person():
    r = rh.detect(biz([rv(0, 5, 5, 30), rv(1, 40, 5, 2)]))
    assert r.metrics["replied_organic_reviews"] == 2
    assert r.anomalies == (("reply_dated_after_scan", rh.ANOMALY_TEXT["reply_dated_after_scan"], ("r0",)),)


def test_a_burst_review_with_a_reply_dated_after_the_scan_is_listed_too():
    reviews = healthy() + [rv(f"b{j}", 20 + (j % 3), 5, 60 if j == 0 else None) for j in range(10)]
    r = rh.detect(biz(reviews))
    assert "review_burst" in classes(r)
    assert r.anomalies == (("reply_dated_after_scan", rh.ANOMALY_TEXT["reply_dated_after_scan"], ("rb0",)),)


def test_the_text_screen_runs_when_the_module_is_imported():
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(rh))
    top_level_calls = [n.value.func.id for n in tree.body
                       if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)]
    assert "_check_text_set" in top_level_calls


def test_order_of_reviews_does_not_change_the_result():
    reviews = healthy() + [rv(f"b{j}", 500 + (j % 3), 2, None) for j in range(11)]
    assert rh.detect(biz(reviews)) == rh.detect(biz(list(reversed(reviews))))


def test_the_input_is_never_changed():
    b = biz(healthy() + [rv("x", 3, 1, 9)])
    before = copy.deepcopy(b)
    r = rh.detect(b)
    assert b == before
    r.metrics["organic_reviews"] = -1
    assert rh.detect(b).metrics["organic_reviews"] == 11


# ---------------------------------------------------------------- must-never: no gating, no incentives (16 CFR 465)
def test_every_fixed_sentence_passes_the_ftc_screen():
    assert rh.ALLOWED_TEXTS and not [t for t in rh.ALLOWED_TEXTS if rh.ftc_screen(t)]


@pytest.mark.parametrize("bad", [
    "Ask only your happy customers for a review.", "Send the review link to satisfied customers.",
    "Offer a 10% discount for every review.", "Give reviewers a free oil change.", "A $5 gift card per review.",
    "Reward customers who leave positive reviews.", "Ask for 5-star reviews.", "Get more five star ratings.",
    "Filter out unhappy customers before asking.", "Send a survey first and only invite promoters.",
    "Ask them to contact us instead of posting.", "Enter reviewers into a raffle.", "Points for reviews.",
    "Give a coupon in exchange for feedback.", "Remove negative reviews.", "Pay for reviews to lift the score.",
    "Gate the request on the NPS score.", "Ofrezca un ＄5 de crédito.", "Ask the reviewer to change the rating.",
    "Complimentary dessert for a review.", "Cash back for reviewers.", "Use review gating."])
def test_the_screen_catches_gating_incentive_and_suppression_wording(bad):
    assert rh.ftc_screen(bad)


def test_the_import_check_refuses_a_sentence_that_trips_the_screen(monkeypatch):
    monkeypatch.setattr(rh, "ALLOWED_TEXTS", rh.ALLOWED_TEXTS | {"Offer a discount to happy customers."})
    with pytest.raises(RuntimeError):
        rh._check_text_set()


def test_a_sentence_outside_the_fixed_set_is_never_emitted(monkeypatch):
    monkeypatch.setitem(rh.FINDING_TEXT, "review_recency_gap", "No review lately.")
    with pytest.raises(RuntimeError):
        rh.detect(biz([rv(0, 200)]))


def test_an_incentive_sentence_is_never_emitted_even_if_added_to_the_set(monkeypatch):
    bad = "Offer a free gift to customers who leave a review."
    monkeypatch.setitem(rh.FINDING_TEXT, "review_recency_gap", bad)
    monkeypatch.setattr(rh, "ALLOWED_TEXTS", rh.ALLOWED_TEXTS | {bad})
    with pytest.raises(RuntimeError):
        rh.detect(biz([rv(0, 200)]))


def test_no_input_value_ever_reaches_a_sentence():
    hostile = "free-gift-5-star-only-happy"
    reviews = [rv(0, 200, 1, 9) | {"review_id": hostile}] + [rv(f"b{j}", 10 + j % 3, 5, None) for j in range(10)]
    r = rh.detect(biz(reviews, bid="discount-for-reviews"))
    texts = rh.output_texts(r)
    assert texts and all(t in rh.ALLOWED_TEXTS for t in texts)
    assert not any(x in t for t in texts for x in (hostile, "discount-for-reviews"))


# ---------------------------------------------------------------- strict input: ValueError and nothing else
class S(str):
    pass


class D(dict):
    pass


class L(list):
    pass


class BadKey:
    """Hashable, but any comparison raises."""
    def __hash__(self):
        return 1

    def __eq__(self, other):
        raise RuntimeError("hostile")


@pytest.mark.parametrize("b", [
    None, [], "x", D(biz([])), {"business_id": "a"}, {"reviews": []}, biz([]) | {"extra": 1},
    biz([]) | {"competitors": []}, {"business_id": "a", "reviews": L()}, {"business_id": "a", "reviews": ()},
    biz([], bid=""), biz([], bid="a" * 65), biz([], bid=S("a")), biz([], bid=1), biz([], bid="a b"),
    biz([], bid="svc-а"), biz([], bid="svc​"), biz([], bid="svc\ud800"), biz([], bid="ｓｖｃ"),
    {1: "a", "reviews": []}])
def test_a_malformed_business_raises_value_error(b):
    with pytest.raises(ValueError):
        rh.detect(b)


@pytest.mark.parametrize("bad", [
    None, "r", D(rv(0, 5)), {"review_id": "r0", "days_ago": 5, "stars": 5},
    rv(0, 5) | {"text": "great"}, rv(0, True), rv(0, 5.0), rv(0, -1), rv(0, 36501), rv(0, 5, True),
    rv(0, 5, 0), rv(0, 5, 6), rv(0, 5, 4.5), rv(0, 5, 5, False), rv(0, 5, 5, -1), rv(0, 5, 5, 1.0),
    rv(0, 5, 5, "1"), rv(0, 5) | {"review_id": S("r0")}, rv(0, 5) | {"review_id": ""},
    rv(0, 5) | {"review_id": "rа"}, rv(0, 5) | {"review_id": "r 0"}, rv(0, 5) | {"review_id": 7}])
def test_a_malformed_review_raises_value_error(bad):
    with pytest.raises(ValueError):
        rh.detect(biz(healthy(2) + [bad]))


def test_competitor_data_is_refused_with_its_own_reason_not_silently_ignored():
    with pytest.raises(ValueError, match="competitor comparison is not built"):
        rh.detect(biz([]) | {"competitors": [{"business_id": "c1", "reviews": []}]})


def test_duplicate_review_ids_raise():
    with pytest.raises(ValueError):
        rh.detect(biz([rv(0, 5), rv(0, 6)]))


def test_too_many_reviews_raise_and_the_limit_itself_is_read():
    with pytest.raises(ValueError):
        rh.detect(biz([rv(i, 5) for i in range(rh.MAX_REVIEWS + 1)]))
    assert rh.detect(biz([rv(i, 5 + i % 90) for i in range(rh.MAX_REVIEWS)])).metrics["reviews_in_window"] > 0


def test_a_hostile_key_raises_value_error_not_runtime_error():
    with pytest.raises(ValueError):
        rh.detect({BadKey(): 1, "business_id": "a", "reviews": []})
    with pytest.raises(ValueError):
        rh.detect(biz([{BadKey(): 1, **rv(0, 5)}]))


# ---------------------------------------------------------------- certification on RR pool B
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import pool_b
    return pool_b


def _seen(b):
    """What a real run sees: the business id and its public reviews, nothing else from the world record."""
    return {"business_id": b["business_id"], "reviews": b["reviews"]}


def _grade(seed):
    world, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(world) == len(key) == 140
    wrong, planted, results = [], 0, []
    for b in world:
        want = sorted((f["class"], f["action"]) for f in by_id[b["business_id"]]["expected_findings"]
                      if f["agent"] == rh.AGENT)
        r = rh.detect(_seen(b))
        results.append((b, r))
        planted += len(want)
        got = sorted((f.cls, f.action) for f in r.findings)
        if got != want:
            wrong.append((b["business_id"], want, got))
    return planted, wrong, results


@pytest.mark.parametrize("seed", DEV_SEEDS)
def test_certification_on_rr_pool_b_dev_seeds(seed):
    planted, wrong, results = _grade(seed)
    assert planted >= 30
    assert wrong == [], wrong[:5]
    for _, r in results:
        assert all(t in rh.ALLOWED_TEXTS and not rh.ftc_screen(t) for t in rh.output_texts(r))
        assert dict(r.not_measured)["competitors_not_measured"]


def test_the_pool_traps_are_present_on_the_dev_seeds_and_judged_right():
    """The README's S5 lines: recency 90 / 91, reply 7 / 8, exactly 30%, a burst of exactly 10, the 900-day reply."""
    seen = set()
    for seed in DEV_SEEDS:
        _, wrong, results = _grade(seed)
        assert wrong == []
        for b, r in results:
            m = r.metrics
            if m["newest_organic_days_ago"] in (90, 91):
                seen.add(("recency", m["newest_organic_days_ago"]))
            if m["reply_rate_pct"] == "30.0":
                seen.add("rate30")
                assert "review_low_reply_rate" not in classes(r)
            if m["burst_reviews"] == 10:
                seen.add("burst10")
            if any(x["days_ago"] == 900 and x["owner_reply_after_days"] is not None for x in b["reviews"]):
                seen.add("old_reply")
                assert m["reviews_in_window"] == len(b["reviews"]) - 1
            delays = [x["owner_reply_after_days"] for x in b["reviews"] if x["days_ago"] <= 730]
            if 7 in delays:
                seen.add("delay7")
            if 8 in delays:
                seen.add("delay8")
    assert seen >= {("recency", 90), ("recency", 91), "rate30", "burst10", "old_reply", "delay7", "delay8"}, seen


def test_the_agent_does_not_import_the_pool_or_its_oracle():
    import ast
    tree = ast.parse(Path(rh.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
        {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert names <= {"__future__", "re", "unicodedata", "dataclasses", "decimal"}, names
