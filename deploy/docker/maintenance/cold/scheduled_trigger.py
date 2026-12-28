"""Authenticated trigger-only entry; existing coordinator owns every backup effect."""
import threading,time
from owner_wire import Refused,MEMBERS,cause
from schedule_state import valid_due,refusal as shape
from leftover import aside
from observer_link import Link
from metadata_retirement import read,save
from owner_wire import decode
from supervisor_log import word
from could_book import ask_all,could_book,document,observer,CANNOT

def alive(c):
 worker=getattr(c,'scheduled_worker',None)
 return bool(worker and worker.is_alive())
def busy_other(c):
 worker=getattr(c,'scheduled_worker',None)
 return bool(worker and worker.is_alive() and threading.current_thread() is not worker)
def let_end(c):
 """What a worker did is told a moment before its thread has ended. The next command of a person waits for that, not under the lock that the thread itself still needs."""
 end=time.monotonic()+2
 while (c.normal_active or alive(c) or c.repair_worker and c.repair_worker.is_alive()) and time.monotonic()<end:time.sleep(.02)
def observed(c):
 v=c.observer.call('/status',{'kind':'monitor_status'})
 if not isinstance(v,dict) or set(v)!={'monitoring','current'}:raise Refused('observer status schema')
 m=v['monitoring']
 if not isinstance(m,dict) or set(m)!={'state','expected_due'} or m['state']!='ARMED':raise Refused('observer unarmed')
 valid_due(m['expected_due']);return v

def refusal(c):
 path=c.root/'last-refusal.json'
 if getattr(c,'refusal',None):return c.refusal # this program knows it, also if it could not be written
 if not path.exists():return None
 try:v=decode(read(path,4096));shape(v);return v
 except (Refused,ValueError):aside(path,c.root);return None
 except OSError:return None # information only: it stops no report
def refused(c,due,stage,exc,member=None,said=None):
 """Why the last due has no backup: a word, the step and the service, in the log and for the daily mail. It decides nothing."""
 member=(member or '').split(',')[0]
 value={'due':due,'stage':stage,'member':member if member in MEMBERS else None,'word':said or getattr(exc,'owner_says',None)or word(exc)}
 if refusal(c)==value:return
 c.refusal=value
 c.tell('BACKUP_REFUSED_'+value['word'],value['member'],stage=stage,due=due,**cause(exc))
 try:save(c.root/'last-refusal.json',value)
 except (Refused,OSError):pass
 try:c.observer.call('/submit',{'action':'refused','refusal':value}) # before the failure is announced: the first mail already says why
 except Refused:pass # the next report says it
def control(c,path,body):
 if path not in ('/submit','/status') or type(body)is not dict or set(body)!=({'kind','due'} if path=='/submit' else {'kind'}) or body['kind']!='scheduled_backup':raise Refused('fixed scheduled trigger')
 with c.control_lock:
  view=observed(c)
  if path=='/status':return {'blocked':None if alive(c) else document(c) or observer(view),'active':alive(c),'run':c.doc['run'],'phase':c.doc['phase'],'schedule':c.doc.get('schedule'),'observer':view,'failure':c.doc.get('trigger_failure')}
  due=body['due'];valid_due(due);old=view['current']
  if old is not None and old.get('due')==due and old.get('phase') in ('COMPLETE','REPAIRED_COMPLETE'):
   return {'accepted':False,'completed':True,'due':due,'run':old['run']}
  if c.doc.get('schedule') is not None:
   if c.doc['schedule']['due']!=due:exc=Refused('scheduled incident pending');exc.owner_says=document(c);refused(c,due,'before',exc);raise exc
   return {'accepted':False,'completed':False,'due':due,'run':c.doc['run'],'active':alive(c),'recovery_required':not alive(c)}
  if due!=view['monitoring']['expected_due'] or due>int(time.time()):raise Refused('not expected due')
  about=None # its own: a reopening that runs beside it keeps c.about
  try:
   if c.normal_active or alive(c) or c.repair_worker and c.repair_worker.is_alive():raise Refused('coordinator busy')
   states=ask_all(c)
   why=could_book(c,states,view);about=why[1] if why else None # asked first, booked last: a booking on a shut business would keep it shut
   if why:exc=Refused('no backup can begin now');exc.owner_says=why[0];raise exc
   run=c.doc['run'];c.bind_schedule(due) # durable reservation before thread/effect
  except Exception as exc:
   if isinstance(exc,OSError):c.wrote=-61 # the next look tries it itself
   refused(c,due,'before',exc,getattr(exc,'member',None)or about,CANNOT if isinstance(exc,OSError) else None);raise
  def execute():
   link=None;stage='notify_started';c.about=None;c.refused=None;c.tell('BACKUP_BEGINS')
   try:
    link=Link(c.root/'notifications',c.observer,due,run)
    link.send('started');stage='capture'
    c.cycle();stage='upload';result=c.transfer()
    if result.get('phase')!='COMPLETE':raise Refused('transfer incomplete')
    stage='retire';c.retire();proof=c.completion.publish(due,run)
    stage='notify_complete';link.send('complete',proof)
    stage='advance';c.next_run()
   except BaseException as exc:
    # Existing owners decide admission. An upload/notification failure never closes it.
    said=getattr(c,'refused',None)or{};refused(c,due,said.get('stage',stage),exc,said['member'] if said else c.about if stage in ('capture','retire') else None,said.get('word'))
    failure={'due':due,'run':run,'stage':stage,'type':type(exc).__name__,'alert_confirmed':False}
    try:
     if link is not None and c.doc['phase']!='RETIRED':link.send('failed');failure['alert_confirmed']=True # else the copy is proved, and its last steps are asked again (hand_over)
    except BaseException:pass # Independent overdue observer remains authoritative.
    try:
     c.update(trigger_failure=failure)
     if c.doc['phase']=='OPEN':c.take_back() # refused before anything was closed: the next due is free again
    except BaseException:pass # Original durable schedule/operation remains unresolved.
  worker=threading.Thread(target=execute,name='scheduled-cold-backup',daemon=False);c.scheduled_worker=worker
  try:worker.start()
  except BaseException:raise Refused('trigger worker unavailable; reservation retained') from None
  return {'accepted':True,'completed':False,'due':due,'run':run}
