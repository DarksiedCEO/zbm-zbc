"""Explicit restore boot before normal Owner construction.

Only the existing dedicated authenticated control listener is used. A try that broke off may be followed by another one for exactly the same copy, until this
service has been opened (restore_again.py decides by the volume); a person gives it, nothing here begins one by itself.
"""
import hashlib,os,re,secrets,signal,threading,time,fcntl
from pathlib import Path
from owner_wire import Server,canonical,decode,Refused,TALK
from cold_front import Front
from contradiction import marked
from supervisor_log import say,word
import restore_again
BUSY='the restore before is still at work; give it a minute'
class RestoreBoot:
 def __init__(self,cfg,*,root,restore,construct,prerequisites,front):
  from owner import validate_config
  validate_config(cfg)
  self.cfg=cfg;self.root=Path(root);self.member=cfg['member'];self.boot=secrets.token_hex(16);self.restore=restore;self.construct=construct;self.prerequisites=prerequisites;self.front=front;self.owner=None;self.lock=threading.RLock();self.worker=None;self.record=None;self.turns=[]
 def dispatch(self,path,body):
  if body.get('action')!='recovery-restore':
   if self.owner is None:self.ordinary()
   return self.owner.dispatch(path,body) # not under the lock: it asks the coordinator, and has a lock of its own
  with self.lock:
   base={'action','member','boot','locator'}
   if body.get('member')!=self.member:raise Refused('restore member')
   from packaged_restore import selection
   locator=body.get('locator');selection({'locator':locator,'cutoff_utc':'1970-01-01T00:00:00Z'})
   if path=='/status' and body.get('boot')=='discover' and set(body)==base:
    if self.worker and self.worker.is_alive():raise Refused(BUSY)
    restore_again.look(self.root,self.member,locator);return {'talk':TALK,'member':self.member,'boot':self.boot,'phase':'RESTORE_WAIT'}
   if body.get('boot')!=self.boot:raise Refused('restore boot changed')
   if set(body)!=base|{'operation','try'} or not re.fullmatch('[0-9a-f]{32}',str(body['try'])):raise Refused('restore submit schema')
   identity='restore-'+hashlib.sha256(canonical({'member':self.member,'locator':locator})).hexdigest()
   if body['operation']!=identity:raise Refused('restore operation binding')
   if self.turns and body['try']==self.turns[-1]:return dict(self.record) # one attempt for one try; the same order once more only hears how far it is
   if path!='/submit':raise Refused('restore status identity')
   if body['try']in self.turns:raise Refused('an order of an earlier try')
   if self.worker and self.worker.is_alive():raise Refused(BUSY)
   restore_again.look(self.root,self.member,locator) # a no begins nothing
   self.turns.append(body['try']);self.record={'state':'PENDING','operation':identity}
   self.worker=threading.Thread(target=self.work,args=(locator,identity),name='fixed-member-restore',daemon=False);self.worker.start();return {'state':'PENDING','operation':identity}
 def work(self,locator,identity):
  try:
   if self.owner is None:ended=lambda:None # nothing of an application was started in this container
   else:ended=self.end()
   if restore_again.put_away(self.root,self.member,locator,ended)!='FRESH':say('owner',member=self.member,boot=self.boot,reason='BROKEN_RESTORE_PUT_AWAY')
   credentials={'key_id':self.cfg['transport_credentials']['key_id'],'application_key':self.cfg['transport_credentials']['key']}
   receipt=self.restore(self.member,self.cfg['backup_password'],credentials,locator)
   if receipt.get('member')!=self.member or receipt.get('set_id')!=locator['set_id'] or receipt.get('catalog_snapshot')!=locator['snapshot'] or receipt.get('catalog_sha256')!=locator['catalog_sha256'] or receipt.get('application_start')!='NOT_PERFORMED':raise Refused('member restore receipt')
   owner=self.begin()
   with self.lock:self.record={'state':'DONE','operation':identity,'receipt':receipt,'owner_boot':owner.boot}
  except BaseException as exc:
   with self.lock:self.record={'state':'UNKNOWN','operation':identity,'why':told(exc),'contradiction':marked(exc)}
 def begin(self):
  """No business dispatch occurred: the fixed intake is released for the owner."""
  self.prerequisites(self.cfg)
  if self.front is not None:self.front.stop();self.front=None
  owner=self.construct(self.cfg)
  with self.lock:self.owner=owner
  restore_again.publish(self.root/'control'/restore_again.OWNER,canonical({'member':self.member,'boot':owner.boot}));return owner
 def ordinary(self):
  """It restarted after everything was proved and before its first opening: the coordinator that asks an ordinary question gets an ordinary owner, which stays
  shut until a person gives reopen. The control file has last_recovery only with the permit of a coordinator that has reconciled everything."""
  with self.lock:
   if self.owner is not None:return
   try:proved=type(decode(restore_again.read(self.root/'control'/restore_again.JOURNAL,524288)).get('last_recovery'))is dict and not restore_again.unfinished(self.root)
   except (OSError,Refused,AttributeError):proved=False
   if not proved or self.worker and self.worker.is_alive():
    if (self.root/'control'/restore_again.INTENT).exists():raise Refused(restore_again.UNPROVED)
    raise Refused(restore_again.EMPTY)
   self.begin()
 def end(self):
  """The application and the supervisor of the broken try. -> what proves that they have ended. Its store is thrown away: no clean stop is needed."""
  from owner import absent
  from backend_quiescence import require_quiescent
  o=self.owner;end=time.monotonic()+30
  if o.front.opened or o.phase=='OPEN':raise Refused(restore_again.OPENED)
  with o.mutex:o.leaving=True # it begins nothing any more
  pids=set()
  while True: # a start that is under way ends as soon as its application has
   child=o.child
   if child is not None:
    pids.add(child.pid)
    if not absent(child.pid):os.killpg(child.pid,signal.SIGKILL)
    child.poll()
   if (child is None or child.poll()is not None) and not (o.worker and o.worker.is_alive()) and all(absent(p) for p in pids):break
   if time.monotonic()>end:raise Refused(restore_again.RUNS)
   time.sleep(.05)
  def ended():
   require_quiescent()
   if not all(absent(p) for p in pids) or o.child is not None and o.child.poll()is None:raise Refused(restore_again.RUNS)
  ended()
  with self.lock:self.owner=None # whatever happens now, nobody asks it again; what it may still hold keeps its lock, and then nothing is put away
  o.cleanup();return ended
def told(exc):
 """Never empty, never a value: the refusals of a restore are fixed texts (test_a_whole_role), of anything else only its kind is told."""
 no=('UNCLASSIFIED_REFUSAL','UNEXPECTED');said=next((x for x in (getattr(exc,'owner_says',None),word(exc)) if x and x not in no),None) # first what the service itself said
 if said is None:said=re.sub('[^A-Z0-9]+','_',str(getattr(exc,'code',None)or exc if type(exc).__name__.endswith('Refused') else type(exc).__name__).upper()).strip('_')
 return said[:70] or 'UNEXPECTED'

def over(root,member):
 """This volume holds its own finished restore, and its service was opened after it: an ordinary owner goes on, whatever BACKUP_RECOVERY_MODE still says.
 The control file gets last_recovery only with the permit of a coordinator that has reconciled everything; a publication, a reopening or a backup comes only after
 that. It opens nothing: an owner that comes up stays shut until a coordinator opens it, and the one of a recovery that did not end is LOCKED."""
 from metadata_retirement import read
 try:
  control=Path(root)/'control';j=decode(read(control/'owner-state.json',524288));restored=decode(read(control/'member-restore-complete.json'))
  recovered=j['last_recovery']['proof']
  opened=j.get('last_success') or j.get('number') or any(v['action']=='publish' and v['phase']=='DONE' for v in j['operations'].values())
  return bool(opened) and {j['member'],recovered['member'],restored['member']}=={member}
 except (OSError,Refused,ValueError,KeyError,TypeError,AttributeError):return False
def run(cfg):
 from capacity_policy import require_loaded_application_recovery
 require_loaded_application_recovery()
 from member_restore import restore_member
 from owner import Owner
 from cold_config import prerequisites
 from volume_layout import Layout,member_root
 cfg=dict(cfg)
 if cfg.pop('recovery',None)is not True:raise Refused('explicit recovery boot required')
 root=member_root(cfg['member'],cfg['app_env']);layout=Layout(root,cfg['member'])
 def restore_here(member,password,credential,locator):
  return restore_member(member,password,credential,locator,volume_root=str(root))
 fd=os.open(Path('/run/recovery-boot.lock'),os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
 fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);os.write(fd,b'recovery boot: one in this container\n');os.fsync(fd)
 front=Front({cfg['member']:27000},bind='::',port=27001)
 boot=RestoreBoot(cfg,root=root,restore=restore_here,construct=Owner,prerequisites=prerequisites,front=front)
 server=Server(('::',27002),cfg['coord_token'],boot.dispatch)
 def stop(*_):raise KeyboardInterrupt
 signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
 try:server.serve_forever(poll_interval=.1)
 finally:
  server.server_close()
  if boot.worker and boot.worker.is_alive():boot.worker.join(125)
  if boot.worker and boot.worker.is_alive():os._exit(75) # process exit; no clean receipt or retry claim
  if boot.owner:boot.owner.cleanup()
  elif boot.front is not None:front.stop()
  os.close(fd)
 return 0
