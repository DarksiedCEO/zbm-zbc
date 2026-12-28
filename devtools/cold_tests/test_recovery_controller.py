import _runtime_path
import unittest
class SequenceTests(unittest.TestCase):
 def test_live_profile_mismatch_refuses_before_restore(self):
  from recovery_controller import execute
  calls=[]
  v={'schema':'fixed-application-recovery-v2','restore':{},'coordination_token':'a'*64,'stripe_key':'_'.join(('sk','test','disposable')),'scope':{'account':'acct_test','mode':'LIVE','accepted':'none'}}
  with self.assertRaisesRegex(Exception,'the mode of the request'):execute(v,restore=lambda _:calls.append('restore'),coordinator_factory=None,provider_factory=None)
  self.assertEqual(calls,[])
 def test_the_scope_is_an_account_and_never_a_client(self):
  from recovery_controller import execute
  good={'account':'acct_test','mode':'TEST','accepted':'none'};calls=[]
  v=lambda scope:{'schema':'fixed-application-recovery-v2','restore':{},'coordination_token':'a'*64,'stripe_key':'_'.join(('rk','test','disposable')),'scope':scope}
  def restore(_):calls.append(1);raise KeyError('restore')
  for scope in (dict(good,invoice='inv_test'),{'account':'acct_test','mode':'TEST'},dict(good,account='x'),dict(good,accepted='yes'),dict(good,accepted=None),dict(good,mode='BOTH')):
   with self.assertRaisesRegex(Exception,'fixed recovery scope'):execute(v(scope),restore=restore,coordinator_factory=None,provider_factory=None)
  self.assertEqual(calls,[])
  for scope in (good,dict(good,accepted='a'*64)):
   with self.assertRaises(KeyError):execute(v(scope),restore=restore,coordinator_factory=None,provider_factory=None)

from unittest.mock import patch
class EntrypointTests(unittest.TestCase):
 def test_configured_token_mismatch_refuses_before_execution(self):
  from recovery_controller import main
  with patch('recovery_controller.frame',return_value={'coordination_token':'b'*64}),patch('recovery_controller.execute') as execute:
   self.assertEqual(main(argv=[],expected_token='a'*64),2);execute.assert_not_called()

class LockedTests(unittest.TestCase):
 def test_durable_refusal_before_observer_and_same_identity(self):
  import tempfile,json
  from pathlib import Path
  from recovery_controller import retain_locked
  from b2_catalog import CATBASE
  run='cold-'+'a'*32;loc={'schema':'b2-catalog-locator-v1','set_id':run,'repository':CATBASE+run,**{k:'b'*64 for k in ('snapshot','catalog_sha256','members_sha256','seals_sha256')}}
  value={'coordination_token':'a'*64,'restore':{'selection':{'locator':loc,'cutoff_utc':'2026-11-03T00:00:00Z'}}}
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp).resolve();calls=[]
   class Client:
    def call(self,path,body):
     assert json.loads((root/'recovery-locked.json').read_text())==body
     calls.append(body);return {'event_id':'c'*64,'retained':True}
   retain_locked(value,root=root,client=Client());retain_locked(value,root=root,client=Client());self.assertEqual(calls[0],calls[1])
   value['restore']['selection']['locator']['snapshot']='d'*64
   with self.assertRaises(Exception):retain_locked(value,root=root,client=Client())
   self.assertEqual(len(calls),2)
