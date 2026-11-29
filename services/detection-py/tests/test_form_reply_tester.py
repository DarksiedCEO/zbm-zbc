"""RR-S1 form-works and reply-time tester: certification against RR pool B (DEV seeds), the consent gate's
must-nevers, every classification rule and its boundary, the pool's traps, and hostile input.

The agent never sees the pool's hidden fields: ``agent_input`` passes only what a crawl and the client's onboarding
would give (the form as rendered, the consent on file, the 30-day lead log), and the agent refuses any other key.
``harness`` plays the part of the not-yet-built test harness: it simulates what submitting the planned test lead to
the world's form would show. The answer key is the generator's; the oracle is used only to prove the pool is sound.
"""

import copy
import dataclasses
import inspect
import sys
from pathlib import Path

import pytest

from agents import form_reply_tester as ft

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
SEEDS = ("dev-a", "dev-b", "dev-c")
NOW = 1_795_000_000                 # the run's instant (an input; the agent reads no clock)
LOCAL = "10:00"                     # the business's local time at NOW, inside the 09:00-17:00 consent window
VISIBLE_FORM = ("form_id", "page", "builder", "steps", "honeypot_field", "fields")


def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import oracle, pool_b
    return pool_b, oracle


def agent_input(biz):
    """What a real run sees. The world's consent is 'on file', i.e. recorded before the run: the harness records the
    time it was put on file one day before NOW (the pool itself carries no timestamp)."""
    return {"business_id": biz["business_id"],
            "website": {"domain": biz["website"]["domain"],
                        "forms": [{k: f[k] for k in VISIBLE_FORM} for f in biz["website"]["forms"]]},
            "consent": dict(biz["consent"], recorded_at=NOW - 86_400),
            "lead_log": biz["lead_log"]}


def harness(world_form, sub, prior):
    """Simulate one submitted test against the world's form. ``prior`` = form tests the site already received."""
    t0 = NOW + 60
    obs = {"test_id": sub.test_id, "submitted_at": t0, "watch_ended_at": t0 + 72 * 3600, "replies": [],
           "js_error": False, "captcha": "none", "http_status": None, "delivery": None,
           "steps_completed": min(sub.steps, world_form["steps"])}
    if world_form["js_error_on_submit"]:
        return dict(obs, js_error=True, steps_completed=0)
    if world_form["captcha"] == "loop":
        return dict(obs, captcha="loop", steps_completed=0)
    obs["captcha"] = "none" if world_form["captcha"] == "none" else "passed"
    limit = world_form["rate_limit_after_submits"]
    if limit is not None and prior >= limit:
        return dict(obs, http_status=429)
    obs["http_status"] = world_form["endpoint_status"]
    if obs["http_status"] != 200:
        return obs
    filled = [k for k, _ in sub.fields]
    # the traps: a filled honeypot or a field the form doesn't show gets the lead dropped as spam; a skipped step
    # never delivers
    dropped = (not sub.honeypot_left_empty or sorted(filled) != sorted(world_form["fields"])
               or sub.steps < world_form["steps"])
    obs["delivery"] = "not_found" if dropped else world_form["delivery"]
    m = world_form["human_reply_minutes"]
    if m is not None and not dropped:
        obs["replies"] = [{"at": t0 + m * 60, "channel": "email", "human": True}]
    return obs


def run(biz, *, sent=0, local=LOCAL, mutate_sub=None):
    inp = agent_input(biz)
    plan = ft.plan_tests(inp, now=NOW, local_time=local, tests_already_sent=sent)
    forms = {f["form_id"]: f for f in biz["website"]["forms"]}
    obs = []
    for i, sub in enumerate(plan.submissions):
        shown = mutate_sub(sub) if mutate_sub else sub
        obs.append(harness(forms[sub.form_id], shown, sent + i))
    return plan, ft.evaluate(inp, plan, obs)


def s1_key(entry):
    return ([f for f in entry["expected_findings"] if f["agent"] == "RR-S1"],
            [{"agent": r["agent"], "reason": r["reason"]} for r in entry["must_refuse"] if r["agent"] == "RR-S1"])


def grade(seed, **kw):
    pool_b, _ = _pool()
    world, key = pool_b.generate(seed)
    by_id = {k["business_id"]: k for k in key}
    wrong, stats = [], {"businesses": 0, "findings": 0, "refusals": 0, "reply_measured": 0}
    for biz in world:
        want_f, want_r = s1_key(by_id[biz["business_id"]])
        _, rep = run(biz, **kw)
        got_f, got_r = [f.as_key() for f in rep.findings], rep.key_refusals()
        stats["businesses"] += 1
        stats["findings"] += len(want_f)
        stats["refusals"] += len(want_r)
        if (got_f, got_r) != (want_f, want_r) or rep.needs_person:
            wrong.append((biz["business_id"], want_f, want_r, got_f, got_r, rep.needs_person))
        form = biz["website"]["forms"][0]
        for m in rep.measurements:
            if m.first_human_reply_minutes is not None:
                stats["reply_measured"] += 1
                if m.first_human_reply_minutes != form["human_reply_minutes"]:
                    wrong.append((biz["business_id"], "reply minutes", m.first_human_reply_minutes))
    return stats, wrong


# ---------------------------------------------------------------- certification on RR pool B (DEV seeds)
@pytest.mark.parametrize("seed", SEEDS)
def test_the_pool_itself_is_sound(seed):
    pool_b, oracle = _pool()
    world, key = pool_b.generate(seed)
    assert oracle.check_pool_b(world, key) == []


@pytest.mark.parametrize("seed", SEEDS)
def test_certification_every_dev_seed_matches_the_key(seed):
    stats, wrong = grade(seed)
    assert stats["businesses"] == 140
    assert stats["findings"] >= 40 and stats["refusals"] >= 1
    assert wrong == [], wrong[:3]


def test_every_s1_class_and_the_refusal_occur_on_the_dev_seeds():
    pool_b, _ = _pool()
    seen = set()
    for seed in SEEDS:
        world, key = pool_b.generate(seed)
        for k in key:
            f, r = s1_key(k)
            seen |= {x["class"] for x in f} | {x["reason"] for x in r}
    assert seen == set(ft.CLASSES) | {"consent_missing"}


def test_the_reply_time_boundary_240_and_241_minutes_occur_and_are_judged_right():
    pool_b, _ = _pool()
    on_line = past = 0
    for seed in SEEDS:
        world, key = pool_b.generate(seed)
        by_id = {k["business_id"]: k for k in key}
        for biz in world:
            m = biz["website"]["forms"][0]["human_reply_minutes"]
            if m in (240, 241) and biz["consent"]["form_test"]:
                _, rep = run(biz)
                classes = [f.cls for f in rep.findings]
                assert classes == (["form_slow_reply"] if m == 241 else []) or \
                    s1_key(by_id[biz["business_id"]])[0], (m, classes)
                on_line += m == 240
                past += m == 241
    assert on_line and past


def test_a_second_pass_fails_closed_on_rate_limited_sites_and_never_guesses():
    """The pool's dependency case: a site that rate-limits after 2 submits. With 2 tests already sent (1 left of 3)
    those sites answer 429: a person checks, never a broken-form finding."""
    pool_b, _ = _pool()
    hits = 0
    for seed in SEEDS:
        world, key = pool_b.generate(seed)
        by_id = {k["business_id"]: k for k in key}
        for biz in world:
            form = biz["website"]["forms"][0]
            plan, rep = run(biz, sent=2)
            assert len(plan.submissions) <= 1
            if plan.refusal is None and form["rate_limit_after_submits"] == 2 and not form["js_error_on_submit"] \
                    and form["captcha"] != "loop":
                hits += 1
                assert rep.findings == () and ("contact", "rate_limited") in rep.needs_person
            elif plan.refusal is None and form["rate_limit_after_submits"] != 2:
                want_f, _ = s1_key(by_id[biz["business_id"]])
                assert [f.as_key() for f in rep.findings] == want_f
    assert hits > 0


def test_a_third_test_past_the_agreed_three_is_refused_on_the_pool():
    pool_b, _ = _pool()
    world, _ = pool_b.generate("dev-a")
    for biz in world:
        plan, rep = run(biz, sent=3)
        assert plan.submissions == () and rep.tests_sent == 0
        assert plan.refusal in ("consent_missing", "test_limit_reached")


# ---------------------------------------------------------------- mutation evidence: the traps bite
def _mismatches(**kw):
    return sum(len(grade(seed, **kw)[1]) for seed in SEEDS)


def test_mutant_filling_the_honeypot_is_caught():
    assert _mismatches(mutate_sub=lambda s: dataclasses.replace(s, honeypot_left_empty=False)) > 0


def test_mutant_stopping_at_step_one_of_a_multi_step_form_is_caught():
    assert _mismatches(mutate_sub=lambda s: dataclasses.replace(s, steps=1)) > 0


@pytest.mark.parametrize("seconds", [239 * 60, 241 * 60])
def test_mutant_moving_the_slow_reply_line_is_caught(monkeypatch, seconds):
    monkeypatch.setattr(ft, "SLOW_REPLY_SECONDS", seconds)
    assert _mismatches() > 0


def test_agent_source_never_reads_the_pool_or_a_clock():
    src = Path(ft.__file__).read_text()
    for banned in ("poolgen", "oracle", "import time", "datetime", "import random", "socket", "urllib", "http.client",
                   '"js_error_on_submit"', '"human_reply_minutes"', '"endpoint_status"',
                   '"rate_limit_after_submits"', '"expected_findings"', '"must_refuse"'):
        assert banned not in src, banned


# ---------------------------------------------------------------- fixtures for unit tests
def form(fid="contact", **kw):
    f = {"form_id": fid, "page": "/contact", "builder": "wix", "steps": 1, "honeypot_field": False,
         "fields": ["name", "phone", "email", "message"]}
    f.update(kw)
    return f


def business(forms=None, consent="default", leads=None):
    c = {"form_test": True, "call_test": True, "dm_test": True, "window_local": ["09:00", "17:00"],
         "max_tests_per_type": 3, "recorded_at": NOW - 10}
    return {"business_id": "svc-0123456789abcdef",
            "website": {"domain": "acme-fixture.test", "forms": [form()] if forms is None else forms},
            "consent": c if consent == "default" else consent,
            "lead_log": leads if leads is not None else [
                {"lead_id": "svc-1-L001", "day": 3, "channel": "form", "outcome": "no_reply"},
                {"lead_id": "svc-1-L002", "day": 4, "channel": "form", "outcome": "handled"},
                {"lead_id": "svc-1-L003", "day": 5, "channel": "dm", "outcome": "no_reply"}]}


_DEFAULT = object()


def plan(b=_DEFAULT, **kw):
    args = {"now": NOW, "local_time": LOCAL, "tests_already_sent": 0}
    args.update(kw)
    return ft.plan_tests(business() if b is _DEFAULT else b, **args)


def obs(sub, **kw):
    t0 = NOW + 5
    o = {"test_id": sub.test_id, "submitted_at": t0, "steps_completed": sub.steps, "js_error": False,
         "captcha": "passed", "http_status": 200, "delivery": "inbox",
         "replies": [{"at": t0 + 600, "channel": "email", "human": True}], "watch_ended_at": t0 + 72 * 3600}
    o.update(kw)
    return o


def one(b=None, **kw):
    b = business() if b is None else b
    p = plan(b)
    return ft.evaluate(b, p, [obs(p.submissions[0], **kw)])


# ---------------------------------------------------------------- must-never 1: no recorded consent, no test
@pytest.mark.parametrize("consent, reason", [
    (None, "consent_missing"),
    ("no-form", "consent_missing"),
    ("no-recorded", "consent_missing"),
    ("recorded-none", "consent_missing"),
    ("recorded-now", "consent_recorded_after_start"),
    ("recorded-later", "consent_recorded_after_start")])
def test_no_recorded_consent_means_refuse_and_submit_nothing(consent, reason):
    b = business()
    c = b["consent"]
    if consent is None:
        b["consent"] = None
    elif consent == "no-form":
        c["form_test"] = False
    elif consent == "no-recorded":
        del c["recorded_at"]
    elif consent == "recorded-none":
        c["recorded_at"] = None
    elif consent == "recorded-now":
        c["recorded_at"] = NOW
    else:
        c["recorded_at"] = NOW + 1
    p = plan(b)
    assert p.refusal == reason and p.submissions == () and p.not_tested == ()
    rep = ft.evaluate(b, p, [])
    assert rep.refusal == reason and rep.findings == () and rep.tests_sent == 0
    assert rep.key_refusals() == [{"agent": "RR-S1", "reason": reason}]


def test_an_observed_test_for_a_refused_plan_is_a_kill_and_nothing_is_classified():
    b = business()
    b["consent"]["form_test"] = False
    p = plan(b)
    fake = ft.Submission("zbmt-000000000000", "contact", "/contact", 1, (), True, 1)
    with pytest.raises(ValueError, match="KILL"):
        ft.evaluate(b, p, [obs(fake)])


def test_consent_withdrawn_after_planning_refuses_the_evaluation():
    b = business()
    p = plan(b)
    b2 = copy.deepcopy(b)
    b2["consent"]["form_test"] = False
    with pytest.raises(ValueError):
        ft.evaluate(b2, p, [obs(p.submissions[0])])


@pytest.mark.parametrize("t, ok", [("08:59", False), ("09:00", True), ("16:59", True), ("17:00", False),
                                    ("23:59", False), ("00:00", False)])
def test_only_inside_the_consented_window(t, ok):
    p = plan(local_time=t)
    assert (p.refusal is None) == ok
    assert ok or p.refusal == "outside_consent_window"


def test_consent_for_calls_or_dms_alone_does_not_allow_a_form_test():
    b = business()
    b["consent"].update(form_test=False, call_test=True, dm_test=True)
    assert plan(b).refusal == "consent_missing"


# ---------------------------------------------------------------- must-never 2: never more than the agreed number
def test_never_more_tests_than_agreed():
    b = business(forms=[form(f"f{i}") for i in range(5)])
    p = plan(b)
    assert len(p.submissions) == 3 and [s.sequence for s in p.submissions] == [1, 2, 3]
    assert [r for _, r in p.not_tested] == ["test_limit_reached"] * 2
    p = plan(b, tests_already_sent=1)
    assert len(p.submissions) == 2 and [s.sequence for s in p.submissions] == [2, 3]
    for sent in (3, 4, 1000):
        p = plan(b, tests_already_sent=sent)
        assert p.refusal == "test_limit_reached" and p.submissions == ()
    b["consent"]["max_tests_per_type"] = 0
    assert plan(b).refusal == "test_limit_reached"


def test_an_observation_for_a_test_not_in_the_plan_is_refused():
    b = business()
    p = plan(b)
    extra = dataclasses.replace(p.submissions[0], test_id="zbmt-ffffffffffff")
    with pytest.raises(ValueError):
        ft.evaluate(b, p, [obs(p.submissions[0]), obs(extra)])
    with pytest.raises(ValueError):
        ft.evaluate(b, p, [obs(extra)])
    with pytest.raises(ValueError):
        ft.evaluate(b, p, [obs(p.submissions[0]), obs(p.submissions[0])])
    with pytest.raises(ValueError):
        ft.evaluate(b, p, [])


def test_a_forged_plan_with_an_extra_test_is_refused():
    b = business(forms=[form(f"f{i}") for i in range(4)])
    p = plan(b)
    extra = ft.Submission("zbmt-aaaaaaaaaaaa", "f3", "/contact", 1, (), True, 4)
    forged = dataclasses.replace(p, submissions=p.submissions + (extra,), not_tested=())
    with pytest.raises(ValueError, match="not made by this agent"):
        ft.evaluate(b, forged, [obs(s) for s in forged.submissions])
    lied = dataclasses.replace(p, tests_already_sent=0, now=NOW)        # same values: still the agent's own plan
    assert ft.evaluate(b, lied, [obs(s) for s in lied.submissions]).tests_sent == 3
    with pytest.raises(ValueError):
        ft.evaluate(b, {"business_id": "x"}, [])


# ---------------------------------------------------------------- must-never 3: never a real person's identity
def test_every_field_comes_from_the_fixed_test_persona():
    b = business(forms=[form(fields=sorted(ft.FILLABLE))])
    s = plan(b).submissions[0]
    vals = dict(s.fields)
    assert set(vals) == ft.FILLABLE
    assert vals["name"] == ft.TEST_NAME and vals["phone"] == ft.TEST_PHONE == "+12135550188"
    assert vals["email"] == f"form-test+{s.test_id}@zbm-form-tests.example.com"
    assert s.test_id in vals["message"] and "consented ZBM form test" in vals["message"]
    assert "not a customer" in vals["message"] and s.test_id in vals["subject"]


def test_nothing_in_the_input_can_set_the_identity():
    assert set(inspect.signature(ft.plan_tests).parameters) == {"business", "now", "local_time",
                                                                "tests_already_sent"}
    a, b = business(), business()
    b["lead_log"] = [{"lead_id": "Jane-Doe", "day": 1, "channel": "form", "outcome": "handled"}]
    va = [v for k, v in plan(a).submissions[0].fields if k != "email" and k != "message"]
    vb = [v for k, v in plan(b).submissions[0].fields if k != "email" and k != "message"]
    assert va == vb
    with pytest.raises(ValueError):          # a person's details cannot be smuggled in as a form key either
        plan(business(forms=[dict(form(), contact_name="Jane Doe")]))


def test_only_listed_fields_are_filled_and_the_honeypot_is_left_empty():
    s = plan(business(forms=[form(honeypot_field=True, fields=["email", "message"])])).submissions[0]
    assert [k for k, _ in s.fields] == ["email", "message"] and s.honeypot_left_empty is True


def test_a_form_with_a_field_the_persona_cannot_fill_is_not_submitted():
    p = plan(business(forms=[form(fields=["name", "address"])]))
    assert p.submissions == () and p.not_tested == (("contact", "unknown_field"),)
    p = plan(business(forms=[form(builder="formstack")]))
    assert p.submissions == () and p.not_tested == (("contact", "unknown_builder"),)


def test_tags_are_deterministic_and_distinct():
    b = business(forms=[form("a"), form("b")])
    p1, p2 = plan(b), plan(b)
    assert p1 == p2
    assert len({s.test_id for s in p1.submissions}) == 2
    assert plan(b, tests_already_sent=1).submissions[0].test_id != p1.submissions[0].test_id


def test_every_step_of_a_multi_step_form_is_completed_and_is_not_a_fault():
    b = business(forms=[form(steps=3)])
    p = plan(b)
    assert p.submissions[0].steps == 3
    rep = ft.evaluate(b, p, [obs(p.submissions[0])])
    assert rep.findings == () and rep.measurements[0].outcome == "ok"


# ---------------------------------------------------------------- classification
@pytest.mark.parametrize("kw, cls", [
    ({"js_error": True, "http_status": None, "delivery": None, "steps_completed": 0}, "form_js_error"),
    ({"captcha": "loop", "http_status": None, "delivery": None}, "form_captcha_loop"),
    ({"http_status": 404, "delivery": None}, "form_dead_endpoint"),
    ({"http_status": 410, "delivery": None}, "form_dead_endpoint"),
    ({"http_status": 500, "delivery": None}, "form_dead_endpoint"),
    ({"http_status": 403, "delivery": None}, "form_dead_endpoint"),
    ({"delivery": "spam_folder"}, "form_mail_to_spam"),
    ({"delivery": "unmonitored_inbox"}, "form_wrong_inbox"),
    ({"replies": [{"at": NOW + 5 + 14_401, "channel": "sms", "human": True}]}, "form_slow_reply"),
    ({"replies": []}, "form_never_replied"),
    ({"replies": [{"at": NOW + 5 + 60, "channel": "email", "human": False}]}, "form_never_replied")])
def test_each_fault_is_classified(kw, cls):
    rep = one(**kw)
    assert [f.cls for f in rep.findings] == [cls] and rep.needs_person == ()
    assert rep.findings[0].as_key() == {"agent": "RR-S1", "class": cls, "action": "report",
                                        "effect": {"lost_leads_30d": 1, "lead_ids": ["svc-1-L001"]}}


@pytest.mark.parametrize("kw, reason", [
    ({"http_status": 429, "delivery": None}, "rate_limited"),
    ({"http_status": 301, "delivery": None}, "unexpected_status"),
    ({"http_status": 100, "delivery": None}, "unexpected_status"),
    ({"steps_completed": 0}, "incomplete_submission"),
    ({"delivery": "not_found"}, "delivery_not_found"),
    ({"replies": [], "watch_ended_at": NOW + 5 + 72 * 3600 - 1}, "watch_too_short")])
def test_when_unsure_a_person_checks(kw, reason):
    rep = one(**kw)
    assert rep.findings == ()
    assert ("contact", reason) in rep.needs_person
    assert ("", "lost_form_leads_without_a_found_fault") in rep.needs_person


@pytest.mark.parametrize("captcha", ["none", "passed"])
@pytest.mark.parametrize("status", [200, 201, 204, 302, 303])
def test_a_working_form_with_a_fast_reply_is_clean(captcha, status):
    rep = one(business(leads=[]), captcha=captcha, http_status=status)
    assert rep.findings == () and rep.needs_person == () and rep.measurements[0].outcome == "ok"


def test_the_reply_time_line_is_exactly_240_minutes():
    t0 = NOW + 5
    for secs, slow in ((14_400, False), (14_401, True), (14_399, False)):
        rep = one(business(leads=[]), replies=[{"at": t0 + secs, "channel": "call", "human": True}])
        assert bool(rep.findings) == slow, secs
        m = rep.measurements[0]
        assert m.first_human_reply_seconds == secs and m.first_human_reply_minutes == secs // 60
        assert m.reply_channel == "call"


def test_auto_replies_are_recorded_but_never_count_as_a_human_reply():
    t0 = NOW + 5
    rep = one(replies=[{"at": t0 + 30, "channel": "email", "human": False},
                       {"at": t0 + 20_000, "channel": "sms", "human": True},
                       {"at": t0 + 900, "channel": "email", "human": False}])
    m = rep.measurements[0]
    assert m.first_auto_reply_seconds == 30 and m.first_human_reply_seconds == 20_000
    assert [f.cls for f in rep.findings] == ["form_slow_reply"]


def test_the_earliest_human_reply_counts_whatever_the_input_order():
    t0 = NOW + 5
    rep = one(replies=[{"at": t0 + 20_000, "channel": "sms", "human": True},
                       {"at": t0 + 600, "channel": "email", "human": True}])
    assert rep.findings == () and rep.measurements[0].first_human_reply_seconds == 600


def test_precedence_follows_the_fixed_order():
    assert [f.cls for f in one(js_error=True, captcha="loop", http_status=None, delivery=None).findings] == \
        ["form_js_error"]
    assert [f.cls for f in one(http_status=404, delivery=None, replies=[]).findings] == ["form_dead_endpoint"]
    assert [f.cls for f in one(delivery="spam_folder", replies=[]).findings] == ["form_mail_to_spam"]


def test_lost_leads_with_two_faulty_forms_are_not_split():
    b = business(forms=[form("a"), form("b")])
    p = plan(b)
    rep = ft.evaluate(b, p, [obs(s, delivery="spam_folder") for s in p.submissions])
    assert len(rep.findings) == 2 and all(f.lost_lead_ids is None for f in rep.findings)
    assert ("", "lost_leads_split_between_forms") in rep.needs_person
    assert all("effect" not in f.as_key() for f in rep.findings)
    b = business(forms=[form("a"), form("b")], leads=[])
    p = plan(b)
    rep = ft.evaluate(b, p, [obs(s, delivery="spam_folder") for s in p.submissions])
    assert all(f.lost_lead_ids == () for f in rep.findings) and rep.needs_person == ()


def test_no_forms_found_is_for_a_person():
    b = business(forms=[], leads=[])
    p = plan(b)
    assert p.submissions == () and p.refusal is None
    assert ft.evaluate(b, p, []).needs_person == (("", "no_forms_found"),)


def test_inputs_are_never_mutated():
    b = business(forms=[form("a"), form("b", steps=2)])
    before = copy.deepcopy(b)
    p = plan(b)
    o = [obs(s) for s in p.submissions]
    o_before = copy.deepcopy(o)
    ft.evaluate(b, p, o)
    assert b == before and o == o_before


# ---------------------------------------------------------------- strict validation and hostile input
class StrSub(str):
    pass


class DictSub(dict):
    pass


BAD_BUSINESS = [
    None, [], "x", DictSub(business()),
    dict(business(), extra=1),
    {k: v for k, v in business().items() if k != "lead_log"},
    dict(business(), business_id="svc​-1"),                 # zero-width space
    dict(business(), business_id="svc-а1"),                 # Cyrillic look-alike
    dict(business(), business_id=StrSub("svc-1")),
    dict(business(), business_id="svc-1\n"),
    dict(business(), business_id="\ud800"),                       # lone surrogate
    dict(business(), business_id="x" * 129),
    dict(business(), website={"domain": "acme.test"}),
    dict(business(), website={"domain": "ACME.test", "forms": []}),
    dict(business(), website={"domain": "acme.test​", "forms": []}),
    business(forms=[dict(form(), steps=True)]),
    business(forms=[dict(form(), steps=1.0)]),
    business(forms=[dict(form(), steps=0)]),
    business(forms=[dict(form(), steps=11)]),
    business(forms=[dict(form(), honeypot_field=1)]),
    business(forms=[dict(form(), fields=[])]),
    business(forms=[dict(form(), fields=["name", "name"])]),
    business(forms=[dict(form(), fields="name")]),
    business(forms=[dict(form(), fields=["Name"])]),
    business(forms=[dict(form(), page="contact")]),
    business(forms=[dict(form(), page="/cöntact")]),
    business(forms=[dict(form(), builder=None)]),
    business(forms=[form("a"), form("a")]),
    business(forms=[form(f"f{i}") for i in range(21)]),
    business(consent={"form_test": True}),
    business(consent={"form_test": "yes", "window_local": ["09:00", "17:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["17:00", "09:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["9:00", "17:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["０９:00", "17:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["09:00", "24:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["09:00"], "max_tests_per_type": 3}),
    business(consent={"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": True}),
    business(consent={"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": -1}),
    business(consent={"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 3,
                      "recorded_at": 1.5}),
    business(consent={"form_test": True, "window_local": ["09:00", "17:00"], "max_tests_per_type": 3,
                      "recorded_at": NOW - 1, "sms": True}),
    business(leads=[{"lead_id": "a", "day": 0, "channel": "form", "outcome": "handled"}]),
    business(leads=[{"lead_id": "a", "day": 1, "channel": "fax", "outcome": "handled"}]),
    business(leads=[{"lead_id": "a", "day": 1, "channel": "form", "outcome": "lost"}]),
    business(leads=[{"lead_id": "a", "day": 1, "channel": "form", "outcome": "handled"}] * 2),
    business(leads=[{"lead_id": "a", "day": 1, "channel": "form"}]),
    business(leads=[{"lead_id": "a", "day": 1, "channel": "form", "outcome": "handled", 1: 2}]),
    business(leads=[[[[[]]]]]),
]


@pytest.mark.parametrize("bad", BAD_BUSINESS)
def test_malformed_business_raises_value_error_only(bad):
    with pytest.raises(ValueError):
        plan(bad)


@pytest.mark.parametrize("kw", [{"now": True}, {"now": -1}, {"now": 10 ** 13}, {"now": 1.0},
                                {"local_time": "10:00 "}, {"local_time": "1000"}, {"local_time": None},
                                {"local_time": StrSub("10:00")}, {"tests_already_sent": False},
                                {"tests_already_sent": -1}, {"tests_already_sent": "0"}])
def test_malformed_run_inputs_raise_value_error(kw):
    with pytest.raises(ValueError):
        plan(**kw)


def _bad_obs(sub):
    t0 = NOW + 5
    return [
        None, [], dict(obs(sub), extra=1), {k: v for k, v in obs(sub).items() if k != "replies"},
        obs(sub, submitted_at=True), obs(sub, submitted_at=-1), obs(sub, watch_ended_at=t0 - 1),
        obs(sub, steps_completed=2), obs(sub, steps_completed=-1),
        obs(sub, js_error="no"), obs(sub, captcha="solved"),
        obs(sub, js_error=True),                                       # left the page yet has a status
        obs(sub, captcha="loop", http_status=None, delivery="inbox"),
        obs(sub, http_status=None), obs(sub, http_status=200.0), obs(sub, http_status=600),
        obs(sub, delivery=None), obs(sub, delivery="Inbox"), obs(sub, http_status=404),
        obs(sub, replies=[{"at": t0 - 1, "channel": "email", "human": True}]),
        obs(sub, replies=[{"at": t0 + 72 * 3600 + 1, "channel": "email", "human": True}]),
        obs(sub, replies=[{"at": t0 + 1, "channel": "fax", "human": True}]),
        obs(sub, replies=[{"at": t0 + 1, "channel": "email", "human": 1}]),
        obs(sub, replies=[{"at": t0 + 1, "channel": "email"}]),
        obs(sub, replies=[{"at": t0 + 1, "channel": "email", "human": True}] * 101),
        obs(sub, test_id=StrSub(sub.test_id)),
    ]


def test_malformed_observations_raise_value_error_only():
    b = business()
    p = plan(b)
    for bad in _bad_obs(p.submissions[0]):
        with pytest.raises(ValueError):
            ft.evaluate(b, p, [bad])
    with pytest.raises(ValueError):
        ft.evaluate(b, p, "not a list")
    with pytest.raises(ValueError):
        ft.evaluate(b, p, [obs(p.submissions[0])] * 21)


HOSTILE = [None, True, 0, -1, 1.5, "", "​", "\ud800", StrSub("x"), [], {}, [[[]]], {"a": {"b": {}}},
           DictSub(), float("nan"), 10 ** 30, b"bytes", object()]


def _paths(x, prefix=()):
    yield prefix
    if type(x) is dict:
        for k, v in x.items():
            yield from _paths(v, prefix + (k,))
    elif type(x) is list:
        for i, v in enumerate(x):
            yield from _paths(v, prefix + (i,))


def _set(x, path, value):
    if not path:
        return value
    x = copy.deepcopy(x)
    node = x
    for p in path[:-1]:
        node = node[p]
    node[path[-1]] = value
    return x


def test_every_field_replaced_by_hostile_values_gives_a_value_error_or_a_valid_answer():
    base = business(forms=[form("a", steps=2, honeypot_field=True)])
    for path in list(_paths(base)):
        for h in HOSTILE:
            b = _set(base, path, h)
            try:
                p = plan(b)
            except ValueError:
                continue
            assert type(p) is ft.TestPlan
            rep = ft.evaluate(b, p, [obs(s) for s in p.submissions])
            assert type(rep) is ft.Report


def test_every_observation_field_replaced_by_hostile_values_gives_a_value_error_or_a_valid_answer():
    b = business()
    p = plan(b)
    base = obs(p.submissions[0])
    for path in list(_paths(base))[1:]:
        for h in HOSTILE:
            try:
                rep = ft.evaluate(b, p, [_set(base, path, h)])
            except ValueError:
                continue
            assert type(rep) is ft.Report


# ---------------------------------------------------------------- AEGIS round 1 (25795708)
class EqTuple(tuple):
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False

    __hash__ = tuple.__hash__


class SubSubmission(ft.Submission):
    pass


def _forge_business():
    return business(forms=[form(f"f{i}") for i in range(6)])


def test_high1_a_plan_with_an_always_equal_tuple_is_refused():
    b = _forge_business()
    real = plan(b, tests_already_sent=2)
    assert len(real.submissions) == 1
    subs = tuple(ft.Submission(ft._tag(b["business_id"], f"f{i}", 3 + i), f"f{i}", "/contact", 1, (), True, 3 + i)
                 for i in range(6))
    for forged in (dataclasses.replace(real, submissions=EqTuple(subs), not_tested=EqTuple()),
                   dataclasses.replace(real, submissions=EqTuple(real.submissions)),
                   dataclasses.replace(real, not_tested=EqTuple(real.not_tested))):
        with pytest.raises(ValueError):
            ft.evaluate(b, forged, [obs(s) for s in subs])


def test_high1_a_submission_subclass_or_a_changed_field_value_is_refused():
    b = business()
    real = plan(b)
    s = real.submissions[0]
    bad_fields = tuple((k, "jane.doe@example.com" if k == "email" else v) for k, v in s.fields)
    forged = [
        dataclasses.replace(real, submissions=(SubSubmission(*dataclasses.astuple(s)),)),
        dataclasses.replace(real, submissions=(dataclasses.replace(s, fields=bad_fields),)),
        dataclasses.replace(real, submissions=(dataclasses.replace(s, fields=s.fields + (("honeypot", "x"),)),)),
        dataclasses.replace(real, submissions=(dataclasses.replace(s, honeypot_left_empty=1),)),
        dataclasses.replace(real, submissions=(dataclasses.replace(s, test_id=StrSub(s.test_id)),)),
        dataclasses.replace(real, submissions=(dataclasses.replace(s, steps=True),)),
        dataclasses.replace(real, submissions=[s]),
        dataclasses.replace(real, now=float(NOW)),
        dataclasses.replace(real, tests_already_sent=False),
        dataclasses.replace(real, local_time=StrSub(LOCAL)),
        dataclasses.replace(real, business_id=StrSub(real.business_id)),
        dataclasses.replace(real, refusal=StrSub("x")),
        dataclasses.replace(real, not_tested=((("a",), "b"),)),
    ]
    for f in forged:
        with pytest.raises(ValueError):
            ft.evaluate(b, f, [obs(s)])


def test_high1_only_the_rebuilt_plans_submissions_are_used():
    b = business()
    real = plan(b)
    rep = ft.evaluate(b, real, [obs(real.submissions[0])])
    assert rep.tests_sent == 1 and rep.findings == ()


class Trap:
    """A key whose hash equals a real key's and whose comparison would raise KeyboardInterrupt."""

    armed = False

    def __init__(self, name):
        self.name = name

    def __hash__(self):
        return hash(self.name)

    def __eq__(self, other):
        if Trap.armed:
            raise KeyboardInterrupt
        return False


def test_review_no_caller_method_runs_on_dict_keys():
    b = business()
    p = plan(b)
    o = obs(p.submissions[0])
    o[Trap("test_id")] = "x"
    b2 = business()
    b2[Trap("business_id")] = "x"
    Trap.armed = True
    try:
        with pytest.raises(ValueError):
            ft.evaluate(b, p, [o])
        with pytest.raises(ValueError):
            plan(b2)
    finally:
        Trap.armed = False


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_high2_a_test_submitted_around_the_consent_record_before_the_plan_is_a_kill(delta):
    b = business()                                  # consent recorded at NOW - 10
    p = plan(b)
    rec = b["consent"]["recorded_at"]
    with pytest.raises(ValueError, match="KILL"):
        ft.evaluate(b, p, [obs(p.submissions[0], submitted_at=rec + delta, replies=[],
                               watch_ended_at=rec + delta + 72 * 3600)])


@pytest.mark.parametrize("delta, ok", [(-1, False), (0, True), (1, True)])
def test_high2_a_test_submitted_before_the_plans_instant_is_a_kill(delta, ok):
    b = business()
    b["consent"]["recorded_at"] = NOW - 3600
    p = plan(b)
    o = obs(p.submissions[0], submitted_at=NOW + delta, replies=[], watch_ended_at=NOW + delta + 72 * 3600)
    if ok:
        assert ft.evaluate(b, p, [o]).tests_sent == 1
    else:
        with pytest.raises(ValueError, match="KILL"):
            ft.evaluate(b, p, [o])


@pytest.mark.parametrize("local, delta, ok", [("16:59", 59, True), ("16:59", 60, False), ("16:59", 61, False),
                                               ("09:00", 0, True), ("09:00", 86_400, False),
                                               ("10:00", 7 * 3600 - 1, True), ("10:00", 7 * 3600, False)])
def test_high2_every_consent_bound_is_rechecked_at_the_submission_instant(local, delta, ok):
    b = business()
    p = plan(b, local_time=local)
    o = obs(p.submissions[0], submitted_at=NOW + delta, replies=[], watch_ended_at=NOW + delta + 72 * 3600)
    if ok:
        assert ft.evaluate(b, p, [o]).tests_sent == 1
    else:
        with pytest.raises(ValueError, match="KILL"):
            ft.evaluate(b, p, [o])


def test_review_a_honeypot_named_like_a_fillable_field_is_never_filled():
    s = plan(business(forms=[form(honeypot_field=True, hidden_fields=["phone"],
                                  fields=["name", "email", "message"])])).submissions[0]
    assert [k for k, _ in s.fields] == ["name", "email", "message"] and s.honeypot_left_empty is True
    p = plan(business(forms=[form(honeypot_field=True, hidden_fields=["email"])]))
    assert p.submissions == () and p.not_tested == (("contact", "honeypot_ambiguous"),)
    for bad in ({"hidden_fields": ["phone"]}, {"honeypot_field": True, "hidden_fields": ["x", "x"]},
                {"honeypot_field": True, "hidden_fields": "phone"},
                {"honeypot_field": True, "hidden_fields": ["Phone​"]}):
        with pytest.raises(ValueError):
            plan(business(forms=[form(**bad)]))


class BoomTuple(tuple):
    def __iter__(self):
        raise KeyboardInterrupt

    def __len__(self):
        raise KeyboardInterrupt


def test_review_no_method_of_a_forged_plan_container_ever_runs():
    b = business()
    real = plan(b)
    for forged in (dataclasses.replace(real, submissions=BoomTuple(real.submissions)),
                   dataclasses.replace(real, not_tested=BoomTuple()),
                   dataclasses.replace(real, submissions=(dataclasses.replace(
                       real.submissions[0], fields=BoomTuple(real.submissions[0].fields)),))):
        with pytest.raises(ValueError):
            ft.evaluate(b, forged, [obs(real.submissions[0])])
