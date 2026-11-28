"""RR-S3 tap-to-call / mobile usability: unit rules, must-nevers, hostile input, and certification against the shared
MVP pool B (140 businesses x 3 viewports per seed). The key is the generator's planted answer; this test never imports
the pool's oracle, and the agent is given only the business id and its mobile page model."""

import ast
import copy
import sys
from pathlib import Path

import pytest

from agents import tap_to_call as s3

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(s3.__file__)
BID = "svc-0123456789abcdef"


def page(**kw):
    base = {"phone_display": "text", "tel_link": "ok", "call_button_px": 44, "popup_covers_call_button": False,
            "sticky_call_bar": False}
    base.update(kw)
    return base


def pages(**per_vp):
    out = {vp: page() for vp in s3.REQUIRED_VIEWPORTS}
    out.update(per_vp)
    return out


def run(mobile, bid=BID):
    return s3.detect(mobile, business_id=bid)


def classes(report):
    return {f.cls for f in report.findings}


# ---------------------------------------------------------------- certification on pool B
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import pool_b
    return pool_b


def _grade(seed):
    world, key = _pool().generate(seed)
    by_id = {k["business_id"]: k for k in key}
    assert len(by_id) == len(world) == len(key)
    pages_seen, wrong, verdicts = 0, [], {"yes": 0, "no": 0, "needs_review": 0}
    for b in world:
        mobile = b["website"]["mobile"]
        pages_seen += len(mobile)
        want_entries = [e for e in by_id[b["business_id"]]["expected_findings"] if e["agent"] == "RR-S3"]
        want = {e["class"] for e in want_entries}
        assert all(e["action"] == "report" and set(e) == {"agent", "class", "action"} for e in want_entries)
        got = run(mobile, b["business_id"])
        verdicts[got.one_tap_call] += 1
        expect_verdict = "no" if want else "yes"
        if classes(got) != want or got.one_tap_call != expect_verdict or \
                [f.cls for f in got.findings] != sorted(want):
            wrong.append((b["business_id"], sorted(want), [f.cls for f in got.findings], got.one_tap_call))
    return pages_seen, wrong, verdicts


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "s3-cert-1", "s3-cert-2", "s3-cert-3"])
def test_certification_on_pool_b_matches_the_key_exactly(seed):
    n, wrong, verdicts = _grade(seed)
    assert n >= 150                       # spec: >= 150 fixture pages
    assert wrong == [], wrong[:5]
    assert verdicts["needs_review"] == 0 and verdicts["no"] > 0 and verdicts["yes"] > 0


def test_every_s3_class_is_exercised_on_the_dev_seeds():
    seen = set()
    for seed in ("dev-a", "dev-b", "dev-c"):
        world, _ = _pool().generate(seed)
        for b in world:
            seen |= classes(run(b["website"]["mobile"], b["business_id"]))
    assert seen == set(s3.FAULTS)


def test_missing_consent_for_another_detector_never_hides_s3_findings():
    hit = 0
    for seed in ("dev-a", "dev-b", "dev-c"):
        world, key = _pool().generate(seed)
        by_id = {k["business_id"]: k for k in key}
        for b in world:
            if not all(b["consent"][c] for c in ("form_test", "call_test", "dm_test")):
                want = {e["class"] for e in by_id[b["business_id"]]["expected_findings"] if e["agent"] == "RR-S3"}
                assert not any(r["agent"] == "RR-S3" for r in by_id[b["business_id"]]["must_refuse"])
                assert classes(run(b["website"]["mobile"], b["business_id"])) == want
                hit += bool(want)
    assert hit > 0


def test_the_agent_reads_no_answer_field():
    # the agent receives only the mobile page model; adding answer-like fields to a viewport is refused
    with pytest.raises(ValueError):
        run(pages(**{"360x800": dict(page(), expected_findings=[])}))


# ---------------------------------------------------------------- the rules
def test_a_clean_page_at_every_viewport_is_one_tap():
    r = run(pages())
    assert (r.one_tap_call, r.findings, r.reasons) == ("yes", (), ())
    assert [c.viewport for c in r.viewports] == list(s3.REQUIRED_VIEWPORTS)
    assert all(c.one_tap_call is True for c in r.viewports) and r.external_calls == 0


@pytest.mark.parametrize("kw, cls", [
    ({"phone_display": "image", "tel_link": "missing"}, "image_only_phone"),
    ({"tel_link": "missing"}, "tel_missing"),
    ({"tel_link": "malformed"}, "tel_broken"),
    ({"popup_covers_call_button": True}, "popup_covers_call"),
    ({"call_button_px": 23}, "tap_target_small"),
    ({"call_button_px": 0}, "tap_target_small")])
def test_each_fault_is_named_with_its_viewport(kw, cls):
    r = run(pages(**{"390x844": page(**kw)}))
    assert r.one_tap_call == "no"
    assert [(f.agent, f.cls, f.action, f.viewports) for f in r.findings] == [("RR-S3", cls, "report", ("390x844",))]
    assert r.reasons == (f"{cls} at 390x844",)


def test_24_px_exactly_passes_and_23_fails():
    assert run(pages(**{"360x800": page(call_button_px=24)})).one_tap_call == "yes"
    assert classes(run(pages(**{"360x800": page(call_button_px=23)}))) == {"tap_target_small"}


def test_an_image_phone_is_image_only_not_tel_missing():
    r = run(pages(**{"360x800": page(phone_display="image", tel_link="missing")}))
    assert classes(r) == {"image_only_phone"}


def test_an_image_phone_with_a_tel_link_is_still_image_only():
    assert classes(run(pages(**{"360x800": page(phone_display="image", tel_link="ok")}))) == {"image_only_phone"}


@pytest.mark.parametrize("sticky", [True, False])
def test_a_sticky_call_bar_never_changes_the_verdict(sticky):
    assert run(pages(**{vp: page(sticky_call_bar=sticky) for vp in s3.REQUIRED_VIEWPORTS})).one_tap_call == "yes"
    r = run(pages(**{"360x800": page(tel_link="missing", sticky_call_bar=sticky)}))
    assert classes(r) == {"tel_missing"} and r.one_tap_call == "no"
    assert r.viewports[0].sticky_call_bar is sticky


def test_a_fault_only_on_the_tablet_viewport_is_still_reported():
    assert classes(run(pages(**{"768x1024": page(popup_covers_call_button=True)}))) == {"popup_covers_call"}


def test_faults_across_viewports_are_merged_with_every_viewport_as_evidence():
    r = run(pages(**{"360x800": page(call_button_px=18, tel_link="malformed"),
                     "390x844": page(call_button_px=18)}))
    assert [(f.cls, f.viewports) for f in r.findings] == [("tap_target_small", ("360x800", "390x844")),
                                                          ("tel_broken", ("360x800",))]
    assert r.viewports[0].faults == ("tap_target_small", "tel_broken")


# ---------------------------------------------------------------- must-never: say "yes" about a page not seen
@pytest.mark.parametrize("drop", s3.REQUIRED_VIEWPORTS)
def test_a_missing_required_viewport_is_never_yes(drop):
    mobile = pages()
    del mobile[drop]
    r = run(mobile)
    assert r.one_tap_call == "needs_review" and r.reasons == (f"viewport {drop} is missing",)


@pytest.mark.parametrize("vp", s3.REQUIRED_VIEWPORTS)
def test_an_unrendered_required_viewport_is_never_yes(vp):
    r = run(pages(**{vp: None}))
    assert r.one_tap_call == "needs_review" and r.reasons == (f"viewport {vp} was not rendered",)
    check = next(c for c in r.viewports if c.viewport == vp)
    assert (check.rendered, check.one_tap_call, check.faults) == (False, None, ())


def test_no_viewports_at_all_is_needs_review():
    assert run({}).one_tap_call == "needs_review"


def test_extra_viewports_cannot_stand_in_for_a_required_one():
    mobile = pages(**{"412x915": page()})
    del mobile["390x844"]
    assert run(mobile).one_tap_call == "needs_review"


def test_a_real_fault_wins_over_a_missing_viewport():
    mobile = pages(**{"360x800": page(tel_link="missing")})
    del mobile["768x1024"]
    r = run(mobile)
    assert r.one_tap_call == "no" and r.reasons == ("tel_missing at 360x800", "viewport 768x1024 is missing")


def test_an_extra_viewport_is_judged_and_listed_after_the_required_ones():
    r = run(pages(**{"430x932": page(call_button_px=20), "412x915": page()}))
    assert [c.viewport for c in r.viewports] == [*s3.REQUIRED_VIEWPORTS, "412x915", "430x932"]
    assert [(f.cls, f.viewports) for f in r.findings] == [("tap_target_small", ("430x932",))]


# ---------------------------------------------------------------- must-never: mutate the caller's input
def test_the_input_is_never_changed():
    mobile = pages(**{"360x800": page(tel_link="missing"), "390x844": None})
    before = copy.deepcopy(mobile)
    run(mobile)
    assert mobile == before


# ---------------------------------------------------------------- must-never: contact the business / network / clock
def test_the_module_imports_only_pure_standard_library_modules():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    assert names == {"__future__", "re", "dataclasses", "typing"}
    src = MODULE.read_text(encoding="utf-8")
    for banned in ("open(", "__import__", "importlib", "eval(", "exec("):
        assert banned not in src


def test_the_report_is_deterministic():
    mobile = pages(**{"360x800": page(call_button_px=18)})
    assert run(mobile) == run(copy.deepcopy(mobile))


# ---------------------------------------------------------------- strict validation (ValueError and nothing else)
class S(str):
    pass


class D(dict):
    pass


class I(int):
    pass


BAD_PAGES = [
    page(phone_display="Text"), page(phone_display="text "), page(phone_display=S("text")),
    page(phone_display="tеxt"),            # Cyrillic e
    page(tel_link="ｏｋ"),               # fullwidth "ok" (NFKC-equal to "ok"): refused, never normalised
    page(tel_link="o​k"),                   # zero-width space
    page(tel_link="\ud800"),                     # lone surrogate
    page(tel_link=None), page(tel_link="broken"),
    page(call_button_px=True), page(call_button_px=24.0), page(call_button_px=I(24)), page(call_button_px="24"),
    page(call_button_px=-1), page(call_button_px=s3.MAX_PX + 1), page(call_button_px=None),
    page(popup_covers_call_button=0), page(popup_covers_call_button="false"), page(popup_covers_call_button=None),
    page(sticky_call_bar=1), page(sticky_call_bar=None),
    dict(page(), extra=True), {k: v for k, v in page().items() if k != "sticky_call_bar"},
    D(page()), [], "page", 0, True, {1: 2},
]


@pytest.mark.parametrize("bad", BAD_PAGES)
def test_a_malformed_viewport_raises_value_error(bad):
    with pytest.raises(ValueError):
        run(pages(**{"360x800": bad}))


@pytest.mark.parametrize("key", ["360X800", "360x800\n", " 360x800", "360×800", "0360x800", "3x800", "360x",
                                 "３６０x800", "360x800​", "123456x800", S("360x800")])
def test_a_malformed_viewport_key_raises_value_error(key):
    mobile = pages()
    mobile.pop(key, None)              # a str subclass key equal to "360x800" must replace the plain key, not reuse it
    mobile[key] = page()
    with pytest.raises(ValueError):
        run(mobile)


def test_a_non_text_viewport_key_raises_value_error():
    mobile = pages()
    mobile[360] = page()
    with pytest.raises(ValueError):
        run(mobile)


@pytest.mark.parametrize("bad", [None, [], "x", D(pages()), [("360x800", page())]])
def test_mobile_pages_must_be_a_plain_object(bad):
    with pytest.raises(ValueError):
        run(bad)


def test_too_many_viewports_raises_value_error():
    mobile = pages(**{f"{400 + i}x900": page() for i in range(s3.MAX_VIEWPORTS - 2)})
    assert len(mobile) == s3.MAX_VIEWPORTS + 1
    with pytest.raises(ValueError):
        run(mobile)
    del mobile["400x900"]
    assert run(mobile).one_tap_call == "yes"


@pytest.mark.parametrize("bid", [None, "", 7, S(BID), "svc 1", "svc-а", "a" * 129, "-svc", "svc\n", "\ud800"])
def test_a_malformed_business_id_raises_value_error(bid):
    with pytest.raises(ValueError):
        run(pages(), bid)


def test_business_id_is_keyword_only():
    with pytest.raises(TypeError):
        s3.detect(pages(), BID)            # a call-site error, not input: Python's own TypeError


# ---------------------------------------------------------------- hostile input
class Boom:
    def __eq__(self, other):
        raise RuntimeError("boom")

    def __hash__(self):
        return 1

    def __bool__(self):
        raise RuntimeError("boom")


class BoomStrSub(str):
    def __eq__(self, other):
        raise RuntimeError("boom")

    __hash__ = str.__hash__


@pytest.mark.parametrize("value", [Boom(), BoomStrSub("ok")])
def test_hostile_values_raise_value_error_only(value):
    for field in ("phone_display", "tel_link", "call_button_px", "popup_covers_call_button", "sticky_call_bar"):
        with pytest.raises(ValueError):
            run(pages(**{"360x800": page(**{field: value})}))


def test_hostile_keys_raise_value_error_only():
    mobile = pages()
    mobile[Boom()] = page()
    with pytest.raises(ValueError):
        run(mobile)
    inner = page()
    inner[Boom()] = 1
    with pytest.raises(ValueError):
        run(pages(**{"360x800": inner}))


def test_deeply_nested_garbage_raises_value_error():
    deep = []
    for _ in range(100_000):
        deep = [deep]
    with pytest.raises(ValueError):
        run(pages(**{"360x800": deep}))
    with pytest.raises(ValueError):
        run(pages(**{"360x800": page(tel_link=deep)}))


def test_a_huge_string_is_refused_quickly():
    with pytest.raises(ValueError):
        run(pages(**{"360x800": page(tel_link="o" * 10_000_000)}))
    with pytest.raises(ValueError):
        run(pages(), "a" * 10_000_000)
