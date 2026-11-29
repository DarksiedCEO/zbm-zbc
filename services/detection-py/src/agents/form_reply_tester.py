"""
Agent: RR-S1 Form-works and reply-time tester (MVP spec v0.1, service-business detection)
Single job: with the business's recorded consent, plan one tagged test lead per web form, then classify what the
test run observed: did the form submit, did the notification arrive in a watched inbox, and how fast did a human
reply. Deterministic, standard library only, pure functions: no network, no clock reads (``now`` and the business's
``local_time`` are inputs), no randomness. At MVP this module is the evaluator only; the harness that submits forms
and watches the ZBM test inbox and phone does not exist yet, and nothing here sends anything.

Two calls:
- ``plan_tests(business, now=, local_time=, tests_already_sent=)`` decides what to submit, or refuses.
- ``evaluate(business, plan, observations)`` classifies the observed test run for that plan.

Consent gate (the must-nevers; each is enforced in ``plan_tests`` and re-checked in ``evaluate``):
- No recorded consent, no test. The plan refuses (``consent_missing``) unless ``consent.form_test is True`` AND
  ``consent.recorded_at`` is an int strictly before ``now``; a record made at or after ``now`` refuses
  (``consent_recorded_after_start``). Outside the consented local window ``[start, end)`` the plan refuses
  (``outside_consent_window``).
- Never more than the agreed number. ``max_tests_per_type - tests_already_sent`` tests at most (``test_limit_reached``
  when none remain); one test per form; forms past the limit are listed in ``not_tested``.
- Never a real person's identity. Every field is filled from the fixed test persona below (a fictional name, an
  ``example.com`` address carrying the test's tag, a 555-01xx number); nothing in the input can set an identity. The
  message says it is a consented ZBM test and carries the tag, so it is never a fake lead. Only the form's listed
  visible fields that the persona can fill are filled; a form whose listed field is also named in ``hidden_fields``
  (a honeypot) is not submitted (``honeypot_ambiguous``), and ``honeypot_left_empty`` is derived from the filled
  fields against the listed honeypots and the persona's allowlist. Every step of a multi-step form is completed.
- ``evaluate`` never trusts the caller's plan objects. It requires ``type(plan) is TestPlan``, reduces the caller's
  plan to a canonical form of exact built-in types (every container and value checked with ``type(x) is``; nothing
  of the caller's is compared or called), rebuilds the plan from the business and the plan's own exact-typed
  inputs, refuses (ValueError) unless the two canonical forms are equal, and from then on uses ONLY the rebuilt
  plan's submissions. It also refuses any observation for a refused plan ("KILL"), any observation of a test the
  rebuilt plan does not hold, and (as a "KILL") any test submitted at or before ``consent.recorded_at``, before
  ``plan.now``, or outside the consented local window. The local time of a submission is ``local_time`` plus the
  seconds since ``now`` (no time-zone change is assumed between the two; a submission on a later local day is
  outside the window).
- The agreed count is enforced against the caller's ``tests_already_sent``: keeping the ledger of tests already sent
  is the harness's job, not this module's.

Classification of one observed test, in this order (the first that applies):
``form_js_error`` (a script error on submit) > ``form_captcha_loop`` (the captcha comes back after it is solved) >
HTTP 429 (``rate_limited``: a person checks, never a broken form) > any other 4xx/5xx (``form_dead_endpoint``) > a
status outside 2xx, 302 and 303 (``unexpected_status``: a person checks) > fewer steps completed than the form has
(``incomplete_submission``: a person checks) > notification in the spam folder (``form_mail_to_spam``) > delivered to
an inbox nobody watches (``form_wrong_inbox``) > no notification found (``delivery_not_found``: a person checks) >
first HUMAN reply more than 240 minutes (14,400 s) after submit (``form_slow_reply``; exactly 240 minutes is not slow)
> no human reply in a watch of at least 72 hours (``form_never_replied``; a shorter watch with no reply is
``watch_too_short``: a person checks). Auto-replies are recorded but never count as a human reply. A checkbox or
invisible captcha that passes, a multi-step form and a honeypot field are not faults.

Lead effect: the lost leads are the 30-day lead log's ``form`` rows whose outcome is not ``handled``. With exactly
one finding they are its effect; with more than one finding and any lost lead they cannot be split between forms,
so no finding carries an effect and a person checks (``lost_leads_split_between_forms``); with no finding, lost form
leads are surfaced for a person (``lost_form_leads_without_a_found_fault``). A refused plan reports no effect.

Inputs are exact: ``type(x) is dict / list / str / int / bool``; ids, pages, domains and field names are ASCII from
fixed patterns (so invisibles, look-alikes and other scripts are refused, never folded); every collection is bounded.
Malformed input raises ValueError and nothing else. The caller's input is never mutated.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Optional

AGENT = "RR-S1"
AGENT_ID = "form-reply-tester-v1"

FORM_BUILDERS = frozenset({"wordpress_cf7", "wix", "squarespace", "jotform", "typeform", "hubspot", "custom"})
CLASSES = ("form_js_error", "form_captcha_loop", "form_dead_endpoint", "form_mail_to_spam", "form_wrong_inbox",
           "form_slow_reply", "form_never_replied")
REFUSALS = ("consent_missing", "consent_recorded_after_start", "outside_consent_window", "test_limit_reached")
NEEDS_PERSON = ("no_forms_found", "unknown_builder", "unknown_field", "honeypot_ambiguous", "rate_limited", "unexpected_status",
                "incomplete_submission", "delivery_not_found", "watch_too_short", "lost_leads_split_between_forms",
                "lost_form_leads_without_a_found_fault")

SLOW_REPLY_SECONDS = 240 * 60          # a first human reply later than 4 hours is slow; exactly 4 hours is not
NEVER_WATCH_SECONDS = 72 * 3600        # "never replied" needs a watch of at least 72 hours
ACCEPTED_STATUS = frozenset(range(200, 300)) | {302, 303}
CAPTCHA = frozenset({"none", "passed", "loop"})
DELIVERY = frozenset({"inbox", "spam_folder", "unmonitored_inbox", "not_found"})
REPLY_CHANNELS = frozenset({"email", "sms", "call"})
LEAD_CHANNELS = frozenset({"form", "business_hours_call", "after_hours_call", "dm", "walk_in"})
LEAD_OUTCOMES = frozenset({"handled", "no_reply", "unanswered"})

# The fixed test persona: fictional, never a real person. The email carries the test's tag (filled per test).
TEST_NAME = "ZBM Form Test"
TEST_FIRST_NAME, TEST_LAST_NAME = "ZBM", "Form Test"
TEST_PHONE = "+12135550188"                         # fictional 555-01xx range
TEST_EMAIL_DOMAIN = "zbm-form-tests.example.com"   # reserved example domain
TEST_SUBJECT = "ZBM consented form test"
FILLABLE = frozenset({"name", "first_name", "last_name", "email", "phone", "message", "subject"})

MAX_FORMS, MAX_FIELDS, MAX_STEPS, MAX_LEADS, MAX_REPLIES = 20, 20, 10, 10_000, 100
MAX_TESTS_AGREED, MAX_SENT = 100, 1_000_000
T_MAX = 10 ** 12                                   # seconds; every instant is in [0, T_MAX]

_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_FIELD = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PAGE = re.compile(r"/[A-Za-z0-9._~/-]{0,255}")
_DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")

_BUSINESS_KEYS = frozenset({"business_id", "website", "consent", "lead_log"})
_WEBSITE_KEYS = frozenset({"domain", "forms"})
_FORM_KEYS = frozenset({"form_id", "page", "builder", "steps", "honeypot_field", "fields"})
_FORM_OPTIONAL = frozenset({"hidden_fields"})       # names of hidden inputs the crawl found (honeypots)
_CONSENT_REQUIRED = frozenset({"form_test", "window_local", "max_tests_per_type"})
_CONSENT_OPTIONAL = frozenset({"recorded_at", "call_test", "dm_test"})
_LEAD_KEYS = frozenset({"lead_id", "day", "channel", "outcome"})
_OBS_KEYS = frozenset({"test_id", "submitted_at", "steps_completed", "js_error", "captcha", "http_status", "delivery",
                       "replies", "watch_ended_at"})
_REPLY_KEYS = frozenset({"at", "channel", "human"})


# ------------------------------------------------------------------------------------------------ results
@dataclass(frozen=True)
class Submission:
    test_id: str                    # the tag: in the email address and the message, so replies can be matched
    form_id: str
    page: str
    steps: int                      # every step is completed
    fields: tuple                   # ((field, value), ...) in the form's order; only the form's listed fields
    honeypot_left_empty: bool       # derived: no filled field is a listed honeypot, all are persona-allowlisted
    sequence: int                   # the nth form test under this consent (tests_already_sent + 1, ...)


@dataclass(frozen=True)
class TestPlan:
    business_id: str
    now: int
    local_time: str
    tests_already_sent: int
    refusal: Optional[str]          # one of REFUSALS, or None
    submissions: tuple              # (Submission, ...); empty whenever refusal is set
    not_tested: tuple               # ((form_id, reason), ...) forms found but not submitted


@dataclass(frozen=True)
class Measurement:
    test_id: str
    form_id: str
    outcome: str                    # a class, "ok", or "needs_person"
    http_status: Optional[int]
    delivery: Optional[str]
    first_human_reply_seconds: Optional[int]
    first_human_reply_minutes: Optional[int]    # whole minutes, rounded down (error under one minute)
    reply_channel: Optional[str]
    first_auto_reply_seconds: Optional[int]


@dataclass(frozen=True)
class Finding:
    agent: str
    cls: str
    form_id: str
    test_id: str
    lost_lead_ids: Optional[tuple]  # None when the lost leads cannot be tied to this one finding
    evidence: str

    def as_key(self) -> dict:
        """The answer-key shape: agent, class, action, effect."""
        out = {"agent": self.agent, "class": self.cls, "action": "report"}
        if self.lost_lead_ids is not None:
            out["effect"] = {"lost_leads_30d": len(self.lost_lead_ids), "lead_ids": list(self.lost_lead_ids)}
        return out


@dataclass(frozen=True)
class Report:
    business_id: str
    refusal: Optional[str]
    tests_sent: int
    findings: tuple                 # (Finding, ...)
    measurements: tuple             # (Measurement, ...)
    needs_person: tuple             # ((form_id or "", reason), ...)

    def key_refusals(self) -> list:
        return [] if self.refusal is None else [{"agent": AGENT, "reason": self.refusal}]


# ------------------------------------------------------------------------------------------------ validation
def _fail(msg: str):
    raise ValueError(msg)


def _dict(x: object, what: str, required: frozenset, optional: frozenset = frozenset()) -> dict:
    if type(x) is not dict:
        _fail(f"{what} must be an object")
    for k in x:                     # iterating a dict calls no key method; checked before any hashing or comparing
        if type(k) is not str:
            _fail(f"{what} has a key that is not text")
    keys = set(x)
    if not required <= keys or not keys <= required | optional:
        _fail(f"{what} must have exactly the keys {sorted(required)} (optional {sorted(optional)})")
    return x


def _list(x: object, what: str, limit: int) -> list:
    if type(x) is not list:
        _fail(f"{what} must be a list")
    if len(x) > limit:
        _fail(f"{what} has more than {limit} entries")
    return x


def _int(x: object, what: str, lo: int, hi: int) -> int:
    if type(x) is not int or not lo <= x <= hi:
        _fail(f"{what} must be an integer in [{lo}, {hi}]")
    return x


def _bool(x: object, what: str) -> bool:
    if type(x) is not bool:
        _fail(f"{what} must be true or false")
    return x


def _match(x: object, pattern: re.Pattern, what: str) -> str:
    if type(x) is not str or not x.isascii() or not pattern.fullmatch(x):
        _fail(f"{what} is not in its fixed form")
    return x


def _minutes(x: object, what: str) -> int:
    m = _HHMM.fullmatch(x) if type(x) is str and x.isascii() else None
    if m is None:
        _fail(f"{what} must be HH:MM")
    return int(m.group(1)) * 60 + int(m.group(2))


@dataclass(frozen=True)
class _Form:
    form_id: str
    page: str
    builder: str
    steps: int
    fields: tuple
    hidden: tuple


@dataclass(frozen=True)
class _Business:
    business_id: str
    forms: tuple
    consent: Optional[dict]
    lost_form_leads: tuple


def _read_business(b: object) -> _Business:
    b = _dict(b, "business", _BUSINESS_KEYS)
    bid = _match(b["business_id"], _SLUG, "business_id")
    site = _dict(b["website"], "website", _WEBSITE_KEYS)
    _match(site["domain"], _DOMAIN, "website domain")
    forms, seen = [], set()
    for f in _list(site["forms"], "forms", MAX_FORMS):
        f = _dict(f, "form", _FORM_KEYS, _FORM_OPTIONAL)
        fid = _match(f["form_id"], _SLUG, "form_id")
        if fid in seen:
            _fail("form_id appears twice")
        seen.add(fid)
        if type(f["builder"]) is not str:
            _fail("builder must be text")
        honeypot = _bool(f["honeypot_field"], "honeypot_field")
        fields = [_match(x, _FIELD, "field name") for x in _list(f["fields"], "fields", MAX_FIELDS)]
        if not fields or len(set(fields)) != len(fields):
            _fail("a form's fields must be a non-empty list without repeats")
        hidden = [_match(x, _FIELD, "hidden field name")
                  for x in _list(f.get("hidden_fields", []), "hidden_fields", MAX_FIELDS)]
        if len(set(hidden)) != len(hidden) or (hidden and not honeypot):
            _fail("hidden_fields must not repeat, and need honeypot_field true")
        forms.append(_Form(fid, _match(f["page"], _PAGE, "page"), f["builder"],
                           _int(f["steps"], "steps", 1, MAX_STEPS), tuple(fields), tuple(hidden)))
    consent = b["consent"]
    if consent is not None:
        c = _dict(consent, "consent", _CONSENT_REQUIRED, _CONSENT_OPTIONAL)
        _bool(c["form_test"], "consent form_test")
        for k in ("call_test", "dm_test"):
            if k in c:
                _bool(c[k], f"consent {k}")
        win = _list(c["window_local"], "consent window_local", 2)
        if len(win) != 2:
            _fail("consent window_local must be [start, end]")
        start, end = _minutes(win[0], "window start"), _minutes(win[1], "window end")
        if start >= end:
            _fail("consent window must start before it ends")
        rec = c.get("recorded_at")
        if rec is not None:
            _int(rec, "consent recorded_at", 0, T_MAX)
        consent = {"form_test": c["form_test"], "start": start, "end": end, "recorded_at": rec,
                   "max": _int(c["max_tests_per_type"], "consent max_tests_per_type", 0, MAX_TESTS_AGREED)}
    lost, ids = [], set()
    for row in _list(b["lead_log"], "lead_log", MAX_LEADS):
        row = _dict(row, "lead", _LEAD_KEYS)
        lid = _match(row["lead_id"], _SLUG, "lead_id")
        if lid in ids:
            _fail("lead_id appears twice")
        ids.add(lid)
        _int(row["day"], "lead day", 1, 30)
        if type(row["channel"]) is not str or row["channel"] not in LEAD_CHANNELS:
            _fail("lead channel is not a known channel")
        if type(row["outcome"]) is not str or row["outcome"] not in LEAD_OUTCOMES:
            _fail("lead outcome is not a known outcome")
        if row["channel"] == "form" and row["outcome"] != "handled":
            lost.append(lid)
    return _Business(bid, tuple(sorted(forms, key=lambda f: f.form_id)), consent, tuple(sorted(lost)))


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError:
        raise
    except Exception as exc:        # anything else a hostile input provokes is still malformed input
        raise ValueError("the input cannot be read") from exc


# ------------------------------------------------------------------------------------------------ plan
def _tag(business_id: str, form_id: str, sequence: int) -> str:
    return "zbmt-" + hashlib.sha256(f"{business_id}|{form_id}|{sequence}".encode("ascii")).hexdigest()[:12]


def _value(field: str, tag: str) -> str:
    return {"name": TEST_NAME, "first_name": TEST_FIRST_NAME, "last_name": TEST_LAST_NAME,
            "email": f"form-test+{tag}@{TEST_EMAIL_DOMAIN}", "phone": TEST_PHONE,
            "subject": f"{TEST_SUBJECT} {tag}",
            "message": (f"This is a consented ZBM form test, reference {tag}. It is a test, not a customer. "
                        "Please reply as you would to a new enquiry; no booking is needed.")}[field]


def plan_tests(business: dict, *, now: int, local_time: str, tests_already_sent: int) -> TestPlan:
    """Decide which forms to submit, or refuse. Refusal always wins over everything else."""
    return _guard(_plan, business, now, local_time, tests_already_sent)


def _plan(business: object, now: object, local_time: object, sent: object) -> TestPlan:
    b = _read_business(business)
    now = _int(now, "now", 0, T_MAX)
    at = _minutes(local_time, "local_time")
    sent = _int(sent, "tests_already_sent", 0, MAX_SENT)

    def refuse(reason: str) -> TestPlan:
        return TestPlan(b.business_id, now, local_time, sent, reason, (), ())

    c = b.consent
    if c is None or c["form_test"] is not True or c["recorded_at"] is None:
        return refuse("consent_missing")
    if c["recorded_at"] >= now:
        return refuse("consent_recorded_after_start")
    if not c["start"] <= at < c["end"]:
        return refuse("outside_consent_window")
    remaining = c["max"] - sent
    if remaining <= 0:
        return refuse("test_limit_reached")
    subs, not_tested = [], []
    for f in b.forms:
        if f.builder not in FORM_BUILDERS:
            not_tested.append((f.form_id, "unknown_builder"))
        elif set(f.fields) & set(f.hidden):
            not_tested.append((f.form_id, "honeypot_ambiguous"))
        elif not set(f.fields) <= FILLABLE:
            not_tested.append((f.form_id, "unknown_field"))
        elif len(subs) >= remaining:
            not_tested.append((f.form_id, "test_limit_reached"))
        else:
            seq = sent + len(subs) + 1
            tag = _tag(b.business_id, f.form_id, seq)
            filled = tuple((x, _value(x, tag)) for x in f.fields)
            names = {x for x, _ in filled}
            left_empty = not (names & set(f.hidden)) and names <= FILLABLE
            if not left_empty:          # unreachable by the checks above; kept so a change cannot fill a honeypot
                _fail("internal: a submission would fill a honeypot or a non-persona field")
            subs.append(Submission(tag, f.form_id, f.page, f.steps, filled, left_empty, seq))
    return TestPlan(b.business_id, now, local_time, sent, None, tuple(subs), tuple(not_tested))


# ------------------------------------------------------------------------------------------------ evaluate
def evaluate(business: dict, plan: TestPlan, observations: list) -> Report:
    """Classify the observed test run for ``plan`` (one observation per planned submission)."""
    return _guard(_evaluate, business, plan, observations)


def _canon_plan(p: object) -> tuple:
    """The caller's plan as nested tuples of exact built-in values. Every container and value is checked with
    ``type(x) is`` before it is touched, so no method of a caller's subclass ever runs."""
    if type(p) is not TestPlan:
        _fail("plan must be a TestPlan made by plan_tests")

    def s(x):
        if type(x) is not str:
            _fail("plan holds a value that is not plain text")
        return x

    def i(x):
        if type(x) is not int:
            _fail("plan holds a value that is not a plain integer")
        return x

    def t(x):
        if type(x) is not tuple:
            _fail("plan holds a container that is not a plain tuple")
        return x

    def pair(x):
        x = t(x)
        if len(x) != 2:
            _fail("plan holds a malformed pair")
        return (s(x[0]), s(x[1]))

    def sub(x):
        if type(x) is not Submission:
            _fail("plan holds a submission that is not a Submission")
        if type(x.honeypot_left_empty) is not bool:
            _fail("plan holds a flag that is not true or false")
        return (s(x.test_id), s(x.form_id), s(x.page), i(x.steps), tuple(pair(f) for f in t(x.fields)),
                x.honeypot_left_empty, i(x.sequence))

    refusal = p.refusal
    if refusal is not None:
        s(refusal)
    return (s(p.business_id), i(p.now), s(p.local_time), i(p.tests_already_sent), refusal,
            tuple(sub(x) for x in t(p.submissions)), tuple(pair(x) for x in t(p.not_tested)))


def _consent_bounds(business: _Business, plan: TestPlan, t0: int) -> None:
    """Re-check every consent bound against the instant this test was actually submitted. A breach is a KILL."""
    c = business.consent
    if c is None or c["form_test"] is not True or c["recorded_at"] is None:
        _fail("KILL: a test was observed with no recorded consent")
    if t0 <= c["recorded_at"]:
        _fail("KILL: a test was submitted at or before the consent was recorded")
    if t0 < plan.now:
        _fail("KILL: a test was submitted before the plan allowed it")
    local = _minutes(plan.local_time, "local_time") * 60 + (t0 - plan.now)
    if not c["start"] * 60 <= local < c["end"] * 60:
        _fail("KILL: a test was submitted outside the consented local window")


def _read_observation(o: object, sub: Submission) -> dict:
    o = _dict(o, "observation", _OBS_KEYS)
    t0 = _int(o["submitted_at"], "submitted_at", 0, T_MAX)
    t1 = _int(o["watch_ended_at"], "watch_ended_at", t0, T_MAX)
    _int(o["steps_completed"], "steps_completed", 0, sub.steps)
    js = _bool(o["js_error"], "js_error")
    if type(o["captcha"]) is not str or o["captcha"] not in CAPTCHA:
        _fail("captcha must be none, passed or loop")
    blocked = js or o["captcha"] == "loop"
    status = o["http_status"]
    if blocked:
        if status is not None or o["delivery"] is not None:
            _fail("a submission that never left the page has no HTTP status and no delivery")
    else:
        _int(status, "http_status", 100, 599)
        if status in ACCEPTED_STATUS:
            if type(o["delivery"]) is not str or o["delivery"] not in DELIVERY:
                _fail("an accepted submission needs a delivery result")
        elif o["delivery"] is not None:
            _fail("a refused submission has no delivery")
    replies = []
    for r in _list(o["replies"], "replies", MAX_REPLIES):
        r = _dict(r, "reply", _REPLY_KEYS)
        at = _int(r["at"], "reply at", t0, t1)
        if type(r["channel"]) is not str or r["channel"] not in REPLY_CHANNELS:
            _fail("reply channel must be email, sms or call")
        replies.append((at, r["channel"], _bool(r["human"], "reply human")))
    return {"t0": t0, "t1": t1, "steps": o["steps_completed"], "js": js, "captcha": o["captcha"],
            "status": status, "delivery": o["delivery"], "replies": sorted(replies)}


def _classify(o: dict, sub: Submission) -> tuple:
    """(outcome kind, class or needs-person reason or None, evidence)."""
    if o["js"]:
        return "fault", "form_js_error", "a script error stopped the submit"
    if o["captcha"] == "loop":
        return "fault", "form_captcha_loop", "the captcha came back after it was solved"
    s = o["status"]
    if s == 429:
        return "person", "rate_limited", "the site rate-limited the test (HTTP 429); not judged a broken form"
    if 400 <= s <= 599:
        return "fault", "form_dead_endpoint", f"the form endpoint answered HTTP {s}"
    if s not in ACCEPTED_STATUS:
        return "person", "unexpected_status", f"HTTP {s} is not a known accepted answer"
    if o["steps"] < sub.steps:
        return "person", "incomplete_submission", f"{o['steps']} of {sub.steps} steps completed"
    d = o["delivery"]
    if d == "spam_folder":
        return "fault", "form_mail_to_spam", "the notification arrived in the spam folder"
    if d == "unmonitored_inbox":
        return "fault", "form_wrong_inbox", "the notification went to an inbox nobody watches"
    if d == "not_found":
        return "person", "delivery_not_found", "the form accepted the test but no notification was found"
    human = [r for r in o["replies"] if r[2]]
    if human:
        secs = human[0][0] - o["t0"]
        if secs > SLOW_REPLY_SECONDS:
            return "fault", "form_slow_reply", f"first human reply after {secs // 60} minutes ({secs} s)"
        return "ok", None, f"first human reply after {secs // 60} minutes ({secs} s)"
    watched = o["t1"] - o["t0"]
    if watched >= NEVER_WATCH_SECONDS:
        return "fault", "form_never_replied", f"no human reply in {watched // 3600} hours of watching"
    return "person", "watch_too_short", f"no human reply yet after {watched // 60} minutes; the watch ended early"


def _evaluate(business: object, caller_plan: object, observations: object) -> Report:
    given = _canon_plan(caller_plan)
    b = _read_business(business)
    plan = _plan(business, given[1], given[2], given[3])      # exact ints and str, checked by _canon_plan
    if _canon_plan(plan) != given:                              # plain tuples of plain values on both sides
        _fail("this plan was not made by this agent for this business")
    del caller_plan                                             # from here on only the rebuilt plan is used
    obs = _list(observations, "observations", MAX_FORMS)
    if plan.refusal is not None:
        if obs:
            _fail(f"KILL: a test was observed for a refused plan ({plan.refusal}); nothing is classified")
        return Report(b.business_id, plan.refusal, 0, (), (), ())
    by_tag = {s.test_id: s for s in plan.submissions}
    seen = set()
    for o in obs:
        tid = _dict(o, "observation", _OBS_KEYS)["test_id"]
        if type(tid) is not str or tid not in by_tag:
            _fail("an observation names a test this plan does not hold")
        if tid in seen:
            _fail("a test is observed twice")
        seen.add(tid)
    if seen != set(by_tag):
        _fail("every planned test needs exactly one observation")
    needs = [(f, r) for f, r in plan.not_tested]
    if not b.forms:
        needs.append(("", "no_forms_found"))
    faults, measurements = [], []
    for sub in plan.submissions:
        raw = next(o for o in obs if o["test_id"] == sub.test_id)
        o = _read_observation(raw, sub)
        _consent_bounds(b, plan, o["t0"])
        kind, what, evidence = _classify(o, sub)
        human = [r for r in o["replies"] if r[2]]
        auto = [r for r in o["replies"] if not r[2]]
        hs = human[0][0] - o["t0"] if human else None
        measurements.append(Measurement(sub.test_id, sub.form_id,
                                        what if kind == "fault" else "ok" if kind == "ok" else "needs_person",
                                        o["status"], o["delivery"], hs, None if hs is None else hs // 60,
                                        human[0][1] if human else None, auto[0][0] - o["t0"] if auto else None))
        if kind == "fault":
            faults.append((sub, what, evidence))
        elif kind == "person":
            needs.append((sub.form_id, what))
    lost = b.lost_form_leads
    if len(faults) > 1 and lost:   # with no lost leads every finding's effect is simply empty
        needs.append(("", "lost_leads_split_between_forms"))
    if not faults and lost:
        needs.append(("", "lost_form_leads_without_a_found_fault"))
    split = len(faults) > 1 and bool(lost)
    findings = tuple(Finding(AGENT, cls, sub.form_id, sub.test_id, None if split else lost, ev)
                     for sub, cls, ev in faults)
    return Report(b.business_id, None, len(obs), findings, tuple(measurements), tuple(needs))
