"""What the coordinator may read from an owner for a recovery, and the hold on new money.

Over the authenticated control path only; no route and no token is chosen by the caller beyond the names here. While the services are closed
everything here is readable; after the opening only what a new comparison needs (``LIVE``).
"""
import base64
import hashlib
import http.client
import json
import re
import socket
import threading

import money_hold
from advice import CHECK_AGAIN, ORDERED_SINCE
from metadata_retirement import read
from owner_wire import NoAnswer, Refused, canonical
from recovery_books import still, touched

CAP = 4 * 1048576
ABSENT = 'the application does not know it'
ACTIONS = ('recovery-source', 'recovery-mode', 'recovery-read', 'money-hold', 'money-yes', 'money-names')
LIVE = ('finance-log', 'ledger', 'held-asked')
PIECE = 12288
PREFIX = {'ledger': 'LEDGER', 'finance': 'FIN', 'legal': 'LEGAL', 'compliance': 'COMPLIANCE', 'seo': 'SEO'}
ACCEPTANCE = r'acceptance:([A-Za-z0-9_-]{1,128})'


def ask(o, path):
    """One GET of this owner's own application, bounded in bytes and in seconds."""
    prefix = PREFIX[o.member]
    headers = {'Authorization': 'Bearer ' + o.env[prefix + '_SERVICE_TOKEN'], 'X-Andre-Approval-Token': o.env.get(prefix + '_ANDRE_APPROVAL_TOKEN', '')}
    if o.member == 'seo':
        headers['X-SEO-Caller-Token'] = json.loads(o.env['SEO_CALLER_TOKENS'])['dashboard']
    c, timer = http.client.HTTPConnection('127.0.0.1', 27000, timeout=20), None

    def expire(owned):
        try:
            owned.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        owned.close()
    try:
        c.connect()
        timer = threading.Timer(20, expire, args=(c.sock,))
        timer.start()
        c.request('GET', path, headers=headers)
        r = c.getresponse()
        raw = r.read(CAP + 1)
        if r.status == 404:
            raise Refused(ABSENT)
        if r.status != 200 or len(raw) > CAP:
            raise Refused('native read refused')
        return raw
    finally:
        if timer:
            timer.cancel()
        c.close()


def audits(o):
    """Every audit of every tenant with the reports made of it, in few words."""
    base, out = '/seo/v1/tenants', []
    for tenant in json.loads(ask(o, base)):
        if not re.fullmatch('[A-Za-z0-9_-]{1,128}', str(tenant['tenant_id'])):
            raise Refused('fixed recovery read')
        for a in json.loads(ask(o, f"{base}/{tenant['tenant_id']}/audits")):
            if not re.fullmatch('[A-Za-z0-9_-]{1,128}', str(a['audit_id'])):
                raise Refused('fixed recovery read')
            reports = json.loads(ask(o, f"{base}/{tenant['tenant_id']}/audits/{a['audit_id']}/client-reports"))
            rows = reports.get('reports') if isinstance(reports, dict) else reports
            out.append({'audit_id': a['audit_id'], 'tenant_id': tenant['tenant_id'], 'status': a['status'], 'report_sha256': a.get('report_sha256'), 'reports_of': sorted({r['audit_report_sha256'] for r in rows})})
    return canonical(out)


def native(o, key):
    if (o.member, key) == ('finance', 'finance-log'):
        raw = read(o.source / 'fin_log.jsonl', CAP)
        return raw[:raw.rfind(b'\n') + 1] if o.phase == 'OPEN' else raw  # while Finance works its last line may still be on its way
    if (o.member, key) == ('finance', 'held-asked'):
        return canonical(money_hold.asked(o.root))
    if (o.member, key) == ('ledger', 'ledger'):
        return ask(o, '/ledger/entries')
    if (o.member, key) == ('seo', 'audits'):
        return audits(o)
    found = re.fullmatch(ACCEPTANCE, key)
    if o.member == 'legal' and found:
        return ask(o, '/legal/v1/acceptances/' + found[1])
    raise Refused('fixed recovery read')


def install(o):
    before, lock, results, newest, coming, sent = o.dispatch, threading.RLock(), {}, {}, {}, {}  # newest: the last reading of a kind. An order for an earlier one comes late, and begins nothing
    if o.member == 'finance':
        o.front.refuses, o.front.reads = money_hold.refuses(o.root), money_hold.reads(o.root)

    def closed(started=True):
        if o.front.opened:
            raise Refused('public recovery must stay closed')
        if started and (o.phase != 'VERIFIED_CLOSED' or o.child is None or o.child.poll() is not None):
            raise Refused('verified current child required')
        if not started and (o.phase != 'CLOSED' or o.child is not None):
            raise Refused('fresh stopped owner required')

    def readable(key):
        if o.phase != 'OPEN' or key not in LIVE or o.child is None or o.child.poll() is not None:
            closed()

    def source(body):
        closed(False)
        if set(body) != {'member', 'boot', 'action', 'set_id'} or not re.fullmatch('cold-[0-9a-f]{32}', str(body['set_id'])):
            raise Refused('source context')
        from cold_capture import source_inventory
        manifest = {'member': o.member, 'set_id': body['set_id'], 'files': source_inventory(o.source, o.member)}
        return {'member': o.member, 'boot': o.boot, 'set_id': body['set_id'], 'manifest_sha256': hashlib.sha256(canonical(manifest)).hexdigest()}

    def submit_read(key, sample):
        readable(key)
        if (key, sample) in results:
            return {'state': results[key, sample]['state']}
        if sample <= newest.get(key, -1):
            return {'state': 'PAST', 'newest': newest[key]}
        if any(v['state'] == 'PENDING' for v in results.values()):
            raise Refused('read capacity')
        for old in [k for k in results if k[0] == key]:
            del results[old]  # one reading of each question is kept: the last one. An answer about one client never drops that about another
        kind = [k for k in results if k[0].split(':')[0] == key.split(':')[0]]  # in the order in which they were asked
        while sum(len(v.get('raw', b'')) for v in results.values()) + CAP > 2 * CAP:
            if not kind:
                raise Refused('read capacity')
            del results[kind.pop(0)]  # thousands of clients: whoever asks has read each to its end before he asks the next one
        results[key, sample] = {'state': 'PENDING'}
        newest[key] = sample

        def work():
            try:
                raw = native(o, key)
                readable(key)
                said = {'state': 'DONE', 'raw': raw, 'sha256': hashlib.sha256(raw).hexdigest()}
            except BaseException as exc:  # noqa: BLE001 - whoever asks hears that there is no answer
                said = {'state': 'ABSENT' if str(exc) == ABSENT else 'UNKNOWN'}
            with lock:
                results[key, sample] = said
        threading.Thread(target=work, name='fixed-recovery-read', daemon=False).start()
        return {'state': 'PENDING'}

    def piece(key, sample, at):
        if type(at) is not int or at < 0 or at % PIECE:
            raise Refused('read status')
        v = results.get((key, sample))
        if v is None:
            raise Refused('read absent')
        if v['state'] != 'DONE':
            return {'state': v['state']}
        if at > len(v['raw']):
            raise Refused('read offset')
        return {'state': 'DONE', 'bytes': len(v['raw']), 'sha256': v['sha256'], 'offset': at, 'chunk': base64.b64encode(v['raw'][at:at + PIECE]).decode()}

    def money(body):
        yes = body['action'] == 'money-yes'
        if o.member != 'finance' or set(body) != {'member', 'boot', 'action', 'report_sha256', *(('log_end', 'names_sha256') if yes else ())} or not re.fullmatch('[0-9a-f]{64}', str(body['report_sha256'])):
            raise Refused('money hold context')
        if not yes:
            closed()
            money_hold.begin(o.root, body['report_sha256'])
        elif o.phase == 'OPEN' and money_hold.held(o.root) is not None and not still(native(o, 'finance-log'), body['log_end']):
            raise Refused('the books of Finance have changed since that check' + CHECK_AGAIN)
        elif o.phase == 'OPEN' and money_hold.held(o.root) is not None and (money_hold.says(o.root) or {}).get('sha256') != body['names_sha256']:
            raise Refused('the list of held invoices is another one' + CHECK_AGAIN)
        elif o.phase != 'OPEN' or not money_hold.end(o.root, body['report_sha256']):
            raise Refused('no money hold')
        return {'held': money_hold.held(o.root) is not None}

    def names(body):
        """The whole list, in parts that the wire takes; it counts when the last one is here."""
        n, parts, part = body.get('part'), body.get('parts'), body.get('text')
        if o.member != 'finance' or set(body) - {'read_to'} != {'member', 'boot', 'action', 'sender', 'number', 'sha256', 'part', 'parts', 'text'} or type(body['sender']) is not str or type(body['number']) is not int or type(n) is not int or type(parts) is not int or not 0 <= n < parts <= 400 or type(part) is not str or not part:
            raise Refused('money hold context')
        if body['sender'] == sent.get('sender') and body['number'] < sent['number']:
            raise Refused('a later list of held invoices is here')
        sent.update(sender=body['sender'], number=body['number'])
        if o.phase != 'OPEN':
            closed()
        if n == 0:
            coming.clear()
        coming[n] = part
        if n < parts - 1:
            return {'named': None}
        raw = ''.join(coming[k] for k in sorted(coming)).encode()
        if sorted(coming) != list(range(parts)) or hashlib.sha256(raw).hexdigest() != body['sha256'] or not money_hold.fits(whole := json.loads(raw)):
            raise Refused('the list of held invoices is not whole')
        old, this = money_hold.named(o.root), [body['sha256'], body.get('read_to')]
        opens = old != whole and (not money_hold.only_shuts(old, whole) or whole['turn'] < old['turn'])  # a lower number: of an older volume of the coordinator. It shuts, and the number here never falls
        if old != whole:
            # What shuts is taken at once. What opens is made of facts, and they have to be those of now. So Finance's log is asked only when every request that was let in before this moment is through
            shut = whole if not opens else old and money_hold.joined(old, whole)
            if shut != old:
                money_hold.name(o.root, shut)
            if sent.get('this') != this:
                sent.update(this=this, mark=o.front.passed)
        if not o.front.since(sent.get('mark', 0)):
            raise NoAnswer('a request of before is under way')
        if opens:
            if old and whole['turn'] < old['turn']:
                raise Refused(ORDERED_SINCE)
            if touched(native(o, 'finance-log'), body.get('read_to')) != {'made': set(), 'money': set(), 'nobody': False}:
                raise Refused(ORDERED_SINCE)
            money_hold.name(o.root, whole)
        return {'named': body['sha256']}

    def dispatch(path, body):
        action = body.get('action')
        if path not in ('/submit', '/status') or action not in ACTIONS:
            said = before(path, body)
            if type(said) is dict and said.get('held_invoices') and sent.get('mark') and not o.front.since(sent['mark']):  # written down, and a request of before the list is still with Finance
                return {**said, 'held_invoices': {**said['held_invoices'], 'in_force': False}}
            return said
        with lock:
            if body.get('member') != o.member or body.get('boot') != o.boot:
                raise Refused('recovery boot identity')
            if action != 'recovery-read' and path != ('/status' if action == 'recovery-source' else '/submit'):
                raise Refused('recovery path')
            if action == 'recovery-source':
                return source(body)
            if action == 'money-names':
                return names(body)
            if action in ('money-hold', 'money-yes'):
                return money(body)
            if action == 'recovery-mode':
                closed()
                if set(body) != {'member', 'boot', 'action', 'mode'} or o.member != 'finance' or (body['mode'] == 'LIVE') != (o.env.get('FIN_STRIPE_LIVE', '0') == '1'):
                    raise Refused('the mode of the request is not that of Finance')
                return {'mode': body['mode']}
            return fixed_read(path, body)

    def fixed_read(path, body):
        fields, key, sample = {'member', 'boot', 'action', 'key', 'sample'}, body.get('key'), body.get('sample')
        if type(key) is not str or type(sample) is not int or not 0 <= sample <= 10 ** 14:
            raise Refused('fixed observation')
        if path == '/submit' and set(body) == fields:
            return submit_read(key, sample)
        if path == '/status' and set(body) == fields | {'offset'}:
            return piece(key, sample, body['offset'])
        raise Refused('read schema')
    o.dispatch = dispatch
