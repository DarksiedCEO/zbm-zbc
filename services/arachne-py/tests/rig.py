"""A whole crawler over local sites. Run as a program it crawls until it is killed: the crash tests' victim."""

from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path


class Rig:
    def __init__(self, folder, sites, delay=0, **door):
        from arachne.engine import open_stores
        from arachne.outbound import Loopback, Outbound
        from arachne.readers import Reader
        from arachne.store import TenantStore
        self.lock, self.control = open_stores(Path(folder))
        self.store = TenantStore(Path(folder), "acme")
        self.repeated = self.store.recover()
        self.door = Outbound(self.control, **{"min_delay": delay, "timeout_s": 2, "backoff": 0.01,
                                              "loopback": Loopback(sites), **door})
        self.reader = Reader()

    def new(self, seed="http://shop.test/", hosts=("shop.test",), previous=None, **config):
        from arachne.config import Config
        from arachne.urls import parse
        return self.store.create_crawl(parse(seed), list(hosts), Config(**config).as_dict(), previous)

    def crawl(self, crawl, **kw):
        from arachne.engine import Crawl
        return Crawl(self.store, self.door, crawl, self.reader, **kw)

    def go(self, workers=2, **config):
        crawl = self.new(**config)
        return crawl, self.crawl(crawl).run(workers)

    def rows(self, crawl, kind="PAGE"):
        return {r["key"].removeprefix("http://shop.test"): dict(r) for r in
                self.store.all("SELECT * FROM url WHERE crawl=? AND kind=?", crawl, kind)}

    closed = False

    def close(self):
        if self.closed:                                    # by a test that lets another process work here
            return
        self.closed = True
        self.reader.close()
        self.store.close()
        self.control.close()
        self.lock.close()


def main():
    """rig.py FOLDER SITES CRAWL FAULT NTH: die by SIGKILL at the NTH time the named point is passed."""
    folder, sites, crawl, fault, nth = sys.argv[1:]
    left = [int(nth)]

    def die(point):
        if point == fault:
            left[0] -= 1
            if left[0] == 0:
                os.kill(os.getpid(), signal.SIGKILL)
    rig = Rig(folder, json.loads(sites))
    print(rig.crawl(crawl, fault=die).run(1))
    rig.close()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    main()
