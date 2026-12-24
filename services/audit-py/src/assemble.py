"""One data folder, one process: the desk, the kept files, the links and the portal's route, on the same disk.

``open_desk`` is what a server start will call. The seven neighbours over the network and the ledger are given in."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from clock import Clock
from desk import AuditDesk
from founder import FounderGate
from kept_files import CannotSay, KeptFiles, Refusal
from ledger import Ledger
from local_parts import LocalFiles, LocalLinks
from ports import Neighbours
from report_desk import ReportDesk
from report_links import ReportLinks


@dataclass(frozen=True)
class Office:
    desk: AuditDesk
    portal: ReportDesk  # an ASGI app: mounted in this process, because the folder allows one process only
    files: KeptFiles

    def close(self) -> None:
        self.desk.close()
        self.files.close()


def open_desk(
    data_dir: str,
    ledger: Ledger,
    near: Neighbours,
    founder: FounderGate,
    clock: Clock,
    prices: Mapping[str, str],
    *,
    link_key: bytes,
    portal_token: str,
    killed: Callable[[str], bool] = lambda job: False,
) -> Office:
    files = KeptFiles(data_dir)
    try:
        links = ReportLinks(files, link_key, now=clock.now)
        portal = ReportDesk(links, portal_token)
        local = replace(near, files=LocalFiles(files, CannotSay, Refusal), links=LocalLinks(links, CannotSay, Refusal))
        return Office(AuditDesk(data_dir, ledger, local, founder, clock, prices, killed), portal, files)
    except BaseException:
        files.close()
        raise
