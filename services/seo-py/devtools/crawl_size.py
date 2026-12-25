"""What one crawl costs, judged by the real child process under its real limits.

    python3 devtools/crawl_size.py links [PAGES] [LINKS_PER_PAGE]
    python3 devtools/crawl_size.py text [PAGES] [WORDS_PER_PAGE]

``links``: every page links to the same dead addresses, the crawl with the most annex rows for its size. ``text``: every
page has its own words, the crawl that needs the most memory for its size. Synthetic and offline."""

from __future__ import annotations

import gzip
import json
import random
import resource
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "src"), str(HERE / "tests")]

import crawl_judge  # noqa: E402
import crawl_support as cs  # noqa: E402
from crawl_contract import CrawlRefused  # noqa: E402


def linked(pages: int, links: int):
    dead = [f"/dead-{n}" for n in range(links)]
    yield from (cs.page(f"/page-{n}", tuple(dead)) for n in range(pages - links))
    yield from (cs.page(p, status=404, extract=None) for p in dead)


def written(pages: int, words: int):
    chance = random.Random(1)                                      # noqa: S311 - test data, the same every time
    known = ["".join(chance.choices("abcdefghijklmnopqrstuvwxyz", k=chance.randint(3, 10))) for _ in range(30_000)]
    for n in range(pages):
        p = cs.page(f"/page-{n}")
        block = p["extract"]["blocks"][0] | {"place": "content", "kind": "text"}
        p["extract"]["blocks"] = [block | {"text": " ".join(chance.choices(known, k=words))}]
        yield p


def main(kind: str = "links", pages: int = 5000, each: int = 100) -> None:
    make = {"links": linked, "text": written}[kind]
    size = count = 0
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as a, tempfile.TemporaryFile() as b, \
            tempfile.TemporaryFile() as c:
        with gzip.GzipFile(fileobj=a, mode="wb", compresslevel=5) as to_pages, \
                gzip.GzipFile(fileobj=b, mode="wb", compresslevel=5) as to_links:
            for p in make(pages, each):
                line = json.dumps(p).encode() + b"\n"
                size += to_pages.write(line)
                for x in cs.links_of([p]):
                    x["to_status"] = 404
                    size += to_links.write(json.dumps(x).encode() + b"\n")
                    count += 1
        c.write(cs.packed([cs.robots()]))
        told = cs.summary([cs.page("/")])
        told |= {"pages": pages, "records": told["records"] | {"pages": pages, "links": count, "robots": 1}}
        for f in (a, b, c):
            f.flush()
        print(f"{kind}: {pages} pages, {count} links, {size / 1e6:.0f} MB unpacked, "
              f"{(a.tell() + b.tell()) / 1e6:.1f} MB packed", flush=True)
        begun = time.monotonic()
        try:
            done = crawl_judge.apart(dict(zip(crawl_judge.STREAMS, (a, b, c), strict=True)), {
                "summary": told, "domains": ["acme.test"], "pages_max": pages, "facts": None, "on_ledger": False,
                "annex": str(Path(folder) / "annex")}, lambda _child: None)
        except CrawlRefused as exc:
            print(f"refused: {exc.code}, {exc.why}")
        else:
            files = done["result"]["annex"]
            stored = sum(f.stat().st_size for f in (Path(folder) / "annex").iterdir())
            print(f"judged; annex: {sum(x['rows'] for x in files)} rows in {len(files)} files, "
                  f"{sum(x['bytes'] for x in files) / 1e6:.0f} MB, stored as {stored / 1e6:.1f} MB, "
                  f"largest {max(x['bytes'] for x in files) / 1e6:.1f} MB")
        used = resource.getrusage(resource.RUSAGE_CHILDREN)
        print(f"child: {used.ru_maxrss / 1024:.0f} MB at most, {used.ru_utime + used.ru_stime:.0f} s of processor "
              f"time, {time.monotonic() - begun:.0f} s on the clock; this process: "
              f"{resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:2], *map(int, sys.argv[2:]))
