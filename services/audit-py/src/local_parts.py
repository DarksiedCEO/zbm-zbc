"""Lane D's ``KeptFiles`` and ``ReportLinks`` behind the job's ports: a missing file and their ``Refusal`` are a no,
their ``CannotSay`` (disk, damaged file) is silence. The two exception classes are given in, so this file imports
nothing of theirs."""

from __future__ import annotations

from typing import Any, Callable

from clock import parse_iso
from ports import No, Silent


class _Local:
    def __init__(self, target: Any, cannot_say: type[Exception], refusal: type[Exception]):
        self._target, self._cannot_say, self._refusal = target, cannot_say, refusal

    def _do(self, why: str, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except self._cannot_say:
            raise Silent(why + "_SILENT") from None
        except self._refusal:
            raise No(why + "_REFUSED") from None


class LocalFiles(_Local):
    def put(self, job: str, kind: str, data: bytes) -> str:
        return self._do("FILE", lambda: self._target.put(job, kind, data))

    def get(self, job: str, kind: str, sha256: str) -> bytes:
        data = self._do("FILE", lambda: self._target.get(job, kind, sha256))
        if data is None:
            raise No("FILE_GONE")
        return data

    def delete_job(self, job: str) -> None:
        self._do("FILE", lambda: self._target.delete_job(job))


class LocalLinks(_Local):
    def mint(self) -> str:
        return self._do("LINK", lambda: self._target.mint())

    def publish(self, token: str, job: str, report_sha256: str, expires_at: str) -> None:
        self._do("LINK", lambda: self._target.publish(token, job, report_sha256, parse_iso(expires_at)))

    def revoke(self, job: str) -> None:
        self._do("LINK", lambda: self._target.revoke(job))

    def forget(self, job: str) -> None:
        self._do("LINK", lambda: self._target.forget(job))
