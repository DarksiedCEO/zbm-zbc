"""Condition A of round 9, item 8: a service empties its own volume only after a restore of exactly this copy that was never opened. Every other kind of volume that
the programs can make is refused with a word, and nothing on it changes. The volumes are made by the real programs (test_a_whole_role)."""
import contextlib
import copy
import fcntl
import json
import os
import shutil
import stat
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import _runtime_path
import coordinator
import five_owners as five
import left_in_order
import original_repair
import owner_rearm
import recovery_owner_boot
import recovery_service
import repair_cli
import restore_again
import self_open
import start_over
import test_a_whole_role as whole
from owner_wire import MEMBERS, Refused, canonical
from test_a_whole_role import LOCATOR, TOKEN

ANOTHER = {**LOCATOR, "snapshot": "9" * 64}
AGAIN = ("AGAIN", "AWAY", "FRESH")


def tree(root):
    """Every name, kind, right, length and byte."""
    out = {}
    for p in [root, *sorted(root.rglob("*"))]:
        st = p.lstat()
        out[str(p.relative_to(root))] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), st.st_mtime_ns, st.st_ino, os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else sorted(x.name for x in p.iterdir()))
    return out


class Volumes(whole.TheRecovery):
    """Copies of the five volumes, each at a moment of the life of a business."""

    def setUp(self):
        self.kinds = {}
        super().setUp()

    def made(self, m):
        (self.base / m / m).mkdir(parents=True, exist_ok=True)  # as on a real volume
        return super().made(m)

    def keep(self, kind, members=MEMBERS):
        for m in members:
            shutil.copytree(self.base / m, self.base / "kept" / kind / m, symlinks=True)
        self.kinds[kind] = tuple(members)

    def said(self, root, m, locator=LOCATOR):
        """What every program says that could touch it. All of them say the same, and change nothing."""
        before = tree(root)
        words = set()
        with contextlib.suppress(Refused):
            words.add(restore_again.look(root, m, locator))
        cfg = {"member": m, "app_env": {}, "coord_token": TOKEN, "backup_password": "p" * 40, "runtime_inputs": {}, "transport_credentials": {"key_id": "k" * 25, "key": "s" * 31}}
        nobody = lambda *a, **k: self.fail("this must not be reached")  # noqa: E731
        boot = recovery_owner_boot.RestoreBoot(cfg, root=root, restore=nobody, construct=nobody, prerequisites=nobody, front=None)
        body = {"action": "recovery-restore", "member": m, "locator": locator}
        if not words:
            for ask in (lambda: restore_again.look(root, m, locator), lambda: restore_again.put_away(root, m, locator, lambda: None), lambda: boot.dispatch("/status", {**body, "boot": "discover"}),
                        lambda: boot.dispatch("/submit", {**body, "boot": boot.boot, "try": "7" * 32, "operation": "restore-" + whole.hashlib.sha256(canonical({"member": m, "locator": locator})).hexdigest()})):
                with self.assertRaises(Refused) as no:
                    ask()
                words.add(str(no.exception))
            self.assertIsNone(boot.worker)
        self.assertEqual((tree(root), len(words)), (before, 1), words)
        return words.pop()

    def judged(self, wanted):
        """Each kept volume, and a copy of it that was put back."""
        for kind, members in self.kinds.items():
            for m in members:
                for back in (False, True):
                    with self.subTest(kind, member=m, back=back):
                        root = self.base / "kept" / kind / m
                        if back:
                            shutil.copytree(root, root.with_name(m + "-back"), symlinks=True)
                            root = root.with_name(m + "-back")
                        self.assertEqual(self.said(root, m), wanted[kind][m] if type(wanted[kind]) is dict else wanted[kind])
                        self.assertNotIn(self.said(root, m, ANOTHER), AGAIN)


class NobodyElsesVolume(Volumes):
    owner_of_a_store = five.Owner

    def test_a_business_that_was_never_recovered(self):
        for m in MEMBERS:
            (self.base / m / m / "the-original").write_bytes(b"of a client")
        c = self.w.c = coordinator.Coordinator(self.base / "coordinator", TOKEN, "p" * 40, transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        self.keep("came up, and never got an order")
        for m in MEMBERS:
            root = self.base / "kept/only its store" / m
            shutil.copytree(self.base / m / m, root / m)
            (root / "control").mkdir()
        self.kinds["only its store"] = MEMBERS
        real = coordinator.Coordinator.publish
        with patch.object(coordinator.Coordinator, "publish", lambda c: (self.keep("a first start before its opening"), real(c))[1]):
            self.assertTrue(c.begin(False))
        self.keep("open since a first start")
        five_effect = five.Owner.effect

        def effect(o, action, run):
            out = five_effect(o, action, run)
            if o.member == MEMBERS[-1] and action in ("seal", "upload", "cleanup") or o.member == "ledger" and action == "retire":
                self.keep("in a backup, at " + action)
            return out
        with patch.object(five.Owner, "effect", effect):
            self.a_day(c)
        self.keep("after a backup")
        repair_cli.operator_reopen(self.client)
        self.soon(lambda: self_open.SelfOpen(c).look() == "FINE")
        self.keep("opened again by a person")
        for m in MEMBERS:
            left_in_order.leave(self.owners[m], 5)
        self.keep("ended in good order")
        self.assertEqual(len(self.kinds), 11)
        self.judged(dict.fromkeys(self.kinds, restore_again.FOREIGN))


class TheVolumesOfARecovery(Volumes):
    def test_from_its_first_opening_on(self):
        s = self.role()
        publish, line = five.Owner.effect, recovery_service.Service.line
        opened = []

        def effect(o, action, run):
            out = publish(o, action, run)
            if action == "publish":
                opened.append(o.member)
                if len(opened) < 5:
                    self.keep("%d of 5 opened" % len(opened))
            return out

        def passed(service, result):
            line(service, result)
            self.keep("everything is proved")
        with patch.object(five.Owner, "effect", effect), patch.object(recovery_service.Service, "line", passed):
            self.order()
            self.soon(lambda: s.state not in ("CHECKS", "RUNNING"))
        self.assertEqual(s.state, "OPEN")
        self.keep("recovered and open")
        self.a_day(s.co)
        self.keep("recovered, after a backup")
        repair_cli.operator_reopen(self.client)
        self.keep("recovered, opened again by a person")
        for m in MEMBERS:
            left_in_order.leave(self.owners[m], 5)
        self.keep("recovered, ended in good order")
        wanted = {kind: restore_again.OPENED for kind in self.kinds}
        wanted["everything is proved"] = "AGAIN"  # nobody has seen it open yet: only the role knows of the line, and it lets nobody be asked after it
        for n in range(1, 5):
            wanted["%d of 5 opened" % n] = {m: restore_again.OPENED if m in opened[:n] else "AGAIN" for m in MEMBERS}
        self.judged(wanted)

    def test_the_role_lost_its_volume_after_the_line(self):
        """Condition B: a fresh role with the same trigger. The services that are open refuse, nobody is touched, and all others are as they were."""
        for number in range(1, 6):
            with self.subTest(number):
                self.doCleanups()
                self.setUp()
                s, real, opened = self.role(), five.Owner.effect, []

                def effect(o, action, run, opened=opened, real=real, number=number):
                    if action == "publish" and len(opened) == number:
                        raise whole.Killed
                    if action == "publish":
                        opened.append(o.member)
                    return real(o, action, run)
                with patch.object(five.Owner, "effect", effect):
                    self.order()
                    self.soon(lambda s=s: s.state not in ("CHECKS", "RUNNING"))
                self.assertEqual((s.state, len(opened)), ("OPEN" if number == 5 else "REOPEN", number))
                self.ends(s)
                shutil.rmtree(self.base / "recover")
                self.s = None
                s = self.deployed()
                before = {m: tree(self.base / m) for m in MEMBERS}
                self.order()
                self.soon(lambda s=s: not s.worker.is_alive())
                self.assertEqual((s.state, s.tries, s.why), ("WAIT", 0, {"word": "THIS_SERVICE_WAS_OPENED_AFTER_ITS_RESTORE", "member": ",".join(MEMBERS[:number + 1])}))  # also the one whose opening was only begun
                self.assertEqual({m: tree(self.base / m) for m in MEMBERS}, before)
                self.assertEqual({m for m, o in self.owners.items() if o.front.opened}, set(opened))  # and those that are open stay open

    def test_the_role_lost_its_volume_at_the_line(self):
        """Nobody was opened, and every service says so: from the start."""
        s, real = self.role(), recovery_service.Service.line

        def line(service, result):
            real(service, result)
            raise whole.Killed
        with patch.object(recovery_service.Service, "line", line):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.ends(s)
        shutil.rmtree(self.base / "recover")
        self.s = None
        self.goes_well(self.deployed(), 1)

    def broken(self):
        """What a try that broke off before the line leaves on a volume."""
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        for m in MEMBERS:
            (self.base / m / "control/child-1.log").write_bytes(b"what it said")
            (self.base / m / "control/leftovers").mkdir()
        self.keep("a try that broke off")
        return self.base / "kept/a try that broke off"

    def test_a_volume_that_does_not_say_it_clearly(self):
        kept = self.broken()
        control = Path("control")

        def change(name, **more):
            return lambda root: (root / control / name).write_bytes(canonical({**json.loads((root / control / name).read_bytes()), **more}))

        def operation(action):
            def do(root):
                j = json.loads((root / control / "owner-state.json").read_bytes())
                j["operations"]["x"] = {"run": j["run"], "action": action, "phase": "PENDING"}
                (root / control / "owner-state.json").write_bytes(canonical(j))
            return do
        gone = lambda name: lambda root: (root / control / name).unlink()  # noqa: E731
        torn = lambda name: lambda root: (root / control / name).write_bytes((root / control / name).read_bytes()[:-3])  # noqa: E731
        link = lambda path: lambda root: (root / path).symlink_to(self.base)  # noqa: E731
        O, U, F, A = restore_again.OPENED, restore_again.UNCLEAR, restore_again.FOREIGN, restore_again.ANOTHER
        cases = [("a publication that was only begun", operation("publish"), O), ("a backup that was only begun", operation("close"), O), ("a number", change("owner-state.json", number=1), O), ("a next run", change("owner-state.json", next_run="x"), O),
                 ("a last good backup", change("owner-state.json", last_success={"run": "x"}), O), ("a last good backup of none", change("owner-state.json", last_success=None), O), ("a backup", lambda root: (root / "backup/x").mkdir(parents=True), O),
                 ("the backup folder is a link", lambda root: ((root / "backup").rmdir(), (root / "backup").symlink_to(self.base)), O), ("a file of a reopening", lambda root: (root / "control/idle-rearm.json").write_bytes(b"{}"), O), ("a note", lambda root: (root / "control/left-in-order.json").write_bytes(b"{}"), O),
                 ("no intent", gone("member-restore-intent.json"), F), ("torn intent", torn("member-restore-intent.json"), U), ("intent of another copy", change("member-restore-intent.json", catalog_sha256="0" * 64), A), ("intent of another set", change("member-restore-intent.json", set_id="cold-" + "0" * 32), A),
                 ("intent of another service", change("member-restore-intent.json", member="nobody"), U), ("no end of the restore", gone("member-restore-complete.json"), U), ("torn end", torn("member-restore-complete.json"), U), ("another end", change("member-restore-complete.json", manifest_sha256="0" * 64), U),
                 ("no control file", gone("owner-state.json"), U), ("torn control file", torn("owner-state.json"), U), ("control file of another service", change("owner-state.json", member="nobody"), U), ("an unreadable note of a removal", lambda root: (root / "control/member-restore-away.json").write_bytes(b"{"), U),
                 ("a removal for another copy", lambda root: (root / "control/member-restore-away.json").write_bytes(canonical({"schema": "member-restore-away-v1", "member": root.name.split("-")[0], "locator": ANOTHER})), A),
                 ("a link in the control folder", link("control/child-2.log"), U), ("the store is a link", lambda root: (shutil.rmtree(root / root.name.split("-")[0]), (root / root.name.split("-")[0]).symlink_to(self.base / "elsewhere")), U)]
        (self.base / "elsewhere").mkdir()
        (self.base / "elsewhere/of-somebody").write_bytes(b"x")
        def both(**more):
            return lambda root: (change("member-restore-intent.json", **more)(root), change("member-restore-complete.json", **more)(root))
        away = lambda **more: lambda root: (root / "control/member-restore-away.json").write_bytes(canonical({"schema": "member-restore-away-v1", "member": root.name.split("-")[0], "locator": LOCATOR, **more}))  # noqa: E731
        cases += [("a restore of another service", both(member="seo"), U), ("a restore with something more", both(more=1), U), ("a removal at another service", away(member="seo"), U), ("a removal with something more", away(more=1), U),
                  ("the control folder is a link", lambda root: ((root / "control").rename(root / "x"), (root / "control").symlink_to(root / "x")), U), ("the store is a file", lambda root: (shutil.rmtree(root / root.name.split("-")[0]), (root / root.name.split("-")[0]).write_bytes(b"")), U)]
        cases += [("a link in the store", lambda root: (root / root.name.split("-")[0] / "x").symlink_to(self.base / "elsewhere"), U), ("a second name of a file", lambda root: os.link(self.base / "elsewhere/of-somebody", root / root.name.split("-")[0] / "x"), U)]
        self.enterContext(patch.object(restore_again, "time", NS(sleep=lambda s: None)))
        for n, (what, spoil, word) in enumerate(cases):
            for m in ("ledger", "finance"):
                with self.subTest(what, member=m):
                    root = kept / ("%s-%d" % (m, n))
                    shutil.copytree(kept / m, root, symlinks=True)
                    self.assertEqual(restore_again.look(root, m, LOCATOR), "AGAIN")
                    spoil(root)
                    self.assertEqual(self.said(root, m), word)
        for name in ("owner-state.json", "child-1.log"):  # both are gone: the record says that there was a control file
            for p in (kept / "seo/control").glob(name):
                p.unlink()
        (kept / "seo/control/leftovers").rmdir()
        self.assertEqual(self.said(kept / "seo", "seo"), U)

    def test_an_application_replaces_a_file_while_it_is_looked_at(self):
        """R38-SPL-3. Once is no reason for a new volume."""
        root = self.broken() / "finance"
        real, times = restore_again.plain, [1]

        def plain(path, device):
            if times[0]:
                times[0] -= 1
                raise FileNotFoundError(2, "it was just replaced")
            return real(path, device)
        with patch.object(restore_again, "plain", plain):
            self.assertEqual(restore_again.look(root, "finance", LOCATOR), "AGAIN")
            times[0] = 99
            with self.assertRaisesRegex(Refused, "missing or unreadable"):
                restore_again.look(root, "finance", LOCATOR)

    def test_the_witnesses(self):
        """R38-REV: the control file and the note that there was one are both gone. An application that ever ran has changed its store, and that is seen; a store as the restore left it may be put away."""
        root = self.broken() / "finance"
        for p in (root / "control").iterdir():
            if p.name not in ("member-restore-intent.json", "member-restore-complete.json", "owner-state.lock"):
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        self.assertEqual(restore_again.look(root, "finance", LOCATOR), "AGAIN")  # a recovery books nothing before it opens
        with (root / "finance/fin_log.jsonl").open("ab") as f:
            f.write(b"booked")
        self.assertEqual(self.said(root, "finance"), restore_again.UNCLEAR)
        (root / "finance/fin_log.jsonl").write_bytes(whole.FILES["finance"]["fin_log.jsonl"])
        self.assertEqual(restore_again.look(root, "finance", LOCATOR), "AGAIN")
        (root / "finance/new").touch()
        self.assertEqual(self.said(root, "finance"), restore_again.UNCLEAR)

    def test_the_note_of_the_removal_fails_twice(self):
        """R38-BLA-3."""
        self.role()
        root = self.base / "legal"
        proof = {"schema": "member-restore-v1", "member": "legal", "set_id": LOCATOR["set_id"], "catalog_snapshot": LOCATOR["snapshot"], "catalog_sha256": LOCATOR["catalog_sha256"], "snapshot": "2" * 64, "manifest_sha256": "3" * 64, "application_start": "NOT_PERFORMED"}
        (root / "control/member-restore-intent.json").write_bytes(canonical(proof))
        (root / "legal/half").write_bytes(b"x")
        real = os.replace
        for _ in range(3):
            with patch.object(os, "replace", lambda a, b: (_ for _ in ()).throw(OSError(28, "No space"))), self.assertRaises(OSError):
                restore_again.put_away(root, "legal", LOCATOR, lambda: None)
        self.assertIs(os.replace, real)
        self.assertEqual((restore_again.put_away(root, "legal", LOCATOR, lambda: None), restore_again.look(root, "legal", LOCATOR)), ("AGAIN", "FRESH"))

    def test_putting_away(self):
        """Only what the restore has made, and all of it; the volume is then as fresh as before the first try."""
        kept = self.broken()
        away = lambda root, ended=lambda: None: restore_again.put_away(root, "legal", LOCATOR, ended)  # noqa: E731
        beside = {p: tree(kept / p) for p in MEMBERS if p != "legal"}
        root = kept / "legal"
        for name in ("backup",):
            self.assertTrue((root / name).is_dir())
        (root / "lost+found").mkdir()
        full = tree(root)
        for lock in (root / "control/owner-state.lock", root / "legal" / original_repair.LOCK["legal"]):  # somebody still holds it
            fd = os.open(lock, os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaisesRegex(Refused, "does not end"):
                away(root)
            os.close(fd)
            self.assertEqual(tree(root), full)
        with self.assertRaisesRegex(Refused, "x"):
            away(root, lambda: (_ for _ in ()).throw(Refused("x")))
        self.assertEqual(tree(root), full)

        def changes():  # between the first look and the first removal
            j = json.loads((root / "control/owner-state.json").read_bytes())
            (root / "control/owner-state.json").write_bytes(canonical({**j, "number": 1}))
        with self.assertRaisesRegex(Refused, "was opened"):
            away(root, changes)
        self.assertTrue((root / "legal/store").exists())
        shutil.rmtree(root)
        self.kinds.clear()
        shutil.copytree(self.base / "legal", root, symlinks=True)
        self.assertEqual(away(root), "AGAIN")
        self.assertEqual(sorted(str(p.relative_to(root)) for p in root.rglob("*")), ["backup", "control", "control/owner-state.lock", "legal"])
        self.assertEqual((stat.S_IMODE((root / "legal").stat().st_mode), restore_again.look(root, "legal", LOCATOR), away(root)), (0o700, "FRESH", "FRESH"))
        self.assertEqual({p: tree(kept / p) for p in beside}, beside)

    def test_another_volume_is_mounted_below(self):
        """R38-CF-2 a. A folder that lies on another device is not of this volume, wherever it is: refused, and nothing in it is touched."""
        root = self.broken() / "finance"
        (root / "finance/below").mkdir()
        (root / "finance/below/of-somebody").write_bytes(b"x")
        (root / "finance/below").joinpath("deeper").mkdir()
        real = Path.lstat
        for where in ("finance", "control", "finance/below", "finance/below/deeper", "finance/store", "control/leftovers", "control/member-restore-intent.json"):
            with self.subTest(where):
                self.assertEqual(restore_again.look(root, "finance", LOCATOR), "AGAIN")

                def lstat(path, where=where):
                    st = real(path)
                    return os.stat_result((*st[:2], st.st_dev + 1, *st[3:])) if path == root / where else st
                with patch.object(Path, "lstat", lstat):
                    for ask in (lambda: restore_again.look(root, "finance", LOCATOR), lambda: restore_again.put_away(root, "finance", LOCATOR, lambda: None)):
                        with self.assertRaisesRegex(Refused, "missing or unreadable"):
                            ask()
                self.assertTrue((root / "finance/below/of-somebody").exists())
        shutil.rmtree(root / "finance/below")

    def test_an_empty_store_beside_control_files(self):
        """R38-CF-2 b. A store that is gone is no fresh volume: whatever its control files say, they stay."""
        for n, name in enumerate(("owner-state.json", "idle-rearm.json", "child-1.log", "last-good.json", "member-restore-owner.json", "member-restore-complete.json")):
            with self.subTest(name):
                root = self.base / "gone" / str(n)
                for folder in ("legal", "control", "backup"):
                    (root / folder).mkdir(parents=True)
                self.assertEqual(restore_again.look(root, "legal", LOCATOR), "FRESH")
                (root / "control" / name).write_bytes(b"{}")
                self.assertEqual(self.said(root, "legal"), restore_again.FOREIGN)
        root = self.base / "gone/copies"
        for folder in ("legal", "control", "backup/x"):
            (root / folder).mkdir(parents=True)
        self.assertEqual(self.said(root, "legal"), restore_again.FOREIGN)

    def test_an_ordinary_start_needs_no_other_program_for_this_question(self):
        """The launcher asks it before the programs of a supervisor are loaded."""
        import ast
        tree_ = ast.parse((_runtime_path.RUNTIME / "restore_files.py").read_text())
        self.assertEqual([n for n in ast.walk(tree_) if isinstance(n, (ast.Import, ast.ImportFrom))], [])

    def test_a_half_restored_store_is_no_store(self):
        """R38-CF-2 c. Cut off in the middle of the restore itself."""
        root = self.base / "half"
        (root / "control").mkdir(parents=True)
        for names, unfinished in (((), False), (("intent",), True), (("intent", "complete"), False), (("intent", "complete", "away"), True), (("away",), True)):
            with self.subTest(names):
                for name in names:
                    (root / "control" / ("member-restore-%s.json" % name)).write_bytes(b"{}")
                self.assertEqual(restore_again.unfinished(root), unfinished)
                for p in (root / "control").iterdir():
                    p.unlink()

    def test_cut_off_at_every_removal(self):
        """It goes on emptying; meanwhile it is taken for no store and for no empty volume."""
        self.broken()
        real, at, runs = restore_again.remove, 0, 0
        sys.path.insert(0, str(_runtime_path.RUNTIME.parent))
        self.addCleanup(sys.path.pop, 0)
        import launcher
        while True:
            root, seen = self.base / "cut" / str(at) / "finance", []
            shutil.copytree(self.base / "finance", root, symlinks=True)

            def remove(path, seen=seen, at=at):
                if len(seen) == at:
                    raise whole.Killed
                seen.append(path)
                real(path)
            with patch.object(restore_again, "remove", remove), contextlib.suppress(whole.Killed):
                restore_again.put_away(root, "finance", LOCATOR, lambda: None)
                break
            self.assertEqual((restore_again.look(root, "finance", LOCATOR), self.said(root, "finance", ANOTHER), restore_again.unfinished(root)), ("AWAY", restore_again.ANOTHER, True))
            with patch.object(launcher, "config", lambda env, argv: {"recovery": False, "member": "finance", "app_env": {}}), patch("capacity_policy.initialize"), patch.object(launcher.os, "getuid", lambda: 0), patch("volume_layout.member_root", lambda *a, root=root: root), \
                    patch.object(launcher, "prerequisites", lambda cfg: self.fail("no ordinary service starts here")):
                with self.assertRaisesRegex(ValueError, "cut off"):
                    launcher.main()
            self.assertEqual((restore_again.put_away(root, "finance", LOCATOR, lambda: None), restore_again.look(root, "finance", LOCATOR), restore_again.unfinished(root)), ("AWAY", "FRESH", False))
            at += 1
        self.assertGreater(at, 5)

    def test_an_application_that_does_not_end(self):
        s = self.role()
        self.says_no["the money"] = OSError()
        self.order()
        self.soon(lambda: not s.worker.is_alive())
        self.says_no.clear()
        before = tree(self.base / "ledger")
        clock = NS(monotonic=lambda n=iter(range(0, 10 ** 6, 5)): next(n), sleep=lambda s: None)
        with patch("owner.absent", lambda pid: False), patch.object(recovery_owner_boot, "time", clock), patch.object(recovery_owner_boot.os, "killpg", lambda *a: None):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.assertEqual((s.state, s.why), ("WAIT", {"word": "ITS_PROGRAM_DOES_NOT_END_DEPLOY_IT_AGAIN_FIRST", "member": "ledger"}))
        self.assertEqual({k: v for k, v in tree(self.base / "ledger").items()}, before)
        self.waits("ledger")  # as it says
        self.goes_well(s, 3)


class OnlyWithTheProof(Volumes):
    """R38-REV-1. A restored store opens only with the proof, and each service knows that itself: whatever stands in the place of the coordinator, and whatever its volume holds."""

    def state(self, name):
        """A recovery that ended there; its services still run."""
        s, real, call = self.role(), recovery_service.Service.line, whole.Client.call
        if name == "before":
            return s
        at = {"two are restored": ("legal", "recovery-restore", "/submit"), "all are restored": ("finance", "recovery-source", "/status"), "two are started": ("compliance", "start", "/submit"), "all are checked": ("ledger", "recovery-bootstrap-retire", "/submit"),
              "two have the proof": ("legal", "recovery-bootstrap-retire", "/submit")}.get(name)

        def cut(client, path, body):
            if at and (client.member, body.get("action"), path) == at and body.get("boot") != "discover":
                raise whole.Killed
            return call(client, path, body)

        def line(service, result):
            if name == "at the line":
                real(service, result)
            raise whole.Killed
        if name == "WAIT":
            self.says_no["the money"] = OSError()
        if name == "LOCKED":
            self.says_no["the money"] = whole.recovery_controller.contradicts(Refused("charge binding"))
        with patch.object(whole.Client, "call", cut), patch.object(recovery_service.Service, "line", line):
            self.order()
            self.soon(lambda: not s.worker.is_alive())
        self.says_no.clear()
        self.assertEqual(s.state, {"LOCKED": "LOCKED", "at the line": "REOPEN"}.get(name, "WAIT"))
        return s

    def services(self, how):
        """still running, or deployed again with BACKUP_RECOVERY_MODE 0 or 1, as launcher.py decides."""
        for m in MEMBERS if how != "running" else ():
            if how == "1":
                self.waits(m)
                continue
            if self.boots[m].owner is not None:
                self.gone(self.boots[m].owner)
            if restore_again.unfinished(self.base / m) or not any((self.base / m / m).iterdir()):
                self.ports.pop(m)  # it does not start
            else:
                self.owners[m] = self.deploy(m)

    def ordinary(self, volume):
        """The place of the coordinator with the ordinary word on such a volume, and a person who then gives reopen. -> what was said."""
        root = self.base / "recover"
        if volume.startswith("before the disaster"):
            root = self.base / "old"
            root.mkdir()
            (root / "run.json").write_bytes(canonical({"schema": 1, "run": five.RUN, "phase": "OPEN", "boots": dict.fromkeys(MEMBERS, "a" * 32), "receipts": {}, "barrier": None, "seals": {}, **({"number": 5} if "reopened" in volume else {})}))
        if volume == "empty":
            root = self.base / "empty"
            root.mkdir()
        if recovery_service.begun(root) and "older program" not in volume:  # Rollback brings back a program that does not look
            return ["refuses to start"]  # admin_entrypoint, looked at below
        c = self.w.c = coordinator.Coordinator(root, TOKEN, "p" * 40, recover=(root / "run.json").exists(), transport_credentials={"key_id": "k" * 25, "key": "s" * 31}, serve_control=False)
        self.addCleanup(os.close, c.owner_fd)
        self.paths(c)
        self.serve("coordinator", c.catalog_status)
        said = []
        for do in (lambda: c.begin((root / "run.json").stat().st_size and volume != "empty"), lambda: repair_cli.operator_reopen(self.client)):
            try:
                said.append(str(do()))
            except (Refused, TimeoutError) as exc:
                said.append(str(exc))
        return said

    def walk(self, name):
        for volume in ("of the recovery", "of the recovery, with an older program", "empty", "before the disaster", "before the disaster, once reopened"):
            for how in ("running", "0", "1"):
                with self.subTest(name, volume=volume, services=how):
                    self.doCleanups()
                    self.setUp()
                    s, opened, real = self.state(name), [], five.Front.open
                    self.ends(s)
                    self.services(how)
                    quick = whole.NS(time=whole.time.time, monotonic=lambda: whole.time.monotonic() * 200, sleep=lambda s: whole.time.sleep(s / 200))
                    with patch.object(five.Front, "open", lambda front, opened=opened, real=real: opened.append(front) or real(front)), patch.object(coordinator, "time", quick), patch.object(whole.coordinator_rearm, "time", quick), patch.object(start_over, "time", quick), patch.object(repair_cli, "time", quick):
                        said = self.ordinary(volume)
                    self.assertEqual((opened, [o.front.opened for o in self.owners.values()]), ([], [False] * 5), said)
                    self.assertFalse([v for o in self.owners.values() for v in o.journal.doc["operations"].values() if v["action"] == "publish"])
                    for m in MEMBERS:  # the right programs again, and the same trigger
                        self.waits(m)
                    if name == "LOCKED":
                        shutil.rmtree(self.base / "recover")
                    self.s = None
                    s = self.deployed()
                    self.goes_well(s, s.tries + 1)

    def test_begun_early(self):
        for name in ("before", "two are restored", "all are restored"):
            self.walk(name)

    def test_begun(self):
        for name in ("two are started", "all are checked", "two have the proof"):
            self.walk(name)

    def test_wait_and_locked(self):
        for name in ("WAIT", "LOCKED"):
            self.walk(name)

    def test_with_the_proof(self):
        """From the permit of the bootstrap on: a service that has it needs nothing more, and one that has it not yet refuses."""
        for name, proved in (("two have the proof", ["ledger", "finance"]), ("all five have the proof", list(MEMBERS)), ("at the line", list(MEMBERS))):
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.ends(self.state(name))
                self.assertEqual([m for m, o in self.owners.items() if restore_again.unproved(o.root, o.journal.doc) is None], proved)

    def test_what_is_said(self):
        """By the services to an ordinary first start and to a person's reopening, and by the coordinator on the volume of the recovery."""
        import admin_entrypoint
        word = restore_again.UNPROVED
        self.ends(self.state("WAIT"))
        self.services("0")
        for m, o in self.owners.items():
            body = {"member": m, "boot": o.boot, "run": five.RUN, "action": "start", "operation": five.RUN + ":" + m + ":start:1"}
            before = tree(self.base / m)
            for action in ("start", "verify", "publish", "seal"):
                order = {**body, "action": action, "operation": five.RUN + ":" + m + ":" + action + ":1"}
                o.journal.recovered = False
                for answer in ({"waits": True}, {"waits": True, "recovers": {**restore_again.copy_of(json.loads((self.base / m / "control" / restore_again.INTENT).read_bytes())), "set_id": "cold-" + "9" * 32}}):
                    with patch("owner.Client", lambda *a, answer=answer: NS(call=lambda path, body: answer)), self.assertRaisesRegex(Refused, "not proved"):
                        o.dispatch("/submit", order)
            right = {"waits": True, "recovers": restore_again.copy_of(json.loads((self.base / m / "control" / restore_again.INTENT).read_bytes()))}
            for action in ("publish", "close", "seal", "retire"):  # not even a recovery of this copy, before there is the proof
                with patch("owner.Client", lambda *a: NS(call=lambda path, body: right)), self.assertRaisesRegex(Refused, "not proved"):
                    o.dispatch("/submit", {**body, "action": action, "operation": five.RUN + ":" + m + ":" + action + ":1"})
            with self.assertRaisesRegex(Refused, "not proved"):
                owner_rearm.first(o, {"by": "PERSON"}, "close")
            with self.assertRaisesRegex(Refused, "not proved"):
                o.dispatch("/submit", {k: body[k] for k in ("member", "boot", "run")} | {"action": "start-over"})
            with self.assertRaisesRegex(Refused, "not proved"):
                import owner
                owner.Owner.effect(o, "publish", five.RUN)
            with self.assertRaisesRegex(Refused, "BACKUP_RECOVERY_MODE=1"):
                o.dispatch("/status", {"action": "recovery-restore", "member": m, "boot": "discover", "locator": LOCATOR})
            self.assertEqual(tree(self.base / m), before)
            o.journal.recovered = True
        said = self.ordinary("before the disaster, once reopened")
        self.assertIn(word, said[-1] + str(getattr(self.w.c, "why_shut", "")) + word * (recovery_owner_boot.told(Refused(word)) in str(getattr(self.w.c, "why_shut", ""))))
        env = {"role": "coordinator", "token": TOKEN, "password": "p", "credentials": {}}
        with patch.object(admin_entrypoint, "configuration", lambda e, argv: env), patch("capacity_policy.initialize"), patch.object(admin_entrypoint, "volume", lambda: self.base / "place"), patch.object(admin_entrypoint.os, "getuid", lambda: 0), patch.object(admin_entrypoint.signal, "signal"), \
                patch.object(coordinator, "Coordinator", lambda *a, **k: self.fail("it must not be made")):
            (self.base / "place").mkdir()
            shutil.copytree(self.base / "recover", self.base / "place/control")
            with self.assertRaisesRegex(Exception, "use the role recover"):
                admin_entrypoint.main({}, ["coordinator"])

    def test_the_volume_of_the_role(self):
        root = self.base / "x"
        self.assertFalse(recovery_service.begun(root))
        root.mkdir()
        (root / "recovery-service.lock").touch()  # it only waited
        self.assertFalse(recovery_service.begun(root))
        for name in ("recovery-selection.json", "recovery-why.json", "recovery-tries.json", "recovery-locked.json", "recovery-bootstrap.json", "recovery-service-result.json", "try-before"):
            (root / name).write_bytes(b"{}")
            self.assertTrue(recovery_service.begun(root), name)
            (root / name).unlink()


class TheRealSupervisor(unittest.TestCase):
    """Two tries in one container with the real owner.Owner: its ports, its locks and its folder are free again for the second one. Only the application is a stand-in."""

    def test_the_emptied_folder_belongs_to_the_supervisor_again(self):
        """A restore and a start give the store to the application's user; the next restore refuses a folder that is not its own."""
        import tempfile
        import member_restore
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("legal", "control"):
            (root / name).mkdir(mode=0o700)
        proof = {"schema": "member-restore-v1", "member": "legal", "set_id": LOCATOR["set_id"], "catalog_snapshot": LOCATOR["snapshot"], "catalog_sha256": LOCATOR["catalog_sha256"], "snapshot": "2" * 64, "manifest_sha256": whole.hashlib.sha256(canonical({"member": "legal", "set_id": LOCATOR["set_id"], "files": {"store": {"bytes": 1, "sha256": whole.hashlib.sha256(b"x").hexdigest()}}})).hexdigest(), "application_start": "NOT_PERFORMED"}
        for name in ("intent", "complete"):
            (root / "control" / ("member-restore-%s.json" % name)).write_bytes(canonical(proof))
        (root / "legal/store").write_bytes(b"x")
        (root / "legal").chmod(0o777)  # as an application may leave it
        if os.geteuid() == 0:
            os.chown(root / "legal", 10001, 10001)
        given, real = [], os.chown  # without root nobody can give a folder away: then only what is asked of the system is looked at, here and nowhere else
        with self.assertRaisesRegex(Exception, "OWNED_DIRECTORY"):
            member_restore._directory(root / "legal")
        with patch.object(restore_again.os, "chown", lambda path, *who: (given.append((path, *who)), real(path, *who))):
            self.assertEqual(restore_again.put_away(root, "legal", LOCATOR, lambda: None), "AGAIN")
        member_restore._directory(root / "legal")
        self.assertEqual(given, [(root / "legal", os.geteuid(), os.getegid())])
        self.assertEqual((os.listdir(root / "legal"), os.listdir(root / "control")), ([], ["owner-state.lock"]))

    def test_a_second_try(self):
        import http.client
        import owner
        import subprocess
        import tempfile
        from cold_front import Front
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for name in ("legal", "control", "backup"):
            (root / name).mkdir(mode=0o700)
        env = {"LEGAL_DATA_DIR": "/data/legal", "LEGAL_SERVICE_TOKEN": "t", "LEDGER_SERVICE_URL": "http://x", "LEGAL_COMPLIANCE_URL": "http://x"}
        cfg = {"member": "legal", "app_env": env, "coord_token": TOKEN, "backup_password": "p" * 40, "runtime_inputs": {}, "transport_credentials": {"key_id": "k" * 25, "key": "s" * 31}}

        def restore(member, password, credentials, locator):
            proof = {"schema": "member-restore-v1", "member": member, "set_id": locator["set_id"], "catalog_snapshot": locator["snapshot"], "catalog_sha256": locator["catalog_sha256"], "snapshot": "2" * 64, "manifest_sha256": "3" * 64, "application_start": "NOT_PERFORMED"}
            for name in ("intent", "complete"):
                (root / "control" / ("member-restore-%s.json" % name)).write_bytes(canonical(proof))
            (root / "legal/store").write_bytes(b"x")
            return proof
        import dual_stack
        runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))  # only root may make /run/cold
        self.enterContext(patch.object(owner, "Path", lambda *p: runtime if p == ("/run/cold",) else Path(*p)))
        real = dual_stack.DualStackMixin.__init__
        plain = lambda server, address, *a, **k: real(server, ("127.0.0.1", address[1]), *a, **k)  # noqa: E731  (this machine may have no IPv6)
        for thing, name, value in ((os, "chown", lambda *a: None), (sys, "stdout", whole.io.StringIO()), (dual_stack.DualStackMixin, "__init__", plain)):
            self.enterContext(patch.object(thing, name, value))
        for _ in range(600):  # the fixed ports of a service: another test of this machine may have them for a moment
            try:
                Front({"legal": 27000}, bind="::", port=27001).stop()
                break
            except OSError:
                whole.time.sleep(.1)
        with patch("volume_layout.member_root", lambda *a: root):
            front = Front({"legal": 27000}, bind="::", port=27001)
            boot = recovery_owner_boot.RestoreBoot(cfg, root=root, restore=restore, construct=owner.Owner, prerequisites=lambda cfg: None, front=front)
            seen = []
            for n in range(3):
                body = {"action": "recovery-restore", "member": "legal", "locator": LOCATOR, "boot": boot.boot, "try": str(n) * 32, "operation": "restore-" + whole.hashlib.sha256(canonical({"member": "legal", "locator": LOCATOR})).hexdigest()}
                boot.dispatch("/submit", body)
                boot.worker.join()
                v = boot.dispatch("/status", body)
                self.assertEqual((v["state"], v.get("why")), ("DONE", None))
                o = boot.owner
                c = http.client.HTTPConnection("127.0.0.1", 27001, timeout=5)
                c.request("GET", "/health")
                self.assertEqual(c.getresponse().status, 200)
                c.close()
                self.assertEqual((o.phase, o.journal.recovered, boot.dispatch("/status", {"member": "legal", "boot": "discover"})["boot"]), ("CLOSED", False, o.boot))
                o.child = subprocess.Popen(["sleep", "900"], start_new_session=True)
                self.addCleanup(o.child.wait)
                self.addCleanup(o.child.kill)
                o.phase = "VERIFIED_CLOSED"
                seen.append(o)
            self.assertEqual([x.child.poll() for x in seen], [-9, -9, None])
            boot.end()


for name in [n for n in dir(whole.TheRecovery) if n.startswith("test_")]:  # they have run in their own module
    setattr(Volumes, name, None)
