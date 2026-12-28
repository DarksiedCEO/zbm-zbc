import _runtime_path
import unittest,threading,http.client
from types import SimpleNamespace
from recovery_gateway import server
class GatewayTests(unittest.TestCase):
 def test_actual_loopback_closed_until_the_opening(self):
  service=SimpleNamespace(is_open=lambda:False)
  s=server(service,('127.0.0.1',0));t=threading.Thread(target=s.serve_forever);t.start()
  def call(method,path):
   c=http.client.HTTPConnection('127.0.0.1',s.server_port,timeout=2)
   try:c.request(method,path,b'{}',{'Authorization':'Bearer service','X-FIN-Caller-Token':'caller'});r=c.getresponse();r.read();return r.status,r.getheader('Retry-After')
   finally:c.close()
  try:
   self.assertEqual(call('GET','/health'),(200,None))
   for method,path in (('POST','/fin/v1/stripe/events'),('GET','/fin/v1/invoices/x'),('PUT','/legal/x'),('DELETE','/health')):self.assertEqual(call(method,path),(503,'60')) # Stripe sends its events again by itself
  finally:s.shutdown();s.server_close();t.join(2)
