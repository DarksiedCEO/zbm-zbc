"""
Agent: RR-S5 review health (MVP spec v0.1, Service-business detection).
Single job: from one business's public review list, measure review recency, the owner's reply rate and reply speed,
and the star trend, and report which of these is a leak. Deterministic, standard library only, no network, no clock:
each review's age (``days_ago``) is counted back from the scan, so the scan instant is already in the input.

Input (exactly these two fields; anything else is refused with ValueError):
- ``business_id``: 1-64 characters from ``A-Z a-z 0-9 . _ -``;
- ``reviews``: a list (at most 10,000) of objects with exactly ``review_id`` (same charset, unique), ``days_ago``
  (int 0..36500), ``stars`` (int 1..5) and ``owner_reply_after_days`` (None, or int 0..36500). Types are checked
  exactly: a bool is not an int, a str subclass is not a str.

Rules (the pool B definitions, fixtures/mvp_pools/poolgen/oracle.py; written here on their own, not imported):
- Only reviews at most 730 days old are read (the review window).
- Burst: 10 or more reviews whose ages lie within 3 days of each other (newest to oldest age difference < 3).
  Every review on a burst day is set aside as ``burst`` and the business gets ``review_burst`` with the action
  ``flag_not_score``: possible fake reviews, which a person checks; they are never scored. A genuine review that
  shares a burst day is set aside too. Every other review in the window is ``organic``.
- ``review_recency_gap``: no organic review in the last 90 days (91 days is a gap, 90 is not). This includes a
  business with no organic review in the window at all.
- ``review_low_reply_rate``: owner-replied organic reviews are under 30% of organic reviews (exactly 30% is not low).
- ``review_slow_reply``: the median owner-reply delay over replied organic reviews is more than 7 days.
- ``review_star_trend_down``: organic reviews from the last 180 days average 2.5 stars or fewer AND organic reviews
  older than 180 days average 4.0 or more. Both sides must hold at least one review, or the trend is not measured.
All four decisions use integer arithmetic only. Display figures (percentages, averages) are rounded half-even and
never feed a decision.

What is NOT measured, and says so (``not_measured``):
- Competitor comparison: the input has no map-pack or competitor data, so no competitor is named, ranked or compared
  (``competitors_not_measured`` is on every result). A ``competitors`` field is refused, not ignored.
- A metric with nothing to measure (no organic review, no reply, an empty side of the trend) is listed by reason.

Anomaly reported, not corrected: a reply delay longer than the review's age puts the reply after the scan; the review
is still counted as replied (the platform shows a reply), and its id is listed under ``reply_dated_after_scan`` for a
person to check.

Must never (FTC 16 CFR Part 465, the Consumer Review Rule; Google's ban on selective solicitation): suggest review
gating or incentives. Every text this agent emits is one of the fixed sentences below (``ALLOWED_TEXTS``); no input
value is ever placed into a text. Each sentence is screened at import by ``ftc_screen`` (gating, incentive and
suppression wording) and the import fails if one trips it; each result is checked again before it is returned, and a
text outside the fixed set, or one that trips the screen, raises RuntimeError instead of being returned. The screen
is a word list and misses wordings it does not know; the guard is the fixed set, the screen is a second check on it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

AGENT = "RR-S5"
AGENT_ID = "rr-s5-review-health-v1"

WINDOW_DAYS = 730
RECENCY_GAP_DAYS = 90
LOW_REPLY_RATE_NUM, LOW_REPLY_RATE_DEN = 3, 10           # 30%
SLOW_REPLY_DAYS = 7
RECENT_DAYS = 180
RECENT_MAX_AVG_NUM, RECENT_MAX_AVG_DEN = 5, 2            # 2.5 stars
OLDER_MIN_AVG = 4
BURST_COUNT, BURST_SPAN_DAYS = 10, 3

MAX_REVIEWS = 10_000
MAX_DAYS = 36_500
MAX_ID_LEN = 64
_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
BUSINESS_FIELDS = frozenset({"business_id", "reviews"})
REVIEW_FIELDS = frozenset({"review_id", "days_ago", "stars", "owner_reply_after_days"})

CLASSES = ("review_recency_gap", "review_low_reply_rate", "review_slow_reply", "review_star_trend_down",
           "review_burst")
FLAG_ONLY = frozenset({"review_burst"})

FINDING_TEXT = {
    "review_recency_gap": "No new organic review in the last 90 days.",
    "review_low_reply_rate": "The owner replied to fewer than 30% of organic reviews from the last 730 days.",
    "review_slow_reply": "The owner's median reply time on organic reviews is more than 7 days.",
    "review_star_trend_down": ("Organic reviews from the last 180 days average 2.5 stars or fewer, against 4.0 or "
                               "more for older organic reviews."),
    "review_burst": ("Ten or more reviews landed within 3 days: possible fake reviews. They are set aside and not "
                     "scored; a person checks them before anything is done about them."),
}
NOT_MEASURED_TEXT = {
    "competitors_not_measured": ("Competitor comparison was not measured: the input holds no map-pack or competitor "
                                 "data, so no competitor is named, ranked or compared."),
    "no_organic_reviews": ("No organic review in the last 730 days, so reply rate, reply speed and star trend were "
                           "not measured; a person checks the profile."),
    "no_replies": "No organic review has an owner reply, so reply speed was not measured.",
    "star_trend_needs_both_windows": ("Star trend needs organic reviews both from the last 180 days and from before "
                                      "that; one side is empty, so it was not measured."),
}
ANOMALY_TEXT = {
    "reply_dated_after_scan": ("An owner reply is dated after the scan (its delay is longer than the review's age); "
                               "it is counted as a reply, and a person checks these dates."),
}
ALLOWED_TEXTS = frozenset(FINDING_TEXT.values()) | frozenset(NOT_MEASURED_TEXT.values()) | \
    frozenset(ANOMALY_TEXT.values())

# The FTC screen: gating (asking only some customers, or only for good reviews), incentives (anything offered for a
# review) and suppression (steering or removing unhappy reviews). Read on the NFKC, case-folded text.
_FTC = re.compile(
    r"\bgat(?:e|es|ed|ing)\b|happy (?:customer|client|patient)|satisfied (?:customer|client|patient)|"
    r"\b(?:positive|good|great|glowing|favou?rable) reviews?\b|(?<![\d.])5[- ]?stars?\b|\bfive[- ]?stars?\b|"
    r"\bonly ask|\bask only|\bfilter|\bscreen|\bselective|\bcherry|\bsurvey|\bnps\b|\bunhappy|\bdissatisfied|"
    r"\binstead of (?:posting|reviewing|leaving)|\bprivate(?:ly)? feedback|\bcontact us (?:first|instead)|"
    r"\bincentiv|\bdiscount|\bcoupon|\bvoucher|\bgift|\bfree\b|\bfor free|\breward|\bprize|\bgiveaway|\braffle|"
    r"\bsweepstake|\bcash|\brebate|\brefund|\bcredit|\bpoints\b|%\s*off|\boff your|\$|\bin exchange|\bin return|"
    r"\bbonus|\bperk|\bcomplimentary|\bon us\b|\bon the house|\bpa(?:y|id) (?:for )?reviews?|\bbuy(?:ing)? reviews?|"
    r"\bcompensat|\bremove (?:the )?(?:negative|bad|low)|\bdelete (?:the )?(?:negative|bad|low)|\bsuppress|"
    r"\bhide (?:the )?(?:negative|bad|low)|\bask (?:them|the reviewer) to (?:change|update|remove|delete)")


def ftc_screen(text: str) -> bool:
    """True when ``text`` reads as review gating, an incentive or review suppression (a word list: it misses wordings
    it does not know)."""
    return bool(_FTC.search(unicodedata.normalize("NFKC", text).casefold()))


def _check_text_set() -> None:
    for t in ALLOWED_TEXTS:
        if type(t) is not str or ftc_screen(t):
            raise RuntimeError("an RR-S5 output sentence trips the FTC screen")


_check_text_set()


@dataclass(frozen=True)
class S5Finding:
    agent: str
    cls: str
    action: str          # "report", or "flag_not_score" for a burst
    text: str


@dataclass(frozen=True)
class ReviewHealth:
    business_id: str
    findings: tuple          # S5Finding, in CLASSES order
    metrics: dict            # a new dict on every call; never shares state with the input
    not_measured: tuple      # (reason, text) pairs
    anomalies: tuple         # (reason, text, review ids) triples


def _ident(x: object, what: str) -> str:
    if type(x) is not str or len(x) > MAX_ID_LEN or not _ID.fullmatch(x):
        raise ValueError(f"{what} must be 1-{MAX_ID_LEN} characters from A-Z a-z 0-9 . _ -")
    return x


def _int(x: object, lo: int, hi: int, what: str) -> int:
    if type(x) is not int or not lo <= x <= hi:
        raise ValueError(f"{what} must be an int from {lo} to {hi}")
    return x


def _read(business: object) -> tuple[str, list[tuple[str, int, int, object]]]:
    if type(business) is not dict:
        raise ValueError("a business must be a dict")
    keys = set(business)
    if any(type(k) is not str for k in keys):
        raise ValueError("business fields must be str")
    if "competitors" in keys:
        raise ValueError("competitor comparison is not built: a competitors field is refused, not ignored")
    if keys != BUSINESS_FIELDS:
        raise ValueError(f"a business has exactly the fields {sorted(BUSINESS_FIELDS)}")
    bid = _ident(business["business_id"], "business_id")
    reviews = business["reviews"]
    if type(reviews) is not list:
        raise ValueError("reviews must be a list")
    if len(reviews) > MAX_REVIEWS:
        raise ValueError(f"at most {MAX_REVIEWS} reviews")
    out, seen = [], set()
    for r in reviews:
        if type(r) is not dict:
            raise ValueError("each review must be a dict")
        if any(type(k) is not str for k in r) or set(r) != REVIEW_FIELDS:
            raise ValueError(f"a review has exactly the fields {sorted(REVIEW_FIELDS)}")
        rid = _ident(r["review_id"], "review_id")
        if rid in seen:
            raise ValueError("review ids must be unique")
        seen.add(rid)
        days = _int(r["days_ago"], 0, MAX_DAYS, "days_ago")
        stars = _int(r["stars"], 1, 5, "stars")
        reply = r["owner_reply_after_days"]
        if reply is not None:
            _int(reply, 0, MAX_DAYS, "owner_reply_after_days")
        out.append((rid, days, stars, reply))
    return bid, out


def _burst_days(days: list[int]) -> set[int]:
    """Every day inside some run of >= BURST_COUNT reviews spanning < BURST_SPAN_DAYS days (days sorted)."""
    marked: set[int] = set()
    j = 0
    for i in range(len(days)):
        if j < i:
            j = i
        while j + 1 < len(days) and days[j + 1] - days[i] < BURST_SPAN_DAYS:
            j += 1
        if j - i + 1 >= BURST_COUNT:
            marked.update(days[i:j + 1])
    return marked


def _dec(num: int, den: int, places: str) -> str:
    return str((Decimal(num) / Decimal(den)).quantize(Decimal(places), rounding=ROUND_HALF_EVEN))


def detect(business: dict) -> ReviewHealth:
    """Review health for one business. Malformed input raises ValueError and nothing else; the input is not
    changed."""
    try:
        bid, reviews = _read(business)
    except ValueError:
        raise
    except Exception as exc:          # a hostile key or value that cannot even be compared: unreadable
        raise ValueError("the business cannot be read") from exc
    return _judge(bid, reviews)


def _judge(bid: str, reviews: list[tuple[str, int, int, object]]) -> ReviewHealth:
    window = [r for r in reviews if r[1] <= WINDOW_DAYS]
    burst = _burst_days(sorted(r[1] for r in window))
    organic = [r for r in window if r[1] not in burst]
    replied = [r for r in organic if r[3] is not None]
    found: set[str] = set()
    not_measured = ["competitors_not_measured"]
    metrics: dict = {"window_days": WINDOW_DAYS, "reviews_in_window": len(window),
                     "burst_reviews": len(window) - len(organic), "organic_reviews": len(organic),
                     "newest_organic_days_ago": min((r[1] for r in organic), default=None),
                     "replied_organic_reviews": len(replied), "reply_rate_pct": None, "median_reply_days": None,
                     "recent_180d_reviews": 0, "recent_180d_avg_stars": None,
                     "older_reviews": 0, "older_avg_stars": None}
    if burst:
        found.add("review_burst")
    newest = metrics["newest_organic_days_ago"]
    if newest is None or newest > RECENCY_GAP_DAYS:
        found.add("review_recency_gap")
    if not organic:
        not_measured.append("no_organic_reviews")
    else:
        n, k = len(organic), len(replied)
        metrics["reply_rate_pct"] = _dec(100 * k, n, "0.1")
        if k * LOW_REPLY_RATE_DEN < LOW_REPLY_RATE_NUM * n:
            found.add("review_low_reply_rate")
        if not replied:
            not_measured.append("no_replies")
        else:
            delays = sorted(r[3] for r in replied)
            m = len(delays)
            twice_median = 2 * delays[m // 2] if m % 2 else delays[m // 2 - 1] + delays[m // 2]
            metrics["median_reply_days"] = _dec(twice_median, 2, "0.1")
            if twice_median > 2 * SLOW_REPLY_DAYS:
                found.add("review_slow_reply")
        recent = [r[2] for r in organic if r[1] <= RECENT_DAYS]
        older = [r[2] for r in organic if r[1] > RECENT_DAYS]
        metrics["recent_180d_reviews"], metrics["older_reviews"] = len(recent), len(older)
        if recent:
            metrics["recent_180d_avg_stars"] = _dec(sum(recent), len(recent), "0.01")
        if older:
            metrics["older_avg_stars"] = _dec(sum(older), len(older), "0.01")
        if not (recent and older):
            not_measured.append("star_trend_needs_both_windows")
        elif (sum(recent) * RECENT_MAX_AVG_DEN <= RECENT_MAX_AVG_NUM * len(recent)
              and sum(older) >= OLDER_MIN_AVG * len(older)):
            found.add("review_star_trend_down")
    future = tuple(sorted(r[0] for r in window if r[3] is not None and r[3] > r[1]))
    findings = tuple(S5Finding(AGENT, c, "flag_not_score" if c in FLAG_ONLY else "report", FINDING_TEXT[c])
                     for c in CLASSES if c in found)
    result = ReviewHealth(
        business_id=bid, findings=findings, metrics=metrics,
        not_measured=tuple((reason, NOT_MEASURED_TEXT[reason]) for reason in not_measured),
        anomalies=((("reply_dated_after_scan", ANOMALY_TEXT["reply_dated_after_scan"], future),) if future else ()))
    _guard_output(result)
    return result


def output_texts(result: ReviewHealth) -> list[str]:
    """Every human-readable sentence in a result."""
    return [f.text for f in result.findings] + [t for _, t in result.not_measured] + [a[1] for a in result.anomalies]


def _guard_output(result: ReviewHealth) -> None:
    """The must-never, at emit time: only fixed, screened sentences leave this agent."""
    for t in output_texts(result):
        if t not in ALLOWED_TEXTS or ftc_screen(t):
            raise RuntimeError("RR-S5 refused to emit a sentence outside its fixed, FTC-screened set")
