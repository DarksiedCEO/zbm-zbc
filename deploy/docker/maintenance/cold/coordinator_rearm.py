"""One reopening of all five, by a person or by itself: closed, locked, bound, started, verified, published together. It can be repeated after any interruption."""
import copy,time,threading
from owner_wire import Refused,MEMBERS,decode,lost,cause,TALK,DIFFERENT,others,again as asked_again
from metadata_retirement import read,save,sync
from idle_rearm import FIT,floor,intent,of
from supervisor_log import word
from leftover import aside,mark,marked,settled
from given_up import successes,put_aside,to_end,FIRST,command as end_command
from scheduled_trigger import alive,let_end
from under_way import STAGE,APPLICATION,says
from restore_again import UNPROVED
from condition import SILENT,WORKING,TIMETABLE,working
import older_volumes
from log_reconcile import OLDER,AGAIN,BEHIND
WOULD_NOT=word(Refused(AGAIN))

def load(c):return decode(read(c.root/'idle-rearm.json'))
def permit(c,b):
 if set(b)!={'kind','member','boot','identity'}:raise Refused('rearm permit schema')
 v=load(c)
 if v['identity']!=b['identity'] or v['boots'].get(b['member'])!=b['boot'] or v['phase'] not in ('PREPARED','LOCKED','VERIFIED'):raise Refused('rearm permit unavailable')
 return v

SILENCE='all are opened, but one has not said so yet'
class Silence(Refused):
 """Nobody said no. It is no reason to shut what is open."""
def call(c,m,action,v):
 c.about=m;body={'member':m,'boot':v['boots'][m],'identity':v['identity'],'action':action}
 try:c.clients[m].call('/rearm',body)
 except Refused as exc:
  if not lost(exc):raise # it said no, and began nothing
 end=time.monotonic()+STAGE;again=time.monotonic()+5
 while time.monotonic()<end:
  if time.monotonic()>again: # it may never have heard of it; one that did only says how far it is
   again=time.monotonic()+5
   try:c.clients[m].call('/rearm',body)
   except Refused:pass
  try:state=c.clients[m].call('/rearm-status',body)
  except Refused:
   time.sleep(.1);continue # a question without an answer moves nothing
  if state.get('identity')!=v['identity'] or state.get('boot')!=v['boots'][m]:raise Refused('owner rearm status changed')
  record=state.get('actions',{}).get(action)
  if record:
   if record['phase']=='DONE':return record['result']
   if record['phase']!='PENDING':
    exc=Refused('owner rearm unknown; restore required');exc.owner_says=record.get('reason');raise exc
  time.sleep(.05)
 raise Silence('owner rearm deadline; restore required')

def ended(c,last):
 """The last reopening is over. VERIFIED with the number of run.json: all was written before the first publication, only its last word is missing (finish)."""
 return last is None or last['phase']=='DONE' or last['phase']=='VERIFIED' and last['number']==of(c.doc)
def put_back(c):
 """The file of the reopening before, after one that was refused before anybody was shut."""
 if getattr(c,'kept',None)is None:return
 path=c.root/'idle-rearm.json';last=c.kept[0]
 if last is None:path.unlink(missing_ok=True);sync(c.root)
 else:save(path,last)
 c.kept=None
def finish(c,states):
 """Its last word, as soon as all five say that they are open. Asked by every look."""
 put_back(c);last=before(c)
 if last is None or last['phase']=='DONE' or not ended(c,last):return
 if all(m in states and states[m].get('boot')==last['boots'][m] and states[m].get('phase')=='OPEN' and not states[m].get('in_doubt',True) for m in MEMBERS):
  save(c.root/'idle-rearm.json',dict(last,phase='DONE'))
  if last['by']=='PERSON':settled(c.root)

def before(c):
 """The rearm of last time, or None: one file, written over by the next one."""
 path=c.root/'idle-rearm.json'
 if not path.exists():return None
 try:
  v=load(c)
  if type(v)is dict and type(v.get('phase'))is str and type(v.get('number',0))is int:return v
 except (Refused,ValueError):pass
 mark(c.root);aside(path,c.root);return None # nobody can read it: kept beside, and a doubt that only a person's reopen ends

def acceptable(c,m,state,by):
 """What an owner says before anything is touched. in_doubt is what its supervisor knows itself: then it has to be deployed again first, and a person looks."""
 if state.get('member')!=m:raise Refused('owner not idle retired')
 if state.get('run')not in (None,c.doc['run']) or state.get('last_success')not in (successes(c.doc)[0] if by=='PERSON' else [c.doc.get('last_success')]):raise Refused(FIT)
 says=state.get('application')or{}
 if says.get('bad'):raise Refused('application says its store is damaged; deploy it again first')
 if says.get('silent',0)>=SILENT:raise Refused('application does not answer; deploy it again first')
 if says.get('unheard',0)>=SILENT:raise Refused(TIMETABLE)
 same=state['boot']==c.doc['boots'].get(m);phase=state.get('phase')
 if by=='ITSELF' and not (same and phase=='OPEN' and type(state.get('child_pid'))is int or not same and phase=='RECOVERY_REQUIRED' and state.get('left_in_order')is True):raise Refused('owner was not left in order')

UNRESOLVED=('BOUND','DISPATCHED','FAILED')
def observer_binding(c,by):
 observed=asked_again(lambda:c.observer.call('/status',{'kind':'monitor_status'}));current=observed.get('current');monitor=observed.get('monitoring',{})
 if monitor.get('state')!='ARMED' or type(monitor.get('expected_due'))is not int:raise Refused('observer next due not established')
 if by=='PERSON':return observed # what it still waits for is given up; a new observer that knows nothing is as good
 if current is not None and current.get('phase')in UNRESOLVED:raise Refused('observer next due not established')
 if current is not None and current.get('phase')=='GIVEN_UP':return observed
 if not c.doc.get('last_success'): # before a first backup: armed, and none was begun
  if current is not None:raise Refused('observer next due not established')
  return observed
 if current is None: # a new observer that knows of no backup: a person has opened with it once, that is enough
  last=before(c)
  if last and last['phase']=='DONE' and last.get('by')in ('PERSON','ITSELF') and last['observer'].get('current')is None:return observed
 good=c.doc.get('last_success',{})
 if type(current)is not dict or current.get('phase') not in ('COMPLETE','REPAIRED_COMPLETE') or current.get('run')!=good.get('run') or monitor['expected_due']==current.get('due',monitor['expected_due']):raise Refused('observer next due not established')
 proof=current.get('completion',{})
 if any(proof.get(k)!=good.get(k) for k in ('run','catalog_sha256','catalog_snapshot')):raise Refused('observer last good mismatch')
 return observed
def give_up(c):
 """Whatever backup the observer still waits for is over, and it says so by mail. No backup runs here: this coordinator does them all, and it is not busy."""
 current=c.observer.call('/status',{'kind':'monitor_status'})['current']
 if current is not None and current.get('phase')in UNRESOLVED:c.observer.call('/submit',{'action':'given-up','due':current['due'],'run':current['run']})

def broken(last,states):
 """Why the last reopening broke off, as long as that can still be so: what a service said is over when it was deployed again. One that would not start again was open when it said so; it still would not, unless a list is named now, and a try would shut the other four."""
 broke=(last or {}).get('broke');m=(broke or {}).get('member')
 return broke if broke and stands(m,broke['reason'],last['boots'].get(m),states) else None
def stands(m,reason,boot,states):
 state=states.get(m)
 return state is None or state.get('boot')==boot or reason==WOULD_NOT and not state.get('names_a_list')
def ask_all(c,states,by):
 """What can be said from the six control files and the five answers alone: first which volume is older, then each service. c.about names the service."""
 c.about=None
 new=[m for m in MEMBERS if states[m].get('unproved')]
 if new:c.about=','.join(new);raise Refused(UNPROVED)
 try:floor(c.doc,before(c),{m:of(v) for m,v in states.items()},by)
 except Refused as exc:c.about=getattr(exc,'member',None);raise
 old,silent,lost=older_volumes.lacking(c,states);c.older=old or None # whoever gives the command, and whether the others are open: nothing is started, and nobody is shut for it
 for who,no in (([v['member'] for v in old],OLDER),(lost,older_volumes.UNREADABLE),(silent,older_volumes.SILENT)):
  if who:c.about=','.join(who);raise Refused(no)
 if any(v.get('phase')!='OPEN' for v in states.values()):
  now=older_volumes.agree(c,states)
  if now['silent']:c.about=','.join(now['silent']);raise Refused(older_volumes.SILENT)
  if now['ahead']:c.about='ledger';c.older=[{'member':'ledger','missing_at_least':'unknown','held_by':now['ahead']}];raise Refused(OLDER)
  if now['older']:c.about=','.join(m for m,_ in now['older']);c.older=[{'member':m,'missing_at_least':n,'held_by':['ledger']} for m,n in now['older']];raise Refused(OLDER)
  if now['behind']:c.about=now['behind'][0];raise Refused(BEHIND)
 doubt=[m for m in MEMBERS if states[m].get('in_doubt',True)]
 if doubt:c.about=','.join(doubt);raise Refused('owner fenced; deploy it again first') # all of them at once
 if others(states):c.about=','.join(others(states));raise Refused(DIFFERENT)
 for m in MEMBERS:c.about=m;acceptable(c,m,states[m],by)
 c.about=None
def run(c,by):
 """by: PERSON (the command reopen) or ITSELF. It may be repeated, whatever became of the last one."""
 from coordinator import START,STOP
 from schedule_advance import settle
 from incident_archive import control_capacity
 put_back(c);path=c.root/'idle-rearm.json';last=before(c);settle(c)
 if by=='ITSELF' and not ended(c,last):raise Refused('existing rearm; restore fallback required')
 if by=='ITSELF' and marked(c.root):raise Refused('interrupted write')
 end=time.monotonic()+APPLICATION
 while True:
  states={}
  for m in MEMBERS:c.about=m;states[m]=asked_again(lambda:c.clients[m].call('/status',{'member':m,'boot':'discover'}))
  if not working(states):break
  c.about=working(states)[0] # a person waits for its end; by itself it is not even begun (self_open.py)
  if by!='PERSON' or time.monotonic()>end:raise Refused(WORKING)
  time.sleep(2)
 c.asked={m:v['boot'] for m,v in states.items()};c.asked_at=time.time();ask_all(c,states,by);v=intent(c.doc,last,states,by,time.time());boots=v['boots'];v['observer']=observer_binding(c,by);control_capacity(c.root)
 v['phase']='PREPARED'
 # Whatever can be known before is asked before: a reopening that is refused shuts nobody and is as if it had not been.
 try:
  save(path,v)
  for m in MEMBERS:
   c.about=m
   if asked_again(lambda:c.clients[m].call('/rearm-check',{'member':m,'boot':boots[m],'identity':v['identity'],'action':'close','talk':TALK}))!={'member':m,'boot':boots[m],'ready':True}:raise Refused('owner uncertain')
  c.about=None
  if by=='PERSON':give_up(c)
 except BaseException:
  c.kept=(last,)
  try:put_back(c)
  except (Refused,OSError):pass # the next look does it, and says so as long as it cannot
  raise
 c.front.close();published=False
 try:
  for m in MEMBERS:call(c,m,'close',v)
  locks={m:call(c,m,'lock',v) for m in STOP}
  v=dict(v,phase='LOCKED',locks=locks);save(path,v)
  for m in MEMBERS:call(c,m,'bind',v)
  for m in START:call(c,m,'start',v)
  verified={m:call(c,m,'verify',v) for m in MEMBERS}
  v=dict(v,phase='VERIFIED',verified=verified);save(path,v)
  # Everything is written before the first of them opens. After that only a clear no of a service shuts; the look asks the rest, and writes the last word (finish).
  old=copy.deepcopy(c.doc)
  save(c.root/'run-before-rearm.json',old) # one of them, written over
  if v['next_run']!=old['run']:put_aside(c.root,good=v['last_success'])
  new={'schema':1,'run':v['next_run'],'phase':'OPEN','boots':boots,'receipts':{},'barrier':None,'seals':{},'number':v['number']}
  if v['last_success']:new['last_success']=v['last_success']
  c.counts={};c.save(new);c.catalog.proof=None;c.completion.published=None;published=True;silent=None
  for m in MEMBERS:
   try:call(c,m,'publish',v)
   except Silence:silent=silent or m
  c.about=silent;c.front.open()
 except BaseException as exc:
  c.front.close();v=dict(v,phase='UNKNOWN',broke={'member':c.about,'reason':getattr(exc,'owner_says',None)or word(exc)},fallback='reopen')
  try:save(path,v)
  except (Refused,OSError):pass # it says how far it came, and that is not its end
  # Fail closed across direct per-owner fronts, too. No guessed stop/adoption.
  # Before the publications none of them is open: then only an owner that
  # failed is fenced, and a person can reopen without deploying all five.
  for m in MEMBERS if published else ():
   try:c.clients[m].call('/rearm-close',{'member':m,'boot':boots[m],'identity':v['identity']})
   except BaseException:pass
  raise
 if silent:raise Silence(SILENCE)
 v=dict(v,phase='DONE')
 try:save(path,v);settled(c.root) if by=='PERSON' else None
 except (Refused,OSError):pass # they are open, and the next look writes it
 return v

def number(c):
 """The number of the last rearm, 0 without one: a command names the one it saw, so a lost answer never makes two of it."""
 last=before(c);return last.get('number',0) if last else 0
def control_reopen(c,path,b):
 if path=='/repair-status':
  if b!={'command':'reopen'}:raise Refused('fixed rearm command')
  active=bool(c.repair_worker and c.repair_worker.is_alive()) # asked first: what is read after it is not older
  last=before(c) # one look: a reopening that goes on writes it meanwhile
  return {'under_way':says(c),'number':last.get('number',0) if last else 0,'active':active,'end_backup_first':end_command(c.doc) if to_end(c.doc) else None,'why':getattr(c,'why_shut',None),'older':older_volumes.shown(c),'last':{k:last[k] for k in ('number','phase','by','boots','next_run','broke') if k in last} if last else None}
 if path!='/repair' or set(b)!={'command','after'} or type(b['after'])is not int:raise Refused('fixed rearm command')
 let_end(c)
 with c.control_lock:
  if number(c)!=b['after']:raise Refused('another reopening came first')
  if c.normal_active or alive(c) or c.repair_worker and c.repair_worker.is_alive():raise Refused('coordinator busy')
  begin(c,'PERSON')
 return {'phase':'STARTING'}
def begin(c,by):
 """Under c.control_lock, with nothing else active."""
 c.silences.begin()
 c.normal_active=True
 def work():
  try:
   c.why_shut=c.about=None;c.asked={};c.tell('REOPEN_BY_'+by);run(c,by);c.tell('OPENED')
  except BaseException as exc:
   c.why_shut={'reason':getattr(exc,'owner_says',None)or word(exc),'member':c.about};c.tell(c.why_shut['reason'] if str(exc)==SILENCE else 'STAYS_SHUT_'+c.why_shut['reason'],c.about,**cause(exc),**({'command':end_command(c.doc)} if str(exc)==FIRST else {}))
  finally:
   with c.control_lock:c.normal_active=False
 c.repair_worker=threading.Thread(target=work,name='reopening',daemon=True);c.repair_worker.start()
