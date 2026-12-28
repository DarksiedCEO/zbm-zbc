"""The observer's durable schedule, and the list of what is not right at this moment.

complete() is internal and receives only the fixed authenticated completion adapter's result. One unresolved run
blocks another backup, never application admission, and never the telling: troubles() looks at the last due that has
no complete backup, whatever became of it. SQLite DELETE journaling bounds database+rollback journal to
approximately 2 MiB plus FS metadata.
"""
import copy,hashlib,re,sqlite3
from log_reconcile import ASK_FIRST
from pathlib import Path
from owner_wire import canonical,decode,Refused
from telling import when
MAX_TESTS=8;QUIET=900;AHEAD=900;WAY=900;LONGEST=12*3600 # no work may say that it takes longer: a hanging one is told on the same day
OVER=('COMPLETE','REPAIRED_COMPLETE','GIVEN_UP') # the next due counts
MEMBERS=('ledger','finance','legal','compliance','seo')
ANOTHER='the observer is armed for another first due'
NOBODY={'trouble':None,'way':None,'epoch':0,'heard':0,'command':None,'opened':None,'open':None,'start':0,'count':0,'notices':{},'refusal':None,'blocked':None}
NOTICES=('START_AT_RISK','STORAGE_HALF','STORAGE_URGENT','STORAGE_NOT_MEASURED','APPLICATION_SAYS_ITS_STORE_IS_DAMAGED','APPLICATION_DOES_NOT_ANSWER','NEW_MONEY_IS_HELD','NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE','WOULD_NOT_START_AGAIN','BOOKS_AND_STRIPE_DIFFER','NOBODY_COMPARES_BOOKS_AND_STRIPE','THE_WATCH_AFTER_THE_RECOVERY_IS_OVER')
STAGES={'before':'before it began','notify_started':'when it was announced to the observer','capture':'in the look before it, or while the five were shut','retire':'at its end','notify_complete':'when its end was announced','advance':'when the next one was prepared'}

def check(ok):
 if not ok:raise Refused('schedule/outbox evidence refused')
def valid_due(due):check(type(due)is int and 0<=due<=253402300799)
def valid_run(run):check(type(run)is str and re.fullmatch('cold-[0-9a-f]{32}',run)is not None)
def natural(v):return type(v)is int and 0<=v<2**60
def notices(rows):
 check(type(rows)is list and len(rows)<=32)
 for n in rows:check(type(n)is dict and set(n)=={'word','member','what','used','limit'} and n['word']in NOTICES and n['member']in (*MEMBERS,'coordinator') and (n['what']is None or type(n['what'])is str and re.fullmatch('[a-z ]{1,64}|(?:ask-first-)?[0-9a-f]{16}|[0-9a-f]{64}',n['what'])is not None) and natural(n['used']) and natural(n['limit']))
def refusal(r):check(r is None or type(r)is dict and set(r)=={'due','stage','member','word'} and natural(r['due']) and type(r['stage'])is str and re.fullmatch('[a-z_]{1,32}',r['stage'])is not None and (r['member']is None or r['member']in MEMBERS) and type(r['word'])is str and re.fullmatch('[A-Z0-9_]{1,96}',r['word'])is not None)
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
LAUNCHER='/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py '
COMMANDS='repair (?:inspect|reopen|end-backup cold-[0-9a-f]{32})|recovery (?:report|check|yes [0-9a-f]{64})'
def whole(lines):
 """Each command that these lines name, as it is typed, and where."""
 named=list(dict.fromkeys(re.findall(COMMANDS,' '.join(lines))));return [*lines,*(['to be typed in the container of the coordinator:'] if named else []),*(LAUNCHER+c for c in named)]
class Schedule:
 def __init__(self,path,*,check_same_thread=True):
  self.path=Path(path);self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  check(not self.path.is_symlink())
  self.db=sqlite3.connect(self.path,timeout=2,isolation_level=None,check_same_thread=check_same_thread)
  self.db.execute('PRAGMA journal_mode=DELETE');self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA page_size=4096');self.db.execute('PRAGMA max_page_count=256')
  check(self.db.execute('PRAGMA quick_check').fetchone()==('ok',))
  self.db.executescript('CREATE TABLE IF NOT EXISTS schedule (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL); CREATE TABLE IF NOT EXISTS current (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL); CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, body TEXT NOT NULL);')
  self.own={};self.awake=None;self.quiet=self.meta('quiet',0)
 def meta(self,name,default=None):
  row=self.db.execute('SELECT body FROM meta WHERE name=?',(name,)).fetchone()
  return default if row is None else decode(row[0].encode())
 def remember(self,name,value):
  raw=canonical(value);check(len(raw)<=16384);self.db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(name,raw.decode()))
 def configuration(self):
  row=self.db.execute('SELECT body FROM schedule WHERE id=1').fetchone()
  if row is None:return None
  check(len(row[0])<=512);v=decode(row[0].encode())
  check(set(v)=={'version','first_due','cadence','grace'} and type(v['version'])is int and v['version']==1)
  valid_due(v['first_due']);check(type(v['cadence'])is int and 60<=v['cadence']<=2678400)
  check(type(v['grace'])is int and 1<=v['grace']<=86400);valid_due(v['first_due']+v['grace'])
  return v
 def arm(self,first_due,cadence,*,grace=900):
  valid_due(first_due);check(type(cadence)is int and 60<=cadence<=2678400)
  check(type(grace)is int and 1<=grace<=86400);valid_due(first_due+grace)
  v={'version':1,'first_due':first_due,'cadence':cadence,'grace':grace};self.transaction()
  try:
   old=self.configuration()
   if old is not None:
    if old!=v:raise Refused(ANOTHER)
   else:
    # No ambiguous retroactive migration of an already-running unarmed monitor.
    check(self.current() is None)
    self.db.execute('INSERT INTO schedule(id,body) VALUES(1,?)',(canonical(v).decode(),))
   self.db.commit();return v
  except BaseException:self.db.rollback();raise
 def monitoring(self):
  config=self.configuration()
  if config is None:return {'state':'UNARMED','expected_due':None}
  current=self.current();due=config['first_due']
  if current is not None:
   check(current['due']>=due and (current['due']-due)%config['cadence']==0)
   due=current['due']+(config['cadence'] if current['phase'] in OVER else 0)
  # A due that nobody began is over when the next one comes. This follows the clock and is never written down: a clock that was wrong leaves nothing behind.
  # A due that lies in the future although its backup is over was the word of a wrong clock: the clock of now decides which one is next.
  if current is not None and current['phase'] in OVER and self.awake is not None and current['due']>self.awake+AHEAD:due=config['first_due']
  if (current is None or current['phase'] in OVER) and self.awake is not None and self.awake>due:due+=(self.awake-due)//config['cadence']*config['cadence']
  valid_due(due);valid_due(due+config['grace'])
  return {'state':'ARMED','expected_due':due}
 def close(self):self.db.close()
 def transaction(self):self.db.execute('BEGIN IMMEDIATE')
 def current(self):
  row=self.db.execute('SELECT body FROM current WHERE id=1').fetchone()
  if row is None:return None
  check(len(row[0])<=8192);v=decode(row[0].encode())
  if type(v)is dict and v.get('phase')=='MISSED':return None # written by an early draft: nobody began it
  check(set(v)=={'due','trigger_id','run','phase','completion'});valid_due(v['due']);valid_run(v['run'])
  check(v['trigger_id']=='scheduled-'+str(v['due']) and v['phase'] in ('BOUND','DISPATCHED','FAILED',*OVER))
  return v
 def save(self,v):
  raw=canonical(v);check(len(raw)<=8192)
  self.db.execute('INSERT OR REPLACE INTO current(id,body) VALUES(1,?)',(raw.decode(),))
  if v['phase']in ('COMPLETE','REPAIRED_COMPLETE'):
   sane=[d for d in self.completed() if self.awake is None or d<=self.awake+AHEAD];self.remember('completed',sorted({*sane,v['due']})[-8:])
 def completed(self):
  v=self.meta('completed',[]);return v if type(v)is list else [v]
 def done(self,now):
  """The last due with a complete backup. One in the future proves nothing for the days until then."""
  return max((d for d in self.completed() if d<=now+AHEAD),default=0)
 def bind(self,due,run):
  valid_due(due);valid_run(run);self.transaction()
  try:
   config=self.configuration()
   if config is not None:check(due==self.monitoring()['expected_due'])
   old=self.current()
   if old and old['phase'] not in OVER:
    check(old['due']==due and old['run']==run);self.db.commit();return old
   if old:check((due>old['due'] or self.awake is not None and old['due']>self.awake+AHEAD) and (run!=old['run'] or old['phase']=='GIVEN_UP'))
   value={'due':due,'trigger_id':'scheduled-'+str(due),'run':run,'phase':'BOUND','completion':None};self.save(value);self.db.commit();return value
  except BaseException:self.db.rollback();raise
 def dispatched(self,due,run):
  self.transaction()
  try:
   v=self.current();check(v is not None and v['due']==due and v['run']==run and v['phase']=='BOUND');v['phase']='DISPATCHED';self.save(v);self.db.commit()
  except BaseException:self.db.rollback();raise
 def failed(self):
  self.transaction()
  try:
   v=self.current();check(v is not None and v['phase'] in ('BOUND','DISPATCHED'));v['phase']='FAILED';self.save(v);self.db.commit()
  except BaseException:self.db.rollback();raise
 def complete(self,proof):
  check(type(proof)is dict and set(proof)=={'due','trigger_id','run','catalog_sha256','catalog_snapshot','completion_sha256'})
  for k in ('catalog_sha256','catalog_snapshot','completion_sha256'):check(type(proof[k])is str and re.fullmatch('[0-9a-f]{64}',proof[k])is not None)
  self.transaction()
  try:
   v=self.current();check(v is not None and v['phase']=='DISPATCHED' and all(proof[k]==v[k] for k in ('due','trigger_id','run')))
   v.update(phase='COMPLETE',completion=copy.deepcopy(proof));self.save(v);self.db.commit()
  except BaseException:self.db.rollback();raise
 def observe(self,now):
  """The clock goes on."""
  valid_due(now);self.transaction()
  try:
   v=self.current();early=v is not None and v['phase']in OVER and v['due']>now+AHEAD
   if early or any(d>now+AHEAD for d in self.completed()):
    since=self.meta('ahead',0)
    if not since or since>now:self.remember('ahead',now)
    elif now-since>=1800: # nor for the day that will bear that date: it takes the date of the last due of now
     self.remember('completed',[d for d in self.completed() if d<=now+AHEAD]);config=self.configuration()
     if early and config:
      if now<config['first_due']:self.db.execute('DELETE FROM current')
      else:due=config['first_due']+(now-config['first_due'])//config['cadence']*config['cadence'];self.db.execute('UPDATE current SET body=? WHERE id=1',(canonical(dict(v,due=due,trigger_id='scheduled-'+str(due))).decode(),))
   elif self.meta('ahead',0):self.remember('ahead',0)
   self.quiet+=0 if self.awake is None else min(max(0,now-self.awake),600);self.awake=now # only while somebody listened
   if self.quiet-self.meta('quiet',0)>=60:self.remember('quiet',self.quiet)
   self.db.commit()
  except BaseException:self.db.rollback();raise
  return self.troubles(now)
 def begin_reports(self):
  self.transaction()
  try:s=self.meta('state',NOBODY);self.remember('state',dict(s,start=s['start']+1,count=0));self.db.commit();return {'start':s['start']+1}
  except BaseException:self.db.rollback();raise
 def hear(self,b,now):
  """A report of a program of another version is heard as far as it can be read: unknown fields are left aside, and what cannot be judged is said as that."""
  if b.get('kind')=='way' and b.get('word')=='BUSY' and 'limit'not in b:b=dict(b,limit=4*3600) # until TALK 1 a work had no limit of its own
  try:return self.report(b,now)
  except (Refused,KeyError,TypeError,ValueError,AttributeError):
   return self.report({'run':'cold-'+'0'*32,'kind':'way','word':'PROGRAMS_OF_DIFFERENT_VERSIONS','member':None,'command':'deploy the observer and the coordinator again, of the same commit','open':b.get('open')is True,'opened':None,'notices':[],'refusal':None,'start':b.get('start'),'count':b.get('count')},now)
 def report(self,b,now):
  """What the coordinator says of itself. It clears no due and opens nothing. A word on the way (busy, settling, waiting) ends no trouble, and is none unless it lasts."""
  check(b['kind']in ('fine','shut','way','blocked') and type(b['open'])is bool and type(b['word'])is str and re.fullmatch('[A-Z0-9_]{1,96}',b['word'])is not None)
  check(b['member']is None or type(b['member'])is str and set(b['member'].split(','))<=set(MEMBERS));check(b['command']is None or type(b['command'])is str and re.fullmatch('[A-Za-z0-9 ,._-]{1,200}',b['command'])is not None)
  limit=b.get('limit');check(limit is None or natural(limit) and 0<limit<=LONGEST and b['kind']=='way')
  notices(b['notices']);refusal(b['refusal'])
  valid_run(b['run']);valid_due(now);o=b['opened'];check(o is None or type(o)is dict and set(o)=={'day','times'} and all(type(o[k])is int and 0<o[k]<10**6 for k in o));check(type(b['start'])is int and type(b['count'])is int)
  self.transaction()
  try:
   s=self.meta('state',NOBODY);t=s['trouble'];w=s['way']
   if b['start']!=s['start'] or b['count']<=s['count']:self.db.rollback();return {'heard':False}
   if b['kind']=='fine':new=dict(s,epoch=s['epoch']+bool(t or w or s.get('blocked')),trouble=None,way=None,blocked=None)
   elif b['kind']=='blocked':new=dict(s,trouble=None,way=None,blocked={'since':(s.get('blocked')or w or {'since':now})['since'],'word':b['word'],'member':b['member'],'command':b['command']}) # only "fine" ends it: another word, or something on the way, does not begin the time anew
   elif b['kind']=='shut':new=dict(s,way=None,trouble={'word':b['word'],'member':b['member'],'command':b['command'],'since':t['since'] if t and (t['word'],t['member'])==(b['word'],b['member']) else now})
   else:new=dict(s,way={'since':w['since'] if w and (w['word']==b['word'] or not w.get('limit') and not limit) else now,'word':b['word'],'open':b['open'],'member':b['member'],'limit':limit}) # a work has its own time, from its beginning
   if limit:new['worked']=now
   told=s.get('notices',{});new['notices']={k:dict(n,since=told.get(k,{}).get('since',now)) for k,n in ((n['word']+':'+n['member'],n) for n in b['notices'])};x=s.get('refusal');new['refusal']=b['refusal'] if x is None or b['refusal']is not None and b['refusal']['due']>x['due'] else x # a report that was on its way knows less than the word that came directly
   self.remember('state',dict(new,heard=now,**{k:b[k] for k in ('run','command','open','opened','count')}))
   if self.quiet:self.quiet=0;self.remember('quiet',0)
   if b['kind']=='fine' and 'RECOVERY_LOCKED'in self.meta('notes',{}):self.remember('notes',{k:n for k,n in self.meta('notes').items() if k!='RECOVERY_LOCKED'})
   self.db.commit()
  except BaseException:self.db.rollback();raise
  return {'heard':True}
 def refused(self,r):
  """Why a backup was refused. A word for the mail, no more."""
  refusal(r);self.transaction()
  try:self.remember('state',dict(self.meta('state',NOBODY),refusal=r));self.db.commit();return {'heard':True}
  except BaseException:self.db.rollback();raise
 def noted(self,key,identity,now):
  """Something that another program says once: the archive of incidents is full, a recovery is locked."""
  check(type(identity)is str and re.fullmatch('[0-9a-f]{64}',identity)is not None);self.transaction()
  try:
   notes=self.meta('notes',{})
   if notes.get(key,{}).get('identity')!=identity or notes[key]['at']<=self.done(now):self.remember('notes',dict(notes,**{key:{'identity':identity,'at':now}}))
   self.db.commit()
  except BaseException:self.db.rollback();raise
  return {'event_id':digest({'key':key,'identity':identity}),'retained':True}
 def archive_full(self,member,identity,now):
  check(member in ('coordinator',*MEMBERS));return self.noted('ARCHIVE_FULL:'+member,identity,now)
 def recovery_locked(self,run,identity,now):valid_run(run);return self.noted('RECOVERY_LOCKED',identity,now)
 @staticmethod
 def test_key(number):check(type(number)is int and 1<=number<=9999);return 'test-%04d'%number
 def test_alert(self,number,now):
  """One test mail for a number, for ever."""
  key=self.test_key(number);self.transaction()
  try:
   tests=self.meta('tests',{})
   if key not in tests:check(len(tests)<MAX_TESTS);self.remember('tests',dict(tests,**{key:now}))
   self.db.commit()
  except BaseException:self.db.rollback();raise
 def asked(self,number):return self.test_key(number)in self.meta('tests',{})
 def given_up(self,due,run):
  """A person opened the business again, or a backup was refused before it closed anything: this due is over, and that day has no backup."""
  valid_due(due);valid_run(run);self.transaction()
  try:
   v=self.current();check(v is not None and v['due']==due and v['run']==run)
   if v['phase'] not in OVER:v['phase']='GIVEN_UP';self.save(v)
   self.db.commit();return v
  except BaseException:self.db.rollback();raise
 def day_without(self,now):
  """The last due that has no complete backup, and what became of it: (due, FAILED | OVERDUE | MISSING, current), or None."""
  config=self.configuration();v=self.current();done=self.done(now)
  if config is None:return None
  first,step,grace=config['first_due'],config['cadence'],config['grace'];due=first+(now-grace-first)//step*step if now>=first+grace else None
  if v is not None and v['phase']in ('FAILED','GIVEN_UP') and (due is None or v['due']>due) and (v['phase']=='FAILED' or v['due']<=now+AHEAD):due=v['due'] # at once
  if due is None or due<=done:return None
  if v is not None and v['due']==due and v['phase']in ('BOUND','DISPATCHED') and self.works(now):return None
  if v is not None and v['phase']in OVER and v['due']>now+AHEAD:v=None # says nothing of today
  over=v is None or v['phase']in ('COMPLETE','REPAIRED_COMPLETE') or v['phase']=='GIVEN_UP' and v['due']!=due
  return due,'MISSING' if over else 'FAILED' if v['phase']in ('FAILED','GIVEN_UP') else 'OVERDUE',v
 def works(self,now):
  """The coordinator is at it, or was a moment ago, and is inside its limits."""
  s=self.meta('state',NOBODY);w=s['way'];return 0<=now-s.get('worked',0)<=WAY and not (w and w.get('limit') and not 0<=now-w['since']<=w['limit'])
 @staticmethod
 def careful(lines,w,due):
  """No mail advises a deployment without saying when it would break something."""
  if not any('deploy' in x for x in lines) or w and w['word'].startswith('RECOVERY_WAIT'):return lines # that one says it itself, and answers no inspect yet
  if w and w.get('limit'):return [x.replace('what to do: ','what to do: NOT NOW, but when it has ended: ',1) for x in lines]+['%s is under way, and a deployment breaks it.'%w['word']]
  return [*lines,'Before you deploy anything: repair inspect shows under "under_way" whether a backup, a reopening or a repair goes on. A deployment would break it.'+(' The next backup is due %s.'%when(due) if due else '')]
 @staticmethod
 def reason(r,due,command):
  """Why, and what to do. It never says that nothing is to be done: no cause is known here to pass by itself."""
  if r is None or r['due']!=due:return ['why: not known to the observer; the coordinator did not say it',command or 'what to do: look at the logs of backup-trigger and of the coordinator at that time. If the cause stays, the next one is refused as well']
  who=r['member'] or 'coordinator';why='why: %s, at %s, %s'%(r['word'],who,STAGES.get(r['stage'],'at the step '+r['stage']))
  more={'STORE_OVER_ITS_BACKUP_LIMIT':'no more clients until the storage release is in; call the coordinator. Until then every backup is refused, of all five',
   'THE_COORDINATOR_HAS_NO_ROOM_FOR_A_BACKUP_AND_ITS_WAY_BACK':'call the coordinator of this project: the volume of the coordinator is nearly full. Until then every backup is refused, of all five',
   'THE_COORDINATOR_CANNOT_WRITE':'call the coordinator of this project: the volume of the coordinator is full or broken. Until then every backup is refused, of all five',
   'NO_ROOM_FOR_A_BACKUP':'call the coordinator: the volume of %s has no room for a backup. Until then every backup is refused, of all five'%who,
   'THE_SERVICE_WOULD_NOT_START_AGAIN_ITS_LOG_NAMES_THE_LIST_TO_BE_APPROVED':'see the log of %s, WOULD_VOID, and the runbook, a service that would not start again. Until then every backup is refused, of all five'%who,
   'OWNER_CAPACITY_POLICY_MISMATCH':'give %s the same BACKUP_CAPACITY_POLICY as the coordinator and deploy it again. Until then every backup is refused, of all five'%who}.get(r['word'])
  return [why,command if command and ('end-backup'in command or not more) else 'what to do: '+more if more else 'what to do: look at the line BACKUP_REFUSED in the log of the coordinator. If the cause stays, the next one is refused as well']
 @staticmethod
 def notice(add,key,n):
  """What is not right although the business is open."""
  w,m,since=n['word'],n['member'],'since: '+when(n['since'])
  if w in ('STORAGE_HALF','STORAGE_URGENT'):
   full=n['used']>n['limit']
   if n['what']=='list of the copies':return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the list of the copies of the last backup has %d of the %d bytes that it may have.'%(n['used'],n['limit']),'At the limit every backup fails after the five were shut and opened again. The services stay open.',since,'what to do: call the coordinator of this project')
   if n['what']=='seconds to copy':return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the copy to B2 of %s took %d of the %d seconds that it may take.'%(m if m!='coordinator' else 'the last backup, its check,',n['used'],n['limit']),'At the limit every backup fails. The services stay open.',since,'what to do: call the coordinator of this project')
   if m in ('coordinator','observer'):return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the own volume of the %s is %d %% full: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),'When it is full nothing can be written there: no backup, and no reopening.' if m=='coordinator' else 'When it is full nobody can be mailed.',since,'what to do: call the coordinator of this project')
   add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: %s has used %d %% of what a backup allows: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),
    'No backup of any service is possible now. The services stay open.' if full else 'At the limit no backup of any service is possible any more. The services stay open.',since,
    'what to do: no more clients until the storage release is in; call the coordinator')
  elif w=='START_AT_RISK':add('START:'+m,w+(':FULL' if n['used']>n['limit'] else ':URGENT' if 100*n['used']>=80*max(1,n['limit']) else ''),'START AT RISK','what: %s has used %d %% of what a start allows: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),'At the limit a deployment or restart of any service shuts all five, and nothing opens them again.',since,'what to do: call the coordinator of this project; deploy only what cannot wait')
  elif w=='STORAGE_NOT_MEASURED':add(key,n['since'],'STORAGE','what: nobody has been able to measure the storage of %s for more than a day'%m,since,'what to do: look at the log of %s, and deploy %s again'%(m,m))
  elif w=='WOULD_NOT_START_AGAIN':
   var={'finance':'FIN','legal':'LEGAL','compliance':'COMPLIANCE'}.get(m,'')+'_RECONCILE_MODE'
   add(key,n['since'],'WOULD NOT START AGAIN','what: %s works, but it would not start again. The Ledger holds something that %s never did: it was away in the middle of a write.'%(m,m),'The business is open. Until this is ended no backup is made, and any restart of %s shuts all five.'%m,since,
    'what to do: call the coordinator of this project; its log and the Ledger contradict each other in another way. Deploy nothing' if n['what']is None else 'what to do: call the coordinator of this project BEFORE anything is approved or deployed. The list is longer than one write that was cut off: the volume may be older than the Ledger, and then real work would be declared void' if n['what'].startswith(ASK_FIRST)else 'what to do: this is your decision. The log of %s names the %d events that would be declared void (WOULD_VOID). If they may be: set %s to %s in Railway and deploy %s. It voids exactly this list and all open again by themselves. Then take the variable away'%(m,n['used'],var,n['what'],m))
  elif w=='NEW_MONEY_IS_HELD':add(key,n['since'],'NEW MONEY IS HELD','what: all five are open after the recovery, and what Stripe sends is booked. New invoices, payment pages and payouts wait for your yes.',
   'Nobody knows the decisions from between the backup and the loss: a hold, a stop, an approval.',since,*(['what to do: set the start command of this service to recover again. Only that role has the key of Stripe'] if n['limit'] else
   ['%d movements of Stripe are missing in the books.'%n['used'],'what to do: recovery report names each and what to do about it. Then recovery check'] if n['used'] else ['Nothing is missing in the books.','what to do: recovery check, and if it says the same: recovery yes '+n['what']]))
  elif w=='NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE':add(key,n['since'],'NEW MONEY IS HELD','what: all five are open after the recovery, but the books hold money that Stripe does not have, or has with another sum: %d lines. No yes is possible.'%n['used'],since,
   'what to do: recovery report names each under disagree. An entry by hand whose event came later is taken back by a correction that reverses it. Then recovery check')
  elif w=='BOOKS_AND_STRIPE_DIFFER':add(key,n['since'],'BOOKS AND STRIPE DIFFER','what: after the recovery and your yes the books and Stripe differ in %d things, at two looks. The business is open and new money is free.'%n['used'],'It may be that something was booked by hand and its event came later.',since,
   'what to do: recovery report names each. Where something is in the books twice, take the entry by hand back by a correction that reverses it. Then recovery check')
  elif w=='NOBODY_COMPARES_BOOKS_AND_STRIPE':add(key,n['since'],'NOBODY COMPARES','what: after a recovery the books are compared with Stripe every day, for %d more days. This service has no key of Stripe, so nobody does it.'%n['used'],'The business is open and new money is free.',since,'what to do: set the start command of this service to recover again until then')
  elif w=='THE_WATCH_AFTER_THE_RECOVERY_IS_OVER':add(key,n['since'],'RECOVERY IS OVER','what: no event from before the recovery can come any more, and the books are not compared by themselves any longer. All is open.',since,'what to do: give this service the start command of the coordinator back, and take BACKUP_RECOVERY_STRIPE_KEY away from it')
  elif w=='APPLICATION_SAYS_ITS_STORE_IS_DAMAGED':add(key,n['since'],'DAMAGED','what: the application of %s says that its own store is damaged or that a write to it failed'%m,since,'what to do: deploy %s again, then repair reopen. It is checked in full when it starts; for that all five are shut, and if the damage is real they stay shut until a recovery. If the business is in use, ask the coordinator of this project first'%m)
  elif w=='APPLICATION_DOES_NOT_ANSWER':add(key,n['since'],'NO_ANSWER','what: the application of %s runs, but does not answer'%m,since,'what to do: deploy %s again. If it does not open by itself within a minute: repair reopen'%m)
 def troubles(self,now):
  """Everything that is not right at this moment. key: what; epoch: which occurrence of it."""
  s=self.meta('state',NOBODY);out=[];done=self.done(now);good='last complete backup: '+('the one due '+when(done) if done else 'none yet')
  next_due=self.monitoring()['expected_due']
  def add(key,epoch,error,*lines,once=False,bad=True):lines=whole([*lines] if key=='NOT_HEARD' else self.careful([*lines],w,next_due));out.append({'key':key,'epoch':epoch,'error':error,'lines':[*lines,*([good] if bad and lines else [])],'once':once,'bad':bad})
  t=s['trouble'];w=s['way'];k=s.get('blocked');own=(t or k or {}).get('command') or s['command'];command='what to do: '+(own or 'repair reopen');gate='The common entrance is '+('open; only that service is shut.' if s['open'] else 'shut: none of the five services can be reached.')
  if t:
   who=t['member'] or 'the business'
   if t['word']=='GOOD_LOCATOR_NOT_KNOWN':add('SHUT:%s:all'%t['word'],s['epoch'],'LOCATOR','what: the exact place of the last good backup in B2 is not known on this volume. The business is open.','what to do: keep the volume of the coordinator, and look whether the next backup is good: that ends this','since: '+when(t['since']))
   else:add('SHUT:%s:%s'%(t['word'],t['member'] or 'all'),s['epoch'],'LOCKED','what: %s stays shut: %s'%(who,t['word']),gate,'since: '+when(t['since']),command)
  blocked=k and not t and not (w and w.get('limit')) and not 0<=now-k['since']<WAY
  if blocked:
   who=k['member'] or 'the coordinator'
   add('BLOCKED',s['epoch'],'NO_BACKUP_POSSIBLE','what: no backup can begin: %s, at %s. The business is open.'%(k['word'],who),'since: '+when(k['since']),command)
  if w and w.get('limit') and w['member']:add('DOWN:'+w['member'],s['epoch'],'LOCKED','what: %s does not answer or is shut, while %s is under way'%(w['member'],w['word']),gate,'what to do: wait until that has ended. The next mail then names the command')
  if w and w.get('limit') and not 0<=now-w['since']<=w['limit']:add('NOT_SETTLED:'+w['word'],s['epoch'],'NOT_SETTLED','what: %s has been going on for longer than all its limits allow'%w['word'],gate,'since: '+when(w['since']),'what to do: call the coordinator of this project, who reads its log first. Restart or replace no program before: that breaks what is still going on')
  elif w and not w.get('limit') and not 0<=now-w['since']<=WAY:add('NOT_SETTLED:'+w['word'],s['epoch'],'NOT_SETTLED','what: the coordinator does not come to an end: '+w['word'],gate,'since: '+when(w['since']),'what to do: '+s['command'] if s['command'] else 'what to do: call the coordinator of this project, who reads its log first')
  if self.quiet>=QUIET:add('NOT_HEARD',s['heard'],'NOT_HEARD','what: the coordinator does not report. Nobody knows whether the business is open.','last heard: '+(when(s['heard'])+(', at '+w['word'] if w else '') if s['heard'] else 'never'),'what to do: look in Railway whether the coordinator runs. If it has stopped, deploy it again. If it runs, leave it alone and call the coordinator of this project')
  x=self.day_without(now)
  if x and not (blocked and (x[2]is None or x[0]!=x[2]['due'])): # as long as no backup can begin, that state is told every day, and not each day by itself as well
   due,what,v=x;blocks=v is not None and v['phase']not in OVER
   add('NO_BACKUP:%d:%s'%(due,what),0,{'FAILED':'BACKUP_FAILED','OVERDUE':'OVERDUE','MISSING':'MISSING_TRIGGER'}[what],'what: no complete backup for the due of '+when(due),
    {'FAILED':'It failed'+(', and no other backup is begun until a person has ended it.' if blocks else '.'),'OVERDUE':'It was begun and has not ended.','MISSING':'None was begun.' if (s.get('refusal')or{}).get('due')==due else 'None was begun: backup-trigger did not come, or the coordinator did not hear it.'}[what],
    *(['The one that has to be ended first is that of '+when(v['due'])] if blocks and v['due']!=due else []),
    *self.reason(s.get('refusal'),due,command if blocks or own or t else None),once=True)
  for key,n in sorted({**s.get('notices',{}),**self.own}.items()):self.notice(add,key,n)
  for key,n in sorted(self.meta('notes',{}).items()):
   if key!='RECOVERY_LOCKED':
    if n['at']>done:add(key,n['identity'],'ARCHIVE_FULL','what: the four incident slots of %s are full; no backup until they are looked at'%key.split(':')[1],'since: '+when(n['at']),'what to do: see the runbook, finite incidents')
   elif not (t and t['word'].startswith(key)):add(key,n['identity'],'LOCKED','what: a recovery was refused and stays locked','since: '+when(n['at']),'what to do: see the runbook, recovery')
  o=s['opened']
  if o and 0<=now//86400-o['day']<=2:add('OPENED_BY_ITSELF:%d'%o['day'],0,'OPENED_BY_ITSELF','On %s services restarted cleanly. All five were shut for a moment and opened again by themselves, %d time%s.'%(when(o['day']*86400)[:10],o['times'],'' if o['times']==1 else 's'),'Nothing is to be done if somebody deployed that day. Otherwise look why they restart.',once=True,bad=False)
  for key,at in self.meta('tests',{}).items():
   if 0<=now-at<3600:add(key,0,'TEST',once=True)
  return out
