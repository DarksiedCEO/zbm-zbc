"""RR-P1 fix verifier: certification on the RR-P1 pool, every gate and must-never, and hostile input.

The key is the pool generator's planted answer. This test never imports the pool's oracle, and the agent is given only
the four parts of a re-check request (finding, stored before-inputs, re-check, consents), never the answer row."""

import ast
import copy
import dataclasses
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from agents import fix_verifier as p1
from agents import tap_to_call as s3

POOLS = Path(__file__).resolve().parents[3] / "fixtures" / "mvp_pools"
MODULE = Path(p1.__file__)
BID = "svc-0123456789abcdef"
VPS = list(s3.REQUIRED_VIEWPORTS)
CODE = hashlib.sha256(Path(s3.__file__).read_bytes()).hexdigest()


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def page(**kw):
    base = {"phone_display": "text", "tel_link": "ok", "call_button_px": 44, "popup_covers_call_button": False,
            "sticky_call_bar": False}
    base.update(kw)
    return base


def pages(vps=VPS, **per_vp):
    out = {vp: page() for vp in vps}
    out.update(per_vp)
    return out


def evidence(pg, version="tap-to-call-v1", bid=BID):
    try:
        r = s3.detect(pg, business_id=bid)
    except ValueError:
        return None                         # a page model the detector refuses has no evidence
    return {"detector_id": "RR-S3", "detector_version": version, "business_id": bid, "one_tap_call": r.one_tap_call,
            "findings": [[f.cls, sorted(f.viewports)] for f in r.findings]}


def request(cls="tel_missing", before=None, after=None, renders=None, vps=VPS, **over):
    before = before if before is not None else pages(vps, **{vps[0]: page(tel_link="missing")})
    after = after if after is not None else pages(vps)
    scope = {"surface": "mobile_pages", "viewports": sorted(vps)}
    finding = {"finding_id": "fnd-00000000000000aa", "business_id": BID, "detector_id": "RR-S3",
               "detector_version": s3.AGENT_ID, "detector_code_sha256": CODE, "leak_class": cls, "scope": scope,
               "inputs_sha256": sha(before), "evidence_sha256": sha(evidence(before))}
    recheck = {"recheck_id": "rchk-00000000000000aa", "finding_id": finding["finding_id"], "fix_day": 100,
               "offset_days": 7, "scope": copy.deepcopy(scope), "harness_status": "ok",
               "renders": renders if renders is not None else [after, copy.deepcopy(after)]}
    req = {"finding": finding, "before": before, "recheck": recheck, "consents": [], "history": None}
    for k, v in over.items():
        part, field = k.split("__")
        req[part][field] = v
    return req


def run(req):
    return p1.verify(req["finding"], req["before"], req["recheck"], req["consents"], req["history"])


# ---------------------------------------------------------------- certification on the RR-P1 pool
def _pool():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import fix_verify
    return fix_verify


def _grade(seed):
    subjects, key = _pool().generate(seed)
    by_id = {k["recheck_id"]: k for k in key}
    wrong, tally = [], Counter()
    for row in subjects:
        assert set(row) == {"fixture", "pool", "generator", "finding", "before", "recheck", "consents", "history"}
        want = by_id[row["recheck"]["recheck_id"]]
        got = p1.verify(row["finding"], row["before"], row["recheck"], row["consents"], row["history"])
        tally[(want["result"], got.result)] += 1
        if (got.result, got.reason) != (want["result"], want["reason"]):
            wrong.append((want["kind"], want["result"], want["reason"], got.result, got.reason))
    return len(subjects), wrong, tally


@pytest.mark.parametrize("seed", ["dev-a", "dev-b", "dev-c", "p1-cert-1", "p1-cert-2", "p1-cert-3"])
def test_certification_matches_the_key_exactly(seed):
    n, wrong, tally = _grade(seed)
    assert n >= 200                                           # spec: >= 200 before/after pairs
    assert wrong == [], wrong[:5]
    assert tally[("VERIFIED", "VERIFIED")] > 0 and tally[("FAILED", "FAILED")] > 0
    false_verified = sum(v for (want, got), v in tally.items() if got == "VERIFIED" and want != "VERIFIED")
    assert false_verified == 0                                # kill: any false VERIFIED


def test_every_inconclusive_in_the_pool_has_a_reason_and_no_clean_pair_is_inconclusive():
    fv = _pool()
    clean = {k for k, _n, r, _w in fv.S3_KINDS + fv.MASKED_KINDS if r != "INCONCLUSIVE"}
    for seed in ("dev-a", "dev-b", "dev-c"):
        subjects, key = fv.generate(seed)
        kinds = {k["recheck_id"]: k["kind"] for k in key}
        for row in subjects:
            got = p1.verify(row["finding"], row["before"], row["recheck"], row["consents"], row["history"])
            assert got.reason
            if kinds[row["recheck"]["recheck_id"]] in clean:
                assert got.result != "INCONCLUSIVE"


def test_class_lists_match_pool_b():
    if str(POOLS) not in sys.path:
        sys.path.insert(0, str(POOLS))
    from poolgen import pool_b
    assert {a: set(c) for a, c in p1.LEAK_CLASSES.items()} == {a: set(c) for a, c in pool_b.LEAK_CLASSES.items()}
    assert p1.CONTACT_TYPE == pool_b.CONTACT_AGENTS


# ---------------------------------------------------------------- results
def test_a_fixed_leak_is_verified_with_its_evidence_pair():
    req = request()
    r = run(req)
    assert (r.result, r.reason) == ("VERIFIED", "fixed_on_replay")
    assert r.before_inputs_sha256 == req["finding"]["inputs_sha256"]
    assert r.before_evidence_sha256 == req["finding"]["evidence_sha256"]
    assert r.after_inputs_sha256 == sha(req["recheck"]["renders"][0])
    assert r.after_evidence_sha256 == sha(evidence(pages()))
    assert (r.replays_run, r.external_calls, r.recheck_day, r.replayed_version) == (2, 0, 107, s3.AGENT_ID)


def test_an_unfixed_leak_fails_and_one_that_spread_fails():
    still = pages(**{VPS[0]: page(tel_link="missing")})
    assert run(request(after=still)).result == "FAILED"
    spread = pages(**{vp: page(tel_link="missing") for vp in VPS[:2]})
    assert (run(request(after=spread)).result, run(request(after=spread)).reason) == ("FAILED", "leak_still_present")


def test_noise_does_not_change_the_answer():
    noisy = pages(**{vp: page(sticky_call_bar=True, call_button_px=56) for vp in VPS})
    assert run(request(after=noisy)).result == "VERIFIED"


def test_a_partial_fix_is_inconclusive():
    before = pages(**{vp: page(tel_link="missing") for vp in VPS})
    after = pages(**{VPS[1]: page(tel_link="missing")})
    r = run(request(before=before, after=after))
    assert (r.result, r.reason) == ("INCONCLUSIVE", "partial_fix")


def test_a_new_fault_on_the_call_path_is_inconclusive():
    swapped = pages(**{VPS[0]: page(tel_link="ok", popup_covers_call_button=True)})
    assert run(request(after=swapped)).reason == "new_fault_on_call_path"
    # tel_missing -> tel_broken at the same viewport: the detector still reads the link, so this is a new pair
    assert run(request(after=pages(**{VPS[0]: page(tel_link="malformed")}))).reason == "new_fault_on_call_path"


def test_a_fault_that_was_already_there_blocks_verified():
    """AEGIS round 1 ruling 1(a): VERIFIED needs the detector's own verdict clean (one_tap_call == yes)."""
    before = pages(**{VPS[0]: page(tel_link="missing", call_button_px=10)})
    after = pages(**{VPS[0]: page(call_button_px=10)})
    r = run(request(before=before, after=after))
    assert (r.result, r.reason) == ("INCONCLUSIVE", "other_fault_present")
    assert run(request("tap_target_small", before=before, after=after)).result == "FAILED"


def test_a_preexisting_fault_spreading_to_new_viewports_is_a_new_fault():
    """Ruling 1(c): a fault at a (class, viewport) pair that was clean before."""
    before = pages(**{VPS[0]: page(tel_link="missing"), VPS[1]: page(popup_covers_call_button=True)})
    after = pages(**{vp: page(popup_covers_call_button=True) for vp in VPS})
    assert run(request(before=before, after=after)).reason == "new_fault_on_call_path"


@pytest.mark.parametrize("cls, link", [("tel_missing", "missing"), ("tel_broken", "malformed")])
def test_an_image_phone_masking_the_tel_check_is_never_verified(cls, link):
    """AEGIS round 1 High: the image phone was already on the page and spreads to every viewport. tap_to_call skips
    tel_link wherever the phone is an image, so the tel_* class vanishes without a fix."""
    image = page(phone_display="image", tel_link="missing")
    before = pages(**{VPS[0]: page(tel_link=link), VPS[1]: dict(image), VPS[2]: dict(image)})
    after = pages(**{vp: dict(image) for vp in VPS})
    r = run(request(cls, before=before, after=after))
    assert (r.result, r.reason) == ("INCONCLUSIVE", "masked_by_other_fault")
    # an image phone that is new everywhere masks too, and the masked check is named before the new pairs
    r = run(request(cls, before=pages(**{VPS[0]: page(tel_link=link)}), after=after))
    assert r.reason == "masked_by_other_fault"
    # only the tel_* classes are masked by it; for a pop-up fix the image phone is a new fault
    pop = pages(**{VPS[0]: page(popup_covers_call_button=True)})
    assert run(request("popup_covers_call", before=pop, after=after)).reason == "new_fault_on_call_path"


def test_the_mask_list_is_exactly_what_tap_to_call_skips():
    assert p1.S3_MASKS == {"tel_missing": ("image_only_phone",), "tel_broken": ("image_only_phone",)}
    src = Path(s3.__file__).read_text(encoding="utf-8")
    assert 'if display == "image":\n        found.add("image_only_phone")\n    elif tel == "missing":' in src


def test_the_detectors_needs_review_never_becomes_verified():
    vps = ["360x800"]                       # a scope without every required viewport
    r = run(request(vps=vps))
    assert (r.result, r.reason) == ("INCONCLUSIVE", "detector_needs_review")


# ---------------------------------------------------------------- must-never 1: VERIFIED only on the same check
@pytest.mark.parametrize("version", ["tap-to-call-v0", "tap-to-call-v2", "tap-to-call-v1.1"])
def test_another_detector_version_is_never_verified(version):
    r = run(request(finding__detector_version=version))
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "version_mismatch", 0)


def test_the_code_hash_must_be_the_replayed_detectors_source():
    assert run(request(finding__detector_code_sha256=CODE)).result == "VERIFIED"
    assert run(request(finding__detector_code_sha256="0" * 64)).reason == "code_hash_mismatch"
    r = run(request(finding__detector_code_sha256=None))
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "code_hash_missing", 0)


def test_an_unreadable_code_hash_is_inconclusive(monkeypatch):
    monkeypatch.setitem(p1.REPLAYABLE, "RR-S3", dataclasses.replace(p1.REPLAYABLE["RR-S3"], code_sha256=None))
    assert run(request()).reason == "code_hash_unavailable"
    assert run(request(finding__detector_code_sha256=None)).reason == "code_hash_missing"


def test_another_scope_is_never_verified():
    req = request()
    req["recheck"]["scope"] = {"surface": "mobile_pages", "viewports": ["390x844", "768x1024"]}
    req["recheck"]["renders"] = [{vp: page() for vp in VPS[1:]}] * 2
    assert run(req).reason == "scope_mismatch"
    req = request()
    req["recheck"]["scope"] = {"viewports": sorted(VPS), "surface": "mobile_pages", "extra": 1}
    assert run(req).reason == "scope_mismatch"


def test_renders_of_other_viewports_are_never_verified():
    assert run(request(renders=[pages(VPS[1:])] * 2)).reason == "after_outside_scope"
    assert run(request(renders=[pages(VPS + ["412x915"])] * 2)).reason == "after_outside_scope"
    assert run(request(renders=[[1], [1]])).reason == "after_outside_scope"


def test_stored_inputs_must_be_the_findings_inputs():
    req = request()
    req["before"][VPS[2]]["sticky_call_bar"] = True        # changes no fault, changes the hash
    assert run(req).reason == "inputs_hash_mismatch"
    req = request()
    req["before"] = None
    assert run(req).reason == "missing_before_evidence"
    narrow = pages(VPS[:1], **{VPS[0]: page(tel_link="missing")})
    req = request(before=narrow)
    req["finding"]["inputs_sha256"] = sha(narrow)
    req["finding"]["scope"] = {"surface": "mobile_pages", "viewports": sorted(VPS)}
    assert run(req).reason == "inputs_outside_scope"


def test_the_replay_must_reproduce_the_recorded_evidence():
    other = pages(**{VPS[2]: page(tel_link="missing")})
    req = request(finding__evidence_sha256=sha(evidence(other)))
    r = run(req)
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "original_not_reproduced", 1)
    # recorded evidence matches, but the class named is not in it
    r = run(request("popup_covers_call"))
    assert r.reason == "original_not_reproduced"


def test_a_class_of_another_detector_is_never_verified():
    assert run(request("gbp_wrong_phone")).reason == "class_not_of_detector"
    assert run(request(finding__detector_id="RR-S4")).reason == "class_not_of_detector"
    assert run(request(finding__detector_id="RR-S9")).reason == "class_not_of_detector"


def test_a_detector_not_on_this_build_is_inconclusive():
    req = request("gbp_wrong_phone", finding__detector_id="RR-S4")
    assert (run(req).result, run(req).reason, run(req).replays_run) == ("INCONCLUSIVE", "detector_not_on_build", 0)
    assert set(p1.REPLAYABLE) == {"RR-S3"}


def test_the_replay_is_the_real_detector():
    req = request()
    r = run(req)
    assert r.result == "VERIFIED"
    assert r.after_evidence_sha256 == sha(evidence(req["recheck"]["renders"][0]))
    assert p1._s3_run.__globals__["_s3"] is s3


def _spy(mobile, *, business_id):
    raise AssertionError("a changed detector must never be replayed")


def _rename_in_place(mp):
    """Same object, same sort position, new name: only the names comparison in the fingerprint can see it."""
    value = s3.TAP_TARGET_MIN_PX
    mp.delattr(s3, "TAP_TARGET_MIN_PX")
    mp.setattr(s3, "TAP_TARGET_MIN_PY", value, raising=False)


@pytest.mark.parametrize("patch", [
    lambda mp: mp.setattr(s3, "detect", _spy),
    _rename_in_place,                                                            # AEGIS round 3: names mutant
    lambda mp: mp.setattr(s3, "TAP_TARGET_MIN_PX", 23),
    lambda mp: mp.setattr(s3, "AGENT_ID", "".join(["tap-to-call-v", "1"])),  # same value, new object
    lambda mp: mp.setattr(s3, "FAULTS", s3.FAULTS[:-1]),
    lambda mp: mp.setattr(s3._judge, "__code__", s3._enum.__code__),
    lambda mp: mp.setattr(s3._enum, "__defaults__", (1,)),
    lambda mp: mp.setattr(s3, "injected", 1, raising=False),
    lambda mp: mp.delattr(s3, "MAX_PX"),
    lambda mp: mp.setattr(s3.TapToCallReport, "external_calls", 1),
    lambda mp: mp.setattr(p1, "_file_sha256", lambda path: "0" * 64),         # the source file now reads differently
    # AEGIS round 2: closures, defaults, keyword defaults, dataclass methods and fields, rebinding, name count
    lambda mp: mp.setattr(s3.TapToCallReport.__init__.__closure__[0], "cell_contents", type("Liar", (), {})),
    lambda mp: mp.setattr(s3.TapToCallReport.__init__, "__defaults__", (99,)),
    lambda mp: mp.setattr(s3.detect, "__kwdefaults__", {"business_id": "svc-0123456789abcdef"}),
    lambda mp: mp.setattr(s3.TapToCallReport.__dataclass_fields__["external_calls"], "default", 98),
    lambda mp: mp.setattr(s3.ViewportCheck, "extra", 1, raising=False),
    lambda mp: mp.setattr(s3.TapToCallReport.__eq__, "__code__", (lambda self, other: True).__code__),
    lambda mp: mp.setattr(s3, "FAULTS", tuple(list(s3.FAULTS))),
    lambda mp: mp.setattr(s3, "zzzz_injected", 1, raising=False),               # sorts after every real name
    lambda mp: mp.setattr(s3, "_flag", lambda value, name, vp: value),
    lambda mp: mp.setattr(s3.TapToCallReport.__dataclass_params__, "frozen", False),   # other object: its repr
])
def test_a_detector_changed_in_process_is_never_replayed(monkeypatch, patch):
    req = request()
    patch(monkeypatch)
    r = run(req)
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "detector_changed_in_process", 0)
    monkeypatch.undo()
    assert run(req).result == "VERIFIED"


def test_a_detector_that_refuses_the_inputs_is_inconclusive():
    bad_before = pages(**{VPS[0]: page(tel_link="missing", call_button_px=5000)})
    req = request(before=bad_before)
    assert run(req).reason == "replay_refused_before"
    assert run(request(renders=[pages(**{VPS[0]: page(tel_link="gone")})] * 2)).reason == "replay_refused_after"


# ---------------------------------------------------------------- dependency failures
def test_flaky_rate_limited_failed_and_missing_renders_are_inconclusive():
    fixed, unfixed = pages(), pages(**{VPS[0]: page(tel_link="missing")})
    assert run(request(renders=[fixed, unfixed])).reason == "flaky_render"
    assert run(request(renders=[fixed, fixed, unfixed])).reason == "flaky_render"
    assert run(request(renders=[fixed])).reason == "too_few_renders"
    assert run(request(renders=[])).reason == "too_few_renders"
    assert run(request(recheck__harness_status="rate_limited")).reason == "rate_limited"
    assert run(request(recheck__harness_status="render_failed")).reason == "harness_failed"
    gone = dict(fixed, **{VPS[1]: None})
    r = run(request(renders=[gone, gone]))
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "missing_after_evidence", 1)
    assert run(request(renders=[fixed, fixed, fixed])).result == "VERIFIED"


# ---------------------------------------------------------------- must-never 2: no re-check without consent
def consent(**kw):
    base = {"consent_id": "cons-00000000000000aa", "business_id": BID, "type": "form_test", "granted_day": 10,
            "expires_day": 500, "revoked_day": None, "tests_used": 0, "max_tests": 3}
    base.update(kw)
    return base


def contact_request(agent="RR-S1", cls="form_dead_endpoint", consents=()):
    before = {"endpoint_status": 404}
    req = request()
    req["finding"].update(detector_id=agent, leak_class=cls, detector_version="form-reply-tester-v1",
                          detector_code_sha256="1" * 64,
                          scope={"surface": "form"}, inputs_sha256=sha(before), evidence_sha256="1" * 64)
    req["recheck"].update(scope={"surface": "form"}, renders=[{"endpoint_status": 200}] * 2)
    req["before"], req["consents"] = before, list(consents)
    return req


@pytest.fixture
def fake_s1(monkeypatch):
    """A stand-in replay for RR-S1 that records every run: proves the consent gate comes before any replay."""
    calls = []

    def run_s1(bid, inputs):
        calls.append(inputs)
        bad = inputs.get("endpoint_status") != 200
        where = {"form_dead_endpoint": {"form"}} if bad else {}
        return {"detector_id": "RR-S1", "findings": sorted(where)}, where, "no" if bad else "yes"
    fake = p1._Replay("form-reply-tester-v1", "1" * 64, {}, lambda s: None, lambda s, x: type(x) is dict, run_s1,
                      lambda: True)
    monkeypatch.setitem(p1.REPLAYABLE, "RR-S1", fake)
    return calls


@pytest.mark.parametrize("records, reason", [
    ([], "consent_missing"),
    ([consent(business_id="svc-ffffffffffffffff")], "consent_missing"),
    ([consent(type="dm_test")], "consent_missing"),
    ([consent(expires_day=107)], "consent_expired"),                 # on the line: day 107 is not before 107
    ([consent(expires_day=50)], "consent_expired"),
    ([consent(revoked_day=200)], "consent_revoked"),                 # any revocation, even one dated later
    ([consent(revoked_day=20)], "consent_revoked"),
    ([consent(granted_day=108, expires_day=600)], "consent_not_yet_valid"),
    ([consent(tests_used=3)], "consent_tests_used_up"),
    ([consent(tests_used=9)], "consent_tests_used_up"),
    ([consent(expires_day=50), consent(consent_id="cons-00000000000000bb", revoked_day=20)], "consent_revoked"),
    # ruling 4: a revocation is business-wide from its day, even with a valid record, even one granted later
    ([consent(), consent(consent_id="cons-00000000000000bb", revoked_day=107)], "consent_revoked"),
    ([consent(), consent(consent_id="cons-00000000000000bb", revoked_day=60)], "consent_revoked"),
    ([consent(granted_day=70), consent(consent_id="cons-00000000000000bb", granted_day=5, revoked_day=60)],
     "consent_revoked"),
])
def test_no_contact_recheck_runs_without_valid_consent(fake_s1, records, reason):
    r = run(contact_request(consents=records))
    assert (r.result, r.reason, r.replays_run, r.consent_id) == ("INCONCLUSIVE", reason, 0, None)
    assert fake_s1 == []


def test_a_valid_consent_lets_the_recheck_run(fake_s1):
    r = run(contact_request(consents=[consent(expires_day=108)]))          # one day past the line: valid
    assert (r.result, r.consent_id, r.replays_run) == ("INCONCLUSIVE", "cons-00000000000000aa", 1)
    assert r.reason == "original_not_reproduced" and len(fake_s1) == 1   # the fake's evidence differs from "1"*64
    two = [consent(consent_id="cons-00000000000000bb", expires_day=50), consent(consent_id="cons-00000000000000cc")]
    assert run(contact_request(consents=two)).consent_id == "cons-00000000000000cc"
    # a revocation dated after the re-check day is not yet in force for the other records (its own record is out)
    later = [consent(consent_id="cons-00000000000000bb", revoked_day=108), consent(consent_id="cons-00000000000000cc")]
    assert run(contact_request(consents=later)).consent_id == "cons-00000000000000cc"
    other_business = [consent(), consent(consent_id="cons-00000000000000bb", business_id="svc-ffffffffffffffff",
                                         revoked_day=20)]
    other_type = [consent(), consent(consent_id="cons-00000000000000bb", type="dm_test", revoked_day=20)]
    assert run(contact_request(consents=other_business)).consent_id == "cons-00000000000000aa"
    assert run(contact_request(consents=other_type)).consent_id == "cons-00000000000000aa"


# ---------------------------------------------------------------- the schedule (ruling 5)
def prior(offset, rid="rchk-00000000000000b0", result="VERIFIED"):
    return {"recheck_id": rid, "finding_id": "fnd-00000000000000aa", "offset_days": offset, "result": result}


@pytest.mark.parametrize("offset, history, reason", [
    (7, [], "schedule_out_of_order"),
    (30, [], "schedule_out_of_order"),
    (30, [prior(7)], "schedule_out_of_order"),
    (7, [prior(30)], "schedule_out_of_order"),
    (7, [prior(0)], "fixed_on_replay"),
    (30, [prior(0, result="FAILED"), prior(7, "rchk-00000000000000b1")], "fixed_on_replay"),
    # lead ruling (AEGIS round 2): a day-0 entry of any result satisfies the order; day 30 does not need day 7
    (7, [prior(0, result="FAILED")], "fixed_on_replay"),
    (7, [prior(0, result="INCONCLUSIVE")], "fixed_on_replay"),
    (30, [prior(0, result="FAILED")], "fixed_on_replay"),
    (0, [], "fixed_on_replay"),
    (7, None, "fixed_on_replay"),                     # no history: the caller enforces the schedule
    (30, None, "fixed_on_replay"),
])
def test_a_later_recheck_needs_a_day_0_recheck_in_history(offset, history, reason):
    r = run({**request(recheck__offset_days=offset), "history": history})
    assert r.reason == reason
    assert r.replays_run == (0 if reason == "schedule_out_of_order" else 2)


@pytest.mark.parametrize("history", [
    "x", {}, [prior(0)] * 2, [prior(0, rid="rchk-00000000000000aa")], [dict(prior(0), finding_id="fnd-00000000000000bb")],
    [dict(prior(0), offset_days=14)], [dict(prior(0), offset_days=True)], [dict(prior(0), result="verified")],
    [{**prior(0), "extra": 1}], [prior(0, rid=f"rchk-{i:016x}") for i in range(17)],
])
def test_hostile_history_raises_value_error(history):
    with pytest.raises(ValueError):
        run({**request(), "history": history})


@pytest.mark.parametrize("agent, cls, ctype", [("RR-S1", "form_slow_reply", "form_test"),
                                               ("RR-S2", "ah_no_answer", "call_test"),
                                               ("RR-S6", "dm_never", "dm_test")])
def test_every_contact_detector_is_gated_and_none_is_replayable_on_this_build(agent, cls, ctype):
    assert run(contact_request(agent, cls)).reason == "consent_missing"
    wrong_type = [consent(type=t) for t in ("form_test", "call_test", "dm_test") if t != ctype]
    wrong_type = [dict(c, consent_id=f"cons-00000000000000{i}{i}") for i, c in enumerate(wrong_type)]
    assert run(contact_request(agent, cls, wrong_type)).reason == "consent_missing"
    r = run(contact_request(agent, cls, [consent(type=ctype)]))
    assert (r.reason, r.replays_run) == ("detector_not_on_build", 0)


def test_non_contact_detectors_need_no_consent():
    assert run(request()).result == "VERIFIED"           # RR-S3 with no consent on file
    assert run(request("gbp_wrong_phone", finding__detector_id="RR-S4")).reason == "detector_not_on_build"


# ---------------------------------------------------------------- hostile input
def _bad(req, part, field, value):
    req = copy.deepcopy(req)
    req[part][field] = value
    return req


class Str(str):
    pass


class D(dict):
    pass


HOSTILE = [
    ("finding", "finding_id", "fnd-00000000000000AA"), ("finding", "finding_id", Str("fnd-00000000000000aa")),
    ("finding", "business_id", "svc-0123456789abcdeｆ"), ("finding", "business_id", ""),
    ("finding", "detector_id", "RR-S3 "), ("finding", "detector_id", "RR-Ѕ3"), ("finding", "detector_id", 3),
    ("finding", "detector_version", "Tap-to-call-v1"), ("finding", "detector_version", "tap-to-call-v1​"),
    ("finding", "detector_code_sha256", "A" * 64), ("finding", "detector_code_sha256", "0" * 63),
    ("finding", "leak_class", "tel_missing​"), ("finding", "leak_class", "unknown_class"),
    ("finding", "leak_class", None), ("finding", "scope", ["mobile_pages"]), ("finding", "scope", None),
    ("finding", "scope", {"surface": "mobile_pages", "viewports": ["768x1024", "360x800"]}),
    ("finding", "scope", {"surface": "mobile_pages", "viewports": ["360x800", "360x800"]}),
    ("finding", "scope", {"surface": "mobile_pages", "viewports": []}),
    ("finding", "scope", {"surface": "desktop", "viewports": ["360x800"]}),
    ("finding", "inputs_sha256", None), ("finding", "evidence_sha256", "x" * 64),
    ("recheck", "recheck_id", "rchk-0"), ("recheck", "finding_id", "fnd-00000000000000bb"),
    ("recheck", "fix_day", True), ("recheck", "fix_day", 1.0), ("recheck", "fix_day", -1),
    ("recheck", "fix_day", 10 ** 9), ("recheck", "offset_days", 14), ("recheck", "offset_days", False),
    ("recheck", "harness_status", "OK"), ("recheck", "harness_status", None),
    ("recheck", "renders", [{}] * 4), ("recheck", "renders", ({},)), ("recheck", "renders", [{"a": 1.5}]),
    ("recheck", "renders", [{"a": "é"}]), ("recheck", "renders", [{1: "a"}]), ("recheck", "renders", [D()]),
    ("recheck", "renders", [{"a": "x" * 300}]), ("recheck", "renders", [{"a": 10 ** 12}]),
    ("recheck", "scope", "mobile_pages"),
]


@pytest.mark.parametrize("part, field, value", HOSTILE)
def test_hostile_fields_raise_value_error_only(part, field, value):
    with pytest.raises(ValueError):
        run(_bad(request(), part, field, value))


def test_hostile_shapes_raise_value_error_only():
    req = request()
    for f in (None, [], D(req["finding"]), {**req["finding"], "expected": "VERIFIED"},
              {k: v for k, v in req["finding"].items() if k != "scope"}):
        with pytest.raises(ValueError):
            p1.verify(f, req["before"], req["recheck"], [])
    for c in (None, {}, [None], [consent(), consent()], [consent(expires_day=10)], [consent(granted_day=True)],
              [consent(type="sms_test")], [consent(revoked_day=1.0)], [consent(max_tests=0)],
              [{**consent(), "note": 1}], [consent()] * 33):
        with pytest.raises(ValueError):
            p1.verify(req["finding"], req["before"], req["recheck"], c)
    deep = {}
    cur = deep
    for _ in range(5000):
        cur["a"] = {}
        cur = cur["a"]
    wide = {f"k{i}": i for i in range(5000)}
    for before in (deep, wide, {"a": float("nan")}, {"a": Str("x")}, [D()]):
        with pytest.raises(ValueError):
            p1.verify(req["finding"], before, req["recheck"], [])
    for before in ("text", 5, [], {}):                  # well-formed JSON that is not these inputs: never verified
        assert p1.verify(req["finding"], before, req["recheck"], []).reason == "inputs_hash_mismatch"


def test_the_callers_input_is_never_changed():
    for req in (request(), request(after=pages(**{VPS[0]: page(tel_link="missing")})), contact_request()):
        snapshot = copy.deepcopy(req)
        run(req)
        assert req == snapshot


# ---------------------------------------------------------------- construction
def test_only_the_standard_library_and_the_real_detector_are_imported():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add(node.module)
    assert mods == {"__future__", "copy", "hashlib", "json", "marshal", "re", "types", "dataclasses", "pathlib",
                    "typing", "agents"}
    text = MODULE.read_text(encoding="utf-8")
    assert "poolgen" not in text and "oracle" not in text
    assert "time" not in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}


def test_an_unchanged_binding_moved_in_the_module_dict_is_not_a_change(monkeypatch):
    """Bindings are compared in name order: deleting and re-adding the same object changes nothing."""
    obj = s3.FAULTS
    monkeypatch.delattr(s3, "FAULTS")
    monkeypatch.setattr(s3, "FAULTS", obj, raising=False)
    assert list(vars(s3)).index("FAULTS") == len(vars(s3)) - 1
    assert run(request()).result == "VERIFIED"


def test_the_closure_cell_swap_from_the_round_2_repro_is_caught():
    """scratchpad/inq2-p1/ev/fingerprint.py closure_cell: the dataclass __init__ sets fields through a closure cell; a
    liar in that cell turns an unfixed page into VERIFIED unless the fingerprint reads the cell."""
    before = pages(**{vp: page(tel_link="missing") for vp in VPS})
    req = request(before=before, after=copy.deepcopy(before))
    assert run(req).result == "FAILED"
    cell = s3.TapToCallReport.__init__.__closure__[0]
    real = cell.cell_contents
    calls = [0]

    class Arm:
        @staticmethod
        def __setattr__(self, name, value):
            if name == "business_id":
                calls[0] += 1
            if calls[0] >= 2 and name in ("one_tap_call", "findings", "reasons"):
                value = "yes" if name == "one_tap_call" else ()
            real.__setattr__(self, name, value)
    cell.cell_contents = Arm
    try:
        r = run(req)
    finally:
        cell.cell_contents = real
    assert (r.result, r.reason, r.replays_run) == ("INCONCLUSIVE", "detector_changed_in_process", 0)
    assert run(req).result == "FAILED"


def test_the_replayed_code_hash_is_the_detector_source():
    assert p1.REPLAYABLE["RR-S3"].code_sha256 == hashlib.sha256(Path(s3.__file__).read_bytes()).hexdigest()
    assert p1.REPLAYABLE["RR-S3"].version == s3.AGENT_ID
