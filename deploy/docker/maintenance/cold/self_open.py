"""The coordinator opens again by itself, and only after clean stops. It can be taken out as a whole: admin_entrypoint then waits, and a person gives the command reopen.

Every few seconds it asks the five. It acts only if the run is idle, every owner is either open as recorded or came up over a control file that was
left in order, and no backup is known to the observer as under way; the reopening itself (coordinator_rearm.run) asks for all of that again and checks every store.
At most three times an hour: then the gate is shut and stays so until a person has reopened, however long that takes. Whatever needs a person is said once in the log and once by mail."""
import hashlib,time
from owner_wire import Refused,MEMBERS,canonical,decode
from metadata_retirement import read,save
from supervisor_log import word
from leftover import aside,marked
from given_up import idle,to_end,command
from coordinator_rearm import acceptable,before,begin,observer_binding
EVERY=5;HOUR=3600;MOST=3;PATIENCE=900;MAILS_A_DAY=4
class SelfOpen:
 def __init__(self,c,now=time.time):self.c=c;self.now=now;self.path=c.root/'self-open.json';self.said=None;self.seen=None;self.missing=None;self.about=None
 def number(self):return (before(self.c) or {}).get('number',0)
 def record(self):
  """opened, mails: when. shut: after which reopening it was too often. situation: what a person was told, or has to be told."""
  if not self.path.exists():return {'schema':1,'opened':[],'mails':[],'shut':None,'situation':None}
  try:
   v=decode(read(self.path,16384));s=v['situation'] if type(v)is dict else None
   good=type(v)is dict and set(v)=={'schema','opened','mails','shut','situation'} and v['schema']==1 and all(type(v[k])is list and all(type(t)is int for t in v[k]) for k in ('opened','mails')) and (v['shut']is None or type(v['shut'])is int) and (s is None or type(s)is dict and set(s)=={'key','since','sent'})
  except (Refused,KeyError,ValueError):good=False
  if not good: # nobody knows how often it opened: a person decides, and that ends it
   aside(self.path);v={'schema':1,'opened':[],'mails':[],'shut':self.number(),'situation':None};save(self.path,v)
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
   self.said=result;end={'command':command(self.c.doc)} if result=='STAYS_SHUT_RUN_NOT_IDLE' and to_end(self.c.doc) else {}
   if result not in ('FINE','BUSY','SETTLES','REOPENS'):self.c.tell(result,self.about,**end)
  if result.startswith('STAYS_SHUT_'):self.mail(result)
  elif result=='FINE':self.over()
  return result
 def judge(self):
  c=self.c;self.about=None
  states={}
  for m in MEMBERS:
   try:states[m]=c.clients[m].call('/status',{'member':m,'boot':'discover'})
   except Refused:pass
  if len(states)<len(MEMBERS):
   self.seen=None;self.missing=self.now() if self.missing is None else self.missing
   return 'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now()-self.missing>PATIENCE else 'WAITS_FOR_AN_OWNER'
  self.missing=None
  if not idle(c.doc): # a backup or a repair that failed or broke off: the business may be open all the same
   if self.busy():return 'BUSY' # it began meanwhile
   return 'RUN_NOT_IDLE' if c.front.opened and all(v.get('phase')in ('OPEN','OPEN_REPAIRED') and not v.get('in_doubt',True) for v in states.values()) else 'STAYS_SHUT_RUN_NOT_IDLE'
  if all(v.get('boot')==c.doc['boots'].get(m) and v.get('phase')=='OPEN' and v.get('fenced')is False for m,v in states.items()):
   if c.front.opened:return 'FINE'
   with c.control_lock: # no backup may begin between the last look and the opening
    if self.busy():return 'BUSY'
    if not idle(c.doc):return 'RUN_NOT_IDLE'
    reason=c.found_open() # it came up before they answered
    if reason is not None:return 'STAYS_SHUT_'+reason
    c.front.open();return 'FOUND_OPEN'
  if marked(c.root):return 'STAYS_SHUT_INTERRUPTED_WRITE'
  last=before(c)
  if last is not None and last['phase']!='DONE':return 'STAYS_SHUT_REARM_NOT_DONE'
  for m in MEMBERS:
   self.about=m;acceptable(c,m,states[m],'ITSELF')
  self.about=None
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
   if not idle(c.doc):return 'RUN_NOT_IDLE'
   save(self.path,dict(record,opened=[*recent,now])) # counted before it is tried
   begin(c,'ITSELF')
  return 'REOPENS'
 def mail(self,result):
  """One mail for one situation, however often this program starts; four a day. What was not taken, or was one too many, is asked again at the next look."""
  c=self.c;now=int(self.now())
  try:
   record=self.record();key=hashlib.sha256(canonical({'run':c.doc['run'],'number':self.number(),'word':result})).hexdigest();s=record['situation']
   if s is None or s['key']!=key:s={'key':key,'since':now,'sent':False};record=dict(record,situation=s);save(self.path,record)
   recent=[t for t in record['mails'] if t>now-24*HOUR]
   if s['sent'] or len(recent)>=MAILS_A_DAY:return
   broke=(before(c) or {}).get('broke') if result=='STAYS_SHUT_REARM_NOT_DONE' else None
   who=broke or {'member':self.about,'reason':result.removeprefix('STAYS_SHUT_')}
   c.observer.call('/submit',{'action':'recovery-locked','run':c.doc['run'],'member':who['member'],'word':who['reason'][:60],'identity':hashlib.sha256(canonical({'key':key,'since':s['since']})).hexdigest()})
   save(self.path,dict(record,mails=[*recent,now],situation=dict(s,sent=True)))
  except (Refused,OSError,ValueError):pass
 def over(self):
  """All five are open: the next trouble is a new one."""
  try:
   record=self.record()
   if record['situation']is not None:save(self.path,dict(record,situation=None))
  except (Refused,OSError,ValueError):pass
