"""One idle-retired rearm transaction. Interrupted stages require restore fallback."""
import copy,time,threading
from owner_wire import Refused,MEMBERS,decode
from metadata_retirement import read,save
from idle_rearm import intent,intent_open
from incident_archive import Archive
from supervisor_log import word

def load(c):return decode(read(c.root/'idle-rearm.json'))
def permit(c,b):
 if set(b)!={'kind','member','boot','identity'}:raise Refused('rearm permit schema')
 v=load(c)
 if v['identity']!=b['identity'] or v['boots'].get(b['member'])!=b['boot'] or v['phase'] not in ('PREPARED','LOCKED','VERIFIED'):raise Refused('rearm permit unavailable')
 return v

def call(c,m,action,v):
 body={'member':m,'boot':v['boots'][m],'identity':v['identity'],'action':action}
 try:c.clients[m].call('/rearm',body)
 except Refused as exc:
  if v.get('by')is not None and str(exc)!='control outcome unavailable':raise # it said no, and began nothing
 end=time.monotonic()+55
 while time.monotonic()<end:
  try:state=c.clients[m].call('/rearm-status',body)
  except Refused:
   time.sleep(.1);continue # a question without an answer moves nothing
  if state.get('identity')!=v['identity'] or state.get('boot')!=v['boots'][m]:raise Refused('owner rearm status changed')
  record=state.get('actions',{}).get(action)
  if record:
   if record['phase']=='DONE':return record['result']
   if record['phase']!='PENDING':raise Refused('owner rearm unknown; restore required')
  time.sleep(.05)
 raise Refused('owner rearm deadline; restore required')

def before(c):
 """The rearm of last time, or None: one file, written over by the next one."""
 path=c.root/'idle-rearm.json'
 if path.with_name(path.name+'.tmp').exists():raise Refused('existing rearm; restore fallback required')
 return load(c) if path.exists() else None

def acceptable(c,m,state,by):
 """What an owner says before anything is touched. in_doubt is what its supervisor knows itself: then it has to be deployed again first, and a person looks."""
 if state.get('member')!=m or state.get('run')not in (None,c.doc['run']) or state.get('last_success')!=c.doc.get('last_success'):raise Refused('owner not idle retired')
 if state.get('in_doubt',True):raise Refused('owner fenced; deploy it again first')
 same=state['boot']==c.doc['boots'].get(m);phase=state.get('phase')
 if by=='ITSELF' and not (same and phase=='OPEN' and type(state.get('child_pid'))is int or not same and phase=='RECOVERY_REQUIRED' and state.get('left_in_order')is True):raise Refused('owner was not left in order')
 if phase in ('SEALED_LOCKED','UNKNOWN','OPEN_REPAIRED','REPAIR_VERIFIED_CLOSED'):raise Refused('owner not idle retired')

def observer_binding(c):
 observed=c.observer.call('/status',{'kind':'monitor_status'})
 if not c.doc.get('last_success'): # before a first backup: armed, and none was begun
  monitor=observed.get('monitoring',{})
  if observed.get('current')is not None or monitor.get('state')!='ARMED' or type(monitor.get('expected_due'))is not int:raise Refused('observer next due not established')
  return observed
 current=observed.get('current');monitor=observed.get('monitoring',{})
 good=c.doc.get('last_success',{})
 if type(current)is not dict or current.get('phase') not in ('COMPLETE','REPAIRED_COMPLETE') or current.get('run')!=good.get('run') or monitor.get('state')!='ARMED' or type(monitor.get('expected_due'))is not int or monitor['expected_due']<=current.get('due',monitor['expected_due']):raise Refused('observer next due not established')
 proof=current.get('completion',{})
 if any(proof.get(k)!=good.get(k) for k in ('run','catalog_sha256','catalog_snapshot')):raise Refused('observer last good mismatch')
 return observed

def run(c,by=None):
 """by None: the command rearm-idle, once, after a finished backup. PERSON (the command reopen) and ITSELF may repeat it."""
 from coordinator import START,STOP
 path=c.root/'idle-rearm.json';last=before(c)
 if last is not None and (by is None or by=='ITSELF' and last['phase']!='DONE'):raise Refused('existing rearm; restore fallback required')
 boots={}
 for m in MEMBERS:
  state=c.clients[m].call('/status',{'member':m,'boot':'discover'})
  if by is not None:acceptable(c,m,state,by)
  elif state.get('member')!=m or state.get('run')is not None or state.get('last_success')!=c.doc.get('last_success'):raise Refused('owner not idle retired')
  boots[m]=state['boot']
 if by is None:v=intent(c.doc,boots)
 else:v=intent_open(c.doc,boots,by,(last or {}).get('number',0)+1,(last or {}).get('boots',{}) if last and last['phase']!='DONE' else {})
 v['observer']=observer_binding(c)
 from incident_archive import checked_capacity,control_capacity
 if by is None:checked_capacity(c.root,'coordinator',c.observer)
 else:control_capacity(c.root) # full incident slots are no reason to stay shut
 v['phase']='PREPARED';save(path,v)
 c.front.close()
 try:
  for m in MEMBERS:call(c,m,'close',v)
  locks={m:call(c,m,'lock',v) for m in STOP}
  v=dict(v,phase='LOCKED',locks=locks);save(path,v)
  for m in MEMBERS:call(c,m,'bind',v)
  for m in START:call(c,m,'start',v)
  verified={m:call(c,m,'verify',v) for m in MEMBERS}
  v=dict(v,phase='VERIFIED',verified=verified);save(path,v)
  for m in MEMBERS:call(c,m,'publish',v)
  for m in MEMBERS:
   s=c.clients[m].call('/status',{'member':m,'boot':boots[m]})
   if s.get('boot')!=boots[m] or s.get('phase')!='OPEN' or s.get('fenced')is not False or type(s.get('child_pid'))is not int:raise Refused('current owner publication refusal')
  # Preserve the existing next-run identity and observer due. No fake backup
  # completion or observer acknowledgment is produced by this transaction.
  if observer_binding(c)!=v['observer']:raise Refused('observer changed during rearm')
  old=copy.deepcopy(c.doc)
  if by is None:
   Archive(c.root).append({'identity':v['identity'],'phase':'RESOLVED','evidence':{'kind':'idle-rearm-original','original':old,'locked':locks,'verified':verified}})
   c.update(boots=boots,rearm_identity=v['identity'])
  else:
   save(c.root/'run-before-rearm.json',old) # one of them, written over
   c.update(phase='OPEN',boots=boots,rearm_identity=v['identity'],run=v['next_run'],receipts={});c.counts={}
  v=dict(v,phase='DONE');save(path,v);c.front.open();return v
 except BaseException:
  reached=v['phase'];c.front.close();v=dict(v,phase='UNKNOWN',fallback='remote-restore' if by is None else 'reopen');save(path,v)
  # Fail closed across direct per-owner fronts, too. No guessed stop/adoption.
  # Before the publications none of them is open: then only an owner that
  # failed is fenced, and a person can reopen without deploying all five.
  for m in MEMBERS if by is None or reached=='VERIFIED' else ():
   try:c.clients[m].call('/rearm-close',{'member':m,'boot':boots[m],'identity':v['identity']})
   except BaseException:pass
  raise

def number(c):
 """The number of the last rearm, 0 without one: a command names the one it saw, so a lost answer never makes two of it."""
 last=before(c);return last.get('number',0) if last else 0
def control_reopen(c,path,b):
 if path=='/repair-status':
  if b!={'command':'reopen'}:raise Refused('fixed rearm command')
  last=before(c)
  return {'number':number(c),'active':bool(c.repair_worker and c.repair_worker.is_alive()),'last':{k:last[k] for k in ('number','phase','by','boots','next_run') if k in last} if last else None}
 if path!='/repair' or set(b)!={'command','after'} or type(b['after'])is not int:raise Refused('fixed rearm command')
 with c.control_lock:
  if number(c)!=b['after']:raise Refused('another reopening came first')
  if c.normal_active or c.repair_worker and c.repair_worker.is_alive():raise Refused('coordinator busy')
  begin(c,'PERSON')
 return {'phase':'STARTING'}
def begin(c,by):
 """Under c.control_lock, with nothing else active."""
 c.normal_active=True
 def work():
  try:
   c.tell('REOPEN_BY_'+by);run(c,by);c.tell('OPENED')
  except BaseException as exc:c.tell('STAYS_SHUT_'+word(exc))
  finally:
   with c.control_lock:c.normal_active=False
 c.repair_worker=threading.Thread(target=work,daemon=True);c.repair_worker.start()
def control(c,path,b):
 if b!={'command':'rearm-idle'}:raise Refused('fixed rearm command')
 if path=='/repair-status':return load(c)
 if path!='/repair':raise Refused('rearm route')
 with c.control_lock:
  if c.normal_active or c.repair_worker and c.repair_worker.is_alive():raise Refused('coordinator busy')
  if (c.root/'idle-rearm.json').exists():return load(c)
  c.normal_active=True
  def work():
   try:run(c)
   finally:
    with c.control_lock:c.normal_active=False
  c.repair_worker=threading.Thread(target=work,daemon=True);c.repair_worker.start()
 return {'phase':'STARTING'}
