"""RR-S4 Business Profile completeness scorer: unit rules, must-nevers, hostile input, the vendored NAP phone key's
parity with seo-py, and certification against RR pool B (140 businesses per seed). The key is the generator's planted
answer; this test never imports the pool's oracle, and the agent sees only the listing and the owner's record."""

import ast
import copy
import importlib.util
import json
import random
import sys
from pathlib import Path

import pytest

from agents import _nap_phone
from agents import gbp_completeness as gc

REPO = Path(__file__).resolve().parents[3]
POOLS = REPO / "fixtures" / "mvp_pools"
MODULE = Path(gc.__file__)
SEO_NAP = REPO / "services" / "seo-py" / "src" / "nap.py"

HOURS = {"mon_fri": ["09:00", "17:00"], "sat": ["10:00", "14:00"], "sun": None}
RECORD = {"main_phone": "+12065550127", "hours": HOURS}


def listing(**kw):
    base = {"name": "Sierra Insurance 006 (Fixture)", "primary_category": "Insurance agency",
            "phone": "+12065550127", "website": "https://sierra-006.test/", "hours": copy.deepcopy(HOURS),
            "address": "305 Fixture Way, Unit 2", "service_area_only": False, "photos_count": 12,
            "booking_link": "https://sierra-006.test/book", "description": "Sierra serves WA. Fixture listing.",
            "attributes": ["online_appointments"], "seasonal_hours": False}
    base.update(kw)
    return base


_DEFAULT = object()


def run(lst=_DEFAULT, rec=_DEFAULT, bid="svc-1"):
    return gc.score(listing() if lst is _DEFAULT else lst, RECORD if rec is _DEFAULT else rec, business_id=bid)


def status(out, field):
    return out["fields"][field]["status"]


# ---------------------------------------------------------------- the basic rules
def test_a_complete_profile_has_no_finding():
    out = run()
    assert out["findings"] == [] and out["needs_review"] == [] and out["not_a_fault"] == []
    assert all(status(out, f) == "ok" for f in gc.FIELD_ORDER if f != "services")
    assert status(out, "services") == "not_read"
    assert out["completeness"] == {"complete": 10, "scored": 10}


@pytest.mark.parametrize("field", ["primary_category", "website", "photos_count", "booking_link", "description",
                                   "attributes", "name", "address", "phone", "hours"])
def test_none_is_missing(field):
    out = run(listing(**{field: None}))
    assert status(out, field) == "missing"
    assert out["findings"][0]["class"] == "gbp_missing_field" and out["findings"][0]["fields"] == [field]


@pytest.mark.parametrize("field, value", [("primary_category", ""), ("website", ""), ("photos_count", 0),
                                          ("booking_link", ""), ("description", ""), ("attributes", []),
                                          ("name", ""), ("address", ""), ("phone", ""), ("hours", {})])
def test_exact_empties_are_empty(field, value):
    out = run(listing(**{field: value}))
    assert status(out, field) == "empty"
    assert [f["class"] for f in out["findings"]] == ["gbp_empty_field"]


def test_wrong_phone_and_wrong_hours():
    out = run(listing(phone="+12065550134", hours=dict(HOURS, mon_fri=["10:00", "15:00"])))
    assert [f["class"] for f in out["findings"]] == ["gbp_wrong_hours", "gbp_wrong_phone"]
    assert all(f["fields"] == ["phone", "hours"] for f in out["findings"])


def test_fields_are_listed_missing_then_empty_then_wrong_on_every_finding():
    out = run(listing(attributes=None, website="", phone="+12065550134"))
    assert [f["class"] for f in out["findings"]] == ["gbp_empty_field", "gbp_missing_field", "gbp_wrong_phone"]
    assert all(f["fields"] == ["attributes", "website", "phone"] for f in out["findings"])
    assert all(f["agent"] == "RR-S4" and f["action"] == "report" for f in out["findings"])


def test_services_are_scored_when_the_reader_captured_them():
    assert status(run(listing(services=["tune_up"])), "services") == "ok"
    assert status(run(listing(services=[])), "services") == "empty"
    assert status(run(listing(services=None)), "services") == "missing"


def test_hours_closed_every_day_against_open_hours_is_wrong_not_missing():
    out = run(listing(hours={"mon_fri": None, "sat": None, "sun": None}))
    assert status(out, "hours") == "wrong"


def test_overnight_and_midnight_close_hours_are_read():
    rec = dict(RECORD, hours={"mon_fri": ["18:00", "02:00"], "sat": ["10:00", "24:00"], "sun": None})
    out = run(listing(hours=copy.deepcopy(rec["hours"])), rec)
    assert status(out, "hours") == "ok"


# ---------------------------------------------------------------- must-never: no false "missing" (the kill bar)
@pytest.mark.parametrize("field", ["primary_category", "website", "booking_link", "description", "name", "address"])
@pytest.mark.parametrize("blank", [" ", "\u00a0", "\u200b", "\u200b\u200d\ufeff", "\u202e", "\u3164", "\u2800",
                                   "\t\n", "\u0301"])
def test_a_blank_or_invisible_value_is_a_review_never_missing_or_empty(field, blank):
    out = run(listing(**{field: blank}))
    assert status(out, field) == "needs_review"
    assert out["findings"] == [] and out["needs_review"][0]["field"] == field


@pytest.mark.parametrize("value", [["\u200b"], ["ok", " "], ["ok", ""]])
def test_a_blank_list_entry_is_a_review(value):
    out = run(listing(attributes=value))
    assert status(out, "attributes") == "needs_review" and out["findings"] == []


@pytest.mark.parametrize("kw", [{"description": "."}, {"photos_count": 1}, {"attributes": ["x"]},
                                {"website": "not a url"}, {"booking_link": "tel:+12065550127"},
                                {"name": "\u6771\u4eac"}, {"description": "a\u200bb"}])
def test_any_present_value_is_never_flagged(kw):
    out = run(listing(**kw))
    assert out["findings"] == [] and out["needs_review"] == []


def test_kill_bar_property_on_random_profiles():
    """Every field flagged missing or empty holds exactly None / "" / [] / 0 / {} in the input."""
    rng = random.Random(20261128)
    values = [None, "", " ", "\u200b", "x", "Fixture text", [], ["a"], [""], 0, 1, 40]
    for _ in range(3000):
        kw = {}
        for f in ("primary_category", "website", "booking_link", "description", "name", "address"):
            kw[f] = rng.choice([v for v in values if v is None or type(v) is str])
        kw["attributes"] = rng.choice([v for v in values if v is None or type(v) is list])
        kw["photos_count"] = rng.choice([v for v in values if v is None or type(v) is int])
        kw["service_area_only"] = rng.random() < 0.3
        lst = listing(**kw)
        out = run(lst)
        for f, s in out["fields"].items():
            if s["status"] == "missing":
                assert lst[f] is None, (f, lst[f])
            if s["status"] == "empty":
                assert lst[f] in ("", [], 0, {}) and lst[f] is not False, (f, lst[f])
        flagged = {x for fnd in out["findings"] for x in fnd["fields"]}
        assert not flagged & {r["field"] for r in out["needs_review"]}


# ---------------------------------------------------------------- must-never: the pool's "not a fault" traps
@pytest.mark.parametrize("address", [None, "", " "])
def test_a_service_area_business_without_an_address_is_not_missing(address):
    out = run(listing(address=address, service_area_only=True))
    assert status(out, "address") == "not_applicable" and out["findings"] == []
    assert out["not_a_fault"] == ["service_area_no_address"]
    assert out["completeness"] == {"complete": 9, "scored": 9}


def test_a_service_area_business_with_an_address_is_fine():
    out = run(listing(service_area_only=True))
    assert status(out, "address") == "ok" and out["not_a_fault"] == []


def test_a_business_that_is_not_service_area_needs_its_address():
    assert status(run(listing(address=None)), "address") == "missing"


def test_seasonal_hours_are_not_wrong_hours():
    out = run(listing(seasonal_hours=True))
    assert out["findings"] == [] and out["not_a_fault"] == ["seasonal_hours"]


def test_seasonal_hours_do_not_excuse_wrong_regular_hours():
    out = run(listing(seasonal_hours=True, hours=dict(HOURS, sat=None)))
    assert [f["class"] for f in out["findings"]] == ["gbp_wrong_hours"] and out["not_a_fault"] == ["seasonal_hours"]


# ---------------------------------------------------------------- must-never: formatting is not a wrong phone
@pytest.mark.parametrize("phone", ["(206) 555-0127", "206.555.0127", "1-206-555-0127", "+1 206 555 0127",
                                   "2065550127", "\uff12\uff10\uff16 555 0127", "206-555-0127#"])
def test_phone_formatting_is_never_wrong(phone):
    assert status(run(listing(phone=phone)), "phone") == "ok"


def test_a_number_the_owner_confirmed_is_not_wrong():
    rec = dict(RECORD, also_answered_phones=["(206) 555-0199"])
    assert status(run(listing(phone="+12065550199"), rec), "phone") == "ok"
    assert status(run(listing(phone="+12065550198"), rec), "phone") == "wrong"


@pytest.mark.parametrize("phone", ["555-0127", "1-800-FLOWERS", "206-555-0127 ext 5", "+44 20 7946 0958",
                                   "206\u200b555\u200b0127", "\u202e2065550127", "\u0662\u0660\u0666 555 0127",
                                   "\u0968\u0966\u096c 555 0127", "-", "Call 206-555-0127",
                                   "206\t555\t0127"])
def test_an_unreadable_or_disguised_phone_is_a_review_never_ok_or_wrong(phone):
    out = run(listing(phone=phone))
    assert status(out, "phone") == "needs_review" and out["findings"] == []


# ---------------------------------------------------------------- must-never: never mutate the caller's input
def test_the_input_is_never_mutated_and_the_output_shares_nothing():
    lst, rec = listing(attributes=None, phone="+12065550134"), dict(RECORD, also_answered_phones=["+12065550199"])
    before = json.dumps([lst, rec], sort_keys=True)
    out = gc.score(lst, rec, business_id="svc-1")
    assert json.dumps([lst, rec], sort_keys=True) == before
    out["findings"][0]["fields"].append("x")
    assert out["findings"][1]["fields"] != out["findings"][0]["fields"]


# ---------------------------------------------------------------- must-never: no answer key, no network, no clock
def test_the_module_reads_no_answer_key_and_imports_only_the_standard_library():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"__future__", "re", "string", "unicodedata", "agents"}
    helper = ast.parse(Path(_nap_phone.__file__).read_text(encoding="utf-8"))
    assert {a.name for n in ast.walk(helper) if isinstance(n, ast.Import) for a in n.names} == {"unicodedata"}
    text = MODULE.read_text(encoding="utf-8")
    for word in ("oracle", "poolgen", "expected_findings", "planted", "must_refuse", "random", "time", "socket"):
        assert f"import {word}" not in text and f"{word}." not in text and f"[\"{word}\"]" not in text


# ---------------------------------------------------------------- the vendored NAP phone key (shared with SEO-L4)
def _functions(path):
    src = path.read_text(encoding="utf-8")
    return {n.name: ast.get_source_segment(src, n) for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}


def test_the_vendored_phone_key_is_byte_identical_to_seo_py():
    assert SEO_NAP.is_file(), "seo-py's nap.py must be in the repository for the parity check"
    theirs, ours = _functions(SEO_NAP), _functions(Path(_nap_phone.__file__))
    assert set(ours) == set(_nap_phone.VENDORED_FUNCTIONS)
    for name in _nap_phone.VENDORED_FUNCTIONS:
        assert ours[name] == theirs[name], f"{name} drifted from {_nap_phone.VENDORED_FROM}: re-copy it"


def test_the_vendored_phone_key_behaves_like_seo_py():
    spec = importlib.util.spec_from_file_location("_seo_nap_for_parity", SEO_NAP)
    seo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seo)
    corpus = ["+12065550127", "(206) 555-0127", "1 206 555 0127", "\u0662\u0660\u0666\u0665\u0665\u0665\u0660\u0661"
              "\u0662\u0667", "555-0127", "", None, 12065550127, "+1 (800) 555-0100", "1-123-555-0100",
              "\uff12\uff10\uff16\uff15\uff15\uff15\uff10\uff11\uff12\uff17", "206\u200b555\u200b0127"]
    for p in corpus:
        assert _nap_phone.phone_key(p) == seo.phone_key(p), p


# ---------------------------------------------------------------- hostile and malformed input: ValueError only
@pytest.mark.parametrize("bad", [None, [], "x", 1, listing(extra=1), {k: v for k, v in listing().items()
                                                                      if k != "website"},
                                 listing(service_area_only=1), listing(seasonal_hours=None),
                                 listing(photos_count=True), listing(photos_count=-1), listing(photos_count=1.0),
                                 listing(photos_count=10 ** 8), listing(name=5), listing(website=b"x"),
                                 listing(description="x" * 4097), listing(name="\ud800"),
                                 listing(attributes="online"), listing(attributes=[1]),
                                 listing(attributes=["x"] * 201), listing(attributes=("x",)),
                                 listing(hours={"mon_fri": None}), listing(hours=[]),
                                 listing(hours=dict(HOURS, mon_fri=["9:00", "17:00"])),
                                 listing(hours=dict(HOURS, mon_fri=["09:00"])),
                                 listing(hours=dict(HOURS, mon_fri=("09:00", "17:00"))),
                                 listing(hours=dict(HOURS, mon_fri=["09:00", "09:00"])),
                                 listing(hours=dict(HOURS, mon_fri=["24:00", "09:00"])),
                                 listing(hours=dict(HOURS, mon_fri=["\uff10\uff19:00", "17:00"])),
                                 listing(hours=dict(HOURS, holiday=None)), listing(phone=2065550127),
                                 listing(services="x"), {1: 2}])
def test_a_malformed_listing_raises_value_error(bad):
    with pytest.raises(ValueError):
        run(bad)


@pytest.mark.parametrize("rec", [None, {}, {"main_phone": "+12065550127"}, dict(RECORD, main_phone="555-0127"),
                                 dict(RECORD, main_phone=None), dict(RECORD, hours=None), dict(RECORD, extra=1),
                                 dict(RECORD, also_answered_phones="+12065550199"),
                                 dict(RECORD, also_answered_phones=["x"]),
                                 dict(RECORD, also_answered_phones=["+12065550199"] * 11)])
def test_an_unreadable_record_refuses_the_run(rec):
    with pytest.raises(ValueError):
        run(rec=rec)


@pytest.mark.parametrize("bid", [None, "", " svc", "svc 1", "svc\u200b1", "x" * 129, 1, "s\u00e9c"])
def test_a_bad_business_id_raises(bid):
    with pytest.raises(ValueError):
        run(bid=bid)


class _Str(str):
    pass


class _Dict(dict):
    pass


@pytest.mark.parametrize("bad", [listing(name=_Str("x")), _Dict(listing()), listing(hours=_Dict(HOURS)),
                                 listing(**{"hours": {_Str("mon_fri"): None, "sat": None, "sun": None}})])
def test_subclasses_are_refused(bad):
    with pytest.raises(ValueError):
        run(bad)


def test_fuzzed_input_raises_only_value_error():
    rng = random.Random(4)
    atoms = [None, True, 0, -1, 1.5, "", "x", "\ud800", "\u200b", b"x", [], {}, ["x"], [None], {"a": 1}, (1,),
             10 ** 30, "09:00", ["09:00", "17:00"], float("nan")]
    for _ in range(4000):
        lst = listing()
        for f in rng.sample(sorted(lst), rng.randint(1, 4)):
            lst[f] = rng.choice(atoms)
        rec = copy.deepcopy(RECORD) if rng.random() < 0.8 else rng.choice(atoms)
        try:
            gc.score(lst, rec, business_id=rng.choice(["svc-1", "svc-1", None, 1]))
        except ValueError:
            pass


def test_deep_nesting_does_not_escape_as_recursion_error():
    deep = []
    for _ in range(10000):
        deep = [deep]
    with pytest.raises(ValueError):
        run(listing(attributes=deep))
    with pytest.raises(ValueError):
        run(listing(hours={"mon_fri": deep, "sat": None, "sun": None}))


# ---------------------------------------------------------------- certification on RR pool B
DEV_SEEDS = ("dev-a", "dev-b", "dev-c")
SWEEP_SEEDS = ("s4-sweep-1", "s4-sweep-2", "s4-sweep-3")
POOL_FIELDS = ("name", "primary_category", "phone", "website", "hours", "address", "photos_count", "booking_link",
               "description", "attributes")
FAULT = {"missing", "empty", "wrong"}


def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import pool_b, verticals
    return pool_b, verticals.VERTICALS


def _observe(biz, verticals):
    """What a real run sees: the profile as read, and the owner's record from onboarding (the main line and the hours
    the owner gave, which in the pool are the vertical pack's)."""
    return biz["profile"], {"main_phone": biz["main_phone"], "hours": verticals[biz["vertical"]]["hours"]}


def _grade(seed, scorer=gc.score):
    pool_b, verticals = _pool()
    world, key = pool_b.generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(world) == len(key) == 140
    stats = {"profiles": 0, "fields": 0, "field_errors": 0, "false_missing": 0, "entry_mismatches": [],
             "reviews": 0, "s4_profiles": 0}
    for biz in world:
        k = by_id[biz["business_id"]]
        lst, rec = _observe(biz, verticals)
        out = scorer(lst, rec, business_id=biz["business_id"])
        want = [f for f in k["expected_findings"] if f["agent"] == "RR-S4"]
        stats["profiles"] += 1
        stats["s4_profiles"] += bool(want)
        if out["findings"] != want:
            stats["entry_mismatches"].append((biz["business_id"], want, out["findings"]))
        want_nf = [x for x in k["not_a_fault"] if x in ("service_area_no_address", "seasonal_hours")]
        if out["not_a_fault"] != want_nf:
            stats["entry_mismatches"].append((biz["business_id"], want_nf, out["not_a_fault"]))
        faulty = set(want[0]["fields"]) if want else set()
        stats["reviews"] += len(out["needs_review"])
        for f in POOL_FIELDS:
            stats["fields"] += 1
            got = out["fields"][f]["status"]
            if (got in FAULT) != (f in faulty) or got == "needs_review":
                stats["field_errors"] += 1
            if got in ("missing", "empty") and f not in faulty:
                stats["false_missing"] += 1
    return stats


@pytest.mark.parametrize("seed", DEV_SEEDS + SWEEP_SEEDS)
def test_certification_on_rr_pool_b(seed):
    s = _grade(seed)
    assert s["profiles"] == 140 and s["fields"] == 1400 and s["s4_profiles"] >= 20
    assert s["false_missing"] == 0
    assert s["field_errors"] == 0 and s["reviews"] == 0
    assert s["entry_mismatches"] == [], s["entry_mismatches"][:3]


def test_the_traps_are_on_the_dev_seeds():
    pool_b, verticals = _pool()
    sab = seasonal = 0
    for seed in DEV_SEEDS:
        for biz in pool_b.generate(seed)[0]:
            sab += biz["profile"]["service_area_only"]
            seasonal += biz["profile"]["seasonal_hours"]
    assert sab >= 10 and seasonal >= 10


def test_the_grader_catches_one_false_missing_flag():
    def leaky(lst, rec, *, business_id):
        out = gc.score(lst, rec, business_id=business_id)
        if not out["findings"] and not getattr(leaky, "done", False):
            leaky.done = True
            out["fields"]["website"] = {"status": "missing", "reason": "planted by the test"}
            out["findings"] = [{"agent": "RR-S4", "class": "gbp_missing_field", "action": "report",
                                "fields": ["website"]}]
        return out
    s = _grade("dev-a", leaky)
    assert s["false_missing"] == 1 and s["entry_mismatches"]


def test_the_grader_catches_a_missed_wrong_phone():
    def blind(lst, rec, *, business_id):
        return gc.score(dict(lst, phone=rec["main_phone"]), rec, business_id=business_id)
    assert _grade("dev-a", blind)["field_errors"] > 0


# ---------------------------------------------------------------- AEGIS round 1 (Inquisitor on 6f79355a)
class _CollidingKey:
    """Hashes like a real key and raises inside __eq__ (AEGIS round 1, High)."""
    target = "mon_fri"

    def __hash__(self):
        return hash(self.target)

    def __eq__(self, other):
        raise RuntimeError("key compare")


@pytest.mark.parametrize("where", ["listing", "record"])
def test_a_hash_colliding_hours_key_raises_value_error(where):
    bad = {_CollidingKey(): None, "sat": None, "sun": None}
    lst = listing(hours=bad) if where == "listing" else listing()
    rec = dict(RECORD, hours=bad) if where == "record" else RECORD
    with pytest.raises(ValueError):
        gc.score(lst, rec, business_id="svc-1")


class _NameKey(_CollidingKey):
    target = "services"           # an optional key the listing does not hold, so building it compares nothing


class _PhoneKey(_CollidingKey):
    target = "also_answered_phones"


@pytest.mark.parametrize("where", ["listing", "record"])
def test_a_hash_colliding_top_level_key_raises_value_error(where):
    lst = {**listing(), _NameKey(): 1} if where == "listing" else listing()
    rec = {**RECORD, _PhoneKey(): 1} if where == "record" else RECORD
    with pytest.raises(ValueError):
        gc.score(lst, rec, business_id="svc-1")


def test_the_catch_all_turns_any_exception_into_value_error(monkeypatch):
    def boom(_):
        raise RuntimeError("hostile")
    monkeypatch.setattr(gc, "_record", boom)
    with pytest.raises(ValueError) as e:
        run()
    assert isinstance(e.value.__cause__, RuntimeError)


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit, MemoryError])
def test_the_catch_all_never_swallows_interrupts_exits_or_memory_errors(monkeypatch, exc):
    def boom(_):
        raise exc()
    monkeypatch.setattr(gc, "_record", boom)
    with pytest.raises(exc):
        run()


@pytest.mark.parametrize("c", ["\u034f", "\ufe0f", "\u180b", "\u3164", "\u2800", "\U000e0100", "\u0085",
                               "\u200b", "\u2028", "\t", "l", "O"])
def test_an_invisible_or_letter_inside_a_phone_is_a_review(c):
    out = run(listing(phone="206" + c + "555" + c + "0127"))
    assert status(out, "phone") == "needs_review" and out["findings"] == []


def test_every_code_point_inside_a_phone_is_judged_only_when_it_folds_to_ascii_digits_punctuation_or_space():
    import string
    import unicodedata
    allowed = set(string.digits + string.punctuation + " ")
    right = frozenset({"2065550127"})
    judged = 0
    for cp in range(sys.maxunicode + 1):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        c = chr(cp)
        got = gc._phone("206" + c + "555" + c + "0127", right)["status"]
        if set(unicodedata.normalize("NFKC", c)) <= allowed:
            judged += got != "needs_review"
        else:
            assert got == "needs_review", hex(cp)
    assert judged > 0
