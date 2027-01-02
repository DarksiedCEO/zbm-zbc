"""After a recovery Finance is open, but nobody is asked for new money and none is sent until Andre said yes (ADR 0062).

A file of the Finance owner: it survives a restart and the nightly backup. Finance's door (cold_front) asks for every request (``waiting``); what reads, and what books a thing that already happened, passes. Everything that is not named here is
refused. Beside it, and longer than it, stands the line (money_line): which invoices get a page or a void only by a word. Whoever asks for a page in vain is written down here, for somebody has to contact him.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from leftover import aside, publish, sync, there
from metadata_retirement import read, save
from owner_wire import canonical
from recovery_books import OURS

NAME, ENDED = 'money-hold.json', 'money-hold-ended.json'
SENTENCE = b'{"error":"No new payment can be started right now; nothing was charged. Please try again later."}'
ID = r'[A-Za-z0-9._:-]{1,128}'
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


def waiting(control, method, target):
    """Does this request wait for the yes? A hold that cannot be read holds."""
    return method != 'GET' and not BOOKS_WHAT_HAPPENED.fullmatch(target) and waits(control)
