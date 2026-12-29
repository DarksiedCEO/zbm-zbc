"""One rule: as long as something is not right, a person is told at least once a day, and told means that the provider took the mail.

The state decides, not an event that was told once. Schedule.troubles() lists what is not right at this moment; here every address has its own
clock for each of them. A new trouble is told at once, one that lasts is told again every day, and a mail without a yes is sent again with the same
idempotency key until there is a yes or the trouble is over. Only the SAME trouble that ends and comes back is held back, after four mails
in a day, and the fourth says so. A time in the future silences nothing."""
import hashlib,json,sqlite3,threading
from datetime import datetime,timedelta,timezone
from pathlib import Path
from owner_wire import canonical,decode
from resend_receipts import FrozenResendRequest,validate_request
from supervisor_log import say
ADDRESSES=('andre@zbestmedia.com','hello@zbestmedia.com') # the second is a copy into the same inbox, no independent way
AGAIN=86400-300;DAY=86400;MOST=4;ROWS=128
WAITS=(30,120,600);LONGEST=1800 # about fifty tries in the life of one mail
LIFE=timedelta(hours=23) # The provider forgets a key after 24 h. Without any answer until then a new mail goes out: two are possible, none is not.
def wait(attempts):return WAITS[attempts-1] if attempts<=len(WAITS) else LONGEST
def when(t):return datetime.fromtimestamp(t,timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
def how_old(made,now):return when(made),'%d hours old'%(max(0,now-made)//3600) if made<=now+900 else 'of a time that has not come by the clock here, so one of the two clocks is wrong'
class Outbox:
 def __init__(self,root):
  root=Path(root);root.mkdir(mode=0o700,parents=True,exist_ok=True)
  self.db=sqlite3.connect(root/'outbox.sqlite',timeout=2,isolation_level=None,check_same_thread=False);self.lock=threading.RLock()
  self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA max_page_count=1024')
  self.db.execute('CREATE TABLE IF NOT EXISTS mail (address TEXT, key TEXT, body TEXT NOT NULL, PRIMARY KEY(address,key))')
 def rows(self):
  with self.lock:return {(a,k):decode(b.encode()) for a,k,b in self.db.execute('SELECT address,key,body FROM mail')}
 def put(self,address,key,row):
  with self.lock:self.db.execute('INSERT OR REPLACE INTO mail VALUES(?,?,?)',(address,key,canonical(row).decode()))
 def drop(self,address,key):
  with self.lock:self.db.execute('DELETE FROM mail WHERE address=? AND key=?',(address,key))
 def close(self):
  with self.lock:self.db.close()
NEW={'told':None,'times':[],'open':None,'last':None,'provider_id':None,'touched':0}
def today(row,now):return sum(now-DAY<t<=now for t in row['times'])
def due(row,trouble,now):
 """Whether this address has to hear of it now."""
 last=row['times'][-1] if row['times'] else None
 if row['told']==trouble['epoch'] and last is not None:return last>now or not trouble['once'] and last<=now-AGAIN # told in the future: the clock was wrong
 return today(row,now)<MOST
def level(x):
 """HALF, URGENT or FULL for what fills up; None for everything else."""
 if not x['key'].startswith(('STORAGE:','START:')) or type(x['epoch'])is not str:return None
 return 'FULL' if x['epoch'].endswith(':FULL') else 'URGENT' if 'URGENT' in x['epoch'] else 'HALF'
def compose(profile,address,trouble,row,now):
 lines=['This is a test of the backup alert. Nothing is wrong.' if trouble['error']=='TEST' else 'ZBM backup requires attention.' if trouble['bad'] else 'ZBM backup: for your information.','',*trouble['lines']]
 if trouble['bad'] and not trouble['once'] and today(row,now)==MOST-1:lines+=['','This has ended and come back %d times within a day. To spare you a flood, the next mail about this same thing comes when a day has passed since the first of them, if it is so then.'%MOST]
 elif trouble['bad'] and trouble['error']!='TEST':lines+=['','A mail comes every day until this is repaired.']
 lines+=['','written: '+when(now)]
 text=json.dumps({'from':profile.sender,'to':[address],'subject':'ZBM backup: '+trouble['error'],'text':'\n'.join(lines)+'\n'},sort_keys=True,separators=(',',':'),ensure_ascii=False)
 return {'epoch':trouble['epoch'],'body':text,'key':'backup/'+hashlib.sha256(canonical({'address':address,'key':trouble['key'],'epoch':trouble['epoch'],'written':now})).hexdigest(),'first':now,'attempts':0,'next':now}
def request(profile,o):
 body=o['body'].encode();first=datetime.fromtimestamp(o['first'],timezone.utc)
 return FrozenResendRequest('resend-receipt-v1','resend',profile.profile_id,profile.revision,body,hashlib.sha256(body).hexdigest(),o['key'],first,first+LIFE)
class Teller:
 def __init__(self,root,profile,send):self.outbox=Outbox(root);self.profile=profile;self.send=send;self.open={};self.logged=set()
 def lines(self,troubles):
  """The log of this very deployment says what stands: a line for every trouble when it is first seen here or changes its level, and one when it is over."""
  now={x['key']:level(x) for x in troubles if x['bad'] and x['error']!='TEST'}
  for k,v in now.items():
   if k not in self.open or self.open[k]!=v:say('observer',reason='TROUBLE',event=k,level=v)
  for k in self.open:
   if k not in now:say('observer',reason='OVER',event=k)
  self.open=now
 def tick(self,troubles,now):
  """One look and at most one mail. Nothing here is kept in memory: whatever is cut off goes on after a restart."""
  self.lines(troubles);t=int(now.timestamp());rows=self.outbox.rows();current={x['key'] for x in troubles};jobs=[]
  gone=sorted((row['touched'],a,k) for (a,k),row in rows.items() if k not in current and not k.startswith('test-'))
  for i,(touched,a,k) in enumerate(gone):
   if not t-2*DAY<touched<=t or i<len(rows)-ROWS:self.outbox.drop(a,k)
  for x in troubles:
   for a in ADDRESSES:
    row=rows.get((a,x['key']),NEW);o=row['open']
    if o is not None and (o['epoch']!=x['epoch'] or not validate_request(self.profile,request(self.profile,o),now)):o=None # another occurrence, or too old for its key
    if o is None and not due(row,x,t):continue
    o=o or compose(self.profile,a,x,row,t)
    if o['next']<=t:jobs.append((o['attempts'],o['next'],a,x['key'],dict(row,open=o)))
  if not jobs:return None
  _,_,a,k,row=min(jobs,key=lambda j:j[:4]) # what was tried least comes first
  o=dict(row['open'],attempts=row['open']['attempts']+1);o['next']=t+wait(o['attempts']);row=dict(row,open=o,touched=t)
  self.outbox.put(a,k,row) # before it goes out: a cut here only means the same key once more
  try:answer=self.send(request(self.profile,o),now)
  except Exception:answer={}
  answer=answer if type(answer)is dict else {};pid=answer.get('provider_message_id');before=row['last']
  if answer.get('outcome')=='accepted' and type(pid)is str and 0<len(pid)<=256:row=dict(row,told=o['epoch'],times=[*row['times'],t][-8:],open=None,last='ACCEPTED',provider_id=pid)
  else:row=dict(row,last='FAILED' if answer.get('outcome')=='failed' else 'UNKNOWN',provider_id=None)
  row['of']=[o['epoch'],o['first']];first=(a,k)not in self.logged;self.logged.add((a,k)) # the log of this very start says it too, if nothing has changed since the last one
  self.outbox.put(a,k,row)
  if first or row['last']!=before or row['last']=='ACCEPTED':self.log(k)
  return a,k,row['last']
 def words(self,key):
  rows=self.outbox.rows();return [rows.get((a,key),NEW) for a in ADDRESSES]
 def ids(self,key):return [r['provider_id'] for r in self.words(key) if r['provider_id']]
 def results(self,key):
  """What came of the mail about the same occurrence at both addresses, of the same day; None until both were tried for it."""
  p,s=self.words(key);a,b=p.get('of'),s.get('of')
  return (p['last'],s['last']) if p['last'] and s['last'] and type(a)is type(b)is list and a[0]==b[0] and abs(a[1]-b[1])<AGAIN//2 else None
 def log(self,key):
  r=self.results(key)
  if r:say('observer',reason='ALERT',event=key,primary=r[0],secondary=r[1],provider_message_ids=self.ids(key))
 def delivery(self,key):
  """ACCEPTED only if both were taken; PENDING until both were tried."""
  r=set(self.results(key)or());return 'PENDING' if not r else 'ACCEPTED' if r=={'ACCEPTED'} else 'UNKNOWN' if 'UNKNOWN' in r else 'FAILED'
 def close(self):self.outbox.close()
