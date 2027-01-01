"""The observer's durable schedule, and the list of what is not right at this moment.

complete() is internal and receives only the fixed authenticated completion adapter's result. One unresolved run
blocks another backup, never application admission, and never the telling: troubles() looks at the last due that has
no complete backup, whatever became of it. SQLite DELETE journaling bounds database+rollback journal to
approximately 2 MiB plus FS metadata.
"""
import copy,hashlib,re,sqlite3
import advice,last_good
from advice import DO,CALL,GIVE_KEY,TO_DO,UNKNOWN,BUSY
from datetime import datetime,timezone
from pathlib import Path
from owner_wire import canonical,decode,Refused
from telling import when,how_old
MAX_TESTS=8;QUIET=900;AHEAD=900;WAY=900;LONGEST=12*3600 # no work may say that it takes longer: a hanging one is told on the same day
OVER=('COMPLETE','REPAIRED_COMPLETE','GIVEN_UP') # the next due counts
MEMBERS=('ledger','finance','legal','compliance','seo')
ANOTHER='the observer is armed for another first due'
NOT_COMPARED='A_VOLUME_COULD_NOT_BE_COMPARED_WITH_WHAT_WAS_SEEN_ON_IT_DEPLOY_IT_AGAIN_FIRST'
KNOWN=('THE_VOLUME_OF_THE_SERVICE_IS_OLDER_THAN_THE_ONE_IT_LAST_WORKED_ON','THE_LEDGER_HOLDS_A_LINE_THAT_THIS_SERVICE_HAS_NOT_IT_WOULD_NOT_START') # these name the volume, or ask for it: no second advice beside them
NOBODY={'trouble':None,'way':None,'epoch':0,'heard':0,'command':None,'opened':None,'open':None,'start':0,'count':0,'notices':{},'refusal':None,'blocked':None}
NOTICES=('ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ','NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES','WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ','INVOICES_MAY_BE_FOR_THE_SAME_WORK','MONEY_BELONGS_TO_NO_INVOICE','ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ','IT_IS_OPEN_ON_AN_OLDER_VOLUME','A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT','START_AT_RISK','STORAGE_HALF','STORAGE_URGENT','STORAGE_NOT_MEASURED','APPLICATION_SAYS_ITS_STORE_IS_DAMAGED','APPLICATION_DOES_NOT_ANSWER','NEW_MONEY_IS_HELD','NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE','WOULD_NOT_START_AGAIN','BOOKS_AND_STRIPE_DIFFER','NOBODY_COMPARES_BOOKS_AND_STRIPE','BOOKS_AND_STRIPE_ARE_NOT_COMPARED','THE_WATCH_AFTER_THE_RECOVERY_IS_OVER','NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN','THE_DAILY_LOOK_FAILS','INVOICES_ARE_HELD','CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM','PAGES_CAN_STILL_BE_PAID','A_PAYMENT_IS_SETTLED_BY_A_PERSON','A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD','THE_SECOND_LOOK_IS_WAITED_FOR','INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP')
STAGES={'before':'before it began','notify_started':'when it was announced to the observer','capture':'in the look before it, or while the five were shut','retire':'at its end','notify_complete':'when its end was announced','advance':'when the next one was prepared'}

def check(ok):
 if not ok:raise Refused('schedule/outbox evidence refused')
def valid_due(due):check(type(due)is int and 0<=due<=253402300799)
def valid_run(run):check(type(run)is str and re.fullmatch('cold-[0-9a-f]{32}',run)is not None)
def natural(v):return type(v)is int and 0<=v<2**60
HELD=r'fin-inv-[0-9A-Z]{26} [A-Za-z0-9._:-]{1,128} [0-9]{1,9}\.[0-9]{2}' # an invoice, its client, its sum
def notices(rows):
 check(type(rows)is list and len(rows)<=32)
 for n in rows:check(type(n)is dict and set(n)=={'word','member','what','used','limit'} and n['word']in NOTICES and n['member']in (*MEMBERS,'coordinator') and (n['what']is None or type(n['what'])is str and re.fullmatch('[a-z ]{1,64}|(?:ask-first-)?[0-9a-f]{16}|[0-9a-f]{64}|HELD(?:,HELD){0,7}'.replace('HELD',HELD),n['what'])is not None) and natural(n['used']) and natural(n['limit']))
def understood(b):
 """The parts of a report that can be judged. Each other one costs only itself, and is named."""
 def fits(test,*x):
  try:test(*x);return True
  except (Refused,KeyError,TypeError,ValueError,AttributeError):return False
 out,bad=dict(b),[]
 rows=b.get('notices') if type(b.get('notices'))is list else bad.append('notices') or []
 good=[n for n in rows if fits(notices,[n])];out['notices']=good[:31]
 bad+=[re.sub('[^a-z ]+',' ',str(n.get('word') if type(n)is dict else 'notice').lower().replace('_',' '))[:64] or 'notice' for n in rows if not fits(notices,[n])]+(['more notices than fit'] if len(good)>31 else [])
 for k,good,instead in (('refusal',lambda v:refusal(v),None),('opened',lambda v:check(v is None or type(v)is dict and set(v)=={'day','times'} and all(type(x)is int and 0<x<10**6 for x in v.values())),None),
  ('member',lambda v:check(v is None or type(v)is str and set(v.split(','))<=set(MEMBERS)),None),('command',lambda v:check(v is None or type(v)is str and re.fullmatch('[A-Za-z0-9 ,._-]{1,200}',v)is not None),advice.NOT_UNDERSTOOD),
  ('word',lambda v:check(type(v)is str and re.fullmatch('[A-Z0-9_]{1,96}',v)is not None),'ITS_REASON_WAS_NOT_UNDERSTOOD')):
  if not fits(good,b.get(k)):out[k]=instead;bad.append(k)
 check(bad!=[])
 out['notices'].append({'word':'A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD','member':'coordinator','what':bad[0],'used':len(bad),'limit':0});return out
def refusal(r):check(r is None or type(r)is dict and set(r)=={'due','stage','member','word'} and natural(r['due']) and type(r['stage'])is str and re.fullmatch('[a-z_]{1,32}',r['stage'])is not None and (r['member']is None or r['member']in MEMBERS) and type(r['word'])is str and re.fullmatch('[A-Z0-9_]{1,96}',r['word'])is not None)
def others(n):more=n['used']-n['what'].count(',')-1;return ' and %d more'%more if more>0 else ''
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
  except (Refused,KeyError,TypeError,ValueError,AttributeError):pass
  try:return self.report(understood(b),now)
  except (Refused,KeyError,TypeError,ValueError,AttributeError):
   return self.report({'run':'cold-'+'0'*32,'kind':'way','word':'PROGRAMS_OF_DIFFERENT_VERSIONS','member':None,'command':advice.BOTH_AGAIN,'open':b.get('open')is True,'opened':None,'notices':[],'refusal':None,'start':b.get('start'),'count':b.get('count')},now)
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
 def good(self,v,now):
  """Where the last good backup is. Said again after each restart of the coordinator; only another place is news."""
  check(type(v)is dict and set(v)=={'made','locator','full'} and last_good.locates(v['locator']));x=v['full']
  valid_due(v['made'])
  check(x is None or type(x)is list and len(x)==4 and x[0]in MEMBERS and type(x[1])is str and re.fullmatch('[a-z ]{1,32}',x[1])is not None and natural(x[2]) and natural(x[3]) and x[3]>0);self.transaction()
  try:
   if (self.meta('good')or{}).get('locator')!=v['locator']:self.remember('good',dict(v,at=now))
   self.db.commit();return {'heard':True}
  except BaseException:self.db.rollback();raise
 def begun(self,run,made,now):
  """A recovery was asked for: from which backup, and how old it is."""
  valid_run(run);check(type(made)is int and 0<=made<=253402300799);self.transaction()
  try:
   if (self.meta('begun')or{}).get('run')!=run:self.remember('begun',{'run':run,'made':made,'at':now})
   self.db.commit();return {'heard':True}
  except BaseException:self.db.rollback();raise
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
  if w and w['word'].startswith('RECOVERY_WAIT') or not any('deploy' in x or advice.REOPEN in x for x in lines):return lines # that one says it itself, and answers no inspect yet
  if w and w.get('limit'):return [x.replace(DO,DO+advice.NOT_NOW,1) for x in lines]+['%s is under way, and a deployment breaks it. No other command begins before it has ended.'%w['word']]
  if not any('deploy' in x for x in lines):return lines
  return [*lines,'Before you deploy anything: repair inspect shows under "under_way" whether a backup, a reopening or a repair goes on. A deployment would break it.'+(' The next backup is due %s.'%when(due) if due else '')]
 @staticmethod
 def reason(r,due,command):
  """Why, and what to do. It never says that nothing is to be done: no cause is known here to pass by itself."""
  if r is None or r['due']!=due:return ['why: not known to the observer; the coordinator did not say it',command or DO+advice.LOOK_AT_THE_LOGS]
  who=r['member'] or 'coordinator';why='why: %s, at %s, %s'%(r['word'],who,STAGES.get(r['stage'],'at the step '+r['stage']))
  more=advice.BACKUP_REFUSED.get(r['word']);more=more and more%{'who':who}+advice.REFUSED_UNTIL
  return [why,command if command and ('end-backup'in command or not more) else DO+more if more else DO+advice.LOOK_AT_THE_LINE]
 @staticmethod
 def notice(add,key,n):
  """What is not right although the business is open."""
  w,m,since=n['word'],n['member'],'since: '+when(n['since'])
  if w in ('STORAGE_HALF','STORAGE_URGENT'):
   full=n['used']>n['limit']
   if n['what']=='list of the copies':return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the list of the copies of the last backup has %d of the %d bytes that it may have.'%(n['used'],n['limit']),'At the limit every backup fails after the five were shut and opened again. The services stay open.',since,DO+CALL)
   if n['what']=='seconds to copy':return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the copy to B2 of %s took %d of the %d seconds that it may take.'%(m if m!='coordinator' else 'the last backup, its check,',n['used'],n['limit']),'At the limit every backup fails. The services stay open.',since,DO+CALL)
   if m in ('coordinator','observer'):return add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: the own volume of the %s is %d %% full: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),'When it is full nothing can be written there: no backup, and no reopening.' if m=='coordinator' else 'When it is full nobody can be mailed.',since,DO+CALL)
   add('STORAGE:'+m,w+(':FULL' if full else ''),'STORAGE' if w=='STORAGE_HALF' else 'URGENT STORAGE','what: %s has used %d %% of what a backup allows: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),
    'No backup of any service is possible now. The services stay open.' if full else 'At the limit no backup of any service is possible any more. The services stay open.',since,
    DO+advice.NO_MORE_CLIENTS)
  elif w=='START_AT_RISK':add('START:'+m,w+(':FULL' if n['used']>n['limit'] else ':URGENT' if 100*n['used']>=80*max(1,n['limit']) else ''),'START AT RISK','what: %s has used %d %% of what a start allows: %s, %d of %d.'%(m,100*n['used']//max(1,n['limit']),n['what'],n['used'],n['limit']),advice.AT_THE_LIMIT,since,DO+advice.ONLY_WHAT_CANNOT_WAIT)
  elif w=='STORAGE_NOT_MEASURED':add(key,n['since'],'STORAGE','what: nobody has been able to measure the storage of %s for more than a day'%m,since,DO+advice.MEASURE%{'who':m})
  elif w=='WOULD_NOT_START_AGAIN':
   add(key,n['since'],'WOULD NOT START AGAIN','what: %s works, but it would not start again. The Ledger holds something that %s never did: it was away in the middle of a write.'%(m,m),'The business is open. Until this is ended no backup is made, and any restart of %s shuts all five.'%m,since,
    DO+(advice.CONTRADICTS if n['what']is None else advice.void(m,n['what'],n['used'])))
  elif w=='NEW_MONEY_IS_HELD' and n['limit']==2:add(key+':NO_YES',n['since'],'NEW MONEY IS NOT HELD','what: Finance holds no new money, although nobody said yes after the recovery. Invoices, payment pages and payouts go out.','It may be that a volume of Finance without the hold was put in.',since,DO+advice.NO_YES)
  elif w=='NEW_MONEY_IS_HELD' and n['what']is None:add(key,n['since'],'NEW MONEY IS HELD','what: all five are open after the recovery, and new invoices, payment pages and payouts wait for your yes.','The report of the comparison on the volume of the coordinator cannot be read, in none of its two copies.',since,DO+(GIVE_KEY if n['limit'] else advice.CHECK_MAKES_IT))
  elif w=='NEW_MONEY_IS_HELD':add(key,n['since'],'NEW MONEY IS HELD','what: all five are open after the recovery, and what Stripe sends is booked. New invoices, payment pages and payouts wait for your yes.',
   'Nobody knows the decisions from between the backup and the loss: a hold, a stop, an approval.',since,*([DO+GIVE_KEY] if n['limit'] else
   ['%d movements of Stripe are missing in the books.'%n['used'],DO+advice.MISSING] if n['used'] else ['Nothing is missing in the books.',DO+advice.YES+n['what']]))
  elif w=='NEW_MONEY_IS_HELD_BOOKS_AND_STRIPE_DISAGREE':add(key,n['since'],'NEW MONEY IS HELD','what: all five are open after the recovery, but the books hold money that Stripe does not have, or has with another sum: %d lines. No yes is possible.'%n['used'],since,
   DO+advice.DISAGREE)
  elif w=='BOOKS_AND_STRIPE_DIFFER' and n['limit']:add(key+':ONCE',n['since'],'BOOKS AND STRIPE DIFFER','what: after the recovery and your yes the books and Stripe differ in %d things, seen once. The second look that would confirm it has not come about.'%n['used'],'The business is open and new money is free. It may be that it was only under way at that moment.',since,
   DO+advice.ONCE)
  elif w=='BOOKS_AND_STRIPE_ARE_NOT_COMPARED':add(key,n['since'],'BOOKS NOT COMPARED','what: after a recovery the books are compared with Stripe every day. That has not come about '+('for %d hours'%n['used'] if n['used'] else 'at any known time')+': '+(n['what'] or UNKNOWN)+'.',('' if n['what']==BUSY else 'The business is open and new money is free. ')+'If something is in the books twice, nobody sees it. The watch does not end before a comparison has found nothing.',since,DO+TO_DO.get(n['what'],TO_DO[UNKNOWN]))
  elif w=='NOBODY_KNOWS_WHETHER_IT_WOULD_START_AGAIN':add(key,n['since'],'NOBODY KNOWS','what: %s is asked every few minutes whether it would start again. For more than a day it could not compare its log with the Ledger, so nobody knows.'%m,'The business is open. If the answer were no, a restart of %s would shut all five.'%m,since,DO+advice.NOBODY_KNOWS%{'who':m})
  elif w=='INVOICES_ARE_HELD':add(key,n['since'],'INVOICES ARE HELD','what: %s invoices are held by their names since the recovery%s. Their clients have paid, or can still pay, in a way that Finance does not know, so nobody is asked to pay them again: Finance makes and shows no page for them. Refused for good is every number that a page at Stripe names; an invoice that was sent without a page is known to nobody but the client and your sent mail: before you book a bank line, look whether the payer is the client of its invoice.'%(n['used'] or 'all',': '+n['what'].replace(',',', ')+others(n) if n['what'] else ''),*(['For one of them or more Finance does not know the invoice. So no payment page is made or shown for ANY invoice, except the ones that you release by name.'] if n['limit']==2 else []),since,
   DO+(advice.HELD_BY_NOBODY if n['limit']==1 else advice.LOST_AND_HELD if n['limit']==2 else advice.HELD_INVOICES))
  elif w=='WHO_ASKED_FOR_A_PAGE_CANNOT_BE_READ':add(key,n['since'],'WHO WAITS FOR US','what: of the clients of %d invoices nobody knows whether they asked for their payment page: %s%s.'%(n['used'],n['what'].replace(',',', '),others(n)) if n['what'] else 'what: who asked for a payment page and was told that we contact him cannot be read. Nobody is held now, but one of them may still wait for our word.',since,DO+advice.WHO_ASKED,once=True)
  elif w=='CLIENTS_WERE_TOLD_THAT_WE_CONTACT_THEM':add(key,n['since'],'CONTACT THESE CLIENTS','what: for %d invoices a client asked for his payment page and was told: we will contact you. %s%s.'%(n['used'],n['what'].replace(',',', '),others(n)),since,DO+(advice.CONTACT_THEM if n['limit'] else advice.CONTACT_FREE))
  elif w=='PAGES_CAN_STILL_BE_PAID':add(key,n['since'],'PAGES ARE OPEN','what: %d payment pages from before the disaster can still be paid, while a payment stands for an invoice that Finance does not know: %s%s.'%(n['used'],n['what'].replace(',',', '),others(n)),'the last of them ends: '+when(n['limit']),DO+advice.CLOSE_THE_PAGE)
  elif w=='INVOICES_MAY_BE_FOR_THE_SAME_WORK':add(key,n['since'],'THE SAME WORK','what: a lost payment is settled, and %d open invoices were made since the loss: %s%s. One of them may be for the same work, whoever it belongs to, so nobody is asked for them.'%(n['used'],n['what'].replace(',',', '),others(n)),since,DO+advice.STAY_HELD)
  elif w=='MONEY_BELONGS_TO_NO_INVOICE':add(key,n['since'],'PAID TWICE','what: %d payments, here or under way, are for an invoice that was paid with other money, and what is left of them is not ours: %s%s.'%(n['used'],n['what'].replace(',',', '),others(n)),since,DO+advice.SEE_SURPLUS)
  elif w=='INVOICES_WHOSE_MONEY_DOES_NOT_ADD_UP':add(key,n['since'],'LOOK AT THESE INVOICES','what: the money of %d invoices does not add up by itself, or Compliance holds it: %s%s. Nobody is asked to pay them, and no program says what is to be done.'%(n['used'],n['what'].replace(',',', '),others(n)),since,DO+advice.NOT_THE_SUM)
  elif w=='THE_SECOND_LOOK_IS_WAITED_FOR' and n['limit']:add(key+':DOOR',n['since'],'NO PAYMENT PAGES','what: Finance holds more invoices than the last comparison wants'+(': '+n['what'] if n['what'] else '')+'. Money came since of which nobody can tell whose it is, or Finance came back with an older list. So some clients, or all, get no payment page although they are to pay.',since,DO+TO_DO.get(n['what'],advice.COMPARES_ANEW))
  elif w=='THE_SECOND_LOOK_IS_WAITED_FOR':add(key,n['since'],'NO PAYMENT PAGES','what: a lost payment is settled by your word, but Finance could not be read once more since'+(': '+n['what'] if n['what'] else '')+'. Until then nobody knows whether the same work was ordered while you said it, so no payment page is made for any invoice.',since,DO+(TO_DO[n['what']]+'. ' if n['what'] in TO_DO else '')+advice.WAITS_FOR_THE_LOOK)
  elif w=='A_PAYMENT_IS_SETTLED_BY_A_PERSON':add(key+':'+n['what'],0,'SETTLED BY YOUR WORD','%d payments are settled by your word, and no invoice for their work is to be charged: %s%s.'%(n['used'],n['what'].replace(',',', '),others(n)),advice.TO_TAKE_IT_BACK,once=True,bad=False)
  elif w=='A_PART_OF_ITS_REPORT_WAS_NOT_UNDERSTOOD':add(key,n['since'],'A PART WAS NOT UNDERSTOOD','what: the coordinator reports as usual, but %d part%s of its report cannot be read here, first: %s. Everything else that it says is told as ever; what stood in that part is not.'%(n['used'],'s' if n['used']>1 else '',n['what']),since,DO+advice.NOT_READ_HERE)
  elif w=='IT_IS_OPEN_ON_AN_OLDER_VOLUME':add(key,n['since'],'OLDER VOLUME','what: %s is open, and its log ends before what was seen on it earlier. Work that was answered may be gone.'%m,since,DO+advice.CONTRADICTS)
  elif w=='A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT':add(key,n['since'],'OLDER VOLUME','what: the volume of %s lacks what was last seen on it at %s: %s.'%(m,when(n['limit']),'at least %d lines of its log'%n['used'] if n['used'] else 'how many lines is unknown'),since,DO+advice.IS_LACKING)
  elif w=='NOBODY_CAN_READ_WHAT_WAS_SEEN_ON_THE_VOLUMES':add(key,n['since'],'BOTH COPIES ARE BAD','what: the coordinator keeps twice how far each of the five had come, and neither copy can be read. It begins anew by itself as soon as all five are open, answer, and agree with the Ledger. Until then nobody notices if an older volume is put in.','since: '+when(n['since']),advice.PUT_NO_VOLUME,once=True,bad=False)
  elif w=='ONE_COPY_OF_WHAT_WAS_SEEN_ON_THE_VOLUMES_COULD_NOT_BE_READ':add(key,n['since'],'A COPY IS BAD','what: the coordinator keeps twice how far each of the five had come. One of the two copies could not be read, and the other one is used. The bad one is written anew by itself as soon as all are seen open.','since: '+when(n['since']),advice.IF_IT_COMES_AGAIN,once=True,bad=False)
  elif w=='ONE_COPY_OF_THE_REPORT_COULD_NOT_BE_READ':add(key,n['since'],'A COPY IS BAD','what: '+advice.ONE_COPY+'. After the yes the coordinator compares by itself at once.','since: '+when(n['since']),once=True,bad=False)
  elif w=='THE_DAILY_LOOK_FAILS':add(key,n['since'],'A LOOK FAILS','what: the coordinator looks at the storage, at the restarts and at the books by itself. That look has broken off each time for a quarter of an hour or longer, so what it told last may be old, and new troubles of that kind are not seen.','The business is open or shut as the other mails say.',since,DO+CALL)
  elif w=='BOOKS_AND_STRIPE_DIFFER':add(key,n['since'],'BOOKS AND STRIPE DIFFER','what: after the recovery and your yes the books and Stripe differ in %d things, at two looks. The business is open and new money is free.'%n['used'],'It may be that something was booked by hand and its event came later.',since,
   DO+advice.DIFFER)
  elif w=='NOBODY_COMPARES_BOOKS_AND_STRIPE':add(key,n['since'],'NOBODY COMPARES','what: after a recovery the books are compared with Stripe every day, '+('for %d more days'%n['used'] if n['used'] else 'and the last comparison that would end this has not been made')+'. This service has no usable key of Stripe, so nobody does it.','The business is open and new money is free.',since,DO+GIVE_KEY)
  elif w=='THE_WATCH_AFTER_THE_RECOVERY_IS_OVER':add(key,n['since'],'RECOVERY IS OVER','what: no event from before the recovery can come any more. The last comparison of the books with Stripe was made after that and found nothing, and they are not compared by themselves any longer. All is open.',since,DO+advice.TAKE_KEY)
  elif w=='APPLICATION_SAYS_ITS_STORE_IS_DAMAGED':add(key,n['since'],'DAMAGED','what: the application of %s says that its own store is damaged or that a write to it failed'%m,since,DO+advice.DAMAGED%{'who':m})
  elif w=='APPLICATION_DOES_NOT_ANSWER':add(key,n['since'],'NO_ANSWER','what: the application of %s runs, but does not answer'%m,since,DO+advice.NO_ANSWER%{'who':m})
 def troubles(self,now):
  """Everything that is not right at this moment. key: what; epoch: which occurrence of it."""
  s=self.meta('state',NOBODY);out=[];done=self.done(now);good='last complete backup: '+('the one due '+when(done) if done else 'none yet')
  next_due=self.monitoring()['expected_due']
  def add(key,epoch,error,*lines,once=False,bad=True):lines=whole([*lines] if key=='NOT_HEARD' else self.careful([*lines],w,next_due));out.append({'key':key,'epoch':epoch,'error':error,'lines':[*lines,*([good] if bad and lines else [])],'once':once,'bad':bad})
  t=s['trouble'];w=s['way'];k=s.get('blocked');own=(t or k or {}).get('command') or s['command'];command=DO+(advice.ONCE_MORE if own==advice.MEMORY_GONE else '')+(own or advice.REOPEN);gate='The common entrance is '+('open; only that service is shut.' if s['open'] else 'shut: none of the five services can be reached.')
  if t:
   who=t['member'] or 'the business'
   if t['word']=='GOOD_LOCATOR_NOT_KNOWN':add('SHUT:%s:all'%t['word'],s['epoch'],'LOCATOR','what: the exact place of the last good backup in B2 is not known on this volume. The business is open.',DO+advice.KEEP_VOLUME,'since: '+when(t['since']))
   else:add('SHUT:%s:%s'%(t['word'],t['member'] or 'all'),s['epoch'],'LOCKED','what: %s stays shut: %s'%(who,t['word']),gate,'since: '+when(t['since']),*([advice.PUT_BACK] if advice.REOPEN in command and t['word']not in KNOWN and advice.NEW_COORDINATOR not in command and advice.MEMORY_GONE not in command else []),command,*([advice.IF_AGAIN] if t['word']==NOT_COMPARED else []),*([advice.IF_NEITHER] if advice.NEW_COORDINATOR in command or advice.MEMORY_GONE in command else []))
  blocked=k and not t and not (w and w.get('limit')) and not 0<=now-k['since']<WAY
  if blocked:
   who=k['member'] or 'the coordinator'
   add('BLOCKED',s['epoch'],'NO_BACKUP_POSSIBLE','what: no backup can begin: %s, at %s. The business is open.'%(k['word'],who),'since: '+when(k['since']),command)
  if w and w.get('limit') and w['member']:add('DOWN:'+w['member'],s['epoch'],'LOCKED','what: %s does not answer or is shut, while %s is under way'%(w['member'],w['word']),gate,DO+advice.WAIT)
  if w and w.get('limit') and not 0<=now-w['since']<=w['limit']:add('NOT_SETTLED:'+w['word'],s['epoch'],'NOT_SETTLED','what: %s has been going on for longer than all its limits allow'%w['word'],gate,'since: '+when(w['since']),DO+advice.NOT_SETTLED)
  elif w and not w.get('limit') and not 0<=now-w['since']<=WAY:add('NOT_SETTLED:'+w['word'],s['epoch'],'NOT_SETTLED','what: the coordinator does not come to an end: '+w['word'],gate,'since: '+when(w['since']),DO+(s['command'] or advice.READS_ITS_LOG))
  if self.quiet>=QUIET:add('NOT_HEARD',s['heard'],'NOT_HEARD','what: the coordinator does not report. Nobody knows whether the business is open.','last heard: '+(when(s['heard'])+(', at '+w['word'] if w else '') if s['heard'] else 'never'),DO+advice.NOT_HEARD)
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
    if n['at']>done:add(key,n['identity'],'ARCHIVE_FULL','what: the four incident slots of %s are full; no backup until they are looked at'%key.split(':')[1],'since: '+when(n['at']),DO+advice.INCIDENTS)
   elif not (t and t['word'].startswith(key)):add(key,n['identity'],'LOCKED','what: a recovery was refused and stays locked','since: '+when(n['at']),DO+advice.SEE_RECOVERY)
  o=s['opened']
  if o and 0<=now//86400-o['day']<=2:add('OPENED_BY_ITSELF:%d'%o['day'],0,'OPENED_BY_ITSELF','On %s services restarted cleanly. All five were shut for a moment and opened again by themselves, %d time%s.'%(when(o['day']*86400)[:10],o['times'],'' if o['times']==1 else 's'),'Nothing is to be done if somebody deployed that day. Otherwise look why they restart.',once=True,bad=False)
  b=self.meta('begun')
  if b and 0<=now-b['at']<2*86400:add('RECOVERY_BEGUN:'+b['run'],0,'RECOVERY HAS BEGUN',advice.HOW_OLD%how_old(b['made'],b['at']),advice.A_NEWER_ONE,once=True,bad=False)
  g=self.meta('good')
  if g and 0<=now-g['at']<2*86400 and g['at']-g['made']<=86400: # a coordinator on an older volume names an older one again, later than the newest (item 117)
   x=g['full']
   add('BACKUP_DONE:'+g['locator']['set_id'],0,'BACKUP DONE','The backup of %s is complete: all five services are in B2, and each was read back from there.'%when(g['made']),
    *(['The fullest store: %s has used %d %% of what a backup allows (%s, %d of %d).'%(x[0],100*x[2]//x[3],x[1],x[2],x[3])] if x else []),advice.KEEP_THIS_MAIL,'"selection":'+canonical(last_good.entry(g['made'],g['locator'])).decode(),advice.NO_MAIL_NO_BACKUP,once=True,bad=False)
  for key,at in self.meta('tests',{}).items():
   if 0<=now-at<3600:add(key,0,'TEST',once=True)
  return out
