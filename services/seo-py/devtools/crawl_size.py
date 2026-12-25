"""The largest crawl the upload takes, judged for real: how long it takes, how much memory, how large the annex is.

    python3 devtools/crawl_size.py [PAGES] [LINKS_PER_PAGE]

Every page links to the same dead addresses, which is the crawl with the most annex rows for its size: one row for each
link. Synthetic, offline, in this process, with an address-space limit so that it cannot take the machine down."""

from __future__ import annotations

import gzip
import io
import json
import resource
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "src"), str(HERE / "tests")]
resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 ** 3,) * 2)

import crawl_contract  # noqa: E402
import crawl_report  # noqa: E402
import crawl_rules  # noqa: E402
import crawl_support as cs  # noqa: E402
import crawl_today  # noqa: E402


def zipped(records) -> tuple[bytes, int]:
    out, size = io.BytesIO(), 0
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=5) as f:
        for r in records:
            line = json.dumps(r).encode() + b"\n"
            size += len(line)
            f.write(line)
    return out.getvalue(), size


def main(pages: int = 5000, links: int = 75) -> None:
    dead = [f"/dead-{n}" for n in range(links)]
    live = [cs.page(f"/page-{n}", tuple(dead)) for n in range(pages - links)]
    everything = live + [cs.page(p, status=503, extract=None) for p in dead]
    joined = cs.links_of(everything)
    told = cs.summary(everything)
    (packed_pages, a), (packed_links, b) = zipped(everything), zipped(joined)
    print(f"{pages} pages, {len(joined)} links: {(a + b) / 1e6:.0f} MB unpacked, "
          f"{(len(packed_pages) + len(packed_links)) / 1e6:.1f} MB packed")
    del live, everything, joined

    def streams():
        budget = [crawl_contract.UNPACKED_MAX]
        return [crawl_contract.unpacked(io.BytesIO(x), budget) for x in (packed_pages, packed_links, gzip.compress(
            json.dumps(cs.robots()).encode()))]
    start = time.process_time()

    def lap(what: str) -> None:
        nonlocal start
        rss = next(x for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("VmRSS"))
        held = int(rss.split()[1]) / 1024
        print(f"{what}: {time.process_time() - start:.1f} s of processor time, {held:.0f} MB held")
        start = time.process_time()
    lap("ready")
    crawl_contract.check_records(*streams(), told, ("acme.test",), pages)
    lap("whole and theirs")
    p, k, r = streams()
    p, k = [crawl_contract.slim(x) for x in p], [crawl_contract.slim_link(x) for x in k]
    lap("read")
    results = [crawl_rules.judge(p, k, told, crawl_rules.Client())]
    lap("crawl_rules")
    results.append(crawl_today.judge(p, k, r, told))
    lap("crawl_today")
    rows = [(n, len(data)) for data, n in crawl_report.files(crawl_report.annex(results, crawl_report.Shown()))]
    lap("annex")
    print(f"annex: {sum(n for n, _ in rows)} rows in {len(rows)} files, {sum(b for _, b in rows) / 1e6:.0f} MB, "
          f"largest file {max(b for _, b in rows) / 1e6:.1f} MB")
    print(f"most memory at any moment: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
