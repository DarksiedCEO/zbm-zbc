"""The coordinator opens again by itself, and only after clean stops. It can be taken out as a whole: admin_entrypoint then waits, and a person gives the command reopen.

Every few seconds it asks the five. It acts only if the run is idle, every owner is either open as recorded or came up over a control file that was
left in order, and no backup is known to the observer as under way; the reopening itself (coordinator_rearm.run) asks for all of that again and checks every store.
At most three times an hour: then the gate is shut and stays so until a person has reopened, however long that takes. How it stands goes to the
observer at every change and every minute, and the observer tells a person (standing.py, telling.py)."""
import time
from owner_wire import Refused,MEMBERS,decode
from metadata_retirement import read,save
from supervisor_log import word
from leftover import aside,marked
from given_up import idle,to_end,command,copied,KEYS
from last_good import missing
from standing import Standing
from coordinator_rearm import acceptable,before,begin,observer_binding
from condition import Condition,silent
from scheduled_trigger import refusal
EVERY=5;HOUR=3600;MOST=3;PATIENCE=900
class SelfOpen:
 def __init__(self,c,now=time.time,opens=True):
  self.opens=opens # False: the recovery role looks and tells, and a person opens
  self.condition=Condition(c);self.states={};self.notices=[];self.asked=None;self.late=None;self.c=c;self.now=now;self.path=c.root/'self-open.json';self.said=None;self.seen=None;self.missing=None;self.about=None;self.standing=Standing(c.observer)
 def number(self):return (before(self.c) or {}).get('number',0)
 def record(self):
  """opened: when. shut: after which reopening it was too often. counted, days: how often it opened by itself, day by day."""
  if not self.path.exists():return {'schema':2,'opened':[],'shut':None,'counted':0,'days':[]}
  try:
   v=decode(read(self.path,16384))
   good=type(v)is dict and set(v)=={'schema','opened','shut','counted','days'} and v['schema']==2 and type(v['opened'])is list and all(type(t)is int for t in v['opened']) and (v['shut']is None or type(v['shut'])is int) and type(v['counted'])is int and type(v['days'])is list and all(type(d)is list and len(d)==2 and all(type(x)is int for x in d) for d in v['days'])
  except (Refused,ValueError):good=False
  if not good: # nobody knows how often it opened: a person decides, and that ends it
   aside(self.path);v={'schema':2,'opened':[],'shut':self.number(),'counted':self.number(),'days':[]};save(self.path,v)
  return v
 def busy(self):
  from scheduled_trigger import alive
  return self.c.normal_active or alive(self.c) or bool(self.c.repair_worker and self.c.repair_worker.is_alive())
 def look(self):
  """One look. Whatever goes wrong here opens nothing."""
  try:
   if self.busy():result='BUSY'
   else:self.count();result=self.judge()
  except Exception as exc:result='STAYS_SHUT_'+word(exc)
  if result!=self.said and result!='BUSY':
   self.said=result;end={'command':command(self.c.doc)} if result=='STAYS_SHUT_RUN_NOT_IDLE' and to_end(self.c.doc) else {}
   if result not in ('FINE','SETTLES','REOPENS'):self.c.tell(result,self.about if self.about in MEMBERS else None,**end)
   if result=='FINE' and self.c.last_word not in (None,'OPENED','FOUND_OPEN'):self.c.tell('FOUND_OPEN') # the last line says how it stands
  if result!='BUSY':
   try:self.condition.measure(int(self.now()));self.notices=self.condition.notices(self.states,int(self.now()))
   except Exception:pass # it decides nothing
  if result=='STAYS_SHUT_OBSERVER_NEXT_DUE_NOT_ESTABLISHED':self.asked=None # that backup is what keeps it shut: not only once a minute
  if result in ('FINE','FOUND_OPEN','STAYS_SHUT_OBSERVER_NEXT_DUE_NOT_ESTABLISHED'):self.over()
  try:self.report(result)
  except (Refused,OSError,ValueError):pass # asked again at the next look; the observer notices a silence
  return result
 def over(self):
  """Once a minute: a `started` that reached the observer after its booking had been taken back is a backup that nobody runs, and is ended there."""
  if self.asked is not None and 0<=self.now()-self.asked<60:return
  try:
   with self.c.control_lock: # no booking meanwhile
    if self.busy() or self.c.doc.get('schedule')is not None or not idle(self.c.doc):return
    current=self.c.observer.call('/status',{'kind':'monitor_status'})['current']
    if current is not None and current['phase']in ('BOUND','DISPATCHED'):self.c.observer.call('/submit',{'action':'given-up','due':current['due'],'run':current['run']})
   self.asked=self.now()
  except (Refused,KeyError,TypeError):pass
 def count(self):
  """Every opening by itself, on its day."""
  last=before(self.c);v=self.record()
  if last and last['phase']=='DONE' and last.get('by')=='ITSELF' and last['number']>v['counted']:
   day=int(self.now())//86400;days={d:n for d,n in v['days']};days[day]=days.get(day,0)+1;save(self.path,dict(v,counted=last['number'],days=sorted([d,n] for d,n in days.items())[-3:]))
 def report(self,result):
  c=self.c;now=self.now();shut=result.startswith('STAYS_SHUT_');member=self.about;reason=result.removeprefix('STAYS_SHUT_');busy=result=='BUSY'
  broke=(before(c) or {}).get('broke') if result=='STAYS_SHUT_REARM_NOT_DONE' else None
  if broke:member,reason=broke['member'],broke['reason']
  if result in ('FINE','FOUND_OPEN','RUN_NOT_IDLE') and missing(c.root,c.doc):shut=True;reason='GOOD_LOCATOR_NOT_KNOWN';member=None
  first=['deploy %s again'%(member or 'that service').replace(',',' and ')] if reason.endswith('DEPLOY_IT_AGAIN_FIRST') or reason=='OWNER_DOES_NOT_ANSWER' else ['end the open ssh session of %s or deploy it again'%(member or 'that service')] if reason.startswith('ANOTHER_PROCESS_') else []
  ends=first+([command(c.doc)] if to_end(c.doc) else [])+(['repair reopen'] if result.startswith('STAYS_SHUT_') or not idle(c.doc) else [])
  if reason.endswith('_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST'):ends=['contact the coordinator of this project first. Then the newer volume of %s back, or all six of one moment, or the full recovery'%(member or 'that service')]
  days=[d for d in self.record()['days'] if d[0]<int(now)//86400]
  self.standing.say({'run':c.doc['run'],'kind':'shut' if shut else 'fine' if result in ('FINE','FOUND_OPEN','RUN_NOT_IDLE','HAND_OVER_FINISHED','BOOKING_TAKEN_BACK') else 'way','word':reason[:96],'member':member,
   'command':', then '.join(ends) if ends and not busy else None,'open':bool(c.front.opened),'opened':{'day':days[-1][0],'times':days[-1][1]} if days else None,'notices':self.notices,'refusal':refusal(c)},now)
 def judge(self):
  c=self.c;self.about=None
  states={}
  for m in MEMBERS:
   try:states[m]=c.clients[m].call('/status',{'member':m,'boot':'discover'})
   except Refused:pass
  if len(states)<len(MEMBERS):
   self.about=','.join(m for m in MEMBERS if m not in states);self.seen=None;self.missing=self.now() if self.missing is None else self.missing
   return 'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now()-self.missing>PATIENCE else 'WAITS_FOR_AN_OWNER'
  self.missing=None;self.states=states
  if not idle(c.doc): # a backup or a repair that failed or broke off: the business may be open all the same
   with c.control_lock: # booking and worker are one step under it
    if self.busy():return 'BUSY' # it began meanwhile
    if idle(c.doc):return 'SETTLES' # and is over
    if c.doc['phase']=='RETIRED' and (self.late is None or not 0<=self.now()-self.late<60):
     self.late=self.now()
     try:
      if c.hand_over():return 'HAND_OVER_FINISHED'
     except (Refused,OSError,ValueError,KeyError,TypeError):pass # once a minute again
   shut=[m for m,v in states.items() if v.get('phase')not in ('OPEN','OPEN_REPAIRED') or v.get('in_doubt',True)]
   if not shut and c.doc['phase']=='OPEN' and c.doc['barrier']is None and not copied(c.doc) and not set(c.doc)-KEYS-{'trigger_failure'}:
    c.take_back();return 'BOOKING_TAKEN_BACK' # it began nothing; an answer was lost, or this program was cut off
   self.about=','.join(shut) or None
   return 'RUN_NOT_IDLE' if c.front.opened and not shut else 'STAYS_SHUT_RUN_NOT_IDLE'
  if all(v.get('boot')==c.doc['boots'].get(m) and v.get('phase')=='OPEN' and v.get('fenced')is False for m,v in states.items()):
   if c.front.opened:return 'FINE'
   if not self.opens:return 'STAYS_SHUT_THE_ENTRANCE_IS_SHUT'
   with c.control_lock: # no backup may begin between the last look and the opening
    if self.busy():return 'BUSY'
    if not idle(c.doc):return 'RUN_NOT_IDLE'
    reason=c.found_open() # it came up before they answered
    if reason is not None:return 'STAYS_SHUT_'+reason
    c.front.open();return 'FOUND_OPEN'
  if marked(c.root):return 'STAYS_SHUT_INTERRUPTED_WRITE'
  last=before(c)
  if last is not None and last['phase']!='DONE':return 'STAYS_SHUT_REARM_NOT_DONE'
  if silent(states):self.about=','.join(silent(states));return 'WAITS_FOR_AN_APPLICATION'
  for m in MEMBERS:
   self.about=m;acceptable(c,m,states[m],'ITSELF')
  self.about=None
  if not self.opens:return 'STAYS_SHUT_A_SERVICE_WAS_DEPLOYED_AGAIN'
  boots={m:v['boot'] for m,v in states.items()}
  if boots!=self.seen:self.seen=boots;return 'SETTLES' # several may restart one after the other: one reopening for all
  observer_binding(c)
  with c.control_lock: # counted, judged and begun in one: a reopening that has just ended is no reason to shut
   if self.busy():return 'BUSY'
   if not idle(c.doc):return 'RUN_NOT_IDLE'
   last=before(c);number=(last or {}).get('number',0)
   if c.doc['boots']==boots:return 'SETTLES' # a person was faster
   record=self.record();now=int(self.now());recent=[t for t in record['opened'] if t>now-HOUR]
   if record['shut']==number or len(recent)>=MOST:
    c.front.close()
    if record['shut']!=number:save(self.path,dict(record,shut=number))
    return 'STAYS_SHUT_TOO_OFTEN'
   save(self.path,dict(record,opened=[*recent,now])) # counted before it is tried
   begin(c,'ITSELF')
  return 'REOPENS'
