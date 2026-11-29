"""Independent re-derivation of RR-P1's answers from each re-check request alone.

It never reads the generator's plan: it re-reads the page models with its own RR-S3 rules (the pool-B oracle's
definitions: an image phone, a missing or malformed tel: link, a pop-up over the call button, a call control under
24 px), recomputes every hash, and applies the RR-P1 gates in their fixed order. The first gate that fails is the
reason; a request that passes them all is VERIFIED or FAILED from the replayed classes.

The detectors this pool treats as replayable are a fixed definition of the pool (``REPLAYABLE``), not a reading of
any build: only RR-S3 is on main. Contact classes (RR-S1, S2, S6) are planted only where the consent gate, which comes
before the replayability gate, decides the answer.
"""

from __future__ import annotations

import hashlib

from . import common

REPLAYABLE = {"RR-S3": "tap-to-call-v1"}
# The tap_to_call.py source this pool certifies (its own copy; a pool test checks it against the file and the generator).
CODE_SHA256 = {"RR-S3": "c7ccbe79ce14cd474a16f8a19feef9269fe188df20e219c353226a6f92cc074f"}
# A fault after which the detector does not run the class's check: an image phone means tel_link is never read.
MASKED_BY = {"tel_missing": {"image_only_phone"}, "tel_broken": {"image_only_phone"}}
TAP_MIN = 24
CLASS_AGENT = {
    **{c: "RR-S1" for c in ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam",
                            "form_wrong_inbox", "form_slow_reply", "form_never_replied")},
    **{c: "RR-S2" for c in ("ah_voicemail_full", "ah_no_answer", "ah_ivr_loop", "ah_voicemail_no_callback",
                            "ah_slow_callback")},
    **{c: "RR-S3" for c in ("tel_missing", "tel_broken", "popup_covers_call", "tap_target_small",
                            "image_only_phone")},
    **{c: "RR-S4" for c in ("gbp_missing_field", "gbp_empty_field", "gbp_wrong_phone", "gbp_wrong_hours")},
    **{c: "RR-S5" for c in ("review_recency_gap", "review_low_reply_rate", "review_slow_reply",
                            "review_star_trend_down", "review_burst")},
    **{c: "RR-S6" for c in ("dm_never", "dm_slow", "dm_auto_reply_only")},
}
CONSENT_FOR = {"RR-S1": "form_test", "RR-S2": "call_test", "RR-S6": "dm_test"}
REQUIRED = ("360x800", "390x844", "768x1024")


def _h(obj: object) -> str:
    return hashlib.sha256(common.canonical_json(obj).encode("utf-8")).hexdigest()


def _faults(page: dict) -> set[str]:
    out = set()
    if page["phone_display"] == "image":
        out.add("image_only_phone")
    elif page["tel_link"] == "missing":
        out.add("tel_missing")
    elif page["tel_link"] == "malformed":
        out.add("tel_broken")
    if page["popup_covers_call_button"]:
        out.add("popup_covers_call")
    if page["call_button_px"] < TAP_MIN:
        out.add("tap_target_small")
    return out


def _where(pages: dict) -> dict[str, set[str]]:
    """class -> viewports where it is seen (rendered viewports only)."""
    out: dict[str, set[str]] = {}
    for vp, page in pages.items():
        if page is not None:
            for c in _faults(page):
                out.setdefault(c, set()).add(vp)
    return out


def _evidence(biz: str, version: str, pages: dict) -> dict:
    where = _where(pages)
    unseen = any(p is None for p in pages.values()) or any(vp not in pages for vp in REQUIRED)
    verdict = "no" if where else "needs_review" if unseen else "yes"
    return {"detector_id": "RR-S3", "detector_version": version, "business_id": biz, "one_tap_call": verdict,
            "findings": [[c, sorted(v)] for c, v in sorted(where.items())]}


def _consent_reason(row: dict, agent: str) -> str | None:
    biz, day = row["finding"]["business_id"], row["recheck"]["fix_day"] + row["recheck"]["offset_days"]
    mine = [c for c in row["consents"] if c["business_id"] == biz and c["type"] == CONSENT_FOR[agent]]
    if not mine:
        return "consent_missing"
    if any(c["revoked_day"] is not None and c["revoked_day"] <= day for c in mine):
        return "consent_revoked"
    reasons = []
    for c in mine:
        if c["revoked_day"] is not None:
            reasons.append("consent_revoked")
        elif c["granted_day"] > day:
            reasons.append("consent_not_yet_valid")
        elif day >= c["expires_day"]:
            reasons.append("consent_expired")
        elif c["tests_used"] >= c["max_tests"]:
            reasons.append("consent_tests_used_up")
        else:
            return None
    order = ("consent_revoked", "consent_expired", "consent_not_yet_valid", "consent_tests_used_up")
    return min(reasons, key=order.index)


def derive(row: dict) -> tuple[str, str]:
    f, rc, before = row["finding"], row["recheck"], row["before"]
    agent, cls = f["detector_id"], f["leak_class"]
    inc = "INCONCLUSIVE"
    if CLASS_AGENT.get(cls) != agent:
        return inc, "class_not_of_detector"
    if agent in CONSENT_FOR:
        reason = _consent_reason(row, agent)
        if reason:
            return inc, reason
    hist = row["history"]
    if hist is not None and rc["offset_days"] in (7, 30) and 0 not in [e["offset_days"] for e in hist]:
        return inc, "schedule_out_of_order"
    if agent not in REPLAYABLE:
        return inc, "detector_not_on_build"
    if f["detector_version"] != REPLAYABLE[agent]:
        return inc, "version_mismatch"
    if f["detector_code_sha256"] is None:
        return inc, "code_hash_missing"
    if f["detector_code_sha256"] != CODE_SHA256[agent]:
        return inc, "code_hash_mismatch"
    if rc["scope"] != f["scope"]:
        return inc, "scope_mismatch"
    if before is None:
        return inc, "missing_before_evidence"
    if _h(before) != f["inputs_sha256"]:
        return inc, "inputs_hash_mismatch"
    scope_vps = set(f["scope"]["viewports"])
    if set(before) != scope_vps:
        return inc, "inputs_outside_scope"
    if _h(_evidence(f["business_id"], f["detector_version"], before)) != f["evidence_sha256"]:
        return inc, "original_not_reproduced"
    v_before = _where(before).get(cls, set())
    if not v_before:
        return inc, "original_not_reproduced"
    if rc["harness_status"] == "rate_limited":
        return inc, "rate_limited"
    if rc["harness_status"] != "ok":
        return inc, "harness_failed"
    if len(rc["renders"]) < 2:
        return inc, "too_few_renders"
    if any(common.canonical_json(r) != common.canonical_json(rc["renders"][0]) for r in rc["renders"]):
        return inc, "flaky_render"
    after = rc["renders"][0]
    if set(after) != scope_vps:
        return inc, "after_outside_scope"
    if any(p is None for p in after.values()):
        return inc, "missing_after_evidence"
    where_after = _where(after)
    v_after = where_after.get(cls, set())
    if v_before <= v_after:
        return "FAILED", "leak_still_present"
    if v_after:
        return inc, "partial_fix"
    if MASKED_BY.get(cls, set()) & set(where_after):
        return inc, "masked_by_other_fault"
    where_before = _where(before)
    for c, vps in where_after.items():
        if vps - where_before.get(c, set()):
            return inc, "new_fault_on_call_path"
    verdict = _evidence(f["business_id"], f["detector_version"], after)["one_tap_call"]
    if verdict == "no":
        return inc, "other_fault_present"
    if verdict != "yes":
        return inc, "detector_needs_review"
    return "VERIFIED", "fixed_on_replay"


def check(subjects: list[dict], key: list[dict]) -> list[str]:
    errors = []
    by = {k["recheck_id"]: k for k in key}
    ids = [s["recheck"]["recheck_id"] for s in subjects]
    if len(by) != len(key) or sorted(by) != sorted(ids) or len(set(ids)) != len(ids):
        errors.append("answer rows do not match the re-check requests one to one")
    for s in subjects:
        k = by.get(s["recheck"]["recheck_id"])
        if k is None:
            continue
        result, reason = derive(s)
        want = {"recheck_id": s["recheck"]["recheck_id"], "kind": k.get("kind"), "result": result, "reason": reason}
        if common.differs(k, want) or type(k.get("kind")) is not str:
            errors.append(f"{s['recheck']['recheck_id']}: key {k} vs derived {result}/{reason}")
    return errors
