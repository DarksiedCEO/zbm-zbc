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
from supervisor_log import say
from contradiction import marked
from recovery_owner_boot import told

SELECTION='recovery-selection.json';RESULT='recovery-service-result.json';WHY='recovery-why.json';TRIES='recovery-tries.json';BEFORE='try-before'
STAYS={SELECTION,TRIES,BEFORE,'recovery-service.lock','leftovers'} # all else on the volume of this role is of one try
EVENT=300 # Stripe sends again by itself, or a person in its dashboard
PASSED=('OPEN','REOPEN') # an ordinary coordinator stands here

def construct_coordinator(root,cfg):
 from coordinator import Coordinator
 # A new maintenance namespace must never reuse the selected remote backup set.
 return Coordinator(root,cfg['token'],cfg['password'],transport_credentials=cfg['credentials'],serve_control=False)

def request(value):
 from packaged_restore import selection
 import re
 if type(value)is not dict or set(value)!={'kind','selection','scope'} or value['kind']!='recover':raise Refused('fixed recovery request')
 selection(value['selection']);scope=value['scope'];keys={'account','invoice','client','session','payment_intent','acceptance','tenant','audit','mode'}
 if type(scope)is not dict or set(scope)!=keys or scope.get('mode')not in ('TEST','LIVE') or any(type(v)is not str or not re.fullmatch('[A-Za-z0-9_-]{1,128}',v) for v in scope.values()) or len(canonical(value))>4096:raise Refused('fixed recovery scope')
 return decode(canonical(value))

def read(path):
 fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
 try:
  s=os.fstat(fd)
  if not stat.S_ISREG(s.st_mode) or s.st_size>4096:raise Refused('recovery record bound')
  return decode(os.read(fd,4097))
 finally:os.close(fd)

def immutable(path,value):
 raw=canonical(value)
 if len(raw)>4096 or path.exists() or path.is_symlink():raise Refused('recovery record already exists')
 publish(path,raw)

def over(root):
 """The recovery of this volume is over: everything was proved, and the first opening may have begun, for exactly the selection that is kept here. Whoever starts
 on it goes on as the ordinary coordinator: what is not open yet is opened by an ordinary reopening. A recovery without this result opened nothing, and may be tried again."""
 from metadata_retirement import read as record
 try:
  value=request(read(root/SELECTION));result=read(root/RESULT)
  return result['state']=='PROVED' and result['request_sha256']==hashlib.sha256(canonical(value)).hexdigest() and result['maintenance_run']==decode(record(root/'recovery-bootstrap.json'))['next_run'] and (root/'run.json').exists()
 except (OSError,Refused,ValueError,KeyError,TypeError,AttributeError):return False

def kept(path):
 """A record of this role, or None if it cannot be read."""
 try:v=read(path);return v if type(v)is dict else None
 except (OSError,Refused,ValueError):return None

class Service:
 def __init__(self,root,cfg):
  keycheck(cfg['token']);self.root=Path(root);self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
  if self.root.is_symlink() or self.root.resolve()!=self.root:raise Refused('recovery custody')
  self.fd=os.open(self.root/'recovery-service.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
  try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BaseException:os.close(self.fd);raise Refused('recovery service already active') from None
  sweep(self.root,lambda found:mark(self.root,found))
  self.cfg=cfg;self.gateway_auth=cfg['gateway_auth'];self.lock=threading.RLock();self.inbox=Inbox();self.co=None;self.worker=None;self.value=None;self.identity=None
  self.state='WAIT';self.why=None # why: what ended the last try, or the no before one
  self.stopped=False;self.leaving=False;self.proved=False;self.turn=0 # of this try: it is to end; of this program: it is to end; the line is passed
  n=(kept(self.root/TRIES)or{}).get('tries');self.tries=n if type(n)is int else 0
  there=lambda n:(self.root/n).exists() or (self.root/n).is_symlink()
  if there(SELECTION):
   self.value=request(read(self.root/SELECTION));self.identity=hashlib.sha256(canonical(self.value)).hexdigest()
   why=kept(self.root/WHY);self.why=why['why'] if why and why.get('why') else {'word':'THE_PROGRAM_ENDED_IN_THE_MIDDLE','member':None}
   if why and why.get('contradiction')is True or there(RESULT):self.state='LOCKED' # a result that over() does not take is none that anybody may begin over
  elif there('run.json') or there(RESULT):self.state='LOCKED';self.why={'word':'THE_VOLUME_OF_ANOTHER_COORDINATOR','member':None}
 def status(self):
  with self.lock:
   if self.state=='REOPEN' and self.co.front.opened:self.state='OPEN';self.why=None # a person has done it
   return {'state':self.state,'request_sha256':self.identity,'why':self.why,'tries':self.tries,'command':self.stands()['command']}
 def is_open(self):
  """An ordinary coordinator stands here; whether its entrance is open says its own gate."""
  with self.lock:return self.state in PASSED and not self.leaving and self.co is not None
 def dispatch(self,path,body):
  # Never hold the service mutex across coordinator calls: an owner may need
  # a permit callback while the coordinator is waiting for that same owner.
  with self.lock:
   if path=='/status' and body=={'kind':'recovery_status'}:return self.status()
   delegate=(path=='/status' and body.get('kind')in ('recovery-bootstrap-permit','order-permit') and self.state=='RUNNING' and self.co is not None)
   if path!='/submit' or body.get('kind')!='recover':
    if not delegate and not (self.state in PASSED and self.co is not None):raise Refused('fixed recovery control')
    co=self.co
   else:
    value=request(body);identity=hashlib.sha256(canonical(value)).hexdigest()
    if self.identity is None and (self.leaving or self.state!='WAIT'):raise Refused('recovery restart unresolved')
    if self.state!='WAIT' or (self.root/SELECTION).exists():
     if identity!=self.identity:raise Refused('immutable recovery selection')
    if self.state!='WAIT' or self.leaving:return self.status()
    self.value=value;self.identity=identity;self.state='CHECKS';self.why=None;self.turn+=1
    self.worker=threading.Thread(target=self.work,args=(self.worker,),name='fixed-recovery-run',daemon=False);self.worker.start();return self.status()
  return co.catalog_status(path,body)
 def command_value(self):
  return {'schema':'fixed-application-recovery-v1','coordination_token':self.cfg['token'],'stripe_key':self.cfg['stripe_key'],'scope':self.value['scope'],'restore':{'schema':'fixed-b2-data-restore-v1','selection':self.value['selection'],'password':self.cfg['password'],'credentials':{'key_id':self.cfg['credentials']['key_id'],'application_key':self.cfg['credentials']['key']}}}
 def fail(self,why='THE_ROLE_WAS_STOPPED_IN_THE_MIDDLE',member=None,running=None,contradiction=False):
  """This try is to end. running: only this one, and only if it still works; the timer may come a moment after its good end.
  Before the line nothing was opened: the same trigger may be given again, unless the evidence contradicts itself. After it an ordinary coordinator goes on."""
  with self.lock:
   if self.proved or running is not None and (running!=self.turn or self.state!='RUNNING'):return
   self.stopped=True;self.inbox.close();co=self.co
   if self.state!='RUNNING':return # nothing was begun, or its end is known
   self.state='LOCKED' if contradiction else 'WAIT';self.why={'word':why,'member':member}
   try:publish(self.root/WHY,canonical({'why':self.why,'contradiction':contradiction}))
   except (OSError,Refused):pass # then a program that starts here says that it ended in the middle
  self.tell()
  if co is not None:
   try:co.front.close()
   except Exception:pass
  if contradiction:self.alert()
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
  controller.provider_scope(__import__('provider_recovery').transport_from_key(v['stripe_key'],v['scope']['mode']),v['scope'],int(time.time()),30).inventory()
 def deliveries(self,inventory):
  # Only actual closed native committed evidence can remove an event from wait.
  from provider_recovery import ProviderInterval,Refused as ProviderRefused
  raw=controller.observation(self.co,'finance','finance-log',1);missing=set()
  for eid,event in inventory['events'].items():
   try:ProviderInterval.require_deliveries(None,{'events':{eid:event}},raw)
   except ProviderRefused:missing.add(eid)
  self.inbox.install(inventory,missing)
  while missing:
   eid,body,signature=self.inbox.take(time.monotonic()+EVENT) # each has its own time: the inbox takes one after the other
   yield body,signature # execute sends unchanged signature, then waits exact DONE
   self.inbox.done(eid);missing.discard(eid)
 def go_on(self):
  """Asked at the entrance. For each order it is asked by the service that gets it (order-permit, dispatch): so no order is ever given under the lock."""
  with self.lock:
   if self.leaving or self.stopped or not self.proved:raise Refused('publication stopped')
 def aside(self):
  """What the try before left on the volume of this role: evidence of one try, never read again. The selection and the count stay."""
  folder=self.root/BEFORE;rest=[p for p in self.root.iterdir() if p.name not in STAYS]
  if not rest:return
  if folder.is_symlink():raise Refused('recovery custody')
  if folder.exists():shutil.rmtree(folder)
  folder.mkdir(mode=0o700)
  for p in rest:os.replace(p,folder/p.name)
  sync(folder);sync(self.root)
 def begin(self):
  with self.lock:
   if self.stopped or self.leaving:return None # still nothing was begun
   if not (self.root/SELECTION).exists():immutable(self.root/SELECTION,self.value)
   self.tries+=1;publish(self.root/TRIES,canonical({'tries':self.tries}));self.state='RUNNING';self.aside()
  co=construct_coordinator(self.root,self.cfg)
  with self.lock:
   self.co=co
   if self.stopped:raise Refused('recovery stopped')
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
   def passed():self.proved=True # what is on the disk counts, also if the sync after it fails
   publish(self.root/RESULT,canonical({'request_sha256':self.identity,'state':'PROVED','proof_sha256':hashlib.sha256(canonical(result)).hexdigest(),'maintenance_run':co.doc['run']}),then=passed)
 def work(self,before=None):
  if before is not None:before.join() # the try before ends first, whatever it still waits for
  with self.lock:
   if self.leaving:return
   self.stopped=False;self.inbox=Inbox();turn=self.turn
  try:self.checks()
  except Exception as exc:
   with self.lock:self.state='WAIT';self.why={'word':told(exc),'member':getattr(exc,'member',None)}
   self.tell();return
  timer=threading.Timer(WHOLE,lambda:self.fail('THE_RECOVERY_TOOK_LONGER_THAN_ITS_LIMIT',running=turn));timer.daemon=True;timer.start();co=None
  try:
   co=self.begin()
   if co is None:return
   controller.execute(self.command_value(),restore=lambda v:controller.restore_group(v,self.cfg['token'],client_factory=co.clients.get),coordinator_factory=lambda *a:co,provider_factory=__import__('provider_recovery').transport_from_key,deliveries=self.deliveries,proved=self.line)
   with self.lock:self.state='OPEN'
  except BaseException as exc:
   word,member=told(exc),getattr(exc,'member',None)or getattr(self.co,'about',None)
   with self.lock:
    if self.proved:self.state='REOPEN';self.why={'word':word,'member':member}
   self.tell() if self.proved else self.fail(word,member,running=turn,contradiction=marked(exc))
  finally:
   timer.cancel()
   if not self.proved:self.let_go()
 def let_go(self):
  """The coordinator of a try that is over, and its lock: the next one makes its own."""
  with self.lock:co=self.co;self.co=None
  if co is not None:co.front.stop();os.close(co.owner_fd)
 def stands(self):
  """As self_open says it for the coordinator."""
  with self.lock:state=self.state;co=self.co;why=self.why or {'word':'','member':None};tries=self.tries
  who=why['member'];who=who if who and set(who.split(','))<=set(MEMBERS) else None;broke=state=='WAIT' and self.why is not None and tries>0
  quiet=co.silences.told() if state=='RUNNING' and co is not None else None
  command={'LOCKED':'see the runbook, recovery','REOPEN':'repair reopen','WAIT':('nothing was opened. put right%s what is named, then give the same recover-trigger again. tries so far %d'%(' at '+who.replace(',',' and ') if who else '',tries)) if self.why else 'give recover-trigger. Do not deploy this role again after that'}.get(state)
  word='RECOVERY_'+state+('_'+why['word'] if why['word'] else '')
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
