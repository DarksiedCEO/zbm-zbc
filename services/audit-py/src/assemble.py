"""One data folder, one process: the desk with its log and links, the kept files, and the portal's routes.

``open_desk`` is what a server start will call. The neighbours over the network and the ledger are
given in, made with the ``net_`` files: ``HttpLegal``, ``HttpCompliance``, ``HttpFinance``, ``HttpDetection`` with
``HttpOrchestrator`` behind ``StoreAudit``, ``HttpLedger``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from clock import Clock
from desk import AuditDesk
from founder import FounderGate
from kept_files import MAX_FILES, MIB, CannotSay, KeptFiles, Refusal
from ledger import Ledger
from local_parts import LocalFiles
from net_portal import Knock
from pay_desk import PortalDesk
from ports import Neighbours
from settings import Settings


@dataclass(frozen=True)
class Office:
    desk: AuditDesk
    portal: PortalDesk  # an ASGI app: mounted in this process, because the folder allows one process only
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
    knock: Knock | None = None,
    killed: Callable[[str], bool] = lambda job: False,
    settings: Settings = Settings(),
    andre: str | None = None,
    restored_from: str | None = None,
    store_mb: int | None = None,
) -> Office:
    """``store_mb``: what the kept files may be together, so that the nightly backup can take the folder."""
    limits = {} if store_mb is None else {"max_total_bytes": store_mb * MIB, "max_files": MAX_FILES}
    files = KeptFiles(data_dir, **limits)
    try:
        local = replace(near, files=LocalFiles(files, CannotSay, Refusal))
        desk = AuditDesk(
            data_dir,
            ledger,
            local,
            founder,
            clock,
            prices,
            killed,
            link_key=link_key,
            settings=settings,
            andre=andre,
            restored_from=restored_from,
        )
        try:
            return Office(desk, PortalDesk(desk.links, desk.pay, portal_token, knock), files)
        except BaseException:
            desk.close()
            raise
    except BaseException:
        files.close()
        raise
