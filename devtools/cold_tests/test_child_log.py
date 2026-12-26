"""Red team 30, R30-NEM-2 and 4: an application may print as much as it likes. One day of access lines (262144 bytes) used to make every clean stop an unclean one."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path  # noqa: F401
import child_log
import owner
from child_log import ChildLog, prune
from dependency_relay import Authority
from owner_wire import Refused

NONCE, EPOCH = "e" * 32, "owner-1"
APPLICATION = """import json,os,signal,sys
def end(*a):
 print('x'*70000);print('PYTHON_CLEAN_SHUTDOWN '+json.dumps({'pid':os.getpid(),'instance':sys.argv[1],'member':'seo','epoch':sys.argv[2],'clean':True,'service_closed':True}),flush=True);os._exit(143)
signal.signal(15,end)
line='INFO:     127.0.0.1:1 - "GET /PYTHON_CLEAN_SHUTDOWN {} HTTP/1.1" 200 OK'
for _ in range(int(sys.argv[3])//len(line)):print(line)
sys.stdout.flush();open(sys.argv[4],'w').close()
while True:signal.pause()
"""


class Folder(unittest.TestCase):
    def setUp(self):
        self.d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def log(self, data, pieces=None):
        """What is kept of this output; pieces cuts it as a pipe may cut it."""
        log = ChildLog(self.d / "child-1.log")
        self.addCleanup(log.close)
        out = os.dup(log.write)
        log.started()
        for i in range(0, len(data), pieces or len(data) or 1):
            part = data[i:i + (pieces or len(data))]
            while part:
                part = part[os.write(out, part):]
        os.close(out)
        log.finish()
        return log


class TheLog(Folder):
    def test_only_a_line_that_begins_with_it_proves_something(self):
        good = 'ledger-rust: INSTANCE 7 %s\nledger-rust: CLEAN_SHUTDOWN {"a":1}\nPYTHON_NATIVE_READY {}\nPYTHON_CLEAN_SHUTDOWN {}\n' % NONCE
        noise = 'INFO: "GET /PYTHON_CLEAN_SHUTDOWN {} "\n CLEAN_SHUTDOWN {}\nxledger-rust: INSTANCE 1 2\n' + "y" * 40000 + "PYTHON_NATIVE_READY {}\n"
        for pieces in (None, 1000, 7):
            self.assertEqual(self.log((noise + good + noise).encode(), pieces).proof(), good)
        self.assertEqual(self.log(b"PYTHON_CLEAN_SHUTDOWN {").proof(), "")  # cut off: no line

    def test_it_is_bounded_and_the_last_text_is_there(self):
        self.log(b"line\n" * 1_000_000 + b"the end\n")
        self.assertLessEqual(sum(p.stat().st_size for p in self.d.iterdir()), 2 * child_log.PART)
        self.assertTrue((self.d / "child-1.log").read_bytes().endswith(b"the end\n"))

    def test_a_full_volume_costs_text_and_not_the_application(self):
        with patch.object(ChildLog, "keep", side_effect=OSError(28, "full")):
            self.assertEqual(self.log(b"x" * 300_000 + b"\nPYTHON_CLEAN_SHUTDOWN {}\n").proof(), "PYTHON_CLEAN_SHUTDOWN {}\n")

    def test_the_last_few_logs_stay(self):
        for i in range(1, 60):
            for name in ("child-%d.log" % i, "child-%d.old.log" % i):
                (self.d / name).touch()
                os.utime(self.d / name, (i, i))
        for name in ("owner-state.json", "child-x.log", "child-1.log.txt"):
            (self.d / name).touch()
        prune(self.d)
        self.assertEqual(sorted(p.name for p in self.d.iterdir()), sorted(["owner-state.json", "child-x.log", "child-1.log.txt"] + ["child-%d%s.log" % (i, o) for i in (57, 58, 59) for o in ("", ".old")]))
        for i in range(60, 400):
            ChildLog(self.d / ("child-%d.log" % i)).close()
        self.assertLess(len(list(self.d.iterdir())), 12)


class AStopAfterALongTime(Folder):
    def stop(self, size, seconds=30):
        (self.d / "seo").mkdir(exist_ok=True)
        (self.d / "seo/seo.lock").touch()
        (self.d / "seo/printed").unlink(missing_ok=True)
        o = object.__new__(owner.Owner)
        o._phase, o.member, o.boot, o.mutex, o.source, o.guard, o.scheduler_control, o.relay_mode, o.child_nonce, o.epoch = "CLOSED", "seo", "1" * 32, threading.RLock(), self.d / "seo", None, None, "DRAIN", NONCE, EPOCH
        o.journal, o.relay, o.log = NS(recovered=False), Authority("c" * 64, "seo", o.boot, lambda: True, None), ChildLog(self.d / "child-1.log")
        o.child = subprocess.Popen([sys.executable, "-c", APPLICATION, NONCE, EPOCH, str(size), str(self.d / "seo/printed")], stdout=o.log.write, stderr=subprocess.STDOUT, start_new_session=True)
        o.log.started()
        end = time.monotonic() + 60
        while not (self.d / "seo/printed").exists() and time.monotonic() < end:
            time.sleep(0.05)
        try:
            return o.stop(seconds)["native"]
        finally:
            if o.child is not None:
                o.child.wait(5)
            o.release_guard()

    def test_a_hundred_times_the_old_limit(self):
        for size in (0, 300_000, 26_214_400):
            with self.subTest(size), patch.object(owner, "source_inventory", lambda *a: {}):
                self.assertEqual(self.stop(size)["epoch"], EPOCH)
        self.assertLessEqual((self.d / "child-1.log").stat().st_size, child_log.PART)

    def test_no_receipt_is_still_no_clean_stop(self):
        with patch.dict(globals(), APPLICATION=APPLICATION.replace("PYTHON_CLEAN_SHUTDOWN '", "SOMETHING '")), self.assertRaises((Refused, ValueError)):
            self.stop(10)


if __name__ == "__main__":
    unittest.main()
