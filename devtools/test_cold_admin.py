from pathlib import Path
import os
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'deploy/docker/maintenance/cold'))
import unittest
from admin_entrypoint import configuration,Refused
class Config(unittest.TestCase):
 def test_disabled(self):
  with self.assertRaises(Refused):configuration({},['coordinator'])
 def test_trigger_no_provider_keys(self):
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64}
  self.assertEqual(configuration(env,['trigger'])['role'],'trigger')
  for k in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY'):
   with self.assertRaises(Refused):configuration(dict(env,**{k:'secret'}),['trigger'])
 def test_every_role_but_three_gives_root_up(self):
  import subprocess
  if os.getuid()!=0:self.skipTest('needs root')
  cold=str(Path(__file__).resolve().parents[1]/'deploy/docker/maintenance/cold')
  say='import os,sys;sys.path.insert(0,sys.argv[1]);from admin_entrypoint import give_up_root;give_up_root(sys.argv[2:]);print(os.getresuid(),os.getresgid(),os.getgroups())'
  for argv,uid in ((['coordinator'],0),(['observer'],0),(['recover'],0),(['trigger'],10001),(['repair','reopen'],10001),(['test-alert','1'],10001),(['recover-trigger'],10001),([],10001),(['x','coordinator'],10001)):
   out=subprocess.run([sys.executable,'-B','-c',say,cold,*argv],capture_output=True,text=True,check=True,preexec_fn=lambda:os.setgroups([0])).stdout
   self.assertEqual(out.strip(),f'{(uid,)*3} {(uid,)*3} '+('[0]' if uid==0 else '[]'),argv)
 def test_fixed_schedule(self):
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,'BACKUP_FIRST_DUE_UTC_SECONDS':'1793746800'}
  self.assertEqual(configuration(env,['observer'])['first_due'],1793746800)
  for raw in ('-1','tomorrow','999999999999999'):
   with self.assertRaises(Refused):configuration(dict(env,BACKUP_FIRST_DUE_UTC_SECONDS=raw),['observer'])
 def test_coordinator_credentials(self):
  env={'BACKUP_CAPACITY_POLICY':__import__('json').dumps({'version':1,'sources':{m:(2097152 if m in ('ledger','compliance') else 524288) for m in ('ledger','finance','legal','compliance','seo')}}),'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,'BACKUP_RESTIC_PASSWORD':'pw','BACKUP_B2_KEY_ID':'id','BACKUP_B2_APPLICATION_KEY':'key'}
  self.assertEqual(configuration(env,['coordinator'])['credentials']['key_id'],'id')
  with self.assertRaises(Refused):configuration(dict(env,BACKUP_RESTIC_PASSWORD='key'),['coordinator'])
 def test_repair_fixed_command_without_provider_credentials(self):
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64}
  self.assertEqual(configuration(env,['repair','finish-cleanup'])['command'],'finish-cleanup')
  for command in ('rearm-idle','resume-originals','resume-sealed','finish-advance','force-unlock','/bin/sh','latest',''):
   with self.assertRaises(Refused):configuration(env,['repair',command])
  for key in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY'):
   with self.assertRaises(Refused):configuration(dict(env,**{key:'not-needed'}),['repair','retry-upload'])
 def test_the_commands_that_a_person_types_inside_a_container(self):
  """R30-NEM-6: beside the provider keys of the coordinator or the observer. Only the token is taken."""
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,**{k:'not-needed' for k in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY')}}
  self.assertEqual(configuration(env,['repair','reopen']),{'role':'repair','token':'a'*64,'command':'reopen'})
  self.assertEqual(configuration(env,['repair','inspect']),{'role':'repair','token':'a'*64,'command':'inspect'})
  self.assertEqual(configuration(env,['test-alert','3']),{'role':'test-alert','token':'a'*64,'number':3})
 def at_once(self,env,status):
  """Before a first backup the due may be any day; afterwards a due more than a day ahead means that a clock is or was wrong."""
  from unittest.mock import patch,Mock
  import admin_entrypoint
  for due,current,blocked,ends in ((100+10*86400,None,None,0),(100+10*86400,{'due':1},None,3),(100+86400,{'due':1},None,0),(100+3600,{'due':1},'A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS',3),(100+10*86400,None,'A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS',3),(100+10*86400,None,'THE_DUE_IS_TOO_FAR_AHEAD',3)):
   client=Mock();client.call.return_value={'observer':{'monitoring':{'expected_due':due},'current':current},'blocked':blocked}
   with self.subTest(due=due,current=current,blocked=blocked),patch('owner_wire.Client',return_value=client),patch.object(admin_entrypoint,'time',Mock(time=lambda:100,monotonic=lambda:0.0)):
    self.assertEqual(admin_entrypoint.main(env,['trigger']),ends);client.call.assert_called_once()
 def test_the_trigger_waits_for_a_business_that_opens_again(self):
  from unittest.mock import patch,Mock
  import admin_entrypoint
  from owner_wire import Refused as Told
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64};status={'observer':{'monitoring':{'expected_due':1}}}
  self.at_once(env,status)
  for answers,times,ends in (([status,{'accepted':True}],0,0),([status,Told('no'),status,Told('no'),status,{'active':True}],2,0),([status,{'completed':True}],0,0),([dict(status,blocked='A_BACKUP_FAILED_AND_BLOCKS_ALL_OTHERS')],0,3),([dict(status,blocked='A_BOOKING_HAS_NOT_ENDED'),{'accepted':True}],0,0),([dict(status,blocked='A_BOOKING_HAS_NOT_ENDED'),{'accepted':False}]*42,41,3),([dict(status,failure=None),{'accepted':False,'recovery_required':True},status,{'accepted':True}],1,0),([Told('no')]*99,41,None)):
   client=Mock();client.call.side_effect=answers;clock=[0.0];slept=[]
   def sleep(s,clock=clock,slept=slept):clock[0]+=s;slept.append(s)
   with patch('owner_wire.Client',return_value=client),patch.object(admin_entrypoint,'time',Mock(time=lambda:100,monotonic=lambda clock=clock:clock[0],sleep=sleep)):
    if ends is None:
     with self.assertRaises(Told):admin_entrypoint.main(env,['trigger'])
    else:self.assertEqual(admin_entrypoint.main(env,['trigger']),ends)
   self.assertEqual(len(slept),times)
 def test_repair_calls_only_fixed_private_coordinator(self):
  from unittest.mock import patch,Mock
  import io
  from contextlib import redirect_stdout
  from admin_entrypoint import main
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64}
  client=Mock();out=io.StringIO()
  with patch('owner_wire.Client',return_value=client) as factory,patch('repair_cli.operator_command',return_value={'phase':'RESOLVED'}) as operation,redirect_stdout(out):
   self.assertEqual(main(env,['repair','finish-cleanup']),0)
  factory.assert_called_once_with('coordinator','coordinator.railway.internal',27002,'a'*64)
  operation.assert_called_once_with(client,'finish-cleanup')
  self.assertNotIn('a'*64,out.getvalue())
  self.assertIn('RESOLVED',out.getvalue())
 def recovery_env(self):
  return {'BACKUP_CAPACITY_POLICY':__import__('json').dumps({'version':1,'sources':{m:(2097152 if m in ('ledger','compliance') else 524288) for m in ('ledger','finance','legal','compliance','seo')}}),'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,'BACKUP_RESTIC_PASSWORD':'pw','BACKUP_B2_KEY_ID':'id','BACKUP_B2_APPLICATION_KEY':'key','BACKUP_RECOVERY_STRIPE_KEY':'_'.join(('sk','test','disposable')),'FIN_SERVICE_TOKEN':'b'*64,'FIN_RAIL_GATEWAY_CALLER_TOKEN':'c'*64}
 def test_recover_requires_protected_existing_inputs(self):
  env=self.recovery_env();c=configuration(env,['recover'])
  self.assertEqual(c['stripe_key'],env['BACKUP_RECOVERY_STRIPE_KEY']);self.assertNotIn('gateway_auth',c)
  for key in ('BACKUP_RECOVERY_STRIPE_KEY','BACKUP_B2_APPLICATION_KEY'):
   missing=dict(env);missing.pop(key)
   with self.assertRaises(Refused):configuration(missing,['recover'])
  with self.assertRaises(Refused):configuration(dict(env,BACKUP_RECOVERY_STRIPE_KEY=env['BACKUP_B2_APPLICATION_KEY']),['recover'])
 def test_recover_dispatch_requires_root_and_persistent_service(self):
  from unittest.mock import patch
  from admin_entrypoint import main
  env=self.recovery_env()
  with patch('admin_entrypoint.os.getuid',return_value=10001),patch('recovery_service.run') as run:
   with self.assertRaises(Refused):main(env,['recover'])
   run.assert_not_called()
  with patch('admin_entrypoint.os.getuid',return_value=0),patch('admin_entrypoint.volume') as volume,patch('recovery_service.run',return_value=2) as run:
   self.assertEqual(main(env,['recover']),2)
   volume.assert_called_once_with()
   self.assertEqual(run.call_args.args[0]['token'],'a'*64)
 def test_recovery_trigger_fixed_target_and_nonsecret_result(self):
  from unittest.mock import patch,Mock
  from contextlib import redirect_stdout
  import io,json
  from admin_entrypoint import main
  from b2_catalog import CATBASE
  run='cold-'+'a'*32
  locator={'schema':'b2-catalog-locator-v1','set_id':run,'repository':CATBASE+run,**dict.fromkeys(('snapshot','catalog_sha256','members_sha256','seals_sha256'),'b'*64)}
  scope={'account':'acct_fixture','mode':'TEST','accepted':'none'}
  from last_good import entry
  request={'kind':'recover','selection':{'locator':locator,'cutoff_utc':'2026-11-03T00:00:00Z'},'scope':scope}
  given=dict(request,selection=entry(1793664000,locator),older=run)
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,'BACKUP_RECOVERY_REQUEST':json.dumps(given)}
  client=Mock();out=io.StringIO();result={'state':'OPEN','request_sha256':'b'*64}
  with patch('owner_wire.Client',return_value=client) as factory,patch('recovery_operator.wait_result',return_value=result) as operation,redirect_stdout(out):
   self.assertEqual(main(env,['recover-trigger']),0)
  factory.assert_called_once_with('coordinator','coordinator.railway.internal',27002,'a'*64)
  operation.assert_called_once_with(client,request)
  first,answer=out.getvalue().splitlines();self.assertRegex(first,'^This is the backup of 2026-11-03 00:00 UTC, ');self.assertEqual(json.loads(answer),result)
  self.assertNotIn(env['BACKUP_COORD_TOKEN'],out.getvalue())
 def test_recovery_trigger_rejects_provider_credentials(self):
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64}
  for key in ('BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN','BACKUP_B2_APPLICATION_KEY'):
   with self.assertRaises(Refused):configuration(dict(env,**{key:'not-for-trigger'}),['recover-trigger'])
if __name__=='__main__':unittest.main()
