import _runtime_path
import unittest,tempfile,json,hashlib
from pathlib import Path
from unittest.mock import patch
from owner_wire import canonical,Refused
class ServiceTests(unittest.TestCase):
 def test_immutable_selection_restart_and_fresh_namespace(self):
  from recovery_service import Service
  from b2_catalog import CATBASE
  run='cold-'+'a'*32;selection={'locator':{'schema':'b2-catalog-locator-v1','set_id':run,'repository':CATBASE+run,**{k:'b'*64 for k in ('snapshot','catalog_sha256','members_sha256','seals_sha256')}},'cutoff_utc':'2026-11-03T00:00:00Z'}
  scope={'account':'acct_test','mode':'TEST','accepted':'none'}
  cfg={'token':'a'*64,'password':'synthetic-password','credentials':{'key_id':'id','key':'key'},'stripe_key':'_'.join(('sk','test','key'))}
  with tempfile.TemporaryDirectory() as d:
   with patch('recovery_service.threading.Thread'),patch('recovery_service.threading.Timer'),patch.object(Service,'checks'),patch('recovery_service.construct_coordinator',side_effect=RuntimeError),patch('recovery_service.controller.retain_locked'):
    s=Service(Path(d).resolve(),cfg);v=s.dispatch('/submit',{'kind':'recover','selection':selection,'scope':scope})
    self.assertEqual(v['state'],'CHECKS');self.assertFalse((Path(d)/'recovery-selection.json').exists())
    self.assertEqual(s.dispatch('/submit',{'kind':'recover','selection':selection,'scope':scope}),v)
    changed=json.loads(json.dumps(selection));changed['locator']['snapshot']='d'*64
    with self.assertRaises(Refused):s.dispatch('/submit',{'kind':'recover','selection':changed,'scope':scope})
    s.work();self.assertTrue((Path(d)/'recovery-selection.json').exists())
   os=__import__('os');os.close(s.fd);s.fd=None
   r=Service(Path(d).resolve(),cfg);self.assertEqual((r.status()['state'],r.status()['tries'],r.why['word']),('WAIT',1,'RUNTIMEERROR'));self.assertIsNone(r.worker)
   with self.assertRaises(Refused):r.dispatch('/submit',{'kind':'recover','selection':changed,'scope':scope}) # another selection is never taken
   self.assertIsNone(r.worker);os.close(r.fd);r.fd=None
 def test_next_namespace_is_not_selected_catalog(self):
  from recovery_service import construct_coordinator
  cfg={'token':'a'*64,'password':'pw','credentials':{'key_id':'id','key':'key'}}
  with patch('coordinator.Coordinator') as C:
   construct_coordinator(Path('/volume/control'),cfg)
   self.assertNotIn('run_id',C.call_args.kwargs);self.assertEqual(C.call_args.kwargs['serve_control'],False)

