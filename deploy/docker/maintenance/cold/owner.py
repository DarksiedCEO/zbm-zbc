"""Native one-member owner; control state never accounts for business requests."""
import os,sys,json,secrets,time,threading,subprocess,signal,http.client,hashlib,fcntl,re
from pathlib import Path
from owner_wire import Client,Server,canonical,decode,Refused,MEMBERS,keycheck,again,ACTIVE,TALK,same,AWAY,NoAnswer
from owner_state import Journal
from capacity_policy import capture_bytes,fingerprint
from clean_receipt import python_receipt,ledger_receipt
from cold_front import Front
from cold_capture import source_inventory,stored
from application_watch import Watch,Nobody,certain
from backup_room import READY,CHECK
from supervisor_log import say,word
from child_log import ChildLog,prune
from contradiction import contradicts,marked
import last_good,log_reconcile,money_hold
import gate3_restic as engine
from restore_again import unproved,require_proved,UNPROVED
PREFIX={'ledger':'LEDGER','finance':'FIN','legal':'LEGAL','compliance':'COMPLIANCE','seo':'SEO'}
LOCK={'ledger':'ledger.jsonl.lock','finance':'fin.lock','legal':'legal.lock','compliance':'compliance.lock','seo':'seo.lock'}
def absent(pid):
 try:os.killpg(pid,0)
 except ProcessLookupError:return True
 return False
def validate_config(config):
 if not isinstance(config,dict) or set(config)!={'member','app_env','coord_token','backup_password','runtime_inputs','transport_credentials'}:raise Refused('fixed owner configuration')
 m=config['member']
 if m not in MEMBERS:raise Refused('member')
 keycheck(config['coord_token']);password=config['backup_password']
 if not isinstance(password,str) or not 32<=len(password)<=128:raise Refused('backup credential shape')
 supplied=config['app_env'];prefix=PREFIX[m]
 if not isinstance(supplied,dict) or any(not isinstance(k,str) or not isinstance(v,str) or len(v)>16384 or any(word in k for word in ('RESTIC','COORD_TOKEN','BACKUP_PASSWORD')) or not(k.startswith(prefix+'_') or k.startswith('LEDGER_') or k in ('COLD_LEGAL_PORT','COLD_LEGAL_HOST','COLD_STRIPE_HOST')) for k,v in supplied.items()):raise Refused('child environment allowlist')
 if not isinstance(config['runtime_inputs'],dict) or any(name not in ('seo-key','stripe-key','stripe-whsec','stripe-port') or not isinstance(value,str) or len(value)>1024 for name,value in config['runtime_inputs'].items()):raise Refused('runtime input')
 if not isinstance(config['transport_credentials'],dict) or set(config['transport_credentials'])!={'key_id','key'} or any(not isinstance(x,str) or not 1<=len(x)<=4096 or '\x00' in x for x in config['transport_credentials'].values()):raise Refused('transport credential shape')
 return config
class Owner:
 reconcile='';_phase=None;_fenced=False;why='UNEXPECTED';leaving=False;application=Nobody();took={}
 @property
 def phase(self):return self._phase
 @phase.setter
 def phase(self,value):
  changed=self._phase is not None and value!=self._phase;self._phase=value
  if changed:self.tell()
 @property
 def fenced(self):return self._fenced
 @fenced.setter
 def fenced(self,value):
  changed=value!=self._fenced;self._fenced=value
  if changed:self.tell()
 def tell(self):say('owner',member=self.member,phase=self._phase,fenced=self._fenced or self.journal.recovered,boot=self.boot,reason=self.why)
 def lost(self,exc):
  """An effect that did not end as it must: shut, until somebody proved the state."""
  with self.mutex:self.why=word(exc);self.fenced=True;self.phase='UNKNOWN';self.failure={'type':type(exc).__name__,'reason':str(exc)[:160] if isinstance(exc,Refused) else 'effect incomplete','contradiction':marked(exc)}
  try:self.front.close()
  except BaseException:pass
 def __init__(self,config):
  validate_config(config)
  self.member=config['member']
  if self.member not in MEMBERS:raise Refused('member')
  self.boot=secrets.token_hex(16);self.mutex=threading.RLock();self.worker=None;self.child=None;self.guard=None;self.front=None;self.phase='CLOSED';self.seq=0;self.fenced=False
  from volume_layout import Layout,member_root
  self.layout=Layout(member_root(self.member,config['app_env']),self.member);self.root=self.layout.control;self.source=self.layout.source
  self.journal=Journal(self.root/'owner-state.json',self.member,self.boot)
  prune(self.root)
  self.password=config['backup_password'];self.token=config['coord_token'];self.transport_credentials=dict(config['transport_credentials'])
  if not isinstance(self.password,str) or not 32<=len(self.password)<=128:raise Refused('backup credential shape')
  supplied=config['app_env'];prefix=PREFIX[self.member]
  if not isinstance(supplied,dict) or any(not isinstance(v,str) or len(v)>16384 or not(k.startswith(prefix+'_') or k.startswith('LEDGER_') or k in ('COLD_LEGAL_PORT','COLD_LEGAL_HOST','COLD_STRIPE_HOST')) for k,v in supplied.items()):raise Refused('child environment allowlist')
  self.env={'PATH':'/opt/venv/bin:/usr/local/bin:/usr/bin:/bin','PYTHONDONTWRITEBYTECODE':'1',**supplied}
  self.reconcile=log_reconcile.wanted(self.member,self.env);self.would_void=None
  self.env[prefix+'_BIND_ADDR']='127.0.0.1';self.env[prefix+'_PORT']='27000'
  self.env[prefix+'_LOG_PATH' if self.member=='ledger' else prefix+'_DATA_DIR']=str(self.source/'ledger.jsonl') if self.member=='ledger' else str(self.source)
  self.runtime=Path('/run/cold');self.runtime.mkdir(mode=0o777,exist_ok=True);self.runtime.chmod(0o777)
  if config['runtime_inputs']:raise Refused('packaged owner requires pre-materialized application secrets')
  self.scheduler_control=None
  self.application=Watch(self);self.took={}
  self._phase='RECOVERY_REQUIRED' if self.journal.recovered else 'CLOSED'
  self.front=Front({self.member:27000},bind='::',port=27001,alive=b'{"supervisor":"alive","open":false}')
  from owner_repair import OwnerRepairs
  self.repairs=OwnerRepairs(self)
  from owner_relay import install_dependency_relay
  install_dependency_relay(self)
  from recovery_owner import install as install_recovery
  install_recovery(self)
  self.why='EARLIER_RUN' if self.journal.recovered else 'NEW'
  if self.left_in_order():self.why='EARLIER_RUN_LEFT_IN_ORDER'
  if self.journal.leftovers:say('owner',member=self.member,boot=self.boot,reason='INTERRUPTED_WRITE_PUT_ASIDE',files=self.journal.leftovers)
  self.tell()
 def left_in_order(self):
  from left_in_order import found
  return found(self)
 def req(self,path,headers=None,timeout=3):
  c=http.client.HTTPConnection('127.0.0.1',27000,timeout=timeout)
  try:c.request('GET',path,headers=headers or {});r=c.getresponse();data=r.read(1048577);assert len(data)<=1048576;return r.status,decode(data)
  finally:c.close()
 def ledger_answers(self,seconds):
  """The same reading as the application's own, by the same way, whole and in time."""
  end=time.monotonic()+seconds;c=http.client.HTTPConnection('127.0.0.1',27110,timeout=seconds)
  try:
   c.request('GET','/ledger/entries',headers={'Authorization':'Bearer '+self.env.get('LEDGER_SERVICE_TOKEN','')});r=c.getresponse()
   while r.read1(65536):
    if time.monotonic()>end:return False
   return r.status==200 and time.monotonic()<=end
  except (OSError,http.client.HTTPException):return False
  finally:c.close()
 def audits(self):
  """How many audits SEO has under way. No answer in time is none: that it is silent is asked elsewhere."""
  if self.member!='seo':return 0
  from condition import NOW
  try:return int(self.req('/seo/v1/status',self.headers(),NOW)[1].get('audits_running',0))
  except Refused:raise
  except Exception:return 0
 def headers(self):
  """What the own questions to the application need. A lack is known before anything is shut."""
  prefix=PREFIX[self.member]
  if not self.env.get(prefix+'_SERVICE_TOKEN'):raise Refused('member service token missing')
  h={'Authorization':'Bearer '+self.env[prefix+'_SERVICE_TOKEN']}
  if self.member in ('finance','legal','seo'):h['X-Andre-Approval-Token']=self.env.get(prefix+'_ANDRE_APPROVAL_TOKEN','')
  if self.member=='seo':
   try:h['X-SEO-Caller-Token']=json.loads(self.env['SEO_CALLER_TOKENS'])['dashboard']
   except (KeyError,ValueError,TypeError):raise Refused('member service token missing') from None
  return h
 def ready(self,ordinary=True):
  end=time.monotonic()+READY
  while self.child.poll()is None and time.monotonic()<end:
   try:healthy=self.req('/health')[0]==200
   except Exception:healthy=False
   if healthy:
    if self.member=='compliance' and ordinary:self.current_readiness() # in its reconcile mode it says that it is not ready
    return
   time.sleep(.1)
  raise Refused('native child not ready')
 def current_readiness(self):
  from native_readiness import parse
  child=self.child;nonce=self.child_nonce;epoch=self.epoch
  if child is None or child.poll() is not None:raise Refused('readiness child absent')
  end=time.monotonic()+10 # the line comes through the log's own thread: the application can answer a moment earlier
  while 'PYTHON_NATIVE_READY ' not in self.log.proof() and child.poll()is None and time.monotonic()<end:time.sleep(.05)
  proof=parse(self.log.proof(),child.pid,nonce,self.member,epoch)
  if self.child is not child or child.poll() is not None or self.child_nonce!=nonce or self.epoch!=epoch:raise Refused('readiness child changed')
  return proof
 def initialize(self):
  # Packaged recovery never creates seed state in a lost/empty store.
  # Existing-store application startup performs the complete integrity checks.
  if not any(p.name!=LOCK[self.member] for p in self.source.iterdir()):
   raise Refused('existing application data required; restore first')
 def start(self,initial=False):
  if initial:self.initialize()
  if not initial and log_reconcile.older(self):raise Refused(log_reconcile.OLDER) # nothing is started on it, and nothing declared void
  if self.reconcile:log_reconcile.settle(self) # what stands in the way of the ordinary start
  if self.member=='seo':log_reconcile.take_in(self)
  return self.launch(initial)
 def launch(self,initial,**more):
  if self.relay.boots is None:raise Refused("relay roster not bound")
  self.relay_mode="STARTUP"
  if self.child is not None:raise Refused('duplicate child')
  if initial:self.initialize()
  from left_in_order import used
  used(self) # an application that runs has no note
  os.chown(self.source,10001,10001)
  self.seq+=1;self.child_nonce=secrets.token_hex(16);self.epoch='owner-'+str(self.seq)
  self.log=ChildLog(self.root/('child-'+str(self.seq)+'.log'))
  cmd=['/usr/bin/setpriv','--reuid=10001','--regid=10001','--clear-groups','--no-new-privs','--bounding-set=-all','--inh-caps=-all','--ambient-caps=-all','--']+(['/opt/zbm-maintenance/bin/ledger-server'] if self.member=='ledger' else ['/opt/venv/bin/python','-B','/opt/zbm-maintenance/cold/native_entrypoint.py',self.member,self.epoch])
  child_env={**self.env,'ZBM_STARTUP_PROFILE':'existing-store',**more,'COLD_INSTANCE':self.child_nonce};child_fd=None;parent_fd=None
  if self.member=='compliance' and self.env.get('COMPLIANCE_SCHEDULER_ENABLED','').strip()=='1':
   import socket
   from scheduler_channel import Parent
   parent_fd,child_fd=socket.socketpair();child_env['COLD_SCHEDULER_FD']=str(child_fd.fileno())
   self.scheduler_control=Parent(parent_fd,self.epoch,self.child_nonce)
  try:
   self.child=subprocess.Popen(cmd,env=child_env,stdout=self.log.write,stderr=subprocess.STDOUT,start_new_session=True,pass_fds=(child_fd.fileno(),) if child_fd else ())
   self.log.started()
  except BaseException:
   self.log.close()
   if self.scheduler_control is not None:self.scheduler_control.close();self.scheduler_control=None
   raise
  finally:
   if child_fd is not None:child_fd.close()
  began=time.monotonic();self.ready(not more);self.took['start']=time.monotonic()-began
  from native_privilege import owned_status
  privileges=owned_status(self.child)
  self.application.start()
  self.phase='READY_CLOSED';return {'pid':self.child.pid,'instance':self.child_nonce,'ready':True,'public':'CLOSED','privileges':privileges}
 def stop(self,seconds=40):
  if self.phase!='CLOSED' or self.child is None:raise Refused('stop requires closed owned child')
  end=time.monotonic()+seconds;self.application.quiet();child=self.child;pid=child.pid
  if type(pid)is not int or pid<=0 or child.poll()is not None or os.getpgid(pid)!=pid:raise Refused('owned live process group required')
  os.killpg(pid,signal.SIGTERM);code=child.wait(seconds)
  if not absent(self.child.pid):raise Refused('owned process group survives')
  self.log.finish(max(1,min(10,end-time.monotonic())));text=self.log.proof()
  if self.member=='ledger':
   if code!=0:raise Refused('Ledger nonclean exit')
   proof=ledger_receipt(text,pid)
  else:
   if code!=143:raise Refused('Python nonclean exit')
   proof=python_receipt(text,pid,self.child_nonce,self.member,self.epoch)
  self.log.close()
  if proof.get('audits_cut_off'):say('owner',member=self.member,boot=self.boot,reason='ITS_AUDIT_WAS_INTERRUPTED',audits=proof['audits_cut_off'])
  with self.mutex:self.child=None
  if self.scheduler_control is not None:self.scheduler_control.close();self.scheduler_control=None
  fd=os.open(self.source/LOCK[self.member],os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  with self.mutex:self.guard=fd
  if self.member=='ledger' and decode((self.source/'ledger.jsonl.head').read_bytes())!=proof['head']:raise Refused('locked head mismatch')
  # The application gives up on a write after 5 s, the relay after 30 s: closed first, then every call has to have ended with a known outcome.
  self.relay_mode='CLOSED'
  while not self.relay.settled():
   if self.relay.unknown or time.monotonic()>=end:raise Refused('dependency outcome unresolved')
   time.sleep(.05)
  self.phase='STOPPED_LOCKED';self.clean=proof;self.stopped_inventory=stored(self.source,self.member)
  return {'pid':pid,'native':proof,'source_sha256':hashlib.sha256(canonical(self.stopped_inventory)).hexdigest(),'guard':self.guard_identity()}
 def pause(self):
  """Compliance's own timetable begins nothing more; a run that is under way gets 20 s."""
  if self.scheduler_control is None:return
  try:self.scheduler_control.command('pause')
  except RuntimeError:raise Refused('scheduled work did not end; deploy it again first') from None
 def release_guard(self):
  """Closed and forgotten in one step for everybody who asks: view() holds the same lock. Without it a status question in between was refused, and the coordinator left all five shut."""
  with self.mutex:
   fd=self.guard;self.guard=None
   if fd is not None:os.close(fd)
 def stop_for_good(self):
  """The application ends with its clean receipt and the store's lock is given back; raises if one of both is missing."""
  self.front.close();self.relay_mode='DRAIN';self.pause()
  self.why='STOP';self.phase='CLOSED';result=self.stop();self.release_guard();return result
 def guard_identity(self):
  if self.guard is None or self.child is not None:raise Refused('no stopped guard')
  fd=os.fstat(self.guard);path=(self.source/LOCK[self.member]).stat()
  if (fd.st_dev,fd.st_ino)!=(path.st_dev,path.st_ino):raise Refused('guard replaced')
  return {'device':fd.st_dev,'inode':fd.st_ino}
 def seal(self,run):
  from incident_archive import checked_capacity
  checked_capacity(self.root,self.member,Client('observer','observer.railway.internal',27003,self.token))
  if self.phase!='STOPPED_LOCKED':raise Refused('seal state')
  self.guard_identity()
  if source_inventory(self.source,self.member)!=self.stopped_inventory:raise Refused('stopped source changed')
  from quota_capture import seal
  manifest={'member':self.member,'set_id':run,'files':self.stopped_inventory}
  self.made=int(time.time());self.sealed,self.backup,self.quota_proof=seal(self.source,self.layout.backup,run,self.password,manifest)
  if source_inventory(self.source,self.member)!=self.stopped_inventory:raise Refused('source changed during seal')
  self.phase='SEALED_LOCKED';return self.sealed
 def upload_result(self):
  done=[v['receipt'] for v in self.journal.doc['operations'].values() if v['action']=='upload' and v['phase']=='DONE']
  done.extend(v for v in self.repairs.resolved().values() if v['action']=='upload')
  if len(done)!=1:raise Refused('no exact original or repaired upload')
  return done[0]['result']
 def cleaned(self,t,upload,run):
  """The question changes nothing: without an answer it is asked again."""
  proof=again(lambda:Client('coordinator','coordinator.railway.internal',27002,self.token).call('/status',{'kind':'complete_catalog','run':run}))
  done=t.cleanup(upload,proof);last_good.remember(self.root,proof['locator'],getattr(self,'made',None)) # it was just checked against B2, with this service's own part
  return done
 def effect(self,action,run):
  if action in ('upload','verify_remote','cleanup','retire'):
   if self.phase!='OPEN' or self.child is None or self.child.poll() is not None:raise Refused('transfer requires reopened application')
   from distributed_transfer import Transfer
   from transfer_contract import digest
   if action=='retire':
    done=[v['receipt']['result'] for v in self.journal.doc['operations'].values() if v['action']=='cleanup' and v['phase']=='DONE']
    done.extend(v['result'] for v in self.repairs.resolved().values() if v['action']=='cleanup')
    if len(done)!=1:return (_ for _ in ()).throw(Refused('no exact cleanup'))
    return {'run':run,'catalog_sha256':done[0]['catalog_sha256'],'catalog_snapshot':done[0]['catalog_snapshot']}
   from b2_adapter import of,UPLOAD,VERIFY,CLEANUP
   t=Transfer(self.backup,self.password,self.sealed,self.transport_credentials);began=time.monotonic()
   try:
    if action=='upload':self.took.pop('copy',None);return t.upload()
    done=[self.upload_result()]
    if action=='verify_remote':return t.verify_remote(done[0])
    return self.cleaned(t,done[0],run)
   finally: # the step of the last backup that came nearest to its limit
    now=[int(time.monotonic()-began+.99),of({'upload':UPLOAD,'verify_remote':VERIFY}.get(action,CLEANUP),self.sealed)];self.took['copy']=max(now,self.took.get('copy',[0,1]),key=lambda x:x[0]/x[1])
  if action=='start':return self.start(initial=True)
  if action=='publish':
   require_proved(self)
   if self.phase!='VERIFIED_CLOSED':raise Refused('not verified')
   self.relay_mode='NORMAL'
   if self.scheduler_control is not None:self.scheduler_control.command('resume')
   self.front.open();self.phase='OPEN';return {'public':'OPEN','pid':self.child.pid}
  if action=='close':
   if not self.journal.doc.get('operations'):raise Refused('no run')
   if self.phase=='OPEN':
    source_inventory(self.source,self.member)
    from quota_capture import preflight
    preflight(self.layout.backup,{'member':self.member,'set_id':run,'files':source_inventory(self.source,self.member)})
   if self.phase not in ('OPEN','READY_CLOSED','VERIFIED_CLOSED'):raise Refused('close state')
   self.front.close();self.relay_mode='DRAIN'
   self.pause()
   self.phase='CLOSED';return {'public':'CLOSED','inflight':0}
  if action=='stop':return self.stop()
  if action=='seal':return self.seal(run)
  if action=='restart':
   if self.phase!='SEALED_LOCKED' or not any(x['action']=='seal' and x['phase']=='DONE' for x in self.journal.doc['operations'].values()):raise Refused('no durable seal')
   self.guard_identity()
   if engine.inventory(self.backup/'sealed')!=self.sealed['repository_files'] or (self.backup/'stage').exists():raise Refused('sealed state changed')
   self.release_guard();return self.start()
  if action=='verify':
   h=self.headers();self.ready();began=time.monotonic()
   if self.member=='ledger':code,v=self.req('/ledger/verify',h,CHECK);ok=code==200 and v.get('valid')is True
   elif self.member=='compliance':code,v=200,self.current_readiness();ok=v['integrity_ok']is True and v['ledger_valid']is True
   else:
    code,v=self.req({'finance':'/fin/v1/integrity','legal':'/legal/v1/integrity','seo':'/seo/v1/audit/integrity'}[self.member],h,CHECK) # it reads the whole Ledger: that grows with the business
    ok=code==200 and (v.get('status')=='green' if self.member!='seo' else v['integrity']['ok']is True and v['ledger_valid']is True)
   if not ok:
    exc=Refused('actual integrity refusal') # Finance, Legal and Compliance say the same when they only could not read the Ledger: that is no proof of anything
    raise contradicts(exc) if (self.member,code,v.get('valid'))==('ledger',409,False) or self.member=='seo' and certain(v.get('integrity')) else exc
   self.took['check']=time.monotonic()-began
   self.phase='VERIFIED_CLOSED';return {'pid':self.child.pid,'integrity':v,'public':'CLOSED'}
  raise Refused('unsupported action')
 def ask_coordinator(self,question):return Client('coordinator','coordinator.railway.internal',27002,self.token).call('/status',question)
 def way_back(self):
  """Every step while all five are shut needs an answer of the coordinator (order-permit): it is tried before anybody is shut."""
  try:same(Client('coordinator','coordinator.railway.internal',27002,self.token,1).call('/status',{'kind':'way-back'}))
  except NoAnswer:raise Refused(AWAY) from None
 def view(self,operation=None):
  if self.relay.unknown and not self.fenced:self.why='DEPENDENCY_CALL_IN_DOUBT';self.fenced=True
  child=self.child # one look: a stop sets it to None meanwhile
  if child is not None and child.poll() is not None and self.phase in ('READY_CLOSED','VERIFIED_CLOSED','OPEN'):
   self.why='CHILD_ENDED';self.fenced=True;self.phase='UNKNOWN'
   with self.front.cv:self.front.opened=False
  if self.guard is not None:self.guard_identity()
  resources={n:(Path('/sys/fs/cgroup')/n).read_text() for n in ('memory.current','memory.peak','memory.events','memory.swap.current','pids.current','pids.events') if (Path('/sys/fs/cgroup')/n).exists()}
  return {'talk':TALK,'log_end':log_reconcile.log_end(self),'new_money_held':self.member=='finance' and money_hold.waits(self.root),'held_invoices':money_hold.says(self.root) if self.member=='finance' else None,'unproved':unproved(self.root,self.journal.doc)is not None,'capacity_policy_sha256':fingerprint(),'relay':{'mode':self.relay_mode,'active':self.relay.active,'unknown':self.relay.unknown,'counts':dict(self.relay.counts)},'backup_failure':getattr(self,'backup_failure',None),'last_success':self.journal.doc.get('last_success'),'failure':getattr(self,'failure',None),'resources':resources,'member':self.member,'boot':self.boot,'phase':self.phase,'run':self.journal.doc['run'],'child_pid':child.pid if child else None,'fenced':self.fenced or self.journal.recovered,'in_doubt':self.fenced,'number':self.journal.doc.get('number',0),'busy':bool(self.worker and self.worker.is_alive() or self.repairs.worker and self.repairs.worker.is_alive()),'left_in_order':self.left_in_order()is not None,'names_a_list':log_reconcile.names(self),'application':self.application.says(),'operations':{k:{kk:vv for kk,vv in v.items() if kk!='receipt' or k==operation} for k,v in self.visible_operations().items()}}
 def visible_operations(self):
  ops=dict(self.journal.doc['operations']);old=self.journal.doc.get('last_retirement')
  if old:ops[old['operation']]=old['record']
  return ops
 def dispatch(self,path,body):
  with self.mutex:
   if not isinstance(body,dict) or body.get('member')!=self.member:raise Refused('member binding')
   if self.leaving and path!='/status':raise Refused('owner is leaving')
   if path in ('/rearm','/rearm-status','/rearm-check'):
    from owner_rearm import dispatch
    return dispatch(self,path,body)
   # A step is written down as done a moment before its thread has ended: that is no reason to refuse the next one.
   if path=='/submit' and self.worker and self.worker.is_alive() and all(v.get('phase')!='PENDING' for v in self.journal.doc['operations'].values()):self.worker.join(5)
   if path=='/rearm-close':
    from owner_rearm import load
    v=load(self)
    if set(body)!={'member','boot','identity'} or body['boot']!=self.boot or body['identity']!=v['identity']:raise Refused('rearm close context')
    self.front.close();self.fenced=True;return {'public':'CLOSED'}
   if path in ('/repair','/repair-status') and body.get('command') in ('verify-remote',):raise Refused('legacy transfer repair unsupported for member-v1')
   if path=='/submit' and body.get('action') in ('repaired-archive','repaired-ready'):
    from repaired_owner import dispatch
    return dispatch(self,body)
   if body.get('action')=='recovery-restore':raise Refused('deploy it again with BACKUP_RECOVERY_MODE=1') # an ordinary supervisor restores nothing
   if path=='/submit' and body.get('action')=='start-over':
    require_proved(self)
    from start_over import owner
    return owner(self,body)
   if path=='/submit' and body.get('action')=='metadata-retire':
    if set(body)!={'member','boot','run','action','advance_sha256'} or body['boot']!=self.boot:raise Refused('metadata command context')
    permission=Client('coordinator','coordinator.railway.internal',27002,self.token).call('/status',{'kind':'advance-permit','member':self.member,'boot':self.boot,'run':body['run']})
    if permission['advance_sha256']!=body['advance_sha256']:raise Refused('advance intent changed')
    from metadata_retirement import retire_owner
    return retire_owner(self,permission)
   if path=='/submit' and body.get('action')=='recovery-bootstrap-retire':
    if set(body)!={'action','member','boot','run','proof_sha256'} or body['member']!=self.member or body['boot']!=self.boot or self.phase!='VERIFIED_CLOSED' or self.front.opened or self.child is None or self.child.poll()is not None or self.fenced or self.journal.recovered:raise Refused('closed live recovery retirement required')
    if (self.worker and self.worker.is_alive()) or (self.repairs.worker and self.repairs.worker.is_alive()):raise Refused('recovery work still active')
    from recovery_bootstrap import digest
    proof=Client('coordinator','coordinator.railway.internal',27002,self.token).call('/status',{'kind':'recovery-bootstrap-permit','member':self.member,'boot':self.boot,'run':body['run']})
    if digest(proof)!=body['proof_sha256']:raise Refused('bootstrap permit changed')
    if (self.journal.doc.get('last_recovery')or{}).get('proof')!=proof:self.journal.retire_recovery(proof) # else it is done, and the answer was lost
    return {'member':self.member,'boot':self.boot,'proof_sha256':digest(proof),'state':'RECOVERY_BOOTSTRAP_RETAINED'}
   if path=='/relay-bind':
    if set(body)!={'member','boot','boots'} or body['boot']!=self.boot or self.phase!='CLOSED' or self.child is not None or self.journal.recovered:raise Refused('relay binding phase')
    self.relay.bind(body['boots']);return {'member':self.member,'boot':self.boot,'relay_bound':True}
   if path=='/repair':return self.repairs.submit(body)
   if path=='/repair-status':
    if set(body)!={'member','boot','incident','command'} or body['boot']!=self.boot:raise Refused('repair status context')
    return self.repairs.status(body['incident'],body['command'])
   if path=='/status':
    if body.get('inspect')=='remote_archive':
     run=body.get('run')
     if body.get('boot')!=self.boot or not isinstance(run,str) or not re.fullmatch(r'cold-[0-9a-f]{32}',run):raise Refused('archive context')
     root=self.layout.backup/run/'remote'/'restic'/'sets'/run/self.member
     if not root.is_dir():raise Refused('archive missing')
     return {'member':self.member,'boot':self.boot,'run':run,'files':engine.inventory(root)}
    if body.get('inspect')=='ciphertext':
     if not hasattr(self,'backup'):raise Refused('no retained capture')
     return {'member':self.member,'boot':self.boot,'run':self.journal.doc['run'],'files':engine.inventory(self.backup/'sealed')}
    if body.get('boot')not in ('discover',self.boot):raise Refused('boot binding')
    if body.get('inspect')=='log': # does its volume hold what the coordinator has seen of its log
     return {'member':self.member,'boot':self.boot,'compared':{'reaches':log_reconcile.reaches(self,body.get('known')),'here':log_reconcile.here(self)}}
    if body.get('inspect')=='agrees': # is it of one age with the others: nothing is started for that
     return {'member':self.member,'boot':self.boot,'anchors':log_reconcile.anchors(self)} if self.member=='ledger' else {'member':self.member,'boot':self.boot,'tip':log_reconcile.tip(self),'settles':log_reconcile.settles(self)}
    if body.get('inspect')=='size': # answered over every limit too
     from backup_room import room
     again=log_reconcile.starts_again(self) if self.phase=='OPEN' else None
     return {'member':self.member,'boot':self.boot,'size':room(self),'asked':self.phase=='OPEN','again':None if again is None else {'word':word(Refused(again[0])),'approve':again[1],'events':again[2]}}
    if body.get('inspect')=='capacity':
     same(body);self.way_back()
     from condition import WORKING,NOW,AUDIT
     from incident_archive import checked_capacity
     from backup_room import require
     if self.application.works(NOW)is not False:raise Refused(WORKING)
     if body.get('audits')!='end' and self.audits():raise Refused(AUDIT)
     again=log_reconcile.starts_again(self)
     if again is not None:raise Refused(again[0]) # asked of all five before anybody is shut
     require(self);checked_capacity(self.root,self.member,Client('observer','observer.railway.internal',27003,self.token))
     inventory=source_inventory(self.source,self.member);fs=os.statvfs(self.layout.backup)
     from quota_capture import preflight
     preflight(self.layout.backup,{'member':self.member,'set_id':'cold-'+'0'*32,'files':inventory})
     entries=list(self.layout.backup.rglob('*'))
     if any(p.is_symlink() for p in entries) or len(entries)>8192 or sum(p.stat().st_size for p in entries if p.is_file())>capture_bytes(self.member):raise Refused('retained two-cycle backup envelope')
     if fs.f_bavail*fs.f_frsize<4*1048576 or fs.f_favail<512:raise Refused('backup headroom')
     result=self.view(body.get('operation'));result['capacity']={'source_bytes':sum(x['bytes'] for x in inventory.values()),'source_files':len(inventory),'available_bytes':fs.f_bavail*fs.f_frsize,'available_inodes':fs.f_favail};return result
    result=self.view(body.get('operation'));result['quota_proof']=getattr(self,'quota_proof',None);return result
   if set(body)!={'member','boot','run','action','operation'} or body['boot']!=self.boot:raise Refused('exact command context')
   if not isinstance(body['run'],str) or not re.fullmatch(r'cold-[0-9a-f]{32}',body['run']) or body['operation']not in tuple(body['run']+':'+self.member+':'+body['action']+':'+str(i) for i in (1,2)):raise Refused('run operation identity')
   if self.fenced or self.journal.recovered:raise Refused('owner fenced')
   if body['action']not in ('start','verify','publish','close','stop','seal','restart','upload','verify_remote','cleanup','retire'):raise Refused('fixed action')
   if body['operation'] in self.visible_operations():return self.view(body['operation']) # it has it: the same order once more only hears how far it is
   if self.worker and self.worker.is_alive() or self.repairs.worker and self.repairs.worker.is_alive():raise Refused(ACTIVE)
   copy=unproved(self.root,self.journal.doc)
   if copy is not None and body['action']not in ('start','verify'):raise Refused(UNPROVED)
   waits=Client('coordinator','coordinator.railway.internal',27002,self.token).call('/status',{'kind':'order-permit','order':body}) # it refuses what nobody waits for
   if copy is not None and (not copy or waits.get('recovers')!=copy):raise Refused(UNPROVED) # only a recovery of exactly this copy starts and checks it
   if not self.journal.begin(body['run'],body['operation'],body['action'],resolved=self.repairs.resolved()):return self.view(body.get('operation'))
   def invoke():
    self.why=body['action'].upper()
    try:
     receipt=self.effect(body['action'],body['run'])
     with self.mutex:
      if body['action']=='retire':self.journal.retire(receipt,body['operation'],resolved=self.repairs.resolved())
      else:self.journal.finish(body['operation'],{'member':self.member,'boot':self.boot,'run':body['run'],'action':body['action'],'result':receipt})
    except BaseException as exc:
     if body['action'] in ('upload','verify_remote','cleanup','retire'):
      # Backup uncertainty after reopen cannot mutate business admission.
      with self.mutex:
       allowed={'MEMBER_SCHEMA','MEMBER_BINDING','PROOF_SCHEMA','COMPLETE_CATALOG','OWN_SEAL_BINDING','LOCATOR_BINDING','CLEANUP_ALREADY_ATTEMPTED','CLEANUP_UNCERTAIN','LOCAL_SOURCE_MISMATCH','OWN_UPLOAD_BINDING','catalog durable binding','catalog context unavailable','catalog unpublished','control outcome unavailable','fixed catalog status','operation pending or exhausted','receipt bound'}
       code=str(exc) if str(exc) in allowed else 'UNCLASSIFIED_REFUSAL'
       self.backup_failure={'refusal_code':code,'run':body['run'],'action':body['action'],'type':type(exc).__name__,'retry':'operator resolution required'}
       try:self.journal.fail_backup(body['operation'],self.backup_failure)
       except BaseException:pass  # Original PENDING remains; no false completion.
      return
     self.lost(exc)
   self.worker=threading.Thread(target=invoke,name='native-owner-operation',daemon=False);self.worker.start();return self.view(body.get('operation'))
 def cleanup(self):
  # Asked to end while open and idle: end in good order and leave the note. The
  # platform kills after 45 s; what does not fit leaves no note and stays shut.
  try:
   from left_in_order import leave
   leave(self,38)
  except BaseException as exc:self.why='NO_NOTE_'+word(exc);self.tell()
  # Fixture/host termination is not a clean stop receipt or repair authority.
  try:self.front.close()
  except BaseException:pass
  if self.child and self.child.poll()is None:
   self.child.terminate()
   try:self.child.wait(40)
   except subprocess.TimeoutExpired:os.killpg(self.child.pid,signal.SIGKILL);self.child.wait(3)
  if self.scheduler_control is not None:self.scheduler_control.close();self.scheduler_control=None
  if self.guard is not None:os.close(self.guard);self.guard=None
  from owner_relay import close_dependency_relay
  close_dependency_relay(self)
  self.front.stop();self.repairs.close();self.journal.close()
def main():
 raw=sys.stdin.buffer.readline(65537)
 if len(raw)>65536:raise Refused('input bound')
 config=decode(raw);owner=Owner(config);server=Server(('::',27002),owner.token,owner.dispatch)
 def stop(*_):raise KeyboardInterrupt
 signal.signal(signal.SIGTERM,stop)
 try:server.serve_forever(poll_interval=.1)
 finally:server.server_close();owner.cleanup()
if __name__=='__main__':main()
