"""
Agent: RR-S3 tap-to-call / mobile usability (MVP spec v0.1, service-business detection).
Single job: say whether a mobile visitor can call the business in one tap at every viewport the harness rendered,
and name each fault that stops it.

At MVP the agent is the deterministic evaluator. It takes the harness's page model of the business's mobile pages
(one entry per viewport, as rendered by the harness) and returns a report. It performs no network I/O, reads no
clock, uses no randomness and imports only the standard library. It never contacts the business, so the RR-S
consent rule (form submits, calls, DMs) does not apply to it and it never refuses for missing consent.

Input, per viewport key ``"<width>x<height>"`` (ASCII digits, 2-5 each, no leading zero), either ``None`` (the
harness could not render that viewport) or a dict with exactly these keys:
- ``phone_display``: ``"text"`` or ``"image"``;
- ``tel_link``: ``"ok"``, ``"missing"`` or ``"malformed"``;
- ``call_button_px``: an int from 0 to 4096 (the call control's smaller side, in CSS px; bool is refused);
- ``popup_covers_call_button``: a bool;
- ``sticky_call_bar``: a bool.
Strings must be exactly these ASCII forms (``type(x) is str``). No Unicode normalisation is applied, so any other
spelling, including an NFKC-equivalent, a look-alike letter or an invisible character, is refused with ValueError.
A missing or extra key, a wrong type or an out-of-range number is refused with ValueError; nothing is guessed. The
caller's input is only read, never changed.

Rules, per rendered viewport (the faults are the pool-B RR-S3 classes):
- ``image_only_phone``: the number is shown as an image (whatever ``tel_link`` says);
- otherwise ``tel_missing`` when there is no tel: link, ``tel_broken`` when it is malformed;
- ``popup_covers_call``: a pop-up covers the call button;
- ``tap_target_small``: the call control is smaller than 24 CSS px (WCAG 2.2 SC 2.5.8 minimum; exactly 24 passes).
A sticky call bar is recorded as evidence and never changes a verdict: having one does not excuse a fault, and not
having one is not a fault.

Verdict for the business (``one_tap_call``):
- ``"no"`` when any viewport has a fault (a real fault always wins);
- otherwise ``"needs_review"`` when a required viewport (360x800, 390x844, 768x1024) is missing, or any viewport
  (required or extra) was not rendered:
  a person checks, the agent never says "yes" about a page it has not seen;
- otherwise ``"yes"``.
Extra viewports beyond the required three (at most 8 in all) are judged by the same rules.

Disclosed limits: booking buttons and message links are not in the pool's page model, so this version judges calling
only and says nothing about booking; the page model is the harness's reading of the rendered page, so a harness that
misreads a page misleads this agent; tap target size is judged on the one call control the model reports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

AGENT = "RR-S3"
AGENT_ID = "tap-to-call-v1"
REQUIRED_VIEWPORTS = ("360x800", "390x844", "768x1024")
TAP_TARGET_MIN_PX = 24          # WCAG 2.2 SC 2.5.8 target size (minimum); 24 exactly passes
MAX_VIEWPORTS = 8
MAX_PX = 4096
FAULTS = ("image_only_phone", "popup_covers_call", "tap_target_small", "tel_broken", "tel_missing")
PHONE_DISPLAY = ("text", "image")
TEL_LINK = ("ok", "missing", "malformed")
FIELDS = frozenset({"phone_display", "tel_link", "call_button_px", "popup_covers_call_button", "sticky_call_bar"})
VERDICTS = ("yes", "no", "needs_review")

_VIEWPORT_RE = re.compile(r"[1-9][0-9]{1,4}x[1-9][0-9]{1,4}", re.ASCII)
_BUSINESS_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)


@dataclass(frozen=True)
class ViewportCheck:
    viewport: str
    rendered: bool
    faults: tuple                       # fault classes at this viewport, in FAULTS order; () when not rendered
    one_tap_call: Optional[bool]        # None when not rendered
    call_button_px: Optional[int]
    sticky_call_bar: Optional[bool]


@dataclass(frozen=True)
class TapToCallFinding:
    agent: str
    cls: str
    action: str
    viewports: tuple                    # the viewports where this fault was seen (the evidence)


@dataclass(frozen=True)
class TapToCallReport:
    business_id: str
    agent_id: str
    one_tap_call: str                   # one of VERDICTS
    findings: tuple                     # TapToCallFinding, sorted by class name
    viewports: tuple                    # ViewportCheck: required viewports first, in REQUIRED_VIEWPORTS order
    reasons: tuple                      # why the verdict is not "yes" (empty for "yes")
    external_calls: int = 0             # cost per run: no network, no LLM


def _enum(value: object, allowed: tuple, name: str, vp: str) -> str:
    if type(value) is not str or value not in allowed:
        raise ValueError(f"viewport {vp}: {name} must be exactly one of {allowed}")
    return value


def _flag(value: object, name: str, vp: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"viewport {vp}: {name} must be true or false")
    return value


def _judge(vp: str, page: object) -> ViewportCheck:
    if page is None:
        return ViewportCheck(vp, False, (), None, None, None)
    if type(page) is not dict:
        raise ValueError(f"viewport {vp}: the page model must be an object or null")
    keys = set()
    for k in page:
        if type(k) is not str:
            raise ValueError(f"viewport {vp}: every field name must be text")
        keys.add(k)
    if keys != FIELDS:
        raise ValueError(f"viewport {vp}: the page model must hold exactly the fields {sorted(FIELDS)}")
    display = _enum(page["phone_display"], PHONE_DISPLAY, "phone_display", vp)
    tel = _enum(page["tel_link"], TEL_LINK, "tel_link", vp)
    px = page["call_button_px"]
    if type(px) is not int or not 0 <= px <= MAX_PX:
        raise ValueError(f"viewport {vp}: call_button_px must be an int from 0 to {MAX_PX}")
    popup = _flag(page["popup_covers_call_button"], "popup_covers_call_button", vp)
    sticky = _flag(page["sticky_call_bar"], "sticky_call_bar", vp)
    found = set()
    if display == "image":
        found.add("image_only_phone")
    elif tel == "missing":
        found.add("tel_missing")
    elif tel == "malformed":
        found.add("tel_broken")
    if popup:
        found.add("popup_covers_call")
    if px < TAP_TARGET_MIN_PX:
        found.add("tap_target_small")
    faults = tuple(f for f in FAULTS if f in found)
    return ViewportCheck(vp, True, faults, not faults, px, sticky)


def detect(mobile_pages: dict, *, business_id: str) -> TapToCallReport:
    """Judge one business's mobile pages. Malformed input raises ValueError and nothing else."""
    try:
        return _detect(mobile_pages, business_id)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the mobile page model cannot be read") from exc


def _detect(mobile_pages: object, business_id: object) -> TapToCallReport:
    if type(business_id) is not str or not _BUSINESS_ID_RE.fullmatch(business_id):
        raise ValueError("business_id must be 1-128 ASCII letters, digits or . _ : -")
    if type(mobile_pages) is not dict:
        raise ValueError("mobile_pages must be an object keyed by viewport")
    if len(mobile_pages) > MAX_VIEWPORTS:
        raise ValueError(f"at most {MAX_VIEWPORTS} viewports")
    for vp in mobile_pages:
        if type(vp) is not str or not _VIEWPORT_RE.fullmatch(vp):
            raise ValueError("every viewport key must be <width>x<height> in ASCII digits")
    extras = sorted(vp for vp in mobile_pages if vp not in REQUIRED_VIEWPORTS)
    checks, reasons = [], []
    for vp in (*REQUIRED_VIEWPORTS, *extras):
        if vp not in mobile_pages:
            reasons.append(f"viewport {vp} is missing")
            continue
        check = _judge(vp, mobile_pages[vp])
        if not check.rendered:
            reasons.append(f"viewport {vp} was not rendered")
        checks.append(check)
    findings = tuple(
        TapToCallFinding(AGENT, cls, "report", tuple(c.viewport for c in checks if cls in c.faults))
        for cls in FAULTS if any(cls in c.faults for c in checks))
    fault_reasons = [f"{f.cls} at {', '.join(f.viewports)}" for f in findings]
    if findings:
        verdict = "no"
    elif reasons:
        verdict = "needs_review"
    else:
        verdict = "yes"
    return TapToCallReport(business_id, AGENT_ID, verdict, findings, tuple(checks),
                           tuple(fault_reasons + reasons))
