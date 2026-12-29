"""Durable run-level cold sequence over authenticated owner APIs only."""
import os,re,time,secrets,copy,threading,fcntl
from pathlib import Path
from owner_wire import Server,Client,canonical,decode,Refused,MEMBERS,LOST,ACTIVE,lost,again,TALK,same,AWAY
from cold_front import Front
from coordinator_repair import exclusive
from capacity_policy import configured,fingerprint
from backup_room import COPY
import b2_adapter as b2
from under_way import step,APPLICATION,ANSWER,SILENCE,Silences,shut,LATE
from supervisor_log import say,word
from leftover import publish,mark,marked,settled,sweep
from last_good import keep,find
from contradiction import contradicts
from restore_again import EMPTY
from older_volumes import UNREADABLE
START=('ledger','legal','compliance','finance','seo');STOP=('seo','finance','compliance','legal','ledger')
from advice import NO_RECOVERY
def ordinary(c):
 """The answer to recover-trigger: nothing is restored from here. A coordinator, also the one of a recovery that is over, never takes another recovery on its volume."""
 return {'state':'NO_RECOVERY_HERE','request_sha256':None,'why':{'word':word(Refused(EMPTY if EMPTY in c.restores.values() else next(iter(c.restores.values())))) if c.restores else 'THIS_IS_AN_ORDINARY_COORDINATOR','member':','.join(c.restores) or None},'tries':0,'command':NO_RECOVERY}
class Coordinator:
 silences=Silences(time.monotonic);restores={} # the services that wait for a restore, and what each has seen on its volume (self_open)
 stripe_key=None # only the role recover has it
 recovers=None # which copy: only the role recover sets it, for one try and until the line
 shut_until=None;unheard=None # the end of all silences while all are shut; since when no order of this step was answered
 def __init__(self,root,token,password,*,recover=False,transport_credentials=None,run_id=None,serve_control=True):
  if type(serve_control)is not bool:raise Refused('fixed control host mode')
  if run_id is not None and (not isinstance(run_id,str) or not __import__('re').fullmatch('cold-[0-9a-f]{32}',run_id)):raise Refused('fixed run identity')
  self.control_lock=threading.RLock();self.normal_active=False;self.repair_worker=None
  self.root=Path(root);self.root.mkdir(mode=0o700,parents=True,exist_ok=True);self.path=self.root/'run.json'
  self.owner_fd=os.open(self.root/'coordinator.lock',os.O_CREAT|os.O_RDWR,0o600)
  try:fcntl.flock(self.owner_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BaseException:os.close(self.owner_fd);raise Refused('coordinator already active')
  self.leftovers=sweep(self.root,lambda found:mark(self.root,found)) # a write of the last coordinator that was cut off
  if self.path.exists() and not recover:raise Refused('retained run needs supported recovery')
  retained=None
  if self.path.exists():
   if self.path.stat().st_size>262144:raise Refused('retained coordinator bound')
   retained=decode(self.path.read_bytes())
   if not isinstance(retained,dict) or retained.get('schema')!=1:raise Refused('retained coordinator schema')
  self.silences=Silences(lambda:time.monotonic())
  self.clients={m:self.silences.of(Client(m,m+'.railway.internal',27002,token)) for m in MEMBERS}
  self.starting_over=False;self.waits_for=None;self.about=None;self.doc=None;self.last_word=self.last_about=None
  if retained is None:self.new_run(run_id)
  else:self.doc=retained;find(self.root,retained)
  from catalog import Catalog
  self.catalog=Catalog(password,transport_credentials)
  from scheduled_completion import Completion
  self.completion=Completion(self)
  self.catalog_server=None;self.catalog_thread=None
  if serve_control:
   self.catalog_server=Server(('0.0.0.0',27002),token,self.catalog_status)
   self.catalog_thread=threading.Thread(target=self.catalog_server.serve_forever,daemon=True);self.catalog_thread.start()
  self.observer=Client('observer','observer.railway.internal',27003,token)
  self.counts=self.counted();self.front=Front({m:(m+'.railway.internal',27001) for m in MEMBERS})
  if self.leftovers:self.tell('INTERRUPTED_WRITE_PUT_ASIDE')
 def new_run(self,run_id=None):
  value={'schema':1,'run':run_id or 'cold-'+secrets.token_hex(16),'phase':'INITIALIZING','boots':{},'receipts':{},'barrier':None,'seals':{}}
  self.save(value)
 def keep(self,value):
  """The record of a first start that failed, aside: one of them, evidence only."""
  publish(self.root/'run-before.json',canonical(value))
 def counted(self):
  """How often this run asked each owner for each action. After a restart it is read from the record: from zero, `verify` would find its old receipt and be taken for a new one."""
  counts={}
  for op in self.doc['receipts']:
   run,m,action,i=op.rsplit(':',3)
   if run==self.doc['run']:counts[(m,action)]=max(counts.get((m,action),0),int(i))
  return counts
 def tell(self,reason,member=None,**more):self.last_word=reason;self.last_about=member;say('coordinator',phase=self.doc['phase'],open=self.front.opened,run=self.doc['run'],member=member,reason=reason,**more)
 def save(self,value):
  raw=canonical(value)
  if len(raw)>262144:raise Refused('coordinator journal bound')
  publish(self.path,raw,tmp=self.path.with_suffix('.tmp'),then=lambda:setattr(self,'doc',value)) # what is on the disk counts, also if the sync after it fails
 def update(self,**fields):
  value=copy.deepcopy(self.doc);value.update(fields);keep(self.root,value);self.save(value)
 def ask(self,m,op=None,patience=5):
  """A question without an answer is asked again: it moves nothing, and no answer is ever taken for a yes. What an answer SAYS is judged once, by status()."""
  began=time.monotonic()
  while True:
   try:return self.clients[m].call('/status',{'member':m,'boot':self.doc['boots'].get(m,'discover'),'operation':op})
   except Refused as exc:
    if time.monotonic()-began>=(patience if lost(exc) else min(patience,5)):raise # a clear no does not become a yes
    if lost(exc) and self.shut_until is not None and not self.front.opened and time.monotonic()>self.shut_until:raise # the silences of all steps together have one end
    time.sleep(.1)
 def status(self,m,op=None,patience=5):
  self.about=m;v=self.ask(m,op,patience)
  if configured() and v.get('capacity_policy_sha256')!=fingerprint():raise Refused('owner capacity policy mismatch')
  if v.get('member')!=m or v.get('fenced')is not False:raise self.uncertain('owner '+m+' uncertain: '+str(v.get('failure','unavailable'))[:80],word(Refused(str(v['failure'].get('reason')))) if type(v.get('failure'))is dict else None,v)
  if m in self.doc['boots'] and v.get('boot')!=self.doc['boots'][m]:raise Refused('owner boot changed')
  return v
 @staticmethod
 def uncertain(text,why=None,view=None):
  exc=Refused(text);exc.code='owner uncertain'
  if ((view or {}).get('failure')or{}).get('contradiction')is True:contradicts(exc)
  if why:exc.owner_says=why
  return exc
 def send(self,m,body):
  """The order; what the owner says against it, or None. No answer says nothing, nor does a step that is just ending there. unheard: since when no order
  of this step was answered."""
  began=time.monotonic()
  try:self.clients[m].call('/submit',body)
  except Refused as exc:
   if lost(exc):self.unheard=began if self.unheard is None else self.unheard;return None
   self.unheard=None
   if str(exc)!=ACTIVE:return exc
  else:self.unheard=None
 def permit(self,body):
  """An owner asks before it begins a step: only the one that is waited for at this moment. A late order of anything else, a run that is over or was ended, begins nothing."""
  if body!=self.waits_for:raise Refused('nobody waits for this order')
  return {'waits':True,**({'recovers':self.recovers} if self.recovers else {})}
 def command(self,m,action):
  """One step of one owner. The very same order is given again as long as the owner answers and does not know it: it takes an operation once (Journal.begin)."""
  from schedule_advance import require_no_pending
  require_no_pending(self)
  if self.doc.get('ended'):raise Refused('this backup was ended')
  i=self.counts.get((m,action),0)+1
  if i>2:raise Refused('fixed run action bound')
  op=self.doc['run']+':'+m+':'+action+':'+str(i);body={'member':m,'boot':self.doc['boots'][m],'run':self.doc['run'],'action':action,'operation':op}
  # Durable source intent before the request.
  rs=copy.deepcopy(self.doc['receipts']);rs[op]={'phase':'PENDING','body':body}
  reserved=copy.deepcopy(self.doc);reserved['receipts']=rs
  if len(canonical(reserved))+24576+512>262144:raise Refused('coordinator terminal reservation')
  self.update(receipts=rs)
  self.counts[(m,action)]=i
  limit=step(action,self.doc['seals'].get(m)) # longer than the owner itself allows it
  self.waits_for=body
  try:return self.follow(m,op,body,limit)
  finally:self.waits_for=None
 def follow(self,m,op,body,limit):
  self.unheard=None;no=self.send(m,body);sent=time.monotonic();end=sent+limit;unknown=sent+60
  while time.monotonic()<end:
   asked=time.monotonic();v=self.status(m,op,SILENCE);gone=time.monotonic()-asked
   if gone>5:end+=gone;unknown+=gone # nobody was heard: that time is not the step's
   record=v['operations'].get(op)
   if record is None:
    if no:raise no # it begins nothing, and says why
    if time.monotonic()>(unknown if self.unheard is None else self.unheard+SILENCE):break # it answers questions, but no order: also that is a silence
    if time.monotonic()>sent+5:
     before=self.unheard;no=self.send(m,body);sent=time.monotonic();end=sent+limit
     if before is not None and self.unheard is None:unknown=sent+60 # counted from the last answer
   if record and record.get('phase')=='FAILED':
    exc=Refused('backup operation failed; retained');exc.owner_says=re.sub('[^A-Z0-9]+','_',str((v.get('backup_failure')or{}).get('refusal_code')or 'UNCLASSIFIED_REFUSAL').upper())[:80];raise exc
   if record and record.get('phase')=='DONE':
    receipt=record.get('receipt')
    if not isinstance(receipt,dict) or any(receipt.get(k)!=body[k] for k in ('member','boot','run','action')):raise Refused('owner completion context')
    rs=copy.deepcopy(self.doc['receipts']);rs[op]={'phase':'DONE','body':body,'receipt':receipt};self.update(receipts=rs)
    return receipt['result']
   time.sleep(.05)
  raise Refused('operation completion unknown')
 def discover(self):
  boots={}
  for m in MEMBERS:
   began=time.monotonic()
   while True:
    try:v=self.status(m,patience=0);break
    except Refused as exc:
     if time.monotonic()-began>(SILENCE if lost(exc) else 30):raise
     time.sleep(.1)
   same(v)
   if v['phase']!='CLOSED' or v['run']is not None or v['child_pid']is not None:raise Refused('owner not fresh closed')
   boots[m]=v['boot']
  self.update(boots=boots)
 def begin(self,retained):
  """What a coordinator that comes up does by itself. It never raises for a state that has to stay shut: it stays up and says so. The control port is open
  before this: a person's command that came first is waited for."""
  end=time.monotonic()+900
  while True:
   try:return self.first_look(retained)
   except Refused as exc:
    if str(exc)!='coordinator operation active' or time.monotonic()>end:exc.member=self.about;raise
    time.sleep(.2)
 def first_look(self,retained):
  from start_over import coordinator,first_start_failed
  if retained:
   if not first_start_failed(self.doc):
    with self.control_lock: # no backup may begin between the look and the opening
     reason=self.found_open()
     if reason is None:self.front.open();self.tell('FOUND_OPEN');return True
     self.front.close();self.tell('STAYS_SHUT_'+reason);return False
   self.tell('START_OVER');coordinator(self)
  self.tell('FIRST_START');self.start();self.tell('OPENED');return True
 @exclusive
 def found_open(self):
  """None if this restart found all as it left it: the run open and idle, all five open with their recorded boots, nothing in flight. Else the word for why the gate stays shut. No owner is touched."""
  from given_up import KEYS
  d=self.doc
  if d['phase']!='OPEN':return 'PHASE_'+d['phase'] if d['phase'].replace('_','').isalpha() else 'PHASE'
  if set(d)-KEYS or d.get('schedule')is not None or d['barrier']is not None or d['seals']!={} or set(d['boots'])!=set(MEMBERS):return 'RUN_NOT_IDLE'
  if any(v.get('phase')!='DONE' for v in d['receipts'].values()):return 'OPERATION_NOT_DONE'
  from coordinator_rearm import before,ended
  from idle_rearm import floor,of
  last=before(self);numbers={}
  if marked(self.root):return 'INTERRUPTED_WRITE'
  if not ended(self,last):return 'REARM_NOT_DONE'
  from schedule_advance import require_no_pending,settle
  try:settle(self);require_no_pending(self)
  except (Refused,KeyError,TypeError,AttributeError):return 'ADVANCE_NOT_DONE'
  for m in MEMBERS:
   try:v=self.status(m,patience=30)
   except Refused as exc:return 'OWNER_'+m.upper()+'_'+word(exc)
   numbers[m]=of(v)
   if v.get('last_success')!=d.get('last_success'):return 'OWNER_'+m.upper()+'_KNOWS_ANOTHER_LAST_BACKUP'
   if v['phase']!='OPEN' or type(v['child_pid'])is not int or v['run']not in (None,d['run']) or any(x.get('phase')!='DONE' for x in v['operations'].values()):return 'OWNER_'+m.upper()+'_NOT_OPEN_AND_IDLE'
  self.about=None
  try:floor(d,last,numbers,'ITSELF')
  except Refused as exc:self.about=getattr(exc,'member',None);return word(exc)
  return None
 def bind_relays(self):
  """The same roster again changes nothing."""
  for m in MEMBERS:again(lambda:self.clients[m].call('/relay-bind',{'member':m,'boot':self.doc['boots'][m],'boots':self.doc['boots']}),SILENCE)
 @exclusive
 def start(self):
  from schedule_advance import require_no_pending
  require_no_pending(self);self.silences.begin() # each work counts its own: here, at a backup that shuts (cycle), and at a reopening
  self.discover()
  self.bind_relays()
  for m in START:self.command(m,'start')
  for m in MEMBERS:self.command(m,'verify')
  self.publish();settled(self.root)
 def publish(self):
  # Central external front remains closed throughout individual owner publication.
  for m in MEMBERS:
   v=self.status(m,patience=SILENCE)
   if v['phase']!='VERIFIED_CLOSED' or type(v['child_pid'])is not int:raise Refused('not all owners currently ready')
  self.update(phase='PUBLISHING')
  for m in MEMBERS:self.command(m,'publish') # each has said that it is open
  self.shut_until=None;self.front.open()
  try:self.last_word_of_it()
  except (OSError,Refused) as exc:self.tell('OPENED_BUT_NOT_YET_WRITTEN',cause=word(exc)) # it shuts nobody: the look writes it
 def last_word_of_it(self):
  """All six are open, and run.json does not say so yet."""
  if self.front.opened and self.doc['phase']=='PUBLISHING':self.update(phase='OPEN');self.last_word=None # the next look says it in the log, too
 def require_stopped(self):
  for m in MEMBERS:
   v=self.status(m,patience=SILENCE)
   if v['phase']not in ('STOPPED_LOCKED','SEALED_LOCKED') or v['child_pid']is not None:raise Refused('stopped owner barrier changed')
 @exclusive
 def cycle(self):
  from schedule_advance import require_no_pending
  from condition import WORKING,AUDIT
  from could_book import writes
  require_no_pending(self)
  from log_reconcile import SILENT
  waits={WORKING:APPLICATION,LOST:ANSWER,AWAY:ANSWER,SILENT:ANSWER};audits={};since={};asked=[];end=time.monotonic()+APPLICATION+ANSWER # one end for all of it: nobody is shut for a backup that is that late
  while asked!=list(MEMBERS): # all five are open: the end of a scheduled run is waited for, and an answer. After a wait all five are asked anew
   m=self.about=MEMBERS[len(asked)]
   try:v=self.clients[m].call('/status',{'member':m,'boot':self.doc['boots'][m],'inspect':'capacity','talk':TALK,**audits})
   except Refused as exc:
    why=str(exc);now=time.monotonic()
    if why!=LOST:since.pop((m,LOST),None) # it is heard again
    if why==AUDIT:
     if now-since.setdefault((m,why),now)>APPLICATION:audits={'audits':'end'} # a night without a backup is worse than an audit that is run once more
     asked=[];time.sleep(2);continue
    if why not in waits or now>end or now-since.setdefault((m,why),now)>waits[why]:raise # each service has its own time for each reason; another one that answers does not set it back
    asked=[];time.sleep(2);continue
   since={k:t for k,t in since.items() if k[0]!=m};same(v)
   if v.get('phase')!='OPEN' or v.get('fenced') is not False or v.get('boot')!=self.doc['boots'][m]:raise Refused('preflight owner binding')
   asked.append(m)
  why=writes(self) # nobody is shut without room for the way back
  if why:exc=Refused('no backup can begin now');exc.owner_says=why;self.about=None;raise exc
  self.update(phase='CLOSING');started=time.monotonic();self.front.close();self.silences.begin();self.shut_until=started+shut()+LATE
  for m in MEMBERS:self.command(m,'close')
  stopped={}
  for m in STOP:stopped[m]=self.command(m,'stop')
  self.require_stopped();self.update(phase='ALL_STOPPED_LOCKED',barrier={'run':self.doc['run'],'boots':self.doc['boots'],'stopped':stopped})
  seals={}
  for m in MEMBERS:
   self.require_stopped();seals[m]=self.command(m,'seal');self.update(phase='SEALING',seals=seals)
  self.require_stopped()
  if set(seals)!=set(MEMBERS):raise Refused('incomplete seals')
  self.update(phase='ALL_SEALED')
  # Normal restart only. No uncertainty/adoption/recovery path exists here.
  for m in START:self.command(m,'restart')
  for m in MEMBERS:self.command(m,'verify')
  self.publish();elapsed=time.monotonic()-started
  self.update(phase='OPEN_SEALED',pause_seconds=elapsed)
  return {'run':self.doc['run'],'pause_seconds':elapsed,'members':list(seals),'seals_retained':True,'upload':'NOT_IN_THIS_BLOCK'}
 def stop_final(self):
  self.front.close()
  for m in MEMBERS:self.command(m,'close')
  for m in STOP:self.command(m,'stop')
  self.require_stopped();self.update(phase='FINISHED_CLOSED');self.front.stop()

 def bind_schedule(self,due):
  from schedule_advance import require_no_pending
  require_no_pending(self)
  if type(due)is not int or not 0<=due<=253402300799:raise Refused('schedule due')
  value={'due':due,'trigger_id':'scheduled-'+str(due),'run':self.doc['run']}
  if self.doc.get('schedule') is not None:
   if self.doc['schedule']!=value:raise Refused('schedule identity conflict')
   return value
  if self.doc['phase']!='OPEN':raise Refused('schedule must precede cold effects')
  self.update(schedule=value);return value
 @exclusive
 def take_back(self):
  """The booking of a backup that was refused, or never announced, while all five were still open. What is told is that this day has no backup."""
  from given_up import put_aside
  from schedule_advance import settle
  s=self.doc.get('schedule')
  if self.doc['phase']!='OPEN' or self.doc['seals']!={} or self.doc['barrier']is not None:raise Refused('only idle advanced coordinator may rearm')
  if s:
   current=self.observer.call('/status',{'kind':'monitor_status'})['current']
   if current is not None and (current['due'],current['run'])==(s['due'],s['run']):self.observer.call('/submit',{'action':'given-up','due':s['due'],'run':s['run']}) # else it never heard of it
  settle(self);put_aside(self.root,('notifications/notification.json',))
  value={k:v for k,v in self.doc.items() if k not in ('schedule','trigger_failure')};self.save(value)
 def hand_over(self):
  """The backup is complete, and its last step was cut off somewhere: it goes on from there. Under control_lock, with nothing else under way."""
  from schedule_advance import archive
  s=self.doc.get('schedule')
  if self.doc['phase']!='RETIRED' or not s:return False
  if 'trigger_failure' in self.doc:self.save({k:v for k,v in self.doc.items() if k!='trigger_failure'}) # the proof names the document as it was
  if not (self.root/'advance.json').exists() or archive(self)['old']['run']!=s['run']: # else that step is under way, and has put these files away
   self.announce(s)
  self.next_run();return True
 def announce(self,s):
  from observer_link import Link
  self.completion.resume(s['due'],s['run']);link=Link(self.root/'notifications',self.observer,s['due'],s['run']);record=link.read()['records'].get('complete')
  if record is None:link.send('complete',self.completion.read(s['due'],s['run']))
  elif record['phase']!='DONE':
   current=self.observer.call('/status',{'kind':'monitor_status'})['current']
   if current and current['phase']=='DISPATCHED' and current['run']==s['run']:self.observer.call('/submit',{'action':'complete','due':s['due'],'run':s['run']})
   link.reconcile('complete')
 def finish_recovery_bootstrap(self):
  from recovery_bootstrap import advance
  return advance(self)
 def catalog_status(self,path,body):
  if path=='/status' and body=={'kind':'way-back'}:return {'talk':TALK}
  if path=='/status' and set(body)=={'kind','member'} and body['kind']=='log-end' and body['member']in MEMBERS:
   from condition import ends
   known,lost=ends(self.root)
   if lost:raise Refused(UNREADABLE) # that is no "never seen": the service starts nothing
   return {'log_end':known.get(body['member'])}
  if body.get('kind')in ('recover','recovery_status') and path in ('/submit','/status'):return ordinary(self)
  if body.get('kind')in ('recovery_report','recovery_check','recovery_yes','recovery_release'):
   from after_recovery import control
   return control(self,path,body)
  if path=='/status' and set(body)=={'kind','order'} and body['kind']=='order-permit':return self.permit(body['order'])
  if path=='/status' and body.get('kind')=='start-over-permit':
   from start_over import permit
   return permit(self,body)
  if path=='/status' and body.get('kind')=='recovery-bootstrap-permit':
   from recovery_bootstrap import permit
   return permit(self,body)
  if path in ('/repair','/repair-status') and body.get('command')=='reopen':
   from coordinator_rearm import control_reopen
   return control_reopen(self,path,body)
  if path in ('/repair','/repair-status') and body.get('command')=='end-backup':
   from given_up import control
   return control(self,path,body)
  if path=='/status' and body.get('kind')=='idle-rearm-permit':
   from coordinator_rearm import permit
   return permit(self,body)
  if path in ('/repair','/repair-status') and body.get('command')=='finish-repaired-run':
   from repaired_retirement import control
   return control(self,path,body)
  if path=='/status' and body.get('kind')=='repaired-permit':
   from repaired_retirement import permit
   return permit(self,body)
  if path=='/status' and set(body)=={'kind','due','run'} and body['kind']=='repaired_complete':
   from repaired_retirement import completion
   return completion(self,body['due'],body['run'])
  if path in ('/submit','/status') and body.get('kind')=='scheduled_backup':
   from scheduled_trigger import control
   return control(self,path,body)
  if path=='/status' and body.get('kind')=='advance-permit':
   if set(body)!={'kind','run','member','boot'}:raise Refused('advance permit context')
   from schedule_advance import permit
   return permit(self,body['run'],body['member'],body['boot'])
  if path=='/repair':
   from coordinator_repair import submit
   return submit(self,body)
  if path=='/repair-status' and body=={'kind':'repair_inspect'}:
   from coordinator_repair import inspect
   return inspect(self)
  if path=='/status' and set(body)=={'kind','run','due'} and body['kind']=='scheduled_complete':
   return self.completion.read(body['due'],body['run'])
  if path!='/status' or set(body)!={'kind','run'} or body['kind']!='complete_catalog':raise Refused('fixed catalog status')
  # Publish only after durable complete proof and all-five fresh verification.
  proof=self.catalog.read(body['run']);disk=decode(self.path.read_bytes())
  if disk.get('run')!=body['run'] or disk.get('catalog_proof')!=proof or disk.get('phase')not in ('REMOTE_VERIFIED','CLEANING','COMPLETE','RETIRING','RETIRED'):raise Refused('catalog durable binding')
  return proof
 @exclusive
 def transfer(self):
  if self.doc['phase']!='OPEN_SEALED':raise Refused('not reopened sealed cohort')
  from distributed_transfer import preflight_catalog
  preflight_catalog(self.doc['seals'],self.doc['run'])
  self.update(phase='UPLOADING');uploads={};cleaned={};stage='upload'
  stage_member=None
  try:
   for m in MEMBERS:
    stage_member=m;uploads[m]=self.command(m,'upload')
   stage='catalog';stage_member=None
   began=time.monotonic()
   try:proof=self.catalog.create(self.doc['run'],uploads,self.doc['seals'])
   finally:self.rows={COPY:[int(time.monotonic()-began+.99),b2.catalog(self.doc['seals'].values())],'list of the copies':[len(canonical(self.doc['seals'])),24576]}
   stage='verify_remote'
   for m in MEMBERS:
    stage_member=m
    if self.command(m,'verify_remote')!=uploads[m]:raise Refused('fresh remote mismatch')
   stage='publish';stage_member=None
   self.update(phase='REMOTE_VERIFIED',catalog_proof=proof);self.catalog.publish(proof)
   stage='cleanup'
   for m in MEMBERS:
    stage_member=m;cleaned[m]=self.command(m,'cleanup');self.update(phase='CLEANING',cleaned=cleaned)
   self.update(phase='COMPLETE',cleaned=cleaned)
   return {'phase':'COMPLETE','run':self.doc['run'],'catalog_sha256':proof['catalog_sha256'],'catalog_snapshot':proof['catalog_snapshot'],'cleaned':list(cleaned)}
  except BaseException as exc:
   allowed={'coordinator terminal reservation','coordinator journal bound','fixed run action bound','backup operation failed; retained','operation completion unknown','fresh remote mismatch','control outcome unavailable','operation pending or exhausted','catalog durable binding'}
   code=str(exc) if str(exc) in allowed else 'UNCLASSIFIED_REFUSAL'
   alert={'stage':stage,'member':stage_member,'refusal_code':code,'coordinator_bytes':len(canonical(self.doc)),'run':self.doc['run'],'event':'backup_transfer_failed','primary':'andre@zbestmedia.com','copy':'hello@zbestmedia.com','independent_fallback':False,'delivery':'PENDING_NOT_SENT','error_type':type(exc).__name__}
   self.refused={'stage':stage,'member':stage_member,'word':getattr(exc,'owner_says',None)or word(exc)}
   self.update(phase='FAILED',alert=alert,completed_uploads=list(uploads),cleaned=cleaned)
   # No front/owner publication operation here: business stays open.
   return {'phase':'FAILED','run':self.doc['run'],'completed_uploads':list(uploads),'retained_required':True,'alert':alert}
 @exclusive
 def retire(self):
  if self.doc['phase']!='COMPLETE' or set(self.doc.get('cleaned',{}))!=set(MEMBERS):raise Refused('incomplete run cannot retire')
  self.update(phase='RETIRING')
  for m in MEMBERS:self.command(m,'retire')
  summary={'run':self.doc['run'],'catalog_sha256':self.doc['catalog_proof']['catalog_sha256'],'catalog_snapshot':self.doc['catalog_proof']['catalog_snapshot']}
  self.update(phase='RETIRED',last_success=summary)
  return summary
 @exclusive
 def next_run(self):
  """The last step of a good backup. Asked again after any interruption it goes on where it was."""
  from schedule_advance import finish
  return finish(self)
