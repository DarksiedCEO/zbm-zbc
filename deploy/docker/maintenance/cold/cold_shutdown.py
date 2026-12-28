"""Conventional in-process worker creation gate, no request identity or journal."""
import threading,time,contextlib
NAMES=frozenset(('fin-thin-client','legal-compliance38-call','cmp-legal-client'))
class Workers:
 def __init__(self):self.lock=threading.RLock();self.threads=set();self.closed=False;self.started=0;self.finished=0
 @contextlib.contextmanager
 def installed(self):
  original=threading.Thread.start;owner=self
  def start(t,*args,**kwargs):
   if t.name not in NAMES:return original(t,*args,**kwargs)
   with owner.lock:
    if owner.closed:raise RuntimeError('cold shutdown refuses new worker')
    owner.threads.add(t);run=t.run
    def finish():
     try:return run()
     finally:
      with owner.lock:owner.threads.discard(t);owner.finished+=1
    t.run=finish
    try:result=original(t,*args,**kwargs);owner.started+=1;return result
    except BaseException:owner.threads.discard(t);t.run=run;raise
  threading.Thread.start=start
  try:yield self
  finally:threading.Thread.start=original
 def close_and_join(self,seconds):
  end=time.monotonic()+seconds
  with self.lock:self.closed=True
  while True:
   with self.lock:current=tuple(self.threads)
   if not current:return True
   remaining=end-time.monotonic()
   if remaining<=0:return False
   for t in current:t.join(max(0,end-time.monotonic()))

ANSWERS=10 # seconds that an open request of SEO gets at a stop: an audit may last longer than any stop
def cut_off(service):
 """SEO with an audit under way: it is recorded as interrupted, in SEO's own way, and SEO is closed in the same breath: a closed one writes nothing more, and the audit ends at its next step on the web.
 -> (how many were interrupted, how many threads may still wait for a web page). One request may run several audits, one after the other: so it is asked until the last request has ended."""
 if not getattr(service,'running_audits',None):return 0,0
 with service.lock:
  now=set(service.running_audits);cut=sum(1 for a in now if service.audits[a]['status']=='running');service.running_audits.clear() # one that is done at this very moment stays done
  try:service.mark_interrupted_audits()
  except Exception:pass # the Ledger is away: SEO shows it as running elsewhere or interrupted, and its own job records it
  service.close()
 return cut,len(now)
def finish(service,workers,seconds=20):
 end=time.monotonic()+seconds;scheduler=getattr(service,'scheduler',None);audits,may=cut_off(service);left=0
 if scheduler is not None:
  if not scheduler.pause_and_drain(max(0,end-time.monotonic())):raise RuntimeError('scheduler drain incomplete')
  scheduler.stop();scheduler._thread.join(max(0,end-time.monotonic()))
  if scheduler.alive():raise RuntimeError('scheduler thread remains')
 if not workers.close_and_join(max(0,end-time.monotonic())):raise RuntimeError('thin client worker remains')
 # Uvicorn already drained HTTP tasks and its event loop has closed. AnyIO
 # worker threads must then stop; we do not infer writer exit from caller exit.
 for t in threading.enumerate():
  if t.name=='AnyIO worker thread':
   while t.is_alive() and time.monotonic()<end:t.join(.05);n,m=cut_off(service);audits+=n;may+=m
   if t.is_alive():
    left+=1
    if left>may:raise RuntimeError('native request worker remains') # only an audit of a closed service may still wait for a web page
 service.close()
 return {'clean':True,'scheduler_joined':scheduler is not None,'workers_started':workers.started,'workers_finished':workers.finished,'service_closed':service.closed,'audits_cut_off':audits,'audits_left':left}
