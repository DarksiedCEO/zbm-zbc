# ADR 0056: The audit job (`services/audit-py`)

Status: proposed (Dec 24 2026). First version, on stand-ins. Not registered in CI, not deployed, not in force.

## Context
A paid audit (store audit or site audit) passes through eight services: Legal, Compliance, Finance, detection, the orchestrator, SEO,
the portal and mail. Each has its own gate. Nothing carries one order from the first gate to the last.

## Decision
A small private service keeps one record per order and moves it through a fixed list of states. It asks the existing gates and never
approves, pays, refunds or signs.

1. **One table.** 13 states, 5 ends, 18 events: `src/states.py`. Every pair has a written answer (move, hold, stay, refuse). The worker
   acts by this table only, and the log refuses a move that is not in it.
2. **Write down before you act.** `src/journal.py`: the exact line is fsynced aside, the move and the line's anchor go to the ledger, then
   the line goes into the log, then the state changes. The ledger refuses other content under an id it holds, so a second writer or an
   old disk cannot write a different history. A line that was set aside is always completed.
3. **The gate is read in the same look as the effect.** Money and ALLOW are read before every step. An event only causes a look.
4. **Three answers.** yes, no (`No`), no answer (`Silent`), and `NotYet` when a person must act first (`src/ports.py`). No answer is
   retried with the same key and the same saved bytes. A no stands until Andre says `continue`.
5. **Andre's four acts:** `continue`, `stop`, `release`, `reject`, each with his own token for this service, the move number and, for a
   report, its sha256. `continue` asks again; it does not replace a gate. His token is never sent anywhere.
   `stop` takes hold at once, whoever is silent. A fifth act, `correct_address`, sends every later message to a new address; a report
   that already went out gets a new link, after all gates were asked again, and the old link ends first (`DELIVERED` to `DELIVERY`).
6. **Money seen is for ever.** An invoice whose money went back reads `issued` again at Finance. The job does not ask for payment twice.
7. **Private data is in files that can be deleted.** The log and the ledger carry ids, codes, hashes and times.

## Wiring in this version
`open_desk` (`src/assemble.py`) opens one data folder in one process: `KeptFiles` and `ReportLinks` (real), `ReportDesk` (the portal's
route, an ASGI app to mount in the same process) and `AuditDesk` (`src/desk.py`: `take`, `cancel`, `act`, `nudge`, `tick`, `health`).
`AuditDesk` opens the log and the lock (`store.py`), checks the log against the ledger (`journal.py`), rebuilds the jobs (`book.py`) and
runs `Worker` (`worker.py`), which calls the neighbours in `ports.py` through the two audits in `plugs.py` and the local parts in
`local_parts.py`. The neighbours over the network are stand-ins in the tests.

**Not there yet:** HTTP routes, a clock thread, a config, real clients for the eight neighbours and the ledger, sending the alerts
(they are recorded only), the notice to a paid client who waits 7 days, the outside watcher,
the backup of the sixth data folder. A store read or a scan can happen twice after a crash; that is accepted.

## Consequences
One worker, one process per data folder. If the ledger does not answer, nothing moves. If a provider does not answer for 24 hours, the job
holds and goes on by itself when it answers.
