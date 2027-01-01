"""Fixed loopback intake gate; no app ownership, backend effects, or retry."""
import http.client,json,socket,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import unquote
from dual_stack import DualStackMixin
BODY=15;CLOSING=5 # seconds for a whole body; and what a body still gets once the gate closes, which waits longer than both
LATE=600 # a request that was sent on and brought no whole answer may still be at work in the service: so long it counts as under way (since). Longer than all that one request of Finance can wait for in a row; a test reads its limits
class Server(DualStackMixin,ThreadingHTTPServer):
 daemon_threads=True
 block_on_close=False
 def __init__(self,*args):self.connections=threading.BoundedSemaphore(8);super().__init__(*args)
 def process_request(self,request,address):
  if not self.connections.acquire(False):
   request.settimeout(.2)
   try:request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 60\r\nConnection: close\r\n\r\n')
   except OSError:pass
   self.shutdown_request(request);return
  try:super().process_request(request,address)
  except BaseException:self.connections.release();raise
 def process_request_thread(self,request,address):
  try:super().process_request_thread(request,address)
  finally:self.connections.release()
def plain(target):
 """The rules here and the router of the application have to read the same text, so a target is taken only if there is one way to read it."""
 path=target.split('?',1)[0];said=unquote(path)
 return target.startswith('/') and '#' not in target and all('!'<=c<='~' for c in target) and all(' '<=c<='~' for c in said) and not any(x in said for x in ('//',';','\\','#','?','%')) and said.count('/')==path.count('/') and said.count('.')==path.count('.') and not {'.','..'}&set(said.split('/'))
class Front:
 def __init__(self,targets,*,bind="127.0.0.1",port=0,alive=None):
  # alive: what GET /health answers while this front is closed (200: the supervisor lives, it does not serve); None: 503 like every path.
  self.alive=alive;self.refuses=self.reads=None # reads: (method,path,body) -> the same, for the few answers that need the body; (method,path) -> does it wait for Andre (money_hold)
  self.targets=dict(targets);self.ports={};self.servers=[];self.threads=[];self.cv=threading.Condition();self.opened=False;self.active=0;self.dispatched=0;self.passed=0;self.passing={};self.reading=set();self.slots=threading.BoundedSemaphore(8)
  for member,target in self.targets.items():
   handler=self.handler(target);s=Server((bind,port),handler);s.daemon_threads=True;s.block_on_close=False
   t=threading.Thread(target=s.serve_forever,daemon=True);t.start();self.servers.append(s);self.threads.append(t);self.ports[member]=s.server_port
 def close(self,timeout=20):
  now=time.monotonic();end=now+timeout;cut=now+min(CLOSING,timeout/2)
  with self.cv:
   self.opened=False
   while self.active:
    now=time.monotonic()
    if now>=end:raise TimeoutError('intake drain incomplete')
    if now>=cut:
     # Its body never arrived whole, so nothing of it was sent on: the caller hears 503, or has long gone.
     for s in self.reading:
      try:s.shutdown(socket.SHUT_RD)
      except OSError:pass
     cut=end
    self.cv.wait(min(cut,end)-now if min(cut,end)>now else .05)
 def since(self,mark):
  """Is none of the requests still under way that were let in up to this mark? A new list of money_hold is in force only then. Each ends by its own limit; one without a whole answer by LATE."""
  with self.cv:now=time.monotonic();self.passing={n:end for n,end in self.passing.items() if end is None or end>now};return not any(n<=mark for n in self.passing)
 def open(self):
  with self.cv:
   if self.active:raise RuntimeError('cannot open with retained front request')
   self.opened=True
 def stop(self):
  self.close()
  for s in self.servers:s.shutdown();s.server_close()
  for t in self.threads:t.join(2)
 def body(self,handler,n,end):
  """The whole body or a refusal, in one time limit, however slowly the pieces come."""
  out=bytearray();s=handler.connection
  with self.cv:self.reading.add(s)
  try:
   while len(out)<n:
    left=end-time.monotonic()
    if left<=0:raise TimeoutError('request deadline')
    s.settimeout(left);part=handler.rfile.read1(min(65536,n-len(out)))
    if not part:raise ValueError('short request')
    out.extend(part)
   return bytes(out)
  finally:
   with self.cv:self.reading.discard(s)
 def handler(self,target):
  owner=self
  class Handler(BaseHTTPRequestHandler):
   protocol_version='HTTP/1.1'
   def log_message(self,*a):pass
   def setup(self):super().setup();self.connection.settimeout(20)
   def respond(self,status,body,extra=None):
    self.close_connection=True;self.connection.settimeout(5);self.send_response(status);self.send_header('Content-Length',str(len(body)));self.send_header('Content-Type','application/json');self.send_header('Connection','close')
    for k,v in (extra or {}).items():self.send_header(k,v)
    self.end_headers()
    try:self.wfile.write(body)
    except OSError:pass
   def do_GET(self):self.route()
   def do_POST(self):self.route()
   def do_PUT(self):self.route()
   def do_DELETE(self):self.route()
   def route(self):
    if owner.alive is not None and not owner.opened and self.command=='GET' and self.path=='/health':return self.respond(200,owner.alive)
    if not plain(self.path):return self.respond(400,b'{"error":"This address is not written plainly."}')
    if not owner.slots.acquire(False):return self.respond(503,b'{"error":"temporarily unavailable"}',{'Retry-After':'60'})
    admitted=False;conn=None;mine=None;sent=False
    try:
     with owner.cv:
      if not owner.opened:return self.respond(503,b'{"error":"We cannot confirm the result right now; retry the same submission later."}',{'Retry-After':'60'})
      owner.active+=1;admitted=True
     deadline=time.monotonic()+20
     lengths=self.headers.get_all('Content-Length',[])
     if self.headers.get('Transfer-Encoding') or len(lengths)>1 or sum(len(k)+len(v) for k,v in self.headers.items())>16384:raise ValueError('framing')
     n=int(lengths[0]) if lengths else 0
     if n<0 or n>1048576 or not self.path.startswith('/') or self.path.startswith('//'):raise ValueError('request bounds')
     data=owner.body(self,n,deadline-20+BODY)
     # Asked once, with the whole request in hand and right before it goes on, for the body may have taken its time: whoever changes the list counts who was let in before (since).
     with owner.cv:owner.passed+=1;mine=owner.passed;owner.passing[mine]=None
     no=owner.refuses(self.command,self.path) if owner.refuses is not None else False
     after,no=(no,False) if callable(no) else (None,no) # it goes on to the service, and its answer is looked at
     if type(no)is tuple:return self.respond(*no) # an answer of its own (money_hold)
     if no:
      from money_hold import SENTENCE
      return self.respond(503,SENTENCE,{'Retry-After':'3600'})
     no=owner.reads(self.command,self.path,data) if owner.reads is not None else False
     if no:return self.respond(*no)
     headers={k:v for k,v in self.headers.items() if k.lower() not in ('host','connection','content-length','transfer-encoding','expect','upgrade','proxy-authorization')};headers['Content-Length']=str(n);headers['Connection']='close'
     host,port=target if isinstance(target,tuple) else ('127.0.0.1',target)
     conn=http.client.HTTPConnection(host,port,timeout=max(.001,deadline-time.monotonic()));conn.connect();sock=conn.sock
     with owner.cv:owner.dispatched+=1
     sent=True;conn.request(self.command,self.path,data,headers);sock.settimeout(max(.001,deadline-time.monotonic()));r=conn.getresponse();cls=[v for k,v in r.getheaders() if k.lower()=='content-length']
     if len(cls)!=1 or r.getheader('Transfer-Encoding'):raise ValueError('response framing')
     wanted=int(cls[0]);out=bytearray()
     if not 0<=wanted<=2097152:raise ValueError('response bounds')
     while len(out)<wanted:
      left=deadline-time.monotonic()
      if left<=0:raise TimeoutError('response deadline')
      sock.settimeout(left);chunk=r.read1(min(65536,wanted-len(out)))
      if not chunk:raise ValueError('incomplete response')
      out.extend(chunk)
     sent=False;extra={}
     if r.getheader('Retry-After'):extra['Retry-After']=r.getheader('Retry-After')
     self.respond(r.status,after(r.status,bytes(out)) if after else bytes(out),extra)
    except (OSError,ValueError,http.client.HTTPException):self.respond(503,b'{"error":"We cannot confirm the result right now; retry the same submission later."}',{'Retry-After':'60'})
    finally:
     if conn:conn.close()
     if admitted:
      with owner.cv:
       owner.active-=1;owner.passing.pop(mine,None)
       if sent:owner.passing[mine]=time.monotonic()+LATE
       owner.cv.notify_all()
     owner.slots.release()
  return Handler
