#!/usr/bin/env python3
"""PROOF off production (Gate 5, N24): back up five stores, lose the disks, restore, start the services on what came back.

    python3 -B devtools/backup_proof.py restore [--clients 50]     at the sizes of a year with 50 clients; needs root (owners change)
    python3 -B devtools/backup_proof.py restore --made-by REF --clients 4    the backup made by the code of that commit, restored by this one
    python3 -B devtools/backup_proof.py moments                    may one store be of another moment than the other four?

Real: the restic of the image, the owner's seal, the upload with its full read-back, the catalog, the clean-up, the restore program, and the
application code of Legal, Finance, Compliance and SEO on the restored folders. Stand-ins: a local folder for B2 (no network, so its times are
missing), the services' own ledger double, and the Rust ledger unless LEDGER_BIN names it: its file is then written and its chain checked
here, by the formula of services/ledger-rust/src/lib.rs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import capacity_rehearsal as c

ROOT = Path(__file__).resolve().parents[1]
COLD = ROOT / 'deploy/docker/maintenance/cold'
RESTIC = ROOT / 'deploy/docker/maintenance/vendor/restic'
MIB = 1048576
CAPS = {'ledger': 8 * MIB, 'compliance': 4 * MIB, 'legal': 6 * MIB, 'finance': 3 * MIB // 2, 'seo': 7 * MIB // 2}  # of this proof only; approved are others
YEAR = {'ledger': 6030000, 'compliance': 2000000}  # what a year of time adds; the other three are what the clients of this run wrote
RUN = 'cold-' + 'a' * 32
PARTS = {'legal': ('contract', 0), 'finance': ('contract', 1), 'compliance': ('compliance', 0), 'seo': ('seo', 0)}  # store -> its worker, its ledger there


# ---- the services (one process each: they share module names)
def started(service, folder, events, work):
    """Starts the real service on this folder, with this ledger; (ok, words). Nothing is repaired."""
    c.use(service + '-py')
    os.environ[{'finance': 'FIN'}.get(service, service.upper()) + '_SERVICE_TOKEN'] = {
        'legal': 'test-legal-service-token-do-not-use-0123', 'finance': 'test-fin-service-token-do-not-use-0123456',
        'compliance': 'test-compliance-service-token-do-not-use', 'seo': ''}[service]
    if service == 'seo':
        del os.environ['SEO_SERVICE_TOKEN']
    import helpers
    from clock import FixedClock
    from datetime import datetime, timezone
    late = FixedClock(datetime(2029, 1, 1, tzinfo=timezone.utc))
    if service == 'seo':
        ledger = helpers.FakeLedger()
        ledger.events = events
        ledger.by_id = {e['event_id']: e for e in events}
    else:
        import fakes
        ledger = fakes.FakeLedgerClient(events=events)
        if service == 'finance':
            ledger.by_id = {e['event_id']: e for e in events}
    try:
        h = helpers.Harness(work, data_dir=folder, ledger=ledger, clock=late) if service == 'seo' else helpers.Harness(data_dir=folder, ledger=ledger, clock=late)
    except Exception as exc:  # noqa: BLE001 - any refusal to start is the answer asked for
        return False, f'{type(exc).__name__}: {exc}'[:400]
    if service == 'compliance':
        seen = h.svc.observe_integrity()
        good = seen['integrity']['ok'] is True and seen['ledger_valid'] is True
    elif service == 'seo':
        seen = h.ok(h.get('/audit/integrity'))
        good = seen['integrity']['ok'] is True and seen['ledger_valid'] is True
    else:
        seen = h.ok(h.get({'legal': '/legal/v1/integrity', 'finance': '/fin/v1/integrity'}[service], **({'andre': helpers.ANDRE_TOKEN} if service == 'finance' else {})))
        good = seen['status'] == 'green'
    h.svc.close()
    return good, json.dumps(seen)[:300]


def ask_start(service, folder, events, work):
    """``started`` in a process of its own, on a copy: a start writes, and the restored bytes are still compared."""
    copy, box = work / ('start-' + service), work / ('start-' + service + '.json')
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(folder, copy)
    box.write_text(json.dumps(events))
    p = subprocess.run([sys.executable, '-B', __file__, 'started', '--service', service, '--folder', str(copy), '--work', str(work)],
                       env={'PATH': os.environ['PATH'], 'HOME': str(work), 'TMPDIR': str(work), 'PYTHONDONTWRITEBYTECODE': '1'}, capture_output=True, text=True)
    shutil.rmtree(copy, ignore_errors=True)
    box.unlink()
    if p.returncode:
        raise RuntimeError(service + ' could not be asked: ' + p.stderr[-2000:])
    return json.loads(p.stdout.splitlines()[-1])


# ---- the ledger's file
def ledger_lines(events, least):
    """ledger.jsonl and its head: ``events`` first, then the same again under other ids until ``least`` bytes."""
    out, size, prev, n = [], 0, hashlib.sha256(genesis()).hexdigest(), 0
    while n < len(events) or size < least:
        e = {k: events[n % len(events)][k] for k in c.EVENT_FIELDS}
        if n >= len(events):
            e.update(event_id=f'fill.{n}.' + e['event_id'][:80], payload_sha256=hashlib.sha256(b'%d' % n).hexdigest())
        at = '2026-12-24T00:00:00.%09dZ' % (10 * n + 1)  # nine digits that end in 1: written the same by every program
        text = '|'.join(('event', str(n), e['event_id'], e['department'], e['event_type'], e['actor'], e['subject_id'], e['payload_sha256'], e['summary'],
                         at.replace('Z', '+00:00'), prev))
        digest = hashlib.sha256(text.encode()).hexdigest()
        line = json.dumps({'kind': 'event', 'seq': n, **e, 'recorded_at': at, 'prev_hash': prev, 'hash': digest}, ensure_ascii=False, separators=(',', ':')) + '\n'
        out.append(line)
        size += len(line.encode())
        prev, n = digest, n + 1
    return ''.join(out).encode(), json.dumps({'entries': n, 'head_seq': n - 1, 'head_hash': prev}).encode()


def genesis():
    source = (ROOT / 'services/ledger-rust/src/lib.rs').read_text()
    return source.split('GENESIS_HASH_SEED: &str = "')[1].split('"')[0].encode()


def ledger_holds(folder, work):
    raw, head = (folder / 'ledger.jsonl').read_bytes(), json.loads((folder / 'ledger.jsonl.head').read_bytes())
    if os.environ.get('LEDGER_BIN'):
        copy = work / 'start-ledger'
        shutil.copytree(folder, copy / 'ledger')
        try:
            c.real_ledger([], copy, os.environ['LEDGER_BIN'], existing=True)
            return True, 'the Rust program started on it and its chain verifies'
        finally:
            shutil.rmtree(copy)
    prev, n = hashlib.sha256(genesis()).hexdigest(), 0
    for line in raw.splitlines():
        e = json.loads(line)
        text = '|'.join(('event', str(n), e['event_id'], e['department'], e['event_type'], e['actor'], e['subject_id'], e['payload_sha256'], e['summary'],
                         e['recorded_at'].replace('Z', '+00:00'), prev))
        if e['seq'] != n or e['prev_hash'] != prev or hashlib.sha256(text.encode()).hexdigest() != e['hash']:
            return False, f'entry {n} breaks the chain'
        prev, n = e['hash'], n + 1
    return (head['entries'], head['head_hash']) == (n, prev), f'{n} entries, chain and head checked here; the Rust program was not run'


# ---- the proof
class Peak:
    """The most bytes a folder held while something ran."""

    def __init__(self, folder):
        self.folder, self.most, self.over = folder, 0, threading.Event()
        self.thread = threading.Thread(target=self.look, daemon=True)

    def look(self):
        while not self.over.wait(0.05):
            size = 0
            for p in self.folder.rglob('*'):
                try:
                    size += p.lstat().st_size if p.is_file() else 0
                except OSError:
                    pass
            self.most = max(self.most, size)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()
        self.most = max(self.most, c.measure(self.folder)['bytes'])


def data(work, clients, year):
    """The five stores as the real programs leave them, brought to the size of a year; and the four ledgers they wrote."""
    for name in c.WORKERS:
        c.worker(name, work, c.SERVICES, '--clients', str(clients), '--msa-bytes', '24576', '--sow-bytes', '8192', '--compliance-bytes', str(year['compliance']))
    ledgers = {s: json.loads((work / (part + '.ledger.json')).read_text())[i] for s, (part, i) in PARTS.items()}
    everything = [e for events in ledgers.values() for e in events]
    (work / 'ledger').mkdir()
    raw, head = ledger_lines(everything, year['ledger'])
    (work / 'ledger/ledger.jsonl').write_bytes(raw)
    (work / 'ledger/ledger.jsonl.head').write_bytes(head)
    (work / 'ledger/ledger.jsonl.lock').write_bytes(b'')
    return ledgers


def programs(cold, work, caps):
    """The backup's own modules from this folder, with the restic of the image, a local folder in place of B2, and these caps."""
    sys.path.insert(0, str(cold))
    import b2_adapter
    b2_adapter.BASE, b2_adapter.BINARY = str(work / 'remote/restic/sets') + '/', RESTIC  # before anything derives from them
    import bounded_process
    real = bounded_process.run_fixed
    bounded_process.run_fixed = b2_adapter.run_fixed = lambda argv, **k: real([str(RESTIC), *argv[1:]], **k)
    import capacity_policy
    capacity_policy.initialize({capacity_policy.SETTING: json.dumps({'version': 1, 'sources': caps})})


def back_up(cold, work, caps):
    """Seals, uploads, publishes and cleans up as the owners and the coordinator do."""
    programs(cold, work, caps)
    import quota_capture
    from b2_catalog import Catalog
    from cold_capture import source_inventory
    from distributed_transfer import Transfer, preflight_catalog
    before, seals, uploads, backups, out = {}, {}, {}, {}, {m: {} for m in c.STORES}
    for m in c.STORES:
        volume = work / 'volumes' / m
        before[m] = source_inventory(volume / m, m)
        out[m].update(bytes=sum(f['bytes'] for f in before[m].values()), files=len(before[m]))
        at = time.monotonic()
        with Peak(volume / 'backup') as peak:
            seals[m], backups[m], _ = quota_capture.seal(volume / m, volume / 'backup', RUN, PASSWORD, {'member': m, 'set_id': RUN, 'files': before[m]})
        out[m].update(seal_seconds=round(time.monotonic() - at, 1), room_bytes=peak.most, sealed_bytes=sum(f['bytes'] for f in seals[m]['repository_files'].values()),
                      files_in_the_backup=len(seals[m]['manifest']['files']))
    preflight_catalog(seals, RUN)
    for m in c.STORES:
        at = time.monotonic()
        uploads[m] = Transfer(backups[m], PASSWORD, seals[m], NO_KEYS).upload()
        out[m]['upload_seconds'] = round(time.monotonic() - at, 1)
    (work / 'coordinator').mkdir()
    at = time.monotonic()
    catalog = Catalog(work / 'coordinator', seals, uploads, password=PASSWORD, **NO_KEYS)
    locator = catalog.publish()
    proof = {'catalog': catalog.catalog, 'locator': locator, 'catalog_snapshot': locator['snapshot'], 'catalog_sha256': locator['catalog_sha256']}
    seconds = round(time.monotonic() - at, 1)
    for m in c.STORES:
        Transfer(backups[m], PASSWORD, seals[m], NO_KEYS).cleanup(uploads[m], proof)
    return {'stores': out, 'before': before, 'locator': locator, 'catalog_seconds': seconds}


PASSWORD, NO_KEYS = 'proof-only-password', {'key_id': 'none', 'key': 'none'}


def restore(clients, made_by=None):
    work = Path(tempfile.mkdtemp(prefix='backup-proof-')).resolve()
    try:
        cold, caps, year = COLD, CAPS, YEAR
        if made_by:
            packed = subprocess.run(['git', '-C', str(ROOT), 'archive', made_by, str(COLD.relative_to(ROOT))], check=True, capture_output=True).stdout
            subprocess.run(['tar', 'x', '-C', str(work)], input=packed, check=True)
            cold, caps, year = work / COLD.relative_to(ROOT), json.loads(c.PROFILE.read_text())['policy']['sources'], dict.fromkeys(YEAR, 0)
        (work / 'remote/restic').mkdir(parents=True)
        ledgers = data(work, clients, year)
        for m in c.STORES:
            (work / 'volumes' / m / 'control').mkdir(parents=True, mode=0o700)
            shutil.move(work / m, work / 'volumes' / m / m)
        p = subprocess.run([sys.executable, '-B', __file__, 'back-up', '--work', str(work), '--folder', str(cold), '--caps', json.dumps(caps)], capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError('the backup did not finish: ' + p.stderr[-2000:])
        made = json.loads(p.stdout)
        out, before, locator = made['stores'], made['before'], made['locator']
        shutil.rmtree(work / 'volumes')  # the disks are gone
        programs(COLD, work, caps)
        import b2_adapter
        import member_restore
        import store_archive
        from cold_capture import source_inventory
        for m in c.STORES:
            volume = work / 'fresh' / m
            for folder in (m, 'control'):
                (volume / folder).mkdir(parents=True, mode=0o700)
            member_restore.VOLUME = volume
            at = time.monotonic()
            with Peak(volume) as peak:
                receipt = member_restore.restore_member(m, PASSWORD, {'key_id': 'none', 'application_key': 'none'}, locator)
            out[m].update(restore_seconds=round(time.monotonic() - at, 1), restore_room_bytes=peak.most, form=receipt.get('form', 'one entry per file'))
            files = source_inventory(volume / m, m)
            listed = store_archive.entry(m, volume / m, files) if 'form' in receipt else files
            same = files == before[m] and b2_adapter.digest({'member': m, 'set_id': RUN, 'files': listed}) == receipt['manifest_sha256']
            owned = {(p.stat().st_uid, p.stat().st_gid) for p in (volume / m).rglob('*')} == {(10001, 10001)}
            good, words = ledger_holds(volume / m, work) if m == 'ledger' else ask_start(m, volume / m, ledgers[m], work)
            out[m].update(same_bytes=same, owner_is_the_application=owned, starts=good, says=words)
        return {'schema': 1, 'kind': 'PROOF_OFF_PRODUCTION', 'clients': clients, 'backup_made_by': made_by or 'this checkout', 'caps_of_this_proof': caps, 'stores': out,
                'catalog_seconds': made['catalog_seconds'], 'remote_bytes': c.measure(work / 'remote')['bytes'],
                'closed_seconds_for_five_seals': round(sum(v['seal_seconds'] for v in out.values()), 1),
                'good': all(v['same_bytes'] and v['owner_is_the_application'] and v['starts'] for v in out.values())}
    finally:
        shutil.rmtree(work)


MOMENTS = {'the ledger is newer': (0, 1), 'the ledger is older': (1, 0)}  # which moment the store, and which the ledger, comes from


def moments():
    """Two moments of the same five stores, one client apart. Does a service start when its store and the ledger are of different moments?"""
    work = Path(tempfile.mkdtemp(prefix='backup-moments-')).resolve()
    try:
        p = subprocess.run([sys.executable, '-B', __file__, 'two-moments', '--work', str(work)], capture_output=True, text=True,
                           env={'PATH': os.environ['PATH'], 'HOME': str(work), 'TMPDIR': str(work), 'PYTHONDONTWRITEBYTECODE': '1'})
        if p.returncode:
            raise RuntimeError(p.stderr[-3000:])
        out = {}
        for s in PARTS:
            ledgers = [json.loads((work / f'moment-{n}' / (s + '.ledger')).read_text()) for n in (0, 1)]
            out[s] = {name: ask_start(s, work / f'moment-{mine}' / s, ledgers[theirs], work)
                      for name, (mine, theirs) in {'both older': (0, 0), 'both newer': (1, 1), **MOMENTS}.items()}
        return {'schema': 1, 'kind': 'PROOF_OFF_PRODUCTION', 'starts': out}
    finally:
        shutil.rmtree(work)


def two_moments(work):
    """The rehearsal's own workers with two clients; at the mark after each client the folder and the ledger of that moment are kept."""
    real = c.Track.mark

    def mark(self):
        real(self)
        n = len(self.events) - 2  # the first mark is before any client
        for i, (store, folder) in enumerate(self.folders.items()):
            place = work / f'moment-{n}'
            if n in (0, 1) and not (place / store).exists():
                place.mkdir(exist_ok=True)
                shutil.copytree(folder, place / store)
                (place / (store + '.ledger')).write_text(json.dumps(self.ledgers[i].events))
    c.Track.mark = mark
    c.no_network()
    c.contract(work, 2, 24576, 8192)
    c.compliance(work, 2)
    c.seo(work, 2)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('what', choices=('restore', 'moments', 'started', 'two-moments', 'back-up'))
    p.add_argument('--clients', type=int, default=50)
    p.add_argument('--made-by', metavar='REF')
    p.add_argument('--caps', type=json.loads, help=argparse.SUPPRESS)
    for name in ('--service', '--folder'):
        p.add_argument(name, help=argparse.SUPPRESS)
    p.add_argument('--work', type=Path, help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.what == 'two-moments':
        two_moments(a.work)
        return 0
    if a.what == 'back-up':
        print(json.dumps(back_up(Path(a.folder), a.work, a.caps)))
        return 0
    if a.what == 'started':
        c.no_network()
        print(json.dumps(started(a.service, a.folder, json.loads((a.work / f'start-{a.service}.json').read_text()), a.work)))
        return 0
    if a.what == 'restore' and os.geteuid() != 0:
        p.error('restore needs root: the restore program gives the files to the application')
    result = restore(a.clients, a.made_by) if a.what == 'restore' else moments()
    print(json.dumps(result, indent=1))
    return 0 if result.get('good', True) else 1


if __name__ == '__main__':
    raise SystemExit(main())
