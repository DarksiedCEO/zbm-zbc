"""One finished crawl is judged in a process of its own, so that no crawl can take the service down.

What a crawl costs depends on its text and links and cannot be told from its size. The child may hold ``MEMORY_MAX``
and run for ``SECONDS_MAX``; a crawl that needs more is refused, never judged in part. The child gets the nameless
files, the job and the annex folder: no setting, token or connection. It ends with the service, however that ends."""

from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

import annex_store
import crawl_contract
import crawl_report
import crawl_rules
import crawl_today
import crawl_unseen
from crawl_contract import STREAMS, CrawlRefused
from places import where

MEMORY_MAX = 1024 ** 3                      # address space, so a little more than what is really held
SECONDS_MAX = 10 * 60
TOO_HEAVY = "CRAWL_TOO_HEAVY"


class JudgeBroke(RuntimeError):
    """The child failed for a reason that is ours. Says the place, never a value."""


def judge(files: dict[str, BinaryIO], job: dict) -> dict:
    """Read twice: once to see that the crawl is whole and this client's, once to judge it."""
    summary, facts = job["summary"], job["facts"]
    got = crawl_contract.check_records(*_streams(files), summary, tuple(job["domains"]), job["pages_max"])
    pages, links, robots = _streams(files)
    held, joined = [crawl_contract.slim(r) for r in pages], [crawl_contract.slim_link(r) for r in links]
    client = crawl_rules.Client() if facts is None else crawl_rules.Client(
        tuple(facts["name"]), tuple(facts["number"]), tuple(crawl_rules.Place(*p) for p in facts["address"]))
    try:
        results = [crawl_rules.judge(held, joined, summary, client, findings_max=None, pages_max=None),
                   crawl_today.judge(held, joined, robots, summary)]
    except (LookupError, TypeError, AttributeError, ValueError) as exc:
        if isinstance(exc, CrawlRefused):
            raise
        # a record that lacks what the contract promises inside ``extract``
        raise CrawlRefused("CRAWL_RECORD_INVALID", f"{type(exc).__name__} at {where(exc)}") from None
    gap = crawl_unseen.unseen(held)
    results = crawl_unseen.told(results, gap)
    shown = crawl_report.Shown()
    annex = annex_store.write(Path(job["annex"]), crawl_report.files(crawl_report.annex(results, shown)))
    told = {"crawl_id": summary["crawl_id"], "day": summary["finished_at"][:10], "complete": summary["complete"],
            "pages": got.pages, "pages_read": summary["pages"], "oldest_page": got.oldest_page,
            "on_ledger": job["on_ledger"], "refused": len(gap.refused), "closed": gap.closed, "read": gap.read}
    compared = facts and facts | {"address": [", ".join(filter(None, p)) for p in facts["address"]]}
    return {"result": crawl_report.record(results, told, compared, annex, shown.withheld), "received": {
        "records": got.records, "pages": got.pages, "links": got.links, "robots": got.robots,
        "on_ledger": told["on_ledger"], "oldest_page": got.oldest_page, "unanchored": got.unanchored,
        "unknown_fields": list(got.unknown_fields)}}


def _streams(files: dict[str, BinaryIO]) -> list:
    budget = [crawl_contract.UNPACKED_MAX]
    for f in files.values():
        f.seek(0)
    return [crawl_contract.unpacked(files[name], budget) for name in STREAMS]


def apart(files: dict[str, BinaryIO], job: dict, started: Callable[[subprocess.Popen], None]) -> dict:
    """``judge`` in the child. CrawlRefused and OSError come back as themselves, anything else as JudgeBroke."""
    fds = [files[name].fileno() for name in STREAMS]
    ends, held = os.pipe()                  # ``held`` is open in the service only: when it is gone, the child ends
    try:
        child = subprocess.Popen(
            [sys.executable, "-B", "-s", __file__, str(MEMORY_MAX), str(ends), *map(str, fds)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pass_fds=(ends, *fds),
            env={"PATH": os.defpath, "MALLOC_ARENA_MAX": "1"})
        with child:
            try:
                started(child)
                out, _ = child.communicate(json.dumps(job).encode(), timeout=SECONDS_MAX)
            except subprocess.TimeoutExpired:
                raise CrawlRefused(TOO_HEAVY, "it took too long") from None
            finally:
                child.kill()
    finally:
        os.close(ends)
        os.close(held)
    if child.returncode < 0:
        raise CrawlRefused(TOO_HEAVY, f"the system ended it with signal {-child.returncode}")
    try:
        kind, *told = json.loads(out)
    except ValueError:
        raise JudgeBroke(f"no answer, exit {child.returncode}") from None
    if kind == "judged":
        return told[0]
    if kind == "refused":
        raise CrawlRefused(*told)
    if kind == "store":
        raise OSError("the annex could not be written")
    raise JudgeBroke(told[0])


def _child(memory: int, ends: int, *fds: int) -> None:
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")     # if the machine runs out, this process goes first
    except OSError:
        pass                                                    # not Linux; the limit above holds all the same
    threading.Thread(target=_end_with_the_service, args=(ends,), daemon=True).start()
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    try:
        job = json.load(sys.stdin.buffer)
        files = {name: open(fd, "rb", buffering=0) for name, fd in zip(STREAMS, fds, strict=True)}
        answer = ["judged", judge(files, job)]
    except MemoryError:
        answer = ["refused", TOO_HEAVY, "it needs too much memory"]
    except CrawlRefused as exc:
        answer = ["refused", exc.code, exc.why]
    except OSError:
        answer = ["store"]
    except Exception as exc:
        answer = ["broke", f"{type(exc).__name__} at {where(exc)}"]
    sys.stdout.write(json.dumps(answer))


def _end_with_the_service(ends: int) -> None:
    os.read(ends, 1)
    os._exit(1)


if __name__ == "__main__":
    _child(*map(int, sys.argv[1:]))
