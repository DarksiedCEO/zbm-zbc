"""Conventional original-store recovery. No old PID receipt becomes new authority.

Caller has a durable typed repair intent and fixed owner worker exclusion. This
is not backup completion or a restore from remote data.
"""
import fcntl,hashlib,os,shutil
from pathlib import Path
from owner_wire import Refused,canonical
from cold_capture import stored
from backend_quiescence import require_quiescent,require_fresh_namespace
LOCK={'ledger':'ledger.jsonl.lock','finance':'fin.lock','legal':'legal.lock','compliance':'compliance.lock','seo':'seo.lock'}
def quiesce(o):
 require_quiescent()
 if o.journal.recovered:require_fresh_namespace()
 o.front.close()
 if o.child is not None:
  if o.child.poll() is None:
   o.phase='CLOSED';o.stop() # Actual native clean barrier for surviving child.
  else:
   from owner import absent
   if not absent(o.child.pid):raise Refused('original process group remains')
   o.log.finish();o.log.close();o.child=None
 if o.guard is None:
  fd=os.open(o.source/LOCK[o.member],os.O_RDWR|os.O_NOFOLLOW)
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BaseException:os.close(fd);raise
  o.guard=fd
 guard=o.guard_identity();inventory=stored(o.source,o.member)
 if not inventory:raise Refused('original store missing; restore required')
 o.repair_source=inventory;o.phase='REPAIR_LOCKED'
 return {'member':o.member,'boot':o.boot,'run':o.journal.doc['run'],'guard':guard,'source_sha256':hashlib.sha256(canonical(inventory)).hexdigest(),'public':'CLOSED','native_stop_claim':False}
