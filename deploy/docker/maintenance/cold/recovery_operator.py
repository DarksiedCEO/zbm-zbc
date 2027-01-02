"""One bounded nonsecret recovery trigger; the persistent service owns ingress."""
import hashlib,json,re,time
from datetime import datetime,timezone
import advice,last_good
from release import WHAT
from owner_wire import Refused,canonical,decode,lost,again
from packaged_restore import scope_fits
from telling import how_old,when
from under_way import RECOVERY as WHOLE,SILENCE

OLD=48*3600;CANNOT='the recovery request cannot be read; the line before says what is wrong';TOO_OLD='the backup is older than two days; the line before says what to do';NOT_YET='the time of the backup has not come; the line before says what to do'
QUOTES=dict.fromkeys(map(ord,'\u201c\u201d\u201e\u201f\u2033\u00ab\u00bb'),'"')
def made(v):return int(datetime.strptime(v,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp())
def no(word,says):exc=Refused(word);exc.says=says;return exc
def request_from_text(raw,now=None):
 """As a person really has it: wrapped, indented, quoted with >, with the quotes and blanks of a mail program. No value of a request has a blank or a < or > in it, so all of them go; the check of the entry says whether something else was
 lost. A refusal names the line and the field, and never a value: nobody knows what was pasted."""
 raw=re.sub('=[ \\t\\r]*\\n','\n',raw.translate(QUOTES))
 kept=[i for i,c in enumerate(raw) if not (c.isspace() or c in '<>\u200b\u200c\u200d\u2060\u00ad\ufeff')];text=''.join(raw[i] for i in kept)
 line=lambda at:raw.count('\n',0,kept[min(at,len(kept)-1)] if kept else 0)+1
 def bad(field,at=None):
  if at is None:at=max(0,text.find('"'+field.split('.')[-1]+'"'))
  return no(CANNOT,advice.NOT_READ%(line(at),field))
 if not 1<=len(text)<=16384:raise bad('it is empty or too long',0)
 if not text.startswith('{"'):raise bad('it does not begin with {"kind":"recover"',0)
 odd=next((i for i,c in enumerate(text) if not ' '<c<'\x7f'),None)
 if odd is not None:raise bad('a character stands there that belongs in no request',odd)
 try:v=decode(text.encode())
 except (Refused,RecursionError):
  try:json.loads(text)
  except (ValueError,RecursionError) as why:raise bad('it breaks off or is damaged there',getattr(why,'pos',0)) from None
  raise bad('a name stands in it twice',0) from None
 for x in ('kind','selection','scope'):
  if x not in v:raise bad(x+' is missing',0)
 if set(v)-{'kind','selection','scope','older'} or v['kind']!='recover':raise bad('kind is not recover, or something is in it that does not belong there',0)
 s=v['selection']
 if type(s)is not dict:raise bad('selection')
 for x in ('check','cutoff_utc','locator'):
  if x not in s:raise bad('selection.'+x+' is missing',max(0,text.find('"selection"')))
 l=s['locator']
 if type(l)is not dict or set(l)!=last_good.KEYS:raise bad('selection.locator')
 for x in sorted(l):
  if not last_good.fits(x,l):raise bad('selection.locator.'+x)
 try:at=made(s['cutoff_utc'])
 except (ValueError,TypeError):raise bad('selection.cutoff_utc') from None
 if not last_good.intact(s):raise bad('selection.check does not fit, so something in selection was changed or lost on the way',max(0,text.find('"selection"')))
 if not scope_fits(v['scope']):raise bad('scope')
 now=int(time.time() if now is None else now);about=advice.HOW_OLD%how_old(at,now)
 if v.get('older',l['set_id'])!=l['set_id']:raise bad('older names another backup')
 if 'older'not in v:
  if at>now+900:raise no(NOT_YET,about+'. '+advice.NOT_YET%(when(now),l['set_id']))
  if now-at>OLD:raise no(TOO_OLD,about+'. '+advice.TOO_OLD%l['set_id'])
 return {'kind':'recover','selection':{'cutoff_utc':s['cutoff_utc'],'locator':l},'scope':v['scope']},about

def wait_result(client,request,*,clock=time.monotonic,sleep=time.sleep):
 digest=hashlib.sha256(canonical(request)).hexdigest();end=clock()+WHOLE
 no=None
 try:again(lambda:client.call('/submit',request),SILENCE) # it begins once; the same request again only hears how it stands
 except Refused as exc:no=None if lost(exc) else exc
 while clock()<end:
  try:value=client.call('/status',{'kind':'recovery_status'})
  except Refused as exc:
   if not lost(exc):raise
   sleep(2);continue
  if type(value)is dict and value.get('state')=='NO_RECOVERY_HERE':exc=Refused('no recovery can begin here');exc.status=value;raise exc
  if type(value)is not dict or set(value)!={'state','request_sha256','why','tries','command'}:raise Refused('recovery response identity')
  if value['request_sha256']!=digest or no and value['state']not in ('CHECKS','RUNNING','OPEN'):exc=no or Refused('recovery response identity');exc.status=value;raise exc # refused, and why: value says how it stands
  if value['state']=='OPEN':return value
  if value['state']not in ('RUNNING','CHECKS'):exc=Refused('recovery closed or unresolved');exc.status=value;raise exc # WAIT: nothing was opened, and the same request may be given again; REOPEN: everything is proved, and command opens the rest
  sleep(2)
 raise Refused('recovery operator deadline; persistent service remains authoritative')

def ask(client,words,*,sleep=time.sleep):
 """report | check | yes <what the last check names> | page <invoice> | void <invoice> | settled | settled-undo <payment or page> | line, each once more with the digest that it shows. The report is whole or none."""
 if words[0]=='yes':return again(lambda:client.call('/submit',{'kind':'recovery_yes','yes_to':words[1]}))
 if words[0]in WHAT:
  if words[0]=='line':words=['line','line',*words[1:]]
  again(lambda:client.call('/submit',{'kind':'recovery_release','what':words[0],'name':words[1],'shown':words[2] if len(words)>2 else None}));end=time.monotonic()+4*SILENCE # a word compares first
  while True:
   v=again(lambda:client.call('/status',{'kind':'recovery_release'}))
   if v['state']!='RUNNING':break
   if time.monotonic()>end:raise Refused('it does not end; ask again later')
   sleep(1)
  if v['asked']!=[words[0],words[1],words[2] if len(words)>2 else None]:raise Refused('another command came between; give it again')
  if v['state']=='REFUSED':raise Refused(v['why'])
  return {k:x for k,x in v.items() if k!='asked'}
 part=lambda n:again(lambda:client.call('/status',{'kind':'recovery_report','part':n}))
 if words[0]=='check':
  again(lambda:client.call('/submit',{'kind':'recovery_check'}));end=time.monotonic()+4*SILENCE
  while (part(0)['check'] or {}).get('state')=='RUNNING':
   if time.monotonic()>end:raise Refused('the comparison does not end; ask again later')
   sleep(2)
 for _ in range(3): # it may be written anew while it is read
  rows=[part(0)]
  while len(rows)<rows[0]['parts']:rows.append(part(len(rows)))
  if len({r['sha256'] for r in rows})==1:
   first=rows[0];return {**{k:first[k] for k in ('held','check','yes_to','last_compared','next')},'report':decode(''.join(r['text'] for r in rows).encode())}
 raise Refused('the report changed while it was read; ask again')
