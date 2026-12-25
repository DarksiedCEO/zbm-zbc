"""What holds for every tenant at once: how often a host may be asked, its robots.txt, and the kill switches.

Durable on purpose: a process that crashes and restarts in a loop must still wait its turn at the site it crawls."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from arachne.store import Db
from primitives import Killed

SCHEMA = """
CREATE TABLE IF NOT EXISTS host(
  gate TEXT PRIMARY KEY, next_at REAL NOT NULL DEFAULT 0, busy_until REAL NOT NULL DEFAULT 0,
  delay REAL NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0, hard INTEGER NOT NULL DEFAULT 0) STRICT;
CREATE TABLE IF NOT EXISTS robots(
  origin TEXT PRIMARY KEY, state TEXT NOT NULL, status INTEGER, text TEXT NOT NULL, url TEXT NOT NULL,
  fetched_at REAL NOT NULL, expires REAL NOT NULL, fails INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS kill(
  scope TEXT NOT NULL, key TEXT NOT NULL, reason TEXT NOT NULL, by TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY(scope, key)) STRICT;
"""
SCOPES = ("all", "fetch", "render", "tenant", "crawl", "host")
BACKOFF_MAX = 900.0
RETRY_AFTER_MAX = 86_400.0
SOFT_DOUBLINGS = 3                 # one broken page answering 500 must not silence a healthy host for long


class Control(Db):
    def __init__(self, data_dir: Path, clock: Callable[[], float] = time.time):
        Path(data_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
        super().__init__(Path(data_dir) / "control.db", SCHEMA)
        self.con.execute("PRAGMA synchronous=NORMAL")  # a killed process loses nothing by it
        self.clock, self.kill_file = clock, Path(data_dir) / "KILL"

    # ------------------------------------------------------------------------------------------- kill switches

    def kill(self, scope: str, key: str = "", reason: str = "", by: str = "operator") -> None:
        if scope not in SCOPES:
            raise ValueError("scope")
        with self.tx() as con:
            con.execute("INSERT OR REPLACE INTO kill VALUES(?,?,?,?,?)", (scope, key, reason, by, self.clock()))
        self.one("PRAGMA wal_checkpoint(FULL)")

    def lift(self, scope: str, key: str = "") -> None:
        with self.tx() as con:
            con.execute("DELETE FROM kill WHERE scope=? AND key=?", (scope, key))

    def check(self, *, tenant: str = "", crawl: str = "", host: str = "", render: bool = False) -> None:
        """Raises Killed when any switch applies, and when the switches cannot be read."""
        if os.environ.get("ARACHNE_KILL", "0") != "0" or self.kill_file.exists():
            raise Killed("ALL")
        want = {("all", ""), ("fetch", ""), ("tenant", tenant), ("crawl", crawl), ("host", host)}
        if render:
            want.add(("render", ""))
        try:
            rows = self.all("SELECT scope, key FROM kill")
        except sqlite3.Error:
            raise Killed("SWITCHES_UNREADABLE") from None
        for row in rows:
            if (row["scope"], row["key"]) in want:
                raise Killed(row["scope"].upper())

    # ----------------------------------------------------------------------------------------------- host gate

    def reserve(self, gate: str, delay: float, hold: float) -> float:
        """0: the turn is yours for at most ``hold`` seconds, and nobody else has one. Otherwise seconds to wait."""
        now = self.clock()
        with self.tx() as con:
            con.execute("INSERT OR IGNORE INTO host(gate) VALUES(?)", (gate,))
            row = con.execute("SELECT * FROM host WHERE gate=?", (gate,)).fetchone()
            if row["busy_until"] > now:
                return min(row["busy_until"] - now, 0.05)
            ahead = row["next_at"] - now
            if 0 < ahead <= RETRY_AFTER_MAX:           # further ahead only if the wall clock was set back
                return ahead
            wait = max(delay, row["delay"])
            con.execute("UPDATE host SET busy_until=?, next_at=? WHERE gate=?", (now + hold, now + wait, gate))
        return 0.0

    def give_back(self, gate: str) -> None:
        """The turn was not used."""
        with self.tx() as con:
            con.execute("UPDATE host SET busy_until=0, next_at=0 WHERE gate=?", (gate,))

    def finish(self, gate: str, delay: float, verdict: str, base: float, retry_after: float | None = None) -> None:
        """``verdict``: "ok", "soft" (this page failed on the server) or "hard" (the host refuses or is not there)."""
        now = self.clock()
        with self.tx() as con:
            row = con.execute("SELECT * FROM host WHERE gate=?", (gate,)).fetchone()
            strikes, hard = (0, 0) if verdict == "ok" else (row["strikes"] + 1, row["hard"] + (verdict == "hard"))
            wait = max(delay, row["delay"])
            if strikes:
                doublings = hard - 1 if verdict == "hard" else min(strikes - 1, SOFT_DOUBLINGS)
                wait = max(wait, min(base * 2 ** min(doublings, 30), BACKOFF_MAX))
            if retry_after is not None:
                wait = max(wait, min(retry_after, RETRY_AFTER_MAX))
            con.execute("UPDATE host SET busy_until=0, next_at=?, strikes=?, hard=? WHERE gate=?",
                        (now + wait, strikes, hard, gate))

    def set_delay(self, gate: str, delay: float) -> None:
        """The site's crawl-delay. It holds from now: the request after robots.txt already waits."""
        with self.tx() as con:
            con.execute("INSERT OR IGNORE INTO host(gate) VALUES(?)", (gate,))
            con.execute("UPDATE host SET delay=?, next_at=max(next_at, ?) WHERE gate=?",
                        (delay, self.clock() + delay, gate))

    def host(self, gate: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM host WHERE gate=?", gate)

    def recover(self) -> None:
        """The process that held these turns is gone. The waiting times stay."""
        with self.tx() as con:
            con.execute("UPDATE host SET busy_until=0")

    # ----------------------------------------------------------------------------------------------- robots.txt

    def robots(self, origin: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM robots WHERE origin=?", origin)

    def keep_robots(self, origin: str, state: str, status: int | None, text: str, ttl: float, fails: int,
                    url: str) -> None:
        now = self.clock()
        with self.tx() as con:
            con.execute("INSERT OR REPLACE INTO robots VALUES(?,?,?,?,?,?,?,?)",
                        (origin, state, status, text, url, now, now + ttl, fails))

    def forget_robots(self, origin: str) -> None:
        with self.tx() as con:
            con.execute("DELETE FROM robots WHERE origin=?", (origin,))
