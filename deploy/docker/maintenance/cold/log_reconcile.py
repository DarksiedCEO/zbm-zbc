"""Would this service start again on its own store? If the Ledger goes away in the middle of a write, it holds something that the service never did. The service works on, but its next start refuses, and a nightly
backup, a release and a reopening all start it again. So it is asked while everybody is still open (starts_again), and nobody is shut for that.

Finance, Legal and Compliance: their own way out is a reconcile mode and a list that Andre voids (the README of each). Nobody reaches that route behind a shut supervisor, so the supervisor goes the way for him: it
shows what would be declared void, and does it only if <PREFIX>_RECONCILE_MODE names exactly that list. The service decides what may be voided, never this program.
A RULE OF THIS PROGRAM (Andre, 2026-12-28): his approval token declares something void only if the name that he has set is the name of the list that the service has just shown. Any other list is shown anew, and nothing is voided. The
services show their list to his token alone, so it is also what reads it (GET, which changes nothing).
SEO needs nobody's word: in its ordinary start it takes in a line that the Ledger vouches for and sets aside one that it does not. Only the start of an existing store refuses to do that, so it is started once the other way."""
import hashlib,http.client,json,time
from owner_wire import NoAnswer,Refused,canonical,again
import advice
from backup_room import CHECK
from supervisor_log import say
from restore_again import unproved
ROUTE={'finance':('/fin/v1/reconcile','FIN_RECONCILE_MODE'),'legal':('/legal/v1/reconcile','LEGAL_RECONCILE_MODE'),'compliance':('/compliance/v1/reconcile','COMPLIANCE_RECONCILE_MODE')}
WAITS='the service waits for an approval of its list; its log names it';FATAL='the service cannot be reconciled with the Ledger; restore a backup';UNREAD='the service does not say what is to be reconciled'
BEHIND='the Ledger holds a line that this service has not; it would not start';AGAIN='the service would not start again; its log names the list to be approved';SILENT='the service cannot compare its log with the Ledger; try again in a few minutes'
from advice import ASK_FIRST # the name of a list with more than one line of the service begins with it: one cut-off write has at most one, so real work may be among them (a volume that is older than the Ledger)
OLDER='the volume of the service is older than the one it last worked on'
UNREAD_NOW='a volume could not be compared with what was seen on it; deploy it again first'
UNHEARD='the coordinator does not say how far this service had come; repair reopen'
LOG={'finance':'fin_log.jsonl','legal':'legal_log.jsonl','compliance':'compliance_log.jsonl','seo':'seo_log.jsonl','ledger':'ledger.jsonl'}
LEFT=('pending.line','pending.discarded') # of SEO
def wanted(member,env):
 """Taken out of the environment of the application: 1 shows the list, the name of a list approves it."""
 v=env.pop(ROUTE[member][1],'').strip() if member in ROUTE else '';return '' if v in ('','0') else v
def headers(o):return {**o.headers(),'X-Andre-Approval-Token':o.env.get({'finance':'FIN','legal':'LEGAL','compliance':'COMPLIANCE'}[o.member]+'_ANDRE_APPROVAL_TOKEN','')}
def post(path,head,body):
 c=http.client.HTTPConnection('127.0.0.1',27000,timeout=CHECK)
 try:
  c.request('POST',path,canonical(body),{**head,'Content-Type':'application/json'});r=c.getresponse();raw=r.read(1048577)
  return r.status,json.loads(raw)
 finally:c.close()
def plan(o,seconds):
 """-> (its name, what it would declare void), or None. The name is that of the list alone: what the service writes meanwhile does not change it."""
 code,v=o.req(ROUTE[o.member][0],headers(o),seconds)
 try:
  if code!=200:raise Refused(UNREAD)
  if v['fatal']:raise Refused(FATAL)
  this={'head_sha256':v['head_sha256'],'void_lines':v['voidable']['lines'],'void_event_ids':v['voidable']['event_ids']}
  if not this['void_event_ids']:return None
  return (ASK_FIRST if len(this['void_lines'])>1 else '')+hashlib.sha256(canonical([o.member,v['epoch'],this['void_lines'],this['void_event_ids']])).hexdigest()[:16],this
 except (KeyError,TypeError):raise Refused(UNREAD) from None
def shown(o,name,this,recovery=False):
 if getattr(o,'would_void',None)!=name:say('owner',member=o.member,boot=o.boot,reason='WOULD_VOID',approve=name,events=len(this['void_event_ids']),lines=len(this['void_lines']),names=this['void_event_ids'][:20],first=advice.void(o.member,name,len(this['void_event_ids']),recovery))
 o.would_void=name
def last_line(o,size=None):
 """(where the last whole line of this service's log ends, its sha256), or None. size: the line that ends there."""
 with open(o.source/LOG[o.member],'rb') as f:
  f.seek(0,2);end=f.tell() if size is None else size
  if size is not None and f.tell()<size:return None
  raw,window=b'',8192
  while True: # the whole of that line, however long it is
   at=max(0,end-window);f.seek(at);raw=f.read(end-at);raw=raw[:raw.rfind(b'\n')+1]
   if at==0 or raw.count(b'\n')>1:break
   window*=8
 if not raw or size is not None and at+len(raw)!=size:return None
 return [at+len(raw),hashlib.sha256(raw[raw.rfind(b'\n',0,-1)+1:]).hexdigest()]
def log_end(o):
 """How far this service has come, for the coordinator, which keeps it on ANOTHER volume (condition). Only what was there at the last look too: a write that fails is cut off again by the service itself."""
 if o.phase!='OPEN':return None
 try:
  seen,at=getattr(o,'log_seen',(None,0));now=time.monotonic()
  if now-at<4 and at:return getattr(o,'log_stands',None)
  o.log_stands=[*seen,lines(o,seen[0])] if seen and last_line(o,seen[0])==seen else None;o.log_seen=(last_line(o),now)
  return o.log_stands
 except OSError:return None
def lines(o,end):
 """How many lines the log has up to there. Counted on from the last time, for it only grows."""
 at,n=getattr(o,'log_lines',(0,0));at,n=(at,n) if at<=end else (0,0)
 with open(o.source/LOG[o.member],'rb') as f:
  f.seek(at)
  while at<end:
   raw=f.read(min(1048576,end-at))
   if not raw:break
   at+=len(raw);n+=raw.count(b'\n')
 o.log_lines=(at,n);return n
def here(o):
 """[where the last whole line of this volume's log ends, its sha256, how many lines], or None."""
 try:v=last_line(o);return [*v,lines(o,v[0])] if v else None
 except OSError:return None
def tip(o):
 """What the Ledger holds of the last line of this service's log, if the two are of one age: [how many lines, the mark of the last one]. The services write that mark themselves before each line (their _commit)."""
 last=here(o)
 if last is None:return None if (o.source/LOG[o.member]).exists() else [0,'']
 with open(o.source/LOG[o.member],'rb') as f:epoch=hashlib.sha256(f.readline().rstrip(b'\n')).hexdigest()[:16]
 with open(o.source/LOG[o.member],'rb') as f:
  f.seek(max(0,last[0]-1048576*4));line=hashlib.sha256(f.read(last[0]-f.tell()).rstrip(b'\n').rsplit(b'\n',1)[-1]).hexdigest()
 return [last[2],hashlib.sha256(canonical({'epoch':epoch,'seq':last[2],'line_sha256':line})).hexdigest() if o.member=='seo' else line[:40]]
def settles(o):
 """Would its next start itself settle a write that was cut off? SEO does it alone, if it finds what is left of one; the others need a person's word for it (their variable)."""
 return any((o.source/n).exists() for n in LEFT) if o.member=='seo' else bool(o.reconcile)
def anchors(o):
 """Of the Ledger's own log, read only: for each service the last line that it has vouched for, as tip() says it."""
 raw=(o.source/LOG['ledger']).read_bytes() if (o.source/LOG['ledger']).exists() else b'';out={}
 for line in reversed(raw[:raw.rfind(b'\n')+1].splitlines()):
  if len(out)==4:break
  if b'"local_log_appended"' not in line and b'"log_anchor"' not in line:continue
  e=json.loads(line);m=e.get('department')
  if m in out or m not in LOG or e.get('event_type')!=('log_anchor' if m=='seo' else 'local_log_appended'):continue
  out[m]=[int(e['summary'].rsplit('#',1)[1]),e['payload_sha256']] if m=='seo' else [int(e['event_id'].split('-')[-2]),e['event_id'].split('-')[-1]]
 return out
def reaches(o,known):
 """Does the log of this volume hold the line up to which the coordinator has seen it? None: it could not be read now, and that says nothing about how old it is. A log that is not there is an answer."""
 try:return last_line(o,known[0])==known[:2]
 except (FileNotFoundError,KeyError):return False
 except OSError:return None
def compared(o,known):
 """For the coordinator, both from one state of the disk or neither."""
 holds,end=reaches(o,known),here(o)
 return {'reaches':holds if end or not (o.source/LOG[o.member]).exists() or not (o.source/LOG[o.member]).stat().st_size else None,'here':end}
def older(o):
 """Before the application is started: is this volume older than the one on which the service last worked? The coordinator knows how far it had come. -> True, False, or None: it was never seen.
 Without an answer nothing is started and nothing declared void: that the coordinator knows nothing is an answer."""
 if o.member not in ROUTE or unproved(o.root,o.journal.doc)is not None:return None # a recovery has filled it, and nobody has opened it since
 try:known=again(lambda:o.ask_coordinator({'kind':'log-end','member':o.member}),10)['log_end']
 except (Refused,KeyError,TypeError):
  say('owner',member=o.member,boot=o.boot,reason='NOBODY_SAYS_WHETHER_ITS_VOLUME_IS_OLDER')
  raise Refused(UNHEARD) from None
 if known is None:return None
 def read():
  holds=reaches(o,known)
  if holds is None:raise NoAnswer('the log could not be read')
  return holds
 try:holds=again(read,10)
 except Refused:
  say('owner',member=o.member,boot=o.boot,reason='ITS_VOLUME_COULD_NOT_BE_COMPARED');raise Refused(UNREAD_NOW) from None
 if holds:return False
 say('owner',member=o.member,boot=o.boot,reason='ITS_VOLUME_IS_OLDER',first=advice.OLDER%{'who':o.member});return True
def names(o):
 """A person has named a list, and did not only ask to see it."""
 return o.reconcile not in ('','1')
def starts_again(o,seconds=2):
 """Asked of an application that works. None: it would. Else (word, the name of the list, how many events)."""
 if o.member not in ROUTE:return None
 if not o.ledger_answers(seconds):return SILENT,None,0 # the service reads the Ledger under its own lock, up to 30 s, and answers nobody meanwhile: it is not asked while the Ledger hangs
 try:found=plan(o,seconds)
 except Refused as exc:
  if str(exc)==FATAL:return FATAL,None,0
  return SILENT,None,0
 except Exception:return SILENT,None,0 # it does not answer in time, or not in its own words
 if found is None:o.would_void=None;return None
 shown(o,found[0],found[1]);return AGAIN,found[0],len(found[1]['void_event_ids'])
def settle(o,send=None):
 """Before the ordinary start, if a person has asked for it. It ends with the application stopped in good order, or with a refusal that opens nothing."""
 send=send or post;filled=unproved(o.root,o.journal.doc)is not None # by a recovery that is not over
 o.launch(False,**{ROUTE[o.member][1]:'1'});found=plan(o,CHECK)
 if found:
  name,this=found
  if o.reconcile!=name:o.would_void=None;shown(o,name,this,filled);raise Refused(WAITS)
  code,done=send(ROUTE[o.member][0],headers(o),{'request_id':'supervisor-reconcile-'+name,**this})
  if code==409: # the service sees another list than the one that was just read, and has voided nothing. Or this deed was done before, and Legal does not say it a second time
   found=plan(o,CHECK);o.would_void=None
   if found:shown(o,*found,filled);raise Refused(WAITS)
  elif code!=200 or done.get('remaining_problems')!=[]:raise Refused(UNREAD)
  say('owner',member=o.member,boot=o.boot,reason='HAS_VOIDED',approve=name,events=len(this['void_event_ids']),record=done.get('reconcile_event_id'))
 o.stop_for_good()
def take_in(o):
 """SEO was cut off in the middle of a write: one start as if the store were not known, in which it settles that by itself."""
 from leftover import aside
 if not any((o.source/n).exists() for n in LEFT):return
 o.launch(False,ZBM_STARTUP_PROFILE='normal');code,v=o.req('/seo/v1/audit/integrity',o.headers(),CHECK)
 if code!=200 or v['integrity']['ok']is not True or v['ledger_valid']is not True:raise Refused(SILENT)
 o.stop_for_good();here=[n for n in LEFT if (o.source/n).exists()]
 for n in here:aside(o.source/n,o.root) # the Ledger does not know it, and all calls have ended: it was never done
 say('owner',member=o.member,boot=o.boot,reason='ITS_CUT_OFF_WRITE_IS_SETTLED',files=len(here))
