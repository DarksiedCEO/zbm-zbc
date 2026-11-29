"""RR-P1 fix-verifier pool: before/after pairs for re-checking a fixed leak (Wave 2 spec, RR-P1).

Each subject row is one re-check request, as the harness would hand it to the verifier:
- ``finding``: the original finding record (detector id and version, an optional detector code hash, the leak class,
  the read scope, the SHA-256 of the detector's inputs and of its recorded evidence);
- ``before``: the stored before-inputs (the page model the detector read), or null when the evidence store lost them;
- ``recheck``: the fix day, the re-check offset (day 0, 7 or 30), the scope read now, the harness status and the
  harness's renders of the page now;
- ``consents``: the consent records on file for the business.

The answer key gives, per re-check, ``result`` (VERIFIED / FAILED / INCONCLUSIVE) and ``reason``, plus the planted
``kind`` (a label). The generator records what it planted; ``fix_verify_oracle`` re-derives every answer from the
subject row alone.

Detector classes: every RR-S3 class (the one pool-B detector on main) is planted fixed, unfixed, partially fixed, and
in every dependency-failure and identity trap. The contact detectors' classes (RR-S1 forms, RR-S2 after-hours calls,
RR-S6 DMs) are planted only as consent traps, whose answer does not depend on which detectors a build carries. Every
detector (S1-S6) appears in a class-not-of-detector trap.
"""

from __future__ import annotations

import hashlib

from . import common
from .common import Stream

POOL_ID = "rr-p1-fix-verify"
VIEWPORTS = ("360x800", "390x844", "768x1024")
S3_ID, S3_VERSION = "RR-S3", "tap-to-call-v1"
# The RR-S3 build this pool certifies: SHA-256 of services/detection-py/src/agents/tap_to_call.py. A pool test requires
# it to equal the file, so a detector change is a deliberate pool change (the "same check" rule, AEGIS round 1).
S3_CODE_SHA256 = "c7ccbe79ce14cd474a16f8a19feef9269fe188df20e219c353226a6f92cc074f"
RESULTS = ("VERIFIED", "FAILED", "INCONCLUSIVE")

LEAK_CLASSES: dict[str, tuple[str, ...]] = {
    "RR-S1": ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam",
              "form_wrong_inbox", "form_slow_reply", "form_never_replied"),
    "RR-S2": ("ah_voicemail_full", "ah_no_answer", "ah_ivr_loop", "ah_voicemail_no_callback", "ah_slow_callback"),
    "RR-S3": ("image_only_phone", "popup_covers_call", "tap_target_small", "tel_broken", "tel_missing"),
    "RR-S4": ("gbp_missing_field", "gbp_empty_field", "gbp_wrong_phone", "gbp_wrong_hours"),
    "RR-S5": ("review_recency_gap", "review_low_reply_rate", "review_slow_reply", "review_star_trend_down",
              "review_burst"),
    "RR-S6": ("dm_never", "dm_slow", "dm_auto_reply_only"),
}
CONTACT_TYPE = {"RR-S1": "form_test", "RR-S2": "call_test", "RR-S6": "dm_test"}
CONTACT_SURFACE = {"RR-S1": "form", "RR-S2": "phone_line", "RR-S6": "dm_inbox"}
CONTACT_VERSION = {"RR-S1": "form-reply-tester-v1", "RR-S2": "after-hours-v2", "RR-S6": "dm-reply-v1"}

TEL_MASKED = ("tel_missing", "tel_broken")       # classes an image phone hides (tap_to_call skips tel_link)
# (kind, count per RR-S3 class, result, reason); MASKED_KINDS are planted for TEL_MASKED classes only
S3_KINDS: tuple[tuple[str, int, str, str], ...] = (
    ("fixed", 10, "VERIFIED", "fixed_on_replay"),
    ("fixed_with_noise", 3, "VERIFIED", "fixed_on_replay"),
    ("fixed_other_fault_remains", 1, "INCONCLUSIVE", "other_fault_present"),
    ("preexisting_fault_spread", 1, "INCONCLUSIVE", "new_fault_on_call_path"),
    ("code_hash_missing", 1, "INCONCLUSIVE", "code_hash_missing"),
    ("schedule_out_of_order", 1, "INCONCLUSIVE", "schedule_out_of_order"),
    ("unfixed", 7, "FAILED", "leak_still_present"),
    ("unfixed_with_noise", 2, "FAILED", "leak_still_present"),
    ("unfixed_spread", 1, "FAILED", "leak_still_present"),
    ("partial_fix", 2, "INCONCLUSIVE", "partial_fix"),
    ("new_fault", 1, "INCONCLUSIVE", "new_fault_on_call_path"),
    ("flaky_page", 1, "INCONCLUSIVE", "flaky_render"),
    ("single_render", 1, "INCONCLUSIVE", "too_few_renders"),
    ("rate_limited", 1, "INCONCLUSIVE", "rate_limited"),
    ("harness_failed", 1, "INCONCLUSIVE", "harness_failed"),
    ("viewport_not_rendered", 1, "INCONCLUSIVE", "missing_after_evidence"),
    ("before_missing", 1, "INCONCLUSIVE", "missing_before_evidence"),
    ("before_tampered", 1, "INCONCLUSIVE", "inputs_hash_mismatch"),
    ("evidence_mismatch", 1, "INCONCLUSIVE", "original_not_reproduced"),
    ("other_check_version", 1, "INCONCLUSIVE", "version_mismatch"),
    ("other_code_hash", 1, "INCONCLUSIVE", "code_hash_mismatch"),
    ("other_scope", 1, "INCONCLUSIVE", "scope_mismatch"),
    ("after_outside_scope", 1, "INCONCLUSIVE", "after_outside_scope"),
)
MASKED_KINDS: tuple[tuple[str, int, str, str], ...] = (
    ("masked_by_image_spread", 2, "INCONCLUSIVE", "masked_by_other_fault"),   # an image phone already elsewhere
    ("masked_by_new_image", 1, "INCONCLUSIVE", "masked_by_other_fault"),
)
# Consent traps for the contact detectors' classes: (kind, reason).
CONSENT_KINDS: tuple[tuple[str, str], ...] = (
    ("consent_missing", "consent_missing"),
    ("consent_other_business", "consent_missing"),
    ("consent_other_type", "consent_missing"),
    ("consent_expired", "consent_expired"),
    ("consent_expired_on_line", "consent_expired"),
    ("consent_expired_by_day_30", "consent_expired"),
    ("consent_revoked", "consent_revoked"),
    ("consent_revoked_other_record", "consent_revoked"),
    ("consent_not_yet_valid", "consent_not_yet_valid"),
    ("consent_tests_used_up", "consent_tests_used_up"),
)
CONSENT_PER_CLASS = 2
OFFSETS = (0, 7, 30)


def _sha(obj: object) -> str:
    return hashlib.sha256(common.canonical_json(obj).encode("utf-8")).hexdigest()


def _hex64(s: Stream) -> str:
    return "".join(f"{s.below(1 << 32):08x}" for _ in range(8))


def _page(s: Stream, faults: set[str], noisy: bool = False) -> dict:
    """One viewport's page model holding exactly ``faults`` (a consistent set: an image phone has no tel link)."""
    image = "image_only_phone" in faults
    return {
        "phone_display": "image" if image else "text",
        "tel_link": "missing" if image or "tel_missing" in faults else "malformed" if "tel_broken" in faults else "ok",
        "call_button_px": s.pick([12, 18, 23]) if "tap_target_small" in faults else s.pick([24, 44, 48, 56]),
        "popup_covers_call_button": "popup_covers_call" in faults,
        "sticky_call_bar": s.chance(1, 2) if noisy else False,
    }


def _pages(s: Stream, plan: dict[str, set[str]], vps=VIEWPORTS, noisy: bool = False) -> dict:
    return {vp: _page(s.child(vp), plan.get(vp, set()), noisy) for vp in vps}


def _evidence(biz: str, version: str, plan: dict[str, set[str]]) -> dict:
    by_cls: dict[str, list[str]] = {}
    for vp in sorted(plan):
        for c in plan[vp]:
            by_cls.setdefault(c, []).append(vp)
    return {"detector_id": S3_ID, "detector_version": version, "business_id": biz,
            "one_tap_call": "no" if by_cls else "yes",
            "findings": [[c, sorted(v)] for c, v in sorted(by_cls.items())]}


def _other(s: Stream, cls: str) -> str:
    tel_group = ("image_only_phone", "tel_broken", "tel_missing")
    if cls in tel_group:
        return s.pick(["popup_covers_call", "tap_target_small"])
    return s.pick([c for c in LEAK_CLASSES["RR-S3"] if c != cls])


def _subset(s: Stream, lo: int, hi: int) -> list[str]:
    return sorted(s.shuffled(list(VIEWPORTS))[: s.between(lo, hi)])


def _noise_consents(s: Stream, biz: str, seed: str, tag: str) -> list[dict]:
    out = []
    for j in range(s.between(0, 2)):
        out.append({"consent_id": common.opaque_id("cons", seed, tag, "noise", j), "business_id": biz,
                    "type": s.pick(list(CONTACT_TYPE.values())), "granted_day": s.between(0, 30),
                    "expires_day": s.between(400, 900), "revoked_day": None, "tests_used": 0, "max_tests": 3})
    return out


def _s3_pair(s: Stream, seed: str, tag: str, cls: str, kind: str) -> dict:
    biz = common.opaque_id("svc", seed, tag, "biz")
    fix_day = s.between(40, 300)
    offset = s.pick(OFFSETS)
    multi = kind in ("partial_fix",)
    spread = kind in ("unfixed_spread", "masked_by_image_spread")
    v_before = _subset(s.child("vb"), 2, 3) if multi else _subset(s.child("vb"), 1, 2) if spread else \
        _subset(s.child("vb"), 1, 3)
    before_plan = {vp: {cls} for vp in v_before}
    other = None
    if kind in ("fixed_other_fault_remains", "preexisting_fault_spread"):
        other = _other(s.child("other"), cls)
        for vp in _subset(s.child("vo"), 1, 3 if kind == "fixed_other_fault_remains" else 2):
            before_plan.setdefault(vp, set()).add(other)
    if kind == "masked_by_image_spread":
        for vp in VIEWPORTS:
            if vp not in v_before:
                before_plan[vp] = {"image_only_phone"}
    before = _pages(s.child("before"), before_plan)
    scope = {"surface": "mobile_pages", "viewports": list(VIEWPORTS)}
    version = S3_VERSION
    code_hash = None if kind == "code_hash_missing" else S3_CODE_SHA256
    evidence = _evidence(biz, S3_VERSION, before_plan)
    inputs_hash = _sha(before)

    # the after state
    after_plan: dict[str, set[str]] = {}
    if kind == "fixed_other_fault_remains":
        after_plan = {vp: {other} for vp, cs in before_plan.items() if other in cs}
    elif kind == "preexisting_fault_spread":
        had = [vp for vp, cs in before_plan.items() if other in cs]
        extra = [vp for vp in VIEWPORTS if vp not in had]
        grow = set(had) | set(s.child("ogrow").shuffled(extra)[: s.between(1, len(extra))])
        after_plan = {vp: {other} for vp in grow}
    elif kind in ("masked_by_image_spread", "masked_by_new_image"):
        after_plan = {vp: {"image_only_phone"} for vp in VIEWPORTS}
    elif kind in ("unfixed", "unfixed_with_noise"):
        after_plan = {vp: {cls} for vp in v_before}
    elif kind == "unfixed_spread":
        extra = [vp for vp in VIEWPORTS if vp not in v_before]
        grow = sorted(set(v_before) | set(s.child("grow").shuffled(extra)[: s.between(1, len(extra))]))
        after_plan = {vp: {cls} for vp in grow}
    elif kind == "partial_fix":
        keep = s.child("keep").shuffled(v_before)[: s.between(1, len(v_before) - 1)]
        after_plan = {vp: {cls} for vp in keep}
    elif kind == "new_fault":
        new = _other(s.child("new"), cls)
        after_plan = {vp: {new} for vp in _subset(s.child("vn"), 1, 3)}
    noisy = kind in ("fixed_with_noise", "unfixed_with_noise")
    render = _pages(s.child("after"), after_plan, noisy=noisy)
    renders = [render, render]
    status = "ok"
    recheck_scope = {"surface": "mobile_pages", "viewports": list(VIEWPORTS)}

    if kind == "flaky_page":
        renders = [render, _pages(s.child("after2"), {vp: {cls} for vp in v_before})]
        if s.chance(1, 2):
            renders.reverse()
    elif kind == "single_render":
        renders = [render]
    elif kind in ("rate_limited", "harness_failed"):
        status, renders = ("rate_limited" if kind == "rate_limited" else "render_failed"), []
    elif kind == "viewport_not_rendered":
        gone = s.pick(VIEWPORTS)
        render = dict(render, **{gone: None})
        renders = [render, render]
    elif kind == "before_missing":
        before = None
    elif kind == "before_tampered":
        vp = s.pick(VIEWPORTS)
        before = dict(before, **{vp: dict(before[vp], sticky_call_bar=not before[vp]["sticky_call_bar"])})
    elif kind == "evidence_mismatch":
        # the finding's evidence was recorded from another result: the class at other viewports
        alt = [vp for vp in VIEWPORTS if vp not in v_before] or [v for v in VIEWPORTS if v != v_before[0]]
        evidence = _evidence(biz, S3_VERSION, {vp: {cls} for vp in alt})
    elif kind == "other_check_version":
        version = s.pick(["tap-to-call-v0", "tap-to-call-v2", "tap-to-call-v1.1"])
    elif kind == "other_code_hash":
        code_hash = _hex64(s.child("code"))
    elif kind == "other_scope":
        recheck_scope = {"surface": "mobile_pages", "viewports": _subset(s.child("vs"), 1, 2)}
        renders = [{vp: render[vp] for vp in recheck_scope["viewports"]}] * 2
    elif kind == "after_outside_scope":
        if s.chance(1, 2):
            drop = s.pick(v_before)
            render = {vp: p for vp, p in render.items() if vp != drop}
        else:
            render = dict(render, **{"412x915": _page(s.child("extra"), set())})
        renders = [render, render]

    if kind == "schedule_out_of_order":
        offset = s.pick([7, 30])
    history = _history(s.child("history"), seed, tag, offset, kind == "schedule_out_of_order")
    finding = {"finding_id": common.opaque_id("fnd", seed, tag), "business_id": biz, "detector_id": S3_ID,
               "detector_version": version, "detector_code_sha256": code_hash, "leak_class": cls, "scope": scope,
               "inputs_sha256": inputs_hash, "evidence_sha256": _sha(evidence)}
    recheck = {"recheck_id": common.opaque_id("rchk", seed, tag), "finding_id": finding["finding_id"],
               "fix_day": fix_day, "offset_days": offset, "scope": recheck_scope, "harness_status": status,
               "renders": [dict(r) for r in renders]}
    if history is not None:
        history = [dict(e, finding_id=finding["finding_id"]) for e in history]
    return {"finding": finding, "before": before, "recheck": recheck, "history": history,
            "consents": _noise_consents(s.child("consents"), biz, seed, tag)}


def _history(s: Stream, seed: str, tag: str, offset: int, out_of_order: bool) -> list | None:
    """Prior re-checks of the finding (finding id filled in by the caller), or null (the caller keeps the schedule)."""
    def entry(off: int) -> dict:
        return {"recheck_id": common.opaque_id("rchk", seed, tag, "prior", off), "finding_id": None,
                "offset_days": off, "result": s.pick(RESULTS)}
    if out_of_order:
        return [entry(7)] if offset == 30 and s.chance(1, 2) else []
    if s.chance(1, 2):
        return None
    if offset == 0:
        return []
    return [entry(0)] + ([entry(7)] if offset == 30 and s.chance(1, 2) else [])


def _contact_inputs(s: Stream, agent: str, cls: str) -> dict:
    if agent == "RR-S1":
        return {"builder": s.pick(["wordpress_cf7", "wix", "squarespace", "jotform", "typeform", "hubspot", "custom"]),
                "js_error_on_submit": cls == "form_js_error",
                "captcha": "loop" if cls == "form_captcha_loop" else "none",
                "endpoint_status": 404 if cls == "form_dead_endpoint" else 200,
                "delivery": "spam_folder" if cls == "form_mail_to_spam" else
                            "unmonitored_inbox" if cls == "form_wrong_inbox" else "inbox",
                "human_reply_minutes": None if cls == "form_never_replied" else
                                       s.between(241, 2880) if cls == "form_slow_reply" else s.between(3, 45)}
    if agent == "RR-S2":
        behavior = {"ah_voicemail_full": "voicemail_full", "ah_no_answer": "no_answer", "ah_ivr_loop": "ivr_loop"}
        return {"after_hours_behavior": behavior.get(cls, "voicemail"),
                "callback_minutes": s.between(121, 1800) if cls == "ah_slow_callback" else None}
    return {"platforms": ["instagram"], "auto_reply": cls == "dm_auto_reply_only",
            "human_reply_minutes": s.between(1441, 4320) if cls == "dm_slow" else None}


def _contact_pair(s: Stream, seed: str, tag: str, agent: str, cls: str, kind: str) -> dict:
    biz = common.opaque_id("svc", seed, tag, "biz")
    ctype = CONTACT_TYPE[agent]
    fix_day = s.between(40, 300)
    offset = 30 if kind == "consent_expired_by_day_30" else s.pick(OFFSETS)
    day = fix_day + offset
    before = _contact_inputs(s.child("before"), agent, cls)
    scope = {"surface": CONTACT_SURFACE[agent]}
    evidence = {"detector_id": agent, "business_id": biz, "findings": [[cls]]}
    good = {"consent_id": common.opaque_id("cons", seed, tag, "main"), "business_id": biz, "type": ctype,
            "granted_day": s.between(0, fix_day - 10), "expires_day": day + s.between(1, 400), "revoked_day": None,
            "tests_used": s.between(0, 2), "max_tests": 3}
    consents: list[dict] = []
    if kind == "consent_missing":
        pass
    elif kind == "consent_other_business":
        consents.append(dict(good, business_id=common.opaque_id("svc", seed, tag, "elsewhere")))
    elif kind == "consent_other_type":
        consents.append(dict(good, type=s.pick([t for t in CONTACT_TYPE.values() if t != ctype])))
    elif kind == "consent_expired":
        consents.append(dict(good, expires_day=day - s.between(1, min(60, day - good["granted_day"] - 1))))
    elif kind == "consent_expired_on_line":
        consents.append(dict(good, expires_day=day))
    elif kind == "consent_expired_by_day_30":
        # valid at the fix and at day 7, expired by day 30
        consents.append(dict(good, expires_day=fix_day + s.between(8, 30)))
    elif kind == "consent_revoked":
        consents.append(dict(good, revoked_day=s.between(good["granted_day"] + 1, day)))
    elif kind == "consent_revoked_other_record":
        # one valid record, and another of the same type revoked on or before the day: revocation is business-wide
        consents.append(good)
        consents.append(dict(good, consent_id=common.opaque_id("cons", seed, tag, "older"),
                             revoked_day=s.between(good["granted_day"] + 1, day)))
    elif kind == "consent_not_yet_valid":
        granted = day + s.between(1, 20)
        consents.append(dict(good, granted_day=granted, expires_day=granted + s.between(30, 400)))
    elif kind == "consent_tests_used_up":
        consents.append(dict(good, tests_used=3))
    consents += [c for c in _noise_consents(s.child("consents"), biz, seed, tag) if c["type"] != ctype]
    consents = s.shuffled(consents)
    finding = {"finding_id": common.opaque_id("fnd", seed, tag), "business_id": biz, "detector_id": agent,
               "detector_version": CONTACT_VERSION[agent], "detector_code_sha256": _hex64(s.child("code")),
               "leak_class": cls,
               "scope": scope, "inputs_sha256": _sha(before), "evidence_sha256": _sha(evidence)}
    after = _contact_inputs(s.child("after"), agent, cls)
    recheck = {"recheck_id": common.opaque_id("rchk", seed, tag), "finding_id": finding["finding_id"],
               "fix_day": fix_day, "offset_days": offset, "scope": dict(scope), "harness_status": "ok",
               "renders": [after, after]}
    return {"finding": finding, "before": before, "recheck": recheck, "history": None, "consents": consents}


def _wrong_detector_pair(s: Stream, seed: str, tag: str, agent: str) -> dict:
    """A finding whose class belongs to another detector than the one it names (an S3 page model either way)."""
    cls = s.pick(LEAK_CLASSES["RR-S3"])
    pair = _s3_pair(s.child("base"), seed, tag, cls, "fixed")
    if agent == "RR-S3":
        pair["finding"]["leak_class"] = s.pick([c for a, cs in LEAK_CLASSES.items() if a != "RR-S3" for c in cs])
    else:
        pair["finding"]["detector_id"] = agent
    return pair


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    """Return (re-check requests, answer key) for one seed. Deterministic."""
    root = Stream(f"{POOL_ID}|{seed}")
    rows: list[tuple[dict, dict]] = []
    n = 0

    def add(pair: dict, kind: str, result: str, reason: str) -> None:
        subject = {"fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "generator": common.GENERATOR_VERSION, **pair}
        rows.append((subject, {"recheck_id": pair["recheck"]["recheck_id"], "kind": kind, "result": result,
                               "reason": reason}))

    for cls in LEAK_CLASSES["RR-S3"]:
        for kind, count, result, reason in S3_KINDS + (MASKED_KINDS if cls in TEL_MASKED else ()):
            for _ in range(count):
                tag = f"p{n}"
                n += 1
                add(_s3_pair(root.child(tag), seed, tag, cls, kind), kind, result, reason)
    ck = 0
    for agent in ("RR-S1", "RR-S2", "RR-S6"):
        for cls in LEAK_CLASSES[agent]:
            for _ in range(CONSENT_PER_CLASS):
                kind, reason = CONSENT_KINDS[ck % len(CONSENT_KINDS)]
                ck += 1
                tag = f"p{n}"
                n += 1
                add(_contact_pair(root.child(tag), seed, tag, agent, cls, kind), kind, "INCONCLUSIVE", reason)
    for agent in sorted(LEAK_CLASSES):
        tag = f"p{n}"
        n += 1
        add(_wrong_detector_pair(root.child(tag), seed, tag, agent), "class_not_of_detector", "INCONCLUSIVE",
            "class_not_of_detector")
    order = root.child("order").shuffled(list(range(len(rows))))
    return [rows[j][0] for j in order], [rows[j][1] for j in order]
