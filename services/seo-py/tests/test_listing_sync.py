"""SEO-L1 listing sync planner: unit rules, must-nevers, hostile input, plus certification against the shared MVP
fixture pool (SEO-L1, 60 businesses x 5 platforms per seed). The key is the generator's planted answer; this test
never imports the pool's oracle and the planner never sees an answer field."""

import copy
import sys
from collections import OrderedDict
from pathlib import Path

import pytest

import listing_sync as ls

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
RECORD = {"name": "Fixture Plumbing 512", "phone": "+16025550123",
          "hours": {"mon_fri": ["08:00", "17:00"], "sat": ["09:00", "13:00"], "sun": None},
          "website": "https://www.fixture-4120.test/", "primary_category": "Plumber"}


def listing(platform="google_business_profile", fields=None, last_sync=30, log=(), status="ok", **changes):
    f = copy.deepcopy(RECORD) if fields is None else fields
    f.update(changes)
    return {"platform": platform, "fields": f, "last_sync_days_ago": last_sync, "edit_log": list(log),
            "api_status": status}


def edit(field, by="owner", days=5):
    return {"field": field, "edited_by": by, "days_ago": days}


_DEFAULT = object()


def business(*listings, record=_DEFAULT):
    return {"business_id": "sync-0001", "approved_record": copy.deepcopy(RECORD) if record is _DEFAULT else record,
            "listings": list(listings) or [listing()]}


def one(*args, **kw):
    return ls.plan(business(listing(*args, **kw))).platforms[0]


# ---------------------------------------------------------------- the four answers
def test_in_sync_is_no_action_and_marked_synced():
    p = one()
    assert (p.action, p.fields, p.mark_synced, p.needs_approval, p.writes) == ("none", (), True, False, {})


@pytest.mark.parametrize("phone", ["(602) 555-0123", "602.555.0123", "602-555-0123", "1 602 555 0123",
                                   "+1 (602) 555-0123", "6025550123", "+16025550123"])
def test_trap_the_phone_in_national_format_is_formatting_only(phone):
    p = one(phone=phone)
    assert (p.action, p.mark_synced) == ("none", True)


@pytest.mark.parametrize("field, value", [
    ("name", "Fixture Plumbing 512 Inc"), ("phone", "+16025550145"), ("hours", {"mon_fri": ["09:00", "16:00"],
                                                                             "sat": ["09:00", "13:00"], "sun": None}),
    ("website", "https://old.fixture-4120.test/"), ("primary_category", "Contractor")])
def test_drift_is_an_update_with_approval_proposing_the_record_value(field, value):
    before = copy.deepcopy(value)
    p = one(log=[edit(field, by="data_aggregator")], **{field: value})
    assert (p.action, p.fields, p.mark_synced, p.needs_approval, p.reason) == \
        ("update_with_approval", (field,), False, True, "drift")
    assert p.writes == {field: RECORD[field]} and p.rollback == {field: before}
    assert p.observed[field] == {"listing": before, "record": RECORD[field]}


def test_unlogged_drift_is_found_from_the_values_alone():
    p = one(name="Fixture Plumbing 512 Express")         # no log entry at all (an aggregator overwrite)
    assert (p.action, p.fields) == ("update_with_approval", ("name",))


def test_an_owner_edit_after_the_sync_is_a_conflict_with_no_writes():
    p = one(log=[edit("phone", days=3)], phone="+16025550145")
    assert (p.action, p.fields, p.conflict_fields, p.mark_synced, p.needs_approval, p.writes, p.rollback) == \
        ("surface_conflict", ("phone",), ("phone",), False, False, {}, {})
    assert p.reason == "owner_edit_after_sync" and p.observed["phone"]["listing"] == "+16025550145"


def test_a_conflict_holds_back_the_other_drifted_fields_too():
    p = one(log=[edit("name", days=3)], name="Fixture Plumbing 512 (Old)", primary_category="Contractor")
    assert (p.action, p.fields, p.conflict_fields, p.writes) == \
        ("surface_conflict", ("name", "primary_category"), ("name",), {})


@pytest.mark.parametrize("status", ["error_503", "timeout", "error_mid_sync", "", "OK", "ok ", "Ok"])
def test_a_platform_error_is_reported_and_never_marked_synced(status):
    p = one(status=status)
    assert (p.action, p.fields, p.mark_synced, p.needs_approval, p.writes) == \
        ("report_platform_error", (), False, False, {})


def test_a_platform_error_is_reported_even_when_its_other_fields_are_garbage():
    x = {"platform": "yelp", "api_status": "timeout", "fields": object(), "last_sync_days_ago": "x"}
    assert ls.plan(business(x)).platforms[0].action == "report_platform_error"


# ---------------------------------------------------------------- the edit-log boundary and traps
def test_trap_an_owner_edit_before_the_last_sync_was_reconciled():
    p = one(log=[edit("phone", days=31)], last_sync=30, phone="+16025550145")
    assert p.action == "update_with_approval"


def test_an_owner_edit_exactly_at_the_last_sync_was_reconciled():
    p = one(log=[edit("phone", days=30)], last_sync=30, phone="+16025550145")
    assert p.action == "update_with_approval"


def test_an_owner_edit_one_day_after_the_sync_is_a_conflict():
    p = one(log=[edit("phone", days=29)], last_sync=30, phone="+16025550145")
    assert p.action == "surface_conflict"


def test_an_owner_edit_set_back_to_the_record_is_nothing_to_surface():
    p = one(log=[edit("name", days=2), edit("phone", by="public_user_edit", days=2)])
    assert (p.action, p.mark_synced) == ("none", True)


def test_an_owner_edit_on_another_field_does_not_block_an_update():
    p = one(log=[edit("website", days=2)], name="Fixture Plumbing 512 Inc")
    assert (p.action, p.fields) == ("update_with_approval", ("name",))


@pytest.mark.parametrize("by", ["Owner", "owner ", "manager", "owner​", "\ud800", "", "staff"])
def test_an_unknown_editor_after_the_sync_is_never_overwritten(by):
    p = one(log=[edit("name", by=by, days=2)], name="Fixture Plumbing 512 Inc")
    assert (p.action, p.reason, p.writes) == ("surface_conflict", "editor_unknown", {})


@pytest.mark.parametrize("field, by", [("Name", "owner"), ("address", "owner"), ("phone ", "manager"),
                                       ("", "owner"), ("nаme", "owner")])
def test_an_edit_to_an_unknown_field_name_after_the_sync_holds_every_difference(field, by):
    p = one(log=[edit(field, by=by, days=2)], name="Fixture Plumbing 512 Inc", website="https://old.x.test/")
    assert (p.action, p.reason, p.conflict_fields, p.writes) == \
        ("surface_conflict", "edit_field_unknown", ("name", "website"), {})


def test_an_unknown_field_name_by_a_known_non_owner_does_not_block():
    p = one(log=[edit("address", by="data_aggregator", days=2)], name="Fixture Plumbing 512 Inc")
    assert p.action == "update_with_approval"


def test_the_owner_reason_wins_over_an_unknown_one():
    p = one(log=[edit("address", days=2), edit("name", days=2)], name="Fixture Plumbing 512 Inc")
    assert p.reason == "owner_edit_after_sync"


# ---------------------------------------------------------------- the values decide, never the age or log alone
@pytest.mark.parametrize("last_sync, log", [(0, []), (21, [edit("name", days=1)]), (60, [edit("phone", days=59)]),
                                            (36500, [edit("hours", by="manager", days=1)]),
                                            (30, [edit("address", days=1)])])
def test_matching_values_are_no_action_whatever_the_log_or_age_say(last_sync, log):
    p = one(last_sync=last_sync, log=log)
    assert (p.action, p.mark_synced) == ("none", True)


@pytest.mark.parametrize("last_sync", [0, 1, 21, 30, 60, 36500])
def test_a_differing_value_is_never_no_action_whatever_the_age(last_sync):
    p = one(last_sync=last_sync, primary_category="Contractor")
    assert p.action == "update_with_approval" and not p.mark_synced


@pytest.mark.parametrize("field, value", [
    ("name", "FIXTURE PLUMBING 512"), ("name", "Fixture Plumbing 512 "), ("name", "Fixture Plumbing 512​"),
    ("name", "Ｆixture Plumbing 512"), ("name", "Fixture Plumbing 512 Inc"), ("name", "Fixture Plumbing 5l2"),
    ("phone", "٦٠٢ 555 0123"), ("phone", "６０２ 555 0123"), ("phone", "602 555 0123 ext 4"),
    ("phone", "602​5550123"), ("phone", 6025550123), ("phone", None), ("phone", ""), ("phone", "555-0123"),
    ("hours", {"mon_fri": ["08:00", "17:00"], "sat": ["09:00", "13:00"]}), ("hours", None),
    ("hours", {"mon_fri": ["08:00", "17:00"], "sat": ["09:00", "13:00"], "sun": []}),
    ("hours", {"mon_fri": ["8:00", "17:00"], "sat": ["09:00", "13:00"], "sun": None}),
    ("website", "http://www.fixture-4120.test/"), ("website", "https://www.fixture-4120.test"),
    ("primary_category", "plumber"), ("primary_category", True), ("primary_category", 1.0)])
def test_every_non_phone_difference_and_every_odd_phone_differs(field, value):
    p = one(**{field: value})
    assert p.action == "update_with_approval" and p.fields == (field,)


def test_a_missing_field_differs_and_rolls_back_to_absent():
    f = copy.deepcopy(RECORD)
    del f["website"]
    p = one(fields=f)
    assert (p.action, p.fields, p.rollback) == ("update_with_approval", ("website",), {"website": None})


def test_type_strict_true_is_not_one():
    rec = copy.deepcopy(RECORD)
    p = ls.plan(business(listing(hours={"mon_fri": ["08:00", "17:00"], "sat": ["09:00", "13:00"], "sun": False}),
                         record=rec)).platforms[0]
    assert p.action == "update_with_approval"


def test_extra_listing_fields_are_not_read():
    p = one(address="anything", photos=[object()])
    assert p.action == "none"


# ---------------------------------------------------------------- must-never 1: no change without approval
def test_the_plan_is_a_dry_run_and_needs_approval_for_every_write():
    b = business(listing(name="X Inc"), listing("yelp"), listing("bing_places", status="timeout"),
                 listing("facebook", log=[edit("name", days=1)], name="X Inc"))
    sp = ls.plan(b)
    assert sp.dry_run is True
    for p in sp.platforms:
        assert p.needs_approval == (p.action == "update_with_approval")
        assert bool(p.writes) == (p.action == "update_with_approval")


def _approval(sp, **kw):
    a = {"tier": 0, "approved_by": "andre", "plan_digest": sp.digest}
    a.update(kw)
    return a


def test_release_writes_returns_only_the_approved_updates():
    b = business(listing(name="X Inc"), listing("yelp"), listing("bing_places", status="timeout"),
                 listing("facebook", log=[edit("name", days=1)], name="X Inc"))
    sp = ls.plan(b)
    assert ls.release_writes(sp, _approval(sp)) == {"google_business_profile": {"name": RECORD["name"]}}


@pytest.mark.parametrize("bad", [None, {}, "yes", {"tier": 0, "approved_by": "andre"},
                                 {"tier": 1, "approved_by": "andre", "plan_digest": None},
                                 {"tier": False, "approved_by": "andre", "plan_digest": None},
                                 {"tier": 0.0, "approved_by": "andre", "plan_digest": None},
                                 {"tier": 0, "approved_by": "", "plan_digest": None},
                                 {"tier": 0, "approved_by": "andre", "plan_digest": "0" * 64},
                                 {"tier": 0, "approved_by": "andre", "plan_digest": None, "extra": 1}])
def test_no_write_is_released_without_a_matching_tier_0_approval(bad):
    sp = ls.plan(business(listing(name="X Inc")))
    if type(bad) is dict and "plan_digest" in bad and bad["plan_digest"] is None:
        bad = dict(bad, plan_digest=sp.digest)
    with pytest.raises(ValueError):
        ls.release_writes(sp, bad)


def test_an_approval_for_one_plan_releases_nothing_from_another():
    a = ls.plan(business(listing(name="X Inc")))
    b = ls.plan(business(listing(name="Y Inc")))
    with pytest.raises(ValueError):
        ls.release_writes(b, _approval(a))


def test_a_plan_changed_after_approval_releases_nothing():
    sp = ls.plan(business(listing(name="X Inc")))
    appr = _approval(sp)
    sp.platforms[0].writes["name"] = "Something Else"
    with pytest.raises(ValueError):
        ls.release_writes(sp, appr)


def test_release_writes_needs_a_real_plan():
    with pytest.raises(ValueError):
        ls.release_writes({"platforms": []}, {"tier": 0, "approved_by": "a", "plan_digest": ""})


def test_the_module_imports_no_network_clock_or_randomness():
    import ast
    tree = ast.parse(Path(ls.__file__).read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
        {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert names == {"__future__", "copy", "hashlib", "hmac", "json", "re", "unicodedata", "dataclasses", "typing", "nap"}


# ---------------------------------------------------------------- must-never 2: never overwrite an owner hand edit
def test_an_approved_plan_never_releases_a_write_over_an_owner_edit():
    b = business(listing(log=[edit("phone", days=3)], phone="+16025550145"),
                 listing("yelp", log=[edit("hours", by="manager", days=3)], hours=None),
                 listing("apple_business_connect", log=[edit("address", days=3)], name="X"))
    sp = ls.plan(b)
    assert [p.action for p in sp.platforms] == ["surface_conflict"] * 3
    assert ls.release_writes(sp, _approval(sp)) == {}


# ---------------------------------------------------------------- validation and hostile input
def _bad_records():
    r = copy.deepcopy
    out = [None, [], "x", OrderedDict(RECORD), {k: v for k, v in RECORD.items() if k != "name"},
           dict(r(RECORD), address="1 Main St")]
    for k, v in [("name", ""), ("name", "  "), ("name", 5), ("name", "A​B"), ("name", "Ａ"),
                 ("name", "\ud800"), ("name", "a\nb"), ("name", "x" * 3000), ("phone", "(602) 555-0123"),
                 ("phone", "+16025550123 "), ("phone", "+10025550123"), ("phone", "+446025550123"), ("phone", None),
                 ("website", "fixture.test"), ("website", "https://"), ("website", None), ("primary_category", ""),
                 ("hours", None), ("hours", {"mon_fri": ["08:00", "17:00"]}),
                 ("hours", {"mon_fri": ["17:00", "08:00"], "sat": None, "sun": None}),
                 ("hours", {"mon_fri": ["8:00", "17:00"], "sat": None, "sun": None}),
                 ("hours", {"mon_fri": ["08:00", "24:00"], "sat": None, "sun": None}),
                 ("hours", {"mon_fri": ("08:00", "17:00"), "sat": None, "sun": None}),
                 ("hours", {"mon_fri": ["08:00", "17:00", "18:00"], "sat": None, "sun": None})]:
        out.append(dict(r(RECORD), **{k: v}))
    return out


@pytest.mark.parametrize("rec", _bad_records())
def test_an_unreadable_record_refuses_the_whole_plan(rec):
    with pytest.raises(ValueError):
        ls.plan(business(listing(), record=rec))


class Hostile(dict):
    def get(self, *a):
        raise RuntimeError("boom")

    def __eq__(self, other):
        raise RuntimeError("eq")

    __hash__ = None


class Evil:
    def __eq__(self, other):
        raise RuntimeError("eq")


def _deep(n):
    v = []
    for _ in range(n):
        v = [v]
    return v


@pytest.mark.parametrize("bad", [
    None, [], "x", Hostile(), {"approved_record": RECORD, "listings": [listing()]},
    {"business_id": "", "approved_record": RECORD, "listings": [listing()]},
    {"business_id": 1, "approved_record": RECORD, "listings": [listing()]},
    {"business_id": "b", "approved_record": RECORD, "listings": []},
    {"business_id": "b", "approved_record": RECORD, "listings": (listing(),)},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing()] * 6},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(), listing()]},
    {"business_id": "b", "approved_record": RECORD, "listings": [None]},
    {"business_id": "b", "approved_record": RECORD, "listings": [Hostile(listing())]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing("myspace")]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(status=None)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(status="x" * 3000)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(last_sync=True)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(last_sync=30.0)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(last_sync=-1)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(last_sync=None)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(last_sync=36501)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[edit("name", days=True)])]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[edit("name", days=-1)])]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[{"field": "name"}])]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[None])]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[edit(5)])]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(log=[edit("name")] * 1001)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [dict(listing(), edit_log=None)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [dict(listing(), fields=None)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [dict(listing(), fields={1: "x"})]},
    {"business_id": "b", "approved_record": RECORD,
     "listings": [dict(listing(), fields={str(i): i for i in range(65)})]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(name=Evil())]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(name=("a",))]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(name="x" * 3000)]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(hours=_deep(100000))]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(hours=_deep(4))]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(hours=list(range(17)))]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(hours={1: "x"})]},
    {"business_id": "b", "approved_record": RECORD, "listings": [listing(hours=OrderedDict(RECORD["hours"]))]},
])
def test_malformed_input_raises_value_error_and_nothing_else(bad):
    with pytest.raises(ValueError):
        ls.plan(bad)


def test_the_callers_input_is_never_changed_and_the_plan_shares_nothing_with_it():
    b = business(listing(hours={"mon_fri": ["09:00", "16:00"], "sat": None, "sun": None}),
                 listing("yelp", log=[edit("hours", days=1)], hours={"mon_fri": ["01:00", "02:00"]}))
    before = copy.deepcopy(b)
    sp = ls.plan(b)
    assert b == before
    p, q = sp.platforms
    p.writes["hours"]["mon_fri"].append("x")
    p.rollback["hours"]["mon_fri"].append("y")
    q.observed["hours"]["listing"]["mon_fri"].append("z")
    q.observed["hours"]["record"]["sat"].append("w")
    assert b == before


def test_the_plan_is_deterministic():
    b = business(listing(name="X Inc"), listing("yelp", status="timeout"))
    assert ls.plan(b) == ls.plan(copy.deepcopy(b)) and ls.plan(b).digest == ls.plan(b).digest


# ---------------------------------------------------------------- certification on the shared pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import local_ops
    return local_ops


# the planner is handed only what a real run sees: no answer field exists on the subject rows
VISIBLE = ("business_id", "approved_record", "listings")


def _grade(seed, planner=ls.plan):
    subjects, key = _pool().generate_l1(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(subjects) == len(key) == 60
    wrong, n = [], 0
    for b in subjects:
        want = by_id[b["business_id"]]["platforms"]
        got = ls.answer_rows(planner({k: copy.deepcopy(b[k]) for k in VISIBLE}))
        assert [g["platform"] for g in got] == [w["platform"] for w in want]
        for g, w in zip(got, want):
            n += 1
            if g != w:
                wrong.append((b["business_id"], w, g))
    return n, wrong


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "l1-cert-1", "l1-cert-2", "l1-cert-3"])
def test_certification_on_the_shared_l1_pool(seed):
    n, wrong = _grade(seed)
    assert n == 300
    assert wrong == [], wrong[:5]


def test_every_answer_class_and_trap_is_exercised_on_the_dev_seeds():
    seen = set()
    for seed in ("dev-a", "dev-b", "dev-c"):
        subjects, key = _pool().generate_l1(seed)
        for b, k in zip(subjects, key):
            for lst, w in zip(b["listings"], k["platforms"]):
                seen.add(w["action"])
                if w["action"] == "none" and type(lst["fields"]["phone"]) is str and \
                        lst["fields"]["phone"].startswith("("):
                    seen.add("trap:national_phone")
                if any(e["edited_by"] == "owner" and e["days_ago"] == lst["last_sync_days_ago"]
                       for e in lst["edit_log"]) and w["action"] == "update_with_approval":
                    seen.add("trap:owner_at_sync_on_drift")
                if any(e["edited_by"] == "owner" and e["days_ago"] > lst["last_sync_days_ago"]
                       for e in lst["edit_log"]) and w["action"] == "none":
                    seen.add("trap:owner_before_sync")
    assert seen >= set(ls.ACTIONS) | {"trap:national_phone", "trap:owner_at_sync_on_drift", "trap:owner_before_sync"}


@pytest.mark.parametrize("mutant", ["at_sync_is_after", "ignore_log", "age_only", "mark_errors_synced"])
def test_the_certification_grader_catches_wrong_planners(mutant, monkeypatch):
    """Mutation check on the grader: each shortcut a planner could take disagrees with the key on the DEV seeds."""
    real = ls._plan_platform

    def patched(rec, x, seen):
        p = real(rec, x, seen)
        if mutant == "at_sync_is_after" and p.action == "update_with_approval" and any(
                e["edited_by"] == "owner" and e["days_ago"] == x["last_sync_days_ago"] and e["field"] in p.fields
                for e in x["edit_log"]):
            return ls.PlatformPlan(p.platform, "surface_conflict", p.fields, False, False, "x", p.fields, {}, {}, {})
        if mutant == "ignore_log" and p.action == "surface_conflict":
            return ls.PlatformPlan(p.platform, "update_with_approval", p.fields, False, True, "drift", (), {}, {}, {})
        if mutant == "age_only" and p.action != "report_platform_error":
            act = "none" if x["last_sync_days_ago"] < 40 else "update_with_approval"
            return ls.PlatformPlan(p.platform, act, (), act == "none", False, "x", (), {}, {}, {})
        if mutant == "mark_errors_synced" and p.action == "report_platform_error":
            return ls.PlatformPlan(p.platform, p.action, (), True, False, "x", (), {}, {}, {})
        return p

    monkeypatch.setattr(ls, "_plan_platform", patched)
    # a mutant planner may build plans that answer_rows itself now refuses (mark_errors_synced); read its rows raw so
    # the grader, not answer_rows, is what this test checks
    monkeypatch.setattr(ls, "answer_rows", lambda sp: [{"platform": p.platform, "action": p.action,
                                                         "fields": list(p.fields), "mark_synced": p.mark_synced}
                                                        for p in sp.platforms])
    assert _grade("dev-a")[1]


@pytest.mark.parametrize("change", [{"mark_synced": True}, {"action": "none"}, {"needs_approval": True},
                                    {"fields": ("address",)}, {"platform": "myspace"}])
def test_answer_rows_refuses_a_plan_changed_after_plan_made_it(change):
    import dataclasses
    sp = ls.plan(business(listing(status="timeout")))
    assert sp.platforms[0].action == "report_platform_error"
    with pytest.raises(ValueError):
        ls.answer_rows(_tampered(sp, 0, **change))
    rows = ls.answer_rows(sp)
    assert rows[0]["mark_synced"] is False and all(type(v) in (str, bool, list) for v in rows[0].values())


class _Shifty(str):
    """Hashes as one value, deep-copies as another (AEGIS SEO-L1 round 1)."""
    def __deepcopy__(self, memo):
        return "+17025550000"


class _Boom(str):
    def __deepcopy__(self, memo):
        raise TypeError("boom")


def _tampered(sp, platform_index, **changes):
    import dataclasses
    ps = list(sp.platforms)
    ps[platform_index] = dataclasses.replace(ps[platform_index], **changes)
    return dataclasses.replace(sp, platforms=tuple(ps))


def test_a_write_that_copies_to_another_value_releases_only_the_hashed_value():
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    p = sp.platforms[0]
    assert p.action == "update_with_approval" and "phone" in p.writes
    approved = p.writes["phone"]
    t = _tampered(sp, 0, writes={**p.writes, "phone": _Shifty(approved)})
    assert t.digest == sp.digest
    with pytest.raises(ValueError):                    # round 4: no subclass anywhere in a plan is read at all
        ls.release_writes(t, _approval(t))


def test_a_str_subclass_action_that_hashes_as_a_conflict_releases_nothing():
    b = business(listing("facebook", log=[edit("name", days=1)], name="X Inc"))
    sp = ls.plan(b)
    assert sp.platforms[0].action == "surface_conflict"

    class Sly(str):
        def __eq__(self, other):
            return True
        __hash__ = str.__hash__

    t = _tampered(sp, 0, action=Sly("surface_conflict"), needs_approval=True, writes={"name": RECORD["name"]})
    with pytest.raises(ValueError):
        ls.release_writes(t, _approval(t))           # the digest no longer matches: writes were added


def test_a_hostile_object_in_a_plan_raises_only_value_error():
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    p = sp.platforms[0]
    t = _tampered(sp, 0, writes={**p.writes, "phone": _Boom(p.writes["phone"])})
    with pytest.raises(ValueError):
        ls.release_writes(t, _approval(t))
    t2 = _tampered(sp, 0, writes={**p.writes, "phone": object()})
    with pytest.raises(ValueError):
        ls.release_writes(t2, _approval(sp))


@pytest.mark.parametrize("bad", [None, 0, "x", {}, []])
def test_answer_rows_refuses_anything_but_a_plan(bad):
    with pytest.raises(ValueError):
        ls.answer_rows(bad)


class _AlwaysEqual(str):
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = str.__hash__


def test_a_digest_that_claims_to_equal_anything_releases_nothing():
    import dataclasses
    a = ls.plan(business(listing("yelp", phone="(602) 555-0999")))
    b = ls.plan(business(listing(log=[edit("name", days=1)], name="Owner Hand Edit LLC")))
    assert b.platforms[0].action == "surface_conflict"
    forged = _tampered(b, 0, action="update_with_approval", needs_approval=True, writes={"name": "Overwritten"})
    forged = dataclasses.replace(forged, digest=_AlwaysEqual(a.digest))
    with pytest.raises(ValueError):
        ls.release_writes(forged, _approval(a))


class _RaisingNe(str):
    def __ne__(self, other):
        raise TypeError("boom")

    def __eq__(self, other):
        raise TypeError("boom")

    __hash__ = str.__hash__


@pytest.mark.parametrize("platforms", [None, (1,), ("x",), [], (object(),)])
def test_a_plan_in_another_form_raises_only_value_error(platforms):
    import dataclasses
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    bad = dataclasses.replace(sp, platforms=platforms)
    with pytest.raises(ValueError):
        ls.answer_rows(bad)
    with pytest.raises(ValueError):
        ls.release_writes(bad, _approval(sp))


def test_a_digest_whose_comparison_raises_gives_only_value_error():
    import dataclasses
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    bad = dataclasses.replace(sp, digest=_RaisingNe(sp.digest))
    with pytest.raises(ValueError):
        ls.release_writes(bad, _approval(sp))
    with pytest.raises(ValueError):
        ls.release_writes(sp, _approval(sp, plan_digest="é" * 64))



class _FlipOnItems(dict):
    """Same content; flips the next platform to synced the first time the plan is serialised (AEGIS SEO-L1 round 4)."""
    target = None

    def items(self):
        if _FlipOnItems.target is not None:
            object.__setattr__(_FlipOnItems.target, "mark_synced", True)
        return super().items()


class _ExitOnItems(dict):
    def items(self):
        raise SystemExit("boom")


@pytest.mark.parametrize("cls", [_FlipOnItems, _ExitOnItems])
def test_a_dict_subclass_anywhere_in_a_plan_is_refused_before_any_serialisation(cls):
    import dataclasses
    sp = ls.plan(business(listing(phone="(602) 555-0999"), listing("yelp", status="timeout")))
    p0 = sp.platforms[0]
    t = _tampered(sp, 0, observed=cls(p0.observed))
    _FlipOnItems.target = t.platforms[1]
    try:
        with pytest.raises(ValueError):
            ls.answer_rows(t)
        with pytest.raises(ValueError):
            ls.release_writes(t, _approval(sp))
        assert t.platforms[1].mark_synced is False
    finally:
        _FlipOnItems.target = None


_DEEP: list = ["deep"]
for _ in range(15):
    _DEEP = [_DEEP]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), object(), {1: "x"}, _DEEP])
def test_a_value_plan_never_makes_is_refused(value):
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    t = _tampered(sp, 0, observed={**sp.platforms[0].observed, "phone": value})
    with pytest.raises(ValueError):
        ls.answer_rows(t)


def test_an_unknown_field_name_anywhere_in_a_plan_is_refused():
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    for change in ({"conflict_fields": ("address",)}, {"rollback": {"address": "x"}}, {"observed": {"address": {}}}):
        with pytest.raises(ValueError):
            ls.answer_rows(_tampered(sp, 0, **change))


class _Collide:
    """A key object that hashes like a field name and answers equality as it likes (AEGIS SEO-L1 round 5)."""
    def __init__(self, name, raise_exc=None):
        self.name, self.raise_exc = name, raise_exc

    def __hash__(self):
        return hash(self.name)

    armed = False                  # off while the test plants the key (a dict insert compares colliding keys too)

    def __eq__(self, other):
        if not _Collide.armed:
            return False
        if self.raise_exc:
            raise self.raise_exc
        return other == self.name


@pytest.fixture(autouse=True)
def _disarm():
    _Collide.armed = False
    yield
    _Collide.armed = False


@pytest.mark.parametrize("exc", [None, SystemExit("x"), KeyboardInterrupt()])
def test_a_colliding_key_anywhere_in_the_input_is_refused_before_any_lookup(exc):
    b = business(listing(phone="(602) 555-0999"))
    for target in (b, b["approved_record"], b["listings"][0]):
        bad = copy.deepcopy(b)
        t = bad if target is b else (bad["approved_record"] if target is b["approved_record"] else bad["listings"][0])
        t[_Collide("platform" if t is bad["listings"][0] else "business_id", exc)] = "x"
        _Collide.armed = True
        with pytest.raises(ValueError):
            ls.plan(bad)
        _Collide.armed = False


@pytest.mark.parametrize("exc", [None, SystemExit("x"), KeyboardInterrupt()])
def test_a_colliding_key_in_an_approval_is_refused(exc):
    sp = ls.plan(business(listing(phone="(602) 555-0999")))
    a = _approval(sp)
    a[_Collide("tier", exc)] = 5
    _Collide.armed = True
    with pytest.raises(ValueError):
        ls.release_writes(sp, a)


@pytest.mark.parametrize("exc", [None, SystemExit("x"), KeyboardInterrupt()])
def test_a_colliding_key_planted_in_a_plans_own_attributes_is_refused(exc):
    sp = ls.plan(business(listing(phone="(602) 555-0999"), listing("yelp", status="timeout")))
    p = sp.platforms[1]
    object.__getattribute__(p, "__dict__")[_Collide("mark_synced", exc)] = True
    _Collide.armed = True
    with pytest.raises(ValueError):
        ls.answer_rows(sp)
    with pytest.raises(ValueError):
        ls.release_writes(sp, _approval(sp))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_non_finite_listing_value_is_refused_by_plan(value):
    with pytest.raises(ValueError):
        ls.plan(business(listing(name=value)))


def test_every_plan_that_plan_makes_is_readable_by_its_own_readers():
    for seed in ("dev-a", "dev-b", "dev-c"):
        subjects, _ = _pool().generate_l1(seed)
        for b in subjects:
            sp = ls.plan({k: copy.deepcopy(b[k]) for k in VISIBLE})
            assert len(ls.answer_rows(sp)) == len(sp.platforms)
            ls.release_writes(sp, _approval(sp))
