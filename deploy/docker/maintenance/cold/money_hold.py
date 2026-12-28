"""After a recovery Finance is open, but nobody is asked for new money and none is sent until Andre said yes (ADR 0062).

A file of the Finance owner: it survives a restart and the nightly backup. Finance's door (cold_front) asks ``refuses`` for every request; what
reads, and what books a thing that already happened, passes. Everything that is not named here is refused.
"""
import json
import os
from pathlib import Path
import re

from leftover import sync, there
from metadata_retirement import read, save

NAME, ENDED = 'money-hold.json', 'money-hold-ended.json'
SENTENCE = b'{"error":"We are checking our books after a restore. No new payment can be started right now; please try again later."}'
ID = r'[A-Za-z0-9._:-]{1,128}'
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


def refuses(control):
    """For the door: does this request wait for Andre? An unreadable hold holds."""
    def asked(method, target):
        return method != 'GET' and not BOOKS_WHAT_HAPPENED.fullmatch(target) and waits(control)
    return asked
