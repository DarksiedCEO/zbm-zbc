"""Andre hears of each cause once, by mail (ADR 0056, "Alerts").

The log says what is owed: each ``alert`` and ``desk_alert`` is one cause. The view says what still stands: a cause
that is gone before its mail is not told, but for those that happen once and stay true (``ONCE``). A mail is a record
first (``andre_mail``: number and items), then it goes out under a key made of that number, then its answer is a record
(``andre_told``). So after a crash between them the same mail goes out again under the same key, which the provider
knows for a day. If nobody can say for a day whether it went out, its causes are owed again: told twice is better than
never told. At most one mail an hour, with everything new in it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from book import Book
from errors import LookAgain, Unavailable
from journal import Journal
from ports import Mail, No, Silent
from worker import sow_number

ONCE = frozenset(
    {
        "STORE_CANNOT_BE_READ",
        "SITE_CANNOT_BE_READ",
        "REFUSAL_NOT_SENT",
        "SITE_REFUSAL_NOT_SENT",
        "REMINDER_NOT_SENT",
        "NOTICE_NOT_SENT",
        "ORDERS_REFUSED",
        "WIPED_FILES_CAME_BACK",
        "CLOCK_UNSURE",
    }
)
GAP = 3600.0  # seconds between two mails
RETRY = (60.0, 300.0, 900.0, 3600.0)
KEY_LIFE = timedelta(hours=23)
AFTER_A_NO = 6 * 3600.0
UNTOLD = 24 * 3600.0  # after so long without a yes ``health`` turns red


class Teller:
    def __init__(
        self,
        journal: Journal,
        book: Book,
        mail: Mail,
        to: str | None,
        stands: Callable[[str | None, str], tuple | None],
    ):
        self.journal, self.book, self.mail, self.to, self.stands = journal, book, mail, to, stands
        self._next = 0.0  # ``counted()``
        self._misses = 0
        self._since: float | None = None  # when the first try without a yes was

    def trouble(self) -> str | None:
        late = self._since is not None and self.journal.time.counted() - self._since > UNTOLD
        return "ANDRE_IS_NOT_TOLD" if late else None

    def tick(self) -> None:
        now = self.journal.time.counted()
        if self.to is None or now < self._next or not self.journal.time.sure:
            return
        try:
            if self.book.andre_mail is None and not self._begin():
                return
            self._send(now)
        except (Unavailable, LookAgain):
            self._next = now + RETRY[0]  # no record, no mail

    def _begin(self) -> bool:
        items = []
        for job, cause in self.book.owed:
            now = self.stands(job, cause)
            if now is not None or cause in ONCE:
                items.append([job, cause, now[0] if now else None])
        if items:
            self.journal.commit("andre_mail", {"n": self.book.andre_mails + 1, "items": items[:50]})
        return bool(items)

    def _send(self, now: float) -> None:
        m = self.book.andre_mail
        assert m is not None
        if m.at is not None and self.journal.time.now() - m.at >= KEY_LIFE:
            return self._answer(m.n, False, "OUTCOME_UNKNOWN", now + RETRY[0])
        items = [[sow_number(job) if job else None, cause, detail] for job, cause, detail in m.items]
        body = {"to": self.to, "kind": "for_andre", **self.mail.compose("for_andre", {"items": items})}
        self._since = self._since if self._since is not None else now
        try:
            self.mail.send(f"andre:{self.journal.log.epoch}:{m.n}", body)
        except Silent:
            self._next = now + RETRY[min(self._misses, len(RETRY) - 1)]
            self._misses += 1
        except No as no:
            # other words under the same key: it was taken before, and a new version of this program writes it otherwise
            taken = no.code == "KEY_USED"
            self._answer(m.n, taken, no.code, now + (GAP if taken else AFTER_A_NO))
        else:
            self._answer(m.n, True, "", now + GAP)

    def _answer(self, n: int, told: bool, why: str, then: float) -> None:
        self.journal.commit("andre_told", {"n": n, "told": told, "code": why})
        self._next, self._misses = then, 0
        if told:
            self._since = None
