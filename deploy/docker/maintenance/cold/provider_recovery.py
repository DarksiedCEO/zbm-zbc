"""First-client TEST recovery: provider inventory + existing signed redelivery.

Trusted constructor only. Never signs, resends, ingests, or opens admission.
All network operations are fixed Stripe GETs through the actual Finance adapter.
The caller holds external admission closed and owns a complete native evidence
snapshot; a supplied boolean, receipt list, or operator assertion is not proof.
"""
import copy,json,re,time,hashlib
from contradiction import contradicts,marked
from under_way import SILENCE
class Refused(ValueError):pass
class Patient:
 """Stripe, for reading: a GET without an answer, or with one that is not about the question (429, 5xx), is asked again. Nothing else is ever sent."""
 def __init__(self,port,seconds=SILENCE):self.port=port;self.seconds=seconds
 def _call(self,method,path,**more):
  if method!='GET':raise Refused('provider reads only')
  end=time.monotonic()+self.seconds
  while True:
   kind,status,value=self.port._call('GET',path,**more)
   if kind=='ok' or kind=='http' and status!=429 and status<500 or time.monotonic()>end:return kind,status,value
   time.sleep(2)
PAUSE=60
VERSION='2026-09-30.endive'
# Every type that Finance has subscribed at Stripe (stripe_webhooks.WEBHOOK_EVENTS; a test compares the two), and what the recovery does about it. At each of them Finance reads
# the thing itself from Stripe and books how it stands. WAIT: it moved money, so Finance has to have it before anybody compares. Everything else moved none, or what it moved
# comes with one of those; the comparison with Stripe's own totals finds it if not. DISPUTE: these books cannot be compared here; the payment itself says so (really_paid).
WAIT,NOTHING,DISPUTE='WAIT','NOTHING','DISPUTE'
HEARD={'checkout.session.completed':WAIT,'payment_intent.succeeded':WAIT,'charge.refunded':WAIT,'refund.failed':WAIT,'payout.paid':WAIT,'payout.failed':WAIT,
 'checkout.session.async_payment_succeeded':NOTHING,'checkout.session.async_payment_failed':NOTHING,'checkout.session.expired':NOTHING, # the first comes with payment_intent.succeeded
 'payment_intent.payment_failed':NOTHING,'charge.failed':NOTHING, # a payment that took nothing
 'charge.refund.updated':NOTHING,'refund.created':NOTHING,'refund.updated':NOTHING, # what was given back comes with charge.refunded, what came back with refund.failed
 'charge.dispute.created':DISPUTE,'charge.dispute.updated':DISPUTE,'charge.dispute.funds_withdrawn':DISPUTE,'charge.dispute.funds_reinstated':DISPUTE,'charge.dispute.closed':DISPUTE,
 'payout.created':NOTHING,'payout.updated':NOTHING,'payout.canceled':NOTHING} # booked once it is paid
TYPES={t for t,what in HEARD.items() if what==WAIT}
PAYMENT=('account','invoice','session','payment_intent','mode')
NAMED={'session':'the session of the request is not at Stripe','payment_intent':'the payment_intent of the request is not at Stripe'}
# What the checks read of an answer, and nothing else of it is kept: a field that Stripe writes anew each time (the link of a receipt) is no new answer, and a check that reads
# another field finds nothing. disputed and created: really_paid and provider_scope.
CHARGE={k:None for k in ('livemode','payment_intent','currency','amount','amount_refunded','disputed')}|{'balance_transaction':{k:None for k in ('currency','amount','fee','net')}}
READ={'/v1/checkout/sessions/':{k:None for k in ('id','object','livemode','payment_intent','client_reference_id','currency','amount_total','payment_status')},
 '/v1/payment_intents/':{k:None for k in ('id','object','livemode','status','currency','amount_received')}|{'metadata':{'invoice_id':None},'latest_charge':CHARGE},
 '/v1/payouts/':{k:None for k in ('id','object','livemode','currency','amount','status')}}
def only(value,fields):return {k:only(value[k],more) if more and type(value[k])is dict else value[k] for k,more in fields.items() if k in value}
SHAPE='an answer of the provider that is none'
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def integer(v):return type(v)is int and v>=0
def belongs(s,session,invoice,pi,live):
 """What the checkout itself says about the fields beside it. Each of these is named as what was mistyped."""
 if s['id']!=session:raise contradicts(Refused('the session of the request is not at Stripe'))
 if s.get('livemode')is not live:raise contradicts(Refused('the mode of the request is not that of its session'))
 if s.get('client_reference_id')!=invoice:raise contradicts(Refused('the invoice and the session of the request do not belong together'))
 if s.get('payment_status')=='unpaid':raise Refused('the checkout of the request was not paid at Stripe') # it has no payment yet that anybody could name
 if s.get('payment_intent')!=pi:raise contradicts(Refused('the payment_intent of the request is not that of its session'))
class ProviderInterval:
 def __init__(self,port,*,account,invoice,client,session,payment_intent,cutoff,through,now,livemode=False):
  for value,prefix in ((account,'acct_'),(session,'cs_'),(payment_intent,'pi_')):
   if type(value)is not str or not re.fullmatch(prefix+r'[A-Za-z0-9_]{1,120}',value):raise Refused('fixed provider identity')
  for value in (invoice,client):
   if type(value)is not str or not re.fullmatch('[A-Za-z0-9_-]{1,128}',value):raise Refused('fixed business identity')
  if not all(integer(x) for x in (cutoff,through,now)) or not 0<=cutoff<=through<=now or now-cutoff>29*86400:raise Refused('bounded retained interval required')
  if type(livemode)is not bool:raise Refused('configured mode required')
  self.live=livemode;self.answers=[];self.paid=False # paid: Stripe itself has said that this money moved
  self.port=port;self.account=account;self.invoice=invoice;self.client=client;self.session=session;self.pi=payment_intent;self.cutoff=cutoff;self.through=through
 def get(self,path,query=None,key=None):
  kind,status,value=self.port._call('GET',path,query=query)
  if key and (kind,status)==('http',404):raise Refused(NAMED[key])
  if kind!='ok' or status!=200 or type(value)is not dict or len(json.dumps(value).encode())>1048576:raise Refused('provider read refused')
  for start,fields in READ.items():
   if path.startswith(start):value=only(value,fields);self.answers.append(value)
  return value
 def account_check(self):
  a=self.get('/v1/account')
  if a.get('object')!='account' or type(a.get('id'))is not str:raise Refused(SHAPE)
  if a['id']!=self.account:raise contradicts(Refused('the account of the request is not that of the Stripe key'))
 def inventory(self):
  self.account_check();events={};cursor=None;last=None
  for page in range(10):
   q=[('limit','100'),('created[gte]',str(self.cutoff)),('created[lte]',str(self.through))]+[('types[]',typ) for typ in sorted(TYPES)]
   if cursor:q.append(('starting_after',cursor))
   v=self.get('/v1/events',q)
   if v.get('object')!='list' or v.get('url')!='/v1/events' or type(v.get('has_more'))is not bool or type(v.get('data'))is not list or len(v['data'])>100:raise Refused('event page shape')
   for ev in v['data']:
    if type(ev)is not dict or ev.get('object')!='event' or type(ev.get('type'))is not str:raise Refused(SHAPE)
    if ev.get('livemode')is not self.live or ev.get('api_version')!=VERSION or ev.get('type') not in TYPES:raise contradicts(Refused('unsupported event scope'))
    eid=ev.get('id');created=ev.get('created');obj=ev.get('data',{}).get('object',{})
    if type(eid)is not str or not re.fullmatch('evt_[A-Za-z0-9_]{1,120}',eid) or eid in events or not integer(created) or not self.cutoff<=created<=self.through or (last is not None and created>last):raise Refused('event identity/order')
    if type(obj)is not dict or type(obj.get('id'))is not str:raise Refused('event object')
    typ=ev['type'];oid=obj['id'];last=created
    if typ.startswith('checkout.') and oid!=self.session and obj.get('payment_status')=='unpaid':continue # another page that took no money
    matches=(oid==self.session if typ.startswith('checkout.') else oid==self.pi if typ.startswith('payment_intent.') else oid.startswith('po_') if typ.startswith('payout.') else obj.get('payment_intent')==self.pi)
    if not matches:raise contradicts(Refused('there is another payment; a limit of this recovery'))
    events[eid]={'type':typ,'object_id':oid,'created':created,'object_sha256':digest(obj)}
   if not v['has_more']:
    self.account_check()
    return {'account':self.account,'mode':'LIVE' if self.live else 'TEST','invoice':self.invoice,'payment_intent':self.pi,'cutoff':self.cutoff,'through':self.through,'events':events,'inventory_sha256':digest(events)}
   if not v['data']:raise Refused('empty continuation')
   cursor=v['data'][-1]['id']
  raise Refused('event pagination bound')
 def require_deliveries(self,inventory,finance_log):
  if type(finance_log)is not bytes or len(finance_log)>4*1048576 or not finance_log.endswith(b'\n'):raise Refused('finance evidence bound')
  observed={}
  for line in finance_log.splitlines():
   for kind,value in json.loads(line)['data'].get('ops',[]):
    if kind=='put' and value.get('coll')=='stripe_events':observed[value['id']]=value['rec']
  for eid,event in inventory['events'].items():
   rec=observed.get(eid,{})
   if rec.get('event_id')!=eid or rec.get('type')!=event['type'] or rec.get('object_id')!=event['object_id'] or not isinstance(rec.get('status'),str) or rec['status'].startswith('ignored'):raise Refused('fresh signed delivery not committed')
  return observed
 def really_paid(self):
  """Stripe's own word that this checkout and this payment belong together and to this invoice, and that the money moved. Without it nothing that the books say about them is
  held against the request: a page that nobody paid is a slip of the pen, and the right one may follow."""
  s=self.get('/v1/checkout/sessions/'+self.session,key='session');p=self.get('/v1/payment_intents/'+self.pi,[('expand[]','latest_charge.balance_transaction')],key='payment_intent')
  if s.get('object')!='checkout.session' or type(s.get('id'))is not str or p.get('object')!='payment_intent' or type(p.get('id'))is not str:raise Refused(SHAPE)
  belongs(s,self.session,self.invoice,self.pi,self.live)
  if p['id']!=self.pi or p.get('livemode')is not self.live or (p.get('metadata')or{}).get('invoice_id')!=self.invoice:raise contradicts(Refused('payment binding'))
  if s.get('payment_status')!='paid':raise Refused('the checkout of the request was not paid at Stripe')
  if p.get('status')!='succeeded':raise Refused('the payment of the request did not succeed at Stripe')
  ch=p.get('latest_charge')
  if type(ch)is not dict:raise Refused(SHAPE)
  if ch.get('disputed')is True:raise Refused('the payment is disputed; a limit of this recovery')
  self.paid=True;return s,p,ch
 def payouts(self,inventory,entries):
  """How each payout stands at Stripe that the books or the events name: what went to the bank is no longer at Stripe."""
  out={}
  for po in sorted({e['source']['id'] for e in entries if e.get('memo_code')in ('F13p','F13q')}|{e['object_id'] for e in inventory['events'].values() if e['type'].startswith('payout.')}):
   if type(po)is not str or not re.fullmatch('po_[A-Za-z0-9_]{1,120}',po):raise contradicts(Refused('payout identity'))
   v=self.get('/v1/payouts/'+po)
   if v.get('object')!='payout' or v.get('id')!=po or not integer(v.get('amount')) or type(v.get('status'))is not str:raise Refused(SHAPE)
   if v.get('livemode')is not self.live or v.get('currency')!='usd':raise contradicts(Refused('payout binding'))
   out[po]=(v['amount'],v['status'])
  return out
 def provider_money(self,invoice):
  from recovery_money import cents
  if type(invoice)is not dict or invoice.get('invoice_id')!=self.invoice or invoice.get('client_id')!=self.client or invoice.get('currency')!='USD':raise contradicts(Refused('restored invoice currency/identity'))
  amount=cents(invoice.get('total'))
  if amount<=0:raise contradicts(Refused('restored invoice amount'))
  s,p,ch=self.really_paid()
  if s.get('currency')!='usd' or s.get('amount_total')!=amount:raise contradicts(Refused('checkout binding'))
  if p.get('currency')!='usd' or p.get('amount_received')!=amount:raise contradicts(Refused('payment binding'))
  bt=ch.get('balance_transaction')
  if bt is None:raise Refused('provider fee not known yet')
  if ch.get('livemode')is not self.live or ch.get('payment_intent')!=self.pi or ch.get('currency')!='usd' or ch.get('amount')!=amount or not integer(ch.get('amount_refunded')) or not 0<=ch['amount_refunded']<=amount or not isinstance(bt,dict):raise contradicts(Refused('charge binding'))
  if bt.get('currency')!='usd' or bt.get('amount')!=amount or not integer(bt.get('fee')) or not 0<=bt['fee']<amount or bt.get('net')!=amount-bt['fee']:raise contradicts(Refused('fee binding'))
  return {'amount_cents':amount,'fee_cents':bt['fee'],'refund_cents':ch['amount_refunded']}
 def reconcile(self,inventory,snapshot):
  """A payment or a refund that comes in while the recovery works makes the amounts differ before Stripe lists its event: a delay, no contradiction, and the next
  try has the event. A difference is one only if it stands: all read again after a pause, the same answers, the same difference, and no new event at either time."""
  def differs():
   self.answers=[];self.paid=False
   try:return None,self.compare(inventory,snapshot)
   except ValueError as exc:
    if not marked(exc):raise
    exc.fixed=PAYMENT if self.paid else () # about money that moved, or about a request that names something else
    later=copy.copy(self);later.through=max(self.through,int(time.time()))
    if later.inventory()['events']!=inventory['events']:raise Refused('provider inventory changed') from None
    return (str(exc),digest(self.answers)),exc
  found,result=differs()
  if found is None:return result
  time.sleep(PAUSE);again,_=differs()
  if again!=found:raise Refused('provider answers changed')
  raise result
 def own_hold(self,held,log,payment,money):
  """Compliance did not allow the client, or did not answer, when this money came: Finance books it and holds it (svc_stripe._open_compliance_hold). The last word of its log about this
  invoice is this very hold, and it is about this payment. Nothing here releases it."""
  last=None
  for line in log.splitlines():
   for kind,value in json.loads(line)['data'].get('ops',[]):
    if kind=='put' and (value.get('coll'),value.get('id'))==('invoices',self.invoice):last=value['rec']
  return type(held)is dict and last is not None and last.get('held_compliance')==held and held.get('kind')in ('refused','unverified') and (held.get('receipt_id'),held.get('payment_entry_id'),held.get('amount'))==(payment['source']['id'],payment['entry_id'],f"{money['amount_cents']//100}.{money['amount_cents']%100:02d}")
 def compare(self,inventory,snapshot):
  if inventory!=self.inventory():raise Refused('provider inventory changed')
  if type(snapshot)is not dict or set(snapshot)!={'journal','ledger_events','finance_log','invoice'} or snapshot['journal'].get('next_cursor') is not None:raise Refused('complete closed evidence required')
  self.require_deliveries(inventory,snapshot['finance_log'])
  from recovery_money import check,Refused as MoneyRefused
  money=self.provider_money(snapshot['invoice']);entries=snapshot['journal']['entries']
  invoices={(e.get('source')or{}).get('id') for e in entries if e.get('memo_code')=='F11'}
  if self.invoice in invoices and len(invoices)>1:raise Refused('there is another invoice; a limit of this recovery')
  payouts=self.payouts(inventory,entries);payments=[x for x in entries if x.get('memo_code')=='F13']
  if len(payments)!=1:raise contradicts(Refused('single payment scope'))
  try:proof=check(entries,snapshot['ledger_events'],finance_log=snapshot['finance_log'],invoice_id=self.invoice,client_id=self.client,receipt_id=payments[0]['source']['id'],payment_intent=self.pi,payouts=payouts,**money)
  except MoneyRefused as exc:raise contradicts(exc)
  held=snapshot['invoice'].get('held_compliance') # Finance re-opens a held invoice only when Andre releases it, also after a full refund
  if snapshot['invoice'].get('held')is not None or 'held_compliance'in snapshot['invoice'] and not self.own_hold(held,snapshot['finance_log'],payments[0],money):raise contradicts(Refused('invoice hold'))
  inv=snapshot['invoice'] # refunded: Finance writes it with the first refund, and not before
  if inv.get('invoice_id')!=self.invoice or inv.get('client_id')!=self.client or inv.get('status')!=('issued' if money['refund_cents']==money['amount_cents'] and held is None else 'paid') or inv.get('refunded','0.00')!=f"{money['refund_cents']//100}.{money['refund_cents']%100:02d}":raise contradicts(Refused('invoice readback'))
  return {'state':'RECONCILED_CLOSED','mode':'LIVE' if self.live else 'TEST','provider_inventory':inventory,'money':proof,'business_admission':'NOT_OPENED'}
 def wait(self,read_closed_snapshot,*,seconds=60):
  if type(seconds)is not int or not 1<=seconds<=180:raise Refused('wait bound')
  inventory=self.inventory();end=time.monotonic()+seconds
  while True:
   snapshot=read_closed_snapshot()
   try:self.require_deliveries(inventory,snapshot['finance_log'])
   except Refused:
    if time.monotonic()>=end:raise Refused('signed provider redelivery deadline') from None
    time.sleep(min(1,max(0,end-time.monotonic())));continue
   return self.reconcile(inventory,snapshot)


def from_test_key(secret, **scope):
 """Actual Finance adapter factory; no webhook signing credential is needed."""
 if type(secret)is not str or not secret.startswith('sk_test_') or len(secret)>1024:raise Refused('TEST key required')
 import sys
 path='/app/services/finance-py/src'
 if path not in sys.path:sys.path.insert(0,path)
 from stripe_incoming import StripeIncoming
 port=StripeIncoming(secret,'unused-no-signature-generation',False,'https://invalid.example','https://invalid.example',budget_s=2)
 if scope.get('livemode',False)is not False:raise Refused('runnable command TEST-only')
 return ProviderInterval(port,**scope)


def transport_from_key(secret, mode):
 """Explicit operator recovery profile; no call occurs during construction.

 LIVE capability is structural only; local evidence uses injected transports.
 """
 if mode not in ('TEST','LIVE') or type(secret)is not str or not secret.startswith('sk_test_' if mode=='TEST' else 'sk_live_') or len(secret)>1024:raise Refused('key/profile mode mismatch')
 import sys
 path='/app/services/finance-py/src'
 if path not in sys.path:sys.path.insert(0,path)
 from stripe_incoming import StripeIncoming
 return StripeIncoming(secret,'unused-no-signature-generation',mode=='LIVE','https://invalid.example','https://invalid.example',budget_s=2)
