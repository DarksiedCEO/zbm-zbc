"""
Agent: RR-S6 Instagram / Facebook DM responsiveness tester, manual-assist (MVP spec v0.1, service-business
detection; Andre's decision of Nov 29 2026, option A: the sender is ZBM's existing Instagram account).
Single job: with the business's written consent, plan consented test DMs (channel, instant, exact text, reference),
then verify what a person sent against the plan and score how fast the business's first HUMAN reply came.

Why manual-assist: Meta's messaging API lets a business reply only inside a conversation the user opened; it cannot
start a DM to another business. So a person sends each test DM by hand. This module plans, ingests and scores. It has
NO send path of any kind: it imports no network, messaging or HTTP module, opens no connection, calls no LLM
(``external_calls`` is 0), reads no clock (``now`` is an input) and uses no randomness. Live wiring does not exist,
so it is OFF and fails closed by not existing.

Planner (``plan_tests(engagement, *, now)``; ``now`` is the planning time).
Consent gates. When any applies there is NO plan (no tests at all) and every gate that applies is listed, in order:
  ``consent_missing`` (the consent is null, or its ``recorded_at`` is null); ``consent_other_business`` (the record
  names another business); ``consent_not_yet_recorded`` (``recorded_at`` after ``now``; equal is allowed);
  ``consent_expired`` / ``consent_revoked`` (``expires_at`` / ``revoked_at`` at or before ``now``);
  ``time_zone_unsupported`` (not one of SUPPORTED_ZONES); ``no_consented_channel`` (no channel is both in the
  consent's ``channels`` and has a handle for the business); ``consent_windows_empty``; ``test_limit_reached``
  (``max_tests - used_tests`` is 0 or less). When the consent is null only ``consent_missing`` and
  ``time_zone_unsupported`` can apply.
Otherwise it plans ``n = min(request.tests, max_tests - used_tests)`` tests (``capped_by_limit`` says how many the
limit cut). Candidate slots, in the business's local wall clock:
  - every consented window, on each local date from the local date of ``now`` for ``horizon_days`` dates (a window
    whose start is after its end crosses midnight and belongs to the date it starts on), is cut where the business
    opens or closes into pieces that are wholly inside business hours (open inclusive, close exclusive) or wholly
    after hours;
  - a piece of L minutes (L >= SEND_TOLERANCE_MINUTES + 1 = 16) gives one slot, ``start + (L - 15) // 2``, so the
    whole closed send span [slot, slot + 15 min] lies inside the piece; a shorter piece gives none;
  - the slot and slot + 15 min must each be one real local time (not skipped or repeated by a DST change) and lie
    exactly 15 real minutes apart, else the slot is dropped;
  - a slot must be at or after ``now``, strictly after ``recorded_at``, and slot + 15 min + 24 h (the send span plus
    the scoring window) must be strictly before ``expires_at`` and ``revoked_at``, so a test is never planned that
    consent could not cover through its full measurement.
Selection, test k = 0, 1, ...: the channel is ``usable[k % len(usable)]`` (``usable`` = CHANNELS order, consented
and with a handle); it wants a business-hours slot when k is even and an after-hours slot when k is odd (spread
across both); it takes the earliest slot of the wanted kind that is later than test k-1, on a local date no earlier
test uses, and at least MIN_SAME_CHANNEL_GAP (48 h 15 min) after the previous test on the same channel; failing
that, the earliest such slot of the other kind; failing both, planning stops and ``unplaced_no_slot`` says how many
were not placed. So the plan never exceeds the consented count, never leaves the windows, and never uses a channel
outside the consent.
Each test carries: ``ref`` = ``T-`` and the 4-digit sequence number under this consent (``used_tests + k + 1``); the
sender, ALWAYS the fixed ZBM account for its channel (SENDERS; nothing in the input can set it); the recipient
handle; the planned instant and its local time and kind; ``send_by`` (planned + 15 min); and the EXACT text: a
fixed enquiry for the business's vertical and language (variant ``k % 2``), a space, and the tag line
``(ZBM responsiveness test - ref T-nnnn)`` (Spanish: ``(prueba de respuesta de ZBM - ref T-nnnn)``).

Evaluator (``evaluate(engagement, *, now, records, threads)``). It re-plans with ``now`` (it never trusts a plan it
is handed) and reads no evaluation time. ``records`` are what the person logged per send (ref, channel, ``sent_at``
from the sender's app, the text sent); ``threads`` are the exported conversations, at most one per channel, each a
list of messages (instant, role, sender, text, edited) and the export instant (the end of observation).
- No plan (a consent gate applied): nothing is verified or scored. Every record is the violation
  ``unconsented_record`` and every ``zbm`` message ``unconsented_message``.
- A thread is unreadable when its messages are not in non-decreasing time order or any is after ``exported_at``.
- Each planned test gets one status, the first rule that applies:
  void ``duplicate_record`` (two or more records with its ref); incomplete ``record_missing``; void
  ``channel_mismatch`` (the record's channel); void ``text_mismatch`` (the record's text is not the planned text,
  character for character); incomplete ``thread_missing``; incomplete ``thread_unreadable``. Then its outbound
  messages: the ``zbm`` messages of its channel's thread whose text equals the planned text (exact), and those that
  contain its ref but are not exact (near): void ``thread_text_mismatch`` (no exact, some near); incomplete
  ``outbound_missing`` (neither); void ``duplicate_send`` (more than one of either kind together); void
  ``message_edited`` (the outbound was edited); void ``sender_not_zbm`` (its sender is not SENDERS[channel]: no
  persona beyond the tagged ZBM account); void ``clock_skew_too_large`` (|record ``sent_at`` - outbound instant| >
  MAX_SKEW_SECONDS); void ``sent_off_schedule`` (the outbound is before the planned instant or after ``send_by``);
  void ``sent_outside_consent`` (the outbound's local time is in no consented window, or it is at or before
  ``recorded_at``, or at or after ``expires_at`` / ``revoked_at``; defence in depth, since an on-schedule send is
  inside a window by the planner's margin).
- A later test on its thread (AEGIS rounds 3 and 4): when any ``zbm`` message (an earlier test, a void test's
  outbound or an unplanned one) is listed before our outbound in the thread, the verified test is walked like any
  other (below) for a person's review only: an unlabeled message, a stranger or a label conflict makes it
  needs_review; otherwise it is unmeasured ``later_test_on_thread``, whether or not a reply follows. Only the first
  ``zbm`` message on a thread can be credited with a human reply, so a later test is never scored as silence
  either: no ``human_reply``, ``no_human_reply`` or ``finding`` (``dm_never`` included) ever comes from a later
  test, and the findings of a report come only from first tests.
- Scoring a verified test (the first ``zbm`` message on its thread). Time is measured on the EXPORT's clock from
  the outbound's exported instant (never the app's ``sent_at``, which is only checked for skew). Observation ends
  at the earliest of ``exported_at``, the next ``zbm`` message after the outbound in the thread, ``expires_at`` and
  ``revoked_at`` (expiry or revocation ends all measurement); a message counts only when it is listed after the
  outbound and is strictly before that end.
  Known automated texts are the engagement's ``automated_texts`` (the business's configured away, instant-reply or
  FAQ texts) and the text of every automated-role message in any supplied thread, compared by SKELETON
  (``_skeleton``: NFKC, casefolded, then only letters and digits kept, general categories L* and N*, minus the
  Default_Ignorable_Code_Point code points; punctuation, quotes, emoji, variation selectors, invisible and blank
  characters and whitespace are all dropped). An empty skeleton never matches: an exported automated message with
  one adds nothing, and a configured text with one is malformed.
  Walking the messages after the outbound and before the end, in order:
  ``unlabeled`` role, or a business message of any role whose sender is not the business's handle -> needs_review
  (``unlabeled_message`` / ``unknown_sender``); a ``business_human`` message whose skeleton is a known automated
  text's -> needs_review ``label_conflict`` (fail closed, never reclassified); the first other ``business_human``
  message is the first human reply. Messages labelled as auto-replies, away messages, Meta instant replies or Meta
  FAQ answers NEVER count as human; they set ``auto_reply_seen``. A message labelled human is automated only when
  its skeleton is a known automated text's.
  Attribution (a "reply" here is a ``business_human`` message from the business's handle whose skeleton is not a
  known automated text's): the first human reply is credited to this test only when no non-``zbm`` message is
  listed before our outbound at or after 60 minutes before it (ACTIVE_WINDOW: an active conversation). Otherwise
  the test is unmeasured ``reply_attribution_ambiguous``. When no human reply is found and any message that is not
  ``zbm`` and not clearly automated (an automated role, from the business's handle, whose skeleton is a known
  automated text's) is listed after the outbound at or after the end of observation and before the earliest of
  ``exported_at``, ``expires_at`` and ``revoked_at`` (so the end was the next ``zbm`` message), silence cannot be
  scored: unmeasured ``reply_attribution_ambiguous``. That message may be a reply, an unlabeled message, a label
  conflict or a stranger's (AEGIS round 4); messages at or after expiry or revocation are not used for this.
  With a human reply: status scored, outcome ``human_reply``, seconds and whole minutes (rounded down: the error is
  under one minute), ``within_24h`` (seconds <= 86400, inclusive), ``reply_in_business_hours`` (the reply's local
  time is in business hours). Without one: scored ``no_human_reply`` only when the observed span [outbound, end)
  holds the instant outbound + 24 h (end strictly after it), otherwise status ``unmeasured``
  (``observation_too_short``), never "no reply". ``finding`` is the RR pool B class: ``dm_slow`` (human reply after
  24 h), ``dm_auto_reply_only`` (no human reply, an automated one seen), ``dm_never`` (neither).
- Violations not tied to a planned test, sorted by their item text: ``unplanned_record`` (a record whose ref is not
  planned), ``unplanned_message`` (a ``zbm`` message on a readable thread that is neither exact nor near for any
  planned test of its channel), and, for a person to read, every non-``zbm`` message on a readable thread that is
  ``unlabeled_message`` (role unlabeled), else ``unknown_sender`` (a sender other than the business's handle), else
  ``label_conflict`` (labelled human with a known automated skeleton), wherever it lies (before any test, inside a
  test's observation, or after a later, void or unplanned send). No message on an unreadable thread is judged at
  all. A text that holds a planned ref inside a longer token (``T-00012`` holds ``T-0001``) counts as near: the
  test is void, never scored.

Local time: instants are UTC (``YYYY-MM-DDTHH:MM:SSZ``, years 2007-2037), converted with a FIXED rule, not the
caller's offset and not the system's time-zone data: the US rule in force since 2007 (daylight time from 02:00
local standard time on the second Sunday of March to 02:00 local daylight time on the first Sunday of November).
America/Phoenix never observes DST.

Validation (inverted default): every object holds exactly its listed keys (``expires_at`` and ``revoked_at`` may be
absent or null); exact types (bool is not int, str subclasses are refused); ids, refs and handles from fixed ASCII
patterns; a window may not be empty (start equal to end) and windows may not overlap (an empty LIST of windows is
the gate ``consent_windows_empty``, not malformed); ``automated_texts`` is a list of at most MAX_AUTOMATED_TEXTS
texts, none with an empty skeleton; every list and text is bounded. Malformed input raises ValueError and nothing
else; the caller's input is only read, never changed. Sent texts are compared with the plan exactly, with no
normalisation, so a look-alike, invisible or NFKC-equivalent character makes a text "not the planned text"; the
skeleton is used only to recognise automated texts.

Disclosed limits: role labels come from the export and are trusted (an unlabeled message or a label conflict goes to
a person, but a human reply mislabelled as automated is not caught, an automated text labelled human that is
neither configured nor exported as automated anywhere in the record is a human reply, look-alike letters from other
scripts are not folded, and a human reply whose skeleton happens to equal an automated text's goes to a person); a
reply after the next test on a channel, to a test still unanswered, is credited to neither test, so a business that
ignores one test and answers the next leaves both unmeasured; only the first ZBM message on a thread can be
scored, so a later test on a channel that passes verification is needs_review or unmeasured
``later_test_on_thread`` and a channel yields at most one scored test; a message at or after expiry or revocation
is never used to score or attribute (it only gets a review row when it is one of the three kinds above), so it
cannot make an earlier silence unmeasured; the evaluator re-plans from the consent record it is given, so an expiry
or revocation recorded after planning removes the affected tests from the re-plan and their records become
``unplanned_record``; the sender handles in SENDERS are placeholders until ZBM's real accounts are set at go-live;
Meta's platform terms for manual test DMs are UNVERIFIED and need counsel's review; holidays are not modelled;
business hours may not cross midnight.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional

AGENT = "RR-S6"
AGENT_ID = "dm-responsiveness-v1"

CHANNELS = ("instagram_dm", "facebook_message")
# The ONLY sender identities a test may use (option A: ZBM's existing Instagram account, and its Facebook Page for
# Page messages). Placeholders until go-live; nothing in the input can set or change them.
SENDERS = {"instagram_dm": "zbm_media_ig", "facebook_message": "zbm_media_fb"}
LANGUAGES = ("en", "es")
VERTICALS = ("med_spa", "dental", "personal_injury_law", "hvac", "plumbing", "auto_dealer_service", "restaurant",
             "insurance_agency")
TAG_LINES = {"en": "(ZBM responsiveness test - ref {ref})", "es": "(prueba de respuesta de ZBM - ref {ref})"}
# Two fixed enquiries per vertical and language; test k uses variant k % 2.
ENQUIRIES = {
    "med_spa": {
        "en": ("Hi! Do you have any openings next week for a consultation? I'd like to ask about pricing.",
               "Hello, are you taking new clients for facials this month?"),
        "es": ("Hola, ¿tienen citas disponibles la próxima semana para una consulta? Quisiera saber los precios.",
               "Hola, ¿están aceptando clientes nuevos para faciales este mes?")},
    "dental": {
        "en": ("Hi, are you accepting new patients? I'd like to book a cleaning.",
               "Hello, do you have an opening this week for a checkup?"),
        "es": ("Hola, ¿aceptan pacientes nuevos? Quisiera hacer una cita para una limpieza.",
               "Hola, ¿tienen una cita disponible esta semana para una revisión?")},
    "personal_injury_law": {
        "en": ("Hi, I was in a car accident last month. Do you offer free consultations?",
               "Hello, can someone tell me how a case review works with your office?"),
        "es": ("Hola, tuve un accidente de auto el mes pasado. ¿Ofrecen consultas gratis?",
               "Hola, ¿alguien me puede explicar cómo funciona una revisión de caso con ustedes?")},
    "hvac": {
        "en": ("Hi, my AC is blowing warm air. Can someone come out this week?",
               "Hello, do you do furnace tune-ups, and how soon can you schedule one?"),
        "es": ("Hola, mi aire acondicionado echa aire caliente. ¿Pueden venir esta semana?",
               "Hola, ¿hacen mantenimiento de calefacción y cuándo pueden venir?")},
    "plumbing": {
        "en": ("Hi, my kitchen sink is draining really slowly. Can you send someone this week?",
               "Hello, do you install water heaters, and could I get a quote?"),
        "es": ("Hola, el fregadero de mi cocina drena muy lento. ¿Pueden mandar a alguien esta semana?",
               "Hola, ¿instalan calentadores de agua y me pueden dar un presupuesto?")},
    "auto_dealer_service": {
        "en": ("Hi, can I book an oil change and tire rotation for this week?",
               "Hello, my check engine light came on. When is your next service opening?"),
        "es": ("Hola, ¿puedo hacer una cita para cambio de aceite y rotación de llantas esta semana?",
               "Hola, se prendió la luz de revisar motor. ¿Cuándo tienen una cita de servicio?")},
    "restaurant": {
        "en": ("Hi, do you take reservations for a party of six this Saturday?",
               "Hello, do you cater small office lunches?"),
        "es": ("Hola, ¿aceptan reservaciones para seis personas este sábado?",
               "Hola, ¿hacen servicio de comida para almuerzos de oficina pequeños?")},
    "insurance_agency": {
        "en": ("Hi, I'm looking for a quote on auto insurance. Can someone help me?",
               "Hello, do you offer renters insurance, and what do you need from me for a quote?"),
        "es": ("Hola, busco una cotización de seguro de auto. ¿Alguien me puede ayudar?",
               "Hola, ¿ofrecen seguro para inquilinos y qué necesitan para una cotización?")},
}

# zone -> (standard UTC offset in minutes, observes US daylight time)
SUPPORTED_ZONES = {"America/New_York": (-300, True), "America/Chicago": (-360, True),
                   "America/Denver": (-420, True), "America/Phoenix": (-420, False),
                   "America/Los_Angeles": (-480, True)}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KINDS = ("business_hours", "after_hours")
ROLES = ("zbm", "business_human", "business_auto_reply", "business_away_message", "meta_instant_reply", "meta_faq",
         "unlabeled")
AUTOMATED = frozenset({"business_auto_reply", "business_away_message", "meta_instant_reply", "meta_faq"})
BUSINESS_ROLES = AUTOMATED | {"business_human", "unlabeled"}
GATES = ("consent_missing", "consent_other_business", "consent_not_yet_recorded", "consent_expired",
         "consent_revoked", "time_zone_unsupported", "no_consented_channel", "consent_windows_empty",
         "test_limit_reached")
STATUSES = ("scored", "unmeasured", "needs_review", "void", "incomplete")
STATUS_OF = {"duplicate_record": "void", "record_missing": "incomplete", "channel_mismatch": "void",
             "text_mismatch": "void", "thread_missing": "incomplete", "thread_unreadable": "incomplete",
             "thread_text_mismatch": "void", "outbound_missing": "incomplete", "duplicate_send": "void",
             "message_edited": "void", "sender_not_zbm": "void", "clock_skew_too_large": "void",
             "sent_off_schedule": "void", "sent_outside_consent": "void", "unlabeled_message": "needs_review",
             "unknown_sender": "needs_review", "label_conflict": "needs_review",
             "observation_too_short": "unmeasured", "reply_attribution_ambiguous": "unmeasured",
             "later_test_on_thread": "unmeasured"}
VIOLATIONS = ("unconsented_record", "unconsented_message", "unplanned_record", "unplanned_message",
              "unlabeled_message", "unknown_sender", "label_conflict")

SEND_TOLERANCE_MINUTES = 15                 # the person sends within [planned, planned + 15 min]
SEND_TOLERANCE = timedelta(minutes=SEND_TOLERANCE_MINUTES)
SCORE_WINDOW_SECONDS = 86400                # "replied within 24 h"
SCORE_WINDOW = timedelta(seconds=SCORE_WINDOW_SECONDS)
# planned instants on one channel at least 48 h 15 min apart, so two sends on a channel are at least 48 h apart and a
# late reply crossing into the next test (reply_attribution_ambiguous) is rare
MIN_SAME_CHANNEL_GAP = 2 * SCORE_WINDOW + SEND_TOLERANCE
MAX_SKEW_SECONDS = 300                      # sender's app clock vs the export's clock
ACTIVE_WINDOW = timedelta(minutes=60)       # a business message this soon before a test: the thread is active

MIN_YEAR, MAX_YEAR = 2007, 2037
MAX_TESTS, MAX_USED, MAX_HORIZON_DAYS, MAX_WINDOWS = 20, 1000, 31, 4
MAX_RECORDS, MAX_MESSAGES, MAX_TEXT, MAX_AUTOMATED_TEXTS = 100, 500, 2000, 20

ENGAGEMENT_FIELDS = frozenset({"business_id", "vertical", "language", "time_zone", "business_hours", "handles",
                               "automated_texts", "consent", "request"})
CONSENT_FIELDS = frozenset({"consent_id", "business_id", "recorded_at", "channels", "windows_local", "max_tests",
                            "used_tests"})
CONSENT_OPTIONAL = frozenset({"expires_at", "revoked_at"})
REQUEST_FIELDS = frozenset({"tests", "horizon_days"})
RECORD_FIELDS = frozenset({"ref", "channel", "sent_at", "sent_text"})
THREAD_FIELDS = frozenset({"channel", "exported_at", "messages"})
MESSAGE_FIELDS = frozenset({"at", "role", "sender", "text", "edited"})

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_HANDLE_RE = re.compile(r"[a-z0-9][a-z0-9._]{0,59}", re.ASCII)
_REF_RE = re.compile(r"T-[0-9]{4}", re.ASCII)
_TIME_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z", re.ASCII)
_HM_RE = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
_ZONE_RE = re.compile(r"[A-Za-z]{1,20}(?:/[A-Za-z0-9_+-]{1,30}){1,2}", re.ASCII)
_EPOCH = datetime(2000, 1, 1)
# Default_Ignorable_Code_Point (Unicode DerivedCoreProperties.txt, 15.1), as closed ranges
DEFAULT_IGNORABLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
                     (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164),
                     (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
                     (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))


# ---------------------------------------------------------------- results
@dataclass(frozen=True)
class PlannedTest:
    ref: str
    channel: str
    sender: str                         # always SENDERS[channel]
    to: str                             # the business's handle on that channel
    at: str                             # planned UTC instant
    send_by: str                        # at + 15 min: a later send is off schedule
    local_time: str                     # "YYYY-MM-DDTHH:MM" in the business's zone
    kind: str                           # "business_hours" or "after_hours"
    text: str                           # the exact text to send


@dataclass(frozen=True)
class DmPlan:
    business_id: str
    agent_id: str
    planned_at: str
    consent_id: Optional[str]
    refusals: tuple                     # gates, in GATES order; non-empty exactly when tests is empty by consent
    tests: tuple                        # PlannedTest, in time order
    capped_by_limit: int                # requested tests the consented limit cut
    unplaced_no_slot: int               # tests that found no slot inside consent
    external_calls: int = 0             # cost per run: no network, no send path, no LLM


@dataclass(frozen=True)
class TestResult:
    ref: str
    channel: str
    status: str                         # one of STATUSES
    reason: Optional[str]               # None exactly when scored
    outcome: Optional[str]              # "human_reply" / "no_human_reply" when scored, else None
    first_human_reply_seconds: Optional[int]
    first_human_reply_minutes: Optional[int]
    within_24h: Optional[bool]
    reply_in_business_hours: Optional[bool]
    auto_reply_seen: Optional[bool]
    sent_at: Optional[str]              # the outbound's instant on the export's clock (scored only)
    sent_in_business_hours: Optional[bool]
    clock_skew_seconds: Optional[int]   # record sent_at minus the exported instant (scored only)
    finding: Optional[str]              # "dm_slow" / "dm_auto_reply_only" / "dm_never" or None


@dataclass(frozen=True)
class Violation:
    item: str                           # "record:<ref>" or "message:<channel>:<index>"
    reason: str                         # one of VIOLATIONS


@dataclass(frozen=True)
class DmReport:
    business_id: str
    agent_id: str
    plan: DmPlan
    results: tuple                      # TestResult, in plan order
    violations: tuple                   # Violation, sorted by item
    external_calls: int = 0


# ---------------------------------------------------------------- validation helpers
def _exact_keys(obj: object, fields: frozenset, what: str, optional: frozenset = frozenset()) -> dict:
    if type(obj) is not dict:
        raise ValueError(f"{what} must be an object")
    for k in obj:
        if type(k) is not str:
            raise ValueError(f"{what}: every field name must be text")
    keys = set(obj)
    if not fields <= keys or not keys <= fields | optional:
        raise ValueError(f"{what} must hold exactly the fields {sorted(fields)} (optional {sorted(optional)})")
    return obj


def _text(value: object, what: str) -> str:
    if type(value) is not str or len(value) > MAX_TEXT:
        raise ValueError(f"{what} must be text of at most {MAX_TEXT} characters")
    return value


def _choice(value: object, allowed: tuple, what: str) -> str:
    if type(value) is not str or value not in allowed:
        raise ValueError(f"{what} must be exactly one of {allowed}")
    return value


def _flag(value: object, what: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{what} must be true or false")
    return value


def _int(value: object, lo: int, hi: int, what: str) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{what} must be an int from {lo} to {hi}")
    return value


def _pattern(value: object, rx: re.Pattern, what: str) -> str:
    if type(value) is not str or not rx.fullmatch(value):
        raise ValueError(f"{what} has the wrong form")
    return value


def _instant(value: object, what: str) -> datetime:
    m = _TIME_RE.fullmatch(value) if type(value) is str else None
    if not m:
        raise ValueError(f"{what} must be a UTC instant YYYY-MM-DDTHH:MM:SSZ")
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    if not MIN_YEAR <= y <= MAX_YEAR:
        raise ValueError(f"{what}: the year must be {MIN_YEAR}-{MAX_YEAR}")
    try:
        return datetime(y, mo, d, h, mi, s)
    except ValueError:
        raise ValueError(f"{what} is not a real date and time") from None


def _optional_instant(c: dict, name: str) -> Optional[datetime]:
    value = c.get(name)
    return None if value is None else _instant(value, f"consent.{name}")


def _hm(value: object, what: str) -> int:
    m = _HM_RE.fullmatch(value) if type(value) is str else None
    if not m:
        raise ValueError(f"{what} must be HH:MM (00:00-23:59)")
    return int(m.group(1)) * 60 + int(m.group(2))


def _list(value: object, limit: int, what: str) -> list:
    if type(value) is not list or len(value) > limit:
        raise ValueError(f"{what} must be a list of at most {limit} items")
    return value


def _skeleton(text: str) -> str:
    """The comparison form of a business message, used only to recognise an automated text: NFKC, casefolded, then
    only letters and digits are kept (Unicode general categories L* and N*), minus the Default_Ignorable_Code_Point
    code points (the Hangul fillers are the only ones that are letters). Everything else (punctuation, quotes,
    symbols and emoji, combining marks and variation selectors, format, control and blank characters, whitespace)
    is dropped. An empty skeleton never matches anything."""
    t = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in t if unicodedata.category(ch)[0] in "LN" and not _ignorable(ch))


def _ignorable(ch: str) -> bool:
    o = ord(ch)
    return any(lo <= o <= hi for lo, hi in DEFAULT_IGNORABLE)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- local time (fixed US rule)
def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _offset_minutes(utc: datetime, zone: str) -> int:
    std, dst = SUPPORTED_ZONES[zone]
    if not dst:
        return std
    start = datetime.combine(_nth_sunday(utc.year, 3, 2), datetime.min.time()) + timedelta(minutes=120 - std)
    end = datetime.combine(_nth_sunday(utc.year, 11, 1), datetime.min.time()) + timedelta(minutes=120 - (std + 60))
    return std + 60 if start <= utc < end else std


def _local(utc: datetime, zone: str) -> datetime:
    return utc + timedelta(minutes=_offset_minutes(utc, zone))


def _utc_of_local(local: datetime, zone: str) -> Optional[datetime]:
    """The one UTC instant with this local wall-clock time, or None when the local time is skipped or repeated."""
    std, dst = SUPPORTED_ZONES[zone]
    hits = [u for u in {local - timedelta(minutes=off) for off in ((std, std + 60) if dst else (std,))}
            if _local(u, zone) == local]
    return hits[0] if len(hits) == 1 else None


# ---------------------------------------------------------------- engagement
@dataclass(frozen=True)
class _Consent:
    consent_id: str
    business_id: str
    recorded_at: Optional[datetime]
    expires_at: Optional[datetime]
    revoked_at: Optional[datetime]
    channels: tuple
    windows: tuple                      # ((start, end) minutes), sorted by start
    left: int
    used: int


@dataclass(frozen=True)
class _Engagement:
    business_id: str
    vertical: str
    language: str
    zone: str
    hours: dict                         # weekday -> (open, close) minutes or None
    handles: dict                       # channel -> handle or None
    automated: frozenset                # _skeleton of each configured automated text (never empty)
    consent: Optional[_Consent]
    tests: int
    horizon: int


def _windows(raw: object) -> tuple:
    ws = _list(raw, MAX_WINDOWS, "consent.windows_local")
    out, covered = [], set()
    for w in ws:
        if type(w) is not list or len(w) != 2:
            raise ValueError("every consent window must be [start, end]")
        s, e = _hm(w[0], "consent.windows_local"), _hm(w[1], "consent.windows_local")
        if s == e:
            raise ValueError("a consent window may not be empty (start equals end)")
        minutes = set(range(s, e)) if s < e else set(range(s, 1440)) | set(range(0, e))
        if minutes & covered:
            raise ValueError("consent windows may not overlap")
        covered |= minutes
        out.append((s, e))
    return tuple(sorted(out))


def _read_consent(c: object) -> Optional[_Consent]:
    if c is None:
        return None
    if type(c) is not dict:
        raise ValueError("consent must be an object or null")
    _exact_keys(c, CONSENT_FIELDS, "consent", CONSENT_OPTIONAL)
    chans = _list(c["channels"], len(CHANNELS), "consent.channels")
    for ch in chans:
        _choice(ch, CHANNELS, "consent.channels")
    if len(set(chans)) != len(chans):
        raise ValueError("consent.channels must not repeat a channel")
    max_tests = _int(c["max_tests"], 0, MAX_TESTS, "consent.max_tests")
    used = _int(c["used_tests"], 0, MAX_USED, "consent.used_tests")
    return _Consent(_pattern(c["consent_id"], _ID_RE, "consent.consent_id"),
                    _pattern(c["business_id"], _ID_RE, "consent.business_id"),
                    None if c["recorded_at"] is None else _instant(c["recorded_at"], "consent.recorded_at"),
                    _optional_instant(c, "expires_at"), _optional_instant(c, "revoked_at"),
                    tuple(chans), _windows(c["windows_local"]), max_tests - used, used)


def _read_engagement(engagement: object) -> _Engagement:
    e = _exact_keys(engagement, ENGAGEMENT_FIELDS, "the engagement")
    bid = _pattern(e["business_id"], _ID_RE, "business_id")
    vertical = _choice(e["vertical"], VERTICALS, "vertical")
    language = _choice(e["language"], LANGUAGES, "language")
    zone = _pattern(e["time_zone"], _ZONE_RE, "time_zone")
    hours_in = _exact_keys(e["business_hours"], frozenset(WEEKDAYS), "business_hours")
    hours = {}
    for day in WEEKDAYS:
        h = hours_in[day]
        if h is None:
            hours[day] = None
            continue
        if type(h) is not list or len(h) != 2:
            raise ValueError(f"business_hours.{day} must be null or [open, close]")
        o, c = _hm(h[0], f"business_hours.{day}"), _hm(h[1], f"business_hours.{day}")
        if not o < c:
            raise ValueError(f"business_hours.{day}: open must be before close (hours may not cross midnight)")
        hours[day] = (o, c)
    handles_in = _exact_keys(e["handles"], frozenset(CHANNELS), "handles")
    handles = {ch: None if handles_in[ch] is None else _pattern(handles_in[ch], _HANDLE_RE, f"handles.{ch}")
               for ch in CHANNELS}
    automated = set()
    for x in _list(e["automated_texts"], MAX_AUTOMATED_TEXTS, "automated_texts"):
        n = _skeleton(_text(x, "automated_texts"))
        if not n:
            raise ValueError("a configured automated text must hold a letter or digit (its skeleton is empty)")
        automated.add(n)
    req = _exact_keys(e["request"], REQUEST_FIELDS, "request")
    return _Engagement(bid, vertical, language, zone, hours, handles, frozenset(automated),
                       _read_consent(e["consent"]),
                       _int(req["tests"], 1, MAX_TESTS, "request.tests"),
                       _int(req["horizon_days"], 1, MAX_HORIZON_DAYS, "request.horizon_days"))


# ---------------------------------------------------------------- planning
def _gates(e: _Engagement, now: datetime) -> list:
    c = e.consent
    if c is None:
        return ["consent_missing"] + (["time_zone_unsupported"] if e.zone not in SUPPORTED_ZONES else [])
    usable = [ch for ch in CHANNELS if ch in c.channels and e.handles[ch] is not None]
    return [g for g, on in (
        ("consent_missing", c.recorded_at is None),
        ("consent_other_business", c.business_id != e.business_id),
        ("consent_not_yet_recorded", c.recorded_at is not None and c.recorded_at > now),
        ("consent_expired", c.expires_at is not None and c.expires_at <= now),
        ("consent_revoked", c.revoked_at is not None and c.revoked_at <= now),
        ("time_zone_unsupported", e.zone not in SUPPORTED_ZONES),
        ("no_consented_channel", not usable),
        ("consent_windows_empty", not c.windows),
        ("test_limit_reached", c.left <= 0)) if on]


def _open_intervals(e: _Engagement, day: date) -> list:
    """Business-hours intervals in absolute local minutes for one local date."""
    h = e.hours[WEEKDAYS[day.weekday()]]
    base = (day - _EPOCH.date()).days * 1440
    return [] if h is None else [(base + h[0], base + h[1])]


def _slots(e: _Engagement, now: datetime) -> list:
    """Every candidate slot, as (utc, local datetime, kind), in time order."""
    c = e.consent
    first_day = _local(now, e.zone).date()
    out = []
    for d in range(e.horizon):
        day = first_day + timedelta(days=d)
        base = (day - _EPOCH.date()).days * 1440
        opens = _open_intervals(e, day) + _open_intervals(e, day + timedelta(days=1))
        for s, en in c.windows:
            a, b = base + s, base + (en if s < en else 1440 + en)
            cuts = sorted({a, b} | {x for o, cl in opens for x in (o, cl) if a < x < b})
            for lo, hi in zip(cuts, cuts[1:]):
                kind = "business_hours" if any(o <= lo < cl for o, cl in opens) else "after_hours"
                length = hi - lo
                if length < SEND_TOLERANCE_MINUTES + 1:
                    continue
                slot = lo + (length - SEND_TOLERANCE_MINUTES) // 2
                local = _EPOCH + timedelta(minutes=slot)
                utc = _utc_of_local(local, e.zone)
                utc_end = _utc_of_local(local + SEND_TOLERANCE, e.zone)
                if utc is None or utc_end is None or utc_end - utc != SEND_TOLERANCE:
                    continue
                if utc < now or not c.recorded_at < utc:
                    continue
                last = utc + SEND_TOLERANCE + SCORE_WINDOW
                if any(x is not None and not last < x for x in (c.expires_at, c.revoked_at)):
                    continue
                out.append((utc, local, kind))
    out.sort(key=lambda x: x[0])
    return out


def _message_text(e: _Engagement, k: int, ref: str) -> str:
    return ENQUIRIES[e.vertical][e.language][k % 2] + " " + TAG_LINES[e.language].format(ref=ref)


def _plan(e: _Engagement, now: datetime, now_text: str) -> DmPlan:
    c = e.consent
    gates = _gates(e, now)
    cid = None if c is None else c.consent_id
    if gates:
        return DmPlan(e.business_id, AGENT_ID, now_text, cid, tuple(gates), (), 0, 0)
    n = min(e.tests, c.left)
    usable = [ch for ch in CHANNELS if ch in c.channels and e.handles[ch] is not None]
    slots = _slots(e, now)
    chosen, days, last_on = [], set(), {}
    for k in range(n):
        ch = usable[k % len(usable)]
        want = KINDS[k % 2]

        def _fits(slot: tuple) -> bool:
            utc, local, _kind = slot
            return ((not chosen or utc > chosen[-1][0]) and local.date() not in days
                    and (ch not in last_on or utc - last_on[ch] >= MIN_SAME_CHANNEL_GAP))

        pick = (next((x for x in slots if x[2] == want and _fits(x)), None)
                or next((x for x in slots if _fits(x)), None))
        if pick is None:
            break
        chosen.append((pick[0], pick[1], pick[2], ch, k))
        days.add(pick[1].date())
        last_on[ch] = pick[0]
    tests = []
    for utc, local, kind, ch, k in chosen:
        ref = f"T-{c.used + k + 1:04d}"
        tests.append(PlannedTest(ref, ch, SENDERS[ch], e.handles[ch], _iso(utc), _iso(utc + SEND_TOLERANCE),
                                 local.strftime("%Y-%m-%dT%H:%M"), kind, _message_text(e, k, ref)))
    return DmPlan(e.business_id, AGENT_ID, now_text, cid, (), tuple(tests), e.tests - n, n - len(tests))


def plan_tests(engagement: dict, *, now: str) -> DmPlan:
    """Plan the consented test DMs; ``now`` is the planning time. Malformed input raises ValueError and nothing else."""
    try:
        return _plan(_read_engagement(engagement), _instant(now, "now"), now)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the engagement cannot be read") from exc


# ---------------------------------------------------------------- evaluation
@dataclass(frozen=True)
class _Message:
    index: int
    at: datetime
    role: str
    sender: str
    text: str
    edited: bool


def _read_records(records: object) -> list:
    out = []
    for r in _list(records, MAX_RECORDS, "records"):
        r = _exact_keys(r, RECORD_FIELDS, "a record")
        out.append((_pattern(r["ref"], _REF_RE, "record ref"), _choice(r["channel"], CHANNELS, "record channel"),
                    _instant(r["sent_at"], "record sent_at"), _text(r["sent_text"], "record sent_text")))
    return out


def _read_threads(threads: object) -> dict:
    out = {}
    for t in _list(threads, len(CHANNELS), "threads"):
        t = _exact_keys(t, THREAD_FIELDS, "a thread")
        ch = _choice(t["channel"], CHANNELS, "thread channel")
        if ch in out:
            raise ValueError(f"two threads for {ch}")
        msgs = []
        for i, m in enumerate(_list(t["messages"], MAX_MESSAGES, f"{ch} messages")):
            m = _exact_keys(m, MESSAGE_FIELDS, "a message")
            msgs.append(_Message(i, _instant(m["at"], "message at"), _choice(m["role"], ROLES, "message role"),
                                 _pattern(m["sender"], _HANDLE_RE, "message sender"), _text(m["text"], "message text"),
                                 _flag(m["edited"], "message edited")))
        out[ch] = (_instant(t["exported_at"], f"{ch} exported_at"), msgs)
    return out


def _in_window(e: _Engagement, local: datetime) -> bool:
    sec = local.hour * 3600 + local.minute * 60 + local.second
    for s, en in e.consent.windows:
        if (s * 60 <= sec < en * 60) if s < en else (sec >= s * 60 or sec < en * 60):
            return True
    return False


def _open_at(e: _Engagement, local: datetime) -> bool:
    h = e.hours[WEEKDAYS[local.weekday()]]
    sec = local.hour * 3600 + local.minute * 60 + local.second
    return h is not None and h[0] * 60 <= sec < h[1] * 60


def _result(ref: str, ch: str, reason: str) -> TestResult:
    return TestResult(ref, ch, STATUS_OF[reason], reason, None, None, None, None, None, None, None, None, None, None)


def _check_and_score(e: _Engagement, t: PlannedTest, recs: list, thread: Optional[tuple], readable: bool,
                     out_of: dict, known: frozenset) -> TestResult:
    c = e.consent
    if len(recs) > 1:
        return _result(t.ref, t.channel, "duplicate_record")
    if not recs:
        return _result(t.ref, t.channel, "record_missing")
    _ref, r_channel, r_sent_at, r_text = recs[0]
    if r_channel != t.channel:
        return _result(t.ref, t.channel, "channel_mismatch")
    if r_text != t.text:
        return _result(t.ref, t.channel, "text_mismatch")
    if thread is None:
        return _result(t.ref, t.channel, "thread_missing")
    if not readable:
        return _result(t.ref, t.channel, "thread_unreadable")
    exported_at, msgs = thread
    exact, near = out_of.get(t.ref, ([], []))
    if not exact:
        return _result(t.ref, t.channel, "thread_text_mismatch" if near else "outbound_missing")
    if len(exact) + len(near) > 1:
        return _result(t.ref, t.channel, "duplicate_send")
    ours = exact[0]
    if ours.edited:
        return _result(t.ref, t.channel, "message_edited")
    if ours.sender != SENDERS[t.channel]:
        return _result(t.ref, t.channel, "sender_not_zbm")
    skew = int((r_sent_at - ours.at).total_seconds())
    if abs(skew) > MAX_SKEW_SECONDS:
        return _result(t.ref, t.channel, "clock_skew_too_large")
    planned = _instant(t.at, "planned at")
    if ours.at < planned or ours.at > planned + SEND_TOLERANCE:
        return _result(t.ref, t.channel, "sent_off_schedule")
    local_sent = _local(ours.at, e.zone)
    if (not _in_window(e, local_sent) or not c.recorded_at < ours.at
            or any(x is not None and ours.at >= x for x in (c.expires_at, c.revoked_at))):
        return _result(t.ref, t.channel, "sent_outside_consent")
    # a later test on the thread (any zbm message listed before ours): walked below for a person's review only
    later = any(m.index < ours.index and m.role == "zbm" for m in msgs)
    # observation: from our exported instant to the earliest of export end, next zbm message, expiry, revocation
    stop = min([exported_at] + [x for x in (c.expires_at, c.revoked_at) if x is not None])
    end = min([stop] + [m.at for m in msgs if m.index > ours.index and m.role == "zbm"][:1])
    handle = e.handles[t.channel]

    def _clearly_automated(m: _Message) -> bool:  # an automated role, from the business, with a known skeleton
        return m.role in AUTOMATED and m.sender == handle and _skeleton(m.text) in known

    auto = False
    human = None
    for m in msgs:
        if m.index <= ours.index or not m.at < end:
            continue
        if m.role == "zbm":
            break                       # unreachable: the next zbm message ends observation
        if m.role == "unlabeled":
            return _result(t.ref, t.channel, "unlabeled_message")
        if m.sender != handle:
            return _result(t.ref, t.channel, "unknown_sender")
        if m.role in AUTOMATED:
            auto = True
            continue
        if _skeleton(m.text) in known:      # known holds no empty skeleton, so an empty one never matches
            return _result(t.ref, t.channel, "label_conflict")
        human = m
        break
    if later:
        # only the first zbm message on a thread can be credited with a reply, so a later test is never scored,
        # reply or silence (no dm_never from a later test); the walk above still routes it to a person
        return _result(t.ref, t.channel, "later_test_on_thread")
    sent_text, open_sent = _iso(ours.at), _open_at(e, local_sent)
    if human is not None:
        # ours is the first zbm message on the thread (a later test returned above); the reply is credited to it only
        # when the business was not active: no non-zbm message listed before ours at or after ours - 60 min
        active = any(m.index < ours.index and m.role != "zbm" and m.at >= ours.at - ACTIVE_WINDOW for m in msgs)
        if active:
            return _result(t.ref, t.channel, "reply_attribution_ambiguous")
        seconds = int((human.at - ours.at).total_seconds())
        within = seconds <= SCORE_WINDOW_SECONDS
        return TestResult(t.ref, t.channel, "scored", None, "human_reply", seconds, seconds // 60, within,
                          _open_at(e, _local(human.at, e.zone)), auto, sent_text, open_sent, skew,
                          None if within else "dm_slow")
    # no reply before the next zbm message; after it (before the export end, expiry and revocation) any message that
    # is not zbm and not clearly automated may answer this test: a reply, an unlabeled message, a label conflict or
    # a stranger, so silence cannot be scored
    if any(m.index > ours.index and end <= m.at < stop and m.role != "zbm" and not _clearly_automated(m)
           for m in msgs):
        return _result(t.ref, t.channel, "reply_attribution_ambiguous")
    if end - ours.at <= SCORE_WINDOW:     # +24 h itself must be observed: [sent, end) holds it only when end > +24 h
        return _result(t.ref, t.channel, "observation_too_short")
    return TestResult(t.ref, t.channel, "scored", None, "no_human_reply", None, None, False, None, auto, sent_text,
                      open_sent, skew, "dm_auto_reply_only" if auto else "dm_never")


def _evaluate(engagement: object, now: object, records: object, threads: object) -> DmReport:
    e = _read_engagement(engagement)
    plan = _plan(e, _instant(now, "now"), now)
    recs = _read_records(records)
    ths = _read_threads(threads)
    violations = []
    if plan.refusals:
        violations += [Violation(f"record:{ref}", "unconsented_record") for ref, *_ in recs]
        violations += [Violation(f"message:{ch}:{m.index}", "unconsented_message")
                       for ch, (_end, msgs) in ths.items() for m in msgs if m.role == "zbm"]
        return DmReport(e.business_id, AGENT_ID, plan, (), tuple(sorted(violations, key=lambda v: (v.item, v.reason))))
    planned = {t.ref: t for t in plan.tests}
    # a known automated text: configured for the business, or the text of an automated message in any thread
    known = frozenset(e.automated | {_skeleton(m.text) for _end, msgs in ths.values() for m in msgs
                                     if m.role in AUTOMATED}) - {""}
    readable = {ch: all(a.at <= b.at for a, b in zip(msgs, msgs[1:])) and all(m.at <= end for m in msgs)
                for ch, (end, msgs) in ths.items()}
    # each zbm message: exact for a planned test of its channel, near (holds its ref, not exact), or unplanned
    out_of: dict = {}
    for ch, (_end, msgs) in ths.items():
        if not readable[ch]:
            continue
        for m in msgs:
            if m.role != "zbm":
                continue
            hit = False
            for t in plan.tests:
                if t.channel != ch:
                    continue
                if m.text == t.text:
                    out_of.setdefault(t.ref, ([], []))[0].append(m)
                    hit = True
                elif t.ref in m.text:
                    out_of.setdefault(t.ref, ([], []))[1].append(m)
                    hit = True
            if not hit:
                violations.append(Violation(f"message:{ch}:{m.index}", "unplanned_message"))
    # every message a person must read, wherever it lies on a readable thread (also after a void or unplanned send,
    # where no test walks it): unlabeled, from a sender other than the business's handle, or a label conflict
    for ch, (_end, msgs) in ths.items():
        if not readable[ch]:
            continue
        for m in msgs:
            why = (None if m.role == "zbm" else "unlabeled_message" if m.role == "unlabeled"
                   else "unknown_sender" if m.sender != e.handles[ch]
                   else "label_conflict" if m.role == "business_human" and _skeleton(m.text) in known else None)
            if why is not None:
                violations.append(Violation(f"message:{ch}:{m.index}", why))
    violations += [Violation(f"record:{ref}", "unplanned_record") for ref, *_ in recs if ref not in planned]
    results = []
    for t in plan.tests:
        mine = [r for r in recs if r[0] == t.ref]
        results.append(_check_and_score(e, t, mine, ths.get(t.channel), readable.get(t.channel, False), out_of,
                                       known))
    return DmReport(e.business_id, AGENT_ID, plan, tuple(results),
                    tuple(sorted(violations, key=lambda v: (v.item, v.reason))))


def evaluate(engagement: dict, *, now: str, records: list, threads: list) -> DmReport:
    """Re-plan at ``now`` (the planning time the plan was made with), verify what was sent and score the replies.
    Reads no evaluation time and sends nothing. ValueError and nothing else escapes."""
    try:
        return _evaluate(engagement, now, records, threads)
    except ValueError:
        raise
    except Exception as exc:            # defensive: no other exception type escapes
        raise ValueError("the evidence cannot be read") from exc
