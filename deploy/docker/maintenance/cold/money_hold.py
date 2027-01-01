"""After a recovery Finance is open, but nobody is asked for new money and none is sent until Andre said yes (ADR 0062).

A file of the Finance owner: it survives a restart and the nightly backup. Finance's door (cold_front) asks ``refuses`` for every request; what
reads, and what books a thing that already happened, passes. Everything that is not named here is refused.

Beside it, and longer than it: invoices that nobody is asked to pay. In Finance one route asks for the money of one invoice: its page (made by POST, handed out again by GET). It is refused for an invoice that is held by
its name (its client has paid, or can still pay, in a way that Finance does not know), and for every invoice but the released ones as long as a payment at Stripe stands for an invoice that Finance does not know. Whoever
asks hears a sentence that he can show, and is written down, for somebody has to contact him. A comparison or a person's word ends it (recovery_books.pages, release.py), never the yes and never the time.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from urllib.parse import unquote

import advice
from leftover import aside, publish, sync, there
from metadata_retirement import read, save
from owner_wire import canonical
from recovery_books import OURS, digest

NAME, ENDED = 'money-hold.json', 'money-hold-ended.json'
SENTENCE = b'{"error":"No new payment can be started right now; nothing was charged. Please try again later."}'
ID = r'[A-Za-z0-9._:-]{1,128}'
NAMED = 'money-hold-invoices.json'
PLEASE = b'{"detail":"This invoice is being checked: a payment for it may already have reached us. Please do not pay it again. We will contact you."}'
UNREAD = 'cannot be read'
MAKES = {'/fin/v1/invoices': (('onboarding',), ('scheduler',)), '/fin/v1/media-buys': (('andre', 'media'),)}  # who may order an invoice there, as Finance names him in its number; a test reads Finance's code
SIGNS = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
ASKED, MOST, AGAIN = 'money-hold-asked.json', 500, 3600  # whoever was told that we contact him; so many at most; how often the same one is written down
ENDS_IN_A_VOID = re.compile('/fin/v1/(?:invoices/([^/]+)/(?:void|decision)|media-buys/([^/]+)/cancel)/?')  # a rejected draft ends in one too, and after a loss a draft may have had a page and be paid; a test reads Finance's code
PAGE_OF = re.compile('/fin/v1/invoices/([^/]+)/stripe-checkout/?')  # of a plain path: anything else has been refused before (cold_front.plain)
BOOKS_WHAT_HAPPENED = re.compile('/fin/v1/(' + '|'.join((
    'stripe/events', 'bank/events', f'rails/{ID}/events', f'receipts/{ID}/return', f'breaks/{ID}/resolution', 'jobs/stripe-sessions/run', 'reconciliations/run', 'reconcile', f'journal/{ID}/corrections',
    'ops/observations/run')) + ')')  # the last one looks and books nothing


def held(control):
    path = Path(control) / NAME
    return json.loads(read(path)) if there(path) else None


def begin(control, report):
    """Before the services open; the same call again is the same hold."""
    save(Path(control) / NAME, {'since_report': report})


def end(control, report):
    """Andre's yes to exactly this report. Kept beside, never deleted. The same yes again hears the same."""
    control = Path(control)
    if held(control) is None:
        return there(control / ENDED) and json.loads(read(control / ENDED)) == {'yes_to_report': report}
    save(control / ENDED, {'yes_to_report': report})
    os.unlink(control / NAME)
    sync(control)
    return True


def waits(control):
    """Is there a hold, or does the volume not say so? Then it counts as one."""
    try:
        return there(os.path.join(control, NAME)) or not there(control)
    except OSError:
        return True


NOTHING = {'no_void': [], 'buys': [], 'names': [], 'all': False, 'free': [], 'numbers': [], 'turn': 0}


def joined(old, new):
    """What either of two lists holds, in every field. It keeps the number of the old one: so a coordinator that starts anew knows that the door has not taken its list yet, and no more."""
    both = {k: sorted({*old[k], *new[k]}) for k in ('no_void', 'buys', 'names', 'numbers')}
    free = {n for n in (*old['free'], *new['free']) if not any(v['all'] and n not in v['free'] for v in (old, new))}
    return {**both, 'all': old['all'] or new['all'], 'free': sorted(free - set(both['names'])), 'turn': old['turn']}


def only_shuts(old, new):
    """Does the new list let nothing go that the old one holds?"""
    return old is not None and {**joined(old, new), 'turn': new['turn']} == {k: sorted(set(v)) if type(v) is list else v for k, v in new.items()}


def fits(v):
    """The list as recovery_books.door makes it."""
    return type(v) is dict and set(v) == set(NOTHING) and type(v['all']) is bool and type(v['turn']) is int and all(type(v[k]) is list and all(type(n) is str for n in v[k]) for k in set(NOTHING) - {'all', 'turn'})


def name(control, listed):
    publish(Path(control) / NAMED, canonical(listed))


def named(control):
    """The list of what is held, or None if the volume does not say it."""
    path = Path(control) / NAMED
    for left in (2, 1, 0):
        try:
            listed = json.loads(read(path, 1048576)) if there(path) else NOTHING
            return listed if fits(listed) else None
        except (ValueError, RuntimeError, TypeError):
            return None
        except OSError:  # one read that failed says nothing about the list (twice.copies)
            time.sleep(.2 if left else 0)
    return None


def says(control):
    """For the status of the owner: which list stands here, and who has asked in vain."""
    listed, people = named(control), asked(control)
    who = UNREAD if people is None else digest(sorted(people)) if people else None
    return None if listed is None else {'sha256': digest(listed), 'count': len(listed['names']), 'all': listed['all'], 'turn': listed['turn'], 'asked': who}


def asked(control, strict=False):
    """{invoice: [first time, last time]} of those who were told that we contact them. None: there is a list, and nobody can read it."""
    try:
        path = Path(control) / ASKED
        v = json.loads(read(path)) if there(path) else {}
        return v if type(v) is dict and all(type(x) is list and len(x) == 2 and all(type(t) is int for t in x) for x in v.values()) else None
    except OSError:
        if strict:
            raise
        return None
    except (ValueError, RuntimeError):
        return None


def asked_now(control):
    """For the next writing. One that was read and says nothing that fits is kept beside, and it has been told by then (UNREAD in the status). One that could not be read is read again for a moment, and then nothing is written: the names in it are worth
    more than the next one."""
    for last in (False, False, True):
        try:
            people = asked(control, strict=True)
            break
        except OSError:
            if last:
                raise
            time.sleep(.2)
    if people is None:
        aside(Path(control) / ASKED, Path(control))
    return people or {}


WRITES = threading.Lock()


def told(control, invoice, now=None):
    """He has heard it. That it cannot be written down is no reason to answer him anything else."""
    now = int(time.time()) if now is None else now
    if not re.fullmatch(OURS, invoice):
        return
    with WRITES:
        try:
            people = asked_now(control)
        except (OSError, RuntimeError):
            return
        first, last = people.get(invoice, [now, now - AGAIN])
        if (invoice in people or len(people) < MOST) and not 0 <= now - last < AGAIN:
            try:
                publish(Path(control) / ASKED, canonical({**people, invoice: [first, now]}))
            except (OSError, RuntimeError):
                pass


def served(control, invoice):
    """He has a page now: nobody owes him a word any more."""
    with WRITES:
        people = asked(control) or {}
        if people.pop(invoice, None):
            try:
                publish(Path(control) / ASKED, canonical(people))
            except (OSError, RuntimeError):
                pass


def numbered(*parts):
    """The number that Finance gives an invoice (services/finance-py/src/service.py: rid): the same order is always the same number."""
    n = int.from_bytes(hashlib.sha256(json.dumps(list(parts), sort_keys=True, separators=(',', ':')).encode()).digest()[:17], 'big')
    return 'fin-inv-' + ''.join(SIGNS[n >> 5 * k & 31] for k in range(26))


def orders(body):
    """Every request_id that this order could be read to have."""
    found = []

    def pairs(rows):
        found.extend(v for k, v in rows if k == 'request_id' and type(v) is str)
        return dict(rows)
    try:
        json.loads(body, object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        pass  # Finance cannot read it either
    return found


def reads(control):
    """For the door, once it has the whole order: is it for a number that a page at Stripe names, and that Finance does not know (recovery_books.numbers)? Nobody gets that number again, or the money of the one client would be booked for the other."""
    def ask(method, target, body):
        who = MAKES.get(unquote(target.split('?')[0]).rstrip('/')) if method == 'POST' else None
        listed = named(control) if who else None
        if who and listed is None:
            return 503, SENTENCE, {'Retry-After': '3600'}
        if who and any(numbered(*w, order) in listed['numbers'] for order in orders(body) for w in who):
            return 409, canonical({'detail': advice.NUMBER_IS_GONE})
        return False
    return ask


def refuses(control):
    """For the door: does this request wait for Andre, or ask for money that nobody is to be asked for? An unreadable hold holds, and an unreadable list holds every invoice. -> True; an answer of its own; or what is
    to be done with Finance's answer before it goes out."""
    def page(method, invoice):
        listed = named(control)
        if listed is None or invoice in listed['names'] or listed['all'] and invoice not in listed['free']:
            told(control, invoice)
            return 409, PLEASE
        if invoice in (asked(control) or {}):
            return lambda status, body: (status < 300 and served(control, invoice), body)[1]
        return False

    def void(invoice, buy):
        """At once, without a comparison: it is Finance that would do it, and the list is only of the last look."""
        listed = named(control)
        return (409, canonical({'detail': advice.NO_VOID})) if listed is None or invoice in listed['no_void'] or buy in listed['buys'] else False

    def ask(method, target):
        ends = ENDS_IN_A_VOID.fullmatch(unquote(target.split('?')[0])) if method != 'GET' else None
        if ends and (no := void(*ends.groups())):
            return no
        wants = PAGE_OF.fullmatch(unquote(target.split('?')[0]))
        no = page(method, wants[1]) if wants else False
        return no if type(no) is tuple else method != 'GET' and not BOOKS_WHAT_HAPPENED.fullmatch(target) and waits(control) or no
    return ask
