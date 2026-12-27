"""The observer's durable schedule, and the list of what is not right at this moment.

complete() is internal and receives only the fixed authenticated completion adapter's result. One unresolved run
blocks another backup, never application admission, and never the telling: troubles() looks at the last due that has
no complete backup, whatever became of it. SQLite DELETE journaling bounds database+rollback journal to
approximately 2 MiB plus FS metadata.
"""
import copy,hashlib,re,sqlite3
from pathlib import Path
from owner_wire import canonical,decode,Refused
from telling import when
MAX_TESTS=8;QUIET=900;WAY=900;WAY_SHUT=1800;WAY_OPEN=10800
OVER=('COMPLETE','REPAIRED_COMPLETE','GIVEN_UP') # the next due counts
MEMBERS=('ledger','finance','legal','compliance','seo')
NOBODY={'trouble':None,'way':None,'epoch':0,'heard':0,'command':None,'opened':None,'open':None,'start':0,'count':0}

def check(ok):
 if not ok:raise Refused('schedule/outbox evidence refused')
def valid_due(due):check(type(due)is int and 0<=due<=253402300799)
def valid_run(run):check(type(run)is str and re.fullmatch('cold-[0-9a-f]{32}',run)is not None)
def digest(v):return hashlib.sha256(canonical(v)).hexdigest()
class Schedule:
 def __init__(self,path,*,check_same_thread=True):
  self.path=Path(path);self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  check(not self.path.is_symlink())
  self.db=sqlite3.connect(self.path,timeout=2,isolation_level=None,check_same_thread=check_same_thread)
  self.db.execute('PRAGMA journal_mode=DELETE');self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA page_size=4096');self.db.execute('PRAGMA max_page_count=256')
  check(self.db.execute('PRAGMA quick_check').fetchone()==('ok',))
  self.db.executescript('CREATE TABLE IF NOT EXISTS schedule (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL); CREATE TABLE IF NOT EXISTS current (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL); CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, body TEXT NOT NULL);')
  self.awake=None;self.quiet=self.meta('quiet',0)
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
   if old is not None:check(old==v)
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
  if (current is None or current['phase'] in OVER) and self.awake is not None and self.awake>due:due+=(self.awake-due)//config['cadence']*config['cadence']
  valid_due(due);valid_due(due+config['grace'])
  return {'state':'ARMED','expected_due':due}
 def close(self):self.db.close()
 def transaction(self):self.db.execute('BEGIN IMMEDIATE')
 def current(self):
  row=self.db.execute('SELECT body FROM current WHERE id=1').fetchone()
  if row is None:return None
  check(len(row[0])<=8192);v=decode(row[0].encode())
  check(set(v)=={'due','trigger_id','run','phase','completion'});valid_due(v['due']);valid_run(v['run'])
  check(v['trigger_id']=='scheduled-'+str(v['due']) and v['phase'] in ('BOUND','DISPATCHED','FAILED',*OVER))
  return v
 def save(self,v):
  raw=canonical(v);check(len(raw)<=8192)
  self.db.execute('INSERT OR REPLACE INTO current(id,body) VALUES(1,?)',(raw.decode(),))
  if v['phase']in ('COMPLETE','REPAIRED_COMPLETE'):self.remember('completed',max(v['due'],self.meta('completed',0)))
 def bind(self,due,run):
  valid_due(due);valid_run(run);self.transaction()
  try:
   config=self.configuration()
   if config is not None:check(due==self.monitoring()['expected_due'])
   old=self.current()
   if old and old['phase'] not in OVER:
    check(old['due']==due and old['run']==run);self.db.commit();return old
   if old:check(due>old['due'] and (run!=old['run'] or old['phase']=='GIVEN_UP'))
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
   self.quiet+=0 if self.awake is None else min(max(0,now-self.awake),600);self.awake=now # only while somebody listened
   if self.quiet-self.meta('quiet',0)>=60:self.remember('quiet',self.quiet)
   self.db.commit()
  except BaseException:self.db.rollback();raise
  return self.troubles(now)
 def begin_reports(self):
  self.transaction()
  try:s=self.meta('state',NOBODY);self.remember('state',dict(s,start=s['start']+1,count=0));self.db.commit();return {'start':s['start']+1}
  except BaseException:self.db.rollback();raise
 def report(self,b,now):
  """What the coordinator says of itself. It clears no due and opens nothing. A word on the way (busy, settling, waiting) ends no trouble, and is none unless it lasts."""
  check(b['kind']in ('fine','shut','way') and type(b['open'])is bool and type(b['word'])is str and re.fullmatch('[A-Z0-9_]{1,96}',b['word'])is not None)
  check(b['member']is None or type(b['member'])is str and set(b['member'].split(','))<=set(MEMBERS));check(b['command']is None or type(b['command'])is str and re.fullmatch('[A-Za-z0-9 ,.-]{1,200}',b['command'])is not None)
  valid_run(b['run']);valid_due(now);o=b['opened'];check(o is None or type(o)is dict and set(o)=={'day','times'} and all(type(o[k])is int and 0<o[k]<10**6 for k in o));check(type(b['start'])is int and type(b['count'])is int)
  self.transaction()
  try:
   s=self.meta('state',NOBODY);t=s['trouble'];w=s['way']
   if b['start']!=s['start'] or b['count']<=s['count']:self.db.rollback();return {'heard':False}
   if b['kind']=='fine':new=dict(s,epoch=s['epoch']+bool(t or w),trouble=None,way=None)
   elif b['kind']=='shut':new=dict(s,way=None,trouble=t if t and (t['word'],t['member'])==(b['word'],b['member']) else {'word':b['word'],'member':b['member'],'since':now})
   else:new=dict(s,way=dict(w or {'since':now},word=b['word'],open=b['open']))
   self.remember('state',dict(new,heard=now,**{k:b[k] for k in ('run','command','open','opened','count')}))
   if self.quiet:self.quiet=0;self.remember('quiet',0)
   if b['kind']=='fine' and 'RECOVERY_LOCKED'in self.meta('notes',{}):self.remember('notes',{k:n for k,n in self.meta('notes').items() if k!='RECOVERY_LOCKED'})
   self.db.commit()
  except BaseException:self.db.rollback();raise
  return {'heard':True}
 def noted(self,key,identity,now):
  """Something that another program says once: the archive of incidents is full, a recovery is locked."""
  check(type(identity)is str and re.fullmatch('[0-9a-f]{64}',identity)is not None);self.transaction()
  try:
   notes=self.meta('notes',{})
   if notes.get(key,{}).get('identity')!=identity or notes[key]['at']<=self.meta('completed',0):self.remember('notes',dict(notes,**{key:{'identity':identity,'at':now}}))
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
  config=self.configuration();v=self.current();done=self.meta('completed',0)
  if config is None:return None
  first,step,grace=config['first_due'],config['cadence'],config['grace'];due=first+(now-grace-first)//step*step if now>=first+grace else None
  if v is not None and v['phase']in ('FAILED','GIVEN_UP') and (due is None or v['due']>due):due=v['due'] # at once
  if due is None or due<=done:return None
  over=v is None or v['phase']in ('COMPLETE','REPAIRED_COMPLETE') or v['phase']=='GIVEN_UP' and v['due']!=due
  return due,'MISSING' if over else 'FAILED' if v['phase']in ('FAILED','GIVEN_UP') else 'OVERDUE',v
 def troubles(self,now):
  """Everything that is not right at this moment. key: what; epoch: which occurrence of it."""
  s=self.meta('state',NOBODY);out=[];done=self.meta('completed',0);good='last complete backup: '+('the one due '+when(done) if done else 'none yet')
  def add(key,epoch,error,*lines,once=False,bad=True):out.append({'key':key,'epoch':epoch,'error':error,'lines':[*lines,*([good] if bad and lines else [])],'once':once,'bad':bad})
  t=s['trouble'];w=s['way'];command='what to do: '+(s['command'] or 'repair reopen');gate='The common entrance is '+('open; only that service is shut.' if s['open'] else 'shut: none of the five services can be reached.')
  if t:
   who=t['member'] or 'the business'
   if t['word']=='GOOD_LOCATOR_NOT_KNOWN':add('SHUT:%s:all'%t['word'],s['epoch'],'LOCATOR','what: the exact place of the last good backup in B2 is not known on this volume. The business is open.','what to do: nothing if the next backup is good; keep the volume of the coordinator','since: '+when(t['since']))
   else:add('SHUT:%s:%s'%(t['word'],t['member'] or 'all'),s['epoch'],'LOCKED','what: %s stays shut: %s'%(who,t['word']),gate,'since: '+when(t['since']),command)
  if w and not 0<=now-w['since']<=(WAY if w['word']!='BUSY' else WAY_OPEN if w['open'] else WAY_SHUT):add('NOT_SETTLED:'+w['word'],s['epoch'],'NOT_SETTLED','what: the coordinator does not come to an end: '+w['word'],gate,'since: '+when(w['since']),'what to do: look at its log; deploy it again')
  if self.quiet>=QUIET:add('NOT_HEARD',s['heard'],'NOT_HEARD','what: the coordinator does not report. Nobody knows whether the business is open.','last heard: '+(when(s['heard']) if s['heard'] else 'never'),'what to do: look at the coordinator in Railway and deploy it again')
  x=self.day_without(now)
  if x:
   due,what,v=x;blocks=v is not None and v['phase']not in OVER
   add('NO_BACKUP:%d:%s'%(due,what),0,{'FAILED':'BACKUP_FAILED','OVERDUE':'OVERDUE','MISSING':'MISSING_TRIGGER'}[what],'what: no complete backup for the due of '+when(due),
    {'FAILED':'It failed'+(', and no other backup is begun until a person has ended it.' if blocks else '.'),'OVERDUE':'It was begun and has not ended.','MISSING':'None was begun: backup-trigger did not come, or it found the business shut.'}[what],
    *(['The one that has to be ended first is that of '+when(v['due'])] if blocks and v['due']!=due else []),
    command if blocks or s['command'] or t else 'what to do: nothing now, the next due counts. The reason stands in the log of the coordinator or of backup-trigger at that time.',once=True)
  for key,n in sorted(self.meta('notes',{}).items()):
   if key!='RECOVERY_LOCKED':
    if n['at']>done:add(key,n['identity'],'ARCHIVE_FULL','what: the four incident slots of %s are full; no backup until they are looked at'%key.split(':')[1],'since: '+when(n['at']),'what to do: see the runbook, finite incidents')
   elif not (t and t['word']==key):add(key,n['identity'],'LOCKED','what: a recovery was refused and stays locked','since: '+when(n['at']),'what to do: see the runbook, recovery')
  o=s['opened']
  if o and 0<=now//86400-o['day']<=2:add('OPENED_BY_ITSELF:%d'%o['day'],0,'OPENED_BY_ITSELF','On %s services restarted cleanly. All five were shut for a moment and opened again by themselves, %d time%s.'%(when(o['day']*86400)[:10],o['times'],'' if o['times']==1 else 's'),'Nothing is to be done if somebody deployed that day. Otherwise look why they restart.',once=True,bad=False)
  for key,at in self.meta('tests',{}).items():
   if 0<=now-at<3600:add(key,0,'TEST',once=True)
  return out
