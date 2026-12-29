"""The coordinator opens again by itself, and only after clean stops. It can be taken out as a whole: admin_entrypoint then waits, and a person gives the command reopen.

Every few seconds it asks the five. It acts only if the run is idle, every owner is either open as recorded or came up over a control file that was
left in order, and no backup is known to the observer as under way; the reopening itself (coordinator_rearm.run) asks for all of that again and checks every store.
At most three times an hour: then the gate is shut and stays so until a person has reopened, however long that takes. How it stands goes to the
observer at every change and every minute, and the observer tells a person (standing.py, telling.py)."""
import time
from owner_wire import Refused,MEMBERS,decode,cause,TALK,speaks,others
from metadata_retirement import read,save
from supervisor_log import say,word
from leftover import aside,marked
from given_up import idle,to_end,command,copied
from could_book import could_book
from schedule_advance import settle
from last_good import load as last_good,missing
from standing import Standing
from coordinator_rearm import ask_all,before,begin,broken,ended,finish,give_up,observer_binding,stands
from condition import Condition,silent,working,unheard,HANGS
from scheduled_trigger import refusal
from under_way import work
import advice,after_recovery,condition,older_volumes
from advice import HELPS,NOT_READY,EARLIER,HEARD
from idle_rearm import FIT
from log_reconcile import ROUTE,OLDER,AGAIN
IS_OLDER=word(Refused(OLDER));WOULD_NOT=word(Refused(AGAIN));DEPLOYED=word(Refused('deployed again since the last reopening broke off'))
from restore_again import EMPTY,UNPROVED,HOLDS,UNCLEAR
NOT_PROVED='THIS_RESTORED_STORE_IS_NOT_PROVED_THE_ROLE_RECOVER_AND_RECOVER_TRIGGER_COME_FIRST'
def over(root):
 from recovery_service import over
 return over(root)
EVERY=5;HOUR=3600;MOST=3;PATIENCE=840 # shorter than the time after which the observer calls a waiting endless (WAY): one mail, about the service
SAYS_LITTLE=('TOO_OFTEN','RUN_NOT_IDLE','OWNER_WAS_NOT_LEFT_IN_ORDER','REARM_NOT_DONE',DEPLOYED) # what a person was refused for since says more
def advised(reason):return reason in HELPS or reason.startswith(('ANOTHER_PROCESS_','THE_LEDGER_IS_TOO_LARGE')) or reason.endswith(('DEPLOY_IT_AGAIN_FIRST','_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST'))
class SelfOpen:
 def __init__(self,c,now=time.time):
  self.condition=c.condition=Condition(c);self.states={};self.notices=[];self.late=None;self.c=c;self.now=now;self.path=c.root/'self-open.json';self.said=None;self.seen=None;self.missing=None;self.silence=None;self.about=None;self.cause={};self.standing=Standing(c.observer);self.down={};self.fails=None;self.parts={};self.older=[];self.where=None;self.where_at=-10**9;self.mute=None;self.torn=None;self.none=None;self.older_of={}
 def number(self):return (before(self.c) or {}).get('number',0)
 def record(self):
  """opened: when. shut: after which reopening it was too often. counted, days: how often it opened by itself, day by day."""
  if not self.path.exists():return {'schema':2,'opened':[],'shut':None,'counted':0,'days':[]}
  try:
   v=decode(read(self.path,16384))
   good=type(v)is dict and set(v)=={'schema','opened','shut','counted','days'} and v['schema']==2 and type(v['opened'])is list and all(type(t)is int for t in v['opened']) and (v['shut']is None or type(v['shut'])is int) and type(v['counted'])is int and type(v['days'])is list and all(type(d)is list and len(d)==2 and all(type(x)is int for x in d) for d in v['days'])
  except (Refused,ValueError):good=False
  except OSError:return {'schema':2,'opened':[],'shut':self.number(),'counted':self.number(),'days':[]} # not to be read at this moment: nothing opens by itself, and all is told as ever
  if not good: # nobody knows how often it opened: a person decides, and that ends it
   aside(self.path);v={'schema':2,'opened':[],'shut':self.number(),'counted':self.number(),'days':[]};save(self.path,v)
  return v
 def busy(self):
  from scheduled_trigger import alive
  return self.c.normal_active or alive(self.c) or bool(self.c.repair_worker and self.c.repair_worker.is_alive())
 def look(self):
  """One look. Whatever goes wrong here opens nothing, and says nothing about shut unless one of the six is."""
  try:
   if self.c.doc['phase']=='PUBLISHING' and self.c.front.opened and not self.busy():
    try:self.c.last_word_of_it()
    except (OSError,Refused):pass # asked again; until then no backup begins
   if self.busy():result='BUSY';self.fallen()
   else:self.down={};self.count();result=self.judge()
  except Exception as exc:self.why=word(exc);result=('NO_BACKUP_CAN_BEGIN_' if self.all_open() else 'STAYS_SHUT_')+self.why
  self.said=result
  if result!='BUSY':
   # The last line of the log says how it stands, whoever wrote the one before.
   says='FOUND_OPEN' if result=='FINE' else result
   names=(','.join(self.doubt()) if result.startswith('STAYS_SHUT_') else '') or self.about # all of them, and the line is written anew when they change
   if result=='FINE' or not names or not set(names.split(','))<=set(MEMBERS):names=None
   if result not in ('SETTLES','REOPENS') and (self.c.last_word,self.c.last_about)!=(says,names) and not (result=='FINE' and self.c.last_word in ('OPENED','FOUND_OPEN')):
    broke=broken(before(self.c),self.states) if says=='STAYS_SHUT_REARM_NOT_DONE' else None
    self.c.tell(says,names,**({'broke':broke['reason'],'at':broke['member'],**({'then':NOT_READY%{'who':broke['member']}} if broke['reason']=='NATIVE_CHILD_NOT_READY' and broke['member']in ROUTE else {})} if broke else {}),**(self.cause if result!='FINE' else {}),**({'command':command(self.c.doc)} if to_end(self.c.doc) else {}))
   self.beside(int(self.now()))
  try:self.report(result)
  except (Refused,OSError,ValueError):pass # asked again at the next look; the observer notices a silence
  return result
 def beside(self,now):
  """What is told although it decides nothing. Each of these looks by itself; one that breaks off keeps no other from being told, and is told itself."""
  broke=False;parts=self.parts
  for name,look in (('watch',lambda:after_recovery.watch(self.c,now)),('condition',lambda:self.condition.measure(now) or self.condition.notices(self.states,now)),('log ends',lambda:self.remembers(self.states,now)),('names',lambda:self.names()),('older',lambda:older_volumes.notices(self.older)),('recovery',lambda:after_recovery.notices(self.c,self.states,now))):
   try:parts[name]=look() or []
   except Exception:broke=True # what it said last stands until it speaks again
  self.fails=(now if self.fails is None else self.fails) if broke else None
  self.notices=[n for name in ('condition','log ends','older','recovery') for n in parts.get(name,[])]+([{'word':'THE_DAILY_LOOK_FAILS','member':'coordinator','what':None,'used':0,'limit':0}] if broke and not 0<=now-self.fails<HANGS else [])
 def remembers(self,states,now):
  """One copy of the memory that cannot be read is told once: a line in the log, and a mail, for which it stands an hour even if it is written anew at this very look."""
  bad=condition.torn(self.c.root);none=bool(condition.ends(self.c.root)[1])
  if none and not self.none:say('coordinator',reason=condition.BOTH)
  self.none=now if none else None if self.none and not 0<=now-self.none<HOUR else self.none
  if bad and not self.torn:say('coordinator',reason=condition.TORN,file=bad[0]) # not the word of the state: that stays what it is
  if bad:self.torn=now
  elif self.torn and not 0<=now-self.torn<HOUR:self.torn=None
  behind=condition.remember(self.c.root,states,agreed=lambda:not any(older_volumes.agree(self.c,states).values()))
  return [{'word':'IT_IS_OPEN_ON_AN_OLDER_VOLUME','member':m,'what':None,'used':0,'limit':0} for m in behind]+([{'word':condition.TORN,'member':'coordinator','what':None,'used':0,'limit':0}] if self.torn else [])+([{'word':condition.BOTH,'member':'coordinator','what':None,'used':0,'limit':0}] if self.none and all(v.get('phase')=='OPEN' for v in states.values()) else []) # while something is shut there is another way, and only that one is told (older_volumes.way_lost)
 def waits_for_a_word(self):
  """An answer that got lost is asked for again at the next look. Told as long as none comes."""
  self.mute=self.now() if self.mute is None else self.mute
  return 'STAYS_SHUT_'+word(Refused(older_volumes.SILENT)) if self.now()-self.mute>PATIENCE else 'WAITS_FOR_A_VOLUME_TO_BE_COMPARED'
 def names(self):
  """A list of held invoices at Finance that is not that of the last comparison is replaced."""
  finance=self.states.get('finance')or{}
  if 'held_invoices'in finance and finance.get('phase')=='OPEN' and over(self.c.root) and not after_recovery.under_way(self.c):after_recovery.names_stand(self.c,finance['held_invoices'] or {});after_recovery.look_again(self.c);after_recovery.somebody_asked(self.c,finance['held_invoices'] or {})
 def fallen(self):
  """A service that has been away or shut for a minute although the work that is under way leaves all five open."""
  self.about=None;w=work(self.c);states={}
  if w is not None and w[0]not in ('BACKUP_WAITS','BACKUP_COPIES','REPAIR_OF_A_COPY'):self.down={};return
  for m in MEMBERS:
   try:v=states[m]=self.c.clients[m].call('/status',{'member':m,'boot':'discover'});well=v.get('phase')=='OPEN' and not v.get('in_doubt',True)
   except Refused:well=False
   if well:self.down.pop(m,None)
   else:self.down.setdefault(m,self.now())
  try:self.remembers(states,int(self.now())) # they are open and write, for hours
  except (Refused,OSError):pass # the next look does it
  if w is None:self.down={};return
  self.about=','.join(m for m in MEMBERS if m in self.down and self.now()-self.down[m]>=60) or None
 def doubt(self):return [m for m in MEMBERS if m in self.states and self.states[m].get('in_doubt',True)]
 def all_open(self):
  return self.c.front.opened and len(self.states)==len(MEMBERS) and all(v.get('phase')=='OPEN' and not v.get('in_doubt',True) for v in self.states.values())
 def count(self):
  """Every opening by itself, on its day."""
  last=before(self.c);v=self.record()
  if last and last['phase']=='DONE' and last.get('by')=='ITSELF' and last['number']>v['counted']:
   day=int(self.now())//86400;days={d:n for d,n in v['days']};days[day]=days.get(day,0)+1;save(self.path,dict(v,counted=last['number'],days=sorted([d,n] for d,n in days.items())[-3:]))
 def report(self,result):
  c=self.c;now=self.now();member=self.about;kind,reason='way',result;under=work(c) if result=='BUSY' else None
  if under:reason=under[0]
  quiet=c.silences.told() if under and not c.front.opened else None
  for start,k in (('STAYS_SHUT_','shut'),('NO_BACKUP_CAN_BEGIN_','blocked')):
   if result.startswith(start):kind,reason=k,result.removeprefix(start)
  if result=='FINE':kind='fine'
  if quiet is not None:kind,member,reason,under='shut',quiet or None,'NO_ANSWER_FOR_15_MINUTES_WHILE_'+under[0],None # told, and it goes on
  if quiet is not None and (reason,member)!=self.silence:c.tell(reason,member)
  self.silence=(reason,member) if quiet is not None else None
  said=getattr(c,'why_shut',None) if kind=='shut' and reason in SAYS_LITTLE else None
  if said and advised(said['reason']) and self.still(said):member,reason=said['member'],said['reason'] # why the last one was refused, if no repetition ends that
  broke=broken(before(c),self.states) if reason=='REARM_NOT_DONE' else None
  if broke:member,reason=broke['member'],broke['reason']
  doubt=self.doubt() if result!='BUSY' else []
  if kind=='shut' and doubt and reason!=IS_OLDER:member=','.join(doubt) # every one of them has to be deployed again, and they are named at once
  if kind=='fine' and missing(c.root,c.doc):kind='shut';reason='GOOD_LOCATOR_NOT_KNOWN';member=None
  if quiet is not None:ends=[HEARD]
  elif reason.endswith('PROGRAMS_OF_DIFFERENT_VERSIONS'): # in the middle of a release, or after a half one
   talks={'coordinator':TALK,**{m:speaks(v) for m,v in self.states.items()}};ends=[advice.SAME_COMMIT%{'who':' and '.join(m for m,n in talks.items() if n<max(talks.values()))}]
  elif reason.startswith('THE_LEDGER_IS_TOO_LARGE'):ends=[advice.LARGE_LEDGER]
  elif reason==NOT_PROVED and over(c.root):ends=[EARLIER%{'who':member or 'that service'}]
  elif reason=='NATIVE_CHILD_NOT_READY' and member in ROUTE:ends=[NOT_READY%{'who':member}]
  elif reason==word(Refused(older_volumes.UNREADABLE)):ends=[older_volumes.way_lost(c,member or 'that service')]
  elif reason in HELPS:ends=[older_volumes.way_out(c,member or 'that service') if reason==IS_OLDER else HELPS[reason]%{'who':member or 'that service'}]
  elif reason==word(Refused(FIT)) and c.doc.get('phase')=='INITIALIZING':ends=[advice.NEW_COORDINATOR] # its own volume is a new one, and the five have worked before
  elif reason.endswith('_CONTACT_THE_COORDINATOR_OF_THIS_PROJECT_FIRST'):ends=[advice.VOLUMES%{'who':member or 'that service'}]
  elif kind in ('shut','blocked') and reason!='GOOD_LOCATOR_NOT_KNOWN':
   ends=[advice.AGAIN%{'who':(member or 'that service').replace(',',' and ')}] if reason.endswith('DEPLOY_IT_AGAIN_FIRST') or reason in ('OWNER_DOES_NOT_ANSWER','THE_SERVICE_IS_IN_DOUBT','ITS_TIMETABLE_DOES_NOT_ANSWER','ITS_SCHEDULED_WORK_IS_UNDER_WAY') or kind=='shut' and doubt else [advice.SESSION%{'who':member or 'that service'}] if reason.startswith('ANOTHER_PROCESS_') else []
   ends+=([command(c.doc)] if to_end(c.doc) else [])+[advice.REOPEN]
  elif reason in ('WAITS_FOR_AN_APPLICATION','WAITS_FOR_AN_OWNER','WAITS_FOR_A_VOLUME_TO_BE_COMPARED'):ends=[advice.AGAIN_AND_REOPEN%{'who':(member or 'that service').replace(',',' and ')}]
  else:ends=[]
  self.says_where(now);days=[d for d in self.record()['days'] if d[0]<int(now)//86400]
  self.standing.say({'run':c.doc['run'],'limit':under[1] if under else None,'kind':kind,'word':reason[:96],'member':member,'command':', then '.join(ends) or None,'open':bool(c.front.opened),
   'opened':{'day':days[-1][0],'times':days[-1][1]} if days else None,'notices':self.notices,'refusal':refusal(c)},now)
 def says_where(self,now):
  """The place of the last good backup, once for each and once after each start; the observer sends it by mail. An older observer does not know the question: then it is tried again in an hour."""
  good=last_good(self.c.root)
  if good is None or good['locator']==self.where or 0<=now-self.where_at<3600:return
  rows=[(100*u//max(1,l),m,what,u,l) for m,v in self.condition.sizes.items() if m in MEMBERS for what,(u,l) in v.items() if what in('bytes','files') and l>0]
  self.where_at=now
  try:
   if self.c.observer.call('/submit',{'action':'last-good','good':{'made':good['made'],'locator':good['locator'],'full':list(max(rows)[1:]) if rows else None}})=={'heard':True}:self.where=good['locator']
  except (Refused,AttributeError):pass
 def still(self,said):
  """Is the reason of the last refusal one of now? A service that was deployed since has another one, or none; one that would not start again is asked again. It may name several, or none: then it is as old as the first of all that was deployed since."""
  then=getattr(self.c,'asked',{});names=said['member'].split(',') if said['member'] else None
  if names is None:return all(v.get('boot')==then.get(m) for m,v in self.states.items())
  return any(self.stands(m,said['reason'],then.get(m)) for m in names)
 def stands(self,m,reason,boot):
  state=self.states.get(m)
  if state is not None and reason==WOULD_NOT and state.get('phase')=='OPEN':
   known=self.condition.known.get(m)
   if known and known['at']>=getattr(self.c,'asked_at',0) and known['boot']==state.get('boot'):return known['again']is not None
   self.condition.good.pop(m,None) # the next look asks
  return stands(m,reason,boot,self.states)
 def mend(self,view):
  """What the last backup or its booking left, and what may be ended without a person: every step can be asked again. The word of what was done, or None."""
  c=self.c;d=c.doc;waits=view['current'] is not None and view['current']['phase']in ('BOUND','DISPATCHED','FAILED')
  try:
   if d['phase']=='RETIRED':
    if self.late is not None and 0<=self.now()-self.late<30:return None # it asks all five
    self.late=self.now();return 'HAND_OVER_FINISHED' if c.hand_over() else None
   if copied(d) or d['phase']!='OPEN' or d['barrier']is not None:return None
   if set(d)&{'schedule','trigger_failure'}:c.take_back();return 'BOOKING_TAKEN_BACK' # it began nothing; an answer was lost, or this program was cut off
   if not idle(d):return None
   settle(c)
   if waits:give_up(c);return 'BOOKING_TAKEN_BACK' # its booking was taken back before: nobody runs it
  except (Refused,OSError,ValueError,KeyError,TypeError):pass # asked again
  return None
 def judge(self):
  c=self.c;self.about=None;self.cause={};self.states=states={};seen=c.doc;empty={}
  for m in MEMBERS:
   try:states[m]=c.clients[m].call('/status',{'member':m,'boot':'discover'})
   except Refused as exc:
    self.cause=cause(exc)
    if str(exc)in (HOLDS,UNCLEAR,EMPTY,UNPROVED):empty[m]=str(exc) # what it has seen on its volume
  c.restores={m:no for m,no in empty.items() if no in (EMPTY,UNPROVED)}
  if empty: # first what ends without a recovery
   no=next(x for x in (HOLDS,UNCLEAR,EMPTY,UNPROVED) if x in empty.values());self.about=','.join(m for m,x in empty.items() if x==no or no==EMPTY);self.cause={};self.seen=None;return 'STAYS_SHUT_'+word(Refused(no))
  if len(states)<len(MEMBERS):
   self.about=','.join(m for m in MEMBERS if m not in states);self.seen=None;self.missing=self.now() if self.missing is None else self.missing
   return 'STAYS_SHUT_OWNER_DOES_NOT_ANSWER' if self.now()-self.missing>PATIENCE else 'WAITS_FOR_AN_OWNER'
  self.missing=None;self.older=[r for r in self.older if states[r['member']].get('boot')==self.older_of.get(r['member']) and states[r['member']].get('phase')!='OPEN'] # another volume, or open: it is asked anew
  with c.control_lock: # booking and worker are one step under it; nothing begins while this is judged
   if self.busy():return 'BUSY'
   if c.doc is not seen:return 'SETTLES' # something ended while they were asked: old answers are not measured against a new run.json
   finish(c,states);view=c.observer.call('/status',{'kind':'monitor_status'});c.next_due=view['monitoring']['expected_due'];why=could_book(c,states,view)
   if why is None:self.mute=None;self.older=[];return 'FINE'
   done=self.mend(view)
   if done:return done
   if self.all_open() and all(v['boot']==c.doc['boots'].get(m) for m,v in states.items()):self.about=why[1];return 'NO_BACKUP_CAN_BEGIN_'+why[0]
   if not idle(c.doc):
    self.about=','.join(m for m,v in states.items() if v.get('phase')!='OPEN' or v.get('in_doubt',True)) or None;return 'STAYS_SHUT_RUN_NOT_IDLE'
   if all(v.get('boot')==c.doc['boots'].get(m) and v.get('phase')=='OPEN' and v.get('fenced')is False for m,v in states.items()): # only the entrance is shut: it came up before they answered
    reason=c.found_open()
    if reason is not None:return 'STAYS_SHUT_'+reason
    c.front.open();return 'FOUND_OPEN'
  if marked(c.root):return 'STAYS_SHUT_INTERRUPTED_WRITE'
  last=before(c)
  old,quiet,lost=older_volumes.lacking(c,states);self.older=old;self.older_of={m:v.get('boot') for m,v in states.items()}
  if old:self.about=','.join(r['member'] for r in old);return 'STAYS_SHUT_'+IS_OLDER # asked of the volume as it is now, whatever was tried before
  if lost:self.about=','.join(lost);return 'STAYS_SHUT_'+word(Refused(older_volumes.UNREADABLE))
  if quiet:self.about=','.join(quiet);return self.waits_for_a_word()
  if not ended(c,last):
   if not last.get('broke') or broken(last,states):return 'STAYS_SHUT_REARM_NOT_DONE'
   try:ask_all(c,states,'PERSON') # what a person's reopening would be refused for at this moment
   finally:self.about=c.about
   self.about=last['broke']['member'];return 'STAYS_SHUT_'+DEPLOYED # not by itself: nobody left the five in order, and it was a person who began it
  if others(states) and not self.doubt():self.about=','.join(others(states));return 'WAITS_PROGRAMS_OF_DIFFERENT_VERSIONS' # the last deployment of a release ends it
  wait=silent(states)or working(states)or unheard(states)
  if wait:self.about=','.join(wait);return 'WAITS_FOR_AN_APPLICATION'
  try:ask_all(c,states,'ITSELF')
  except Refused as exc:
   if str(exc)==older_volumes.SILENT:self.about=c.about;return self.waits_for_a_word()
   raise
  finally:self.about=c.about
  self.mute=None
  boots={m:v['boot'] for m,v in states.items()}
  if boots!=self.seen:self.seen=boots;return 'SETTLES' # several may restart one after the other: one reopening for all
  observer_binding(c,'ITSELF')
  with c.control_lock: # counted, judged and begun in one: a reopening that has just ended is no reason to shut
   if self.busy():return 'BUSY'
   if not idle(c.doc):return 'STAYS_SHUT_RUN_NOT_IDLE'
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
