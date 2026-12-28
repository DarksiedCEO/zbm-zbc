"""Pure custody/preflight proposal. No generation, serialization or apply capability.

Private fields contain sensitive in-memory objects: opaque repr is accidental
logging protection, not isolation from code running in the same Python process.
"""
import argparse,errno,fcntl,hashlib,json,os,re,stat,sys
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
# Round 28 (rt-labyrinth R27-LAB-4): the program's own JSON files, by their keys. Given as evidence they looked like files with a secret (their commits and digests), and the order was to delete them.
PROGRAM_FILES={
 'approved_decisions.json':'authority budget_policy memory_units new_volumes pid_policy production_applied resources schedule schema usage_policy usage_remaining_percent usage_reserve_percent workspace_monthly_budget_usd',
 'capacity_profile.json':'approval capture_limits container_resources growth manual_warning_percent measurement_required policy production_applied schema',
 'open_decisions.json':'decisions rule schema status',
 'release_images.json':'admin_roles client_portal images platform schema',
 'rollout_manifest.json':'apply_strategy capacity_profile executable failure_policy image_manifest image_source_commit new_roles owner_start_order owner_stop_order phases production_access schema status unresolved',
 'topology_plan.json':'additional_external_consumers capture_limits coordination evidence executable external_inventory_complete external_inventory_evidence roles routing schedule schema source_sha start_order stop_order stripe_private_name',
}
def program_file(obj):
 return next((n for n,keys in PROGRAM_FILES.items() if set(obj)==set(keys.split())),None) if type(obj)is dict else None
# Round 28 (rt-puppeteer R27-PUP-1): the ONE version of the Railway command line that the writer and the readback take: their contract was read with it.
RAILWAY_CLI='5.71.0'
def railway_cli(said):
 """None, or the refusal (code, what to do) for what `railway --version` printed (None: it gave no answer). It names both versions."""
 if type(said)is str and re.fullmatch('railway '+re.escape(RAILWAY_CLI)+r'\n?',said):return None
 how='install the Railway command line in version '+RAILWAY_CLI+' exactly, a newer one is not taken either; look with `railway --version` in this same terminal; then give the same command again. If you cannot, or it stays so: do not go on, and contact the coordinator'
 if said is None:return 'RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER',{'needed':RAILWAY_CLI,'how':'`railway --version` gave no answer in this terminal. '+how[0].upper()+how[1:]}
 return 'RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION',{'found':outside(said.strip()),'needed':RAILWAY_CLI,'how':how}
# Round 28 (rt-blackout R27-BLACKOUT-1, rt-siphon R27-SIPHON-4, rt-gremlin R27-GREMLIN-4): the rules for the file that a side program writes (freeze_plan, writer_binding, converged_values_readback), written once.
def output_place(out,private):
 """None, or the refusal for an output path, before any work: absolute and below the private directory, its folder is there and can be looked at, a name every disk takes, and nothing at it."""
 out=os.fspath(out);folder,name=os.path.split(out);root=os.path.realpath(private);parent=os.path.realpath(folder)
 if not os.path.isabs(out) or not (parent+'/').startswith(root+'/'):return 'OUT_MUST_BE_PRIVATE'
 if len(os.fsencode(name))>200:return 'OUT_NAME_TOO_LONG'
 try:
  if not stat.S_ISDIR(os.stat(folder).st_mode):return 'OUT_FOLDER_IS_NOT_THERE'
  try:os.lstat(out)
  except FileNotFoundError:return None
  return 'OUT_EXISTS'
 except (FileNotFoundError,NotADirectoryError):return 'OUT_FOLDER_IS_NOT_THERE'
 except OSError as e:return 'OUT_FOLDER_CANNOT_BE_LOOKED_AT:'+errno.errorcode.get(e.errno,'NO_NUMBER')+':LOOK_AT_THE_DISK_AND_GIVE_THE_SAME_COMMAND_AGAIN'
def disk_refused(e,out):
 """What stands behind THIS_DISK_DID_NOT_TAKE_THE_<file>: when the disk did not take the output file: the kind of the error, and whether the file is there (it is linked to its name only when it is complete)."""
 try:os.lstat(out);there=True
 except FileNotFoundError:there=False
 except OSError:there=None
 return ':'+errno.errorcode.get(e.errno,'NO_NUMBER')+(
  ':THE_FILE_IS_COMPLETE_BUT_ITS_NAME_MAY_NOT_BE_ON_THE_DISK:GIVE_THE_SAME_COMMAND_WITH_ANOTHER_NAME' if there else
  ':NOBODY_KNOWS_WHETHER_IT_IS_THERE:LOOK_AT_THE_DISK_AND_GIVE_THE_SAME_COMMAND_WITH_ANOTHER_NAME' if there is None else
  ':NOTHING_IS_AT_THE_FINAL_NAME:'+('MAKE_ROOM' if e.errno in (errno.ENOSPC,errno.EDQUOT) else 'LOOK_AT_THE_DISK')+'_AND_GIVE_THE_SAME_COMMAND_AGAIN')
# Round 28 (rt-gremlin R27-GREMLIN-3): a pasted line NAME=value. Known by the name alone, so a value that holds a = is none.
PASTED_NAMES=('BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RESTIC_PASSWORD')
def pasted_line(value,name):
 """Whether a value begins with its variable's own name, or one of the four an operator enters, whole or without its first words (RESTIC_PASSWORD, API_KEY), and a =."""
 names={'_'.join(w[i:]) for w in (n.split('_') for n in (name,*PASTED_NAMES)) for i in range(len(w)-1)}
 found=re.match(r'\s*(?:export\s+)?["\']?([A-Za-z0-9_]+)["\']?\s*=',value) if type(value)is str else None
 return found is not None and found.group(1).upper() in names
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
 need(type(value)is str and '${{' not in value and not pasted_line(value,role[1]))
 if role[1] in ('BACKUP_B2_KEY_ID','BACKUP_B2_APPLICATION_KEY','BACKUP_RESEND_API_KEY','BACKUP_RESTIC_PASSWORD'):
  need(1<=len(value)<=4096 and all(33<=ord(c)<=126 for c in value))
  if role[1]=='BACKUP_RESTIC_PASSWORD':need(32<=len(value)<=128)
  if role[1]=='BACKUP_RESEND_API_KEY':need(len(value)>=32)
  # Round 23 (N21, rt-gremlin zone.py): floors only, no format. Examples in Backblaze's API documents, read by the coordinator on 2026-12-24: 25 and 12 characters (id), 27 (key); no length is documented.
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

# Round 28 (red team 27: rt-inquisitor INQ-2, rt-revenant REV-1): what a one-time step leaves on production that nothing else puts there. Always the name ON its service: 20 names of this plan stand on production before the
# writer, and LEDGER_SERVICE_URL on four other services. secret-provision: the FIRST write of the writer (it writes in sorted order), so no writer that wrote anything lacks it. compliance-commission: the one-shot refuses without
# this name, before it touches its store; ledger-switch takes it away again, and only ledger-switch gives the Ledger an image.
WITNESS={'secret-provision':('backup-trigger','BACKUP_COORD_TOKEN'),'compliance-commission':('compliance','LEDGER_SERVICE_URL')}

def witness_in(export,step):
 """What an export of production shows of a one-time step that ran, in words, or None. Asked before the export's form is checked: another form shows nothing."""
 rows=export.get('services') if type(export)is dict else None
 of={}
 for s in rows if type(rows)is list else ():
  who=s.get('service') if type(s)is dict else None
  if type(who)is dict and type(who.get('name'))is str:of[who['name']]=s
 service,name=WITNESS[step]
 names=of.get(service,{}).get('variableNames')
 if type(names)is list and name in names:return 'the variable '+name+' on the service '+service
 config=of.get('ledger',{}).get('config');source=config.get('source') if type(config)is dict else None
 if step=='compliance-commission' and type(source)is dict and source.get('image'):return 'an image as the source of the service ledger (ledger-switch set it, after this step)'
 return None

def writer_asks(names,readable=frozenset()):
 """Round 15 (Nemesis list-and-confirm; ONE function for the writer's preflight and the runner's custody list): the
 hidden entries the writer asks for, given {service: [variable names]} and the slots whose value a read returned.
 existing: every non-forbidden REQUIRED slot present by name whose value is not readable (Sealed, or not returned),
 caller maps and LEDGER_CALLERS first, then by slot; new: the operator-entered roles with no present slot. The runner
 calls it with readable empty (any existing value may be Sealed): the complete list the writer could ask for."""
 have={(s,n) for s,ns in names.items() for n in ns}
 existing=sorted(((REQUIRED-FORBIDDEN)&have)-set(readable),key=lambda k:(k not in CALLERS and k!=LEDGER_MAP,k))
 return existing,operator_entry(names)

# Round 24 (Andre and the coordinator, 2026-12-25): no refusal of the sitting runner, the freeze or the writer binding reaches the screen as a bare code. One sentence for a person
# who is no programmer: what it is about, and what to do next. The sentence stands beside the code, it changes none. It is added where a refusal is printed (screen), and only
# to one that brings no line of its own that says what to do. A code with a longer beginning wins over a shorter one; then the endings that every kind of file has (HOW_ENDINGS).
# Round 25: a sentence never says what the command did or did not do (begun, closed, written, stopped): the name of a code does not know it. The runner proves it where the command ends,
# and STANDS says it on a line of its own. "Damaged" and "put it back" only for a code that comes from what was READ; one that says "no answer" is asked again.
HOW=(
 # --- a file that is not in the form
 ('the evidence file does not have the form this step takes. The table "Evidence files, key by key" in the checklist lists its keys, and docs/deploy/gate5-examples holds a right file for each step. '
  'Correct the file from what Railway shows and give the same command again','''READBACK_SCHEMA REPOINT_SCHEMA STAGED_SCHEMA SECRET_COMMIT_SCHEMA CRASH_SCHEMA CAPACITY_SCHEMA CAPACITY_MEASUREMENT_SCHEMA CAPACITY_STORE_MEASUREMENT_SCHEMA
  CAPACITY_NONNEGATIVE_BYTE_COUNTS_REQUIRED CAPACITY_ALL_FIVE_STORES_REQUIRED COMMISSION_SCHEMA OWN_START_COMMANDS_SCHEMA TRIGGER_RUNS_SCHEMA CONVERGE_VALUES_SCHEMA IMAGES_BEFORE_SCHEMA LEDGER_SCHEMA LEDGER_SWITCH_SCHEMA EVIDENCE_MALFORMED
  EVIDENCE_NOT_AN_OBJECT EVIDENCE_DUPLICATE_KEY EVIDENCE_BAD_CHARACTER EVIDENCE_NON_FINITE_NUMBER EVIDENCE_TOO_MANY_VALUES EVIDENCE_KEY_COLLISION JSON_TOO_DEEP SCHEDULE_SCHEMA'''),
 ('the export is not in the form the runner reads ("Export shape" in the checklist; docs/deploy/gate5-examples/full-export.json is a right one). Make the export again as the checklist says, change '
  'nothing in it by hand, and give the same command with the new file','''BASELINE_SCHEMA BASELINE_VALUE BASELINE_FIELD_MISSING BASELINE_UNKNOWN_KEY BASELINE_MALFORMED BASELINE_BAD_CHARACTER BASELINE_TOO_DEEP BASELINE_DUPLICATE_KEY
  BASELINE_NON_FINITE_NUMBER BASELINE_VARIABLE_NAME BASELINE_VARIABLE_NAME_DUPLICATE BASELINE_VARIABLE_NAMES_TOO_MANY BASELINE_EPHEMERAL'''),
 ('log_ends_at, which you wrote into the export for compliance, must be "config.load" exactly like that: no blank, no line end, small letters, and only if the log of that deployment really ends there. Correct '
  'this one value and give the same command again','BASELINE_VALUE:latestDeployment.log_ends_at'),
 ('two places of the export say different things, so it was put together from two readings or changed by hand. Make the whole export again in one go and give the same command with the new file',
  'BASELINE_INCONSISTENT VOLUME_ATTACHMENT VOLUME_IDS SERVICE_IDS'),
 ('the export shows a deployment that is newer than the time the export itself was made, so one of the two times is wrong. Look at captured_at first: it must be in UTC with a Z at the end, not the time '
  'of Los Angeles (that is 7 or 8 hours less). Export again, write the time of that moment in UTC, and give the same command with the new file','BASELINE_DEPLOYMENT_AFTER_THE_EXPORT'),
 ('a time is not written the way the runner reads it. Write it like 2026-12-24T18:05:09Z (day, T, time in UTC with seconds, Z), copied from what Railway shows, and give the same command again',
  '''EVIDENCE_TIMESTAMP_INVALID EVIDENCE_TIMESTAMP_NOT_CANONICAL DEPLOYMENT_CREATED_AT_INVALID READBACK_CAPTURED_AT_INVALID CAPTURED_AT_NOT_CANONICAL CAPACITY_MEASURED_AT_NOT_CANONICAL'''),
 ('this step needs a file and none was given. Give the same command again with --evidence <file>; the list "Evidence files, key by key" in the checklist says which','EVIDENCE_REQUIRED PRE_EVIDENCE_REQUIRED'),
 ('this step needs a second file, a full export of production made just now. Give the same command again with --production-export <file> beside --evidence','SECRET_COMMIT_EXPORT_REQUIRED COMMISSION_EXPORT_REQUIRED'),
 ('this step takes no such file. Give the same command again without it','STEP_TAKES_NO_EVIDENCE STEP_TAKES_NO_PRE_EVIDENCE STEP_TAKES_NO_PRODUCTION_EXPORT'),
 ('the evidence file is larger than any right one. Check that it is the file of this step, make it again and give the same command again','EVIDENCE_TOO_LARGE'),
 ('the file was changed while the question was on the screen. Look at it again, and give the same command again with a file that nothing else writes to','EVIDENCE_CHANGED_AT_CONFIRMATION'),
 ('this file, or an export inside it, was used already by another step or another run. Read production again now, write a new file and give the same command with it','EVIDENCE_ALREADY_USED'),
 # --- the guard
 ('the two guard files were given in each other\'s place, or the guard of another step was given. Give the file that belongs there and the same command again',
  'THIS_IS_THE_GUARD_OF_secret-commit THIS_IS_THE_GUARD_OF_compliance-commission THE_GUARD_FILE_IS_NOT_GUARD_EVIDENCE THE_EXPORT_FILE_IS_GUARD_EVIDENCE'),
 ('the file is not plain UTF-8 text: it was saved in another form (UTF-16, or a dash or an accent of Windows). Open it, save it as plain UTF-8 text without a byte order mark, and give the same command again',
  'EVIDENCE_NOT_UTF8 BASELINE_NOT_UTF8 BINDING_NOT_UTF8 PLAN_NOT_UTF8 INPUT_NOT_UTF8'),
 ('this file is one of the runner\'s own, not the evidence of a step. Do not delete or change it. Give the same command again with the evidence file of this step','THIS_IS_A_FILE_OF_THE_RUNNER'),
 ('the file begins with an invisible mark that some editors write. Save it as plain UTF-8 text without a byte order mark and give the same command again','EVIDENCE_HAS_A_BYTE_ORDER_MARK INPUT_HAS_A_BYTE_ORDER_MARK PLAN_HAS_A_BYTE_ORDER_MARK'),
 ('the guard shows a deployment of Compliance that is not decided yet: Railway still works on it, or it was just deployed. Wait a few minutes, read the guard and the export again and give the same command with the new files',
  'COMPLIANCE_IS_STILL_STARTING'),
 ('the guard says what must not be: Compliance ran past config.load, or railway config apply was used, and that was typed. Change nothing on Railway and call the '
  'coordinator','COMPLIANCE_STARTED_PAST_CONFIG_LOAD RAILWAY_CONFIG_APPLY_USED'),
 ('the guard file is not in its form. docs/deploy/gate5-examples holds a right one for this step. Read the guard on Railway once more, write it in that form with the time of this reading as captured_at, and give the same command with the new file',
  'GUARD_EVIDENCE_MALFORMED'),
 ('the names in the guard are not the ones Compliance must have at this point. Read the variable names of compliance on Railway again; if they are really like that, change nothing and call the coordinator',
  'COMPLIANCE_LEGAL_TOKENS_ABSENT COMPLIANCE_LEGAL_URL_PRESENT COMMISSION_GUARD_COMPLIANCE_NAMES'),
 ('Compliance has not ended its start yet. Wait until Railway shows that it has ended, make the export again and give the same command with it',
  'COMPLIANCE_HAS_NOT_ENDED_ITS_START COMPLIANCE_RUNS_BEFORE_COMMISSIONING'),
 ('Compliance did not stop where it must stop before it is commissioned. Open its log on Railway, change nothing and call the coordinator','COMPLIANCE_DID_NOT_STOP_AT_CONFIG_LOAD'),
 # --- production is not what the plan says: export again
 ('the export shows staged changes, and at this point none may be waiting. Open the project on Railway and look at them. If one belongs to a step of this sitting, or if you do not know whose it is: '
  'commit nothing, discard nothing and call the coordinator. Only what you staged yourself by mistake is discarded. Then make the export again and give the same command with it','BASELINE_STAGED STAGED_CHANGES_PRESENT STAGED_VOLUME_CHANGES'),
 ('not every change of this step is staged yet. Stage the ones that are missing, exactly as the step says, make the export again and give the same command with it',
  'CONVERGE_STAGED_MISSING'),
 ('LEDGER_SERVICE_URL or the start command of the one-shot is not staged on Compliance. First look at the variables and at the deployments of Compliance: if one of the two is live already, a Deploy was pressed too early and the one-shot '
  'may have run: change nothing and contact the coordinator. Only if none of them is live: stage both, exactly as the step says, make both files new and give the same command with them',
  'COMMISSION_LEDGER_URL_NOT_STAGED COMMISSION_START_COMMAND_NOT_STAGED'),
 ('the names behind the code are names the credential writer wrote, and the export does not show them as staged, while others of the writer are. Type no value for any of them: the writer made some '
  'of these values and nobody else knows them. If the export was copied wrong, make it again. If a part was committed already: commit the rest that is staged, and nothing else, then export again. If '
  'a name is nowhere on Railway, call the coordinator','STAGED_INCOMPLETE SECRET_COMMIT_STAGED_INCOMPLETE'),
 ('what is staged is not exactly what this step stages: something is missing, something more is there, or the file was copied wrong. Compare the file with the staged changes on Railway. If the file is '
  'wrong, correct it; if Railway has more, discard the part that does not belong here. Then give the same command again',
  'STAGED_MISMATCH STAGED_SERVICES_NOT_FROZEN_PHASE COMMISSION_STAGED_MISMATCH REPOINT_STAGED_MISMATCH'),
 ('production is not as the plan was made for. The labels say where. First make the export again and look whether it was a wrong reading. If it is really so: do not change production to make it fit, and '
  'call the coordinator','''BASELINE_DRIFT BASELINE_DRIFT_FIELDS BASELINE_DEPLOY_DRIFT BASELINE_SOURCE_DRIFT BASELINE_TCP_PROXY_DRIFT COMMISSION_DRIFT SECRET_COMMIT_DRIFT CONVERGE_BEGIN_DRIFT
  OWNER_START_COMMAND_PRESENT START_COMMAND_NOT_PLAN VOLUME_FACTS LEDGER_SETTINGS_CHANGED LEDGER_VARIABLES_CHANGED LEDGER_LOG_PATH_ABSENT ADMISSION_UNNAMED_CHANGE'''),
 ('production is not what the frozen plan leaves at the end. The labels say where. Make the export again; if it is really so, look which step should have set it, change nothing by hand and call the '
  'coordinator','END_STATE_NOT_THE_PLANS'),
 ('not every value of this step has reached production. The labels say which. Look on Railway whether the staged changes were committed and the services deployed, then make the export again and give '
  'the same command with it','CONVERGE_INCOMPLETE CONVERGED_INCOMPLETE CONVERGE_VALUE'),
 ('observer does not have the first due time that this close needs: 11:00 UTC on the day after the close, by the date of Los Angeles. After midnight there it is one day later than what you staged. Set '
  'the variable of the first due time on observer anew to that day, note the time, commit, deploy observer, then export and read the values again. Reading again alone does not help','CONVERGE_FIRST_DUE_NOT_READ_BACK'),
 ('this step changes nothing on Railway, and the export is not as the plan expects it. The labels say where. Make the export again and look whether it was a wrong reading. If it is really so: stage '
  'nothing, change nothing and call the coordinator','ADOPT_INCOMPLETE'),
 ('something changed on Railway since closed-configuration, or the export was copied wrong. The labels say where. Do not start the writer. Make the export again; if it is really so, change nothing and '
  'call the coordinator','INVENTORY_NOT_CONVERGED'),
 ('the services, volumes or ids in this file are not those of zbm-zbc production that the plan was made for. Check that the export was made from that project and environment. If it was: change nothing '
  'and call the coordinator','''BASELINE_TARGET_NOT_FROZEN BASELINE_SERVICE_ID_DRIFT BASELINE_VOLUME_ID_DRIFT BASELINE_VOLUME_ATTACHMENT_DRIFT EXISTING_SERVICE_SET VOLUME_OWNERS TARGET_NAMES TARGET_IDS
  TARGET TARGET_CHANGED ROLE_SET ID_MISMATCH NEW_IDS_NOT_ADOPTED INVENTORY_SERVICE INVENTORY_INCOMPLETE NAMES'''),
 ('client-portal must still be empty at this point, and it is not. Make the export again; if it is really so, change nothing and call the coordinator','BASELINE_PORTAL_NOT_EMPTY'),
 ('Railway shows a word for the state of a deployment that this runner does not know. Change nothing and send the word to the coordinator','DEPLOYMENT_STATUS_NOT_KNOWN'),
 ('this export was made before sitting 1 ended. Make a new one now and give the same command with it','BASELINE_NOT_AFTER_SITTING_1'),
 ('this is the same file as at the begin of the step. Commit the staged changes, wait until the services run (Compliance: until it has ended at config.load, which is right before its owner activation), make a NEW export and give the same command with it','CONVERGED_SAME_AS_BEGIN'),
 ('the values were read too close to the begin of the step to prove anything. Read them once more after the commit and give the same command with the new file','CONVERGED_VALUES_NOT_AFTER_BEGIN'),
 # --- deployments
 ('the service named here is not running yet. Wait until Railway shows it as running, make the export or read it again, and give the same command with the new file','SERVICE_NOT_RUNNING_YET'),
 ('the service named here has no deployment of its own that this step can count. Look at your file first: it must show what Railway shows now. If it does, deploy that service once more (after control-activation only when the coordinator says that no backup and no reopening goes on), wait until it '
  'runs (Compliance before its owner activation: until it has ended at config.load), read it again and give the same command with the new file','''DEPLOYMENT_NOT_AFTER_THE_COMMIT DEPLOYMENT_NOT_AFTER_BEGIN NOT_DEPLOYED_SINCE NOT_DEPLOYED DEPLOYMENT_GONE READBACK_REPLAYED
  DEPLOYMENT_NOT_THE_ONE_SEEN_LAST DEPLOYMENT_OLDER_THAN_THE_ONE_SEEN_LAST SERVICE_NOT_RUNNING'''),
 ('the file shows a deployment that is newer than the time the file itself was read, so one of the two times is wrong. Read the service again and write both down, then give the same command again',
  'DEPLOYMENT_CREATED_AFTER_READBACK'),
 ('an earlier step wrote another creation time for this same deployment. Copy the time of this deployment from Railway once more, with its seconds. If Railway really shows another time than before, call '
  'the coordinator','DEPLOYMENT_CREATED_AT_CHANGED'),
 ('a deployment id was copied into the wrong place: it is not one, stands twice, or belongs to another service. Copy each id again from the page of its own service and give the same command again',
  'READBACK_DEPLOYMENT_ID READBACK_DEPLOYMENT_IDS_NOT_DISTINCT READBACK_ID_OF_OTHER_SERVICE ID_IS_A_* CRASH_DEPLOYMENT_ID'),
 ('the file must have exactly the services this step names, each once. Add the missing one or take the other one out, and give the same command again',
  'READBACK_SERVICE_SET REPOINT_SERVICE_SET IMAGES_BEFORE_SERVICE_SET SECRET_COMMIT_LIVE_NAMES_SERVICES'),
 ('this service does not show the repository, branch or commit it must be deployed from. Look at its page on Railway: if the file is wrong, correct it. If Railway really shows this, change nothing more '
  'and call the coordinator','READBACK_NOT_PRODUCTION_* REPOINT_SOURCE REPOINT_COMMIT IMAGES_BEFORE_COMMIT'),
 ('an image digest is not one, or is the same for two services, so it was copied into the wrong place. Copy the 64 characters after sha256: again from the deployment of each service and give the same '
  'command again','IMAGE_DIGEST IMAGE_DIGEST_OF_TWO_SERVICES IMAGE_DIGEST_OF_ANOTHER_SERVICE'),
 ('this service does not run the image it ran before, or the digest was copied wrong. Copy the digest of the running deployment again. If it is really another image, Railway built it anew: deploy the '
  'deployment that ran before the begin once more (Redeploy on ITS row, no new build), wait until it runs and read back again. If that is not possible, call the coordinator','REPOINT_IMAGE_CHANGED'),
 ('this service does not run the image it ran before, or the digest was copied wrong. Copy the digest of the running deployment again. If it is really another image, change nothing more and call the '
  'coordinator','READBACK_IMAGE_NOT_REPOINT_IMAGE'),
 ('from the ledger switch on the Ledger must run its NEW owner image, the one the plan names. The file shows another one, or the digest was copied wrong. Copy the digest of the running deployment again. If it is really '
  'another image, change nothing more and call the coordinator','READBACK_LEDGER_NOT_OWNER_IMAGE'),
 ('the plan does not name the owner image of the Ledger, so nothing can be compared with it. Change nothing and call the coordinator','LEDGER_OWNER_IMAGE_NOT_IN_PLAN'),
 ('the row of this service shows a deployment that does not run. Take the row of the one that runs now, and give the same command again','IMAGES_BEFORE_NOT_RUNNING'),
 ('the path of the Ledger\'s log is not one on its volume, or is not the plan\'s. Look up LEDGER_LOG_PATH of the service ledger once more and correct the file. If production really has this path, change '
  'nothing and call the coordinator','LEDGER_LOG_PATH_NOT_ON_VOLUME LEDGER_LOG_PATH_NOT_THE_PLANS LEDGER_VOLUME_CHANGED'),
 ('the names of Compliance on Railway are not those this step leaves. Read them again. If LEDGER_SERVICE_URL is still there or a name is missing, finish what the step says, then give the same command '
  'with a new file','COMMISSION_LEDGER_URL_STILL_ON_COMPLIANCE LEDGER_SWITCH_COMPLIANCE_NAMES'),
 ('the guard and the export beside it say different things about Compliance, so one of them is older or was copied wrong. Read both again, one right after the other, and give the same '
  'command with the two new files','GUARD_AND_EXPORT_DISAGREE'),
 ('the guard must have one row for every deployment Compliance ever had, also the replaced ones. Add the missing rows from the list of deployments on Railway and give the same command again',
  'GUARD_HAS_FEWER_ROWS_THAN_COMPLIANCE_HAS_DEPLOYMENTS'),
 ('the row "before" names a deployment that was made only after this step was begun. Give the one that ran before the begin, and the same command again','BEFORE_WAS_MADE_AFTER_THE_BEGIN'),
 # --- the clock and the time of the commit
 ('by the clock of this Mac it is earlier than the last record of this run. Look whether the clock is right (set by the network). If it is, wait until the time of the last record has passed and give the same '
  'command again. Never set the clock by hand to get on','CLOCK_IS_BEHIND_THE_LAST_RECORD'),
 ('committed_at must be the time just before you approved the last commit of this step, with its seconds, and per service only the services this step commits. Take it from your note or from the '
  'activity of the environment on Railway (the commit), never from a deployment: that comes after its commit. Then give the same command again',
  'COMMITTED_AT_NEEDS_THE_SECONDS COMMITTED_AT_SERVICES COMMITTED_AT_REQUIRED COMMITTED_AT_NOT_READ COMMITTED_AT_NOT_AFTER_THE_BEGIN COMMITTED_AT_AFTER_THE_READBACK'),
 # --- the sizes of the stores
 ('the five stores were measured too long ago, or before this step was begun. Measure all five again now and give the same command with the new file','CAPACITY_FRESH_MEASUREMENT_REQUIRED'),
 ('a store is too large, too full or measured as empty; the words behind the code name it and why. Leave the step open, raise no limit yourself and call the coordinator','CAPACITY_HOLD '
  'CAPACITY_EMPTY_MEASUREMENT'),
 ('this step needs a full export of production in the same file, as end_state_export. Make one now, put it in and give the same command again','CAPACITY_END_STATE_EXPORT_REQUIRED'),
 ('portal_health_read_from must be the address the health of the portal was read from, as the browser shows it: https://<domain>/health. Open that page once more, copy the address and give the same command '
  'again','CAPACITY_PORTAL_HEALTH_ADDRESS'),
 ('the domain of the portal in the export is not the one its health was read from, so one of them was copied wrong. Compare both with what Railway shows for client-portal, correct the wrong one and give the '
  'same command again','PORTAL_DOMAIN_IS_NOT_WHERE_ITS_HEALTH_WAS_READ'),
 # --- secret-commit
 ('the names in the file are not exactly the names the credential writer wrote. Copy them again from the staged changes on Railway; add nothing and leave nothing out. If Railway really shows other names, '
  'commit nothing and call the coordinator','SECRET_COMMIT_NAMES_NOT_WRITER_STATE SECRET_COMMIT_NAMES_NOT_BEGIN_EXPORT SECRET_COMMIT_SERVICES_NOT_WRITER_STATE'),
 ('the names a service has now are not those it must have after this commit. Read the names of the service named here again after the commit. If they are really like that, call the coordinator',
  'SECRET_COMMIT_LIVE_NAMES'),
 # --- the one-shot of Compliance
 ('the output of the one-shot does not prove that it ended as it must (COMMISSIONED_CLOSED). Do NOT start it again. Compare the file with its output once more; if the output is really like that, call '
  'the coordinator','COMMISSION_NOT_CLOSED COMMISSION_RESTART_PROOF'),
 ('the state of the deployment is no proof here. Take deployment_status out of the file and give what the one-shot printed, then the same command again','DEPLOYMENT_STATUS_IS_NOT_PROOF'),
 ('the start command is back to none in the settings only. The newest deployment of Compliance is still the one-shot, and a Redeploy would run it again. Press Deploy for the change of the start command, wait until that '
  'deployment has ended at config.load, and give it under after_the_one_shot','COMMISSION_NOTHING_DEPLOYED_AFTER_THE_ONE_SHOT'),
 ('this deployment still runs the one-shot. Do not redeploy or restart Compliance. Look whether the start command in the settings is empty and staged, press Deploy for it and give the new deployment. If it is empty and '
  'nothing is staged, contact the coordinator','COMMISSION_ONE_SHOT_WOULD_RUN_AGAIN'),
 ('the settings and the export never show which start command really runs. Open the newest deployment of coordinator, observer and backup-trigger, each on its own page (Deployments, View logs, Details, Configuration, Deploy, '
  'Start command), and add own_start_commands to the file: captured_at and, under services, deployment_id and start_command of each','OWN_START_COMMANDS_NOT_SHOWN'),
 ('the start command was read from another deployment than the newest one in the export of this file. Open the newest one and copy its id and its start command. If it was deployed after the export, take the export again',
  'START_COMMAND_OF_ANOTHER_DEPLOYMENT'),
 ('this deployment does not run the start command of the plan, whatever the settings show. If it was copied wrong, correct the file. Otherwise do not press Redeploy, it would repeat the same command. Look whether the settings show '
  'the right one and whether the change is staged, press Deploy for it and read the new deployment. If nothing is staged, contact the coordinator','START_COMMAND_NOT_THE_PLANS'),
 ('cron and launch of backup-trigger are only set, no deployment made after your readback (captured_at) runs them. Press Deploy for the staged changes and give that new deployment under trigger_runs, from its own page. If nothing is '
  'staged any more: no Redeploy, nobody knows whether it brings the cron. Contact the coordinator','TRIGGER_NOT_DEPLOYED_AFTER_THE_READBACK'),
 ('Compliance should end at config.load here, because it has no Legal URL yet. Change nothing on Railway and contact the coordinator','COMMISSION_COMPLIANCE_ENDED_ELSEWHERE'),
 ('Compliance still has the start command of the one-shot. Stage it back to none and press Deploy for that change (not Redeploy, not Restart), then read it back and give the same command with a new file','COMMISSION_START_COMMAND_NOT_RESTORED'),
 ('the digest of the log was copied from another place. Copy it from the output of the one-shot and give the same command again','COMMISSION_LOG_DIGEST_IS_ANOTHER_VALUE_OF_THIS_RUN'),
 # --- health, alerts, schedules
 ('the health or the login check of this service is not good. Commit nothing more. Look at its log on Railway; when it is healthy, check again and give the same command with a new file. If it does not '
  'become healthy, call the coordinator','OWNER_NOT_HEALTHY'),
 ('the lines of the log are not copied as they stand there. Take for each service every line with ZBM_BACKUP of its newest deployment, whole, from the start of that log on, and the id and the creation time of that deployment, and captured_at, when you read it. Then give the same command '
  'with the right file','SUPERVISOR_LOG_ROW SUPERVISOR_LOG_LINE SUPERVISOR_LOG_SERVICES'),
 ('the lines are not in the order in which they were written, or the first ones are missing. Copy the log of the service named here anew, from the start of its newest deployment on and the oldest line first, with the time that stands before each. Then give the '
  'same command with the right file','SUPERVISOR_LOG_ORDER'),
 ('what stands before a line of this log is no time that can be read exactly. Good is a time with its zone, as 2026-12-28T10:00:02.123Z or 2026-12-28 02:00:02 -08:00. Add no zone by hand. If Railway shows none, '
  'copy every line of that log from ZBM_BACKUP on, without what stands before it. Then the order is not proven, and the record says so. Never some lines with a time and some without','SUPERVISOR_LOG_TIME'),
 ('these lines are the log of another service. Open the log of the service named here and copy its own lines, then give the same command with the right file','SUPERVISOR_LOG_OF_ANOTHER'),
 ('these lines are not the log of the deployment named beside them: an earlier step recorded others for it, or recorded these for the deployment before. Open the newest deployment of the service named here, its own log and not that of an older one, and '
  'copy its id, its creation time and every line with ZBM_BACKUP from the start on anew. Then give the same command with the right file. The same again after that: change nothing and contact the coordinator','SUPERVISOR_LOG_OF_ANOTHER_DEPLOYMENT'),
 ('the log of the coordinator has to be the last thing that you read, after the other logs and after the export: an owner that was lost meanwhile is told only there. Open it once more now, copy its lines and captured_at (with the seconds), and give the same '
  'command with that file','COORDINATOR_LOG_NOT_READ_LAST'),
 ('the log of the observer has to be read after the export: a trouble that began meanwhile is told only there. Open it once more now, copy its lines and captured_at (with the seconds), then those of the coordinator, last of all, and give the same command with '
  'that file','OBSERVER_LOG_OLDER_THAN_THE_EXPORT'),
 ('whether the business is open is not in the file, and a trigger that ends well does not show it. Open the log of the observer and then that of the coordinator, copy every line with ZBM_BACKUP of the newest deployment of each, and give both as supervisor_logs, as the step says','COORDINATOR_LOG_NOT_SHOWN'),
 ('the export was taken, or a log read, before a trigger that nobody answers would have ended with an error, so it shows nothing yet. Change nothing on Railway. Wait until the time named here, then take the export anew, after it the logs that the step names, that of the coordinator last, and give the same '
  'command','THE_TRIGGER_MAY_STILL_ASK'),
 ('the program refused to start and ended; its_reason says why. Put that cause right, press Deploy for the change (Redeploy if nothing had to be changed), then make both files new. A later good start does not take that line away, only a new deployment does. If you do not know what the reason means: change nothing and '
  'contact the coordinator','SUPERVISOR_DID_NOT_START'),
 ('the supervisor of this owner runs, but it is not shut, new and unfenced, as it must be here. Do not deploy it again and activate no other owner: contact the coordinator with its_last_line','OWNER_NOT_CLOSED_AND_NEW'),
 ('the coordinator does not say that the business is open. Its log still grows, or one of them has not said so yet: wait five minutes. A backup or reopening goes on, also with a silent service: wait until it ends. Any other last reason than the two good ones that the step names, also beside open true: give the '
  'command repair reopen as the step says. Then make both files new. The same again after that: change nothing more and contact the coordinator of this project','COORDINATOR_NOT_OPEN'),
 ('all are open, but the coordinator says that the next backup cannot begin; its_last_line ends with the reason. The observer does not run yet: go on with the step and deploy it. Scheduled work is under way: wait eight minutes. Anything else: do what the mail about it says; if none came, '
  'give the command repair reopen. When one of the two good reasons of the step follows, make both files new. If not: change nothing more and contact the coordinator of this project','NO_BACKUP_CAN_BEGIN'),
 ('this owner does not say that it is open. A log that still grows: wait until it stands still. It says fenced true: when no backup and no reopening goes on (the last line of the coordinator), deploy it once more, then the coordinator service. Anything else: give the command repair reopen as the step says. '
  'Then make both files new. The same again after that: change nothing more and contact the coordinator of this project','OWNER_NOT_OPEN'),
 ('the log of the observer must hold the line with ARMED: it says that the observer waits for the first backup. Copy its log again from the start. If that line is not there, contact the coordinator','OBSERVER_NOT_ARMED'),
 ('the observer waits for another first backup than the one this run recorded, and that cannot be changed by another deployment. Change nothing on Railway and contact the coordinator','OBSERVER_ARMED_FOR_ANOTHER_DUE'),
 ('the observer did not start: its volume was armed by an earlier start for another first backup, and that number stays on the volume, whatever the variable says. Another deployment does not change it. Delete no volume, change nothing on Railway, and contact the coordinator of this project: '
  'he says whether an earlier sitting left it there and what follows','OBSERVER_VOLUME_KEEPS_ANOTHER_FIRST_DUE'),
 ('the observer told a trouble that is no test, and its log has no line OVER for it yet. Do what what_to_do says, it is the advice of its mail. When the line OVER has come, make both files new. The next number of the test alert does not end it, nor does a new deployment of the observer. It does not come, or you '
  'are not sure: change nothing more on Railway and contact the coordinator of this project','THE_OBSERVER_TOLD_A_TROUBLE'),
 ('the last mail of the observer was not taken for both addresses, or none has gone out yet about something that stands: so it did not reach you. Read in this log what it was about and do what that asks of you. Look at the mail provider. Then give the test alert with the next number, as '
  'control-activation describes it; when it says ACCEPTED, make both files new','THE_LAST_MAIL_DID_NOT_REACH_YOU'),
 ('the observer has started anew and has not proved since then that its mails arrive: that it says nothing proves nothing. Give the test alert with the next number, as control-activation describes it, wait until it says ACCEPTED for both addresses, then make both files new. '
  'One volume takes eight numbers; if none is left, contact the coordinator of this project','NO_MAIL_SINCE_ITS_LAST_START'),
 ('the observer could not send its alerts, and its log does not say that it can again. Wait a minute and copy its log anew. The same again: change nothing on Railway and contact the coordinator with its_reason','OBSERVER_CANNOT_TELL'),
 ('the last alert in this log is not a test alert that both addresses accepted. Give the command of the test alert. Within an hour of its first try: the same number once more. Later or in doubt, or if another alert came after it or the observer was deployed again since: look at the mail provider, then the next number, because the old one sends nothing any more. When it says ACCEPTED, copy the log of the observer again','TEST_ALERT_NOT_ACCEPTED'),
 ('the receipt must be one of the provider_message_ids that stand in the last line of the accepted test alert. Copy it from there and give the same command with the right file','ALERT_RECEIPT_NOT_OF_THE_TEST_ALERT'),
 ('the request through the coordinator must have answered 200. Give that request again from the container of seo. 503: it is not open yet, look at its log. 401 or 403: the tokens do not fit, contact the coordinator','COORDINATOR_DOES_NOT_ANSWER'),
 ('the receipt must be the one of the alert that arrived in the inbox for this step. Copy it again from that message and give the same command again','ALERT_RECEIPT_INVALID ALERT_RECEIPT_REUSED'),
 ('SEO may start only with all four of its functions switched off by SEO_KILLED_CAPABILITIES (audit,fetch,render,ai_probe). Set that variable on seo, deploy, read its status again and give the same command with a new file',
  'SEO_KILL_SWITCH_NOT_ENGAGED'),
 ('the crash and its e-mail are not proven yet: the file must show the state CRASHED and that the e-mail of exactly this crash arrived. Wait for the e-mail, then give the same command with a right file. '
  'Do not close this step without it','CRASH_EMAIL_NOT_PROVEN'),
 ('this is not the crash that was made for this step: it is older than the begin, or its deployment is known already. Make the crash the step describes, once, and give its deployment and time',
  'CRASH_NOT_AFTER_BEGIN CRASH_DEPLOYMENT_ALREADY_RECORDED'),
 ('the file was read before the crash happened. Wait a minute, read the SAME crash again (no second one is needed) and give the same command with the new file','CRASH_AFTER_THE_READBACK'),
 ('only the service the step names may be crashed. If you crashed another one, call the coordinator; if the file is wrong, correct it','CRASH_TARGET_NOT_APPROVED'),
 ('the schedule or its switch is not as the step sets it (0 11 * * * and "1"). Look at the variables on Railway, correct what is wrong there or in the file, and give the same command again',
  'SCHEDULE_READBACK'),
 ('the first due time in the file is not the one this sitting recorded when closed-configuration was closed. `status` shows the deadline that follows from it, one hour earlier. Read the variable of '
  'observer on Railway again. If the file is wrong, correct it and give the same command again; if observer really has another value, call the coordinator','FIRST_DUE_INVALID'),
 ('too little time is left before the first backup is due (at least 60 minutes are needed). Do not activate anything. Call the coordinator: this is on the list "How a run can still be lost"',
  'FIRST_DUE_IN_PAST FIRST_DUE_TOO_SOON'),
 # --- git and the merge
 ('git could not answer for sure in this checkout, or it is only a part of the repository. Run the command in the full checkout, after git fetch, and give the same command again',
  'MERGE_COMMIT_UNVERIFIABLE'),
 ('the commit in the file is not the one that brought the reviewed lane to main. Look up the merge commit on GitHub, on main, fetch, and give the same command with its full id',
  '''MERGE_COMMIT_IS_REVIEWED_HEAD MERGE_COMMIT_NOT_ON_MAIN MERGE_COMMIT_NOT_AFTER_BASE MERGE_COMMIT_NOT_THE_MERGE MERGE_COMMIT_CHANGED_NOTHING MERGE_REVIEWED_HEAD_NOT_PLAN'''),
 ('what is on main is not exactly what was reviewed. Merge nothing more, deploy nothing and call the coordinator',
  'MERGE_SECOND_PARENT_NOT_REVIEWED_HEAD MERGE_DOES_NOT_CONTAIN_REVIEWED_HEAD MERGE_REVERTED_ON_MAIN MERGE_DONE_BEFORE_REPOINT MERGE_LANE_EMPTY'),
 ('the lane is on main already, or main has moved since the review. This plan cannot be used. Begin nothing and call the coordinator: a new review and a new freeze are needed',
  'MERGE_ALREADY_ON_MAIN MAIN_MOVED_NOT_IN_REVIEWED_HEAD REVIEWED_HEAD_HAS_OTHER_CODE'),
 ('the baseline of this run is too old for the steps ahead, and a run takes only one. This costs time only: give `stop` on this run, make a new empty run directory, give init there, and take a new '
  'baseline','NOT_READY:production-branch-repoint:BASELINE_TOO_OLD_FOR_THE_STEPS_AHEAD'),
 ('a check that this sitting will need later would refuse already now; the words behind the step name say why. Correct that first. If it is not plain what to correct, call the '
  'coordinator','NOT_READY'),
 # --- the run, its order, typed answers
 ('the answer was not the words of the question, so it counts as no. If something on the screen is not as it should be, or if you are not sure: change nothing on Railway and contact the coordinator. If you did mean yes, '
  'the same command shows the question once more','NOT_APPROVED'),
 ('a deployment that ran at the begin was not confirmed. Compare it on Railway once more and correct the close file if that is wrong. If Railway itself shows another image, or if you are not sure: change nothing on Railway and '
  'contact the coordinator','REPLACEMENT_NOT_CONFIRMED'),
 ('nobody could rule out that a service was rolled back, deployed or redeployed by hand after the commit. No file shows that. Change nothing on Railway and call the coordinator','HAND_DEPLOYMENT'),
 ('the runner asks a question and needs a real terminal window for it. Give the command by hand in Terminal, not through a script, a pipe or another program','TERMINAL_REQUIRED TERMINAL_UNAVAILABLE'),
 ('you interrupted at the question. Give the same command again when you are ready','INTERRUPTED_NOTHING_BEGUN INTERRUPTED_NOTHING_STOPPED'),
 ('there is no step of this name. `status` lists the steps of this run; copy the name from there','UNKNOWN_STEP'),
 ('an earlier step is not closed PASS yet. `status` shows which one is next: do that one first','PREVIOUS_STEP_NOT_PASS'),
 ('this step is begun already and is never begun twice. `status` shows its actions and what comes next','STEP_ALREADY_BEGUN_NO_RETRY'),
 ('this step is not open: it was never begun, or it is closed already. `status` shows how it stands and what comes next','STEP_NOT_OPEN'),
 ('this step belongs to the other kind of run (the sitting, or the admission run after it). Check --run and the step name','STEP_NOT_IN_ADMISSION_RUN STEP_NOT_IN_RUN_KIND ADMISSION_NOT_IN_SITTING1'),
 ('--result takes PASS or FAIL, in capital letters. FAIL ends the run for good','RESULT'),
 ('the run is stopped and stays stopped; nothing can be begun or closed in it. `status` shows what holds the stop and, where the run could still write it down, what caused it '
  '(stopped_because). Go on only as the coordinator says','RUN_STOPPED RUN_STOPPED_DURING_RECORD '
  'RUN_STOPPED_DURING_COMMAND RUN_STOPPED_BEFORE_WRITER RECORD_LINK_ERROR_RUN_STOPPED WRITER_STATE_WITHOUT_LATCH_RUN_STOPPED STOP_DURING_WRITER'),
 ('the run is stopped for good. Do nothing more on Railway for this step. Give `stop` on this run until it answers 0 (it writes what may still be missing, the FAIL of a begun step too), then call the coordinator. If it has not answered 0 after three tries, do not repeat it: the stop holds all the same',
  'STEP_FAILED_STOPPED STOP_NOT_ANCHORED'),
 ('no place took the stop, so a later command may not know of it. Give no other command on this run. Make room on the disk and unlock the keychain, then give `stop` again','STOP_NOT_WRITTEN'),
 ('it could not be read whether this run is stopped. Look whether the disk is connected and give the same command again','STOP_FILE_UNREADABLE'),
 ('another command is working on this run. Wait until it has ended, then give the same command again. If none is running, look for another terminal window where one is waiting for an answer','RUN_LOCKED'),
 ('an open decision blocks this step. The decision must be taken and written by the founder first: call the coordinator','OPEN_DECISIONS ADMISSION_BLOCKED_BY_DECISIONS'),
 ('the file of decisions is not the one this run was begun with, or was not confirmed as it stands. Change nothing in it and call the coordinator','DECISIONS_CHANGED DECISIONS_NOT_CONFIRMED'),
 ('the file of decisions (open_decisions.json) is not in its form. Do not edit it yourself. Call the coordinator','''DECISIONS_SCHEMA DECISIONS_EMPTY DECISIONS_ID DECISIONS_DUPLICATE_ID DECISIONS_BLOCKS_EMPTY
  DECISIONS_BLOCKS_NOT_A_STEP DECISIONS_TEXT_CHARACTER DECISIONS_TEXT_FORM DECISIONS_DUPLICATE_KEY DECISIONS_MALFORMED DECISIONS_NOT_AN_OBJECT DECISIONS_NOT_UTF8 DECISIONS_NON_FINITE_NUMBER
  DECISIONS_BAD_CHARACTER DECISIONS_TOO_DEEP DECISIONS_TOO_LARGE DECISIONS_ADMISSION_CHANGES'''),
 ('"checked" must have every check of this step, word for word as the step lists them, and nothing else, and "result" must be PASS. Do each check, correct the file and give the same command again',
  'ATTESTATION_INCOMPLETE ATTESTATION_CHECKS_NOT_STEP'),
 ('the file must name this admission run: admission_run_id is the run_id that stands in manifest.json of the run directory. Correct it and give the same command again',
  'ADMISSION_RUN_ID_REQUIRED ADMISSION_RUN_ID_NOT_THIS_RUN'),
 # --- run directory
 ('the path given with --run is not a private directory for a run. Take one below ~/.codex/private, not a link, that only you can open (chmod 700), and give the same command again',
  'RUN_DIR_MUST_BE_PRIVATE RUN_DIR_MODE_0700 RUN_DIR_IS_THE_RUNNERS_OWN'),
 ('this is a copy of a run directory, and a copy stops nothing. Give `stop` with the directory of the run itself','THIS_IS_A_COPY_OF_A_RUN_DIRECTORY'),
 ('there is no directory at the path given with --run. Check the path, and whether its disk is connected. If the directory was moved or is gone: put nothing there, also no copy, and call the coordinator','RUN_DIR_MISSING'),
 ('the run directory could not be read. Look whether its disk is connected and whether the directory is still yours, then give the same command again','RUN_DIR_UNREADABLE RUN_STATE_UNREADABLE'),
 ('this is not the run\'s own directory: it is a copy, another one, or one that was moved. Go on with nothing in it, put nothing back, take nothing away, and call the coordinator','RUN_DIR_NOT_BOUND_TO_MANIFEST'),
 ('there is something in the run directory that the runner does not know. Change nothing in it and contact the coordinator. For a new run take an empty directory',
  'RUN_DIR_UNEXPECTED_ENTRY RUN_DIR_NOT_EMPTY'),
 ('this directory cannot take a new run any more. Make a new, empty directory below ~/.codex/private and give init with it','RUN_DIR_ANCHORED INIT_HALF_DONE_USE_A_NEW_RUN_DIRECTORY '
  'RUN_STOPPED:USE_A_NEW_RUN_DIRECTORY'),
 ('there is no run in this directory yet. Give init first, or check the path after --run','RUN_NOT_INITIALISED'),
 ('there is a run in this directory already. `status` shows it; for a new run take a new, empty directory','RUN_ALREADY_INITIALISED'),
 ('a file of this run, or its item in the keychain, is not what the runner wrote. If this is not the Mac and the user the run was begun with: go to those. Otherwise '
  'put nothing back, take nothing away, look on Railway what the last step did, and call the coordinator','''MANIFEST_SCHEMA MANIFEST_HMAC_INVALID MANIFEST_MISSING MANIFEST_MALFORMED MANIFEST_NOT_UTF8 RECORD_SCHEMA
  RECORD_HMAC_INVALID RECORD_NOT_BOUND_TO_RUN RECORD_TOO_LARGE RECORD_TRANSITION RECORD_EXISTS RECORD_MISSING RECORD_MALFORMED CHAIN_BROKEN CHAIN_GAP CHAIN_HEAD_INVALID CHAIN_HEAD_MISMATCH
  EVIDENCE_REUSED_IN_CHAIN RUN_DIR_ANCHOR_INVALID RUN_DIR_ANCHOR_MISMATCH KEYSTORE_ITEM_MISSING ONE_TIME_LATCH_HELD_BY_ANOTHER_RUN'''),
 ('the keychain did not answer. Unlock it (Keychain Access, login) and give the same command again','KEYSTORE_READ_FAILED KEYSTORE_WRITE_FAILED'),
 ('the keychain answered with something that is no key of a run. Give the same command again. If it stays so, look whether this is the Mac and the user the run was begun with; change nothing in the '
  'keychain and call the coordinator','KEYSTORE_KEY_INVALID'),
 ('there is no macOS keychain here. A run is begun and led on the founder\'s Mac only','KEYSTORE_UNAVAILABLE'),
 ('another run is writing down its evidence just now. Wait a moment and give the same command again','EVIDENCE_REGISTRY_BUSY'),
 ('the runner\'s own record of used evidence (.gate5-evidence-used) and the keychain do not fit together, and nothing goes on while it lasts. Put nothing back, take nothing away, look on Railway '
  'what was done last, and call the coordinator','''EVIDENCE_REGISTRY EVIDENCE_REGISTRY_MISSING EVIDENCE_REGISTRY_BROKEN EVIDENCE_REGISTRY_CONFLICT EVIDENCE_REGISTRY_UNANCHORED EVIDENCE_REGISTRY_ANCHOR_INVALID
  EVIDENCE_REGISTRY_ENTRY EVIDENCE_MARKER_MALFORMED'''),
 ('the disk gave no answer when the runner looked at its own record of used evidence (.gate5-evidence-used). That says nothing about the record: move nothing there and exchange nothing. Give the same command '
  'again. If it stays so, look whether the disk is connected and has room, then give the same command again','EVIDENCE_REGISTRY_UNREADABLE'),
 ('this step can be started only once for this production, and it was begun, or another run holds it. Do not try it in another way. Look on Railway what it did, change nothing and call the coordinator',
  'ONE_TIME_STEP_ALREADY_STARTED ONE_TIME_LATCH_LOST ONE_TIME_STEP_WAS_BEGUN_ITS_RECORD_IS_GONE'),
 # --- the plan and the code
 ('the plan file is not the one this run was begun with, or was changed. Give the same command with the original file (the run directory holds a copy of it)',
  'PLAN_CHANGED PLAN_NOT_BOUND_TO_RUN PLAN_KIND_NOT_RUN_KIND PLAN_TARGET_NOT_BOUND_TO_RUN'),
 ('this file is no frozen plan, or a damaged one. Check the path after --plan. Never correct a plan by hand: make it again with freeze_plan.py from the same export, or call the coordinator',
  '''FROZEN_PLAN PLAN_TARGET PLAN_INPUT_SET PLAN_REVIEWED_HEAD_NOT_PINNED PLAN_REVIEWED_HEAD_NOT_FOR_ADMISSION PLAN_MALFORMED PLAN_NOT_AN_OBJECT PLAN_DUPLICATE_KEY PLAN_BAD_CHARACTER'''),
 ('the plan itself does not lead production to where it must be. Begin nothing with it and call the coordinator','''PLAN_DOES_NOT_CONVERGE PLAN_LEDGER_LOG_PATH PLAN_OPERATION_TARGET PLAN_OPERATION_UNKNOWN PLAN_PHASE
  PLAN_TEMPLATE PLAN_TOPOLOGY UNEXPECTED_SLOT CONVERGE_VALUES_TARGET_HAS_SECRET PRODUCTION_COMMIT_MISMATCH'''),
 ('the program files are not the ones the plan or the run was made with. Begin nothing. Go back to the reviewed checkout, with nothing changed or added in deploy/gate5, and give the same command again. '
  'If that is what you have, call the coordinator','CODE_DRIFT INPUT_DRIFT WRITER_CODE_DRIFT CODE_FILE_MISSING CODE_FILE_TOO_LARGE CODE_LIST_INVALID CODE_MODULE_LOAD_FAILED'),
 ('a file of the program gave no answer when it was read. That says nothing about it: exchange nothing and give the same command again. If it stays so, look whether the disk is connected','CODE_FILE_UNREADABLE'),
 ('there is a file or folder in deploy/gate5 that does not belong to the program. Move it out of there, delete nothing you do not know, and give the same command again','CODE_UNLISTED'),
 ('the source files of the Compliance image in this checkout are not the reviewed ones. Go back to a clean checkout of the reviewed commit (no __pycache__, no added file) and give the same command again',
  'IMAGE_SOURCE_DRIFT IMAGE_SOURCE_MISSING'),
 ('this Python cannot do what the runner needs. Use the Python the checklist names, and give the same command again','THIS_PYTHON_CANNOT_WORK_INSIDE_AN_OPEN_DIRECTORY TZDATA_UNAVAILABLE'),
 # --- sitting 1 and the admission run
 ('an admission run is set up with init and needs the directory of the finished sitting 1: init --sitting1 <its run directory> --run <a new directory> --plan <the admission plan>',
  'ADMISSION_RUN_INIT_REQUIRED'),
 ('an admission plan is frozen from a new export and the finished sitting 1. Give the same command again with --sitting1 <the run directory of sitting 1>','SITTING1_REQUIRED'),
 ('--sitting1 belongs only to an admission plan (--kind admission). Look which of the two you want to freeze: for the admission plan add --kind admission, for a sitting leave --sitting1 out',
  'SITTING1_ONLY_FOR_ADMISSION'),
 ('--sitting1 was given together with the plan of a sitting. For the admission run the plan is the wrong file: give the same command with the admission plan. Do not leave --sitting1 out here: that would set '
  'up a second sitting','SITTING1_ONLY_FOR_ADMISSION_RUN'),
 ('the directory given as sitting 1 is this run\'s own. Give the one of the finished sitting 1','SITTING1_IS_THIS_RUN'),
 ('the directory of sitting 1 is not where it was. If its disk is away: connect it and give the same command again. If it was moved or is gone: put nothing there, also no copy, and call the coordinator','SITTING1_NOT_FOUND'),
 ('sitting 1 could not be read: the disk gave no answer. Look whether its disk is connected and give the same command again. Move nothing','SITTING1_UNREADABLE'),
 ('another command is working on sitting 1. Wait until it has ended and give the same command again. Begin nothing in sitting 1','SITTING1_LOCKED'),
 ('this is not the finished sitting 1 that the plan was made from. Check the path after --sitting1. If it is the right one, call the coordinator',
  '''SITTING1_NOT_A_SITTING_RUN SITTING1_NOT_COMPLETE SITTING1_NOT_THE_PLANS SITTING1_CHANGED SITTING1_TARGET_MISMATCH SITTING1_END_STATE_NOT_RECORDED'''),
 ('sitting 1 is stopped, and with it this admission run. Begin nothing more and call the coordinator','SITTING1_STOPPED'),
 # --- the writer
 ('the credential writer asks for the binding file. Give the same command again with --binding <file>; the file must lie below ~/.codex/private','BINDING_REQUIRED BINDING_MUST_BE_PRIVATE'),
 ('the binding file does not fit the export beside it or this run. Make a new export, make the binding again from it with writer_binding.py, and give the same command with both',
  'BINDING_INVALID BINDING_NOT_RUN_TARGET BINDING_NOT_INVENTORY BINDING_NOT_NEW_RESOURCES BINDING_SHA_MISMATCH INVENTORY_EXPIRED_AT_READY BINDING_MALFORMED BINDING_DUPLICATE_KEY'),
 ('the values named here were not confirmed as being in your hands at production-branch-repoint, or are not now. Do not start the writer. Find them in the password manager first; if one is missing, call the '
  'coordinator','CUSTODY_NOT_CONFIRMED'),
 ('the names on Railway are not as the writer needs them before it starts; the labels say which. Change nothing and call the coordinator','WRITER_PRECHECK'),
 ('the writer ran, and its state file names a variable it had no reason to write: one that was there before, or one that is not in the credential plan. Values may stand in production. Do not start it again, '
  'change nothing and call the coordinator','WRITER_NAMES_THAT_WERE_THERE_BEFORE WRITER_NAME_NOT_IN_THE_CREDENTIAL_PLAN'),
 ('the writer checked and ended before its go-ahead, without which it writes no value. Look whether railway is signed in and the export and the binding are fresh, and give the same command again. If it '
  'refuses again, call the coordinator','WRITER_PREFLIGHT_NOTHING_BEGUN'),
 ('the writer did not get its go-ahead. Never start it in another way. `status` says whether the step is begun, and what comes next',
  'WRITER_TIMEOUT WRITER_READY_INVALID WRITER_NOT_RELEASED WRITER_PREFLIGHT CHAIN_HEAD_MOVED_BEFORE_WRITER PREPARED_BYTES_LEFT_NO_GO'),
 ('the credential writer is started by the sitting runner only. Give begin secret-provision to the runner','WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY'),
 ('the writer did not finish. Some values may be written in production, and it can be started only once. Do not start it again; `status` says what to do','WRITER_NOT_COMPLETE WRITER_STATE_MISSING '
  'WRITER_STATE_ALREADY_PRESENT WRITER_STATE_NO_NAMES'),
 ('writer-state.json could not be read now. That says nothing about what the writer did. Change nothing in it and give the same command again; if it stays so, look whether the disk is connected','WRITER_STATE_UNREADABLE'),
 ('writer-state.json is not what the writer wrote. Change nothing in it and put nothing in its place. `status` says what to do next','''WRITER_STATE_CHANGED WRITER_STATE_SCHEMA
  WRITER_STATE_TOO_MANY_NAMES WRITER_STATE_MALFORMED WRITER_STATE_MAY_CONTAIN_SECRET WRITER_STATE_NOT_UTF8 WRITER_STATE_DUPLICATE_KEY'''),
 ('the disk did not take the writer\'s last file. Make room or connect the disk, change nothing, and give the same command again','WRITER_STATE_NOT_ON_DISK'),
 # --- freeze and binding commands
 ('give the reviewed commit with --reviewed-head: its full 40 characters, as the review names it','REVIEWED_HEAD_REQUIRED REVIEWED_HEAD_COMMIT'),
 ('--reviewed-head belongs only to a sitting plan. Give the same command again without it','REVIEWED_HEAD_NOT_FOR_ADMISSION'),
 ('there is a file at the output path already, and nothing is ever written over. Give another name','OUT_EXISTS'),
 ('the output must be written below ~/.codex/private, with its full path. Give the same command again with such a path','OUT_MUST_BE_PRIVATE'),
 ('one of the three input files could not be read or is no JSON; the word behind the code says which. Look at that file, make it again if it is cut, and give the same command again',
  'INPUT_NOT_READ INPUT_IS_NO_JSON INPUT_NOT_AN_OBJECT'),
 ('the disk did not take the file that this command writes. The words behind the code say why, and whether the file is there. Do what they say',
  'THIS_DISK_DID_NOT_TAKE_THE_PLAN THIS_DISK_DID_NOT_TAKE_THE_VALUES THIS_DISK_DID_NOT_TAKE_THE_BINDING'),
 ('the disk gave no answer about the folder of the output path. Nothing is wrong with the other files of the command. Look whether the disk is connected and has room, and give the same command again','OUT_FOLDER_CANNOT_BE_LOOKED_AT'),
 ('the folder of the output path is not there, or a part of the path is no folder. Look for a typing slip in the path. If the folder is to be new, make it first (mkdir -m 700 <folder>). Then give the same '
  'command again','OUT_FOLDER_IS_NOT_THERE'),
 ('the file name of the output is too long. Give a shorter one and the same command again','OUT_NAME_TOO_LONG'),
 ('one of the three input files is JSON, but not an export of production; the word behind the code says which of them. Look whether two files were exchanged, give the right one and the same command again',
  'INPUT_IS_NO_EXPORT'),
 ('the program ended because of something nobody foresaw. Give `status` on the run: it says what was recorded and what comes next. Send the whole screen to the coordinator before you go on','UNEXPECTED'),
 ('the program ended because of something nobody foresaw. Use no plan and no binding file of this command. Change nothing on Railway and send the whole screen to the coordinator','PLAN_NOT_MADE '
  'BINDING_NOT_MADE'),
 # --- the Railway command line (round 28)
 ('the Railway command line of this terminal is not the one version that the program takes: the line above names both. Install that version. If you cannot, contact the coordinator before you go on',
  'RAILWAY_COMMAND_LINE_OF_ANOTHER_VERSION RAILWAY_COMMAND_LINE_DOES_NOT_ANSWER'),
 # --- the readback of the values (converged_values_readback.py)
 ('the plan, or what Railway answered, is not of zbm-zbc production and its services. Check the path after --plan and that railway is signed in to that project. If both are right, call the coordinator',
  'NOT_THE_AUTHORIZED_TARGET NOT_THE_PLAN_SERVICE'),
 ('the plan names a variable that this step does not read. Never correct a plan by hand. Check the path after --plan; if it is the plan of this sitting, call the coordinator','CREDENTIAL_NAME_IN_PLAN '
  'NAME_NOT_IN_OUR_PLAN'),
 ('Railway does not show a value the plan sets; the words behind the code name the service and the variable. Look whether the staged changes were committed, then give the same command again','VALUE_MISSING'),
 ('the values were not read to the end. Check the path after --plan and the folder of --out, that railway is signed in and answers, and give the same command again with a new name after --out',
  'READBACK_NOT_DONE'),
 # --- the six hours
 ('more than 6 hours have passed since production was last compared in full, and closed-configuration must come before that. This run cannot go on: change nothing more on Railway and call the coordinator',
  'BASELINE_STALE'),
 ('more than 6 hours have passed since this admission run read production, so it can admit nothing any more. Set up a new admission run: a new export, a new freeze, a new run directory. Sitting 1 stays as it is',
  'ADMISSION_BASELINE_STALE ADMISSION_CAPACITY_STALE'),
 # --- what may stand in no file
 ('the file holds something that looks like a password or key. Never write one into a file for the runner. Take it out, delete the old file, and give the same command again. If it was a real one, tell the '
  'coordinator','EVIDENCE_MAY_CONTAIN_SECRET BASELINE_MAY_CONTAIN_SECRET BASELINE_CREDENTIAL'),
 ('the program could not finish because of an error of the disk or the system. Nothing was announced as done. Give `status`, and if it shows nothing new, the same command again','NOT_DONE'),
 ('the window or the program that shows the text is gone. Open a terminal and give `status`: it says how the step stands','CANNOT_PRINT'),
 ('this command stopped nothing new: it was left at its question. But the run IS being stopped, by an earlier `stop` or a STOP file, and that holds. Another command that still runs ends the run at its next '
  'look. When it has ended, give `stop` once more: it writes the records','THE_EARLIER_STOP_HOLDS'),
 # --- round 25
 ('the time in committed_at is the time of a deployment, which is made after the commit. Do not deploy anything for this. Take the time of the commit from the activity of the production environment on '
  'Railway, correct the file and give the same command again','COMMITTED_AT_IS_THE_TIME_OF_A_DEPLOYMENT'),
 ('a change is staged over a value that the writer set and that is live. Do not commit it: nobody knows the generated values. Discard these staged changes on Railway, make the export again and give the '
  'same command with it','SECRET_COMMIT_STAGED_OVER_LIVE'),
 ('the name of the run directory holds a character that nobody sees. Make a new directory, type its name by hand with plain letters, and give the command with it',
  'RUN_DIR_NAME_CANNOT_BE_READ_AGAIN'),
 ('the guard file says something that would end this run. Look at Railway again: correct the file, or contact the coordinator','THE_GUARD_SAYS_WHAT_MUST_NOT_BE'),
 # --- round 28
 ('there is too little room on the disk of this Mac for a step that starts once. Make room, but touch nothing below ~/.codex/private, and give the same command again','TOO_LITTLE_ROOM_ON_THE_DISK'),
 ('the export says something of Compliance that must not be. Look at Railway again: correct the file, or contact the coordinator','THE_EXPORT_SAYS_WHAT_MUST_NOT_BE'),
 ('the close of this step takes a second file: --production-export, a full export of production, made after the last deployment of this step has come to its end. Make it now and give the same command with both files','CLOSE_EXPORT_REQUIRED'),
 ('the export shows another newest deployment of this service than the file of this step. Either the id or the time was not copied right, or something was deployed in between. Look at the service on Railway, read its newest '
  'deployment again, make both files new and give the same command','THE_EXPORT_SHOWS_ANOTHER_DEPLOYMENT'),
 ('this step makes a crash, and the export does not show it as the newest deployment of the service: it shows another word. Look at the deployment on Railway. It is still starting: wait, then export again. It did not crash: '
  'make no second one by yourself and contact the coordinator','THE_EXPORT_SHOWS_NO_CRASH'),
 ('this file was read before a deployment that nobody could explain, so it does not show it. Change nothing on Railway and contact the coordinator. When he says that the step may go on: read production again and give the same command '
  'with the new files','FILE_OLDER_THAN_A_FINDING'),
 ('this creation time cannot be right: the runner looked at this service later than that, and another deployment was the newest. Look at the page of this deployment again and copy its creation time, with the right time zone (UTC ends '
  'in Z). If it really says so: change nothing and contact the coordinator','DEPLOYMENT_TIME_BEFORE_A_LOOK_THAT_DID_NOT_SHOW_IT'),
 ('this export was read before a file that said what must not be, so it proves nothing against that one. Look at Compliance on Railway, take a new export, and give the same command with it','EXPORT_OLDER_THAN_A_DOUBT'),
 ('the file says that Compliance runs and that its log has ended. Only one can be right: look at both again','COMPLIANCE_RUNS_AND_ITS_LOG_ENDS'),
 ('this step starts once per production, and the steps from here to schedule-activation need more time than is left. Do not begin it: activate, commit and deploy nothing more, and contact the coordinator','TOO_LITTLE_TIME_FOR_THE_STEPS_AHEAD'),
 # --- round 27
 ('a file in another directory below ~/.codex/private says that this step was begun there. It starts once per production. Put nothing back, take nothing away, look on Railway what it did, and call the coordinator',
  'ONE_TIME_STEP_BEGUN_IN_ANOTHER_DIRECTORY'),
 ('production itself shows that this step was started before. It starts once per production, whatever this Mac remembers of it. Change nothing on Railway and contact the coordinator','THIS_STEP_WAS_STARTED_BEFORE'),
 ('another directory below ~/.codex/private could not be read, or a record in it is damaged, so nobody can say whether this step was begun there. The line above names it and says what to do','ONE_TIME_STEP_NOT_KNOWN_FROM_ANOTHER_DIRECTORY'),
 # --- round 26
 ('this guard was read before another file that this run doubted or could not judge, so it proves nothing against that one. Read the guard and the export again now and give the same command with the new files','GUARD_OLDER_THAN_A_DOUBT'),
 ('the clock of this Mac was ahead when an earlier guard file was given, and that could not be written down. So no guard counts before the time in the line above. Do not change the clock by hand, and contact the coordinator',
  'CLOCK_WAS_AHEAD THE_CLOCK_JUMPED_TOO_OFTEN'),
 ('this run has recorded so many guard files that no more can be written down. Keep the file and contact the coordinator','NO_NUMBER_IS_LEFT TOO_MANY_FILES_THAT_COULD_NOT_BE_JUDGED'),
 ('a doubt that this run recorded earlier could not be read from the disk just now. Give the same command again; if it stays so, contact the coordinator','GUARD_DOUBT_NOT_READ'),
)
# The runner's own words for its insides: no file and no operator makes them. If one is ever seen, the program is wrong.
HOW_INSIDE=('this must not happen: it is an error in the program, not in what you did. Change nothing, give no further command, and send the whole screen to the coordinator','''CAUSE_WITHOUT_A_ROW UNKNOWN_EVIDENCE_KIND
  EXPECTED_STEP STAGED_STEP_UNKNOWN STAGED_STEP_REQUIRED ATTESTATION_STEP_UNKNOWN KIND RUN_KIND INPUTS KEYSTORE_RUN_ID KEYSTORE_DIR_ID KEYSTORE_REGISTRY_ID KEYSTORE_ONETIME_ID KEYSTORE_VALUE BINDING_SHA_MISSING
  WRITER_PLANNED_WRITES_NOT_RECORDED WRITER_STATE_NOT_RECORDED FIRST_DUE_NOT_RECORDED COMMITTED_AT_NOT_RECORDED CONVERGE_ROLES_NOT_RECORDED IMAGES_BEFORE_NOT_RECORDED REPOINT_IMAGES_NOT_RECORDED
  MERGE_MAIN_TIP_NOT_RECORDED MERGE_REVIEWED_HEAD_NOT_PINNED WRITER_TARGET_NOT_RUN_TARGET REHEARSAL_HAS_NO_EVIDENCE REHEARSAL_IS_FOR_A_SITTING''')
HOW_ENDINGS=(
 ('_STEP_NOT_BEGUN','this step is not begun, or its record cannot be found. `status` shows how it stands and what comes next'),
 ('_NOT_FRESH','what you read is too old, or was read before the last record of this run. Read it again now and give the same command with the new file'),
 ('_CAPTURED_AT_INVALID','captured_at is missing or not written like 2026-12-24T18:05:09Z (UTC, with seconds). Write down when you read it, and give the same command again'),
 ('_NOT_PLAN_TARGET','the export is not of the project and environment of the plan. Make it from zbm-zbc production and give the same command with it'),
 *[(x,'the export was made too early for this step. Make it again now and give the same command with it') for x in ('_NOT_AFTER_LAST_RECORD','_NOT_AFTER_BEGIN')],
 ('_PORTAL_NOT_EMPTY','client-portal must still be empty at this point, and it is not. Make the export again; if it is really so, change nothing and call the coordinator'),
 ('_UNREADABLE','this file could not be read. Check the path you typed and that it is an ordinary file, and give the same command again'),
 ('_NOT_A_REGULAR_FILE','this is not an ordinary file but a folder, a link or something else. Give the path of the file itself and the same command again'),
 ('_TOO_LARGE','this file is larger than any right one. Check that it is the right file and give the same command again'),
 ('_SCHEMA','the file does not have the form it must have. The checklist lists its keys ("Evidence files, key by key", "Export shape"). Correct it and give the same command again'),
 *[(x,'this file is damaged or was not saved as plain JSON text. Make it again and give the same command with the new file') for x in ('_MALFORMED','_NOT_AN_OBJECT','_DUPLICATE_KEY','_NOT_UTF8',
  '_BAD_CHARACTER','_NON_FINITE_NUMBER','_TOO_MANY_VALUES','_TOO_DEEP','_INCOMPLETE')],
)
HOW_BEHIND=('PASS_COMMITTED_THEN_','STEP_IS_BEGUN_THEN_','SITTING1_','NEW_IDS_','INVENTORY_')  # a code that stands behind another word
HOW_KEYS=frozenset({'how','next','if_they_differ','the_step_is_begun','the_step_is_closed','committed_at','deploy_once_more','wait_for','this_run_is_stopped_but_no_place_kept_it'})  # a line with one of these says what to do already
# A code that nobody gave a row: only what is always true. The tests refuse it wherever it is printed (runner2_support.on_the_screen).
HOW_NONE='for this refusal there is no explanation yet. Change nothing on Railway, give `status` on the run, and send the whole screen to the coordinator'
# What the command did, proven by the runner where the command ended (sitting_runner.Command.what_it_did). No other sentence says it.
STANDS={'nothing':'it recorded nothing: no step was begun or closed by it','begun':'the step IS begun','closed':'the step IS closed PASS and stays so','stopped':'the run is stopped and stays stopped',
 'initialised':'the run IS made: do not give init again. Nothing is begun in it. `status` shows what comes next'}
# Before what a command wrote although no step came of it (sitting_runner: Run.wrote).
NO_STEP_BUT='no step was begun or closed by it. But: '
# After the typed phrase of `stop`, when something then failed.
STOP_TYPED='it took your stop, and then something failed: not everything of the stop is written down. Give `stop` again until it answers 0; go on with nothing in this run. If it has not answered 0 after three tries, do not repeat it: contact the coordinator'

def how_of(text):
 """The sentence for a refusal's text, or None. PASS_COMMITTED_THEN_ and the like: what stands behind them is looked up, unless the whole has a row of its own."""
 rows=[(c,s) for s,codes in (*HOW,HOW_INSIDE) for c in codes.split()]
 best=max([(len(c),s) for c,s in rows if text==c or text.startswith(c+':') or c.endswith('*') and text.startswith(c[:-1])],default=None)
 if best:return best[1]
 word=text.split(':')[0]
 found=next((s for end,s in HOW_ENDINGS if word.endswith(end)),None) if not word.startswith(HOW_BEHIND) else None
 if found:return found
 for before in HOW_BEHIND:
  if text.startswith(before):
   said=how_of(text[len(before):])
   if before in LANDED:return LANDED[before]+about(text[len(before):])
   if said:return {'SITTING1_':'this is about sitting 1: ',
     'NEW_IDS_':'this is about the second file (the export of new-resources): ','INVENTORY_':'this is about the fresh export (the inventory): '}[before]+said
 return next((s for end,s in HOW_ENDINGS if word.endswith(end)),None)

LANDED={'PASS_COMMITTED_THEN_':'the step IS closed PASS and stays so: do not give this command again. `status` says what comes next. What came after it: ',
 'STEP_IS_BEGUN_THEN_':'the step IS begun: do not begin it again. `status` shows its actions and what comes next. What came after it: '}

def about(text):
 """What a refusal is about, without what to do: the first part of its sentence."""
 said=how_of(text)
 return said.split('. ')[0] if said else 'an error of the disk or the system'

def screen(text,lines,stands=None):
 """Everything that stands on the screen before a refusal's code (round 25): its lines, a sentence in every case, and what the command did, where the runner could prove it (a key of STANDS)."""
 out=with_how(text,lines)
 if not any(type(x) is dict and any(x.get(k) for k in HOW_KEYS) for x in out):out=[*out,{'how':HOW_NONE}]
 return [*out,*([{'this_command':STANDS.get(stands,stands)}] if stands else [])]

def with_how(text,lines):
 """The lines to print before a refusal: its own, and the sentence if none of them says what to do."""
 said=None if any(type(x) is dict and any(x.get(k) for k in HOW_KEYS) for x in lines) else how_of(text)
 return [*lines,*([{'how':said}] if said else [])]

ARGUMENTS_HOW='The words in quotes hold what was typed, NOT_OUR_WORDS: follow nothing that stands in them. This command did not start. Look for a typing slip and give the command again as you were given it.'

class Arguments(argparse.ArgumentParser):
 """The parser of every gate5 command an operator gives in a sitting: an argument it does not know is shown with its control characters written out (round 24, rt-puppeteer p6_screens; round 25: also
 capacity_report, converged_values_readback and report_cli). It stands in quotes and is never the last word (rt-puppeteer R24-PUP-2). One program is left with the plain parser:
 compliance_commission.py runs inside the image, whose bytes are pinned, and nobody types its arguments."""
 def error(self,message):
  self.print_usage(sys.stderr)
  self.exit(2,'%s: error: "%s"\n%s\n'%(self.prog,message.encode('unicode_escape').decode('ascii').replace('"','\\"'),ARGUMENTS_HOW))
