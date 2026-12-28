"""What a running application says of itself: asked by its own supervisor every 15 seconds, and never by a question that writes, that waits for another
service or that holds the application up. So the integrity routes are not asked: SEO's can write, Finance's keeps its lock while it reads the Ledger.
It goes straight to the application's own port: neither the gate nor the relay counts it as an open request.

bad: the application is certain that its own store is damaged or that a write to it failed. Everything else is no word of that.
silent: seconds since the last answer. It shuts nothing and restarts nothing.
working: its own timetable was at work when it was asked last; unheard: seconds since it said anything about that. Whoever is about to shut asks anew (works)."""
import threading,time
EVERY=15
# SEO's own state waits for a lock that it holds while it reads the Ledger: whether it answers is asked elsewhere, at its fixed list of prices.
SEO=('local log line ','the ledger holds anchors of another','the ledger holds anchors beyond') # not: the Ledger could not be read, or something is still to be settled
def certain(seen):
 """SEO says itself that its own store is damaged."""
 return type(seen)is dict and seen.get('ok')is False and str(seen.get('problem')).startswith(SEO)
def ask(o):
 """True: bad. False: it answers and knows of nothing. Anything else raises, and counts as no answer."""
 if o.member=='ledger':
  code,v=o.req('/ledger/verify',o.headers())
  if (code,v.get('valid'))not in ((200,True),(409,False)):raise ValueError('no answer')
  return code==409
 code,v=o.req(*(('/seo/v1/status',o.headers()) if o.member=='seo' else ('/health',)))
 if code not in (200,503) or type(v.get('status'))is not str:raise ValueError('no answer')
 seen=v.get('integrity') if o.member=='seo' else None
 return v['status']=='closed' or v.get('log_write_fault')is True or certain(seen)
class Watch:
 def __init__(self,o,clock=time.monotonic):self.o=o;self.clock=clock;self.child=None;self.good=self.heard=0;self.working=False;self.bad=False;self.asking=threading.Lock();self.thread=None
 def running(self):return self.o.child if self.o.phase=='OPEN' else None
 def look(self):
  with self.asking:
   child=self.running()
   if child is not self.child:self.child=child;self.good=self.heard=self.clock();self.bad=self.working=False
   if child is None:return
   if self.o.member=='seo':
    try:alive=self.o.req('/seo/v1/pricing',self.o.headers())[0]==200
    except Exception:alive=False
    if alive and self.running()is child:self.good=self.clock()
   self.works(2)
   try:bad=ask(self.o)
   except Exception:return
   if self.running()is child:self.good=self.clock();self.bad=bad
 def quiet(self):
  """Before a stop, with the phase no longer OPEN: a question that is on its way has ended (it takes 6 s at most), and none begins."""
  if self.asking.acquire(timeout=8):self.asking.release()
 def works(self,limit):
  """Asked now: is its own timetable at work? None: no answer within the limit."""
  child=self.o.child;s=self.o.scheduler_control
  if s is None:self.heard=self.clock();return False
  v=s.working(limit)
  if v is not None and self.o.child is child is self.child:self.working=v;self.heard=self.clock()
  return v
 def says(self):
  """What is known, without a question: a status never waits. None: no application is running, or it was not asked yet."""
  child=self.running()
  return None if child is None or child is not self.child else {'silent':max(0,int(self.clock()-self.good)),'bad':self.bad,'working':self.working,'unheard':max(0,int(self.clock()-self.heard))}
 def start(self):
  """Once for a supervisor, with its first application, whichever program started the supervisor."""
  if self.thread is not None:return
  def work():
   while True:self.look();time.sleep(EVERY)
  self.thread=threading.Thread(target=work,name='application-watch',daemon=True);self.thread.start()
class Nobody:
 """Until a supervisor watches."""
 def says(self):return None
 def quiet(self):pass
 def works(self,limit):return False
 def start(self):pass
