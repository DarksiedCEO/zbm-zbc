"""The note of an owner that stopped in good order. No note means doubt, and doubt stays shut.

It is written as the very last thing, after the application ended with its clean receipt, no call to another service is open or in doubt and
the store's lock was held for the last look; it names the control file and the store as they were left. It is gone before an application
starts again. A supervisor that is stopped before it started one leaves the note where it is."""
import hashlib,time
from owner_wire import Refused,canonical,decode
from metadata_retirement import read,save,sync
NAME='left-in-order.json';IDLE=('start','verify','publish')
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
def idle(doc):
 """A control file of an owner that is open and has nothing under way: before a first backup, or after one that was finished and put away."""
 if doc.get('run')is None:return doc.get('operations')=={}
 done=[v for v in doc['operations'].values() if v.get('run')==doc['run'] and v.get('phase')=='DONE' and v.get('action')in IDLE]
 recovered=(doc.get('last_recovery')or{}).get('proof',{}).get('next_run')==doc['run'] # its start and check were put away with the run of the recovery
 return len(done)==len(doc['operations']) and {v['action'] for v in done}==({'publish'} if recovered else set(IDLE))
def value(o,source):return {'schema':'left-in-order-v1','member':o.member,'boot':o.journal.doc['boot'],'journal_sha256':digest(o.journal.doc),'source_sha256':source}
def leave(o,seconds):
 """Raises if anything of the above is missing; then there is no note."""
 end=time.monotonic()+seconds
 with o.mutex:
  o.view() # a child that ended, or a call in doubt, fences here
  busy=o.worker and o.worker.is_alive() or o.repairs.worker and o.repairs.worker.is_alive()
  if (o.application.says()or{}).get('bad'):raise Refused('application says its store is damaged; deploy it again first') # nothing opens by itself over it
  if o.fenced or o.journal.recovered or o.phase!='OPEN' or o.child is None or busy or not idle(o.journal.doc):raise Refused('not left in order')
  o.leaving=True # nothing is begun any more
 o.front.close(min(10,seconds));o.relay_mode='DRAIN'
 while o.relay.active and time.monotonic()<end:time.sleep(.05)
 if o.relay.active or o.relay.unknown:raise Refused('dependency outcome unresolved')
 o.pause()
 o.why='STOP';o.phase='CLOSED';o.stop(max(1,end-time.monotonic()))
 o.guard_identity()
 if o.fenced or o.relay_mode!='CLOSED' or not o.relay.settled():raise Refused('dependency outcome unresolved')
 save(o.root/NAME,value(o,digest(o.stopped_inventory)));o.why='LEFT_IN_ORDER';o.tell()
def found(o):
 """The digest of the store as this owner's last supervisor left it, or None. Only a supervisor that comes up over an earlier run has one."""
 path=o.root/NAME
 if not o.journal.recovered or not path.exists():return None
 try:
  v=decode(read(path,4096))
  return v['source_sha256'] if v==value(o,v['source_sha256']) and idle(o.journal.doc) else None
 except (Refused,KeyError,TypeError,OSError,ValueError):return None
def used(o):
 """Before an application is started: whatever the note says is over."""
 path=o.root/NAME
 if path.exists() or path.is_symlink():path.unlink();sync(o.root)
