"""New money is held after every recovery until Andre said yes (ADR 0062). Here: the report, a new comparison, the yes, and the daily reminder.

Whoever stands in the place of the coordinator answers: the role recover, while it works and after it. All that is known is on its volume: the report
of the last comparison, and the yes. Who gives the commands has the coordination token; nobody else is asked who he is.
"""
import json
import re
import threading
import time

from leftover import publish
from metadata_retirement import read
from owner_wire import Refused, again, canonical, decode
from recovery_books import SHOW, Refused as Refused_books, digest, yes_to

YES = 'recovery-yes.json'
YES_WITHIN = 3600  # seconds
PART = 6000  # characters of the report in one answer, which the wire bounds
KINDS = ('recovery_report', 'recovery_check', 'recovery_yes')


def report(root):
    from recovery_controller import REPORT
    if not (root / REPORT).is_file():
        raise Refused('there is no report of a recovery here')
    return json.loads(read(root / REPORT, 2 * 1048576))


def held(root):
    """New money waits for a yes: the recovery is over, and nobody has given it."""
    from recovery_controller import REPORT
    from recovery_service import RESULT
    return (root / RESULT).is_file() and (root / REPORT).is_file() and not (root / YES).exists()


def next_step(value, waits):
    if value.get('refused'):
        return 'nothing was opened. to open on exactly these disagreements give recover-trigger with accepted ' + value['accepted']
    if not waits:
        return 'nothing. new money is not held'
    if value['missing']:
        return 'do what stands at each line under missing, then recovery check'
    return 'recovery check, then recovery yes ' + yes_to(value)


def told(root, part):
    value, waits = report(root), held(root)
    text = canonical(value).decode()
    return {'sha256': digest(value), 'parts': len(text) // PART + 1, 'text': text[part * PART:(part + 1) * PART], 'held': waits, 'yes_to': yes_to(value), 'next': next_step(value, waits)}


def control(c, path, body):
    """c: the coordinator that stands here."""
    kind = body['kind']
    if path == '/status' and kind == 'recovery_report' and set(body) == {'kind', 'part'} and type(body['part']) is int and body['part'] >= 0:
        return {**told(c.root, body['part']), 'check': getattr(c, 'check', None)}
    if not held(c.root):
        if kind == 'recovery_yes' and (c.root / YES).exists() and decode(read(c.root / YES))['yes_to'] == body.get('yes_to'):
            return {'held': False}  # the answer was lost
        raise Refused('new money is not held here')
    if path == '/submit' and body == {'kind': 'recovery_check'}:
        if not c.stripe_key:
            raise Refused('only the role recover has the key of Stripe; give this service its start command back until the yes')
        if not c.front.opened:
            raise Refused('the services are not open; compare when they are')
        with c.control_lock:
            worker = getattr(c, 'check_worker', None)
            if worker is None or not worker.is_alive():
                c.check = {'state': 'RUNNING'}
                c.check_worker = threading.Thread(target=compare_again, args=(c,), name='books-against-stripe', daemon=True)
                c.check_worker.start()
        return c.check
    if path == '/submit' and kind == 'recovery_yes' and set(body) == {'kind', 'yes_to'} and re.fullmatch('[0-9a-f]{64}', str(body['yes_to'])):
        return yes(c, body['yes_to'])
    raise Refused('fixed recovery question')


def scope(root):
    from recovery_service import SELECTION
    return decode(read(root / SELECTION))['scope']


def compare_again(c):
    """Finance and the Ledger work meanwhile: what is booked while they are read is missing here, and the next comparison has it."""
    import provider_recovery
    from recovery_controller import judged, keep_report
    from supervisor_log import word
    try:
        wanted, now, before = scope(c.root), int(time.time()), report(c.root)
        c.reading = max(int(time.time() * 1000), getattr(c, 'reading', 0) + 1)  # each comparison reads anew, also two in one second
        _, new = judged(c, provider_recovery.transport_from_key(c.stripe_key, wanted['mode']), wanted, c.reading, time.time, SHOW, before['books_until'])
        keep_report(c.root, {**new, 'business': before.get('business')})
        said = {'state': 'COMPARED', 'yes_to': yes_to(new), 'missing': len(new['missing']), 'disagree': digest(new['disagree']) if new['disagree'] else 'none', 'at': now}
    except (Refused, Refused_books) as exc:
        said = {'state': 'REFUSED', 'why': str(exc)[:200]}
    except Exception as exc:  # noqa: BLE001 - it opens and shuts nothing
        said = {'state': 'REFUSED', 'why': word(exc)}
    c.check = said


def yes(c, name):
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


def notices(c):
    """For the observer, which tells it every day until the yes."""
    try:
        if not held(c.root):
            return []
        value = report(c.root)
        return [{'word': 'NEW_MONEY_IS_HELD', 'member': 'finance', 'what': yes_to(value), 'used': len(value['missing']), 'limit': 0 if c.stripe_key else 1}]
    except (Refused, OSError, ValueError, KeyError):
        return []
