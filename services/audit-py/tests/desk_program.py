"""The audit desk as a real program for end-to-end tests of other services: the real desk, log, links, files and portal
route behind uvicorn. Its neighbours over the network and the ledger are the stand-ins, kept in ``world.json`` beside
the data folder, so that it can be killed and started again.

``deliver FOLDER REPORT.html``: makes two paid jobs with this report; prints their tokens. The second is charged back.
``serve FOLDER PORT``: serves the portal's route; Andre's address correction ends the first link when ``FOLDER.stop``
exists."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]

from plain import plain, tagged  # noqa: E402
from standins import World, correct, order, tokens  # noqa: E402
from test_06_real_parts import RealWorld  # noqa: E402

RUNTIME = ("die", "clock", "ledger_off", "office", "point", "settings")


def save(w: World, path: Path) -> None:
    path.write_text(json.dumps(tagged({k: v for k, v in w.__dict__.items() if k not in RUNTIME})))


def load(folder: Path) -> RealWorld:
    from datetime import datetime, timezone

    from clock import FixedClock

    w = RealWorld(folder)
    path = folder.with_suffix(".world.json")
    if path.exists():
        w.__dict__.update(plain(json.loads(path.read_text())))
    w.clock = FixedClock(datetime.now(timezone.utc))
    return w


def main() -> None:
    what, folder = sys.argv[1], Path(sys.argv[2])
    w = load(folder)
    if what == "deliver":
        html = Path(sys.argv[3]).read_bytes()
        desk = w.desk()
        for audit in desk.near.audits.values():
            audit.document = lambda client, result: html
        jobs = [desk.take(order(f"order-000{i}", client=f"shop-{i}")) for i in (1, 2)]
        for job in jobs:
            w.walk(desk, job, to="DELIVERED")
            assert desk.book.jobs[job].state == "DELIVERED"
        correct(desk, jobs[1], desk.book.jobs[jobs[1]].n, "right@example.com", "TYPING_ERROR")
        w.take_back(w.invoice(desk, jobs[1]), "charged_back")
        desk.tick()
        w.close()
        save(w, folder.with_suffix(".world.json"))
        print(json.dumps(tokens(w)))
        return
    import uvicorn

    desk = w.desk()
    stop = folder.with_suffix(".stop")
    if stop.exists():
        job = next(iter(desk.book.jobs))
        correct(desk, job, desk.book.jobs[job].n, "right@example.com", "TYPING_ERROR")
    save(w, folder.with_suffix(".world.json"))
    uvicorn.run(w.office.portal, host="127.0.0.1", port=int(sys.argv[3]), http="h11", access_log=False)


if __name__ == "__main__":
    main()
