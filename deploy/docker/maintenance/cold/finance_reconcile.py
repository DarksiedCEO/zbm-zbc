"""Finance does not start any more if the Ledger went away in the middle of a booking and Finance was started again before Stripe came back: the Ledger holds something that Finance never did.
Finance's own way out is its reconcile mode and a list that Andre voids (services/finance-py/README.md). Nobody reaches that route behind a shut supervisor, so the supervisor goes the way for him:
it shows what Finance would void, and does it only if FIN_RECONCILE_MODE names exactly that list. It is Finance that decides what may be voided, never this program."""
import hashlib,http.client,json
from owner_wire import Refused,canonical
from backup_room import CHECK
from supervisor_log import say
ROUTE='/fin/v1/reconcile'
WAITS='finance waits for an approval of its list; its log names it';FATAL='finance cannot be reconciled; restore a backup';UNREAD='finance does not say what is to be reconciled'
def wanted(env):
 """Taken out of the environment of the application: 1 shows the list, the name of a list approves it."""
 v=env.pop('FIN_RECONCILE_MODE','').strip();return '' if v in ('','0') else v
def post(headers,body):
 c=http.client.HTTPConnection('127.0.0.1',27000,timeout=CHECK)
 try:
  c.request('POST',ROUTE,canonical(body),{**headers,'Content-Type':'application/json'});r=c.getresponse();raw=r.read(1048577)
  return r.status,json.loads(raw)
 finally:c.close()
def settle(o,send=post):
 """Before the ordinary start, if a person has asked for it. It ends with the application stopped in good order, or with a refusal that opens nothing."""
 o.launch(False,FIN_RECONCILE_MODE='1');code,plan=o.req(ROUTE,o.headers(),CHECK)
 try:
  if code!=200 or plan['reconcile_mode']is not True:raise Refused(UNREAD)
  if plan['fatal']:raise Refused(FATAL)
  void=plan['voidable'];this={'epoch':plan['epoch'],'head_seq':plan['head_seq'],'head_sha256':plan['head_sha256'],'void_lines':void['lines'],'void_event_ids':void['event_ids']}
 except (KeyError,TypeError):raise Refused(UNREAD) from None
 if this['void_event_ids']:
  name=hashlib.sha256(canonical(this)).hexdigest()[:16]
  if o.reconcile!=name:
   say('owner',member=o.member,boot=o.boot,reason='FINANCE_WOULD_VOID',approve=name,events=len(this['void_event_ids']),names=this['void_event_ids'][:20]);raise Refused(WAITS)
  code,done=send(o.headers(),{'request_id':'supervisor-reconcile-'+name,**{k:this[k] for k in ('head_sha256','void_lines','void_event_ids')}})
  if code!=200 or done.get('remaining_problems')!=[]:raise Refused(UNREAD)
  say('owner',member=o.member,boot=o.boot,reason='FINANCE_HAS_VOIDED',approve=name,events=len(this['void_event_ids']),record=done.get('reconcile_event_id'))
 o.stop_for_good()
