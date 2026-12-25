"""Pure custody/preflight proposal. No generation, serialization or apply capability.

Private fields contain sensitive in-memory objects: opaque repr is accidental
logging protection, not isolation from code running in the same Python process.
"""
import errno,fcntl,hashlib,json,os,re
from dataclasses import dataclass

class Refused(ValueError):pass
def need(ok):
 if not ok:raise Refused('credential preflight refused')
# Round 20: the one place that syncs, for every file and directory of a sitting (this module is the one the runner, the writer, the
# freeze and the converged-values helper all load, from checked bytes). On macOS os.fsync hands the data to the drive and does not make
# the drive write its cache; F_FULLFSYNC does. A file system that does not have it (a network or foreign disk) gets os.fsync; any other
# error is an error of the disk and is raised like one of os.fsync.
NO_FULL_SYNC=('ENOTSUP','EOPNOTSUPP','ENOTTY','EINVAL','ENOSYS')  # names: the numbers differ between Linux and macOS
def to_disk(fd):
 full=getattr(fcntl,'F_FULLFSYNC',None)
 if full is not None:
  try:
   fcntl.fcntl(fd,full)
   return
  except OSError as e:
   if errno.errorcode.get(e.errno) not in NO_FULL_SYNC:raise
 os.fsync(fd)
# Round 22 (rt-puppeteer K19 to K22): the one way a word that is not ours gets into a refusal or onto the screen. It stands in this module because the
# runner, the freeze, the writer and the converged-values helper all have it, from checked bytes, as with to_disk.
def outside(x,then='NOT_OUR_WORDS'):
 """A text from a file, a tool or a person, for a refusal: in double quotes, at most 80 characters (then [CUT:<its length>]), and behind it a fixed word of
 ours (`then`, a literal), so that no sentence of somebody else can end a line or look like advice. Everything that is not a plain printable character, and
 the three that could end or fake this form (the quote, the backslash and <), is written <U+....>: printing it escaped once more changes nothing."""
 try:text=x if type(x)is str else str(x)
 except Exception:text='a value of the type '+type(x).__name__  # too deep or too long for str()
 shown=''
 for n,ch in enumerate(text):
  one=ch if ' '<=ch<='~' and ch not in '"\\<' else '<U+%04X>'%ord(ch)
  if len(shown)+len(one)>80:return '"'+shown+'"[CUT:%d]:'%len(text)+then
  shown+=one
 return '"'+shown+'":'+then
QUOTED=re.compile(r'"[^"]*"(?:\[CUT:[0-9]+\])?(?::[A-Z_]+)?')  # a word of outside(), whole
def shortened(text,most):
 """Round 22, rule 45: a text of at most `most` characters. What is cut is said where it was, and the end always stays (80 characters, or half of a short
 text): the end is where a refusal says what to do. Round 23 (N2, rt-puppeteer n3_cut): a text with quoted words is cut between whole labels (, or ; stands between
 them), and where one label is longer than that, outside a quoted word: none of its words stands without its quotes."""
 if len(text)<=most:return text
 end=min(80,most//2)
 room=most-20
 if '"' not in text:
  cut=len(text)-room
  return text[:room-end]+'...[CUT:%d]...'%cut+text[-end:]
 inside={i for m in QUOTED.finditer(text) for i in range(m.start()+1,m.end())}
 places=[i for i in range(len(text)+1) if i not in inside]
 labels=[i for i in places if i and text[i-1] in ',;']
 tail=min([i for i in labels if len(text)-end<=i<len(text)] or [max(i for i in places if i<=len(text)-end)])
 if len(text)-tail>room:tail=len(text)  # one word longer than the whole text may be: only its place is said
 left=room-(len(text)-tail)
 head=max([i for i in labels if left//3<=i<=left] or [i for i in places if i<=left])
 return text[:head]+'...[CUT:%d]...'%(tail-head)+text[tail:]
@dataclass(frozen=True,repr=False)
class Cell:
 presence:str
 custody:str
 _value:object=None
 def __repr__(self):return '<CredentialCell redacted>'
 @classmethod
 def absent(cls):return cls('absent','none')
 @classmethod
 def supplied(cls,value):return cls('present','provided',value)
class Secret:
 __slots__=('_value',)
 def __init__(self,value):self._value=value
 def __repr__(self):return '<Credential redacted>'
class Plan:
 __slots__=('_deltas','_generation','_urls')
 def __init__(self,deltas,generation,urls):self._deltas=deltas;self._generation=tuple(generation);self._urls=dict(urls)
 def __repr__(self):return '<CredentialPlan HOLD; values redacted; no apply capability>'
 def summary(self):
  return {'state':'HOLD_GENERATION_REQUIRED' if self._generation else 'HOLD_NO_WRITER',
          'generation_needed':tuple('.'.join(k) for k in self._generation),
          'proposed_names':tuple('.'.join(k) for k in sorted(self._deltas)),
          'url_reference_names':tuple('.'.join(k) for k in sorted(self._urls))}
 def __reduce_ex__(self,protocol):raise TypeError('credential plan serialization refused')

GENERATED={('legal','LEGAL_LINK_TAG_KEY'),('legal','LEGAL_COMPLIANCE_CALLER_TOKEN'),('finance','FIN_COMPLIANCE_CALLER_TOKEN'),('seo','SEO_COMPLIANCE_CALLER_TOKEN'),('compliance','COMPLIANCE_SERVICE_TOKEN'),('compliance','COMPLIANCE_ANDRE_APPROVAL_TOKEN'),('compliance','COMPLIANCE_ONBOARDING_CALLER_TOKEN'),('compliance','COMPLIANCE_LEGAL_CALLER_TOKEN'),('compliance','LEDGER_SERVICE_TOKEN'),('client-portal','PORTAL_LEGAL_CALLER_TOKEN'),('client-portal','PORTAL_EVIDENCE_KEY'),('coordinator','BACKUP_COORD_TOKEN')}
DIRECT={
 ('legal','LEGAL_SERVICE_TOKEN'):(('finance','FIN_LEGAL_TOKEN'),('compliance','COMPLIANCE_LEGAL_TOKEN'),('client-portal','PORTAL_LEGAL_SERVICE_TOKEN')),
 ('finance','FIN_SERVICE_TOKEN'):(('seo','SEO_FINANCE_TOKEN'),('stripe-gateway','STRIPE_GATEWAY_FINANCE_TOKEN')),
 ('compliance','COMPLIANCE_SERVICE_TOKEN'):(('legal','LEGAL_COMPLIANCE_TOKEN'),('finance','FIN_COMPLIANCE_TOKEN'),('seo','SEO_COMPLIANCE_TOKEN')),
 ('legal','LEGAL_LINK_TAG_KEY'):(('client-portal','PORTAL_LINK_TAG_KEY'),),
 ('detection','ZBM_SERVICE_TOKEN'):(('orchestrator','DETECTION_SERVICE_TOKEN'),)}
CALLERS={
 ('finance','FIN_CALLER_TOKENS'):{'rail_gateway':('stripe-gateway','STRIPE_GATEWAY_CALLER_TOKEN'),'seo_02':('seo','SEO_FINANCE_CALLER_TOKEN'),'onboarding':('finance','FIN_ONBOARDING_CALLER_TOKEN')},
 ('compliance','COMPLIANCE_CALLER_TOKENS'):{'onboarding':('compliance','COMPLIANCE_ONBOARDING_CALLER_TOKEN'),'finance_31':('finance','FIN_COMPLIANCE_CALLER_TOKEN'),'legal_37':('legal','LEGAL_COMPLIANCE_CALLER_TOKEN'),'seo_02':('seo','SEO_COMPLIANCE_CALLER_TOKEN')},
 ('legal','LEGAL_CALLER_TOKENS'):{'finance_31':('finance','FIN_LEGAL_CALLER_TOKEN'),'onboarding':('legal','LEGAL_ONBOARDING_CALLER_TOKEN'),'compliance_38':('compliance','COMPLIANCE_LEGAL_CALLER_TOKEN'),'client_portal':('client-portal','PORTAL_LEGAL_CALLER_TOKEN')},
 ('seo','SEO_CALLER_TOKENS'):{}}
OWNERS=('ledger','legal','compliance','finance','seo')
for name in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY'):
 DIRECT[('coordinator',name)]=tuple((s,name) for s in OWNERS)
DIRECT[('coordinator','BACKUP_COORD_TOKEN')]=tuple((s,'BACKUP_COORD_TOKEN') for s in (*OWNERS,'observer','backup-trigger'))
LEDGER={('finance','LEDGER_SERVICE_TOKEN'):('finance-py','finance'),('legal','LEDGER_SERVICE_TOKEN'):('legal-py','legal'),('seo','LEDGER_SERVICE_TOKEN'):('seo-py','seo'),('orchestrator','LEDGER_SERVICE_TOKEN'):('orchestrator-go','revenue_recovery'),('detection','DETECTION_LEDGER_TOKEN'):('detection-py','rr_store'),('compliance','LEDGER_SERVICE_TOKEN'):('compliance-py','compliance')}
LEDGER_MAP=('ledger','LEDGER_CALLERS')
FORBIDDEN={('backup-trigger',n) for n in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN')}
FORBIDDEN|={('observer',n) for n in ('BACKUP_RESTIC_PASSWORD','BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RECOVERY_STRIPE_KEY')}
FORBIDDEN|={('coordinator',n) for n in ('BACKUP_RECOVERY_STRIPE_KEY','FIN_SERVICE_TOKEN','FIN_RAIL_GATEWAY_CALLER_TOKEN','BACKUP_RESEND_API_KEY')}
SINGLE={('observer','BACKUP_RESEND_API_KEY')}
ROLES=GENERATED|set(DIRECT)|set(LEDGER)|SINGLE|{r for m in CALLERS.values() for r in m.values()}
REQUIRED=ROLES|set(CALLERS)|{LEDGER_MAP}|FORBIDDEN|{d for dests in DIRECT.values() for d in dests}
CENTRAL='http://${{coordinator.RAILWAY_PRIVATE_DOMAIN}}:27001'
URLS={('client-portal','PORTAL_LEGAL_URL'):CENTRAL,('stripe-gateway','STRIPE_GATEWAY_FINANCE_URL'):CENTRAL,('orchestrator','LEDGER_SERVICE_URL'):CENTRAL,('detection','DETECTION_LEDGER_URL'):CENTRAL,('detection','DETECTION_COMPLIANCE_URL'):CENTRAL,('stripe-gateway','STRIPE_GATEWAY_FINANCE_PRIVATE_NAME'):'coordinator'}

# Application credential triples require URLs before the owner can rewrite them
# to its fixed authenticated loopback dependency relays.
URLS.update({
 ('legal','LEGAL_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('compliance','COMPLIANCE_LEGAL_URL'):'http://${{legal.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('finance','FIN_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
 ('seo','SEO_COMPLIANCE_URL'):'http://${{compliance.RAILWAY_PRIVATE_DOMAIN}}:27001',
})

def text(cell):
 need(type(cell)is Cell)
 if cell.presence=='absent':need(cell.custody=='none' and cell._value is None);return None
 need(cell.presence=='present' and cell.custody=='provided' and type(cell._value)is str and 0<len(cell._value)<=65536)
 return cell._value

def decode(raw):
 def unique(pairs):
  result={}
  for key,value in pairs:need(key not in result);result[key]=value
  return result
 try:value=json.loads(raw,object_pairs_hook=unique)
 except (ValueError,TypeError,RecursionError):raise Refused('credential map refused') from None
 need(type(value)is dict and len(value)<=128);return value

def token(value,role):
 need(type(value)is str and '${{' not in value)
 if role[1] in ('BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RESTIC_PASSWORD'):
  need(1<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
  if role[1]=='BACKUP_RESTIC_PASSWORD':need(32<=len(value)<=128)
  if role[1]=='BACKUP_RESEND_API_KEY':need(len(value)>=32)
  # Round 23 (N21, rt-gremlin zone.py): floors only, no format. Unproven: nobody of this lane could look at Backblaze's page; the brief of round 23 names examples of 25 characters (keyID) and 27 (applicationKey).
  if role[1]=='BACKUP_B2_KEY_ID':need(len(value)>=10)
  if role[1]=='BACKUP_B2_APPLICATION_KEY':need(len(value)>=20)
 else:need(re.fullmatch('[0-9a-f]{64}',value)is not None)
 return value

def grant(caller,department):return {'caller':caller,'departments':[department],'scope':'write'}
def rules(raw,pending=frozenset()):
 """Round 15 (brief items 8/9, rt-gremlin :220/:222; the ONE rulebook): every rule plan() applies to the raw values
 {slot: str or None}, written once. `pending` names slots whose value is not known yet (a hidden entry still to
 come): a rule that needs a pending slot is skipped and every other rule is applied. Each rule is a 'for every known
 value' rule, so a refusal with slots pending is also a refusal once they are known. plan() calls it with nothing
 pending; check_entry with everything but one slot pending; the writer at each hidden prompt with the values known
 so far. Returns (values by role, caller maps, LEDGER_CALLERS map or None if pending, roles to generate)."""
 P=frozenset(pending)
 need(type(raw)is dict and P<=REQUIRED and all(k in raw for k in REQUIRED-P))
 for k in sorted(REQUIRED-P):
  if k in FORBIDDEN or (k[0]=='backup-trigger' and k!=('backup-trigger','BACKUP_COORD_TOKEN')):need(raw[k]is None)
  need(raw[k]is None or (type(raw[k])is str and 0<len(raw[k])<=65536))
 maps={}
 for k in CALLERS:
  if k in P:continue
  if raw[k] is None:need(k==('compliance','COMPLIANCE_CALLER_TOKENS'));maps[k]={}
  else:maps[k]=decode(raw[k])
  for name,value in maps[k].items():
   need(type(name)is str and re.fullmatch('[a-zA-Z0-9_-]{1,128}',name)is not None);token(value,k)
  if k[0]in ('legal','compliance'):need(set(maps[k])<=set(CALLERS[k]))
 ledger=None;seen=set()
 if LEDGER_MAP not in P:
  need(raw[LEDGER_MAP]is not None);ledger=decode(raw[LEDGER_MAP]);need(bool(ledger))
  allowed={caller:department for caller,department in LEDGER.values()}
  for digest,g in ledger.items():
   need(type(digest)is str and re.fullmatch('[0-9a-f]{64}',digest)is not None and type(g)is dict)
   caller=g.get('caller');need(type(caller)is str and caller in allowed and caller not in seen and g==grant(caller,allowed[caller]));seen.add(caller)
 values={};generation=[];unknown=set()
 for role in sorted(ROLES):
  found=[];open_=False
  for slot in (role,*DIRECT.get(role,())):
   if slot in P:open_=True
   elif raw[slot]is not None:found.append(token(raw[slot],role))
  for mk,bindings in CALLERS.items():
   for name,source in bindings.items():
    if source!=role:continue
    if mk in P:open_=True
    elif name in maps[mk]:found.append(token(maps[mk][name],role))
  need(len(set(found))<=1)
  if found:values[role]=found[0]
  elif open_:unknown.add(role)
  elif role in PRESERVE_ONLY:pass  # round 13: absent and not created here; its grant must be absent too (below)
  else:need(role in GENERATED);generation.append(role)
 # Unknown retained Finance/SEO grants participate in credential reuse checks.
 distinct=list(values.values())
 for mk,bindings in CALLERS.items():
  if mk in maps:distinct.extend(v for k,v in maps[mk].items() if k not in bindings)
 need(len(distinct)==len(set(distinct)))
 if ledger is not None:
  for role,(caller,department) in LEDGER.items():
   if role not in values:
    if role not in unknown:need(caller not in seen)
    continue
   digest=hashlib.sha256(values[role].encode()).hexdigest()
   expected=grant(caller,department)
   if caller=='compliance-py':
    need((caller not in seen and digest not in ledger) or ledger.get(digest)==expected)
   else:need(ledger.get(digest)==expected)
  # Digest collision against every other logical plaintext role also refuses.
  for role,value in values.items():
   digest=hashlib.sha256(value.encode()).hexdigest()
   if digest in ledger:need(role in LEDGER and ledger[digest]==grant(*LEDGER[role]))
 return values,maps,ledger,generation

def plan(inventory):
 """All required slots explicitly known. Unmentioned application settings untouched.

No generation occurs. Missing eligible roles return zero deltas, requiring a
new complete preflight after future authorized generation supplies their values.
"""
 need(type(inventory)is dict and REQUIRED<=set(inventory))
 need(all(type(k)is tuple and len(k)==2 and all(type(x)is str for x in k) for k in inventory))
 for k in inventory:
  if k[0]=='backup-trigger' and k!=('backup-trigger','BACKUP_COORD_TOKEN'):need(text(inventory[k])is None)
 raw={k:text(inventory[k]) for k in REQUIRED}
 values,maps,ledger,generation=rules(raw)
 if generation:return Plan({},sorted(generation),URLS)
 deltas={}
 for role,value in values.items():
  for slot in (role,*DIRECT.get(role,())):
   if raw[slot]is None:deltas[slot]=Secret(value)
 for mk,bindings in CALLERS.items():
  updated=dict(maps[mk]);updated.update({name:values[role] for name,role in bindings.items()})
  if updated!=maps[mk]:deltas[mk]={name:Secret(value) for name,value in updated.items()}
 role=('compliance','LEDGER_SERVICE_TOKEN');digest=hashlib.sha256(values[role].encode()).hexdigest()
 if digest not in ledger:
  updated={k:dict(v,departments=list(v['departments'])) for k,v in ledger.items()};updated[digest]=grant(*LEDGER[role]);deltas[LEDGER_MAP]=updated
 return Plan(deltas,(),URLS)

# Round 13 (D-c, brief item 2 "work out generate-vs-pre-exist"): detection's ledger caller is PRESERVED when it exists
# and never created by Gate 5. provisioning_inventory.md lists it among the existing individual Ledger credentials
# whose grants Gate 5 preserves; it is created only by railway.md "Revenue Recovery: connecting a real store" (steps 6
# and 7: token, then the detection-py grant through devtools/ledger_callers.py). Production (Dec 22 pull) has no such
# name. Absent: nothing is written for it and a detection-py grant without its token refuses (the LEDGER loop).
PRESERVE_ONLY=frozenset({('detection','DETECTION_LEDGER_TOKEN')})

# Round 13 (Andre 05:39 PT "Fix all issues with the absolute best fix"; coordinator chose option A): the four backup and
# alert credentials are OPERATOR-ENTERED. When no slot of the role (itself or a direct copy) exists, the writer asks for
# the value with hidden Terminal input (typed from the password manager, twice), checks its format with token() (as
# for an existing value: printable ASCII, restic 32-128 characters, Resend at least 32, B2 keyID at least 10 and applicationKey at least 20) and creates the names. Their
# absence before the writer is the only absence of a non-generated role that names_precheck accepts; plan() itself is
# unchanged (an operator-entered role still absent at plan() refuses).
OPERATOR_ENTERED=frozenset({('coordinator','BACKUP_RESTIC_PASSWORD'),('coordinator','BACKUP_B2_KEY_ID'),('coordinator','BACKUP_B2_APPLICATION_KEY'),('observer','BACKUP_RESEND_API_KEY')})

def slots(role):return {role,*DIRECT.get(role,())}

def operator_entry(names):
 """The operator-entered roles with no present slot in {service: [names]}: the writer asks for exactly these."""
 have={(s,n) for s,ns in names.items() for n in ns}
 return sorted(r for r in OPERATOR_ENTERED if not (slots(r)&have))

def names_precheck(names):
 """Round 13 (rt-nemesis unowned-surface:3202): the refusals plan() and the writer make that NAMES alone decide,
 checked on {service: [variable names]} before anything is consumed. Returns problem labels (empty: no names-level
 refusal; values are still checked by the writer). forbidden:<s.n> a FORBIDDEN name present; trigger-extra:<n> a
 backup-trigger name other than RAILWAY_*/BACKUP_COORD_TOKEN/BACKUP_LAUNCH_ENABLED; map-missing:<s.n> a caller map
 (other than COMPLIANCE_CALLER_TOKENS) or LEDGER_CALLERS absent; missing:<s.n> a role that is not generated and has
 no present slot (itself or a direct copy) and is no source of a present caller map, EXCEPT the four OPERATOR_ENTERED
 roles (the writer asks for them; round 13 option A) and the PRESERVE_ONLY role (absent is allowed; round 13 D-c).
 Names cannot show a detection-py grant left without its token: plan() refuses that in the writer."""
 have={(s,n) for s,ns in names.items() for n in ns}
 out=[]
 out+=['forbidden:'+'.'.join(k) for k in sorted(FORBIDDEN&have)]
 out+=['trigger-extra:'+n for s,n in sorted(have) if s=='backup-trigger' and not (n.startswith('RAILWAY_') or n in ('BACKUP_COORD_TOKEN','BACKUP_LAUNCH_ENABLED'))]
 out+=['map-missing:'+'.'.join(k) for k in sorted(set(CALLERS)|{LEDGER_MAP}) if k not in have and k!=('compliance','COMPLIANCE_CALLER_TOKENS')]
 for role in sorted(ROLES):
  if role in GENERATED or role in OPERATOR_ENTERED or role in PRESERVE_ONLY:continue
  in_map=any(source==role and mk in have for mk,b in CALLERS.items() for source in b.values())
  if not (slots(role)&have) and not in_map:out.append('missing:'+'.'.join(role))
 return out

def role_of(slot):
 """Round 14: the logical role a slot holds: a DIRECT copy holds its source role's value; any other slot is itself."""
 for role,dests in DIRECT.items():
  if slot in dests:return role
 return slot

def check_entry(slot,value):
 """Round 14/15: the rules a hidden entry for `slot` must pass on its own, checked at the prompt: exactly plan()'s
 rules (rules()) with every other slot pending: a caller map is a JSON map of names to tokens (legal and compliance
 maps only their known callers); LEDGER_CALLERS a non-empty JSON map of sha256 digests to exact grants, one per
 caller; anything else a token of its role. Raises Refused; never shows the value."""
 need(slot in REQUIRED and type(value)is str and 0<len(value)<=65536)
 rules({slot:value},REQUIRED-{slot})
 return value

def writer_asks(names,readable=frozenset()):
 """Round 15 (Nemesis list-and-confirm; ONE function for the writer's preflight and the runner's custody list): the
 hidden entries the writer asks for, given {service: [variable names]} and the slots whose value a read returned.
 existing: every non-forbidden REQUIRED slot present by name whose value is not readable (Sealed, or not returned),
 caller maps and LEDGER_CALLERS first, then by slot; new: the operator-entered roles with no present slot. The runner
 calls it with readable empty (any existing value may be Sealed): the complete list the writer could ask for."""
 have={(s,n) for s,ns in names.items() for n in ns}
 existing=sorted(((REQUIRED-FORBIDDEN)&have)-set(readable),key=lambda k:(k not in CALLERS and k!=LEDGER_MAP,k))
 return existing,operator_entry(names)
