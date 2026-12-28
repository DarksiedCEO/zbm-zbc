"""A first start that broke before anything was opened is begun again. Nothing served anybody then: the stores were only opened, checked and
closed, and the new start checks all five again before the first front opens.

It is allowed only while no control file knows more than that: no run was ever opened, sealed or finished. An owner whose supervisor lost
track (fenced) is deployed again first; a stop that is not clean fences it."""
import copy,threading,time
from owner_wire import Refused,Client,canonical
from restore_again import UNPROVED
NEVER_OPENED=('start','verify')
OWNER_KEYS={'schema','member','boot','run','operations'};COORDINATOR_KEYS={'schema','run','phase','boots','receipts','barrier','seals'}
def unopened(doc,run):
 """An owner's control file that knows only a start and its check."""
 return type(doc)is dict and set(doc)==OWNER_KEYS and doc['run']==run and all(v.get('run')==run and v.get('action')in NEVER_OPENED for v in doc['operations'].values())
def first_start_failed(doc):
 return type(doc)is dict and set(doc)==COORDINATOR_KEYS and doc['phase']=='INITIALIZING' and doc['barrier']is None and doc['seals']=={} and all(v.get('body',{}).get('action')in NEVER_OPENED for v in doc['receipts'].values())
def permit(c,body):
 if set(body)!={'kind','member','boot','run'} or not c.starting_over or not first_start_failed(c.doc) or body['run']!=c.doc['run'] or body['member']not in c.clients:raise Refused('start over permit unavailable')
 return {'member':body['member'],'boot':body['boot'],'run':body['run']}
def owner(o,body):
 """/submit with the action start-over; the answer is the status, the end is CLOSED with no run."""
 if set(body)!={'member','boot','run','action'} or body['boot']!=o.boot:raise Refused('start over context')
 o.view() # a child that ended, or a call in doubt, fences here
 if o.fenced:raise Refused('owner fenced; deploy it again first')
 if o.worker and o.worker.is_alive() or o.repairs.worker and o.repairs.worker.is_alive():raise Refused('operation active; poll status')
 if o.journal.doc['run']is None and not o.journal.recovered:return o.view()
 if o.front.opened or o.phase not in ('CLOSED','READY_CLOSED','VERIFIED_CLOSED','RECOVERY_REQUIRED') or not unopened(o.journal.doc,body['run']):raise Refused('a run that was opened is not begun again')
 wanted={k:body[k] for k in ('member','boot','run')}
 if Client('coordinator','coordinator.railway.internal',27002,o.token).call('/status',{'kind':'start-over-permit',**wanted})!=wanted:raise Refused('start over permission binding')
 def work():
  try:
   if o.child is not None:o.stop_for_good()
   with o.mutex:
    if o.child is not None or o.guard is not None:raise Refused('owned process group survives')
    o.journal.start_over(o.boot);o.relay.boots=None;o.relay_mode='CLOSED';o.why='START_OVER';o.phase='CLOSED'
  except BaseException as exc:o.lost(exc)
 o.worker=threading.Thread(target=work,name='native-owner-start-over',daemon=False);o.worker.start();return o.view()
def coordinator(c):
 """Every owner back to CLOSED without a run, the ones that others call last; then a new run."""
 from coordinator import STOP
 if not first_start_failed(c.doc):raise Refused('a run that was opened is not begun again')
 old=copy.deepcopy(c.doc);c.starting_over=True
 try:
  for m in STOP:
   c.about=m;end=time.monotonic()+30;asked=False
   while True:
    try:v=c.clients[m].call('/status',{'member':m,'boot':'discover'})
    except Refused:v=None
    if v is not None:
     if v.get('member')!=m:raise Refused('owner uncertain')
     if v['run']is None and v['phase']=='CLOSED' and v['child_pid']is None and v['fenced']is False:break
     if v['run']not in (None,old['run']):raise Refused('owner of another run')
     if not asked:
      try:c.clients[m].call('/submit',{'member':m,'boot':v['boot'],'run':old['run'],'action':'start-over'});asked=True;end=time.monotonic()+90
      except Refused as exc:
       if str(exc)in ('owner fenced; deploy it again first','a run that was opened is not begun again',UNPROVED):raise
    if time.monotonic()>end:raise Refused('owner does not begin again')
    time.sleep(.1)
 finally:c.starting_over=False
 c.about=None;c.keep(old);c.counts={};c.new_run()
