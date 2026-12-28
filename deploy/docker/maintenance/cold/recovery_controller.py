"""Single fixed explicit-mode recovery command; stdin credentials, native closed evidence.

No arbitrary routes or provider ingestion bypass. Original signed redeliveries
arrive on bounded stdin frames; Finance verifies them. Provider account/mode must match native Finance configuration.
"""
import base64,hashlib,json,re,secrets,sys,time,select
from owner_wire import MEMBERS,canonical,Refused,same,again as asked_again
from under_way import SILENCE
from coordinator import START
from provider_recovery import ProviderInterval,Patient,SHAPE,PAYMENT,belongs
from contradiction import contradicts,marked

def again(ask):return asked_again(ask,SILENCE)
def provider_scope(port,scope,now,seconds=SILENCE):
 port=Patient(port,seconds)
 # Provider-created Checkout lifetime is conservative; operator cutoff is ignored.
 kind,status,s=port._call('GET','/v1/checkout/sessions/'+scope['session'])
 if (kind,status)==('http',404):raise Refused('the session of the request is not at Stripe')
 if kind!='ok' or status!=200 or type(s)is not dict:raise Refused('provider read refused')
 if s.get('object')!='checkout.session' or type(s.get('id'))is not str or type(s.get('created'))is not int:raise Refused(SHAPE)
 belongs(s,scope['session'],scope['invoice'],scope['payment_intent'],scope.get('mode','TEST')=='LIVE')
 if now-s['created']>29*86400:raise Refused('the payment is older than 29 days; a limit of this recovery')
 return ProviderInterval(port,**{k:scope[k] for k in ('account','invoice','client','session','payment_intent')},cutoff=s['created'],through=now,now=now,livemode=scope.get('mode','TEST')=='LIVE')

def bind(client,member,boot,profile):
 raw=canonical(profile);base={'member':member,'boot':boot,'action':'recovery-bind'}
 if not 1<=len(raw)<=262144:raise Refused('profile bound')
 send=lambda **more:again(lambda:client.call('/submit',dict(base,**more))) # the same part once more changes nothing there
 send(phase='begin',bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
 for off in range(0,len(raw),1536):send(phase='chunk',offset=off,chunk=base64.b64encode(raw[off:off+1536]).decode())
 if send(phase='commit')!={'state':'BOUND'}:raise Refused('profile not bound')

# What a typing error in the request looks like. The request may be corrected until the line (recovery_service).
NAMED={'invoice':'the invoice of the request is not in the restored books','acceptance':'the acceptance of the request is not in the restored store','audit':'the tenant or the audit of the request is not in the restored store','reports':'the tenant or the audit of the request is not in the restored store'}
def observation(co,member,key,sample):
 base={'member':member,'boot':co.doc['boots'][member],'action':'recovery-read','key':key,'sample':sample}
 again(lambda:co.clients[member].call('/submit',base)) # it reads once for a key and a sample, however often it is asked
 end=time.monotonic()+SILENCE;raw=bytearray();identity=None # the owner gives a reading 20 s
 while time.monotonic()<end:
  v=again(lambda:co.clients[member].call('/status',dict(base,offset=len(raw))))
  if v.get('state')=='PENDING':time.sleep(.1);continue
  if v.get('state')=='ABSENT' and key in NAMED:exc=Refused(NAMED[key]);exc.member=member;raise exc
  if v.get('state')!='DONE' or type(v.get('bytes'))is not int or not 0<=v['bytes']<=4*1048576 or v.get('offset')!=len(raw):raise Refused('closed read incomplete')
  current=(v['bytes'],v.get('sha256'))
  if identity is None:identity=current
  if identity!=current:raise Refused('read changed')
  chunk=base64.b64decode(v['chunk'],validate=True)
  if len(chunk)>12288 or len(raw)+len(chunk)>v['bytes']:raise Refused('read framing')
  raw.extend(chunk)
  if len(raw)==v['bytes']:
   if hashlib.sha256(raw).hexdigest()!=v['sha256']:raise Refused('read digest')
   return bytes(raw) if key=='finance-log' else json.loads(raw)
  if len(chunk)!=12288:raise Refused('short read')
 raise Refused('closed read deadline')

def real(exc,*fields):
 """It is no slip of the pen: these fields name something that exists, and that belongs to this invoice."""
 exc.real=fields;return exc
def business_checks(invoice,acceptance,audit,reports,scope):
 legal=invoice.get('legal_ref',{})
 if invoice.get('client_id')!=scope['client']:raise Refused('the client of the request is not that of the invoice')
 if legal.get('acceptance_id')!=scope['acceptance']:raise Refused('the acceptance of the request is not that of the invoice')
 if acceptance.get('acceptance_id')!=scope['acceptance']:raise Refused('the acceptance of the request is not in the restored store')
 if acceptance.get('acceptance_id')!=scope['acceptance'] or legal.get('acceptance_id')!=scope['acceptance'] or any(legal.get(k)!=acceptance.get(k) for k in ('doc_id','version','doc_sha256')) or acceptance.get('evidence_sufficient')is not True or acceptance.get('basis_in_force')is not True:raise real(Refused('actual acceptance evidence'),'acceptance')
 if scope['audit']is None:disposition=no_audit(audit,scope)
 else:disposition=the_audit(audit,reports,scope)
 return {'audit_disposition':disposition,'acceptance_sha256':hashlib.sha256(canonical(acceptance)).hexdigest(),'audit_sha256':hashlib.sha256(canonical(audit)).hexdigest(),'reports_sha256':hashlib.sha256(canonical(reports)).hexdigest()}
def no_audit(store,scope):
 """The request says that the client has none yet. Only the store can say so: no audit of this invoice under any tenant, and the tenant of the request is the one of this client."""
 def known(exc,name):exc.names=[name];return exc # what the store knows instead: the answer names it
 if type(store)is not dict or any(type(store.get(k))is not list for k in ('tenants','audits')):raise Refused('actual audit inventory required')
 for a in store['audits']:
  if a['invoice_id']==scope['invoice']:raise known(Refused('the restored store has an audit of this invoice'),'audit %s of tenant %s'%(a['audit_id'],a['tenant_id']))
 mine=[t['tenant_id'] for t in store['tenants'] if t['finance_client_id']==scope['client']]
 if scope['tenant']not in (mine or [None]):raise known(Refused('the tenant of the request is not that of the client'),'tenant '+mine[0] if mine else 'no tenant of this client')
 return 'NO_AUDIT_YET'
def the_audit(audit,reports,scope):
 """The states that can stand in the store of SEO, as it shows them after a start (svc_audits.audit_view), and nothing else."""
 if audit.get('invoice_id')!=scope['invoice']:raise Refused('the audit of the request is not that of the invoice')
 if audit.get('audit_id')!=scope['audit'] or audit.get('tenant_id')!=scope['tenant'] or audit.get('invoice_id')!=scope['invoice']:raise Refused('actual audit identity')
 AUDIT=('tenant','audit')
 rows=reports.get('reports') if isinstance(reports,dict) else reports
 if not isinstance(rows,list) or len(rows)>1000:raise real(Refused('actual report inventory required'),*AUDIT)
 ended=(audit.get('completed_at'),audit.get('interrupted_reason'));word=lambda x:type(x)is str and x!='';nothing=not rows and audit.get('report')is None and audit.get('report_sha256')is None
 if audit.get('status')=='interrupted':
  if not nothing or not all(map(word,ended)):raise real(Refused('terminal interrupted evidence'),*AUDIT)
  return 'TERMINAL_INTERRUPTED_NO_REEXECUTION'
 if audit.get('status')=='running_elsewhere_or_interrupted': # its process was stopped in the middle, by the backup or before it. SEO records it as interrupted with its next job, and gives the invoice back
  if not nothing or ended!=(None,None):raise real(Refused('terminal interrupted evidence'),*AUDIT)
  return 'STOPPED_IN_THE_MIDDLE_NO_REEXECUTION'
 if audit.get('status')!='completed' or not word(ended[0]) or ended[1]is not None:raise real(Refused('audit incomplete or ambiguous'),*AUDIT)
 sha=audit.get('report_sha256')
 if type(sha)is not str or not re.fullmatch('[0-9a-f]{64}',sha):raise real(Refused('audit digest'),*AUDIT)
 for row in rows:
  if row.get('audit_id')!=scope['audit'] or row.get('tenant_id')!=scope['tenant'] or row.get('audit_report_sha256')!=sha or not re.fullmatch('[0-9a-f]{64}',str(row.get('document_sha256'))):raise real(Refused('report binding'),*AUDIT)
 return 'COMPLETED_HASH_BOUND_REPORT' if rows else 'COMPLETED_NO_REPORT_RENDERED_YET'

def business(co,scope,sample,invoice,confirmed=None):
 evidence=[observation(co,'legal','acceptance',sample),*((observation(co,'seo','audits',sample),None) if scope['audit']is None else (observation(co,'seo','audit',sample),observation(co,'seo','reports',sample)))]
 if confirmed:confirmed((*PAYMENT,*(('acceptance',) if invoice.get('legal_ref',{}).get('acceptance_id')==scope['acceptance'] else ()),*(('tenant','audit') if scope['audit']is not None and evidence[1].get('invoice_id')==scope['invoice'] else ())))
 try:return business_checks(invoice,*evidence,scope)
 except Refused as exc:raise contradicts(exc,*((*PAYMENT,*exc.real) if getattr(exc,'real',()) else ())) # Stripe has said before that the payment of this invoice moved money (really_paid)
def execute(value,*,restore,coordinator_factory,provider_factory,deliveries,clock=time.time,proved=None,confirmed=None):
 """proved: called once everything is proved and before the first of the five is opened. It is the line: until it has returned nothing was opened, and all of
 this may be done again from the start; after it an ordinary run is being opened. confirmed: called before the first comparison, with the fields of the request that are real:
 whoever keeps a record writes them down, so that an end which nobody sees leaves no way round a contradiction."""
 fields={'schema','restore','coordination_token','stripe_key','scope'}
 if type(value)is not dict or set(value)!=fields or value['schema']!='fixed-application-recovery-v1':raise Refused('fixed recovery command')
 from packaged_restore import scope_fits
 scope=value['scope']
 if not scope_fits(scope):raise Refused('fixed recovery scope')
 if not re.fullmatch('[0-9a-f]{64}',str(value['coordination_token'])):raise Refused('coordination credential')
 if scope['mode'] not in ('TEST','LIVE') or type(value['stripe_key'])is not str or not value['stripe_key'].startswith('sk_test_' if scope['mode']=='TEST' else 'sk_live_'):raise Refused('the mode of the request is not that of the Stripe key')
 data=restore(value['restore']);loc=data['selected_catalog'];run=loc['set_id']
 if data.get('state')!='DATA_RESTORED_CLOSED' or data.get('business_admission')!='NOT_OPENED':raise Refused('closed data result required')
 co=coordinator_factory(value['coordination_token'],value['restore'],run)
 try:
  co.front.close();co.discover()
  for m in MEMBERS:
   co.about=m;p=again(lambda:co.clients[m].call('/status',{'action':'recovery-source','member':m,'boot':co.doc['boots'][m],'set_id':run}))
   if p!={'member':m,'boot':co.doc['boots'][m],'set_id':run,'manifest_sha256':data['data']['members'][m]['manifest_sha256']}:raise contradicts(Refused('restored source mount mismatch'))
  co.about=None
  co.bind_relays()
  for m in START:co.command(m,'start')
  for m in MEMBERS:co.command(m,'verify')
  co.about=None # what goes wrong now is of no single service
  provider=provider_scope(provider_factory(value['stripe_key'],scope['mode']),scope,int(clock()));provider.really_paid();inventory=provider.inventory()
  profile={k:scope[k] for k in ('account','invoice','client','acceptance','tenant','audit')};profile.update(set_id=run,inventory=inventory)
  for m in MEMBERS:bind(co.clients[m],m,co.doc['boots'][m],profile)
  business(co,scope,1,observation(co,'finance','invoice',1),confirmed) # early, before anybody waits for Stripe: does the request fit? It is all compared once more at the end
  from recovery_event import submit_signed
  seen=set()
  for raw,signature in deliveries(inventory):
   eid=json.loads(raw).get('id')
   if eid not in inventory['events'] or eid in seen:raise contradicts(Refused('unexpected signed delivery'))
   submit_signed(co.clients['finance'],{'member':'finance','boot':co.doc['boots']['finance'],'set_id':run,'account':scope['account'],'event_id':eid},raw,signature);seen.add(eid)
  # Existing committed events need not be resent; actual full log proves them.
  snapshot={'journal':observation(co,'finance','journal',0),'finance_log':observation(co,'finance','finance-log',0),'invoice':observation(co,'finance','invoice',0),'ledger_events':observation(co,'ledger','ledger',0)}
  if type(snapshot['ledger_events'])is not list or any(type(x)is not dict for x in snapshot['ledger_events']):raise Refused('native Ledger shape')
  snapshot['ledger_events']=[x for x in snapshot['ledger_events'] if x.get('kind')=='event']
  proof=provider.reconcile(inventory,snapshot)
  app=business(co,scope,0,snapshot['invoice'])
  for m in MEMBERS:co.command(m,'verify')
  co.about=None
  co.update(phase='RECOVERY_RECONCILED_CLOSED',recovery={'selected_catalog':loc,'provider':proof,'applications':app,'mode':scope['mode'],'operator_cutoff_used':False})
  co.finish_recovery_bootstrap()
  result={'state':'APPLICATION_RECOVERED','selected_catalog':loc,'reconciliation':proof,'applications':app,'business_admission':'OPEN_'+scope['mode']}
  if proved:proved(result)
  co.publish()
  return result
 except BaseException:
  co.front.close()
  raise

def frame(stream,limit,deadline):
 # Byte-bounded and whole-deadline stdin; no unbounded readline/trickle wait.
 import os
 raw=bytearray()
 while time.monotonic()<deadline:
  ready,_,_=select.select([stream.fileno()],[],[],max(0,deadline-time.monotonic()))
  if not ready:break
  b=os.read(stream.fileno(),1)
  if not b:raise Refused('stdin ended')
  if b==b'\n':
   def pairs(items):
    out={}
    for key,value in items:
     if key in out:raise Refused('duplicate stdin key')
     out[key]=value
    return out
   return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(Refused('nonfinite stdin')))
  raw.extend(b)
  if len(raw)>limit:raise Refused('stdin frame bound')
 raise Refused('stdin deadline')

def waiting(member,client,locator,seconds=SILENCE):
 """A service of this version that waits for its restore, on an empty volume or on one with a broken try for exactly this copy. -> its boot."""
 v=asked_again(lambda:client.call('/status',{'action':'recovery-restore','member':member,'boot':'discover','locator':locator}),seconds);same(v)
 if set(v)!={'talk','member','boot','phase'} or v['member']!=member or v['phase']!='RESTORE_WAIT' or not re.fullmatch('[0-9a-f]{32}',str(v['boot'])):raise Refused('fresh recovery owner required')
 return v['boot']

ENDING=120 # what a service may need beside its restore: the application and the supervisor of the broken try end first (30 s and 40 s)
def restore_group(value,token,*,client_factory=None):
 """Each existing service restores only its own fresh volume; no shared mount."""
 from packaged_restore import selection
 from owner_wire import Client
 if type(value)is not dict or set(value)!={'schema','password','credentials','selection'} or value['schema']!='fixed-b2-data-restore-v1':raise Refused('fixed selected restore')
 locator=selection(value['selection']);factory=client_factory or (lambda m:Client(m,m+'.railway.internal',27002,token))
 clients={m:factory(m) for m in MEMBERS};boots={};receipts={};turn=secrets.token_hex(16)
 try:
  for m,c in clients.items():
   boots[m]=waiting(m,c,locator)
  for m,c in clients.items():
   op='restore-'+hashlib.sha256(canonical({'member':m,'locator':locator})).hexdigest();base={'action':'recovery-restore','member':m,'boot':boots[m],'operation':op,'try':turn,'locator':locator}
   again(lambda:c.call('/submit',base)) # one attempt there for this try, however often it is asked
   from member_restore import seconds
   end=time.monotonic()+seconds(m)+ENDING # longer than the owner itself allows it
   while time.monotonic()<end:
    asked=time.monotonic();v=again(lambda:c.call('/status',base));end+=time.monotonic()-asked # a silence is not the restore's time
    if v.get('operation')!=op:raise Refused('restore status identity')
    if v.get('state')=='PENDING':time.sleep(.1);continue
    if v.get('state')=='UNKNOWN':exc=Refused('member restore broke off');exc.owner_says=v.get('why');raise contradicts(exc) if v.get('contradiction')is True else exc
    r=v.get('receipt',{})
    if v.get('state')!='DONE' or r.get('schema')!='member-restore-v1' or r.get('member')!=m or r.get('set_id')!=locator['set_id'] or r.get('catalog_snapshot')!=locator['snapshot'] or r.get('catalog_sha256')!=locator['catalog_sha256'] or r.get('application_start')!='NOT_PERFORMED' or not re.fullmatch('[0-9a-f]{64}',str(r.get('manifest_sha256'))):raise Refused('member restore unknown/mismatch')
    receipts[m]=r;break
   else:raise Refused('member restore deadline')
 except Refused as exc:exc.member=getattr(exc,'member',None)or m;raise
 return {'state':'DATA_RESTORED_CLOSED','business_admission':'NOT_OPENED','selected_catalog':locator,'data':{'members':receipts}}

def retain_locked(value,*,root=None,client=None):
 """Immutable bounded refusal, then independent observer outbox; never reopen."""
 import os,stat
 from pathlib import Path
 from packaged_restore import selection
 from owner_wire import Client
 from leftover import publish
 loc=selection(value['restore']['selection']);token=value['coordination_token']
 if type(token)is not str or not re.fullmatch('[0-9a-f]{64}',token):raise Refused('alert identity')
 body={'action':'recovery-locked','run':loc['set_id'],'identity':hashlib.sha256(canonical(loc)).hexdigest()}
 root=Path('/volume/control') if root is None else Path(root)
 root.mkdir(mode=0o700,parents=True,exist_ok=True)
 if root.is_symlink() or root.resolve()!=root:raise Refused('alert custody')
 path=root/'recovery-locked.json';raw=canonical(body)
 if path.exists() or path.is_symlink():
  fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
  try:
   st=os.fstat(fd)
   if not stat.S_ISREG(st.st_mode) or st.st_size>1024 or os.read(fd,1025)!=raw:raise Refused('retained recovery incident differs')
  finally:os.close(fd)
 else:
  publish(path,raw)
 c=client or Client('observer','observer.railway.internal',27003,token)
 result=c.call('/submit',body)
 if type(result)is not dict or set(result)!={'event_id','retained'} or result['retained']is not True or not re.fullmatch('[0-9a-f]{64}',str(result['event_id'])):raise Refused('observer alert unconfirmed')
 return result

def main(argv=None,expected_token=None):
 handles=[];value=None;token_checked=False
 try:
  if (sys.argv[1:] if argv is None else argv):raise Refused('no argv credentials')
  value=frame(sys.stdin.buffer,16384,time.monotonic()+30)
  if expected_token is not None:
   import hmac
   if type(value)is not dict or type(value.get('coordination_token'))is not str or not hmac.compare_digest(value['coordination_token'],expected_token):raise Refused('configured coordination token required')
  token_checked=True
  restore=lambda data:restore_group(data,value['coordination_token'])
  from coordinator import Coordinator
  def factory(token,r,run):
   import intake_gateway,threading
   co=Coordinator('/volume/control',token,r['password'],transport_credentials={'key_id':r['credentials']['key_id'],'key':r['credentials']['application_key']},run_id=run)
   gateway=intake_gateway.server(co.front);thread=threading.Thread(target=gateway.serve_forever,daemon=True);thread.start();handles.append((co,gateway,thread));return co
  def provider(key,mode):
   from provider_recovery import transport_from_key
   return transport_from_key(key,mode)
  def deliveries(inv):
   end=time.monotonic()+180
   for _ in range(len(inv['events'])+1):
    v=frame(sys.stdin.buffer,351000,end)
    if v=={'phase':'reconcile'}:return
    if type(v)is not dict or set(v)!={'body_base64','signature'}:raise Refused('signed frame shape')
    raw=base64.b64decode(v['body_base64'],validate=True)
    if not 1<=len(raw)<=262144:raise Refused('signed frame bound')
    yield raw,v['signature']
   raise Refused('signed frame count')
  result=execute(value,restore=restore,coordinator_factory=factory,provider_factory=provider,deliveries=deliveries)
  print(json.dumps(result,sort_keys=True,separators=(',',':')),flush=True)
  # Keep the exclusive coordinator/front alive; native owner lifetime is separate.
  while True:time.sleep(1)
 except Exception:
  for co,_,_ in handles:co.front.close()
  if token_checked:
   try:retain_locked(value)
   except Exception:print('RECOVERY_ALERT_UNCONFIRMED',flush=True)
  print('RECOVERY_REFUSED_CLOSED',flush=True);return 2
 finally:
  for co,gateway,thread in handles:
   co.front.close();gateway.shutdown();gateway.server_close();thread.join(2);co.front.stop();co.catalog_server.shutdown();co.catalog_server.server_close()
if __name__=='__main__':raise SystemExit(main())
