"""
Agent: RR-P1 fix verifier (re-check) (Wave 2 spec v0.1, service-business detection).
Single job: after a client fixes a leak, re-run the EXACT detector check that found it and record VERIFIED, FAILED or
INCONCLUSIVE, with the before/after evidence pair.

Inverted default. VERIFIED is given only when every gate below passes: the replayed check is the same check that
found the leak, the stored before-inputs reproduce the recorded evidence, the harness gave two or more identical
renders of exactly the same scope, and the replayed detector no longer finds the class anywhere. Any doubt gives
INCONCLUSIVE with one reason (the first gate that fails), never VERIFIED.

At MVP this is a deterministic evaluator: no network, no clock (the fix day and the re-check offset are inputs), no
randomness, standard library only plus the real detectors in this package. It does not reimplement a detector: the
replay calls the detector module's own ``detect``. The detectors it can replay are those in ``REPLAYABLE``; on this
build that is only RR-S3 (``agents.tap_to_call``), the one pool-B detector on main. A finding from any other detector
gets INCONCLUSIVE ``detector_not_on_build`` (after the consent gate).

Gates, in this order (the first that fails is the reason):
1. ``class_not_of_detector``: the leak class is not one the named detector reports (pool-B class lists).
2. Consent, for the contact detectors only (RR-S1 form tests, RR-S2 after-hours calls, RR-S6 DMs): a consent record
   for this business and this test type must be valid on the re-check day (fix day + offset): not revoked (a record
   with any revocation day never authorises a re-check), granted on or before the day, the day strictly before
   ``expires_day``, and ``tests_used < max_tests``. With no valid record the reason is ``consent_missing`` (no record
   of this business and type), else the first of ``consent_revoked``, ``consent_expired``, ``consent_not_yet_valid``,
   ``consent_tests_used_up`` that any record shows. This gate comes before any detector is run (the request is
   only validated before it), so a check without valid consent is never re-run.
3. ``detector_not_on_build``: the detector has no replay here.
4. ``version_mismatch``: the finding's detector version is not the replayed detector's ``AGENT_ID``.
5. ``code_hash_mismatch`` / ``code_hash_unavailable``: the finding carries a code hash and it is not the SHA-256 of
   the replayed detector's source file (read once at import), or that file could not be read.
6. ``scope_mismatch``: the re-check's scope is not exactly the finding's scope. On reaching this gate, a finding
   scope that is not well formed for the replayed detector raises ValueError (scopes are only JSON-checked before).
7. ``missing_before_evidence`` (no stored before-inputs), ``inputs_hash_mismatch`` (they do not hash to the finding's
   ``inputs_sha256``), ``inputs_outside_scope`` (they are not an object holding exactly the scope's viewports).
8. ``replay_refused_before`` (the detector refuses the stored inputs), ``original_not_reproduced`` (the replay's
   evidence does not hash to the finding's ``evidence_sha256``, or does not hold the class).
9. ``rate_limited`` / ``harness_failed``: the harness status is not ``ok``.
10. ``too_few_renders`` (fewer than 2), ``flaky_render`` (the renders differ).
11. ``after_outside_scope``: the render is not an object holding exactly the scope's viewports.
12. ``missing_after_evidence``: a viewport in the scope was not rendered.
13. ``replay_refused_after``: the detector refuses the render.
Then, with B the viewports where the replayed before-check finds the class and A those where the after-check does:
- FAILED ``leak_still_present`` when B is a subset of A (still everywhere it was);
- INCONCLUSIVE ``partial_fix`` when A is not empty (fixed at some viewports, not all);
- INCONCLUSIVE ``new_fault_on_call_path`` when the after-check finds a class the before-check did not;
- INCONCLUSIVE ``detector_needs_review`` when the detector's own verdict is ``needs_review``;
- otherwise VERIFIED ``fixed_on_replay``. Another class that was already in the before-check may remain.

Hashes are SHA-256 hex of the canonical JSON (sorted keys, no spaces, ``ensure_ascii=False``). The evidence hashed is
``{"detector_id", "detector_version", "business_id", "one_tap_call", "findings": [[class, sorted viewports], ...]}``
with findings sorted by class, built from the detector's report.

Input validation: malformed input raises ValueError and nothing else. Fields must be exactly the documented sets,
``type(x) is`` checks throughout (bool is not int, no str subclasses), strings printable ASCII only (so no Unicode
look-alike or invisible character can pass), sizes bounded. The caller's input is only read: the detector is handed a
deep copy.

Disclosed limits: only RR-S3 is replayable on this build (RR-S1, S2, S4, S5 and S6 findings are INCONCLUSIVE
``detector_not_on_build`` when they pass the gates before it); the time-of-day test window in a consent is the contact
detector's job, not checked here; the harness's renders are trusted as what the page showed, and two identical
renders can still both be wrong; the code hash is of the detector's own source file only, not of modules it imports.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from agents import tap_to_call as _s3

AGENT = "RR-P1"
AGENT_ID = "fix-verifier-v1"
OFFSETS = (0, 7, 30)
RESULTS = ("VERIFIED", "FAILED", "INCONCLUSIVE")
MIN_RENDERS, MAX_RENDERS = 2, 3
MAX_CONSENTS = 32
MAX_DAY = 100_000
MAX_TESTS = 1000
MAX_STR = 256
MAX_NODES = 4096
MAX_DEPTH = 8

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
CLASS_AGENT = {c: a for a, cs in LEAK_CLASSES.items() for c in cs}
CONTACT_TYPE = {"RR-S1": "form_test", "RR-S2": "call_test", "RR-S6": "dm_test"}
CONSENT_ORDER = ("consent_revoked", "consent_expired", "consent_not_yet_valid", "consent_tests_used_up")
HARNESS_STATUS = ("ok", "rate_limited", "render_failed")

FINDING_FIELDS = frozenset({"finding_id", "business_id", "detector_id", "detector_version", "detector_code_sha256",
                            "leak_class", "scope", "inputs_sha256", "evidence_sha256"})
RECHECK_FIELDS = frozenset({"recheck_id", "finding_id", "fix_day", "offset_days", "scope", "harness_status",
                            "renders"})
CONSENT_FIELDS = frozenset({"consent_id", "business_id", "type", "granted_day", "expires_day", "revoked_day",
                            "tests_used", "max_tests"})

_ID = {"finding_id": re.compile(r"fnd-[0-9a-f]{16}", re.ASCII), "recheck_id": re.compile(r"rchk-[0-9a-f]{16}", re.ASCII),
       "consent_id": re.compile(r"cons-[0-9a-f]{16}", re.ASCII),
       "business_id": re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)}
_HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_DETECTOR_ID = re.compile(r"RR-S[1-9]", re.ASCII)
_VERSION = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}", re.ASCII)


def _canonical(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _sha(obj: object) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


def _file_sha256(path: str) -> Optional[str]:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


@dataclass(frozen=True)
class _Replay:
    """One replayable detector: its version, its source hash and the adapter that runs its own ``detect``."""
    version: str
    code_sha256: Optional[str]
    check_scope: Callable[[object], None]                  # raises ValueError on a malformed scope
    inputs_viewports: Callable[[dict, object], bool]       # do these inputs hold exactly the scope?
    run: Callable[[str, object], tuple]                    # -> (evidence dict, {class: set of viewports}, verdict)


def _s3_scope(scope: object) -> None:
    if type(scope) is not dict or set(scope) != {"surface", "viewports"}:
        raise ValueError("an RR-S3 scope is exactly {surface, viewports}")
    if type(scope["surface"]) is not str or scope["surface"] != "mobile_pages":
        raise ValueError("an RR-S3 scope's surface is 'mobile_pages'")
    vps = scope["viewports"]
    if type(vps) is not list or not 1 <= len(vps) <= _s3.MAX_VIEWPORTS:
        raise ValueError("an RR-S3 scope lists 1 to 8 viewports")
    for vp in vps:
        if type(vp) is not str or not re.fullmatch(r"[1-9][0-9]{1,4}x[1-9][0-9]{1,4}", vp, re.ASCII):
            raise ValueError("every scope viewport is <width>x<height> in ASCII digits")
    if vps != sorted(set(vps)):
        raise ValueError("scope viewports are sorted and unique")


def _s3_in_scope(scope: dict, pages: object) -> bool:
    return type(pages) is dict and set(pages) == set(scope["viewports"])


def _s3_run(business_id: str, pages: object) -> tuple:
    report = _s3.detect(copy.deepcopy(pages), business_id=business_id)
    where = {f.cls: set(f.viewports) for f in report.findings}
    evidence = {"detector_id": "RR-S3", "detector_version": report.agent_id, "business_id": business_id,
                "one_tap_call": report.one_tap_call,
                "findings": [[c, sorted(v)] for c, v in sorted(where.items())]}
    return evidence, where, report.one_tap_call


REPLAYABLE: dict[str, _Replay] = {
    "RR-S3": _Replay(_s3.AGENT_ID, _file_sha256(_s3.__file__), _s3_scope, _s3_in_scope, _s3_run),
}


@dataclass(frozen=True)
class VerifyRecord:
    recheck_id: str
    finding_id: str
    business_id: str
    detector_id: str
    detector_version: str                   # the finding's
    replayed_version: Optional[str]         # the replayed detector's AGENT_ID (None when not replayable here)
    replayed_code_sha256: Optional[str]
    leak_class: str
    fix_day: int
    offset_days: int
    recheck_day: int
    result: str                             # one of RESULTS
    reason: str
    consent_id: Optional[str]               # the consent record that authorised a contact re-check
    before_inputs_sha256: Optional[str]
    before_evidence_sha256: Optional[str]
    after_inputs_sha256: Optional[str]
    after_evidence_sha256: Optional[str]
    replays_run: int                        # detector runs made (0 when a gate stopped the re-check first)
    agent_id: str = AGENT_ID
    external_calls: int = 0                 # cost per run: no network, no LLM


# ---------------------------------------------------------------- validation
def _text(value: object, name: str, pattern: Optional[re.Pattern] = None) -> str:
    if type(value) is not str or not value or len(value) > MAX_STR:
        raise ValueError(f"{name} must be text of 1 to {MAX_STR} characters")
    if pattern is not None and not pattern.fullmatch(value):
        raise ValueError(f"{name} has the wrong form")
    return value


def _int(value: object, name: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be an int from {lo} to {hi}")
    return value


def _fields(obj: object, fields: frozenset, name: str) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{name} must be an object")
    for k in obj:
        if type(k) is not str:
            raise ValueError(f"{name}: every field name must be text")
    if set(obj) != fields:
        raise ValueError(f"{name} must hold exactly the fields {sorted(fields)}")
    return obj


def _json(value: object, name: str) -> None:
    """A bounded JSON value: objects with printable-ASCII text keys, lists, printable-ASCII text, ints, bools, null."""
    budget = [MAX_NODES]

    def walk(x: object, depth: int) -> None:
        budget[0] -= 1
        if budget[0] < 0 or depth > MAX_DEPTH:
            raise ValueError(f"{name} is too large or too deep")
        if x is None or type(x) is bool:
            return
        if type(x) is int:
            if not -10 ** 9 <= x <= 10 ** 9:
                raise ValueError(f"{name}: number out of range")
            return
        if type(x) is str:
            if len(x) > MAX_STR or not all(" " <= ch <= "~" for ch in x):
                raise ValueError(f"{name}: text must be printable ASCII of at most {MAX_STR} characters")
            return
        if type(x) is list:
            for v in x:
                walk(v, depth + 1)
            return
        if type(x) is dict:
            for k, v in x.items():
                walk(k if type(k) is str else object(), depth + 1)
                walk(v, depth + 1)
            return
        raise ValueError(f"{name} holds a value that is not JSON (floats are refused)")

    walk(value, 0)


def _finding(f: object) -> dict:
    f = _fields(f, FINDING_FIELDS, "finding")
    _text(f["finding_id"], "finding_id", _ID["finding_id"])
    _text(f["business_id"], "business_id", _ID["business_id"])
    _text(f["detector_id"], "detector_id", _DETECTOR_ID)
    _text(f["detector_version"], "detector_version", _VERSION)
    if f["detector_code_sha256"] is not None:
        _text(f["detector_code_sha256"], "detector_code_sha256", _HEX64)
    if type(f["leak_class"]) is not str or f["leak_class"] not in CLASS_AGENT:
        raise ValueError("leak_class must be exactly one of the RR-S leak classes")
    _json(f["scope"], "finding scope")
    if type(f["scope"]) is not dict:
        raise ValueError("finding scope must be an object")
    _text(f["inputs_sha256"], "inputs_sha256", _HEX64)
    _text(f["evidence_sha256"], "evidence_sha256", _HEX64)
    return f


def _recheck(r: object, finding_id: str) -> dict:
    r = _fields(r, RECHECK_FIELDS, "recheck")
    _text(r["recheck_id"], "recheck_id", _ID["recheck_id"])
    _text(r["finding_id"], "recheck finding_id", _ID["finding_id"])
    if r["finding_id"] != finding_id:
        raise ValueError("the re-check names another finding")
    _int(r["fix_day"], "fix_day", 0, MAX_DAY)
    if type(r["offset_days"]) is not int or r["offset_days"] not in OFFSETS:
        raise ValueError(f"offset_days must be one of {OFFSETS}")
    _json(r["scope"], "recheck scope")
    if type(r["scope"]) is not dict:
        raise ValueError("recheck scope must be an object")
    if type(r["harness_status"]) is not str or r["harness_status"] not in HARNESS_STATUS:
        raise ValueError(f"harness_status must be exactly one of {HARNESS_STATUS}")
    if type(r["renders"]) is not list or len(r["renders"]) > MAX_RENDERS:
        raise ValueError(f"renders must be a list of at most {MAX_RENDERS}")
    for x in r["renders"]:
        _json(x, "render")
    return r


def _consents(cs: object) -> list:
    if type(cs) is not list or len(cs) > MAX_CONSENTS:
        raise ValueError(f"consents must be a list of at most {MAX_CONSENTS}")
    ids = set()
    for c in cs:
        c = _fields(c, CONSENT_FIELDS, "consent")
        ids.add(_text(c["consent_id"], "consent_id", _ID["consent_id"]))
        _text(c["business_id"], "consent business_id", _ID["business_id"])
        if type(c["type"]) is not str or c["type"] not in CONTACT_TYPE.values():
            raise ValueError("consent type must be exactly one of form_test, call_test, dm_test")
        g = _int(c["granted_day"], "granted_day", 0, MAX_DAY)
        e = _int(c["expires_day"], "expires_day", 0, MAX_DAY)
        if e <= g:
            raise ValueError("a consent must expire after the day it was granted")
        if c["revoked_day"] is not None:
            _int(c["revoked_day"], "revoked_day", 0, MAX_DAY)
        _int(c["tests_used"], "tests_used", 0, MAX_TESTS)
        _int(c["max_tests"], "max_tests", 1, MAX_TESTS)
    if len(ids) != len(cs):
        raise ValueError("consent ids must be unique")
    return cs


def _consent_gate(consents: list, business_id: str, ctype: str, day: int) -> tuple[Optional[str], Optional[str]]:
    """(consent_id, None) for the first valid record by consent id, else (None, reason)."""
    mine = sorted((c for c in consents if c["business_id"] == business_id and c["type"] == ctype),
                  key=lambda c: c["consent_id"])
    if not mine:
        return None, "consent_missing"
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
            return c["consent_id"], None
    return None, min(reasons, key=CONSENT_ORDER.index)


# ---------------------------------------------------------------- the verifier
def verify(finding: dict, before: object, recheck: dict, consents: list) -> VerifyRecord:
    """Re-check one finding. Malformed input raises ValueError and nothing else."""
    try:
        return _verify(finding, before, recheck, consents)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the re-check request cannot be read") from exc


def _verify(finding: object, before: object, recheck: object, consents: object) -> VerifyRecord:
    f = _finding(finding)
    r = _recheck(recheck, f["finding_id"])
    cs = _consents(consents)
    if before is not None:
        _json(before, "before")
    agent, cls, biz = f["detector_id"], f["leak_class"], f["business_id"]
    day = r["fix_day"] + r["offset_days"]
    replay = REPLAYABLE.get(agent)
    rec = {"recheck_id": r["recheck_id"], "finding_id": f["finding_id"], "business_id": biz, "detector_id": agent,
           "detector_version": f["detector_version"], "replayed_version": replay.version if replay else None,
           "replayed_code_sha256": replay.code_sha256 if replay else None, "leak_class": cls,
           "fix_day": r["fix_day"], "offset_days": r["offset_days"], "recheck_day": day, "consent_id": None,
           "before_inputs_sha256": None, "before_evidence_sha256": None, "after_inputs_sha256": None,
           "after_evidence_sha256": None, "replays_run": 0}

    def done(result: str, reason: str) -> VerifyRecord:
        return VerifyRecord(result=result, reason=reason, **rec)

    def inconclusive(reason: str) -> VerifyRecord:
        return done("INCONCLUSIVE", reason)

    # 1-2: identity of the class, then consent before anything is read or replayed
    if CLASS_AGENT[cls] != agent:
        return inconclusive("class_not_of_detector")
    if agent in CONTACT_TYPE:
        consent_id, reason = _consent_gate(cs, biz, CONTACT_TYPE[agent], day)
        if reason:
            return inconclusive(reason)
        rec["consent_id"] = consent_id
    # 3-6: the same check
    if replay is None:
        return inconclusive("detector_not_on_build")
    if f["detector_version"] != replay.version:
        return inconclusive("version_mismatch")
    if f["detector_code_sha256"] is not None:
        if replay.code_sha256 is None:
            return inconclusive("code_hash_unavailable")
        if f["detector_code_sha256"] != replay.code_sha256:
            return inconclusive("code_hash_mismatch")
    replay.check_scope(f["scope"])
    if _canonical(r["scope"]) != _canonical(f["scope"]):
        return inconclusive("scope_mismatch")
    # 7-8: the stored before-inputs reproduce the recorded evidence
    if before is None:
        return inconclusive("missing_before_evidence")
    rec["before_inputs_sha256"] = _sha(before)
    if rec["before_inputs_sha256"] != f["inputs_sha256"]:
        return inconclusive("inputs_hash_mismatch")
    if not replay.inputs_viewports(f["scope"], before):
        return inconclusive("inputs_outside_scope")
    rec["replays_run"] += 1
    try:
        ev_before, where_before, _ = replay.run(biz, before)
    except ValueError:
        return inconclusive("replay_refused_before")
    rec["before_evidence_sha256"] = _sha(ev_before)
    v_before = where_before.get(cls, set())
    if rec["before_evidence_sha256"] != f["evidence_sha256"] or not v_before:
        return inconclusive("original_not_reproduced")
    # 9-13: a clean, stable read of the same scope now
    if r["harness_status"] == "rate_limited":
        return inconclusive("rate_limited")
    if r["harness_status"] != "ok":
        return inconclusive("harness_failed")
    renders = r["renders"]
    if len(renders) < MIN_RENDERS:
        return inconclusive("too_few_renders")
    if any(_canonical(x) != _canonical(renders[0]) for x in renders[1:]):
        return inconclusive("flaky_render")
    after = renders[0]
    rec["after_inputs_sha256"] = _sha(after)
    if not replay.inputs_viewports(f["scope"], after):
        return inconclusive("after_outside_scope")
    if any(v is None for v in after.values()):
        return inconclusive("missing_after_evidence")
    rec["replays_run"] += 1
    try:
        ev_after, where_after, verdict_after = replay.run(biz, after)
    except ValueError:
        return inconclusive("replay_refused_after")
    rec["after_evidence_sha256"] = _sha(ev_after)
    v_after = where_after.get(cls, set())
    if v_before <= v_after:
        return done("FAILED", "leak_still_present")
    if v_after:
        return inconclusive("partial_fix")
    if set(where_after) - set(where_before):
        return inconclusive("new_fault_on_call_path")
    if verdict_after == "needs_review":
        return inconclusive("detector_needs_review")
    return done("VERIFIED", "fixed_on_replay")
