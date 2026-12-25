"""How full the five stores are, once a day, and an alert in time (Gate 5, N24).

Read-only for the owners: it asks what the coordinator asks before every backup (/status, inspect capacity). It keeps no client out and stops no
backup: its state and its outbox are files of its own, bounded, and every failure of it ends here. The limits it warns of are the backup's own:
source bytes, number of source files, free space. At a limit the services stay open and there is no new backup of any store.
"""
import json
import os
from pathlib import Path
import shutil
import threading
import time
from datetime import datetime, timezone

import capacity_policy
from fallback import FallbackDispatcher
from owner_wire import MEMBERS, Client, Refused

DAY = 86400
# The settings of the alerts, all here.
MEASURE_EVERY = DAY
RETRY_AFTER = 600  # an owner that did not answer is asked again
EARLY_DAYS, URGENT_DAYS = 42, 14  # days until a limit is reached at the present pace
EARLY_PERCENT, URGENT_PERCENT = 50, 80  # of a limit, whatever the pace
REPEAT = {'EARLY': 7 * DAY, 'URGENT': DAY, 'FULL': DAY}  # until it is seen or over
MEASUREMENT_LATE = 36 * 3600  # a store without a measurement for so long is an alert of its own
MAIL_FAILED = 3600  # a mail that no provider took is written again after this

SOURCE_FILES = 32  # cold_capture.source_inventory
BACKUP_RESERVE = 2 * 1048576  # quota_capture.RESERVE
KEPT = 60  # measurements of one store
LEVELS = ('NONE', 'EARLY', 'URGENT', 'FULL')
FIELDS = ('source_bytes', 'source_files', 'available_bytes')
STORAGE, MEASUREMENT = 'storage', 'measurement'
PORT = 27001


# capacity_profile.json's approved caps, for an observer that was given no BACKUP_CAPACITY_POLICY; a raised cap has to be given to it.
APPROVED = {'compliance': 2097152, 'finance': 524288, 'ledger': 2097152, 'legal': 524288, 'seo': 524288}


def limits_of(member):
    if capacity_policy.configured():
        return capacity_policy.member(member)
    return capacity_policy.derive_member(json.dumps({'version': 1, 'sources': APPROVED}), member)


def pace(rows, value):
    """Per day: the faster of the whole history and the last week; None until two measurements lie at least half a day apart."""
    last, found = rows[-1], []
    for since in (rows[0]['at'], last['at'] - 7 * DAY):
        first = next(r for r in rows if r['at'] >= since)
        if last['at'] - first['at'] >= DAY // 2:
            found.append((value(last) - value(first)) * DAY / (last['at'] - first['at']))
    return max(found, default=None)


def judged(member, rows):
    """What the measurements of one store say: per limit the use, the pace and the days that are left; the nearest one is the store's."""
    last, limits = rows[-1], limits_of(member)
    need = limits['stage'] + limits['repository'] + limits['control_reserve'] + BACKUP_RESERVE
    out = []
    for what, used, limit in (('bytes', lambda r: r['source_bytes'], limits['source']), ('files', lambda r: r['source_files'], SOURCE_FILES)):
        speed = pace(rows, used)
        days = None if speed is None or speed <= 0 else max(0, int((limit - used(last)) / speed))
        out.append({'what': what, 'used': used(last), 'limit': limit, 'percent': 100 * used(last) // limit, 'days_left': days,
                    'full': used(last) > limit})
    speed = pace(rows, lambda r: -r['available_bytes'])
    spare = last['available_bytes'] - need
    out.append({'what': 'free', 'used': last['available_bytes'], 'limit': need, 'percent': None, 'full': spare < 0,
                'days_left': None if speed is None or speed <= 0 else max(0, int(spare / speed))})
    for x in out:
        days, percent = x['days_left'], x['percent'] or 0
        x['level'] = ('FULL' if x['full'] else 'URGENT' if percent >= URGENT_PERCENT or days is not None and days <= URGENT_DAYS
                      else 'EARLY' if percent >= EARLY_PERCENT or days is not None and days <= EARLY_DAYS else 'NONE')
    return out


def nearest(limits):
    return max(limits, key=lambda x: (LEVELS.index(x['level']), -(x['days_left'] if x['days_left'] is not None else 10 ** 9), x['percent'] or 0))


class Watch:
    def __init__(self, root, token, profile, send, *, clients=None, clock=time.time):
        self.root, self.clock, self.profile, self.send = Path(root), clock, profile, send
        self.path, self.outbox = self.root / 'capacity-watch.json', self.root / 'capacity-outbox'
        self.owners = clients or {m: Client(m, m + '.railway.internal', PORT, token) for m in MEMBERS}
        self.lock = threading.RLock()
        self.state = self._read()

    # ---- the state: one small file; one that cannot be read is put aside and begun anew
    def _read(self):
        fresh = {'version': 1, 'began': int(self.clock()), 'asked': {}, 'rows': {m: [] for m in MEMBERS}, 'alerts': {}, 'mails': []}
        try:
            state = json.loads(self.path.read_bytes())
            good = type(state) is dict and set(state) == set(fresh) and state['version'] == 1 and set(state['rows']) == set(MEMBERS)
        except FileNotFoundError:
            return fresh
        except (OSError, ValueError):
            good = False
        if not good:
            os.replace(self.path, self.path.with_suffix('.unreadable'))
            return fresh
        return state

    def _write(self):
        raw, temporary = json.dumps(self.state, sort_keys=True).encode(), self.path.with_suffix('.tmp')
        with temporary.open('wb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.path)

    # ---- measuring
    def _ask(self, member):
        answer = self.owners[member].call('/status', {'member': member, 'boot': 'discover', 'inspect': 'capacity'})
        got = answer.get('capacity') if type(answer) is dict else None
        if type(got) is not dict or any(type(got.get(k)) is not int or got[k] < 0 for k in FIELDS):
            raise Refused('capacity answer')
        return {k: got[k] for k in FIELDS}

    def measure(self, now):
        for m in MEMBERS:
            with self.lock:
                rows, asked = self.state['rows'][m], self.state['asked'].get(m)
                if rows and 0 <= now - rows[-1]['at'] < MEASURE_EVERY or asked is not None and 0 <= now - asked < RETRY_AFTER:
                    continue
                self.state['asked'][m] = now
            try:
                got = self._ask(m)  # outside the lock: an owner may take three seconds
            except (Refused, OSError, ValueError):
                got = None
            with self.lock:
                if got is not None:
                    self.state['rows'][m] = [*(r for r in self.state['rows'][m] if r['at'] < now), {'at': now, **got}][-KEPT:]
                self._write()

    # ---- judging
    def _found(self, now):
        """key -> (level, words) of everything that is wrong now."""
        out = {}
        for m in MEMBERS:
            rows = self.state['rows'][m]
            if now - (rows[-1]['at'] if rows else self.state['began']) >= MEASUREMENT_LATE:
                hours = (now - (rows[-1]['at'] if rows else self.state['began'])) // 3600
                out[f'{MEASUREMENT}:{m}'] = 'URGENT', f'{m}.not-measured-for-{hours}-hours'
            if rows and (x := nearest(judged(m, rows)))['level'] != 'NONE':
                left = 'days-left-not-known' if x['days_left'] is None else f"days-left-{x['days_left']}"
                out[f'{STORAGE}:{m}'] = x['level'], f"{m}.{x['what']}-{x['used']}-of-{x['limit']}.{left}"
        return out

    def judge(self, now):
        with self.lock:
            found, alerts, before = self._found(now), self.state['alerts'], json.dumps(self.state, sort_keys=True)
            for key in [k for k in alerts if k not in found]:
                del alerts[key]
            for key, (level, words) in found.items():
                a = alerts.setdefault(key, {'level': 'NONE', 'seen': 'NONE', 'due': now})
                if LEVELS.index(level) > LEVELS.index(a['level']):
                    a['due'] = now
                a['level'] = level
                a['seen'] = min(a['seen'], level, key=LEVELS.index)  # it fell and rises again: told again
                if a['seen'] != level and now >= a['due']:
                    kind, m = key.split(':')
                    a['due'] = now + REPEAT[level]
                    event = {'set_id': f'capacity-{now}', 'phase': f'{kind}.{level}.{words}'[:96], 'error': 'DISK_PRESSURE',
                             'retained_bytes': self.state['rows'][m][-1]['source_bytes'] if self.state['rows'][m] else None, 'last_complete': None}
                    # one waiting mail per key: the newer word replaces the older one
                    self.state['mails'] = [x for x in self.state['mails'] if x['key'] != key] + [{'key': key, 'event': event}]
            self._tidy()
            if json.dumps(self.state, sort_keys=True) != before:
                self._write()

    # ---- sending: the existing dispatcher (three tries, primary and copy), one folder per mail, gone when it is over
    def _folder(self, mail):
        return self.outbox / f"{mail['event']['set_id']}-{mail['key'].replace(':', '-')}"

    def _tidy(self):
        wanted = {self._folder(x).name for x in self.state['mails']}
        for p in self.outbox.iterdir() if self.outbox.is_dir() else ():
            if p.name not in wanted:
                shutil.rmtree(p)

    def dispatch(self, now):
        with self.lock:
            mails = list(self.state['mails'])
        for mail in mails:
            at = datetime.fromtimestamp(now, timezone.utc)
            said = FallbackDispatcher(self._folder(mail), self.profile, self.send, secondary='hello@zbestmedia.com').step(mail['event'], at)
            ends = {said['primary'], said['secondary']}
            if ends <= {'ACCEPTED', 'UNKNOWN', 'EXHAUSTED', 'EXPIRED'}:
                with self.lock:
                    self.state['mails'] = [x for x in self.state['mails'] if x != mail]
                    if not ends & {'ACCEPTED', 'UNKNOWN'} and mail['key'] in self.state['alerts']:
                        self.state['alerts'][mail['key']]['due'] = min(self.state['alerts'][mail['key']]['due'], now + MAIL_FAILED)
                    self._write()
                    self._tidy()

    def tick(self):
        now = int(self.clock())
        self.measure(now)
        self.judge(now)
        self.dispatch(now)

    def run(self, stop):
        """Its own thread. Nothing that goes wrong here reaches the observer's backup alerts; what is late says so itself (MEASUREMENT_LATE)."""
        while not stop.wait(5):
            try:
                self.tick()
            except Exception as exc:  # noqa: BLE001
                print('CAPACITY_WATCH_FAILED ' + type(exc).__name__, flush=True)
                stop.wait(60)

    # ---- what the operator reads and says
    def status(self, clients=None):
        with self.lock:
            out = {}
            for m, rows in self.state['rows'].items():
                if not rows:
                    out[m] = 'NOT_MEASURED_YET'
                    continue
                grown = rows[-1]['source_bytes'] - rows[0]['source_bytes']
                limits = judged(m, rows)
                near = nearest(limits)
                out[m] = {'measured_at': datetime.fromtimestamp(rows[-1]['at'], timezone.utc).isoformat(), **{k: rows[-1][k] for k in FIELDS},
                          'growth_since_last': rows[-1]['source_bytes'] - rows[-2]['source_bytes'] if len(rows) > 1 else 'NOT_KNOWN',
                          'growth_since': datetime.fromtimestamp(rows[0]['at'], timezone.utc).isoformat(), 'growth': grown if len(rows) > 1 else 'NOT_KNOWN',
                          'growth_per_client': grown // clients if clients and len(rows) > 1 else 'NOT_KNOWN',
                          'first_limit': near['what'], 'days_left': 'NOT_KNOWN' if near['days_left'] is None else near['days_left'], 'level': near['level']}
            return {'stores': out, 'alerts': {k: {'level': a['level'], 'seen': a['seen'] == a['level']} for k, a in sorted(self.state['alerts'].items())}}

    def seen(self):
        """Andre has seen every alert that stands now: no repeats of it, until it is over and comes back or gets worse."""
        with self.lock:
            for a in self.state['alerts'].values():
                a['seen'] = a['level']
            self.state['mails'] = []
            self._write()
            return {'seen': sorted(self.state['alerts'])}

    def answer(self, path, body):
        if path == '/status' and set(body) == {'kind', 'clients'} and body['kind'] == 'capacity_status' and (body['clients'] is None or type(body['clients']) is int and 0 < body['clients'] < 10 ** 6):
            return self.status(body['clients'])
        if path == '/submit' and body == {'action': 'capacity-seen'}:
            return self.seen()
        raise Refused('fixed capacity request')
