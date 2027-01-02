"""Explicitly enabled fixed coordinator, observer or trigger. No provider test mode."""
import os,sys,signal,threading,time,re
from pathlib import Path
from datetime import datetime,timezone
ROLES={'coordinator','observer','trigger','repair','recover','recover-trigger','recovery','test-alert'}
REPAIRS={'inspect','retry-upload','finish-cleanup','recover-catalog','finish-repaired-run','reopen','end-backup'}
SHOWN='[0-9a-f]{64}|from-[1-9][0-9]{0,5}' # the digest of what was shown, or the rows from there on
ROOT={'coordinator','observer','recover'} # they own the volume's control folder
OPENS={'inspect','reopen','end-backup'} # typed by a person, wherever that person is
class Refused(ValueError):pass
class NoStripeKey(Refused):
 """Everything is there but the key of Stripe. rest: the configuration without it. It is needed for a recovery, and never to open what was recovered."""

def give_up_root(argv):
 """The image starts as root; whatever is not one of the three, also a word that is no role, goes on as 10001 for good. Called by the launcher only: it changes the whole process."""
 if os.getuid()!=0 or argv and argv[0]in ROOT:return
 os.setgroups([]);os.setresgid(10001,10001,10001);os.setresuid(10001,10001,10001)
 if os.getresuid()!=(10001,)*3 or os.getresgid()!=(10001,)*3 or os.getgroups():raise Refused('explicit supervisor root profile required')

def configuration(env,argv):
 if not argv or argv[0]not in ROLES or env.get('BACKUP_LAUNCH_ENABLED')!='1':raise Refused('explicit fixed role required')
 run=argv[2] if len(argv)==3 and argv[:2]==['repair','end-backup'] and re.fullmatch('cold-[0-9a-f]{32}',argv[2]) else None
 if run:argv=argv[:2]
 if argv[0]=='recovery':
  if argv[1:]not in (['report'],['check']) and not (len(argv)==3 and argv[1]=='yes' and re.fullmatch('[0-9a-f]{64}',argv[2])) and not (len(argv)in (3,4) and re.fullmatch({**dict.fromkeys(('page','void'),'fin-inv-[0-9A-Z]{26}'),**dict.fromkeys(('settled','settled-undo'),'(pi|cs)_[A-Za-z0-9_]{1,250}')}.get(argv[1],'(?!)'),argv[2]) and (len(argv)==3 or re.fullmatch(SHOWN,argv[3]))) and not (len(argv)in (2,3) and argv[1]=='line' and (len(argv)==2 or re.fullmatch(SHOWN,argv[2]))):raise Refused('fixed role/command required')
 elif len(argv)!=(2 if argv[0]in ('repair','test-alert') else 1) or (argv[0]=='repair' and argv[1]not in REPAIRS) or (argv[0]=='test-alert' and re.fullmatch('[1-9][0-9]{0,3}',argv[1])is None):raise Refused('fixed role/command required')
 role=argv[0];token=env.get('BACKUP_COORD_TOKEN','')
 if not re.fullmatch('[0-9a-f]{64}',token):raise Refused('dedicated coordination credential required')
 result={'role':role,'token':token}
 if role=='repair':result['command']=argv[1]
 if run:result['run']=run
 if role=='test-alert':result['number']=int(argv[1])
 if role=='recovery':result['words']=argv[1:]
 if role in ('test-alert','recovery') or role=='repair' and argv[1]in OPENS:return result # only the token is used: it may be typed inside the container of the coordinator or the observer
 if role in ('coordinator','recover'):
  from capacity_policy import parse
  policy=parse(env.get('BACKUP_CAPACITY_POLICY'))
  from capacity_policy import require_application_recovery
  try:require_application_recovery(policy)
  except ValueError:
   if role=='recover':raise
   raise Refused('a backup limit is higher than recover can open') from None # said now, not in an emergency
  pw=env.get('BACKUP_RESTIC_PASSWORD','');kid=env.get('BACKUP_B2_KEY_ID','');key=env.get('BACKUP_B2_APPLICATION_KEY','')
  if any(not 1<=len(v)<=4096 or any(ord(c)<33 or ord(c)>126 for c in v) for v in (pw,kid,key)) or len({token,pw,kid,key})!=4:raise Refused('distinct supervisor credentials required')
  result.update(password=pw,credentials={'key_id':kid,'key':key})
  if role=='recover':
   stripe=env.get('BACKUP_RECOVERY_STRIPE_KEY','')
   if not re.fullmatch(r'[sr]k_(test|live)_[A-Za-z0-9_]{1,256}',stripe) or stripe in (token,pw,kid,key):exc=NoStripeKey('fixed distinct recovery inputs required');exc.rest=result;raise exc
   result['stripe_key']=stripe
 elif role=='observer':
  raw=env.get('BACKUP_FIRST_DUE_UTC_SECONDS','')
  if not raw.isdecimal() or not 0<=int(raw)<=253402214399:raise Refused('fixed first due required')
  result['first_due']=int(raw)
 elif any(env.get(k) for k in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN')):
  raise Refused('operator/trigger must not possess provider credentials')
 if role=='recover-trigger':
  from recovery_operator import request_from_text
  result['request'],result['about']=request_from_text(env.get('BACKUP_RECOVERY_REQUEST',''))
 return result

def volume():
 root=Path('/volume')
 if root.is_symlink() or not root.is_dir() or root.resolve()!=root:raise Refused('fixed persistent volume required')
 for name in ('control','backup'):
  p=root/name
  if p.is_symlink():raise Refused('volume alias')
  p.mkdir(mode=0o700,exist_ok=True)
 return root

def say_refused(exc):
 from supervisor_log import refused
 role=sys.argv[1] if len(sys.argv)>1 and sys.argv[1]in ROLES else None
 if getattr(exc,'says',None):print(exc.says,flush=True)
 refused({'recover':'coordinator'}.get(role,role),exc,member=getattr(exc,'member',None))

def main(env=None,argv=None):
 env=dict(os.environ if env is None else env);argv=sys.argv[1:] if argv is None else argv
 try:c=configuration(env,argv)
 except NoStripeKey as exc:
  from recovery_service import over
  if os.getuid()!=0 or not over(volume()/'control'):raise
  c=exc.rest # the recovery of this volume is over: it opens as the coordinator would, compares nothing, and that is told every day
 if c['role'] in ('coordinator','recover'):
  from capacity_policy import initialize
  initialize(env,required=True)
 from owner_wire import Client
 if c['role']=='recover':
  if os.getuid()!=0:raise Refused('explicit supervisor root profile required')
  from recovery_service import run,over
  if not over(volume()/'control'):return run(c)
 if c['role']=='recover-trigger':
  from recovery_operator import wait_result
  from owner_wire import canonical
  client=Client('coordinator','coordinator.railway.internal',27002,c['token'])
  print(c['about'],flush=True)
  try:print(canonical(wait_result(client,c['request'])).decode(),flush=True)
  except Exception as exc:
   if hasattr(exc,'status'):print(canonical(exc.status).decode(),flush=True) # state and why
   raise
  return 0
 if c['role']=='recovery':
  import json
  from recovery_operator import ask
  said=ask(Client('coordinator','coordinator.railway.internal',27002,c['token']),c['words']);print(json.dumps(said,indent=1),flush=True)
  return 3 if c['words'][0]=='check' and (said['check']or{}).get('state')!='COMPARED' else 0 # nothing was compared: what is printed is older
 if c['role']=='test-alert':
  from owner_wire import canonical
  client=Client('observer','observer.railway.internal',27003,c['token'])
  client.call('/submit',{'action':'test-alert','number':c['number']});end=time.monotonic()+90
  while True:
   v=client.call('/status',{'kind':'test_alert','number':c['number']})
   if v['delivery']!='PENDING' or time.monotonic()>end:break
   time.sleep(1)
  print(canonical(v).decode(),flush=True)
  return 0 if v['delivery']=='ACCEPTED' else 3
 if c['role']=='repair':
  from repair_cli import operator_command
  from owner_wire import canonical
  client=Client('coordinator','coordinator.railway.internal',27002,c['token'])
  print(canonical(operator_command(client,c['command'],*([c['run']] if 'run' in c else []))).decode(),flush=True)
  return 0
 if c['role']=='trigger':
  client=Client('coordinator','coordinator.railway.internal',27002,c['token'],8) # the coordinator asks the observer and the five for it
  end=time.monotonic()+600 # an owner that restarts at this moment is back in a minute; the observer tells after 15
  while True:
   try:
    status=client.call('/status',{'kind':'scheduled_backup'});due=status['observer']['monitoring']['expected_due']
    if type(due)is not int:raise Refused('armed schedule unavailable')
    blocked=status.get('blocked');ahead=due-int(time.time())
    if ahead>0 and blocked is None:
     if ahead<=86400+900 or status['observer'].get('current')is None:return 0 # two days at most: could_book
     blocked='THE_DUE_IS_FURTHER_AHEAD_THAN_A_DAY' # some clock is or was wrong
    if blocked in ('A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS','THE_DUE_IS_TOO_FAR_AHEAD','THE_DUE_IS_FURTHER_AHEAD_THAN_A_DAY') or blocked and time.monotonic()>end:print('BACKUP_TRIGGER_DUE_IS_BLOCKED '+blocked,file=sys.stderr);return 3
    if ahead>0:time.sleep(15);continue # the coordinator may still end it by itself
    answer=client.call('/submit',{'kind':'scheduled_backup','due':due})
    if answer.get('accepted') or answer.get('completed') or answer.get('active'):return 0
    if time.monotonic()<=end:time.sleep(15);continue # booked, and the coordinator was cut off: it takes that back by itself
    print('BACKUP_TRIGGER_DUE_IS_BLOCKED',file=sys.stderr);return 3 # an earlier backup failed or broke off; the observer tells every day which command ends it
   except RuntimeError:
    if time.monotonic()>end:raise
   time.sleep(15)
 if os.getuid()!=0:raise Refused('explicit supervisor root profile required')
 root=volume();stop=threading.Event()
 for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
 if c['role']=='observer':
  from observer_control import Control
  from monitor_sender import Sender
  from cold_alerts import Alerts
  sender=Sender.from_environment(env)
  control=Control(root/'control/monitor.sqlite',c['token'],first_due=c['first_due'],cadence=86400,grace=900)
  from supervisor_log import say,word
  say('observer',reason='ARMED',expected_due=control.dispatch('/status',{'kind':'monitor_status'})['monitoring']['expected_due'])
  alerts=Alerts(control,root/'control/outbox',sender.profile,sender);srv=control.server();thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
  try:
   told=None;good=at=time.monotonic()
   while not stop.wait(1):
    try:alerts.tick(datetime.now(timezone.utc));trouble=None;good=time.monotonic()
    except Exception as exc:
     trouble=word(exc) # one event that cannot be told ends neither the watch nor the next backup
     if time.monotonic()-good>600:raise # but ten minutes of it end this program, and the platform tells that
    if trouble!=told or trouble and time.monotonic()-at>=60:say('observer',reason='ALERTS_REFUSED_'+trouble if trouble else 'ALERTS_GO_ON');at=time.monotonic()
    told=trouble
  finally:srv.shutdown();srv.server_close();thread.join(3);control.close()
 else:
  from coordinator import Coordinator
  from intake_gateway import server
  from recovery_service import begun
  if begun(root/'control'):raise Refused('this volume holds a recovery that is not over; use the role recover')
  retained=(root/'control/run.json').exists()
  co=Coordinator(root/'control',c['token'],c['password'],recover=retained,transport_credentials=c['credentials']);co.stripe_key=c.get('stripe_key')
  srv=server(co.front);thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
  try:
   # A new run, a first start that never opened anything, or five owners that are
   # still open: co.begin. Every other retained state stays shut, and the
   # supported operator command must establish its own evidence.
   co.begin(retained)
   from self_open import SelfOpen,EVERY
   watch=SelfOpen(co)
   while not stop.wait(EVERY):watch.look()
  finally:
   co.front.close();srv.shutdown();srv.server_close();thread.join(3)
   co.catalog_server.shutdown();co.catalog_server.server_close()
 return 0
if __name__=='__main__':
 try:raise SystemExit(main())
 except Exception as exc:
  say_refused(exc);print('BACKUP_ADMIN_REFUSED',file=sys.stderr);raise SystemExit(2)
