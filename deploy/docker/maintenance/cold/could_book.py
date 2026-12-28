"""Could the next backup be booked now? The booking asks here, the look asks here, and nobody else decides what "fine" means.

The answer is None, or a word and the service it is about. It asks only what is known without shutting or copying anything. Whether a store fits into a
backup is asked by the backup itself, right after it is booked (backup_room.py); that is told as STORAGE, LIMITS and by the day without a backup."""
import os,time
from owner_wire import MEMBERS,Refused,canonical,others
from capacity_policy import configured,fingerprint
from condition import working,unheard
CANNOT='THE_COORDINATOR_CANNOT_WRITE';NO_ROOM='THE_COORDINATOR_HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK'
FAILED='A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS' # only a person ends it: end-backup, then reopen
AHEAD=2*86400 # the sitting needs up to 28 hours; no due is ever further away
LAST='THE_LAST_STEP_OF_THE_LAST_BACKUP_IS_NOT_DONE'
def document(c):
 """run.json and the files beside it."""
 from given_up import to_end
 from schedule_advance import require_no_pending
 d=c.doc
 if d['phase']=='RETIRED':return LAST
 if to_end(d):return FAILED
 if d['phase']!='OPEN':return 'THE_RUN_IS_NOT_OPEN'
 if d.get('schedule')is not None or 'trigger_failure' in d or d['barrier']is not None or d['seals']!={}:return 'A_BOOKING_HAS_NOT_ENDED'
 if d.get('ended')is not None or any(v.get('phase')!='DONE' for v in d['receipts'].values()):return 'AN_OPERATION_HAS_NOT_ENDED'
 try:require_no_pending(c)
 except (Refused,KeyError,TypeError,AttributeError,ValueError):return LAST
def observer(view):
 """What the observer waits for."""
 m=view['monitoring'];v=view['current']
 if m['state']!='ARMED' or type(m['expected_due'])is not int:return 'THE_OBSERVER_IS_NOT_ARMED'
 if m['expected_due']>time.time()+AHEAD:return 'THE_DUE_IS_TOO_FAR_AHEAD'
 if v is not None and v['phase']in ('BOUND','DISPATCHED','FAILED'):return 'THE_OBSERVER_WAITS_FOR_ANOTHER_BACKUP'
def services(c,states):
 if not c.front.opened:return 'THE_ENTRANCE_IS_SHUT',None
 if others(states):return 'PROGRAMS_OF_DIFFERENT_VERSIONS',','.join(others(states))
 for m in MEMBERS:
  v=states[m]
  if v.get('in_doubt',True) or v.get('fenced')is not False:return 'THE_SERVICE_IS_IN_DOUBT',m
  if v.get('boot')!=c.doc['boots'].get(m) or v.get('phase')!='OPEN' or type(v.get('child_pid'))is not int:return 'THE_SERVICE_IS_NOT_OPEN',m
  if v.get('run')not in (None,c.doc['run']) or v.get('last_success')!=c.doc.get('last_success') or any(x.get('phase')!='DONE' for x in (v.get('operations')or{}).values()):return 'THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP',m
  if unheard({m:v}):return 'ITS_TIMETABLE_DOES_NOT_ANSWER',m
  if working({m:v}):return 'ITS_SCHEDULED_WORK_IS_UNDER_WAY',m
  if configured() and v.get('capacity_policy_sha256')!=fingerprint():return 'OWNER_CAPACITY_POLICY_MISMATCH',m
def number(c,states):
 """All six are of the same reopening."""
 from coordinator_rearm import before
 from idle_rearm import floor,of
 from supervisor_log import word
 try:floor(c.doc,before(c),{m:of(states[m]) for m in MEMBERS},'ITSELF')
 except Refused as exc:return word(exc),getattr(exc,'member',None)
 return None,None
def writes(c):
 """Asked by the look, by the booking and just before the five are shut: is there room for all of it, and does this volume take a write at all (it may be read-only or broken)?
 The write is tried once a minute, and at every look as long as it fails."""
 from backup_room import way_back
 try:
  if not way_back(c.root):return NO_ROOM
 except OSError:pass # a file came or went while they were counted
 if 0<=time.monotonic()-getattr(c,'wrote',-61)<60:return None
 path=c.root/'room-to-write'
 try:
  try:
   fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
   try:
    raw=canonical(c.doc)
    if os.write(fd,raw)!=len(raw):return CANNOT
    os.fsync(fd)
   finally:os.close(fd)
  finally:path.unlink(missing_ok=True)
 except OSError:return CANNOT
 c.wrote=time.monotonic()
def ask_all(c):
 """What the five say of themselves, whatever their boots are; asked at the same moment, so that several that are away take no longer than one. The trigger asks again after 15 s."""
 import threading
 out={}
 def one(m):
  try:out[m]=c.clients[m].call('/status',{'member':m,'boot':'discover'})
  except Exception as exc:out[m]=exc
 threads=[threading.Thread(target=one,args=(m,),daemon=True) for m in MEMBERS]
 for t in threads:t.start()
 for t in threads:t.join()
 for m in MEMBERS:
  if isinstance(out[m],Exception):out[m].member=m;raise out[m]
 return out
def could_book(c,states,view):
 word=document(c) or observer(view)
 if word:return word,None
 word,m=services(c,states) or number(c,states)
 if word is None:word=writes(c)
 return (word,m) if word else None
