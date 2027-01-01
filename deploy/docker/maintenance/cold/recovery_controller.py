"""Single fixed explicit-mode recovery command; stdin credentials, native closed evidence.

No arbitrary routes. Stripe is only read; nothing is booked here (recovery_books). Finance opens with new money held (money_hold).
"""
import base64,hashlib,json,re,secrets,sys,time,select
from owner_wire import MEMBERS,canonical,Refused,same,again as asked_again
from under_way import SILENCE
from coordinator import START
from provider_recovery import Patient
from recovery_books import Books,Short,Stripe,compare,digest,door,yes_to,SHOW,Refused as Refused_books
from contradiction import contradicts
from leftover import aside,publish

PAUSE=60;NAMES=1500 # characters of the list in one order, which the wire bounds
REPORTS=('recovery-report.json','recovery-report-second.json') # the first one is written first, so if it can be read it is the newest
def again(ask):return asked_again(ask,SILENCE)
def observation(co,member,key,sample):
 base={'member':member,'boot':co.doc['boots'][member],'action':'recovery-read','key':key,'sample':sample}
 said=again(lambda:co.clients[member].call('/submit',base)) # it reads once for a key and a sample, however often it is asked
 if said.get('state')=='PAST': # a coordinator of before had a clock that was ahead: its number is no time, and ours is the next one
  base['sample']=said['newest']+1;again(lambda:co.clients[member].call('/submit',base))
 end=time.monotonic()+SILENCE;raw=bytearray();identity=None # the owner gives a reading 20 s
 while time.monotonic()<end:
  v=again(lambda:co.clients[member].call('/status',dict(base,offset=len(raw))))
  if v.get('state')=='PENDING':time.sleep(.1);continue
  if v.get('state')=='ABSENT':return None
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

def books_of(co,sample,works=False):
 """Finance's log, read first, and the ledger that proves each line of it."""
 raw=observation(co,'finance','finance-log',sample);ledger=observation(co,'ledger','ledger',sample)
 if type(ledger)is not list or any(type(x)is not dict for x in ledger):raise Refused('native Ledger shape')
 try:return Books(raw,[x for x in ledger if x.get('kind')=='event'],works)
 except Refused_books as exc:exc.copy=True;raise contradicts(exc)
 except (KeyError,TypeError,ValueError,AttributeError):exc=Refused('the log of Finance has another form');exc.copy=True;raise contradicts(exc) from None
def account(port,scope,seconds=SILENCE):return Stripe(Patient(port,seconds)._call,scope['account'],scope['mode']=='LIVE')
def judged(co,port,scope,sample,clock,accepted,until=None,named=(),before=None):
 """-> (the books, the report). until: of the first comparison; the time that nobody knows begins there, whatever is booked later. A disagreement counts only if it stands: Stripe is read again after a pause."""
 books=books_of(co,sample,accepted==SHOW);books.until=until or books.until
 compared=lambda:compare(books,account(port,scope),scope['account'],scope['mode']=='LIVE',int(clock()),accepted,named,accepted==SHOW,before)
 def look():
  try:return compared()
  except Short:time.sleep(PAUSE);return compared() # a moment later the list may be whole
 try:return books,look()
 except Refused_books as exc:
  if not hasattr(exc,'accept'):raise
  first=exc.accept
 time.sleep(PAUSE)
 try:return books,look()
 except Refused_books as exc:
  if getattr(exc,'accept',None)!=first:raise Refused('the answers of Stripe change') from None
  raise contradicts(exc)

UNFINISHED=('interrupted','running_elsewhere_or_interrupted') # what SEO itself says after a start of an audit that broke off; its next job gives the invoice back
def business(co,books):
 """Legal still holds the acceptance under every invoice that money came for. All else is told, and refuses nothing: these are the bytes of the backup, and each application has judged its own store when it started."""
 look=[];refs=sorted(books.acceptances().items())
 said={a:observation(co,'legal','acceptance:'+a,0) for a in sorted({ref['acceptance_id'] for _,ref in refs})} # each is asked once, however many invoices a client has paid
 for invoice,ref in refs:
  got=said[ref['acceptance_id']]
  if got is None or got.get('acceptance_id')!=ref['acceptance_id'] or any(ref.get(k)!=got.get(k) for k in ('doc_id','version','doc_sha256')):
   exc=Refused('Legal does not hold the acceptance of a paid invoice');exc.copy=True;exc.names=['invoice '+invoice];raise exc
  if got.get('evidence_sufficient')is not True or got.get('basis_in_force')is not True:look.append({'what':'the acceptance of a paid invoice does not count any more, by the word of Legal','invoice':invoice,'acceptance':ref['acceptance_id']})
 audits=observation(co,'seo','audits',0) or []
 for a in audits:
  name={'audit':a['audit_id'],'tenant':a['tenant_id']}
  if a['status']in UNFINISHED:look.append({'what':'this audit was interrupted; SEO gives its invoice back with its next job',**name})
  elif a['status']!='completed':look.append({'what':'this audit stands in a state that SEO does not leave behind: '+str(a['status'])[:40],**name})
  if set(a['reports_of'])-{a['report_sha256']}:look.append({'what':'a report of this audit was made of something else',**name})
  elif a['status']=='completed' and not a['reports_of']:look.append({'what':'this audit is done and has no report yet',**name})
 return {'acceptances':len(books.acceptances()),'audits':len(audits),'to_look_at':look[:400]}
def hold_names(co,ask,listed,read_to):
 """Finance's door hears which invoices nobody is asked to pay (money_hold). The list is whole or it is not taken; the same list again is the same list. Each sending has a number that only rises, so an order that was on its way
 for long never takes the place of a later one; sender: this program, for another one counts anew. read_to: the line of Finance's log up to which the facts were read that this list is made of; None: it may only shut."""
 co.sender=getattr(co,'sender',None) or secrets.token_hex(8);co.names_sent=max(int(time.time()*1000),getattr(co,'names_sent',0)+1);number=co.names_sent
 more={'read_to':read_to} if read_to else {};sha=digest(listed);text=canonical(listed).decode();parts=[text[n:n+NAMES] for n in range(0,len(text),NAMES)]
 for n,part in enumerate(parts):said=ask(action='money-names',sender=co.sender,number=number,sha256=sha,part=n,parts=len(parts),text=part,**more)
 if said!={'named':sha}:raise Refused('the list of held invoices was not taken')
 return sha
def keep_report(root,report,above=0):
 """The whole report beside the coordinator's journal; the newest one is the one that a yes can name. It holds what a person has said (release, settled), so it is kept twice: cut off anywhere, one copy is whole.
 turn: a number that only rises, with each new list for Finance's door; also when the report is made anew, for it is not less than the time in milliseconds. above: the number that the door has, which a clock that was ahead may have made."""
 import after_recovery
 from money_hold import NOTHING
 try:was=door(after_recovery.report(root))
 except Refused:was=NOTHING
 report['turn']=was['turn']
 if door(report)!=was or above>was['turn']:report['turn']=max(was['turn'],above,int(time.time()*1000)-1)+1
 raw=canonical(report)
 for name,v in after_recovery.copies_of_the_report(root).items():
  if v is False:aside(root/name,root)
  publish(root/name,raw)
 return report

def execute(value,*,restore,coordinator_factory,provider_factory,clock=time.time,proved=None):
 """proved: called once everything is proved and before the first of the five is opened. It is the line: until it has returned nothing was opened, and all of
 this may be done again from the start; after it an ordinary run is being opened."""
 fields={'schema','restore','coordination_token','stripe_key','scope'}
 if type(value)is not dict or set(value)!=fields or value['schema']!='fixed-application-recovery-v2':raise Refused('fixed recovery command')
 from packaged_restore import scope_fits
 scope=value['scope']
 if not scope_fits(scope):raise Refused('fixed recovery scope')
 if not re.fullmatch('[0-9a-f]{64}',str(value['coordination_token'])):raise Refused('coordination credential')
 if type(value['stripe_key'])is not str or not value['stripe_key'].startswith(('sk_test_','rk_test_') if scope['mode']=='TEST' else ('sk_live_','rk_live_')):raise Refused('the mode of the request is not that of the Stripe key')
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
  finance=lambda **more:again(lambda:co.clients['finance'].call('/submit',{'member':'finance','boot':co.doc['boots']['finance'],**more}))
  finance(action='recovery-mode',mode=scope['mode'])
  try:books,report=judged(co,provider_factory(value['stripe_key'],scope['mode']),scope,0,clock,scope['accepted'])
  except Refused_books as exc:
   if hasattr(exc,'accept'):keep_report(co.root,{**exc.report,'refused':str(exc),'accepted':exc.accept})
   raise
  report['business']=business(co,books)
  for m in MEMBERS:co.command(m,'verify')
  co.about=None
  keep_report(co.root,report);sha=yes_to(report)
  # Before anything opens: Finance's own door waits for Andre from its first request on.
  if finance(action='money-hold',report_sha256=sha)!={'held':True}:raise Refused('new money is not held')
  hold_names(co,finance,door(report),report.get('log_end'))
  money={'yes_to':sha,**{k:len(report[k]) for k in ('missing','states','on_its_way','by_hand','disagree')},**{k:report[k] for k in ('books_until','stripe_lines','stripe_balance_cents','booked_balance_cents')}}
  co.update(phase='RECOVERY_RECONCILED_CLOSED',recovery={'selected_catalog':loc,'provider':money,'applications':{k:report['business'][k] for k in ('acceptances','audits')},'mode':scope['mode'],'operator_cutoff_used':False})
  co.finish_recovery_bootstrap()
  result={'state':'APPLICATION_RECOVERED','selected_catalog':loc,'money':money,'business_admission':'OPEN_NEW_MONEY_HELD_'+scope['mode']}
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
  result=execute(value,restore=restore,coordinator_factory=factory,provider_factory=provider)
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
