"""New money is held after every recovery until Andre said yes (ADR 0062). Here: the report, a new comparison, the yes, the daily reminder, and the watch after it.

After the yes the books are compared once a day for as long as an event can still come (watch): somebody may have booked by hand what comes later.
A watch that cannot look says so. That nothing was found is said only of a comparison that was made.

Whoever stands in the place of the coordinator answers: the role recover, while it works and after it. All that is known is on its volume: the report
of the last comparison, and the yes. Who gives the commands has the coordination token; nobody else is asked who he is.
"""
import json
import re
import threading
import time

from leftover import aside, publish, there
from metadata_retirement import read
from owner_wire import NoAnswer, Refused, again, canonical, decode
from recovery_books import LOOK, SHOW, Refused as Refused_books, digest, door, held_by_name, is_open, nothing_to_do, stands, yes_to
import advice
import release
import twice
from money_hold import NOTHING, UNREAD
from advice import BOOKS, BUSY, HANGS, KEY, NEWS, NO_KEY, NO_RIGHT, OTHER_KEY, OWNERS, SHORT, STRIPE_AWAY, TO_DO, UNKNOWN, VOLUME
from telling import when

YES = 'recovery-yes.json'
ASKED = 'recovery-yes-asked.json'  # Finance was asked to end the hold; whether it did, it says itself
WATCH = 'recovery-watch.json'
ONE_COPY = 'ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ'
YES_WITHIN = 3600  # seconds
DAY = 86400
WATCHED = 31 * DAY  # after the yes. Stripe keeps an event for 30 days, and so long somebody can have it sent again; a day for the clocks
AT_MOST = 90 * DAY  # as long as something is on its way
TWICE = 900  # between the two looks that a difference has to stand
AGAIN_AFTER = 3600  # a comparison that was refused
SOON = 600  # money moved between a comparison and its list: who stays held for that waits no day for the next one
BLIND = 30 * 3600  # without a real comparison: it was due after 24 hours, and refused or not begun for six more
PART = 6000  # characters of the report in one answer, which the wire bounds
KINDS = ('recovery_report', 'recovery_check', 'recovery_yes', 'recovery_release')


def copies_of_the_report(root):
    from recovery_controller import REPORTS
    return twice.copies(root, REPORTS, lambda v: type(v) is dict and {'missing', 'disagree', 'pages', 'books_until'} <= set(v), lambda path: json.loads(read(path, 2 * 1048576)))


def whole(root):
    return len(twice.good(copies_of_the_report(root))) == 2


def report(root):
    """The newest one that can be read. None: that is told as what it is, and never that there was no recovery, while another record of this volume knows of one. If only one can be read it may be one step older than the other was (item 107): it
    holds what it holds, but no word of a person in it counts, also not after a comparison: he may have taken it back since (item 113). He says it again."""
    good = twice.good(copies_of_the_report(root))
    if len(good) == 2:
        return good[0]
    if good:
        v, let_go = good[0], good[0].get('let_go', {})
        held = {n: {**i, 'for': sorted({*i['for'], *let_go.get(n, ())}), 'rests': False} for n, i in v.get('stay_held', {}).items()}
        held.update({n: {'for': x, 'client': None, 'cents': None, 'rests': False} for n, x in let_go.items() if n not in held})
        return {**v, 'one_copy': True, 'released': [], 'released_for': {}, 'let_go': {}, 'stay_held': held, 'looked': {}, 'pages': [{**p, 'settled': None} for p in (*v['pages'], *v.get('looked', {}).values())]}
    if is_gone(root):
        raise Refused(advice.REPORT_IS_GONE)
    raise Refused('there is no report of a recovery here')


def is_gone(root):
    """There was a report: something stands in its place, or another record of this volume knows of a recovery."""
    from recovery_service import RESULT
    return False in copies_of_the_report(root).values() or there(root / RESULT) or there(root / YES)


def lost_until(root):
    """From when on nobody knows, if no report says it: the record of the recovery has it; or else nobody knows."""
    try:
        return decode(read(root / 'recovery-bootstrap.json'))['old']['recovery']['provider']['books_until']
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(0))


def held(root):
    """New money waits for a yes: the recovery is over, and nobody has given it."""
    from recovery_service import RESULT
    return there(root / RESULT) and not there(root / YES)


def disagrees(root, value):
    """The digest of what the books hold and Stripe does not have, or None. What Andre has opened on is no news."""
    name = digest(value['disagree']) if value['disagree'] else None
    return None if name in (None, scope(root)['accepted']) else name


REASONS = (  # how a refusal begins, and what is told. A test reads every refusal of recovery_books
    ('Stripe was not read', STRIPE_AWAY), (('a list of Stripe is', 'the lists of Stripe do not', 'the answers of Stripe change'), SHORT),
    (('the account of the request', 'the mode of the request'), OTHER_KEY),
    (('Stripe names a state', 'a refund or a dispute of Stripe names neither', 'a line of Stripe has another', 'there is money of another', 'the comparison does not', 'more is missing', 'books and Stripe disagree'), NEWS),
    (('the log of Finance', 'a line of Finance', 'the chain of', 'a ledger event twice', 'an entry of the journal', 'booked twice', 'money of another form', 'the ledger knows'), BOOKS))


def reason(exc):
    """Why nothing was compared, in the words of the mail, which also says what to do."""
    status = getattr(exc, 'status', None)
    if status in (401, 403):
        return KEY if status == 401 else NO_RIGHT
    known = next((why for starts, why in REASONS if str(exc).startswith(starts)), None)
    return known or (VOLUME if isinstance(exc, OSError) else OWNERS if isinstance(exc, Refused) else UNKNOWN)


def utc(at):
    return when(int(at)) if at else 'at no known time'


DOOR_SILENT = 'Finance did not answer, so nothing was changed. Give it again'
NO_ANSWER = 'Finance does not answer, so this is only what was known here. '
NO_YES = 'FINANCE HOLDS NO NEW MONEY, ALTHOUGH NOBODY SAID YES HERE. ' + advice.NO_YES + '. '


def next_step(root, value, waits, check=None, blind=None):
    """What a person reads first: it says what the comparison says, and nothing else is ever a reason for a yes. blind: why the watch cannot look."""
    if value.get('refused'):
        return advice.ACCEPT + value['accepted']
    if value.get('one_copy'):
        return advice.ONE_COPY
    if value.get('made_anew'):
        return advice.MADE_ANEW + next_step(root, {k: v for k, v in value.items() if k != 'made_anew'}, waits, check, blind)
    if (check or {}).get('state') == 'REFUSED':
        return 'the last comparison was refused: ' + check['why'] + '. what stands here is older' + advice.CHECK_AGAIN
    free = '' if waits else 'new money is not held. '
    if blind and not waits:
        free += 'the books are NOT compared with Stripe: ' + blind + '. what stands here is of ' + utc(value.get('compared_at')) + '. ' + TO_DO[blind] + '. '
    if disagrees(root, value):
        return free + 'THE BOOKS AND STRIPE DISAGREE: ' + advice.DISAGREE
    if value['missing']:
        return free + advice.EACH_LINE
    now = is_open(value)
    if waits:
        return (advice.NO_PAGE_FOR_ANYBODY if 'lost' in now else '') + (advice.SECOND_LOOK if 'look' in now else '') + (advice.PAGES_ARE_OPEN % len(value['open_pages']) if value.get('open_pages') else '') + advice.YES_TO + yes_to(value)
    for what, text in (('lost', advice.NO_PAGE_FOR_ANYBODY), ('held', '%d invoices are held by their names, see pages: nobody is asked to pay them. '), ('same_work', advice.MAY_BE_THE_SAME_WORK), ('twice', advice.SOMEBODY_PAYS_TWICE), ('look', advice.SECOND_LOOK)):
        free += (text % now[what] if '%d' in text else text) if what in now else ''
    waiting = advice.THEY_WAIT % len({p['client'] for p in value['asked']}) if value.get('asked') else advice.SOMEBODY_MAY_WAIT if value.get('asked_unread') else ''
    free += waiting
    return free.strip() if blind else free + ('' if now or waiting else 'nothing is to be done. ') + 'last compared ' + utc(value.get('compared_at'))


def told(root, part, waits=None, check=None, blind=None, first=''):
    value, waits = report(root), held(root) if waits is None else waits
    by_client = {}
    for n, i in sorted(held_by_name(value).items(), key=lambda x: -(x[1]['cents'] or 0)):
        by_client.setdefault(str(i['client']), []).append({'invoice': n, 'cents': i['cents']})
    settled = lambda p: {**p, 'do': p['do'].split(advice.NO_PAGE_AT_ALL)[0] + advice.IS_SETTLED} if p.get('settled') and p.get('do') else p
    value = {**value, 'held_by_client': by_client, 'pages': list(map(settled, value['pages']))}  # so that letting go is quick
    text, now = canonical(value).decode(), int(time.time())
    if not waits and not blind and there(root / YES) and not over(root, now) and now - last(root, now) >= BLIND:
        blind = UNKNOWN  # whoever asks: an old comparison is no word about today
    return {'sha256': digest(value), 'parts': len(text) // PART + 1, 'text': text[part * PART:(part + 1) * PART], 'held': waits, 'yes_to': yes_to(value), 'last_compared': utc(value.get('compared_at')), 'next': first + next_step(root, value, waits, check, blind)}


def blind(c, now):
    """For the report: why nothing is compared at present, also before it is told by mail."""
    if not there(c.root / YES) or over(c.root):
        return None
    return NO_KEY if not c.stripe_key else getattr(c, 'watch_why', None) or (not_compared(c, now) or (None,))[0]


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
    was_held, given = held(c.root), there(c.root / YES)
    says = finance_holds(c, 2 if path == '/status' else 30) if was_held or given else False
    if says is None and not was_held and path != '/status':
        raise Refused('finance does not say whether it holds new money; try again')
    if was_held and says is False and late(c):
        was_held, given = False, True
    waits = was_held if says is None else says
    if path == '/status' and body == {'kind': 'recovery_release'}:
        return getattr(c, 'release', None) or {'state': 'NOTHING'}
    if path == '/status' and kind == 'recovery_report' and set(body) == {'kind', 'part'} and type(body['part']) is int and body['part'] >= 0:
        check = getattr(c, 'check', None)
        if not twice.good(copies_of_the_report(c.root)) and is_gone(c.root):  # also while the check that makes it anew is at work
            return {'sha256': digest({}), 'parts': 1, 'text': '{}'[body['part'] * PART:], 'held': waits, 'yes_to': None, 'last_compared': utc(None), 'next': 'the last comparison was refused: ' + check['why'] + '. ' + advice.REPORT_IS_GONE if (check or {}).get('state') == 'REFUSED' else advice.REPORT_IS_GONE, 'check': check}
        return {**told(c.root, body['part'], waits, check, None if waits else blind(c, int(time.time())), NO_ANSWER if (was_held or given) and says is None else NO_YES if was_held and not waits else ''), 'check': check}
    if not waits and not was_held:
        if kind == 'recovery_yes' and given and the_yes(c.root)['yes_to'] == body.get('yes_to'):
            return {'held': False}  # the answer was lost
        if kind not in ('recovery_check', 'recovery_release') or not given:
            raise Refused('new money is not held here')
    if path == '/submit' and body == {'kind': 'recovery_check'}:
        if not c.stripe_key:
            raise Refused(advice.BOTH_NEEDED)
        if not c.front.opened:
            raise Refused('the services are not open; compare when they are')
        with one_at_a_time(c):
            if (getattr(c, 'check', None) or {}).get('state') != 'RUNNING' or not under_way(c):
                before = c.check_worker if under_way(c) else None  # the daily one is no answer to this question: this one follows it
                c.check = {'state': 'RUNNING'}
                begins(c, lambda c: compare_again(c, before))
            return c.check
    if path == '/submit' and kind == 'recovery_yes' and set(body) == {'kind', 'yes_to'} and re.fullmatch('[0-9a-f]{64}', str(body['yes_to'])):
        with one_at_a_time(c):  # no comparison begins until Finance has heard it
            return yes(c, body['yes_to'])
    if path == '/submit' and kind == 'recovery_release' and set(body) == {'kind', 'what', 'name', 'shown'} and body['what'] in release.WHAT and type(body['name']) is str and (body['shown'] is None or re.fullmatch('[0-9a-f]{64}|' + release.FROM, str(body['shown']))):
        with one_at_a_time(c):
            return release.begins(c, body['what'], body['name'], body['shown'])
    raise Refused('fixed recovery question')


def scope(root):
    from recovery_service import SELECTION
    return decode(read(root / SELECTION))['scope']


def finance_holds(c, seconds=30):
    """What Finance itself says, each time: its volume may be an older one than the yes, and an order may take effect after nobody waited for it any more. None: it does not answer."""
    said = []

    def ask():
        try:
            said.append(again(lambda: c.clients['finance'].call('/status', {'member': 'finance', 'boot': 'discover'}), seconds).get('new_money_held') is not False)
        except Refused:
            pass
    t = threading.Thread(target=ask, name='does-finance-hold', daemon=True)  # whoever asks for the report waits three seconds for it
    t.start()
    t.join(seconds + 4 if seconds > 2 else seconds)
    return said[0] if said else None


def listed(c):
    return door(report(c.root))  # a report without them is none: from an empty list Finance would let every name go


def names_stand(c, says=None, seconds=30):
    """The door of Finance has the list of the last comparison. Sent after each one, and again whenever its status shows another list: an answer was lost, or a volume of Finance was put back. What shuts is in force at once. What opens is taken only if nothing
    has moved in Finance's log since it was read; else ORDERED_SINCE, and release.came_between reads it once more. seconds: how long it is asked; the look asks once, for it comes again in a moment, and the observer waits for it."""
    from recovery_controller import hold_names
    with c.__dict__.setdefault('names_lock', threading.RLock()):  # the look and a person's command: the report is read under it, so the later one never sends what the other has replaced
        ask = {'member': 'finance', 'boot': c.doc['boots']['finance']}
        first, value, now = first_question(c, seconds), report(c.root), listed(c)
        if first or says is None or says.get('sha256') != digest(now) or not says.get('in_force', True):  # the first time it is sent whatever stands there: only then the door says whether a request of before is still under way
            hold_names(c, lambda **more: again(lambda: c.clients['finance'].call('/submit', {**ask, **more}), seconds), now, None if value.get('one_copy') else value.get('log_end'))
        c.at_door, c.differs = now, None


def first_question(c, seconds=30):
    """The first time after a start the door is asked for its list, whoever wants to send one (item 123). -> what it says, once."""
    from recovery_controller import REPORTS
    if getattr(c, 'door_known', False):
        return None
    unread = []

    def ask():
        said = c.clients['finance'].call('/status', {'member': 'finance', 'boot': 'discover'})
        unread[:] = [1] * ('held_invoices' in said and said['held_invoices'] is None)
        if unread:
            raise NoAnswer('it cannot read its own list')
        return said
    try:
        says = again(ask, seconds).get('held_invoices') or {}
    except NoAnswer:
        if not unread:
            raise
        c.unread = getattr(c, 'unread', None) or time.monotonic()
        if not seconds and time.monotonic() - c.unread < 30:
            raise
        says = {}  # unknown is not none: as if it held another one
    c.door_turn = says.get('turn', 0)
    if whole(c.root) and (unread or says.get('sha256') not in (None, digest(NOTHING), digest(listed(c))) and says.get('turn', listed(c)['turn']) >= listed(c)['turn']):  # without a report there is nothing to lay beside it, and only a comparison makes one: that must not end here
        # It holds another list than the report makes, and no earlier one, which would only not have heard the last word yet: this volume may be older than the door (item 121). So the report counts as one copy: all is held until a new comparison, and a person says his words again.
        aside(c.root / REPORTS[1], c.root)
    c.door_known = True
    return says


def on_the_disk(root, value):
    """The copies that say exactly this."""
    return [name for name, v in copies_of_the_report(root).items() if v == json.loads(canonical(value))]


def at_the_look(c, says):
    """Asked at every look: does the door hold what the report says? If Finance has to be read once more for it (a word ``settled``; or something moved there since the comparison), that is done, as work."""
    late, c.differs = False, getattr(c, 'differs', None) or time.time()
    try:
        names_stand(c, says, 0)
    except Refused as exc:
        if str(exc) != advice.ORDERED_SINCE:
            raise
        late = True
    try:
        value = report(c.root)
        if (late or value.get('look_again')) and not value.get('one_copy') and not getattr(c, 'stuck', False):
            with one_at_a_time(c):
                if not under_way(c):
                    begins(c, looks_again)
    except (Refused, OSError):
        pass


def looks_again(c):
    try:
        if release.came_between(c) and (getattr(c, 'check', None) or {}).get('state') != 'RUNNING':
            c.check = None  # a yes names what stands now
    except (Refused, OSError, ValueError, KeyError, TypeError) as exc:
        c.look_why = None if str(exc) == advice.ORDERED_SINCE else reason(exc)  # the next look asks again; the mail says it after a while


def door_asked(c):
    """Before a comparison or a word changes the report: only the report of before tells whether this volume is older than the door. Without an answer nothing is changed (item 124)."""
    with c.__dict__.setdefault('names_lock', threading.RLock()):
        try:
            first_question(c)
        except (Refused, OSError):
            raise Refused(DOOR_SILENT) from None


def door_hears(c):
    try:
        names_stand(c)
        late = bool(report(c.root).get('look_again'))
    except Refused as exc:  # the look sends it again every few seconds, and tells it if that goes on (self_open.beside)
        late = str(exc) == advice.ORDERED_SINCE
    if late:
        looks_again(c)


def order(c, name, log_end):
    """log_end: the last line of the log of Finance that the check has read. Finance itself lays it against what it has at that moment (still): a change in between is seen by nobody else."""
    return {'member': 'finance', 'boot': c.doc['boots']['finance'], 'action': 'money-yes', 'report_sha256': name, 'log_end': log_end, 'names_sha256': digest(listed(c))}


def late(c):
    """Finance holds nothing any more, and no yes is written down here: was it the one whose answer was lost? Finance is given the same order again. It says no only if another yes ended its hold, or if it never had one."""
    if there(c.root / YES):
        return True
    if not there(c.root / ASKED):
        return False
    try:
        asked = decode(read(c.root / ASKED))
        asked['yes_to'], asked['log_end'], asked['at']
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False  # nobody knows of a yes: then it is told that Finance holds nothing without one
    try:
        c.clients['finance'].call('/submit', order(c, asked['yes_to'], asked['log_end']))
    except Refused as exc:
        if str(exc) == 'no money hold':
            return False
    publish(c.root / YES, canonical({k: asked[k] for k in ('yes_to', 'at')}))
    return True


def newer(c):
    """The number of a reading: each one reads anew, also two in one second."""
    c.reading = max(int(time.time() * 1000), getattr(c, 'reading', 0) + 1)
    return c.reading


def asked_in_vain(c, finance, value=None):
    """Who asked for a page and was told that we contact him: by the door of Finance, with client and sum by its books. Not whose ordinary debit is under way (quietly): he is named when it has failed and he is to pay after all."""
    from recovery_controller import observation
    asked, quiet = observation(c, 'finance', 'held-asked', newer(c)), set((value or report(c.root)).get('quiet', ()))
    if asked is None:  # there is a list, and it cannot be read. Whoever is held may have asked
        held_now = door(report(c.root))
        names = {*held_now['names'], *(set(finance['invoices']) - set(held_now['free']) if held_now['all'] else ())}  # while no page is made for any invoice, everybody may have heard it
        return {'asked': release.who(dict.fromkeys(names - quiet, (None, None)), finance), 'asked_sha256': UNREAD, 'asked_unread': True}
    return {'asked': release.who({n: x for n, x in asked.items() if n not in quiet}, finance), 'asked_sha256': digest(sorted(asked)) if asked else None, 'asked_unread': False}


def somebody_asked(c, says):
    """The look: another one was told since the last report. He is named today, not after the next comparison."""
    with one_at_a_time(c):  # no command begins between the question and the work
        if says.get('asked') == report(c.root).get('asked_sha256') or under_way(c) or 0 <= time.time() - getattr(c, 'asked_at_last', -600) < 600:
            return
        c.asked_at_last = time.time()
        begins(c, name_them)


def name_them(c):
    from recovery_controller import keep_report, observation
    try:
        finance = release.kept(observation(c, 'finance', 'finance-log', newer(c)))
        asked = asked_in_vain(c, finance)
        if whole(c.root):
            keep_report(c.root, {**report(c.root), **asked})
    except (Refused, OSError, ValueError, KeyError, TypeError):
        pass  # the look asks again


def compare_now(c):
    """Finance and the Ledger work meanwhile: what is booked while they are read is missing here, and the next comparison has it."""
    import provider_recovery
    from recovery_controller import business, judged, keep_report
    wanted, boot = scope(c.root), c.doc['boots']['finance']
    door_asked(c)
    try:
        before = report(c.root)
        if before.get('one_copy'):
            before['made_anew'] = int(time.time())
    except Refused as exc:
        if str(exc) != advice.REPORT_IS_GONE:
            raise
        before = {'books_until': lost_until(c.root), 'pages': [], 'made_anew': int(time.time()), 'anew': True}  # what cannot be known again counts as held: no word of a person is left
    books, new = judged(c, provider_recovery.transport_from_key(c.stripe_key, wanted['mode']), wanted, newer(c), time.time, SHOW, before['books_until'], before['pages'], before)
    new.update({'look_again': before['look_again']} if before.get('look_again') else {})
    new.update({'made_anew': before['made_anew']} if before.get('made_anew') and any(map(stands, new['pages'])) else {})
    keep_report(c.root, {**new, 'business': before['business'] if 'business' in before else looked_at(lambda: business(c, books)), **asked_in_vain(c, books.kept, new)}, getattr(c, 'door_turn', 0))
    c.door_turn, c.stuck, c.soon, c.watch_refused = 0, False, None, -AGAIN_AFTER  # from here on the door has our list
    c.compared_with = [boot, books.end]
    door_hears(c)
    new = report(c.root)  # Finance may have been read once more
    return new, digest(new['disagree']) if new['disagree'] else 'none'


def looked_at(ask):
    try:
        return ask()
    except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None  # it only tells


def compare_again(c, before=None):
    """For a person. before: the comparison that was under way when he asked."""
    from supervisor_log import word
    try:
        if before is not None:
            before.join()
        now = int(time.time())
        new, disagree = compare_now(c)
        if there(c.root / YES):
            names = differences(c, new, disagree)
            noted(c, new, names, now)
        said = {'state': 'COMPARED', 'yes_to': yes_to(new), 'missing': len(new['missing']), 'disagree': disagree, 'at': now}
        c.checked = c.compared_with
    except Exception as exc:  # noqa: BLE001 - it opens and shuts nothing
        said, c.why_not = {'state': 'REFUSED', 'why': str(exc)[:200] if isinstance(exc, (Refused, Refused_books)) else word(exc)}, reason(exc)
    c.check = said
    return said['state'] == 'COMPARED'


def yes(c, name):
    if under_way(c):
        c.check_worker.join(1)  # it may have said its word, and its thread is just ending
    if under_way(c):
        raise Refused('a comparison is under way; a yes names the latest one, so wait for its end')
    v = getattr(c, 'check', None) or {}
    if v.get('state') != 'COMPARED' or v['yes_to'] != name or not 0 <= time.time() - v['at'] <= YES_WITHIN:
        raise Refused('a yes names the latest ' + advice.CHECK + ', at most an hour old')
    if v['missing']:
        raise Refused('something is still missing in the books; ' + advice.ASK_REPORT)
    if v['disagree'] not in ('none', scope(c.root)['accepted']):
        raise Refused('books and Stripe disagree in another way than was accepted; ' + advice.ASK_REPORT)
    boot, log_end = c.checked
    if boot != c.doc['boots']['finance']:
        raise Refused('Finance was started again since that check' + advice.CHECK_AGAIN)
    said = {'yes_to': name, 'at': int(time.time())}
    door_hears(c)  # if it did not, Finance refuses the order that follows
    publish(c.root / ASKED, canonical({**said, 'log_end': log_end}))
    if finance_holds(c) is not False:  # nothing to be ended: a volume without a hold
        try:
            ended = again(lambda: c.clients['finance'].call('/submit', order(c, name, log_end)))
        except NoAnswer:
            raise Refused('Finance does not answer; the yes may still take effect. ' + advice.ASK_REPORT) from None
        except Refused:
            (c.root / ASKED).unlink(missing_ok=True)  # it was heard and refused: no answer of it can have been lost (late)
            raise
        if ended != {'held': False}:
            raise Refused('the hold did not end')
    publish(c.root / YES, canonical(said))
    return {'held': False}


# ---- after the yes
def differences(c, value, disagree):
    """The names of what differs now; not what Andre has opened on."""
    return sorted({m['id'] for m in value['missing']} | ({disagree} - {'none', scope(c.root)['accepted']}))


def the_yes(root):
    """A yes that is there and cannot be read was given all the same, and Finance says whether it holds. When: not before this file was written, so the watch is rather too long."""
    try:
        v = decode(read(root / YES))
        if type(v['at']) is int and type(v['yes_to']) is str:
            return v
    except (Refused, OSError, ValueError, KeyError, TypeError):
        pass
    return {'yes_to': None, 'at': int((root / YES).lstat().st_mtime)}


def given(root):
    return the_yes(root)['at']


def watching(root):
    """compared: when Stripe was last really laid against the books. first: what one look has found and no second one yet. over: when the last comparison
    ended the watch. A file that is there and cannot be read (compared: -1) may have said anything: that is told, and it is compared at once."""
    nothing = {'compared': 0, 'first': None, 'differ': 0, 'over': None}
    unread = {**nothing, 'compared': -1}
    try:
        v = decode(read(root / WATCH)) if there(root / WATCH) else nothing
        return v if type(v) is dict and set(v) == set(nothing) and all(type(v[k]) is int for k in ('compared', 'differ')) else unread
    except (Refused, OSError, ValueError):
        return unread


def last(root, now):
    """The last real comparison; the yes is one, for it names one. A time that lies ahead was written by a wrong clock and is none."""
    noted = watching(root)['compared']
    return 0 if noted < 0 else max([at for at in (noted, given(root)) if at <= now], default=0)


def over(root, now=None):
    """Only a comparison ends the watch: a real one, after the time in which an event can still come, that found nothing. A time that lies ahead was written by a wrong clock and ends nothing, as in last."""
    return given(root) < (watching(root)['over'] or 0) <= (time.time() if now is None else now)


def not_compared(c, now):
    """(why, for how many hours), or None. It asks how old the last success is, not whether something failed: so it also sees what hangs, and what nobody began."""
    at = last(c.root, now)
    return None if now - at < BLIND or over(c.root, now) else (getattr(c, 'watch_why', None) or (VOLUME if watching(c.root)['compared'] < 0 or not the_yes(c.root)['yes_to'] else UNKNOWN), (now - at) // 3600 if at else 0)


def compared(c, value, names, now, **more):
    """A real comparison was made. It ends the watch if no event can come any more, nothing is on its way, nothing differs, no invoice is held by its name, no money is left over,
    and nothing of a payment stands in the books by hand: a refund or a dispute of it, months later, makes Finance book it once more, and nobody else would see that."""
    at = given(c.root)
    held_names = set(door(value)['names']) - set(value.get('quiet', ()))  # also one of which there is nothing to do: its money may be given back later, and nobody else would see that
    ends = not names and not is_open(value) and not held_names and not any(h.get('may_come_later') for h in value.get('by_hand', ())) and now > at + WATCHED and (not value['on_its_way'] or now > at + AT_MOST)
    if ends and value.get('quiet'):  # after AT_MOST: nobody compares any more, so nobody would let them go
        from recovery_controller import keep_report
        keep_report(c.root, {**report(c.root), 'quiet': []})
        door_hears(c)
    publish(c.root / WATCH, canonical({'compared': now, 'first': None, 'differ': 0, 'over': now if ends else None, **more}))
    c.watch_why = None


def wanted_soon(c, now):
    if getattr(c, 'soon', None) is None:
        try:
            c.soon = now if report(c.root).get('since') else None  # also after a restart
        except Refused:
            return False
    return c.soon is not None and not 0 <= now - c.soon < SOON


def watch(c, now):
    """Asked at every look. Once a day it compares, and shuts and holds nothing. Whatever keeps it from that is kept as a reason (not_compared tells it)."""
    if not there(c.root / YES) or not c.stripe_key or over(c.root, now):
        return
    first, at = watching(c.root)['first'], last(c.root, now)
    if first and 0 <= now - first['at'] < TWICE or not first and now - at < DAY and whole(c.root) and not wanted_soon(c, now) or 0 <= now - getattr(c, 'watch_refused', -AGAIN_AFTER) < AGAIN_AFTER:
        return
    worker = getattr(c, 'scheduled_worker', None)
    if not c.front.opened or worker is not None and worker.is_alive():
        if not 0 <= now - getattr(c, 'watch_refused', -DAY) < 2 * AGAIN_AFTER:  # a moment is no better reason than the refusal just before it
            c.watch_why = BUSY
        return
    with one_at_a_time(c):
        if under_way(c):
            c.watch_why = HANGS
        else:
            begins(c, lambda c: compare_by_itself(c, now))


def noted(c, value, names, now):
    """One rule for the daily comparison and for a person's check: a difference counts when it stands at two looks, TWICE apart."""
    before = watching(c.root)
    first = before['first']
    if not names:
        compared(c, value, names, now)
    elif not first:
        compared(c, value, names, now, first={'at': now, 'names': names[:100]}, differ=before['differ'])
    elif 0 <= now - first['at'] < TWICE:
        compared(c, value, names, now, first=first, differ=before['differ'])
    else:
        compared(c, value, names, now, differ=len(set(names) & set(first['names'])))


def compare_by_itself(c, now):
    """What Stripe has just done is not in the books for a moment: only what stands at two looks is told as a difference."""
    try:
        value, disagree = compare_now(c)
        noted(c, value, differences(c, value, disagree), now)
    except Exception as exc:  # noqa: BLE001 - it is tried again in an hour, and told when that has not helped for BLIND
        c.watch_refused, c.watch_why = now, reason(exc)


def notices(c, states=None, now=None):
    """For the observer, which tells it every day. What cannot be read is told too: this list is never empty because a look failed."""
    return about_money(c, states, now) + about_names(c, states)


def about_names(c, states):
    """The invoices that nobody is asked to pay, as long as one is: after the yes, after the 31 days, without a key. limit of INVOICES_ARE_HELD: 1, no comparison ends it; 2, no page is made for any invoice."""
    from recovery_service import RESULT
    stands_there, lost, value = ((states or {}).get('finance') or {}).get('held_invoices', {}), False, None
    stands_there = {'count': 0, 'unread': True} if stands_there is None else stands_there

    def add(word, rows, limit=0):
        names = sorted({f"{p['invoice']} {re.sub('[^A-Za-z0-9._:-]', '_', str(p['client'] or 'unknown'))[:128]} {(p['cents'] or 0) / 100:.2f}" for p in rows})  # one line that the observer does not take would silence the whole report
        return [{'word': word, 'member': 'finance', 'what': ','.join(names[:8]), 'used': len(names), 'limit': limit}] if names else []
    try:
        if there(c.root / RESULT):
            value = report(c.root)
            pages, settled = value['pages'], [p for p in value['pages'] if p.get('settled')]
            out = add('INVOICES_ARE_HELD', [p for p in pages if p.get('why') != LOOK and not nothing_to_do(p)], 2 if any(map(stands, pages)) else 0) + add('INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP', [p for p in pages if p.get('why') == LOOK]) + add('A_PAYMENT_IS_SETTLED_BY_A_PERSON', settled) + add('INVOICES_MAY_BE_FOR_THE_SAME_WORK', [{'invoice': n, **i} for n, i in held_by_name(value).items()]) + add('MONEY_BELONGS_TO_NO_INVOICE', [{**p, 'cents': p['left']} for p in value.get('surplus', ())])
            said = max([p['settled']['at'] for p in settled if p['page'] in value.get('look_again', ())], default=0)
            if value.get('look_again') and not getattr(c, 'stuck', False) and not 0 <= time.time() - said < 600:
                out.append({'word': 'THE_SECOND_LOOK_IS_WAITED_FOR', 'member': 'finance', 'what': getattr(c, 'look_why', None), 'used': 0, 'limit': 0})
            elif not value.get('one_copy') and getattr(c, 'differs', None) and not 0 <= time.time() - c.differs < SOON:
                out.append({'word': 'THE_SECOND_LOOK_IS_WAITED_FOR', 'member': 'finance', 'what': getattr(c, 'look_why', None) if c.stripe_key else NO_KEY, 'used': 0, 'limit': 1})
            if value.get('one_copy'):
                out.append({'word': ONE_COPY, 'member': 'coordinator', 'what': None, 'used': 0, 'limit': 0})
            if value.get('asked_unread') and not value.get('asked'):
                out.append({'word': 'WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ', 'member': 'finance', 'what': None, 'used': 0, 'limit': 0})  # nothing is held now, but somebody may still wait for our word
            out += add('WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ' if value.get('asked_unread') else 'CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM', value.get('asked', ()), 1 if any(map(stands, pages)) else 0) + add('PAGES_CAN_STILL_BE_PAID', value.get('open_pages', ()), max([p['ends'] or 0 for p in value.get('open_pages', ())], default=0))
            return out
    except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError):
        lost = True  # then Finance's own word counts
    if stands_there.get('count') or stands_there.get('unread') or stands_there.get('all'):
        return [{'word': 'INVOICES_ARE_HELD', 'member': 'finance', 'what': None, 'used': stands_there['count'], 'limit': 0 if lost else 1}] if lost or value is None else []
    return []


def about_money(c, states, now):
    def add(word, what=None, used=0, limit=0):
        return [{'word': word, 'member': 'finance', 'what': what, 'used': used, 'limit': limit}]
    try:
        now = int(time.time()) if now is None else now
        says = ((states or {}).get('finance') or {}).get('new_money_held')
        waits = held(c.root)
        if waits and says is False:
            if not late(c):
                return add('NEW_MONEY_IS_HELD', limit=2)
            waits = False
        if waits or there(c.root / YES) and says is True:
            try:
                value = report(c.root)
                yes_to(value), value['disagree'][:0], value['missing'][:0]
            except (Refused, OSError, ValueError, KeyError, TypeError):
                return add('NEW_MONEY_IS_HELD', limit=0 if c.stripe_key else 1)  # it is held all the same, and that is told without the report
            if c.stripe_key and disagrees(c.root, value):
                return add('NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE', used=len(value['disagree']))
            return add('NEW_MONEY_IS_HELD', yes_to(value), len(value['missing']), 0 if c.stripe_key else 1)
        if not there(c.root / YES):
            return []
        if over(c.root, now):
            return add('THE_WATCH_AFTER_THE_RECOVERY_IS_OVER') if c.stripe_key else []
        seen, why = watching(c.root), not_compared(c, now)
        once = seen['first'] and not 0 <= now - seen['first']['at'] < 2 * AGAIN_AFTER
        out = add('BOOKS_AND_STRIPE_DIFFER', used=seen['differ']) if seen['differ'] else add('BOOKS_AND_STRIPE_DIFFER', used=len(seen['first']['names']), limit=1) if once else []
        if not c.stripe_key:
            return out + add('NOBODY_COMPARES_BOOKS_AND_STRIPE', used=max(0, (given(c.root) + WATCHED - now) // DAY + 1))
        return out + (add('BOOKS_AND_STRIPE_ARE_NOT_COMPARED', *why) if why else [])
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return add('BOOKS_AND_STRIPE_ARE_NOT_COMPARED', VOLUME)
