"""Fixed-target authenticated run-level control. No business request accounting."""
import hashlib,hmac,http.client,json,secrets,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
MEMBERS=('ledger','finance','legal','compliance','seo')
MAX_REQUEST=4096;MAX_RESPONSE=32768
class Refused(RuntimeError):pass
LOST='control outcome unavailable'
ACTIVE='operation active; poll status'
class NoAnswer(Refused):
 """Nobody said no: there was no answer, or none that proves whose it is, or the other side does not know itself how far it came. The deed may have been done.
 A plain Refused from a call is always the clear and authenticated no of the other side, or something that was never sent. cause: for the log."""
 def __init__(self,cause):super().__init__(LOST);self.cause=str(cause)[:60]
class Unheard(Refused):
 """The server: the order did not arrive whole. It says nothing against it."""
TALK=1 # raise it by one whenever an order, a question or an answer between coordinator and services changes: every release deploys them one after the other
DIFFERENT='programs of different versions'
AWAY='the service does not reach the coordinator'
def speaks(v):n=v.get('talk');return n if type(n)is int else 0
def others(states):return [m for m in MEMBERS if m in states and speaks(states[m])!=TALK]
def same(v):
 """Asked by both sides before anybody is shut: of the question by the service, of the answer by the coordinator."""
 if speaks(v)!=TALK:raise Refused(DIFFERENT)
def lost(exc):return str(exc)==LOST
def cause(exc):v=getattr(exc,'cause',None);return {'cause':v} if v else {}
def again(ask,seconds=30):
 """A question that changes nothing is asked until there is an answer, or a no."""
 end=time.monotonic()+seconds
 while True:
  try:return ask()
  except Refused as exc:
   if not lost(exc) or time.monotonic()>end:raise
  time.sleep(.5)
def canonical(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def decode(raw):
 def pairs(rows):
  out={}
  for k,v in rows:
   if k in out:raise Refused('duplicate key')
   out[k]=v
  return out
 try:return json.loads(raw,object_pairs_hook=pairs)
 except (ValueError,UnicodeError):raise Refused('invalid JSON') from None
def mac(key,kind,nonce,body):return hmac.new(key.encode(),kind.encode()+b'\0'+nonce.encode()+b'\0'+body,hashlib.sha256).hexdigest()
PATHS=('/status','/submit','/repair','/repair-status','/relay-bind','/rearm','/rearm-status','/rearm-check','/rearm-close')
def keycheck(key):
 if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):raise Refused('coordination token shape')
def envelope(member,boot,run,action,operation):
 if member not in MEMBERS or not all(isinstance(x,str) and 1<=len(x)<=96 for x in (boot,run,action,operation)):raise Refused('context')
 return dict(member=member,boot=boot,run=run,action=action,operation=operation)
class Client:
 seconds=3 # for one answer; also for whoever makes one without the constructor
 def __init__(self,member,host,port,key,seconds=3):
  self.seconds=seconds
  keycheck(key)
  if member not in (*MEMBERS,'coordinator','observer') or host not in ('127.0.0.1',member+'.railway.internal') or type(port)is not int or not 1024<=port<=32767:raise Refused('fixed target')
  self.member,self.host,self.port,self.key=member,host,port,key
 def call(self,path,body):
  if path not in PATHS:raise Refused('fixed control path')
  raw=canonical(body)
  if len(raw)>MAX_REQUEST:raise Refused('request size')
  nonce=secrets.token_hex(16);c=http.client.HTTPConnection(self.host,self.port,timeout=self.seconds)
  try:
   deadline=time.monotonic()+self.seconds;c.connect();sock=c.sock
   c.request('POST',path,raw,{'Content-Type':'application/json','X-Nonce':nonce,'X-MAC':mac(self.key,'request:'+path,nonce,raw),'Connection':'close'})
   r=c.getresponse();lengths=[v for k,v in r.getheaders() if k.lower()=='content-length']
   if len(lengths)!=1 or r.getheader('Transfer-Encoding'):raise Refused('response framing')
   n=int(lengths[0])
   if not 0<=n<=MAX_RESPONSE:raise Refused('response size')
   out=bytearray()
   while len(out)<n:
    left=deadline-time.monotonic()
    if left<=0:raise Refused('response deadline')
    sock.settimeout(left);chunk=r.read1(min(65536,n-len(out)))
    if not chunk:raise Refused('short response')
    out.extend(chunk)
   out=bytes(out)
   if len(out)!=n or not hmac.compare_digest(r.getheader('X-MAC',''),mac(self.key,'response:'+path,nonce,out)):raise Refused('response authentication')
   value=decode(out)
   if type(value)is not dict:raise Refused('response schema')
  except (OSError,http.client.HTTPException,ValueError,Refused) as exc:raise NoAnswer(exc if isinstance(exc,Refused) else type(exc).__name__) from None
  finally:c.close()
  if r.status==200:return value
  if value.get('unsure')is True:raise NoAnswer('there: '+str(value.get('error')))
  raise Refused(str(value.get('error','control refusal'))[:100])
from dual_stack import DualStackMixin
class Server(DualStackMixin,ThreadingHTTPServer):
 daemon_threads=True;block_on_close=False
 def __init__(self,address,key,dispatch):
  keycheck(key);self.key=key;self.dispatch=dispatch;self.slots=threading.BoundedSemaphore(8)
  super().__init__(address,Handler)
 def process_request(self,request,address):
  if not self.slots.acquire(False):self.shutdown_request(request);return
  try:super().process_request(request,address)
  except BaseException:self.slots.release();raise
 def process_request_thread(self,request,address):
  try:super().process_request_thread(request,address)
  finally:self.slots.release()
class Handler(BaseHTTPRequestHandler):
 protocol_version='HTTP/1.1'
 def log_message(self,*a):pass
 def setup(self):super().setup();self.connection.settimeout(2)
 def do_POST(self):
  nonce=self.headers.get('X-Nonce','');status=200
  try:
   if self.path not in PATHS or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):raise Refused('envelope')
   ns=self.headers.get_all('Content-Length',[])
   if len(ns)!=1 or self.headers.get('Transfer-Encoding') or len(self.headers.get_all('X-MAC',[]))!=1:raise Refused('framing')
   n=int(ns[0])
   if not 0<n<=MAX_REQUEST:raise Refused('request size')
   end=time.monotonic()+2;raw=bytearray()
   while len(raw)<n:
    left=end-time.monotonic()
    if left<=0:raise Unheard('request deadline')
    self.connection.settimeout(left);part=self.rfile.read1(min(4096,n-len(raw)))
    if not part:raise Unheard('short request')
    raw.extend(part)
   raw=bytes(raw)
   if len(raw)!=n or not hmac.compare_digest(self.headers.get('X-MAC',''),mac(self.server.key,'request:'+self.path,nonce,raw)):raise Refused('authentication')
   result=self.server.dispatch(self.path,decode(raw))
  except Exception as exc:
   status=409;result={'error':str(exc)[:100] if isinstance(exc,Refused) else type(exc).__name__}
   if isinstance(exc,(NoAnswer,Unheard)) or not isinstance(exc,Refused):result['unsure']=True # not a clear no: somebody else gave no answer, or it broke in the middle
  out=canonical(result)
  if len(out)>MAX_RESPONSE:status=409;out=b'{"error":"response envelope","unsure":true}'
  self.close_connection=True;self.send_response(status);self.send_header('Content-Length',str(len(out)));self.send_header('Connection','close');self.send_header('X-MAC',mac(self.server.key,'response:'+self.path,nonce,out));self.end_headers()
  try:self.wfile.write(out)
  except OSError:pass
