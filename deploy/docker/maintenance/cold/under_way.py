"""What is under way at this moment, and how long it may take. One place: the programs take their limits from here or from b2_adapter, the look says the sum
to the observer, and the observer tells a work as hanging only after that, counted from the beginning of this work. A deployment breaks every work that is named here."""
import b2_adapter as b2
from owner_wire import MEMBERS,Refused,lost
STEP=50;SEAL=110;COPY=30 # an order of a backup; COPY: beside what the service allows itself
APPLICATION=480;ANSWER=60 # waited for before anybody is shut
SILENCE=300 # nobody answers at all: once a service is shut, and in a recovery, that is waited for beside the time of the step
STAGE=55 # one stage of a reopening at one service
RECOVERY=7200 # one service after the other reads its copy, each up to its own limit, and 15 minutes for the rest
TELL=900 # so much silence, summed, while all are shut: then a person hears who is waited for. It is no end
LATE=600 # beside every sum: lost orders that are given again, and the time between two looks
STEPS={'upload':b2.UPLOAD,'verify_remote':b2.VERIFY,'cleanup':b2.CLEANUP};REPAIRS={'retry-upload':9,'finish-cleanup':b2.CLEANUP}
def step(action,seal=None):return b2.of(STEPS[action],seal)+COPY if action in STEPS else SEAL if action=='seal' else STEP
def repair_step(command,seal):return b2.of(REPAIRS[command],seal)+COPY
def shut():return len(MEMBERS)*(SEAL+5*STEP) # close, stop, seal, restart, verify, publish
def copies(seals):return sum(step(a,s) for s in seals.values() for a in STEPS)+b2.catalog(seals.values())+len(seals)*STEP
def reopening():return APPLICATION+len(MEMBERS)*6*STAGE
def repair(seals):return copies(seals)+sum(repair_step('retry-upload',s) for s in seals.values())+b2.catalog(seals.values())
def alive(worker):return bool(worker and worker.is_alive())
def work(c):
 """(word, seconds) or None."""
 d=c.doc;seals=d.get('seals')or{}
 if alive(getattr(c,'scheduled_worker',None)):
  if d['phase']=='OPEN':return 'BACKUP_WAITS',APPLICATION+ANSWER+LATE
  if d['phase']in ('CLOSING','ALL_STOPPED_LOCKED','SEALING','ALL_SEALED','PUBLISHING') or not c.front.opened:return 'BACKUP_HAS_ALL_SHUT',shut()+LATE
  return 'BACKUP_COPIES',copies(seals)+LATE
 if alive(c.repair_worker):
  name=getattr(c.repair_worker,'name','')
  if name=='reopening':return 'REOPENING',reopening()+LATE
  if name=='end-backup':return 'END_BACKUP',LATE
  if name=='repair':return 'REPAIR_OF_A_COPY',repair(seals)+LATE
 return ('BUSY',shut()+LATE) if c.normal_active or alive(c.repair_worker) else None
def says(c):
 """For whoever gives a command: what is under way, and until when an answer is waited for."""
 w=work(c);return None if w is None else {'word':w[0],'seconds':w[1]}
class Silences:
 """How long nobody was heard, summed over all questions and orders since begin(). Kept per service: from the question that got no answer until the next answer."""
 def __init__(self,clock):self.clock=clock;self.begin()
 def begin(self):self.since={};self.total=0
 def of(self,client):
  def call(path,body):
   began=self.clock()
   try:v=type(client).call(client,path,body)
   except Refused as exc:
    if lost(exc):self.since.setdefault(client.member,began)
    else:self.heard(client.member)
    raise
   self.heard(client.member);return v
  client.call=call;return client
 def heard(self,m):
  t=self.since.pop(m,None)
  if t is not None:self.total+=self.clock()-t
 def told(self):
  """The services that do not answer now, once it is worth telling; '' if all of them do again. None: not yet."""
  since=dict(self.since);return ','.join(m for m in MEMBERS if m in since) if self.total+sum(self.clock()-t for t in since.values())>=TELL else None
