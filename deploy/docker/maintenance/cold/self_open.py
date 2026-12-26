"""The coordinator opens again by itself, and only after clean stops. It can be taken out as a whole: admin_entrypoint then waits, and a person gives the command reopen.

Every few seconds it asks the five. It acts only if the run is idle, every owner is either open as recorded or came up over a control file that was
left in order, and no backup is known to the observer as under way; the reopening itself (coordinator_rearm.run) asks for all of that again and checks every store.
At most three times an hour: then the gate is shut and stays so until a person has reopened, however long that takes. Whatever needs a person is said once in the log and once by mail."""
import hashlib,time
from owner_wire import Refused,MEMBERS,canonical,decode
from metadata_retirement import read,save
from supervisor_log import word
from coordinator_rearm import acceptable,before,begin,observer_binding
EVERY=5;HOUR=3600;MOST=3;PATIENCE=900;MAILS_A_DAY=4;MAILS_EVER=16 # the observer keeps 64 events for ever: the room of a failed backup stays free
class SelfOpen:
 def __init__(self,c,now=time.time):self.c=c;self.now=now;self.path=c.root/'self-open.json';self.said=None;self.seen=None;self.missing=None
 def record(self):
  if not self.path.exists():return {'schema':1,'opened':[],'mails':[],'shut':None}
  v=decode(read(self.path,16384))
  if type(v)is not dict or set(v)!={'schema','opened','mails','shut'} or v['schema']!=1 or any(type(v[k])is not list or any(type(t)is not int for t in v[k]) for k in ('opened','mails')) or v['shut']is not None and type(v['shut'])is not int:raise Refused('self open record')
  return v
 def busy(self):
  from scheduled_trigger import alive
  return self.c.normal_active or alive(self.c) or bool(self.c.repair_worker and self.c.repair_worker.is_alive())
 def look(self):
  """One look. Whatever goes wrong here opens nothing."""
  try:
   if self.busy():return 'BUSY'
   result=self.judge()
  except Exception as exc:result='STAYS_SHUT_'+word(exc)
  if result!=self.said:
   self.said=result
   if result not in ('FINE','BUSY','SETTLES','REOPENS'):self.c.tell(result)
  if result.startswith('STAYS_SHUT_') and not self.not_idle():self.mail(result)
  return result
 def not_idle(self):
  """A backup that is under way or failed, or a repair: the observer and the repair commands own that."""
  d=self.c.doc
  return d['phase']!='OPEN' or bool(set(d)-{'schema','run','phase','boots','receipts','barrier','seals','last_success','rearm_identity','schedule'}) or d.get('schedule')is not None or d['seals']!={} or d['barrier']is not None
 def judge(self):
  c=self.c
  if self.not_idle():return 'RUN_NOT_IDLE'
  states={}
  for m in MEMBERS:
   try:states[m]=c.clients[m].call('/status',{'member':m,'boot':'discover'})
   except Refused:pass
  if len(states)<len(MEMBERS):
   self.seen=None;self.missing=self.now() if self.missing is None else self.missing
   return 'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now()-self.missing>PATIENCE else 'WAITS_FOR_AN_OWNER'
  self.missing=None
  if all(v.get('boot')==c.doc['boots'].get(m) and v.get('phase')=='OPEN' and v.get('fenced')is False for m,v in states.items()):
   if c.front.opened:return 'FINE'
   with c.control_lock: # no backup may begin between the last look and the opening
    if self.busy():return 'BUSY'
    if self.not_idle():return 'RUN_NOT_IDLE'
    reason=c.found_open() # it came up before they answered
    if reason is not None:return 'STAYS_SHUT_'+reason
    c.front.open();return 'FOUND_OPEN'
  last=before(c)
  if last is not None and last['phase']!='DONE':return 'STAYS_SHUT_REARM_NOT_DONE'
  for m in MEMBERS:acceptable(c,m,states[m],'ITSELF')
  boots={m:v['boot'] for m,v in states.items()}
  if boots!=self.seen:self.seen=boots;return 'SETTLES' # several may restart one after the other: one reopening for all
  observer_binding(c)
  record=self.record();now=int(self.now());recent=[t for t in record['opened'] if t>now-HOUR]
  number=(last or {}).get('number',0)
  if record['shut']==number or len(recent)>=MOST:
   c.front.close()
   if record['shut']!=number:save(self.path,dict(record,shut=number))
   return 'STAYS_SHUT_TOO_OFTEN'
  with c.control_lock:
   if self.busy():return 'BUSY'
   if self.not_idle():return 'RUN_NOT_IDLE'
   save(self.path,dict(record,opened=[*recent,now])) # counted before it is tried
   begin(c,'ITSELF')
  return 'REOPENS'
 def mail(self,result):
  """One mail for one state, four a day, sixteen ever; the observer keeps it and sends it."""
  c=self.c;now=int(self.now())
  try:
   identity=hashlib.sha256(canonical({'run':c.doc['run'],'boots':self.seen or c.doc['boots'],'word':result})).hexdigest()
   if identity==getattr(self,'mailed',None):return
   record=self.record();mails=record['mails']
   if len(mails)>=MAILS_EVER or len([t for t in mails if t>now-24*HOUR])>=MAILS_A_DAY:self.mailed=identity;return
   c.observer.call('/submit',{'action':'recovery-locked','run':c.doc['run'],'identity':identity})
   self.mailed=identity;save(self.path,dict(record,mails=[*mails,now]))
  except (Refused,OSError,ValueError):pass # asked again at the next look
