"""One line in the platform's log at every change of a supervisor. Fixed words only: never the text of an error, a value or a path.

A line is ZBM_BACKUP and one JSON object. word() gives the fixed word of a refusal: only a text that stands here is told, everything else is
UNCLASSIFIED_REFUSAL (a refusal of ours) or UNEXPECTED."""
import json,re,sys
WORDS=frozenset(t.upper().replace(' ','_').replace(';','').replace(',','').replace('-','_').replace('/','_') for t in (
 # the environment of an owner
 'explicit recovery selector required','fixed opt-in member/command required','unknown backup setting','dedicated token required','supervisor credentials required','credential separation required',
 'fixed one-volume layout required','exact member source required','external ingress must use27001','raw application secret requires existing entrypoint materialization','application setting aliases backup credential',
 'unknown application setting; update trusted allowlist','invalid environment entry','canonical existing volume/source required','existing application store required',
 'application startup/shutdown source prerequisite missing','root opt-in required','owner capacity policy mismatch',
 # an owner at work
 'owner already active','journal bound','journal member mismatch','journal capacity','existing application data required; restore first','relay roster not bound','duplicate child',
 'native child not ready','readiness child absent','readiness child changed','stop requires closed owned child','owned live process group required','owned process group survives',
 'Ledger nonclean exit','Python nonclean exit','locked head mismatch','dependency outcome unresolved','seal state','stopped source changed','source changed during seal','no durable seal','sealed state changed',
 'member service token missing','actual integrity refusal','not verified','close state','guard replaced','no stopped guard','owner fenced','owner fenced; deploy it again first',
 'a run that was opened is not begun again','not left in order','owner is leaving','owner was not left in order','store is not as it was left','idle retired journal required','journal disk mismatch',
 'a recovered run is not begun again','fresh isolated owner PID namespace required','another process in its container; end the open ssh session or deploy it again','strange entry in the store','its own scheduled work is under way; try again in a few minutes','an audit of SEO is under way; try again in a few minutes','its timetable does not answer; deploy it again first','all are opened, but one has not said so yet','the first due is too far ahead','the observer is armed for another first due','scheduled work did not end; deploy it again first','the Ledger is too large for a start; contact the coordinator of this project first','the volumes do not fit together; contact the coordinator of this project first','the volume is not of the last reopening; contact the coordinator of this project first','store over its backup limit','no room for a backup','application says its store is damaged; deploy it again first','application does not answer; deploy it again first','a backup limit is higher than recover can open','owned backend group unresolved','owner active','original store missing; restore required',
 'original process group remains','rearm first stage refusal','unresolved repair remains','interrupted rearm requires restore','control safety headroom','control total byte envelope','control inode envelope',
 'this restored store is not proved; the role recover and recover-trigger come first','its program does not end; deploy it again first','deploy it again with BACKUP_RECOVERY_MODE=1','this service waits for a restore on an empty volume','this service holds its own store and is started in the wrong mode','a control file of this volume is missing or unreadable',
 'the service waits for an approval of its list; its log names it','the volume of the service is older than the one it last worked on','the coordinator does not say how far this service had come; repair reopen','deployed again since the last reopening broke off','a volume could not be compared with what was seen on it; deploy it again first','what was seen on the volumes cannot be read; recover from the backup','the service cannot be reconciled with the Ledger; restore a backup','the service does not say what is to be reconciled',
 'the Ledger holds a line that this service has not; it would not start',
 'the service would not start again; its log names the list to be approved','the service cannot compare its log with the Ledger; try again in a few minutes',
 # the coordinator
 'this volume holds a recovery that is not over; use the role recover','the volume of this role cannot be read; deploy it again','another copy than that of the first request','this request contradicts the evidence; only a corrected one may be given','no try could begin; give the trigger again','immutable recovery selection','no recovery can begin here','the recovery request cannot be read; the line before says what is wrong','the backup is older than two days; the line before says what to do','the time of the backup has not come; the line before says what to do','recovery closed or unresolved',
 'transfer incomplete','programs of different versions','the service does not reach the coordinator','fresh remote mismatch','no backup can begin now','the volume of the coordinator is older than the services; repair reopen',
 'explicit fixed role required','fixed role/command required','dedicated coordination credential required','distinct supervisor credentials required','explicit supervisor root profile required',
 'fixed persistent volume required','volume alias','fixed first due required','coordinator already active','retained coordinator bound',
 'retained coordinator schema','control outcome unavailable','owner uncertain','owner boot changed','owner not fresh closed','owner of another run','owner does not begin again','fixed run action bound',
 'backup operation failed; retained','owner completion context','operation completion unknown','nobody waits for this order','operation pending or exhausted','different run cannot replace history','retired run cannot restart','terminal receipt reservation','exact command context','stopped owner barrier changed','coordinator operation active',
 'existing rearm; restore fallback required','owner not idle retired','only idle advanced coordinator may rearm','no owner restart','observer next due not established',
 'owner rearm unknown; restore required','owner rearm deadline; restore required','owner rearm status changed','another reopening came first','it stays shut','coordinator busy','interrupted write','the store could not be looked at; try again','a copy was begun; repair end-backup comes first','no copy was begun','this backup was ended','what was shown has changed','this is not the run of the coordinator','leftover is no file',
  # the observer
 'explicit alert enable required','alert credential shape','alert sender required','owned sender domain required','observer ownership/configuration refused','schedule/outbox evidence refused'))
def word(exc):
 text=getattr(exc,'code',None) or str(exc)
 if text in WORDS:return text
 found=re.sub('[ /-]','_',re.sub('[;,]','',text)).upper() if len(text)<=160 else ''
 if found in WORDS:return found
 return 'UNCLASSIFIED_REFUSAL' if type(exc).__name__=='Refused' else 'UNEXPECTED'
def say(who,**facts):
 """Never the reason that something fails: a log that cannot be written changes nothing."""
 try:
  print('ZBM_BACKUP '+json.dumps(dict(facts,who=who),sort_keys=True),flush=True)
 except (OSError,ValueError,TypeError):pass
def refused(who,exc,**facts):say(who,phase='REFUSED',reason=word(exc),**facts)
