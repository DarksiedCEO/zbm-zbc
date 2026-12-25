"""``KeptFiles`` behind the job's port: a missing file and its ``Refusal`` are a no, its ``CannotSay`` (disk, damaged
file) is silence."""

from __future__ import annotations

from typing import Any, Callable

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

    def jobs(self) -> set[str]:
        return self._do("FILE", lambda: self._target.jobs())

    def left(self, job: str) -> set[tuple[str, str]]:
        return self._do("FILE", lambda: self._target.left(job))

    def trim_job(self, job: str, kind: str, sha256: str) -> None:
        self._do("FILE", lambda: self._target.trim_job(job, kind, sha256))
