"""Is this store whole? Asked by the backup's owner before a store is opened again, and by whoever restored one.

Green: the log's chain holds on the disk, the ledger has exactly its lines, and every kept file is what its name says,
with none missing that an order still needs. Nothing is changed by asking."""

from __future__ import annotations

from desk import AuditDesk
from ledger import LedgerSilent
from ports import No, Silent


def check(desk: AuditDesk) -> dict:
    journal, problems = desk.journal, []
    with journal.lock:  # the owner asks while the worker rests; at any other time everybody waits a moment
        if journal.broken:
            problems.append(journal.broken)
        if not journal.checked:
            problems.append("NOT_CHECKED_YET")
        if desk.log.fault or not desk.log.verify():
            problems.append("LOG_NOT_WHOLE")
        try:
            if desk.log.read_pending() is not None:
                problems.append("A_LINE_IS_NOT_FINISHED")
            else:
                wrong, _, _ = journal.compare()
                problems += [wrong] if wrong else []
        except LedgerSilent:
            problems.append("LEDGER_SILENT")
        files, missing = 0, 0
        for j in list(desk.book.jobs.values()):
            need = {("order", j.order_sha), ("result", j.result_sha), ("contact", j.contact_sha)} if j.open else set()
            need |= {("report", j.report_sha)} if not j.wiped else set()
            try:
                there = desk.near.files.left(j.id)
                missing += len({n for n in need if n[1]} - there)
                for kind, name in there:
                    files += 1
                    desk.near.files.get(j.id, kind, name)
            except (No, Silent):
                missing += 1
        if missing:
            problems.append("FILES_NOT_WHOLE")
    return {
        "status": "red" if problems else "green",
        "problems": list(dict.fromkeys(problems)),
        "lines": len(desk.log),
        "files": files,
        "log": journal.branch,
    }
