"""Offline operator capacity report from a fresh, names-and-byte-counts export.

No provider calls or file-content inspection. Supplied measurements are not
independently authenticated by this command. Nonzero exit blocks admission.

sitting_report (Gate 5, N24): what the sitting and the admission run ask, and the sitting runner asks the same function: how big is every store
today and how much room is left. Growth is NOT part of it: there is no client before opening. report() below, with a growth, is the
rehearsal's arithmetic.
"""
import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import stat
from pathlib import Path

PROFILE = Path(__file__).with_name('capacity_profile.json')
MEMBERS = {'ledger', 'legal', 'compliance', 'finance', 'seo'}
SOURCE_FILES = 32  # deploy/docker/maintenance/cold/cold_capture.py: a store with more files gets no backup
BACKUP_RESERVE = 2097152  # quota_capture.RESERVE: a backup leaves this much of the volume free
MOST_BYTES = 2 ** 63 - 1
WORD = re.compile('[A-Z][A-Z0-9_]{0,80}')  # a word of ours, never a text of a file or of a library
INSTANT = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-5][0-9])')  # as the runner reads it (freeze_plan.CANONICAL_INSTANT)
TODAY_ONLY = 'TODAY_BELOW_THE_LIMITS_GROWTH_NOT_MEASURED'
TODAY_NOTE = ("today's bytes, files and free space of all five stores are below the limits (measured after begin); growth is NOT measured in "
              'production: there is no client before opening')
WAYS_OUT = {
    'HALF_OF_THE_BYTE_LIMIT_REACHED': 'do not raise the limit yourself: the daily backup refuses this store at the limit. Leave the step open, call the '
                                      'coordinator; a higher limit needs Andre and new images',
    'HALF_OF_THE_FILE_LIMIT_REACHED': 'the daily backup refuses this store with more than 32 files. Delete nothing. Leave the step open, call the coordinator',
    'NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP': 'do NOT enlarge the volume: it cannot be made smaller again, and every later export of this plan refuses a volume of another size (VOLUME_FACTS). Delete nothing. Leave the step open, call the coordinator',
    'GROWTH_IS_NOT_MEASURED_HERE': 'take one_client_growth_bytes out of the file: there is no client before opening, so nobody can have measured it; close again'}


def act_from(limit):
    """The smallest number, bytes or files, at which somebody has to act: half of the limit. The rehearsal asks here too."""
    return (limit + 1) // 2


def refused_from(limit):
    """The smallest number at which the backup refuses the store: the limit itself is still carried."""
    return limit + 1


def stores_of(observation, now, future_skew_seconds):
    if type(observation) is not dict or set(observation) != {'measured_at', 'stores'}:
        raise ValueError('MEASUREMENT_SCHEMA')
    stamp = dt.datetime.fromisoformat(observation['measured_at'].replace('Z', '+00:00'))
    if stamp.tzinfo is None or not -future_skew_seconds <= (now - stamp).total_seconds() <= 3600:
        raise ValueError('FRESH_MEASUREMENT_REQUIRED')
    stores = observation['stores']
    if type(stores) is not dict or set(stores) != MEMBERS:
        raise ValueError('ALL_FIVE_STORES_REQUIRED')
    return stores


def sitting_report(observation, now, profile=None, future_skew_seconds=0):
    """Today's size and room of the five stores. 'refusal' is None, or the code that names every store and its reason; 'ways_out' says what to do.
    A store is judged on what is there: a file with a growth in it (of an old form) is told so, beside a size that is too large."""
    stores = stores_of(observation, now, future_skew_seconds)
    profile = profile if profile is not None else json.loads(PROFILE.read_text())
    rows, holds, empty = [], [], []
    for name in sorted(MEMBERS):
        item = stores[name]
        fields = {'source_bytes', 'source_files', 'available_bytes'}
        grown = type(item) is dict and 'one_client_growth_bytes' in item
        if type(item) is not dict or not grown and set(item) != fields or grown and not set(item) <= fields | {'one_client_growth_bytes'}:
            raise ValueError('STORE_MEASUREMENT_SCHEMA')
        if any(type(item[k]) is not int or not 0 <= item[k] <= MOST_BYTES for k in fields & set(item)):
            raise ValueError('NONNEGATIVE_BYTE_COUNTS_REQUIRED')
        size, files, free = (item.get(k) for k in ('source_bytes', 'source_files', 'available_bytes'))
        cap, limits = profile['policy']['sources'][name], profile['capture_limits'][name]
        need = limits['stage'] + limits['repository'] + limits['control_reserve'] + BACKUP_RESERVE
        reasons = [reason for reason, found in (
            ('HALF_OF_THE_BYTE_LIMIT_REACHED', size is not None and size >= act_from(cap)),
            ('HALF_OF_THE_FILE_LIMIT_REACHED', files is not None and files >= act_from(SOURCE_FILES)),
            ('NOT_ENOUGH_FREE_SPACE_FOR_A_BACKUP', free is not None and free < need),
            ('GROWTH_IS_NOT_MEASURED_HERE', grown)) if found]
        if size == 0 or files == 0:
            empty.append(name)
        holds += [(name, reason) for reason in reasons]
        rows.append(dict(store=name, source_bytes=size, cap_bytes=cap, percent=None if size is None else 100 * size // cap, source_files=files,
                         files_limit=SOURCE_FILES, available_bytes=free, a_backup_needs_bytes=need, reasons=reasons))
    refusal = 'EMPTY_MEASUREMENT:' + ','.join(empty) if empty else 'HOLD:' + ','.join(':'.join(h) for h in holds) if holds else None
    ways = [{'store': name, 'how': 'a store that runs is never empty. Look whether the command named this service and its folder correctly, and measure it again'} for name in empty] or [
        {'store': name, 'reason': reason, 'how': WAYS_OUT[reason]} for name, reason in holds]
    return dict(schema=2, measured_at=observation['measured_at'], measurement_origin='operator-supplied; verify custody at sitting',
                status='HOLD' if refusal else TODAY_ONLY, refusal=refusal, ways_out=ways, note=None if refusal else TODAY_NOTE, stores=rows,
                growth='NOT_MEASURED_IN_PRODUCTION', production_changed=False)


def report(observation, now, profile=None, future_skew_seconds=0):
    # profile: the parsed capacity_profile.json; the sitting runner passes the bytes it hashed (no second read).
    # future_skew_seconds (round 11, rt-gremlin validation-inconsistent:20): how far measured_at may be AHEAD of now
    # (clock difference). 0 for this command on its own; the sitting runner passes its CAPTURE_SKEW (60 s), the same
    # allowance its fresh_capture gives every readback, so the two checks agree.
    stores = stores_of(observation, now, future_skew_seconds)
    caps = (profile if profile is not None else json.loads(PROFILE.read_text()))['policy']['sources']
    rows = []
    for name in sorted(MEMBERS):
        item = stores[name]
        if type(item) is not dict or set(item) != {'source_bytes', 'one_client_growth_bytes'}:
            raise ValueError('STORE_MEASUREMENT_SCHEMA')
        size, growth = item['source_bytes'], item['one_client_growth_bytes']
        if type(size) is not int or size < 0 or (growth is not None and (type(growth) is not int or growth < 0)):
            raise ValueError('NONNEGATIVE_BYTE_COUNTS_REQUIRED')
        cap = caps[name]
        if size >= act_from(cap):
            status = 'HOLD_QUALIFY_LIMIT_BEFORE_MORE_GROWTH'
        elif growth is None:
            status = 'HOLD_CLIENT_GROWTH_UNKNOWN'
        elif size + growth >= act_from(cap):
            status = 'HOLD_NEXT_CLIENT_REACHES_50_PERCENT'
        else:
            status = 'BELOW_MANUAL_THRESHOLD'
        rows.append(dict(store=name, source_bytes=size, cap_bytes=cap,
                         percent=round(100 * size / cap, 2),
                         one_client_growth_bytes=growth, status=status))
    return dict(schema=1, measured_at=observation['measured_at'],
                measurement_origin='operator-supplied; verify custody at sitting',
                status='HOLD' if any(r['status'].startswith('HOLD') for r in rows) else 'CAPACITY_ONLY_PASS',
                stores=rows, production_changed=False)


def strict(raw):
    """Round 20: the JSON the sitting runner would accept: no key twice, no NaN or Infinity."""
    def no_dupes(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError('DUPLICATE_KEY')
        return dict(pairs)
    def no_constant(name):
        raise ValueError('NON_FINITE_NUMBER')
    return json.loads(raw, object_pairs_hook=no_dupes, parse_constant=no_constant)

LARGEST_FILE = 2_000_000  # as the sitting runner reads evidence
BESIDE_THE_MEASUREMENT = {'portal_health_read_from', 'end_state_export'}  # what the close file of the step capacity holds beside it


def credentials():
    """credential_plan.py beside this file, by its path: the sentences and the clean parser. Only for the command, not for who imports this module."""
    spec = importlib.util.spec_from_file_location('credential_plan', Path(__file__).with_name('credential_plan.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def measurement(path):
    """The measurement of a file that holds it alone or is the close file of the step (round 25: the step says "run capacity_report on the file"). A refusal has a word."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))  # round 25 (rt-siphon R24-SI2): a pipe never waits, and nothing is read before its kind and size are known
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError('EVIDENCE_NOT_A_REGULAR_FILE')
            with open(fd, 'rb', closefd=False) as f:
                raw = f.read(LARGEST_FILE + 1) if st.st_size <= LARGEST_FILE else None
        finally:
            os.close(fd)
    except OSError:
        raise ValueError('EVIDENCE_UNREADABLE') from None
    if raw is None or len(raw) > LARGEST_FILE:
        raise ValueError('EVIDENCE_TOO_LARGE')
    if raw.startswith(b'\xef\xbb\xbf'):
        raise ValueError('EVIDENCE_HAS_A_BYTE_ORDER_MARK')  # round 27 (rt-gremlin GREMLIN-4): named, as the runner names it
    try:
        file = strict(raw.decode('utf-8'))  # round 26 (rt-inquisitor INQ-6): the parser alone would guess UTF-16 from the bytes
    except UnicodeDecodeError:
        raise ValueError('EVIDENCE_NOT_UTF8') from None
    except ValueError as e:
        raise ValueError('EVIDENCE_' + str(e) if str(e) in ('DUPLICATE_KEY', 'NON_FINITE_NUMBER') else 'EVIDENCE_MALFORMED') from None
    except RecursionError:
        raise ValueError('EVIDENCE_MALFORMED') from None
    if type(file) is not dict:
        raise ValueError('EVIDENCE_NOT_AN_OBJECT')
    observation = {k: v for k, v in file.items() if k not in BESIDE_THE_MEASUREMENT}
    if type(observation.get('measured_at')) is not str or INSTANT.fullmatch(observation['measured_at']) is None:
        raise ValueError('CAPACITY_MEASURED_AT_NOT_CANONICAL' if 'measured_at' in observation else 'CAPACITY_MEASUREMENT_SCHEMA')
    return observation


NO_SENTENCES = ('credential_plan.py beside this program could not be read. Exchange nothing and give the same command again. If it stays so, look whether the disk is connected; then call the coordinator')


def main(argv=None):
    try:
        c = credentials()
    except (Exception, KeyboardInterrupt) as e:  # round 26 (rt-blackout BLACKOUT-7): without the sentences there is still one, and no traceback
        print(json.dumps({'status': 'HOLD', 'refusal': 'NOT_DONE:' + type(e).__name__, 'ways_out': [{'how': NO_SENTENCES}], 'category': 'INVALID_OR_STALE_CAPACITY_MEASUREMENT'}))
        return 2
    p = c.Arguments(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('measurement', help='Private JSON byte-count export, no client content; or the close file of the step capacity')
    path = p.parse_args(argv).measurement
    try:
        result = sitting_report(measurement(path), dt.datetime.now(dt.timezone.utc))
    except (Exception, KeyboardInterrupt) as e:  # round 22: also a size no float can hold (OverflowError) or a file nested too deep for the parser (RecursionError); never a traceback
        code = str(e) if type(e) is ValueError and WORD.fullmatch(str(e)) else 'NOT_DONE:' + type(e).__name__
        code = code if code.startswith(('EVIDENCE_', 'CAPACITY_', 'NOT_DONE')) else 'CAPACITY_' + code
        print(json.dumps({'status': 'HOLD', 'refusal': code, 'ways_out': c.screen(code, ()), 'category': 'INVALID_OR_STALE_CAPACITY_MEASUREMENT'}))
        return 2
    print(json.dumps(result, indent=2))
    return 2 if result['status'] == 'HOLD' else 0


if __name__ == '__main__':
    raise SystemExit(main())
