"""Owner-local stages of one current-boot idle rearm; never adopts old PIDs."""
import copy,hashlib,os,threading,time
from owner_wire import Refused,Client,canonical,decode,same
from metadata_retirement import read,save
from idle_rearm import current_journal
from supervisor_log import word
from condition import WORKING,NOW
from backup_room import start
from leftover import aside
from restore_again import require_proved
from backend_quiescence import require_quiescent,require_fresh_namespace
ACTIONS=('close','lock','bind','start','verify','publish')
def load(o):return decode(read(o.root/'idle-rearm.json'))
def permission(o,identity):
 v=Client('coordinator','coordinator.railway.internal',27002,o.token).call('/status',{'kind':'idle-rearm-permit','member':o.member,'boot':o.boot,'identity':identity})
 if v['identity']!=identity or v['boots'][o.member]!=o.boot:raise Refused('rearm permission binding')
 return v

def first(o,permit,action):
 """Everything that has to be true before this owner is touched."""
 if action!='close' or o.fenced or o.relay.unknown :raise Refused('rearm first stage refusal')
 require_proved(o);current_journal(o,permit)
 if permit['by']=='ITSELF' and (o.left_in_order()is None if o.journal.recovered else o.phase!='OPEN' or o.child is None):raise Refused('owner was not left in order')
 for record in o.repairs.records.values() if permit['by']!='PERSON' else ():
  r=record.read()
  if permit['by']=='ITSELF' and r['identity']['run']!=o.journal.doc['run']:continue # of a backup that was ended
  record.check()
  if r.get('repair') and r['repair']['phase']!='RESOLVED':raise Refused('unresolved repair remains')
 from incident_archive import control_capacity
 control_capacity(o.root)
 if o.journal.recovered:require_fresh_namespace()
def check(o,permit):
 """The same question before anybody is closed, and what the lock would find: a store that is there and that nobody else holds."""
 import fcntl
 from cold_capture import stored,entries,sizes
 from original_repair import LOCK
 first(o,permit,'close');require_quiescent();o.headers()
 if o.child is not None and o.application.works(NOW)is not False:raise Refused(WORKING) # asked now, not what is remembered
 if o.phase=='OPEN' and o.child is not None:
  from log_reconcile import starts_again,SILENT
  again=starts_again(o)
  if again is not None and again[0]!=SILENT:raise Refused(again[0]) # the Ledger may be one of those that this reopening brings back
 if o.member=='ledger':
  used,limit=start(o,sizes(o.source)[0])['bytes that every service reads at its start']
  if used>limit:raise Refused('the Ledger is too large for a start; contact the coordinator of this project first')
 if not entries(o.source):raise Refused('original store missing; restore required')
 if o.child is None and o.guard is None:
  try:fd=os.open(o.source/LOCK[o.member],os.O_RDWR|os.O_NOFOLLOW)
  except FileNotFoundError:raise Refused('original store missing; restore required') from None
  except OSError:raise Refused('the store could not be looked at; try again') from None # no descriptor, no right, a disk error: nothing is known to be missing
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise Refused('original process group remains') from None
  finally:os.close(fd)
  if sizes(o.source)[0]<=8388608:stored(o.source,o.member) # every byte can be read; a larger store would need longer than this answer may take
 return {'member':o.member,'boot':o.boot,'ready':True}
def dispatch(o,path,body):
 if path=='/rearm-check':same(body);body={k:v for k,v in body.items() if k!='talk'}
 if set(body)!={'member','boot','identity','action'} or body['boot']!=o.boot or body['action']not in ACTIONS:raise Refused('rearm context')
 p=o.root/'idle-rearm.json'
 if path=='/rearm-status':
  v=load(o)
  if v['identity']!=body['identity'] or v['boot']!=o.boot:raise Refused('rearm status binding')
  return v
 if path not in ('/rearm','/rearm-check'):raise Refused('rearm route')
 # A stage is told as done a moment before its thread has ended: that is no reason to refuse the next one.
 if o.worker and o.worker.is_alive() and p.exists() and all(r['phase']!='PENDING' for r in load(o)['actions'].values()):o.worker.join(5)
 if o.worker and o.worker.is_alive() or o.repairs.worker and o.repairs.worker.is_alive():raise Refused('owner active')
 permit=permission(o,body['identity']);action=body['action']
 if p.exists():
  v=load(o);by=permit['by']
  ended=v['boot']!=o.boot or set(v['actions'])==set(ACTIONS) and all(r['phase']=='DONE' for r in v['actions'].values())
  if v['identity']!=body['identity'] and (ended or by=='PERSON'):v=None # the one of last time; this one is written over it
 else:v=None
 if path=='/rearm-check':
  if v is not None:raise Refused('interrupted rearm requires restore')
  return check(o,permit)
 if v is not None:
  if v['identity']!=body['identity'] or v['boot']!=o.boot:raise Refused('interrupted rearm requires restore')
  if action in v['actions']:return v
  previous=list(v['actions'])
  # Canonical JSON key order is not lifecycle order.
  if set(previous)!=set(ACTIONS[:ACTIONS.index(action)]) or any(r['phase']!='DONE' for r in v['actions'].values()):raise Refused('rearm predecessor unresolved')
 else:
  first(o,permit,action)
  v={'schema':'owner-idle-rearm-v2','identity':body['identity'],'boot':o.boot,'actions':{}}
 v=copy.deepcopy(v);v['actions'][action]={'phase':'PENDING'};save(p,v)
 def work():
  try:
   result=effect(o,action,permit,v)
   with o.mutex:
    saved=load(o)
    if saved!=v:raise Refused('rearm state changed')
    done=copy.deepcopy(v);done['actions'][action]={'phase':'DONE','result':result};save(p,done)
  except BaseException as exc:
   with o.mutex:
    o.why=word(exc);o.fenced=True;o.front.close();o.relay_mode='CLOSED'
    # PENDING is intentionally retained if a safety write itself fails.
    failed=copy.deepcopy(v);failed['actions'][action]={'phase':'UNKNOWN','fallback':'remote-restore','reason':o.why}
    try:save(p,failed)
    except BaseException:pass
 o.worker=threading.Thread(target=work,daemon=True);o.worker.start();return v

def effect(o,action,p,v):
 require_quiescent()
 if action=='close':
  current_journal(o,p);o.front.close()
  if o.child is not None:
   o.pause();o.relay_mode='DRAIN'
   end=time.monotonic()+20 # what this owner is still doing for another one ends first
   while o.relay.active and time.monotonic()<end:time.sleep(.05)
   if o.relay.active or o.relay.unknown:raise Refused('dependency outcome unresolved')
  o.phase='CLOSED';return {'public':'CLOSED'}
 if action=='lock':
  current_journal(o,p)
  from original_repair import quiesce
  left=o.left_in_order();result=quiesce(o)
  if p['by']=='ITSELF' and o.journal.recovered and result['source_sha256']!=left:raise Refused('store is not as it was left')
  return result
 if action=='bind':
  current_journal(o,p);o.guard_identity()
  if o.relay_mode!='CLOSED' or not o.relay.settled():raise Refused('relay not quiescent')
  if p.get('phase')!='LOCKED' or set(p.get('locks',{}))!=set(p['boots']):raise Refused('all-owner durable lock barrier required')
  if p['locks'][o.member]!=load(o)['actions']['lock']['result']:raise Refused('own lock barrier changed')
  from cold_capture import stored
  if stored(o.source,o.member)!=o.repair_source:raise Refused('locked source changed')
  save(o.root/'journal-before-rearm.json',o.journal.doc) # one of them, written over
  new=copy.deepcopy(o.journal.doc);new.update(boot=o.boot,run=None,operations={},number=p['number'],next_run=p['next_run']);o.backup_failure=None # the coordinator goes on with this run number
  for k in ('retired_resolution_sha256','last_success'):new.pop(k,None)
  if p['last_success']:new['last_success']=p['last_success']
  if p['by']=='PERSON':aside(o.root/'metadata-retirement.json',o.root,'given-up',8)
  # Durable new-boot linkage precedes enabling any constructor dependency.
  o.journal.persist(new);o.journal.doc=new;o.journal.recovered=False
  with o.relay.lock:
   if not o.relay.settled():raise Refused('relay not quiescent')
   o.relay.boots=None;o.relay.bind(p['boots'])
  return {'archive':'journal-before-rearm.json','boot':o.boot,'public':'CLOSED'}
 if action=='start':
  o.guard_identity()
  from cold_capture import stored
  if stored(o.source,o.member)!=o.repair_source:raise Refused('original source changed')
  o.release_guard();return o.start(initial=False)
 if action=='verify':
  proof=o.effect('verify',p['run'])
  if p['by']=='PERSON':
   from given_up import tidy
   tidy(o.layout.backup) # after the originals are proved
  return proof
 if action=='publish':
  if p.get('phase')!='VERIFIED' or set(p.get('verified',{}))!=set(p['boots']):raise Refused('all-owner verification required')
  return o.effect('publish',p['run'])
 raise Refused('unsupported rearm stage')
