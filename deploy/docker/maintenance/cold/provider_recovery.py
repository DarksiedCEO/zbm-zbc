"""Finance's own Stripe adapter for a recovery: it only reads, and no webhook secret is needed."""
import sys
import time

from recovery_books import Refused
from under_way import SILENCE

FINANCE = '/app/services/finance-py/src'


class Patient:
    """Stripe, for reading: a GET without an answer, or with one that is not about the question (429, 5xx), is asked again. Nothing else is ever sent."""

    def __init__(self, port, seconds=SILENCE):
        self.port = port
        self.seconds = seconds

    def _call(self, method, path, **more):
        if method != 'GET':
            raise Refused('provider reads only')
        end = time.monotonic() + self.seconds
        while True:
            kind, status, value = self.port._call('GET', path, **more)
            if kind == 'ok' or kind == 'http' and status != 429 and status < 500 or time.monotonic() > end:
                return kind, status, value
            time.sleep(2)


def transport_from_key(secret, mode):
    """No call is made here. A key of the other mode is refused before anything is restored."""
    starts = {'TEST': ('sk_test_', 'rk_test_'), 'LIVE': ('sk_live_', 'rk_live_')}.get(mode, ())
    if type(secret) is not str or not secret.startswith(starts) or len(secret) > 1024:
        raise Refused('the mode of the request is not that of the Stripe key')
    if FINANCE not in sys.path:
        sys.path.insert(0, FINANCE)
    from stripe_incoming import StripeIncoming
    return StripeIncoming(secret, 'unused-no-signature-generation', mode == 'LIVE', 'https://invalid.example', 'https://invalid.example', budget_s=20)
