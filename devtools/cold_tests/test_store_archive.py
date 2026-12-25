"""N24: one store, one archive. Its form, that nothing of ours or of a stranger opens wrongly, and that a backup of the form before it still restores."""
import _runtime_path  # noqa: F401
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import b2_adapter as b
import capacity_policy
import cold_capture
import member_restore
import quota_capture
import store_archive as a
from test_member_restore import MemberRestore

BLOB = 'blobs/' + 'a' * 64
STORE = {'legal_log.jsonl': b'{"n":1}\n' * 90, 'legal.lock': b'', BLOB: b'text of a document', 'blobs/' + 'b' * 64: b'x' * 512}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fill(folder, store=STORE):
    for name, raw in store.items():
        p = Path(folder, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / 'legal'
        self.source.mkdir()
        fill(self.source)
        self.files = cold_capture.source_inventory(self.source, 'legal')

    def raw(self, files=None, store=None):
        store = STORE if store is None else store
        return b''.join(a.parts('legal', self.files if files is None else files, lambda n: [store[n]]))


class Form(Base):
    def test_the_same_store_gives_the_same_bytes_whatever_the_disk_says_of_it(self):
        one = a.write('legal', self.source, self.files, self.root / 'one')
        other = self.root / 'other'
        other.mkdir()
        fill(other, dict(reversed(STORE.items())))
        for p in other.rglob('*'):
            os.utime(p, (1, 1))
            p.chmod(0o700)
        two = a.write('legal', other, cold_capture.source_inventory(other, 'legal'), self.root / 'two')
        self.assertEqual((one, (self.root / 'one').read_bytes()), (two, (self.root / 'two').read_bytes()))
        self.assertEqual(a.entry('legal', self.source, self.files), one)
        self.assertEqual(one, {'store.tar': {'bytes': (self.root / 'one').stat().st_size, 'sha256': sha((self.root / 'one').read_bytes())}})

    def test_the_form_is_pinned(self):
        """A change of one byte of the form makes the source check of every older backup fail: it needs a new name of the form."""
        files = {'a': {'bytes': 1, 'sha256': sha(b'x')}}
        raw = b''.join(a.parts('seo', files, lambda n: [b'x']))
        self.assertEqual((len(raw), sha(raw)), PINNED)

    def test_anybody_can_open_it_with_tar(self):
        with tarfile.open(fileobj=io.BytesIO(self.raw())) as t:
            got = {m.name: t.extractfile(m).read() for m in t}
            self.assertEqual({(m.isreg(), m.mode, m.uid, m.mtime) for m in t.getmembers()}, {(True, 0o600, 0, 0)})
        self.assertEqual({n.removeprefix('store/'): v for n, v in got.items() if n != 'index.json'}, STORE)

    def test_open_gives_back_exactly_the_store(self):
        self.assertEqual(a.opened('legal', self.raw()), (self.files, STORE))

    def test_the_largest_store_fits_in_the_room_of_the_stage(self):
        policy = {'version': 1, 'sources': {'ledger': 8 * 2 ** 20, 'compliance': 4 * 2 ** 20, 'legal': 6 * 2 ** 20, 'finance': 3 * 2 ** 19, 'seo': 1}}
        state = patch.object(capacity_policy, '_loaded', capacity_policy.parse(json.dumps(policy)))
        state.start()
        self.addCleanup(state.stop)
        for m in ('ledger', 'compliance', 'legal', 'finance'):
            source = capacity_policy.member(m)['source']
            files = {'blobs/%064d' % n: {'bytes': 1, 'sha256': 'f' * 64} for n in range(511)}
            files['log'] = {'bytes': source - 511, 'sha256': 'f' * 64}
            self.assertLess(a.size_of(m, files), capacity_policy.archive_bytes(m))
            self.assertLess(capacity_policy.archive_bytes(m) + 4096, capacity_policy.member(m)['stage'])


class Packing(Base):
    def test_a_source_that_changes_is_refused(self):
        for change in (b'text of a documenT', b'text of a document+', b'text'):
            (self.source / BLOB).write_bytes(change)
            with self.assertRaisesRegex(a.Refused, 'SOURCE_CHANGED'):
                a.write('legal', self.source, self.files, self.root / ('out%d' % len(change)))
            with self.assertRaisesRegex(a.Refused, 'SOURCE_CHANGED'):
                a.entry('legal', self.source, self.files)

    def test_the_room_of_an_archive_is_its_own_not_the_cap_of_the_store(self):
        room = capacity_policy.archive_bytes('legal')
        self.assertGreater(room, capacity_policy.member('legal')['source'])
        b.manifest_shape({'store.tar': {'bytes': room, 'sha256': '0' * 64}}, 'legal')
        with self.assertRaisesRegex(b.Refused, 'FILE_BYTES|FILE_METADATA'):
            b.manifest_shape({'store.tar': {'bytes': room + 1, 'sha256': '0' * 64}}, 'legal')
        with patch.object(a, 'archive_bytes', return_value=1024), self.assertRaisesRegex(a.Refused, 'ARCHIVE_BYTES'):
            a.write('legal', self.source, self.files, self.root / 'out')

    def test_a_link_and_an_existing_target_are_refused(self):
        (self.source / BLOB).unlink()
        (self.source / BLOB).symlink_to('/etc/hostname')
        with self.assertRaises(OSError):
            a.write('legal', self.source, self.files, self.root / 'out')
        with self.assertRaises(ValueError):
            cold_capture.source_inventory(self.source, 'legal')
        with self.assertRaises(FileExistsError):
            a.write('legal', self.source, self.files, self.root / 'out')

    def test_names_and_numbers(self):
        ok = {'bytes': 0, 'sha256': '0' * 64}
        for files in ({'../x': ok}, {'/x': ok}, {'a/./b': ok}, {'a b': ok}, {'x' * 95: ok}, {'a': ok, 'a/b': ok}, {}, {'a': {'bytes': -1, 'sha256': '0' * 64}},
                      {'a': {'bytes': 524289, 'sha256': '0' * 64}}, {str(n): ok for n in range(513)}):
            with self.assertRaises(a.Refused):
                a.size_of('legal', files)
        self.assertGreater(a.size_of('legal', {'x' * 94: ok, **{str(n): ok for n in range(511)}}), 0)


class Opening(Base):
    def refused(self, raw, member='legal'):
        with self.assertRaises(a.Refused):
            a.opened(member, raw)

    def test_every_changed_byte_of_the_frame_and_every_cut(self):
        raw = self.raw()
        for at in [*range(0, 512, 7), 600, *range(len(raw) - 1024, len(raw), 61)]:
            self.refused(raw[:at] + bytes([raw[at] ^ 1]) + raw[at + 1:])
        for cut in (0, 512, 1024, len(raw) - 512, len(raw) - 1):
            self.refused(raw[:cut])
        self.refused(raw + bytes(512))
        self.refused(raw, 'seo')
        self.refused(bytes(4096))

    def test_changed_content_is_refused(self):
        at = self.raw().index(b'text of a document')
        raw = bytearray(self.raw())
        raw[at] ^= 1
        self.refused(bytes(raw))

    def test_an_archive_a_stranger_made(self):
        def made(*members):
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode='w', format=tarfile.USTAR_FORMAT) as t:
                for name, kind, target, body in members:
                    m = tarfile.TarInfo(name)
                    m.type, m.linkname, m.size = kind, target, len(body)
                    t.addfile(m, io.BytesIO(body))
            return out.getvalue()
        index = a.index_of('legal', self.files)
        for extra in (('store/../../etc/x', tarfile.REGTYPE, '', b'x'), ('store/l', tarfile.SYMTYPE, '/etc', b''), ('store/h', tarfile.LNKTYPE, 'index.json', b''),
                      ('store/d', tarfile.CHRTYPE, '', b''), ('/abs', tarfile.REGTYPE, '', b'x')):
            self.refused(made(extra))
            self.refused(made(('index.json', tarfile.REGTYPE, '', index), extra))

    def test_an_index_that_lies(self):
        """Our own frame, built around another index: the rebuilt archive or the index check notices."""
        files = {'x': {'bytes': 2, 'sha256': sha(b'ab')}}
        good = b''.join(a.parts('legal', files, lambda n: [b'ab']))
        self.assertEqual(a.opened('legal', good)[1], {'x': b'ab'})
        for old, new in ((b'"member":"legal"', b'"member":"other"'), (b'store-archive-v1', b'store-archive-v2'), (sha(b'ab').encode(), sha(b'ac').encode()), (b'"bytes":2', b'"bytes":3'), (b'"files":{"x"', b'"files":{"y"')):
            self.assertEqual(len(old), len(new))
            self.refused(good.replace(old, new))


class Sealing(Base):
    """The stage that the backup program is given, and the room it takes. Restic itself: devtools/backup_proof.py."""

    def seal(self, broken=None):
        case = self

        class Program:
            def __init__(self, root, *_):
                self.stage = Path(root) / 'stage'

            def init(self, repo): pass

            def backup(self, repo, stage):
                case.staged = {p.name: p.read_bytes() for p in Path(stage).iterdir()}
                if broken:
                    raise broken
                return '1' * 64

            def verify(self, repo, snapshot, manifest):
                case.verified = manifest
        manifest = {'member': 'legal', 'set_id': 'cold-' + 'a' * 32, 'files': self.files}
        with patch.object(quota_capture, 'Restic', Program):
            return quota_capture.seal(self.source, self.root / 'backup', 'cold-' + 'a' * 32, 'pw', manifest)

    def test_the_seal_speaks_of_one_archive(self):
        (self.root / 'backup').mkdir()
        sealed, _, proof = self.seal()
        self.assertEqual(set(self.staged), {'store.tar', 'manifest.json'})
        self.assertEqual(sealed['manifest'], {'member': 'legal', 'set_id': 'cold-' + 'a' * 32, 'files': a.entry('legal', self.source, self.files)})
        self.assertEqual((self.verified, b.decode(self.staged['manifest.json'])), (sealed['manifest'],) * 2)
        self.assertEqual(proof['preflight']['stage_bytes'] >= len(self.staged['store.tar']) + len(self.staged['manifest.json']), True)
        self.assertFalse((self.root / 'backup' / ('cold-' + 'a' * 32) / 'stage').exists())
        self.assertEqual(a.opened('legal', self.staged['store.tar']), (self.files, STORE))

    def test_a_store_that_changes_leaves_no_stage_and_the_next_seal_refuses(self):
        (self.root / 'backup').mkdir()
        (self.source / BLOB).write_bytes(b'another text here!')
        with self.assertRaises(a.Refused):
            self.seal()
        self.assertFalse((self.root / 'backup' / ('cold-' + 'a' * 32) / 'stage').exists())
        with self.assertRaisesRegex(ValueError, 'requires repair'):
            self.seal()

    def test_too_little_room_refuses_before_a_byte_is_written(self):
        (self.root / 'backup').mkdir()
        with patch.object(quota_capture.os, 'statvfs', return_value=type('S', (), {'f_bavail': 1, 'f_frsize': 4096, 'f_favail': 9999})()), self.assertRaises(ValueError):
            self.seal()
        self.assertEqual(list((self.root / 'backup').iterdir()), [])


class Restoring(MemberRestore):
    """Every test of the old form (inherited) stays; these are the new one, through the same program."""

    def archive(self, raw=None):
        self.store = {'fin_log.jsonl': self.raw, 'fin.lock': b'', 'd/e': b'deep'}
        self.inner = {n: {'bytes': len(v), 'sha256': sha(v)} for n, v in self.store.items()}
        self.raw = b''.join(a.parts('finance', self.inner, lambda n: [self.store[n]])) if raw is None else raw
        self.man['files'] = {'store.tar': {'bytes': len(self.raw), 'sha256': sha(self.raw)}}
        self.cat['members']['finance']['manifest_sha256'] = b.digest(self.man)
        self.loc.update(members_sha256=b.digest(self.cat['members']), catalog_sha256=b.digest(self.cat))

    def command(self, argv, **kw):
        out = super().command(argv, **kw)
        return out.replace(b'/book.jsonl', b'/store.tar') if 'ls' in argv and 'store.tar' in self.man['files'] else out

    def test_an_archive_becomes_the_store_again(self):
        self.archive()
        proof = self.go()
        target = self.root / 'finance'
        self.assertEqual({str(p.relative_to(target)): p.read_bytes() for p in target.rglob('*') if p.is_file()}, self.store)
        self.assertEqual((proof['form'], proof['manifest_sha256']), ('store-archive-v1', b.digest(self.man)))
        again = {'member': 'finance', 'set_id': self.run, 'files': a.entry('finance', target, cold_capture.source_inventory(target, 'finance'))}
        self.assertEqual(b.digest(again), proof['manifest_sha256'])

    def test_the_old_form_names_no_form(self):
        self.assertNotIn('form', self.go())

    def test_an_archive_that_is_none_writes_nothing(self):
        for raw in (b'not an archive', bytes(4096), b''.join(a.parts('seo', {'x': {'bytes': 1, 'sha256': sha(b'x')}}, lambda n: [b'x']))):
            self.archive(raw)
            with self.assertRaises(b.Refused):
                self.go()
            self.assertFalse(list((self.root / 'finance').iterdir()))
            self.assertFalse((self.root / 'control/member-restore-intent.json').exists())

    def test_a_backup_of_the_old_form_keeps_its_old_limit(self):
        self.man['files'] = {'f%d' % n: {'bytes': 1, 'sha256': '0' * 64} for n in range(33)}
        with self.assertRaisesRegex(b.Refused, 'FILE_COUNT'):
            b.manifest_shape(self.man['files'], 'finance')
        self.man['files'].popitem()
        b.manifest_shape(self.man['files'], 'finance')


class Size(Base):
    def test_a_store_over_every_limit_is_still_measured(self):
        for n in range(600):
            (self.source / str(n)).write_bytes(b'x' * 1000)
        with self.assertRaises(ValueError):
            cold_capture.source_inventory(self.source, 'legal')
        self.assertEqual(cold_capture.source_size(self.source), {'source_bytes': 600000 + sum(map(len, STORE.values())), 'source_files': 604})


class Owner(Base):
    def test_the_owner_says_the_size_of_a_store_over_its_limits(self):
        """The backup's own question refuses there; the watch must see it all the same, or its last alert never comes."""
        import threading
        from types import SimpleNamespace
        from owner import Owner as Real
        o = Real.__new__(Real)
        o.mutex, o.member, o.boot, o.source = threading.RLock(), 'legal', 'b', self.source
        o.layout, o.root, o.token = SimpleNamespace(backup=self.root), self.root, 'a' * 64
        (self.source / 'big').write_bytes(b'x' * 600000)
        got = o.dispatch('/status', {'member': 'legal', 'boot': 'discover', 'inspect': 'size'})
        self.assertEqual((got['size']['source_files'], got['size']['source_bytes']), (5, 600000 + sum(map(len, STORE.values()))))
        self.assertGreater(got['size']['available_bytes'], 0)
        with patch('incident_archive.checked_capacity'), self.assertRaises(ValueError):
            o.dispatch('/status', {'member': 'legal', 'boot': 'discover', 'inspect': 'capacity'})


class RecoverySource(Base):
    """The recovery compares what lies on the disk with the manifest of the backup, in the form that the backup has."""

    def owner(self):
        from types import SimpleNamespace
        from recovery_owner import install
        o = SimpleNamespace(member='legal', boot='b', front=SimpleNamespace(opened=False), phase='CLOSED', child=None, source=self.source, env={}, dispatch=None)
        install(o)
        return o

    def test_both_forms(self):
        base = {'action': 'recovery-source', 'member': 'legal', 'boot': 'b', 'set_id': 'cold-' + 'a' * 32}
        for more, files in (({}, self.files), ({'form': 'store-archive-v1'}, a.entry('legal', self.source, self.files))):
            got = self.owner().dispatch('/status', {**base, **more})
            self.assertEqual(got['manifest_sha256'], b.digest({'member': 'legal', 'set_id': 'cold-' + 'a' * 32, 'files': files}))
        for form in ('store-archive-v2', '', None):
            with self.assertRaises(Exception):
                self.owner().dispatch('/status', {**base, 'form': form})

    def test_the_coordinator_passes_the_form_of_the_receipt_on(self):
        import recovery_controller as r
        asked = {}

        class Client:
            def __init__(self, m): self.m = m

            def call(self, path, body):
                asked[self.m] = body
                raise b.Refused('enough')
        from types import SimpleNamespace
        for form in ({}, {'form': 'store-archive-v1'}):
            co = SimpleNamespace(front=SimpleNamespace(close=lambda: None), discover=lambda: None, doc={'boots': dict.fromkeys(b.MEMBERS, 'boot')}, clients={m: Client(m) for m in b.MEMBERS})
            data = {'state': 'DATA_RESTORED_CLOSED', 'business_admission': 'NOT_OPENED', 'selected_catalog': {'set_id': 'cold-' + 'a' * 32},
                    'data': {'members': {m: {'manifest_sha256': 'a' * 64, **form} for m in b.MEMBERS}}}
            scope = dict.fromkeys(('account', 'invoice', 'client', 'session', 'payment_intent', 'acceptance', 'tenant', 'audit'), 'x') | {'mode': 'TEST'}
            with self.assertRaisesRegex(b.Refused, 'enough'):
                r.execute({'schema': 'fixed-application-recovery-v1', 'restore': {}, 'coordination_token': 'a' * 64, 'stripe_key': 'sk_test_x', 'scope': scope},
                          restore=lambda _: data, coordinator_factory=lambda *_: co, provider_factory=None, deliveries=None)
            self.assertEqual(asked['ledger'], {'action': 'recovery-source', 'member': 'ledger', 'boot': 'boot', 'set_id': 'cold-' + 'a' * 32, **form})


PINNED = (3072, '8c95991222a0988cc3b28191e8e69e0772b40e5a1ed99bb716566ba242a29470')

if __name__ == '__main__':
    unittest.main()
