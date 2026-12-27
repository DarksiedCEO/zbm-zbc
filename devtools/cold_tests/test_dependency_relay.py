"""Which calls between services were certainly never taken: real sockets, cut bytes, killed processes.

One rule holds everywhere below: a write that reached the application is never called "not taken".
The names .railway.internal are mapped to loopback ports here; every other line is the packaged code.
"""
import _runtime_path
import contextlib,signal,socket,subprocess,sys,threading,time,unittest
from types import SimpleNamespace
from unittest import mock
import dependency_relay as dr
import owner_relay as our
ROOT='a'*64
BOOTS={m:str(i)*32 for i,m in enumerate(dr.MEMBERS)}
REAL=dr.http_exchange
WRITE=('POST','/ledger/events',{'Content-Type':'application/json'},b'{"event_id":"e-1"}')
READ=('GET','/ledger/entries',{},b'')
PROPOSAL=('POST','/compliance/v1/register/proposals',{},b'{"request_id":"r-1"}')

def closed_port():
 with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
def until(check,seconds=5):
 end=time.monotonic()+seconds
 while time.monotonic()<end:
  if check():return True
  time.sleep(.005)
 return False

class Quick(dr.BoundedServer):
 def serve_forever(self,poll_interval=.02):super().serve_forever(poll_interval)
 def handle_error(self,*_):pass # A cut line makes the standard handler complain; the tests ask the state.

class App:
 """The application behind a target. It books a whole request first, then does what `after` says."""
 def __init__(self,before=None,after=None,status=201,body=b'{"ok":true}'):
  self.booked=[];self.before=before;self.after=after;self.status=status;self.body=body
  self.listener=socket.create_server(('127.0.0.1',0));self.port=self.listener.getsockname()[1]
  threading.Thread(target=self.accept,daemon=True).start()
 def accept(self):
  while True:
   try:s,_=self.listener.accept()
   except OSError:return
   threading.Thread(target=self.serve,args=(s,),daemon=True).start()
 def serve(self,s):
  with s:
   try:
    raw=b''
    while b'\r\n\r\n' not in raw:
     part=s.recv(65536)
     if not part:return
     raw+=part
    head,body=raw.split(b'\r\n\r\n',1);n=int([x for x in head.lower().split(b'\r\n') if x.startswith(b'content-length:')][0].split(b':')[1])
    while len(body)<n:
     part=s.recv(65536)
     if not part:return
     body+=part
    if self.before:self.before()
    self.booked.append((head.split()[0].decode(),body))
    if self.after:self.after(s)
    s.sendall(b'HTTP/1.1 %d X\r\nContent-Length: %d\r\n\r\n'%(self.status,len(self.body))+self.body)
   except OSError:pass
 def close(self):self.listener.close()

class Cut:
 """A wire that passes `up` bytes of the request and `down` bytes of the answer, then acts and closes."""
 def __init__(self,port,up=None,down=None,act=None):
  self.port,self.up,self.down,self.act=port,up,down,act;self.sent=self.back=0;self.over=threading.Event()
  self.listener=socket.create_server(('127.0.0.1',0));self.at=self.listener.getsockname()[1]
  threading.Thread(target=self.run,daemon=True).start()
 def run(self):
  try:a,_=self.listener.accept()
  except OSError:return
  try:b=socket.create_connection(('127.0.0.1',self.port),5)
  except OSError:a.close();return
  b.settimeout(None)
  t=threading.Thread(target=self.pump,args=(a,b,'up'),daemon=True);t.start();self.pump(b,a,'down');t.join(5);a.close();b.close();self.over.set()
 def size(self):assert self.over.wait(5);return self.sent,self.back
 def pump(self,x,y,way):
  limit=self.up if way=='up' else self.down;done=0
  try:
   while True:
    if limit is not None and done>=limit:
     if way=='down':x.recv(1,socket.MSG_PEEK) # The answer has begun: the request has arrived.
     if self.act:self.act()
     break
    part=x.recv(65536 if limit is None else limit-done)
    if not part:break
    y.sendall(part);done+=len(part)
    if way=='up':self.sent=done
    else:self.back=done
  except OSError:pass
  for s in (x,y):
   with contextlib.suppress(OSError):s.shutdown(socket.SHUT_RDWR)
 def close(self):self.listener.close()

def target(app_port,member='ledger',boot=None,bound=True,allowed=True,clock=time.time,timeout=2):
 """A real target supervisor side: the packaged Authority, server and forward, on a free port."""
 owner=SimpleNamespace(token=ROOT,member=member,boot=boot or BOOTS[member],fenced=False,journal=SimpleNamespace(recovered=False),child=SimpleNamespace(poll=lambda:None),env={})
 made=[]
 def server(address,h,n=2):
  s=Quick(('127.0.0.1',0),h,n);made.append((address[1],n,s));return s
 with mock.patch.object(our,'BoundedServer',server):our.install_dependency_relay(owner)
 a=owner.relay;a.clock=clock;packaged=a.forward;result=SimpleNamespace(owner=owner,relay=a,app=app_port)
 def loop(host,port,*rest,limit=dr.MAX_BODY):
  assert (host,port)==('127.0.0.1',27000);return REAL(host,result.app,*rest,limit=limit,timeout=timeout)
 def forward(*call):
  with EXCHANGE(loop):return packaged(*call)
 a.forward=forward;owner.relay_mode='NORMAL' if allowed else 'CLOSED'
 if bound:a.bind({**BOOTS,member:owner.boot})
 result.port,result.slots=[(s.server_port,n) for p,n,s in made if p==27003][0]
 result.close=lambda:our.close_dependency_relay(owner);return result

class Source:
 """The packaged source callback with the target's name mapped to a port."""
 def __init__(self,port,member='finance',to='ledger',boots=BOOTS,timeout=3):
  self.relay=dr.Authority(ROOT,member,boots[member],lambda:True,None);self.relay.bind(boots)
  self.owner=SimpleNamespace(token=ROOT,member=member,relay=self.relay,fenced=False,journal=SimpleNamespace(recovered=False),relay_mode='NORMAL')
  self.port,self.timeout,self.wire=port,timeout,None;self.local=our.local_callback(self.owner,to)
 def call(self,call=WRITE):
  def exchange(host,port,path,body,hs,limit=dr.MAX_BODY):
   assert host.endswith('.railway.internal') and port==27003
   self.wire=(dr.decode(bytes.fromhex(hs['X-Context'])),body,hs['X-MAC'])
   return REAL("127.0.0.1",self.port,path,body,hs,limit=limit,timeout=self.timeout)
  with EXCHANGE(exchange):
   try:return ('ANSWER',self.local(*call)[0])
   except dr.NotTaken:return ('NOT_TAKEN',None)
   except Exception as exc:return ('LOST',type(exc).__name__)

class EXCHANGE:
 """Per-thread replacement of owner_relay.http_exchange, so that two sources can call at once."""
 local=threading.local()
 def __init__(self,f):self.f=f
 def __enter__(self):self.local.f=self.f
 def __exit__(self,*_):self.local.f=None
def routed(*a,**k):
 f=getattr(EXCHANGE.local,'f',None);return (f or REAL)(*a,**k)

class Base(unittest.TestCase):
 def setUp(self):
  p=mock.patch.object(our,'http_exchange',routed);p.start();self.addCleanup(p.stop)
 def app(self,**k):a=App(**k);self.addCleanup(a.close);return a
 def target(self,port,**k):t=target(port,**k);self.addCleanup(t.close);return t
 def cut(self,port,**k):c=Cut(port,**k);self.addCleanup(c.close);return c
 def never_wrong(self,source,app,got,note=''):
  """The rule itself, asked after everything has come to rest."""
  self.assertNotEqual(got[0],'NOT_TAKEN',note)
  if got[0]!='ANSWER':self.assertTrue(source.relay.unknown,note)
  self.assertFalse(source.relay.settled() and got[0]!='ANSWER',note)

class EveryByte(Base):
 def test_write_cut_at_every_byte_between_supervisors(self):
  app=self.app();t=self.target(app.port)
  whole=self.cut(t.port);s=Source(whole.at);self.assertEqual(s.call(),('ANSWER',201));up,down=whole.size()
  self.assertGreater(up,700);self.assertGreater(down,200)
  arrived=lost=0
  for n in range(up):
   s=Source(self.cut(t.port,up=n).at);got=s.call();self.never_wrong(s,app,got,f'request byte {n}');self.assertEqual(got[0],'LOST')
  self.assertEqual(len(app.booked),1) # A cut request is never forwarded.
  for n in range(down):
   before=len(app.booked);s=Source(self.cut(t.port,down=n).at);got=s.call();self.never_wrong(s,app,got,f'answer byte {n}')
   lost+=got[0]=='LOST';self.assertTrue(until(lambda:len(app.booked)>before));arrived+=1
  self.assertEqual((arrived,lost),(down,down)) # Every one was booked, every one is doubt.
  self.assertFalse(t.relay.unknown);self.assertTrue(until(t.relay.settled))
  print(f'\ncut at {up} request bytes and {down} answer bytes')
 def test_write_cut_at_every_byte_between_target_and_its_application(self):
  app=self.app();probe=self.cut(app.port);t=self.target(probe.at);self.assertEqual(Source(t.port).call(),('ANSWER',201));up,down=probe.size()
  for way,limit in (('up',up),('down',down)):
   for n in range(limit):
    t.app=self.cut(app.port,**{way:n}).at;t.relay.unknown=False;s=Source(t.port);got=s.call()
    self.never_wrong(s,app,got,f'{way} {n}');self.assertEqual(got[0],'LOST');self.assertTrue(t.relay.unknown,f'{way} {n}')
  self.assertEqual(len(app.booked),1+down)
  print(f'\ncut at {up} and {down} bytes behind the target')

class Processes(Base):
 """SIGKILL on real processes. The kill comes from what the test sees on the wire or in the application."""
 def child(self,*args):
  p=subprocess.Popen([sys.executable,'-B',__file__,*map(str,args)],stdout=subprocess.PIPE,text=True);self.addCleanup(p.stdout.close);self.addCleanup(p.wait);self.addCleanup(p.kill);return p
 def test_target_killed_around_the_booking(self):
  for when in ('before','after'):
   box={};app=self.app(**{when:(lambda *_:(box['p'].kill(),box['p'].wait()))})
   p=box['p']=self.child('target',app.port);s=Source(int(p.stdout.readline()));got=s.call()
   self.never_wrong(s,app,got,when);self.assertEqual(got[0],'LOST');self.assertTrue(until(lambda:len(app.booked)==1))
   self.assertEqual(p.wait(5),-signal.SIGKILL)
   # A new supervisor cannot wash away that doubt.
   new=self.target(app.port,boot='f'*32,bound=False);s.port=new.port;self.assertEqual(s.call()[0],'LOST');self.assertTrue(s.relay.unknown);self.assertEqual(len(app.booked),1)
 def test_target_killed_while_bytes_pass(self):
  app=self.app();t=self.target(app.port);c=self.cut(t.port);self.assertEqual(Source(c.at).call(),('ANSWER',201));up,down=c.size()
  for way,points in (('up',(0,1,up//2,up-1,up)),('down',(0,1,down//2,down-1))):
   for n in points:
    p=self.child('target',app.port);s=Source(self.cut(int(p.stdout.readline()),**{way:n},act=lambda:(p.kill(),p.wait())).at)
    got=s.call();self.never_wrong(s,app,got,f'{way} {n}');self.assertEqual(got[0],'LOST',f'{way} {n}')
 def test_killed_target_after_that_refuses_connections(self):
  app=self.app();p=self.child('target',app.port);port=int(p.stdout.readline());p.kill();p.wait()
  s=Source(port);self.assertEqual(s.call()[0],'NOT_TAKEN');self.assertTrue(s.relay.settled());self.assertEqual(app.booked,[])
 def test_source_killed_while_the_application_works(self):
  box={};app=self.app(after=lambda *_:(box['p'].kill(),box['p'].wait()));t=self.target(app.port)
  box['p']=self.child('source',t.port);self.assertEqual(box['p'].stdout.read(),'') # It died without a verdict.
  self.assertTrue(until(t.relay.settled));self.assertEqual(len(app.booked),1);self.assertFalse(t.relay.unknown)

class NotTaken(Base):
 def free(self,s,t,app,call=WRITE):
  self.assertEqual(s.call(call)[0],'NOT_TAKEN');self.assertFalse(s.relay.unknown);self.assertTrue(s.relay.settled());self.assertEqual(app.booked,[])
  if t:self.assertTrue(until(t.relay.settled))
 def test_refused_connection_and_unknown_name(self):
  app=self.app();s=Source(closed_port());self.free(s,None,app)
  with mock.patch.object(socket,'getaddrinfo',side_effect=socket.gaierror('no name')):self.free(s,None,app)
  with mock.patch.object(socket,'create_connection',side_effect=TimeoutError()):self.free(s,None,app)
 def test_no_timer_thread(self):
  app=self.app();t=self.target(app.port);s=Source(t.port)
  with mock.patch.object(dr.threading,'Timer',side_effect=RuntimeError("can't start new thread")):got=s.call()
  self.assertEqual(got[0],'NOT_TAKEN');self.assertFalse(s.relay.unknown);self.assertEqual(app.booked,[])
 def test_new_supervisor_bound_or_not(self):
  app=self.app()
  for bound in (False,True):self.free(Source((t:=self.target(app.port,boot='f'*32,bound=bound)).port),t,app)
 def test_old_supervisor_asked_by_a_new_roster(self):
  app=self.app();t=self.target(app.port);new={**BOOTS,'ledger':'e'*32};self.free(Source(t.port,boots=new),t,app)
 def test_closed_or_already_doubtful_target(self):
  app=self.app();t=self.target(app.port,allowed=False);self.free(Source(t.port),t,app)
  t=self.target(app.port);t.relay.unknown=True;s=Source(t.port);self.assertEqual(s.call()[0],'NOT_TAKEN');self.assertFalse(s.relay.unknown);self.assertEqual(app.booked,[])
 def test_application_not_listening(self):
  app=self.app();t=self.target(closed_port());self.free(Source(t.port),t,app);self.assertFalse(t.relay.unknown)
 def test_proposal_route(self):
  app=self.app();t=self.target(app.port,member='compliance',boot='f'*32);self.free(Source(t.port,'legal','compliance'),t,app,PROPOSAL)
 def test_the_application_is_told_nothing_new(self):
  s=Source(closed_port());server=Quick(('127.0.0.1',0),dr.handler(lambda *a:(_ for _ in ()).throw(dr.NotTaken('x'))));threading.Thread(target=server.serve_forever,daemon=True).start()
  self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
  status,_,out=REAL('127.0.0.1',server.server_port,'/ledger/events',b'',{':method':'POST','Content-Length':'0'});self.assertEqual(status,503);self.assertIn(b'unconfirmed',out)
 def test_bad_local_header_is_never_sent(self):
  app=self.app();t=self.target(app.port);s=Source(t.port);self.assertEqual(s.call(('POST','/ledger/events',{'Accept':'a\x01'},b''))[0],'LOST');self.assertFalse(s.relay.unknown);self.assertIsNone(s.wire)

class Doubt(Base):
 def doubt(self,s,call=WRITE):
  got=s.call(call);self.assertEqual(got[0],'LOST');self.assertTrue(s.relay.unknown);self.assertFalse(s.relay.settled());return got
 def test_silent_application(self):
  app=self.app(after=lambda s:time.sleep(2));t=self.target(app.port,timeout=.3);self.doubt(Source(t.port));self.assertTrue(t.relay.unknown);self.assertEqual(len(app.booked),1)
 def test_silent_target_while_the_write_is_booked(self):
  gate=threading.Event();app=self.app(after=lambda s:gate.wait(5));t=self.target(app.port,timeout=5);s=Source(t.port,timeout=.3);self.doubt(s);self.assertEqual(len(app.booked),1);self.assertFalse(t.relay.settled());gate.set();self.assertTrue(until(t.relay.settled))
 def answer(self,make):
  """A target that books and then answers what `make` says about the genuine request."""
  s=Source(0)
  class Fake(dr.Authority):
   def invoke(_,meta,body,signature):return make(meta)
  server=Quick(('127.0.0.1',0),dr.handler(Fake(ROOT,'ledger',BOOTS['ledger'],None,None).invoke,True));threading.Thread(target=server.serve_forever,daemon=True).start()
  self.addCleanup(server.server_close);self.addCleanup(server.shutdown);s.port=server.server_port;return s
 def signed(self,meta,source='finance',to='ledger',root=ROOT,kind='not-taken',body=b'',**change):
  reply={'request_sha256':dr.digest(dr.enc(meta)),'not_taken':True,**change};return reply,body,dr.mac(dr.refusal_key(root,source,to),kind,reply,body)
 def test_only_the_exact_signed_word_counts(self):
  self.assertEqual(self.answer(self.signed).call()[0],'NOT_TAKEN')
  wrong={'other request':lambda m:self.signed({**m,'nonce':'0'*32}),'other source':lambda m:self.signed(m,source='seo'),'other target':lambda m:self.signed(m,to='legal'),
   'other key':lambda m:self.signed(m,root='b'*64),'other kind':lambda m:self.signed(m,kind='response'),'false':lambda m:self.signed(m,not_taken=False),'one':lambda m:self.signed(m,not_taken=1),
   'more fields':lambda m:self.signed(m,status=200),'a body':lambda m:self.signed(m,body=b'x'),'unsigned':lambda m:self.signed(m)[:2]+('0'*64,),
   'pair key':lambda m:(lambda r:(r,b'',dr.mac(dr.key(ROOT,BOOTS,'finance','ledger'),'not-taken',r,b'')))(self.signed(m)[0]),'silence':lambda m:(_ for _ in ()).throw(dr.Refused('x'))}
  for name,make in wrong.items():
   with self.subTest(name):self.doubt(self.answer(make))
 def test_a_request_seen_before_is_never_called_not_taken(self):
  app=self.app();t=self.target(app.port);s=Source(t.port);self.assertEqual(s.call(),('ANSWER',201));wire=s.wire
  for change in (lambda:None,lambda:setattr(t.owner,'relay_mode','CLOSED'),lambda:setattr(t.owner,'fenced',True),lambda:setattr(t.relay,'unknown',True),lambda:setattr(t.relay,'active',2)):
   change()
   with self.assertRaisesRegex(dr.Refused,'replay'):t.relay.invoke(*wire)
  t.relay.active=0;self.assertEqual(len(app.booked),1)
 def test_a_request_seen_and_forgotten_is_never_called_not_taken(self):
  now=[time.time()];app=self.app();t=self.target(app.port,clock=lambda:now[0]);s=Source(t.port);self.assertEqual(s.call(),('ANSWER',201));wire=s.wire
  for step in (61.9,62.1,63,61.8,61.2,30,-60): # Forward until it is forgotten, a little back, far back.
   now[0]=wire[0]['issued']+step
   with mock.patch.object(dr,'time',SimpleNamespace(time=lambda:now[0])):Source(t.port).call() # Other traffic of that hour empties the table.
   self.assertEqual(wire[0]['nonce'] in t.relay.seen,step==61.9)
   booked=len(app.booked)
   with self.subTest(step),self.assertRaises(dr.Refused):t.relay.invoke(*wire)
   self.assertEqual(len(app.booked),booked)
 def test_a_refused_request_is_burned(self):
  app=self.app();t=self.target(app.port);t.owner.relay_mode='CLOSED';s=Source(t.port);self.assertEqual(s.call()[0],'NOT_TAKEN');t.owner.relay_mode='NORMAL'
  with self.assertRaisesRegex(dr.Refused,'replay'):t.relay.invoke(*s.wire)
  self.assertEqual(app.booked,[])
  dead=self.target(closed_port());s=Source(dead.port);self.assertEqual(s.call()[0],'NOT_TAKEN');dead.relay.forward=t.relay.forward
  with self.assertRaisesRegex(dr.Refused,'replay'):dead.relay.invoke(*s.wire)
  self.assertEqual(app.booked,[])
 def test_not_genuine_or_foreign_roster_gets_no_signed_word(self):
  app=self.app();t=self.target(app.port);t.owner.relay_mode='CLOSED'
  s=Source(t.port);s.call();meta,body,sig=s.wire;fresh={**meta,'nonce':'1'*32}
  for m,b,g in ((fresh,body,sig),(meta,body+b' ',sig),({**meta,'target':'legal','target_boot':'f'*32},body,sig),({**meta,'target_boot':'F'*32},body,sig),({**meta,'target_boot':None},body,sig),({**meta,'source':'x','target_boot':'f'*32},body,sig),({**meta,'more':1,'target_boot':'f'*32},body,sig)):
   with self.assertRaises(dr.Refused):t.relay.invoke(m,b,g)
  self.doubt(Source(t.port,boots={**BOOTS,'seo':'c'*32}))
  unbound=self.target(app.port,bound=False);self.doubt(Source(unbound.port));self.assertEqual(app.booked,[])
 def test_full_table(self):
  app=self.app();t=self.target(app.port);far=int(time.time())+60
  t.relay.seen={f'{i:032x}':(far,'DONE') for i in range(1024)};s=Source(t.port);self.assertEqual(s.call()[0],'NOT_TAKEN');self.assertIn(s.wire[0]['nonce'],t.relay.seen)
  t.relay.seen={f'{i:032x}':(far,'REFUSED') for i in range(1024)};self.assertEqual(Source(t.port).call(),('ANSWER',201)) # Refusals do not use up the room for work.
  t.relay.seen={f'{i:032x}':(far,'REFUSED') for i in range(8192)};self.doubt(Source(t.port)) # Cannot be burned, so it is not signed.
  self.assertEqual(len(app.booked),1)

class Reads(Base):
 def test_failed_reads_are_no_doubt_on_either_side(self):
  app=self.app(after=lambda s:s.shutdown(socket.SHUT_RDWR));t=self.target(app.port);s=Source(t.port)
  self.assertEqual(s.call(READ)[0],'LOST');self.assertTrue(s.relay.settled());self.assertTrue(until(t.relay.settled));self.assertEqual(app.booked[0][0],'GET')
  self.assertEqual(s.call(WRITE)[0],'LOST');self.assertTrue(s.relay.unknown);self.assertTrue(t.relay.unknown) # The same cut on a write is.
 def test_read_cut_on_the_wire(self):
  app=self.app();t=self.target(app.port)
  for k in ({'up':0},{'up':300},{'down':0},{'down':100}):
   s=Source(self.cut(t.port,**k).at);self.assertEqual(s.call(READ)[0],'LOST');self.assertTrue(s.relay.settled())
 def test_a_read_never_clears_doubt(self):
  app=self.app(after=lambda s:s.shutdown(socket.SHUT_RDWR));t=self.target(app.port);t.relay.unknown=True;s=Source(t.port);self.assertEqual(s.call(READ)[0],'NOT_TAKEN');self.assertTrue(t.relay.unknown)
  t=self.target(app.port);entered=threading.Event();old=t.relay.forward
  def slow(*a):entered.set();t.relay.unknown=True;return old(*a)
  t.relay.forward=slow;Source(t.port).call(READ);self.assertTrue(entered.is_set() and t.relay.unknown)

class AtOnce(Base):
 def test_two_calls_one_lost_one_answered(self):
  meet=threading.Barrier(2,timeout=5);first=threading.Lock()
  def after(s):
   meet.wait()
   if first.acquire(False):s.shutdown(socket.SHUT_RDWR)
  app=self.app(after=after);t=self.target(app.port);s=Source(t.port);got=[]
  ts=[threading.Thread(target=lambda:got.append(s.call()[0])) for _ in range(2)];[x.start() for x in ts];[x.join() for x in ts]
  self.assertEqual(sorted(got),['ANSWER','LOST']);self.assertTrue(s.relay.unknown);self.assertTrue(t.relay.unknown);self.assertEqual(len(app.booked),2);self.assertEqual(s.relay.outgoing,0)
 def test_eight_at_once_two_work_six_are_told(self):
  gate=threading.Event();app=self.app(after=lambda s:gate.wait(10));t=self.target(app.port,timeout=10);self.assertEqual(t.slots,8);got=[]
  sources=[Source(t.port,m,timeout=10) for m in ('finance','legal','compliance','seo') for _ in range(2)]
  ts=[threading.Thread(target=lambda s=s:got.append((s,s.call()[0]))) for s in sources];[x.start() for x in ts]
  self.assertTrue(until(lambda:len(got)==6));self.assertEqual({g for _,g in got},{'NOT_TAKEN'});gate.set();[x.join() for x in ts]
  self.assertEqual(sorted(g for _,g in got),['ANSWER']*2+['NOT_TAKEN']*6);self.assertEqual(len(app.booked),2);self.assertFalse(any(s.relay.unknown for s,_ in got))
 def test_settled_waits_for_a_write_that_is_still_open(self):
  gate=threading.Event();app=self.app(after=lambda s:gate.wait(5));t=self.target(app.port,timeout=5);s=Source(t.port,timeout=5);x=threading.Thread(target=s.call);x.start()
  self.assertTrue(until(lambda:len(app.booked)==1));s.owner.relay_mode='CLOSED';self.assertFalse(s.relay.unknown);self.assertFalse(s.relay.settled());self.assertFalse(t.relay.settled())
  gate.set();x.join();self.assertTrue(s.relay.settled());self.assertEqual(s.call()[0],'LOST');self.assertFalse(s.relay.unknown) # Closed: nothing new leaves.

 def test_doubt_is_there_before_the_call_counts_as_ended(self):
  marks=[]
  class Watched(dr.Authority):
   def __setattr__(self,name,value):
    if name=='unknown' and value:marks.append((self.member,self.outgoing,self.active))
    super().__setattr__(name,value)
  app=self.app(after=lambda s:s.shutdown(socket.SHUT_RDWR));t=self.target(app.port);s=Source(t.port);s.relay.__class__=t.relay.__class__=Watched
  self.assertEqual(s.call()[0],'LOST');self.assertEqual(marks,[('ledger',0,1),('finance',1,0)])

class TheWholeLedger(Base):
 def test_only_this_read_may_be_large(self):
  """R33-NEM-1: every application reads the whole Ledger at its start."""
  for call,size,want in ((READ,5_000_000,'ANSWER'),(READ,dr.MAX_LEDGER,'ANSWER'),(READ,dr.MAX_LEDGER+1,'LOST'),(('GET','/ledger/verify',{},b''),dr.MAX_BODY+1,'LOST'),(WRITE,dr.MAX_BODY+1,'LOST'),(('GET','/ledger/verify',{},b''),dr.MAX_BODY,'ANSWER')):
   with self.subTest(call=call[:2],size=size):
    app=self.app(body=b'x'*size);t=self.target(app.port,timeout=20);s=Source(t.port,timeout=20)
    self.assertEqual(s.call(call)[0],want)
    if call[0]=='GET':self.assertFalse(s.relay.unknown or t.relay.unknown) # a read leaves no doubt, however it ends
 def test_the_application_gets_it_over_its_own_port(self):
  import http.client
  body=b'z'*20_000_000;app=self.app(body=body);t=self.target(app.port,timeout=20);s=Source(t.port,timeout=20)
  server=dr.BoundedServer(('127.0.0.1',0),dr.handler(lambda m,p,h,b:self.passed(s,m,p,b)));threading.Thread(target=server.serve_forever,daemon=True).start();self.addCleanup(lambda:(server.shutdown(),server.server_close()))
  c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=20);c.request('GET','/ledger/entries');time.sleep(3) # it reads slowly: longer than the two seconds of a small answer
  self.assertEqual(c.getresponse().read(),body);c.close()
 def passed(self,s,m,p,b):
  with EXCHANGE(lambda host,port,path,body,hs,limit:REAL('127.0.0.1',s.port,path,body,hs,limit=limit,timeout=20)):return s.local(m,p,{},b)
def main():
 role,port=sys.argv[1],int(sys.argv[2]);our.http_exchange=routed
 if role=='target':
  t=target(port,timeout=5);print(t.port,flush=True);signal.pause()
 print(Source(port).call()[0],flush=True)
if __name__=='__main__':
 if len(sys.argv)==3 and sys.argv[1] in ('target','source'):main()
 else:unittest.main()
