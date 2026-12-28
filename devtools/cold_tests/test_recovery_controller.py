import _runtime_path
import unittest
class Tests(unittest.TestCase):
 def test_provider_creation_bounds_not_operator_cutoff(self):
  from recovery_controller import provider_scope
  class Port:
   def _call(self,method,path,query=None):return 'ok',200,{'id':'cs_test','object':'checkout.session','created':100,'livemode':False,'client_reference_id':'inv_test','payment_intent':'pi_test'}
  p=provider_scope(Port(),{'account':'acct_test','invoice':'inv_test','client':'client_test','session':'cs_test','payment_intent':'pi_test'},200)
  self.assertEqual(p.cutoff,100)
  with self.assertRaises(Exception):provider_scope(Port(),{'account':'acct_test','invoice':'inv_changed','client':'client_test','session':'cs_test','payment_intent':'pi_test'},200)
 def test_stale_provider_creation_refuses(self):
  from recovery_controller import provider_scope
  class Port:
   def _call(self,*a,**kw):return 'ok',200,{'id':'cs_test','object':'checkout.session','created':1,'livemode':False,'client_reference_id':'inv_test','payment_intent':'pi_test'}
  with self.assertRaises(Exception):provider_scope(Port(),{'account':'acct_test','invoice':'inv_test','client':'client_test','session':'cs_test','payment_intent':'pi_test'},30*86400)

class SequenceTests(unittest.TestCase):
 def test_live_profile_mismatch_refuses_before_restore(self):
  from recovery_controller import execute
  calls=[]
  v={'schema':'fixed-application-recovery-v1','restore':{},'coordination_token':'a'*64,'stripe_key':'_'.join(('sk','test','disposable')),'scope':{k:k+'_test' for k in ('account','invoice','client','session','payment_intent','acceptance','tenant','audit')}};v['scope']['mode']='LIVE'
  with self.assertRaises(Exception):execute(v,restore=lambda _:calls.append('restore'),coordinator_factory=None,provider_factory=None,deliveries=None)
  self.assertEqual(calls,[])

class InterruptedTests(unittest.TestCase):
 def values(self):
  scope={'acceptance':'a','audit':'b','tenant':'t','invoice':'i','client':'c'};legal={'acceptance_id':'a','doc_id':'d','version':'1.0','doc_sha256':'a'*64}
  return scope,{'invoice_id':'i','client_id':'c','legal_ref':legal},dict(legal,evidence_sufficient=True,basis_in_force=True),{'audit_id':'b','tenant_id':'t','invoice_id':'i','status':'interrupted','completed_at':'2026-11-03T00:00:00Z','interrupted_reason':'RUN_FAILED','report':None,'report_sha256':None}
 def test_terminal_interrupted_no_report_is_safe_refusal(self):
  from recovery_controller import business_checks
  s,i,l,a=self.values();v=business_checks(i,l,a,[],s)
  self.assertEqual(v['audit_disposition'],'TERMINAL_INTERRUPTED_NO_REEXECUTION')
 def test_the_field_that_does_not_fit_is_named(self):
  from recovery_controller import business_checks
  for field,word in (('client','the client of the request'),('acceptance','the acceptance of the request'),('invoice','the audit of the request'),('audit','actual audit identity'),('tenant','actual audit identity')):
   s,i,l,a=self.values()
   with self.assertRaisesRegex(Exception,word):business_checks(i,l,a,[],dict(s,**{field:'typo'}))
 def test_ambiguous_or_report_bearing_interruption_refuses(self):
  from recovery_controller import business_checks
  for changes in ({'status':'running_elsewhere_or_interrupted'},{'status':'running'},{'report':{}},{'report_sha256':'b'*64},{'completed_at':None},{'invoice_id':'other'}):
   s,i,l,a=self.values();a.update(changes)
   with self.assertRaises(Exception):business_checks(i,l,a,[],s)
  s,i,l,a=self.values()
  with self.assertRaises(Exception):business_checks(i,l,a,[{'report_id':'r'}],s)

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
