"""Could the next backup be booked now? The booking asks here, the look asks here, and nobody else decides what "fine" means.

The answer is None, or a word and the service it is about. It asks only what is known without shutting or copying anything. Whether a store fits into a
backup is asked by the backup itself, right after it is booked (backup_room.py); that is told as STORAGE, LIMITS and by the day without a backup."""
from owner_wire import MEMBERS,Refused
from capacity_policy import configured,fingerprint
from condition import working,unheard
FAILED='A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS' # only a person ends it: end-backup, then reopen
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
 if v is not None and v['phase']in ('BOUND','DISPATCHED','FAILED'):return 'THE_OBSERVER_WAITS_FOR_ANOTHER_BACKUP'
def services(c,states):
 if not c.front.opened:return 'THE_ENTRANCE_IS_SHUT',None
 for m in MEMBERS:
  v=states[m]
  if v.get('in_doubt',True) or v.get('fenced')is not False:return 'THE_SERVICE_IS_IN_DOUBT',m
  if v.get('boot')!=c.doc['boots'].get(m) or v.get('phase')!='OPEN' or type(v.get('child_pid'))is not int:return 'THE_SERVICE_IS_NOT_OPEN',m
  if v.get('run')not in (None,c.doc['run']) or v.get('last_success')!=c.doc.get('last_success') or any(x.get('phase')!='DONE' for x in (v.get('operations')or{}).values()):return 'THE_SERVICE_HAS_NOT_ENDED_ITS_LAST_BACKUP',m
  if unheard({m:v}):return 'ITS_TIMETABLE_DOES_NOT_ANSWER',m
  if working({m:v}):return 'ITS_SCHEDULED_WORK_IS_UNDER_WAY',m
  if configured() and v.get('capacity_policy_sha256')!=fingerprint():return 'OWNER_CAPACITY_POLICY_MISMATCH',m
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
  c.about=m
  if isinstance(out[m],Exception):raise out[m]
 return out
def could_book(c,states,view):
 word=document(c) or observer(view)
 return (word,None) if word else services(c,states)
