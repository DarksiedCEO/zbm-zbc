"""
Quiet hours for front-desk text-backs (Lane F, RR-F2): the federal window plus a per-state table, read from
``frontdesk_quiet_hours.json`` (data, with a source note per state; every entry UNVERIFIED until counsel checks it).

``check(state, local)`` answers whether a text may go out at ``local`` (an aware datetime in the RECIPIENT's zone)
and, when it may not, the next local instant it may. Rules:

- The window is the intersection of the federal window and the state's window for that weekday ([start, end)).
- A day whose window is null (a Sunday ban) or a federal holiday where the state bans holidays has no window.
- ``state`` is a two-letter code. None (not known) applies the strictest composite of every entry: fail closed. A
  code that is not a US state, DC or territory is unreadable: treated as unknown (strictest), never as "no rule".
- A send needs ``margin_seconds`` (the 30 s send deadline) inside the window, so a text never lands after the end.
- The table is loaded and validated once at import; a malformed table raises at import (the service does not start).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

TABLE_PATH = Path(__file__).with_name("frontdesk_quiet_hours.json")
DAYS = ("mon_fri", "sat", "sun")
_HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
US_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
    "OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI GU AS MP".split())
STRICTEST = "strictest_composite"


@dataclass(frozen=True)
class Window:
    """One day's rule: (start, end) in minutes after local midnight, or None for no texts that day."""

    mon_fri: Optional[tuple[int, int]]
    sat: Optional[tuple[int, int]]
    sun: Optional[tuple[int, int]]
    holidays_banned: bool


@dataclass(frozen=True)
class QuietDecision:
    """Whether a text may go now, the rule applied, its verification status and the next allowed local instant."""

    allowed: bool
    rule: str                           # "federal", "federal+<ST>" or STRICTEST
    status: str                         # "UNVERIFIED" for every entry until counsel checks the table
    next_allowed: Optional[datetime]    # local, when not allowed


def _minutes(raw: object) -> int:
    m = _HHMM.fullmatch(raw) if isinstance(raw, str) else None
    if m is None:
        raise ValueError(f"bad time in the quiet-hours table: {raw!r}")
    return int(m.group(1)) * 60 + int(m.group(2))


def _window(entry: dict) -> Window:
    days = []
    for d in DAYS:
        raw = entry.get(d)
        if raw is None:
            days.append(None)
            continue
        if not isinstance(raw, list) or len(raw) != 2:
            raise ValueError("a day's window must be [start, end] or null")
        start, end = _minutes(raw[0]), _minutes(raw[1])
        if not start < end:
            raise ValueError("a window must start before it ends")
        days.append((start, end))
    if entry.get("holidays") not in ("banned", "allowed"):
        raise ValueError("holidays must be 'banned' or 'allowed'")
    for k in ("citation", "status"):
        if not isinstance(entry.get(k), str) or not entry[k]:
            raise ValueError(f"every entry needs {k}")
    if not isinstance(entry.get("sources"), list) or not entry["sources"]:
        raise ValueError("every entry needs at least one source")
    return Window(days[0], days[1], days[2], entry["holidays"] == "banned")


def _intersect(a: Window, b: Window) -> Window:
    def day(x: Optional[tuple[int, int]], y: Optional[tuple[int, int]]) -> Optional[tuple[int, int]]:
        if x is None or y is None:
            return None
        s, e = max(x[0], y[0]), min(x[1], y[1])
        return (s, e) if s < e else None
    return Window(day(a.mon_fri, b.mon_fri), day(a.sat, b.sat), day(a.sun, b.sun),
                  a.holidays_banned or b.holidays_banned)


def load(path: Path = TABLE_PATH) -> tuple[Window, dict[str, Window], Window, dict[str, str]]:
    """(federal, per-state windows intersected with federal, strictest composite, status per rule)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    federal = _window(raw["federal"])
    states: dict[str, Window] = {}
    status = {"federal": raw["federal"]["status"]}
    strictest = federal
    for code, entry in raw["states"].items():
        if code not in US_CODES:
            raise ValueError(f"not a US state code: {code!r}")
        states[code] = _intersect(federal, _window(entry))
        status[code] = entry["status"]
        strictest = _intersect(strictest, states[code])
    status[STRICTEST] = "UNVERIFIED"
    return federal, states, strictest, status


FEDERAL, STATES, STRICTEST_WINDOW, STATUS = load()


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def federal_holidays(year: int) -> frozenset[date]:
    """US federal holidays (5 U.S.C. 6103), both the actual date and the observed weekday for the fixed-date ones."""
    fixed = [date(year, 1, 1), date(year, 6, 19), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    out = set(fixed)
    for d in fixed:
        if d.weekday() == 5:
            out.add(d - timedelta(days=1))
        elif d.weekday() == 6:
            out.add(d + timedelta(days=1))
    if date(year + 1, 1, 1).weekday() == 5:
        out.add(date(year, 12, 31))       # next New Year's Day observed on this year's Friday
    out.update({_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _last_weekday(year, 5, 0),
                _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 10, 0, 2), _nth_weekday(year, 11, 3, 4)})
    return frozenset(out)


def _day_window(w: Window, d: date) -> Optional[tuple[int, int]]:
    if w.holidays_banned and d in federal_holidays(d.year):
        return None
    return w.sun if d.weekday() == 6 else w.sat if d.weekday() == 5 else w.mon_fri


def rule_for(state: Optional[str]) -> tuple[str, Window]:
    """The rule name and window for a recipient state (None or unreadable: the strictest composite)."""
    if isinstance(state, str) and state in US_CODES:
        if state in STATES:
            return f"federal+{state}", STATES[state]
        return "federal", FEDERAL
    return STRICTEST, STRICTEST_WINDOW


def check(state: Optional[str], local: datetime, margin_seconds: int = 30) -> QuietDecision:
    """May a text go at ``local`` (aware, recipient's zone)? ``margin_seconds`` must also fit before the end."""
    if local.tzinfo is None:
        raise ValueError("local must be an aware datetime in the recipient's zone")
    rule, w = rule_for(state)
    status = STATUS.get(rule.split("+")[-1], STATUS[STRICTEST]) if rule != STRICTEST else STATUS[STRICTEST]
    day = _day_window(w, local.date())
    secs = local.hour * 3600 + local.minute * 60 + local.second
    if day is not None and day[0] * 60 <= secs and secs + margin_seconds <= day[1] * 60:
        return QuietDecision(True, rule, status, None)
    return QuietDecision(False, rule, status, next_allowed(w, local))


def next_allowed(w: Window, local: datetime) -> Optional[datetime]:
    """The next local window start after ``local`` (today's if still ahead), within 14 days; None if there is none."""
    for k in range(15):
        d = local.date() + timedelta(days=k)
        day = _day_window(w, d)
        if day is None:
            continue
        start = datetime(d.year, d.month, d.day, day[0] // 60, day[0] % 60, tzinfo=local.tzinfo)
        if start > local:
            return start
    return None
