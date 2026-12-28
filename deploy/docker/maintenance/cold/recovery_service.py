"""Persistent recovery role; fixed nonsecret selection. A try that broke off opened nothing, and a person may begin it again from the start."""
import os,re,shutil,stat,fcntl,hashlib,json,threading,time,signal
from pathlib import Path
from owner_wire import canonical,decode,Client,Refused,Server,keycheck,MEMBERS
from standing import Standing
from recovery_gateway import Inbox
from leftover import publish,mark,sweep,sync
import recovery_controller as controller
from recovery_operator import WHOLE
from under_way import LATE
from self_open import HEARD
from coordinator import ordinary
from supervisor_log import say
from contradiction import marked
from provider_recovery import PAYMENT
from recovery_owner_boot import told

SELECTION='recovery-selection.json';RESULT='recovery-service-result.json';TRIES='recovery-tries.json';BEFORE='try-before'
STAYS={SELECTION,TRIES,BEFORE,'recovery-service.lock','leftovers'} # all else on the volume of this role is of one try
UNPAID='THE_CHECKOUT_OF_THE_REQUEST_WAS_NOT_PAID_AT_STRIPE';OTHERS='THE_VOLUME_OF_ANOTHER_COORDINATOR'
EVENT=300 # Stripe sends again by itself, or a person in its dashboard
def same_question(value):return hashlib.sha256(canonical({'locator':value['selection']['locator'],'scope':value['scope']})).hexdigest() # no check reads cutoff_utc: with another one it is no corrected request
PASSED=('OPEN','REOPEN') # an ordinary coordinator stands here

def construct_coordinator(root,cfg):
 from coordinator import Coordinator
 # A new maintenance namespace must never reuse the selected remote backup set.
 return Coordinator(root,cfg['token'],cfg['password'],transport_credentials=cfg['credentials'],serve_control=False)

def request(value):
 from packaged_restore import selection,scope_fits
 if type(value)is not dict or set(value)!={'kind','selection','scope'} or value['kind']!='recover':raise Refused('fixed recovery request')
 selection(value['selection'])
 if not scope_fits(value['scope']) or len(canonical(value))>4096:raise Refused('fixed recovery scope')
 return decode(canonical(value))

def read(path):
 fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
 try:
  s=os.fstat(fd)
  if not stat.S_ISREG(s.st_mode) or s.st_size>16384:raise Refused('recovery record bound')
  return decode(os.read(fd,16385))
 finally:os.close(fd)

UNREADABLE='the volume of this role cannot be read; deploy it again'
def certain(path,ask=None):
 """A record of this role, or None if there is none. One that cannot be read says nothing at all, also no contradiction: it is asked again, and then nobody goes on."""
 for last in (False,False,True):
  try:return (ask or read)(path)
  except FileNotFoundError:return None
  except (OSError,Refused,ValueError):
   if last:raise Refused(UNREADABLE) from None
   time.sleep(.2)

def over(root):
 """The recovery of this volume is over: everything was proved, and the first opening may have begun, for exactly the selection that is kept here. Whoever starts
 on it goes on as the ordinary coordinator: what is not open yet is opened by an ordinary reopening. A recovery without this result opened nothing, and may be tried again."""
 from metadata_retirement import read as record
 value,result=certain(root/SELECTION),certain(root/RESULT)
 if value is None or result is None:return False
 bootstrap=certain(root/'recovery-bootstrap.json',lambda p:decode(record(p)))
 try:return result['state']=='PROVED' and result['request_sha256']==hashlib.sha256(canonical(request(value))).hexdigest() and result['maintenance_run']==bootstrap['next_run'] and (root/'run.json').exists()
 except (Refused,ValueError,KeyError,TypeError,AttributeError):return False

def begun(root):
 """This volume holds a recovery that has not reached the line: nobody opens anything from here but the role recover."""
 there={p.name for p in root.iterdir()} if root.is_dir() else set()
 return any(n.startswith('recovery-') and n!='recovery-service.lock' or n==BEFORE for n in there) and not over(root)
def harmless(root):
 """An ordinary coordinator stood here by mistake, and its first start opened nothing: it may be put aside (aside)."""
 from metadata_retirement import read as record
 from start_over import first_start_failed
 try:return first_start_failed(decode(record(root/'run.json')))
 except (OSError,Refused,KeyError,TypeError,AttributeError):return False
class Service:
 unwritten=False # the volume did not take the last record
 def __init__(self,root,cfg):
  keycheck(cfg['token']);self.root=Path(root);self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
  if self.root.is_symlink() or self.root.resolve()!=self.root:raise Refused('recovery custody')
  self.fd=os.open(self.root/'recovery-service.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
  try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BaseException:os.close(self.fd);raise Refused('recovery service already active') from None
  try:self.found(cfg)
  except BaseException:os.close(self.fd);raise
 def found(self,cfg):
  """What this volume says."""
  sweep(self.root,lambda found:mark(self.root,found))
  self.cfg=cfg;self.gateway_auth=cfg['gateway_auth'];self.lock=threading.RLock();self.inbox=Inbox();self.co=None;self.worker=None;self.value=None;self.identity=None
  self.state='WAIT';self.why=None # why: what ended the last try, or the no before one
  self.stopped=False;self.leaving=False;self.proved=False;self.turn=0 # of this try: it is to end; of this program: it is to end; the line is passed
  # The record of this role, one file and one write: how many tries, what ended the last one (why; None: nobody saw it), whether it was a contradiction (locked), the requests that
  # contradicted the evidence (refused), the fields that no other request changes (fixed), and those that would be, as long as nobody has seen the end of a try (confirmed).
  t=certain(self.root/TRIES)or{};self.tries=t.get('tries',0);self.refused=t.get('refused',[]);self.fixed=t.get('fixed')or{};self.confirmed=t.get('confirmed')or{};self.kept=None;self.begun=None
  there=lambda n:(self.root/n).exists() or (self.root/n).is_symlink()
  if there(SELECTION):
   self.value=self.kept=request(certain(self.root/SELECTION));self.identity=hashlib.sha256(canonical(self.value)).hexdigest()
   self.why=t.get('why')or{'word':'THE_PROGRAM_ENDED_IN_THE_MIDDLE','member':None}
   if t.get('locked')is True or there(RESULT):self.state='LOCKED' # a result that over() does not take is none that anybody may begin over
  elif there(RESULT) or there('run.json') and not harmless(self.root):self.state='LOCKED';self.why={'word':OTHERS,'member':None}
 def settle(self):
  """Under the lock, before anybody hears or uses the state. CHECKS and RUNNING are only as long as somebody works: whatever ended the worker, and wherever, this is so."""
  if self.unwritten and self.state in ('WAIT','LOCKED'):self.remember()
  if self.state in ('CHECKS','RUNNING') and not (self.worker and self.worker.is_alive()):
   self.state='REOPEN' if self.proved else 'WAIT';self.why=self.why or {'word':'THE_TRY_BROKE_OFF','member':None}
 def record(self,**now):publish(self.root/TRIES,canonical({'tries':self.tries,'refused':self.refused[-32:],'fixed':self.fixed,'confirmed':self.confirmed,'why':self.why,'locked':self.state=='LOCKED',**now}));self.unwritten=False
 def remember(self):
  """Under the lock. A disk that does not take it changes nothing here: this program holds it, says so (stands), and writes it as soon as it can."""
  try:self.record()
  except (OSError,Refused):self.unwritten=True
 def confirm(self,value,fields):
  """Before the first comparison. If it cannot be written, nothing is compared."""
  with self.lock:self.confirmed={k:value['scope'][k] for k in fields};self.record(why=None,locked=False)
 def status(self):
  with self.lock:
   self.settle()
   if self.state in PASSED and self.co.restores:return ordinary(self.co) # a second disaster
   if self.state=='REOPEN' and self.co.front.opened:self.state='OPEN';self.why=None # a person has done it
   return {'state':self.state,'request_sha256':self.identity,'why':self.why,'tries':self.tries,'command':self.stands()['command']}
 def is_open(self):
  """An ordinary coordinator stands here; whether its entrance is open says its own gate."""
  with self.lock:return self.state in PASSED and not self.leaving and self.co is not None
 def dispatch(self,path,body):
  # Never hold the service mutex across coordinator calls: an owner may need
  # a permit callback while the coordinator is waiting for that same owner.
  with self.lock:
   self.settle()
   if path=='/status' and body=={'kind':'recovery_status'}:return self.status()
   delegate=(path=='/status' and body.get('kind')in ('recovery-bootstrap-permit','order-permit') and self.state=='RUNNING' and self.co is not None)
   if path!='/submit' or body.get('kind')!='recover':
    if not delegate and not (self.state in PASSED and self.co is not None):raise Refused('fixed recovery control')
    co=self.co
   else:
    value=request(body);identity=hashlib.sha256(canonical(value)).hexdigest();self.settle()
    if self.identity is None and (self.leaving or self.state!='WAIT'):raise Refused('recovery restart unresolved')
    if self.state in PASSED and self.co.restores:return self.status()
    if self.state not in ('WAIT','LOCKED') or self.leaving or (self.root/RESULT).exists() or identity==self.identity and self.state=='LOCKED':
     if identity!=self.identity:raise Refused('immutable recovery selection') # one works with another request, or it is over
     return self.status()
    # Until the line a corrected request for the same copy is a new try, from the start, with every check: nothing of the one before is believed.
    if self.kept is not None and value['selection']['locator']!=self.kept['selection']['locator']:raise Refused('another copy than that of the first request')
    if same_question(value)in self.refused:raise Refused('this request contradicts the evidence; only a corrected one may be given')
    self.stands_firm(value['scope'])
    before=(self.state,self.why,self.value,self.identity)
    self.value=value;self.identity=identity;self.state='CHECKS';self.why=None;self.turn+=1
    worker=threading.Thread(target=self.work,args=(self.worker,),name='fixed-recovery-run',daemon=False)
    try:worker.start();self.worker=worker
    except BaseException:self.state,self.why,self.value,self.identity=before;raise Refused('no try could begin; give the trigger again') from None
    return self.status()
  return co.catalog_status(path,body)
 def stands_firm(self,scope):
  """No other request leads round a contradiction about something real."""
  other=lambda fields:[k for k,v in fields.items() if scope[k]!=v]
  if set(other(self.fixed))&set(PAYMENT):raise Refused('the payment that contradicts the books cannot be left out')
  if other(self.fixed):raise Refused('the acceptance or the audit that contradicts cannot be left out')
  if other(self.confirmed):raise Refused('the end of the last try was not seen; give its request again first')
 def command_value(self):
  return {'schema':'fixed-application-recovery-v1','coordination_token':self.cfg['token'],'stripe_key':self.cfg['stripe_key'],'scope':self.value['scope'],'restore':{'schema':'fixed-b2-data-restore-v1','selection':self.value['selection'],'password':self.cfg['password'],'credentials':{'key_id':self.cfg['credentials']['key_id'],'application_key':self.cfg['credentials']['key']}}}
 def fail(self,why='THE_ROLE_WAS_STOPPED_IN_THE_MIDDLE',running=None):
  """This try is to end. running: only this one, and only if it still works; the timer may come a moment after its good end. What it has found out by then is heard when it has
  ended (ended): so nobody forgets here what was confirmed."""
  with self.lock:
   if self.proved or running is not None and (running!=self.turn or self.state not in ('CHECKS','RUNNING')):return
   self.stopped=True;self.inbox.close();co=self.co
   if self.state!='RUNNING' and running is None:return # nothing was begun, or its end is known
   begun=self.state=='RUNNING';self.state='WAIT';self.why={'word':why,'member':None}
   if begun:self.remember()
  self.tell();self.shut(co)
 def ended(self,turn,value,exc):
  """The worker of a try has come to its end, perhaps long after somebody else ended the try. A contradiction counts whenever it is found: before the line nothing was opened, and
  a trigger may be given again, unless the evidence contradicts itself. After the line an ordinary coordinator goes on."""
  with self.lock:
   if self.proved or self.fd is None:return
   works=turn==self.turn and self.state in ('CHECKS','RUNNING');found=marked(exc) and self.begun==turn;co=self.co
   if self.begun==turn:self.confirmed={}
   if found:
    question=same_question(value);self.fixed.update({k:value['scope'][k] for k in exc.fixed})
    if question not in self.refused:self.refused.append(question)
    found=question==same_question(self.value) or any(self.value['scope'][k]!=v for k,v in self.fixed.items()) # the request that stands now is this one, or leads round it
   if works or found:
    self.stopped=True;self.inbox.close();self.state='LOCKED' if found else 'WAIT';self.why={'word':told(exc),'member':getattr(exc,'member',None)or getattr(co,'about',None)}
    if getattr(exc,'events',None):self.why['events']=exc.events
    if getattr(exc,'names',None):self.why['names']=exc.names
   if self.begun==turn:self.remember()
   if not(works or found):return
  self.tell();self.shut(co)
  if found:self.alert()
 def shut(self,co):
  if co is not None:
   try:co.front.close()
   except Exception:pass
 def alert(self):
  try:controller.retain_locked(self.command_value(),root=self.root)
  except Exception:print('RECOVERY_ALERT_UNCONFIRMED',flush=True)
 def tell(self):v=self.stands();say('coordinator',phase='RECOVERY',reason=v['word'],member=v['member'],open=False,tries=self.tries,command=v['command'])
 def checks(self):
  """Everything that can be asked without changing anything, before each try. A no leaves all six volumes as they were."""
  bad={}
  for m in MEMBERS:
   try:controller.waiting(m,Client(m,m+'.railway.internal',27002,self.cfg['token']),self.value['selection']['locator'],30)
   except Refused as exc:bad[m]=told(exc)
  if bad:first=next(iter(bad.values()));exc=Refused(first);exc.member=','.join(m for m,w in bad.items() if w==first);raise exc
  import remote_restore
  v=self.command_value();remote_restore.readable(v['restore']['password'],v['restore']['credentials'],v['restore']['selection']['locator'])
  p=controller.provider_scope(__import__('provider_recovery').transport_from_key(v['stripe_key'],v['scope']['mode']),v['scope'],int(time.time()),30);p.really_paid();p.inventory()
 def deliveries(self,inventory):
  # Only actual closed native committed evidence can remove an event from wait.
  from provider_recovery import ProviderInterval,Refused as ProviderRefused
  raw=controller.observation(self.co,'finance','finance-log',1);missing=set()
  for eid,event in inventory['events'].items():
   try:ProviderInterval.require_deliveries(None,{'events':{eid:event}},raw)
   except ProviderRefused:missing.add(eid)
  self.inbox.install(inventory,missing)
  while missing:
   try:eid,body,signature=self.inbox.take(time.monotonic()+EVENT) # each has its own time: the inbox takes one after the other
   except Refused as exc:exc.events=[inventory['events'][e]['type']+' '+e for e in sorted(missing)][:3];raise
   yield body,signature # execute sends unchanged signature, then waits exact DONE
   self.inbox.done(eid);missing.discard(eid)
 def go_on(self):
  """Asked at the entrance. For each order it is asked by the service that gets it (order-permit, dispatch): so no order is ever given under the lock."""
  with self.lock:
   if self.leaving or self.stopped or not self.proved:raise Refused('publication stopped')
 def aside(self):
  """What the try before left on the volume of this role: evidence of one try, never read again. The selection and the count stay."""
  folder=self.root/BEFORE;rest=[p for p in self.root.iterdir() if p.name not in STAYS]
  if not rest and folder.is_dir():return
  if folder.is_symlink():raise Refused('recovery custody')
  if folder.exists():shutil.rmtree(folder)
  folder.mkdir(mode=0o700)
  for p in rest:os.replace(p,folder/p.name)
  sync(folder);sync(self.root)
 def begin(self,turn):
  with self.lock:
   if self.stopped or self.leaving or turn!=self.turn or self.state!='CHECKS':return None # still nothing was begun
   self.tries+=1;self.record(why=None,locked=False);self.begun=turn;self.aside()
   if self.kept is not None and self.kept!=self.value:publish(self.root/BEFORE/SELECTION,canonical(self.kept)) # what was corrected stays to be seen
   def written():self.kept=self.value
   publish(self.root/SELECTION,canonical(self.value),then=written);self.state='RUNNING'
  co=construct_coordinator(self.root,self.cfg)
  with self.lock:
   self.co=co
   if self.stopped:raise Refused('recovery stopped')
  l=self.value['selection']['locator'];co.recovers={'set_id':l['set_id'],'catalog_snapshot':l['snapshot'],'catalog_sha256':l['catalog_sha256']}
  enter=co.front.open
  def open_entrance():
   with self.lock:self.go_on() if self.state=='RUNNING' else None;enter() # nobody else is asked while the lock is held
  co.front.open=open_entrance;return co
 def line(self,result):
  """Everything is proved and nothing is open. With this file the recovery is over: from here on an ordinary run is being opened, by this program or by the
  next one on this volume (over), and no store is ever put away again."""
  with self.lock:
   if self.stopped or self.leaving:raise Refused('recovery stopped')
   co=self.co;co.save({k:v for k,v in co.doc.items() if k not in ('recovery','recovery_bootstrap')}) # the evidence stays in recovery-bootstrap.json
   def passed():self.proved=True;co.recovers=None # what is on the disk counts, also if the sync after it fails
   publish(self.root/RESULT,canonical({'request_sha256':self.identity,'state':'PROVED','proof_sha256':hashlib.sha256(canonical(result)).hexdigest(),'maintenance_run':co.doc['run']}),then=passed)
 def work(self,before=None):
  with self.lock:turn=self.turn;value=self.value
  timer=None
  try:
   if before is not None:before.join() # the try before ends first, whatever it still waits for
   with self.lock:
    if self.leaving or turn!=self.turn or self.state!='CHECKS':return # the try before has found out something about this request too
    self.stopped=False;self.inbox=Inbox()
   self.let_go();self.checks()
   timer=threading.Timer(WHOLE,lambda:self.fail('THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT',running=turn));timer.daemon=True;timer.start()
   co=self.begin(turn)
   if co is None:return
   controller.execute(self.command_value(),restore=lambda v:controller.restore_group(v,self.cfg['token'],client_factory=co.clients.get),coordinator_factory=lambda *a:co,provider_factory=__import__('provider_recovery').transport_from_key,deliveries=self.deliveries,proved=self.line,confirmed=lambda fields:self.confirm(value,fields))
   with self.lock:self.state='OPEN'
  except BaseException as exc:
   word,member=told(exc),getattr(exc,'member',None)or getattr(self.co,'about',None)
   with self.lock:
    if self.proved:self.state='REOPEN';self.why={'word':word,'member':member}
   self.tell() if self.proved else self.ended(turn,value,exc)
  finally: # however it ended, also in the middle of what stands above: settle() says the state as soon as this thread is gone
   if timer is not None:timer.cancel()
   if not self.proved:self.let_go()
 def let_go(self):
  """The coordinator of a try that is over, and its lock: the next one makes its own."""
  with self.lock:co=self.co;self.co=None
  if co is not None:
   try:co.front.stop()
   finally:os.close(co.owner_fd)
 def stands(self):
  """As self_open says it for the coordinator."""
  with self.lock:self.settle();state=self.state;co=self.co;why=self.why or {'word':'','member':None};tries=self.tries
  who=why['member'];who=who if who and set(who.split(','))<=set(MEMBERS) else None;broke=state=='WAIT' and self.why is not None and tries>0
  quiet=co.silences.told() if state=='RUNNING' and co is not None else None
  command={'LOCKED':'nothing was opened. the evidence contradicts this request. see the runbook, recovery','REOPEN':'repair reopen','WAIT':('nothing was opened. put right%s what is named, then give the same recover-trigger again, or a corrected one for the same copy. tries so far %d'%(' at '+who.replace(',',' and ') if who else '',tries)) if self.why else 'give recover-trigger. Do not deploy this role again after that'}.get(state)
  if why['word'].endswith('A_LIMIT_OF_THIS_RECOVERY') and state!='REOPEN':command='nothing was opened. no other request can change this. contact the coordinator of this project'
  if why['word']==OTHERS:command='nothing was changed. this is the volume of a coordinator in use. give this service the start command of the coordinator back and deploy it again. a recovery needs a new empty volume here too'
  word='RECOVERY_'+state+('_'+why['word'] if why['word'] else '')
  if self.unwritten:command='nothing was opened. the volume of this role cannot be written. do not deploy it again before that, and see the runbook, recovery'
  if why.get('names'):command=('nothing was opened. the restored store knows %s. give recover-trigger with that'%why['names'][0])[:200]
  if why['word']==UNPAID:command='nothing was opened. name the checkout that was paid, and give recover-trigger again. if this client has paid none yet, contact the coordinator of this project'
  if why.get('events') and state=='WAIT':command=why['events'][0]+' did not come. give the same recover-trigger again, and send that event again in the Stripe dashboard while it works. tries so far %d'%tries
  if quiet is not None:who=quiet or None;word='NO_ANSWER_FOR_15_MINUTES_WHILE_RECOVERY_RUNNING';command=HEARD
  shut=state in ('LOCKED','REOPEN') or broke or quiet is not None
  return {'run':co.doc['run'] if co is not None and co.doc else 'cold-'+'0'*32,'kind':'fine' if state=='OPEN' else 'shut' if shut else 'way','word':word[:96],'member':who,'limit':None if shut else WHOLE+LATE if state=='RUNNING' else LATE if state=='CHECKS' else None,'command':command,'open':state=='OPEN','opened':None,'notices':[],'refusal':None}
 def close(self):
  with self.lock:
   self.leaving=True
   if self.proved:self.inbox.close();self.co.front.close() # nothing is locked: the next one on this volume goes on (over)
  self.fail() # before the line: this try is over, and the same trigger begins the next one
  if self.worker and self.worker.is_alive():self.worker.join(3)
  if self.co is not None:
   self.co.front.stop()
   if self.co.catalog_server is not None:self.co.catalog_server.shutdown();self.co.catalog_server.server_close()
  if self.fd is not None:os.close(self.fd);self.fd=None

def run(cfg):
 import recovery_gateway
 if os.geteuid()!=0:raise Refused('supervisor root required')
 service=Service(Path('/volume/control'),cfg);control=Server(('0.0.0.0',27002),cfg['token'],service.dispatch);gateway=recovery_gateway.server(service)
 threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in (control,gateway)]
 for t in threads:t.start()
 stop=threading.Event()
 for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
 try:
  if service.state=='LOCKED':service.tell();service.alert() if service.value is not None else None
  elif service.why is not None:service.tell()
  standing=Standing(Client('observer','observer.railway.internal',27003,cfg['token']))
  watch=None
  while not stop.wait(5):
   if service.is_open(): # it stands where the coordinator stood: and goes on as it does
    if watch is None:
     from self_open import SelfOpen
     watch=SelfOpen(service.co)
    watch.look()
   else:
    if watch is not None:watch=None;standing=Standing(standing.observer)
    standing.say(service.stands(),time.time())
 finally:
  service.close()
  for s in (control,gateway):s.shutdown();s.server_close()
  for t in threads:t.join(3)
  if service.worker and service.worker.is_alive():os._exit(75)
 return 0
