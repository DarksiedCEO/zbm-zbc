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
import money_line
from advice import CHECK_AGAIN
from metadata_retirement import read
from owner_wire import Refused, canonical
from recovery_books import still

CAP = 4 * 1048576
ABSENT = 'the application does not know it'
ACTIONS = ('recovery-source', 'recovery-mode', 'recovery-read', 'money-hold', 'money-yes', 'money-line')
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
    before, lock, results, newest = o.dispatch, threading.RLock(), {}, {}  # newest: the last reading of a kind. An order for an earlier one comes late, and begins nothing
    if o.member == 'finance':
        o.line = line = money_line.Line(o.root, o.source / 'fin_log.jsonl', lambda: o.env['FIN_SERVICE_TOKEN'], o.front)

        def decides(method, target, data=b'', auths=()):
            said = line.decides(method, target, data, auths)
            return said if said and not callable(said) else money_hold.waiting(o.root, method, target) or said
        o.front.decides = decides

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
        if o.member != 'finance' or set(body) != {'member', 'boot', 'action', 'report_sha256', *(('log_end', 'turn') if yes else ('of',))} or not re.fullmatch('[0-9a-f]{64}', str(body['report_sha256'])):
            raise Refused('money hold context')
        name = body['report_sha256']
        if not yes:
            closed()
            line.begins(body['of'])  # before the hold: where there is a hold there is a record
            money_hold.begin(o.root, name)
        elif o.phase != 'OPEN':
            raise Refused('no money hold')
        elif money_hold.held(o.root) is not None:
            if not still(native(o, 'finance-log'), body['log_end']):
                raise Refused('the books of Finance have changed since that check' + CHECK_AGAIN)
            line.yes(body['turn'], name)  # the line first. Cut off after it the hold stands, and the same yes ends it
            money_hold.end(o.root, name)
        elif not money_hold.end(o.root, name):
            raise Refused('no money hold')
        return {'held': money_hold.held(o.root) is not None}

    def the_line(body):
        """What a comparison has found, in as many orders as it takes: each only adds. Or a word of a person, in one."""
        finds, ends, word = {'of', 'above', 'shut', 'numbers'}, {'of', 'ended'}, {'of', 'do', 'names', 'turn', 'shown', 'read_to', 'invoice'}
        v = {k: x for k, x in body.items() if k not in ('member', 'boot', 'action')}
        texts = lambda x: type(x) is list and all(type(n) is str and len(n) <= 300 for n in x)
        if o.member != 'finance' or set(v) not in (finds, ends, word) or type(v['of']) is not str:
            raise Refused('money line context')
        if set(v) == ends:
            if not texts(v['ended']) or not all(re.fullmatch('cs_[A-Za-z0-9_]+', n) for n in v['ended']) or (line.record() or {}).get('of') != v['of']:
                raise Refused('money line context')
            return line.ends(v['ended'])
        if set(v) == finds:
            if type(v['above']) is not int or not texts(v['shut']) or not texts(v['numbers']):
                raise Refused('money line context')
            return line.finds(v)
        if o.phase != 'OPEN' or not texts(v['names']) or not v['names'] or type(v['turn']) is not int or v['do'] not in money_line.WORDS:
            raise Refused('money line context')
        return line.word(v)

    def dispatch(path, body):
        action = body.get('action')
        if path not in ('/submit', '/status') or action not in ACTIONS:
            return before(path, body)
        with lock:
            if body.get('member') != o.member or body.get('boot') != o.boot:
                raise Refused('recovery boot identity')
            if action != 'recovery-read' and path != ('/status' if action == 'recovery-source' else '/submit'):
                raise Refused('recovery path')
            if action == 'recovery-source':
                return source(body)
            if action == 'money-line':
                return the_line(body)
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
