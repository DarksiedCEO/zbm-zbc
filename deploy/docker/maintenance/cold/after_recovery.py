"""New money is held after every recovery until Andre said yes (ADR 0062). Here: the report, a new comparison, the yes, the daily reminder, and the watch after it.

After the yes the books are compared once a day for as long as an event can still come (watch): somebody may have booked by hand what comes later.

Whoever stands in the place of the coordinator answers: the role recover, while it works and after it. All that is known is on its volume: the report
of the last comparison, and the yes. Who gives the commands has the coordination token; nobody else is asked who he is.
"""
import json
import re
import threading
import time

from leftover import publish, there
from metadata_retirement import read
from owner_wire import Refused, again, canonical, decode
from recovery_books import SHOW, Refused as Refused_books, digest, yes_to

YES = 'recovery-yes.json'
WATCH = 'recovery-watch.json'
YES_WITHIN = 3600  # seconds
DAY = 86400
WATCHED = 31 * DAY  # after the yes. Stripe keeps an event for 30 days, and so long somebody can have it sent again; a day for the clocks
AT_MOST = 90 * DAY  # as long as something is on its way
TWICE = 900  # between the two looks that a difference has to stand
AGAIN_AFTER = 3600  # a comparison that was refused
PART = 6000  # characters of the report in one answer, which the wire bounds
KINDS = ('recovery_report', 'recovery_check', 'recovery_yes')


def report(root):
    from recovery_controller import REPORT
    if not there(root / REPORT):
        raise Refused('there is no report of a recovery here')
    return json.loads(read(root / REPORT, 2 * 1048576))


def held(root):
    """New money waits for a yes: the recovery is over, and nobody has given it."""
    from recovery_controller import REPORT
    from recovery_service import RESULT
    return there(root / RESULT) and there(root / REPORT) and not there(root / YES)


def disagrees(root, value):
    """The digest of what the books hold and Stripe does not have, or None. What Andre has opened on is no news."""
    name = digest(value['disagree']) if value['disagree'] else None
    return None if name in (None, scope(root)['accepted']) else name


def next_step(root, value, waits, check=None):
    """What a person reads first: it says what the comparison says, and nothing else is ever a reason for a yes."""
    if value.get('refused'):
        return 'nothing was opened. to open on exactly these disagreements give recover-trigger with accepted ' + value['accepted']
    if (check or {}).get('state') == 'REFUSED':
        return 'the last comparison was refused: ' + check['why'] + '. what stands here is older. recovery check again'
    free = '' if waits else 'new money is not held. '
    if disagrees(root, value):
        return free + 'THE BOOKS AND STRIPE DISAGREE: see each line under disagree. an entry by hand whose event came later is taken back by a correction that reverses it. then recovery check'
    if value['missing']:
        return free + 'do what stands at each line under missing, then recovery check'
    return 'recovery check, then recovery yes ' + yes_to(value) if waits else free + 'nothing is to be done'


def told(root, part, waits=None, check=None):
    value, waits = report(root), held(root) if waits is None else waits
    text = canonical(value).decode()
    return {'sha256': digest(value), 'parts': len(text) // PART + 1, 'text': text[part * PART:(part + 1) * PART], 'held': waits, 'yes_to': yes_to(value), 'next': next_step(root, value, waits, check)}


def one_at_a_time(c):
    """One lock over the comparisons and the yes of this program."""
    return c.__dict__.setdefault('books_lock', threading.RLock())


def under_way(c):
    worker = getattr(c, 'check_worker', None)
    return worker is not None and worker.is_alive()


def begins(c, work):
    c.check_worker = threading.Thread(target=work, args=(c,), name='books-against-stripe', daemon=True)
    c.check_worker.start()


def control(c, path, body):
    """c: the coordinator that stands here."""
    kind = body['kind']
    given = there(c.root / YES)  # Finance is asked each time: its volume may be an older one than the yes, and then it holds again
    waits = held(c.root) or given and again(lambda: c.clients['finance'].call('/status', {'member': 'finance', 'boot': 'discover'})).get('new_money_held') is not False
    if path == '/status' and kind == 'recovery_report' and set(body) == {'kind', 'part'} and type(body['part']) is int and body['part'] >= 0:
        check = getattr(c, 'check', None)
        return {**told(c.root, body['part'], waits, check), 'check': check}
    if not waits:
        if kind == 'recovery_yes' and given and decode(read(c.root / YES))['yes_to'] == body.get('yes_to'):
            return {'held': False}  # the answer was lost
        if kind != 'recovery_check' or not given:
            raise Refused('new money is not held here')
    if path == '/submit' and body == {'kind': 'recovery_check'}:
        if not c.stripe_key:
            raise Refused('only the role recover has the key of Stripe; give this service its start command back until the yes')
        if not c.front.opened:
            raise Refused('the services are not open; compare when they are')
        with one_at_a_time(c):
            if not under_way(c):
                c.check = {'state': 'RUNNING'}
                begins(c, compare_again)
        return c.check
    if path == '/submit' and kind == 'recovery_yes' and set(body) == {'kind', 'yes_to'} and re.fullmatch('[0-9a-f]{64}', str(body['yes_to'])):
        with one_at_a_time(c):  # no comparison begins until Finance has heard it
            return yes(c, body['yes_to'])
    raise Refused('fixed recovery question')


def scope(root):
    from recovery_service import SELECTION
    return decode(read(root / SELECTION))['scope']


def compare_now(c):
    """Finance and the Ledger work meanwhile: what is booked while they are read is missing here, and the next comparison has it."""
    import provider_recovery
    from recovery_controller import judged, keep_report
    wanted, before = scope(c.root), report(c.root)
    c.reading = max(int(time.time() * 1000), getattr(c, 'reading', 0) + 1)  # each comparison reads anew, also two in one second
    _, new = judged(c, provider_recovery.transport_from_key(c.stripe_key, wanted['mode']), wanted, c.reading, time.time, SHOW, before['books_until'])
    keep_report(c.root, {**new, 'business': before.get('business')})
    return new, digest(new['disagree']) if new['disagree'] else 'none'


def compare_again(c):
    """For a person."""
    from supervisor_log import word
    try:
        now = int(time.time())
        new, disagree = compare_now(c)
        if there(c.root / YES):
            publish(c.root / WATCH, canonical({'at': now, 'first': None, 'differ': len(differences(c, new, disagree))}))
        said = {'state': 'COMPARED', 'yes_to': yes_to(new), 'missing': len(new['missing']), 'disagree': disagree, 'at': now}
    except (Refused, Refused_books) as exc:
        said = {'state': 'REFUSED', 'why': str(exc)[:200]}
    except Exception as exc:  # noqa: BLE001 - it opens and shuts nothing
        said = {'state': 'REFUSED', 'why': word(exc)}
    c.check = said


def yes(c, name):
    if under_way(c):
        raise Refused('a comparison is under way; a yes names the latest one, so wait for its end')
    v = getattr(c, 'check', None) or {}
    if v.get('state') != 'COMPARED' or v['yes_to'] != name or not 0 <= time.time() - v['at'] <= YES_WITHIN:
        raise Refused('a yes names the latest recovery check, at most an hour old')
    if v['missing']:
        raise Refused('something is still missing in the books; do what the report says, then recovery check')
    if v['disagree'] not in ('none', scope(c.root)['accepted']):
        raise Refused('books and Stripe disagree in another way than was accepted; contact the coordinator of this project')
    order = {'member': 'finance', 'boot': c.doc['boots']['finance'], 'action': 'money-yes', 'report_sha256': name}
    if again(lambda: c.clients['finance'].call('/submit', order)) != {'held': False}:
        raise Refused('the hold did not end')
    publish(c.root / YES, canonical({'yes_to': name, 'at': int(time.time())}))
    return {'held': False}


# ---- after the yes
def differences(c, value, disagree):
    """The names of what differs now; not what Andre has opened on."""
    return sorted({m['id'] for m in value['missing']} | ({disagree} - {'none', scope(c.root)['accepted']}))


def watched(c, now):
    """Is it still compared by itself? Longer than that only as long as something is on its way."""
    at = decode(read(c.root / YES))['at']
    return now <= at + WATCHED or now <= at + AT_MOST and bool(report(c.root)['on_its_way'])


def watching(root):
    return decode(read(root / WATCH)) if there(root / WATCH) else {'at': 0, 'first': None, 'differ': 0}


def watch(c, now):
    """Asked at every look. Once a day it compares, and shuts and holds nothing."""
    if not c.stripe_key or not c.front.opened or not there(c.root / YES) or not watched(c, now):
        return
    worker, last = getattr(c, 'scheduled_worker', None), watching(c.root)
    due = last['first']['at'] + TWICE if last['first'] else max(last['at'], decode(read(c.root / YES))['at']) + DAY
    if now < max(due, getattr(c, 'watch_refused', 0) + AGAIN_AFTER) or worker is not None and worker.is_alive():
        return
    with one_at_a_time(c):
        if not under_way(c):
            begins(c, lambda c: compare_by_itself(c, now))


def compare_by_itself(c, now):
    """What Stripe has just done is not in the books for a moment: only what stands at two looks is told."""
    try:
        last = watching(c.root)
        names = differences(c, *compare_now(c))
        if names and not last['first']:
            publish(c.root / WATCH, canonical({**last, 'first': {'at': now, 'names': names[:100]}}))
            return
        both = set(names) & set(last['first']['names']) if names else ()
        publish(c.root / WATCH, canonical({'at': now, 'first': None, 'differ': len(both)}))
    except Exception:  # noqa: BLE001 - it is tried again
        c.watch_refused = now


def notices(c, states=None, now=None):
    """For the observer, which tells it every day."""
    def add(word, what=None, used=0, limit=0):
        return [{'word': word, 'member': 'finance', 'what': what, 'used': used, 'limit': limit}]
    try:
        now = int(time.time()) if now is None else now
        again_held = ((states or {}).get('finance') or {}).get('new_money_held') is True
        if held(c.root) or there(c.root / YES) and again_held:
            value = report(c.root)
            if c.stripe_key and disagrees(c.root, value):
                return add('NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE', used=len(value['disagree']))
            return add('NEW_MONEY_IS_HELD', yes_to(value), len(value['missing']), 0 if c.stripe_key else 1)
        if not there(c.root / YES):
            return []
        if not watched(c, now):
            return add('THE_WATCH_AFTER_THE_RECOVERY_IS_OVER') if c.stripe_key else []
        differ = watching(c.root)['differ']
        return (add('BOOKS_AND_STRIPE_DIFFER', used=differ) if differ else []) + (add('NOBODY_COMPARES_BOOKS_AND_STRIPE', used=max(0, decode(read(c.root / YES))['at'] + WATCHED - now) // DAY + 1) if not c.stripe_key else [])
    except (Refused, OSError, ValueError, KeyError):
        return []
