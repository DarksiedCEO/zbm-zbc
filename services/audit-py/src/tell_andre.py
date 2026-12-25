"""Andre hears of each cause once, by mail (ADR 0056, "Alerts").

The log says what is owed: each ``alert`` and ``desk_alert`` is one cause. A mail says what is true when it goes: before
EVERY try each order in it is looked at once more, and the facts of each cause are taken anew: does it stand, its
detail, the word for the money (``money_line``), whether the order's days run. A cause that is gone is not told, but for
those that happen once and stay true (``causes.ONCE``).

A mail is a record first (``andre_mail``: number and facts), then it goes out under a key made of that number, then its
answer is a record (``andre_told``). The same facts go out again under the same key, which the provider knows for a day.
Other facts never do: that number is given up, and the next mail, under its own key, says what is so now. If nobody can
say for a day whether a mail went out, its causes are owed again: told twice is better than never told. At most one mail
an hour, with everything new in it."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import order_number
from book import Book
from errors import LookAgain, Unavailable
from journal import Journal
from ports import Mail, No, Silent

GAP = 3600.0  # seconds between two mails
RETRY = (60.0, 300.0, 900.0, 3600.0)
KEY_LIFE = timedelta(hours=23)
AFTER_A_NO = 6 * 3600.0
UNTOLD = 24 * 3600.0  # after so long without a yes ``health`` turns red
MOST = 50  # causes in one mail


class Teller:
    def __init__(
        self,
        journal: Journal,
        book: Book,
        mail: Mail,
        to: str | None,
        stands: Callable[[str | None, str], bool],
        facts: Callable[[str | None, str], list],
        look: Callable[[str], None],
    ):
        """``stands``: from the last look, without asking anybody. ``facts``: for a mail that goes out now."""
        self.journal, self.book, self.mail, self.to = journal, book, mail, to
        self.stands, self.facts, self.look = stands, facts, look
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
            m = self.book.andre_mail
            if m is not None:
                if m.at is not None and self.journal.time.now() - m.at >= KEY_LIFE:
                    return self._answer(m.n, False, "OUTCOME_UNKNOWN", now + RETRY[0])
                if self._now_of([(i[0], i[1]) for i in m.items]) != m.items:
                    self.journal.commit("andre_told", {"n": m.n, "told": False, "code": "FACTS_CHANGED"})
                    m = None
            if m is None:
                with self.journal.lock:  # a press on another thread may add to it
                    owed = list(self.book.owed)
                items = self._now_of(owed)[:MOST]
                if not items:
                    return
                self.journal.commit("andre_mail", {"n": self.book.andre_mails + 1, "items": items})
            self._send(now)
        except (Unavailable, LookAgain):
            self._next = now + RETRY[0]  # no record, no mail

    def _now_of(self, causes: list[tuple[str | None, str]]) -> list[list]:
        """The facts of those that stand, after a new look at each of their orders."""
        maybe = [(job, cause) for job, cause in causes if self.stands(job, cause)]
        for job in dict.fromkeys(job for job, _ in maybe if job is not None):
            self.look(job)
        return [[job, *self.facts(job, cause)] for job, cause in maybe if self.stands(job, cause)]

    def _send(self, now: float) -> None:
        m = self.book.andre_mail
        assert m is not None
        items = [[order_number.of(job) if job else None, *facts] for job, *facts in m.items]
        body = {"to": self.to, "kind": "for_andre", **self.mail.compose("for_andre", {"items": items})}
        self._since = self._since if self._since is not None else now
        try:
            self.mail.send(f"andre:{self.journal.branch}:{m.n}", body)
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
