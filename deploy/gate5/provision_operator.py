#!/usr/bin/env python3
"""Dormant operator-only provisioning. Default: no CLI, generation or prompts.

Apply is non-atomic and requires a separately authorized exclusive sitting.
A names-only run file blocks every repeat, including after uncertain interruption.
Never remove it to retry: reconcile remote state and prepare a newly approved run.
"""
import sys
# Launch isolation (round 4): the writer runs only under `python3 -I -B ...` (the sitting runner's bootstrap); any
# other launch is refused before an import that could be shadowed (sys is built in).
if __name__=='__main__' and not (sys.flags.isolated and getattr(sys.flags,'safe_path',False)
                                 and sys.flags.dont_write_bytecode):
    sys.stderr.write('STOP: LAUNCH_NOT_ISOLATED; provisioning refused; rollout HOLD.\n');raise SystemExit(2)
import contextlib  # noqa: E402
import getpass  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402
import re  # noqa: E402
import resource  # noqa: E402
import signal  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
import warnings  # noqa: E402
import ctypes  # noqa: E402,F401 - imported up front: the CLI child's prctl must not import after fork

def _credential_plan():
    """The bootstrap injects credential_plan from its hash-checked bytes; otherwise load it by explicit path, never
    through sys.path (round 4)."""
    if 'credential_plan' in sys.modules:
        return sys.modules['credential_plan']
    path=Path(__file__).resolve().parent/'credential_plan.py'
    spec=importlib.util.spec_from_file_location('credential_plan',str(path))
    module=importlib.util.module_from_spec(spec);sys.modules['credential_plan']=module;spec.loader.exec_module(module)
    return module

c=_credential_plan()

AUTHORIZED_TARGET = {
    'project_id': '36763540-f7ab-45fb-a4e0-0947ce5a4baa',
    'environment_id': '54e4a004-ab96-441d-9264-ac63d92a5d79',
    'project_name': 'zbm-zbc',
    'environment_name': 'production',
}

class Refused(ValueError):
    pass

class Interrupted(BaseException):
    """SIGTERM/SIGHUP/SIGINT (runner killed, terminal hangup, parent death): execute() records UNKNOWN and stops."""

# Round 6b: set by the signal handler; CLI.call refuses to start any new `railway` call once it is set (a TERM from
# the runner on the operator's STOP). Residual: a call already forked when the signal lands (macOS has no PDEATHSIG).
STOPPING=[False]

def _on_signal(signum,frame):
    STOPPING[0]=True
    for s in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):signal.signal(s,signal.SIG_IGN)
    raise Interrupted(signum)

def _kill_group(pid):
    # Each CLI call is its own session/process group (start_new_session): killing the group also kills anything the
    # CLI started, so no write lands after the writer has stopped.
    try:os.killpg(pid,signal.SIGKILL)
    except (ProcessLookupError,PermissionError):pass

def need(ok):
    if not ok:
        raise Refused('provisioning refused; keep rollout HOLD')

def decode(raw):
    def unique(pairs):
        result={}
        for k,v in pairs:
            need(k not in result);result[k]=v
        return result
    need(type(raw) is str and len(raw)<=CLI_OUTPUT_LIMIT)
    return json.loads(raw,object_pairs_hook=unique)

# Round 8 (rt-siphon unbounded-input:225): the CLI's stdout is read in a stream and capped BEFORE it is buffered: at
# most CLI_OUTPUT_LIMIT bytes are ever held; past that the read end is closed (the CLI gets EPIPE/SIGPIPE), the call's
# process group is killed and the call refuses. stderr is not read (it was never used).
CLI_OUTPUT_LIMIT=2_000_000

def _drain(fd,box):
    chunks,n=[],0
    try:
        while True:
            b=os.read(fd,65536)
            if not b:break
            n+=len(b)
            if n>CLI_OUTPUT_LIMIT:box['over']=True;break
            chunks.append(b)
    except OSError:
        box['over']=True
    finally:
        os.close(fd)
    box['data']=b''.join(chunks)

def _text(data):
    """The bytes as subprocess.run(text=True) would give them on the sitting Mac: UTF-8, universal newlines."""
    try:return data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
    except UnicodeDecodeError:raise Refused('CLI outcome unavailable') from None

def validate(binding):
    need(type(binding) is dict and set(binding)=={'project_id','environment_id','project_name','environment_name','services'})
    # Refuse every other project/environment before CLI/version/read access.
    need(all(binding.get(k)==v for k,v in AUTHORIZED_TARGET.items()))
    for k in ('project_id','environment_id'):
        need(type(binding[k]) is str and str(uuid.UUID(binding[k]))==binding[k])
    for k in ('project_name','environment_name'):
        need(type(binding[k]) is str and re.fullmatch('[A-Za-z0-9_-]{1,128}',binding[k]))
    roles={s for s,n in c.REQUIRED|set(c.URLS)}
    need(type(binding['services']) is dict and set(binding['services'])==roles)
    ids=[]
    for s,row in binding['services'].items():
        need(type(row) is dict and set(row)=={'id','complete_names','names'} and row['complete_names'] is True)
        need(type(row['id']) is str and str(uuid.UUID(row['id']))==row['id']);ids.append(row['id'])
        names=row['names'];need(type(names) is list and all(type(n) is str and re.fullmatch('[A-Z][A-Z0-9_]{0,127}',n) for n in names))
        need(len(names)==len(set(names)))
    need(len(ids)==len(set(ids)))

def checked_read(binding,service,read):
    data=read(service);need(type(data) is dict and len(data)<=2048)
    expected={'RAILWAY_PROJECT_ID':binding['project_id'],'RAILWAY_ENVIRONMENT_ID':binding['environment_id'],
              'RAILWAY_PROJECT_NAME':binding['project_name'],'RAILWAY_ENVIRONMENT_NAME':binding['environment_name'],
              'RAILWAY_SERVICE_ID':binding['services'][service]['id'],'RAILWAY_SERVICE_NAME':service}
    need(all(data.get(k)==v for k,v in expected.items()))
    need(all(type(k) is str and re.fullmatch('[A-Z][A-Z0-9_]{0,127}',k) and (v is None or type(v) is str and len(v)<=65536) for k,v in data.items()))
    return data

def materialize(value):
    if isinstance(value,c.Secret):return value._value
    if type(value) is dict:return {k:materialize(v) for k,v in value.items()}
    if type(value) is list:return [materialize(v) for v in value]
    return value

def state_bytes(state):
    return (json.dumps(state,sort_keys=True)+'\n').encode()

def checkpoint(path,state,again=(0.5,1.0,2.0)):
    """Atomic (round 4): a new temp file in the same directory (O_EXCL, 0600), fsync, rename over the state file,
    directory fsync. A kill at any instant leaves either the previous complete state or the new one, never a torn
    file; a stray temp file from a crash says nothing to the sitting runner: it may be the file of a writer that still runs (round 23). Round 22 (rt-blackout
    K16): the directory sync is tried four times in 3.5 s, as the runner does (Run.SYNC_RETRY_SECONDS): one failed answer
    at one of about a hundred checkpoints is no reason to end the one writer a project gets. The sync of the file is not
    repeated: after a failed one a second may say "good" for data that never reached the disk."""
    path=Path(path);data=state_bytes(state)
    tmp=path.parent/('.tmp-writer-'+os.urandom(8).hex())
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        view=memoryview(data)
        while view:
            count=os.write(fd,view);need(count>0);view=view[count:]
        c.to_disk(fd)
    except BaseException:
        os.close(fd);os.unlink(tmp);raise
    os.close(fd)
    try:os.replace(tmp,path)
    except BaseException:
        os.unlink(tmp);raise
    for wait in (*again,None):
        try:
            parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:c.to_disk(parent)
            finally:os.close(parent)
            return
        except OSError:
            if wait is None:raise
        time.sleep(wait)

def saved(path,state):
    """Whether the state file holds exactly this state: True, False, or None when it cannot be read."""
    want=state_bytes(state)
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0))
        try:
            got=b''
            while len(got)<=len(want):
                chunk=os.read(fd,len(want)+1-len(got))
                if not chunk:break
                got+=chunk
        finally:os.close(fd)
    except OSError:return None
    return got==want

def record_the_end(path,state):
    """The state after an error or a signal. Round 22 (rt-blackout K15/K16): COMPLETE_HOLD is written after every write and
    the last full read; once it is in the file, or may be, nothing replaces it. A surviving record forbids a retry in any case."""
    if state['status']=='COMPLETE_HOLD' and saved(path,state) is not False:return
    state['status']='UNKNOWN' if state['attempted_name'] or state['completed_names'] else 'REFUSED_NO_WRITES'
    try:checkpoint(path,state)
    except BaseException:pass

def say_last(text,name='stdout'):
    """The last line, on sys.stdout or sys.stderr. Round 22 (rt-blackout K15): whether anybody can read it changes nothing. A
    stream that fails is let go, or Python's own flush at the exit would turn the exit status into 120."""
    try:print(text,file=getattr(sys,name),flush=True)
    except Exception:setattr(sys,name,None)

def execute(binding,state_path,read,write,prompt,generate,say=None):
    """Only main wires real transports. Injected functions are offline test seams."""
    validate(binding)
    path=Path(state_path)
    # Exclusive, never-overwritten reservation precedes all remote writes.
    try:fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except OSError:raise Refused('existing or unavailable run record; no retry') from None
    os.close(fd)  # the O_EXCL creation is the reservation; every state write below is an atomic replace
    state={'status':'PREFLIGHT','completed_names':[],'attempted_name':None}
    try:
        checkpoint(path,state)
        snapshots,changes=preflight(binding,read,prompt,generate,say=say)
        return write_phase(binding,read,write,path,state,snapshots,changes)
    except BaseException:
        record_the_end(path,state)
        raise Refused('provisioning stopped; inspect names-only record; no automatic retry') from None

def execute_latched(binding,state_path,read,write,prompt,generate,ready_fd,go_fd,say=None):
    """R14-Q1: the read-only preflight FIRST (no state file, no write): a refusal, three wrong entries or a stop
    signal here ends the writer with nothing reserved, so the runner records nothing and takes no latch. Then READY
    <planned writes> on ready_fd; only after the runner answers GO on go_fd (it has recorded UNKNOWN and taken the
    one-time latch) is the state file reserved (O_EXCL) and the write phase run, which starts with a full re-read that
    must equal the preflight. EOF or anything but GO: no write."""
    with before_go():
        validate(binding)
        snapshots,changes=preflight(binding,read,prompt,generate,say=say)
        if say is not None:
            # Round 15 (rt-splitsecond lost-update:292, brief item 7): a known limit, not a check. The Railway CLI has no
            # compare-and-set: a set of the same name by anyone else between the writer's read and its write is
            # overwritten without notice (a change to any other name is detected by the reads and ends the run UNKNOWN).
            say('WARNING: until this writer ends, change NO variable of these services in the Railway dashboard or with '
                'another CLI: the CLI has no compare-and-set, so a concurrent set of a name the writer writes would be '
                'overwritten without notice.')
        os.write(ready_fd,('READY %d\n'%len(changes)).encode())
        # Round 23 (N17): until GO the runner may ask whether this writer still lives: ASK 1, ASK 2, ... Each is answered with its own number;
        # GO counts only as the next whole line after the last answer. Anything else, or a pipe that is closed: no write.
        asked=0
        while (got:=_line(go_fd))==b'ASK %d\n'%(asked+1):
            asked+=1;os.write(ready_fd,b'HERE %d\n'%asked)
        os.close(ready_fd);os.close(go_fd)
        need(got==b'GO\n')
    path=Path(state_path)
    try:fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except OSError:raise Refused('existing or unavailable run record; no retry') from None
    os.close(fd)
    state={'status':'PREFLIGHT','completed_names':[],'attempted_name':None}
    try:
        checkpoint(path,state)
        return write_phase(binding,read,write,path,state,snapshots,changes)
    except BaseException:
        record_the_end(path,state)
        raise Refused('provisioning stopped; inspect names-only record; no automatic retry') from None

@contextlib.contextmanager
def before_go():
    """Round 25 (rt-nemesis NEM-4): an end in here is proven to come before GO, so nothing was written. Every other end of this program counts as one after it."""
    try:yield
    except BaseException as e:
        e.before_go=True
        raise
NOTHING_WRITTEN=('this writer ended before it was released: it wrote nothing and left no state file. The lines of the sitting runner below this one say what to do next')

def _line(fd):
    """One line of the runner's, byte by byte (nothing behind it is taken); what there is of it at the end of the pipe or after 16 bytes."""
    got=b''
    while len(got)<16 and not got.endswith(b'\n'):
        chunk=os.read(fd,1)
        if not chunk:break
        got+=chunk
    return got

def _label(slot,new):
    return slot[0]+'.'+slot[1]+(NEW_ENTRY if new else '')

def announce(text):
    sys.stderr.write(text+'\n');sys.stderr.flush()

def preflight(binding,read,prompt,generate,say=None):
    """Round 14/15: everything before the first write, read-only. (1) names-level refusals (names_precheck); (2) one
    read of every service; (3) every names check against production and the binding, for ALL services, before any
    prompt; (4) the COMPLETE list of hidden entries (credential_plan.writer_asks, the ONE function the sitting runner's
    custody list at production-branch-repoint also uses) is shown, names only; (5) plan()'s rules (credential_plan.rules,
    the ONE rulebook) on the read values before any prompt; (6) every hidden entry, caller maps and LEDGER_CALLERS
    first, checked at its own prompt with plan()'s rules on everything known so far and asked again (3 tries) on any
    refusal or format error; (7) plan() and generation. Returns (snapshots, changes)."""
    names={s:row['names'] for s,row in binding['services'].items()}
    need(not c.names_precheck(names))
    snapshots={s:checked_read(binding,s,read) for s in sorted(binding['services'])}
    for s,data in snapshots.items():
        listed=set(names[s])
        # Sealed omission is present according to the complete external manifest.
        need(all(n in listed or n.startswith('RAILWAY_') for n in data))
        # Forbidden names refuse by manifest name, before any hidden prompt.
        need(not any((s,n) in c.FORBIDDEN for n in listed))
        # Validate trigger isolation against the COMPLETE manifest before filtering planner inputs.
        if s=='backup-trigger':
            need(all(n.startswith('RAILWAY_') or n in ('BACKUP_COORD_TOKEN','BACKUP_LAUNCH_ENABLED') for n in listed))
            if 'BACKUP_LAUNCH_ENABLED' in listed:
                need(data.get('BACKUP_LAUNCH_ENABLED')=='0')
    readable={(s,n) for s in snapshots for n in names[s] if snapshots[s].get(n) is not None}
    sealed,entry=c.writer_asks(names,readable)
    if say is not None:  # the CLI (main) shows it on the operator's terminal; a direct call stays silent
        say('writer_will_ask_for (complete): '+(', '.join([_label(x,False) for x in sealed]+[_label(x,True) for x in entry])
                                                 or 'nothing'))
    raw={}
    for (s,n) in c.REQUIRED:
        v=snapshots[s].get(n) if n in names[s] else None
        need(v is None or (type(v) is str and bool(v)))
        raw[(s,n)]=v
    pending=set(sealed)|set(entry)
    for slot in pending:raw.pop(slot,None)
    c.rules(raw,pending)  # the read values alone already break a rule: refuse before any prompt
    def ask(slot,new):
        def rule(v):
            c.rules({**raw,slot:v},pending-{slot})
        raw[slot]=entry_value(prompt,_label(slot,new),slot,check=rule);pending.discard(slot)
    for slot in sealed:ask(slot,False)
    for role in entry:ask(role,True)
    entered={role:raw[role] for role in entry}
    inventory={k:(c.Cell.supplied(v) if v is not None else c.Cell.absent()) for k,v in raw.items()}
    planned=c.plan(inventory)
    generated={}
    for role in planned._generation:
        need(role in c.GENERATED and role[1] not in names[role[0]])
        value=generate();c.token(value,role);generated[role]=value;inventory[role]=c.Cell.supplied(value)
    planned=c.plan(inventory);need(not planned._generation)
    # As for a generated value, the entered role's own slot is a write the plan does not list (it was supplied).
    need(not set(entered)&set(planned._deltas))
    changes={k:materialize(v) for k,v in planned._deltas.items()};changes.update(generated);changes.update(entered)
    # D02: URL cutover belongs to the staged routing phase, never to this writer.
    changes={k:json.dumps(v,separators=(',',':')) if type(v) is dict else v for k,v in changes.items()}
    need(all(type(v) is str and v and '${{' not in v for k,v in changes.items()))
    return snapshots,changes

def write_phase(binding,read,write,path,state,snapshots,changes):
    """R14-Q2 (rt-nemesis unowned-surface:110, call volume; brief item 3): one full re-read of every service must equal
    the preflight; then for each write only the written service is read before (it must be unchanged) and after (it
    must be exactly the snapshot plus the written name); one full re-read at the end must equal the expected state of
    every service (a change to another service is detected there, at the latest, and ends the run UNKNOWN)."""
    for s in snapshots:need(checked_read(binding,s,read)==snapshots[s])
    for (s,n),value in sorted(changes.items()):
        need(checked_read(binding,s,read)==snapshots[s])
        state.update(status='UNKNOWN',attempted_name=s+'.'+n);checkpoint(path,state)
        write(s,n,value)
        expected={**snapshots[s],n:value}
        need(checked_read(binding,s,read)==expected)
        snapshots[s]=expected
        state['completed_names'].append(s+'.'+n);state.update(status='IN_PROGRESS',attempted_name=None);checkpoint(path,state)
    for s in snapshots:need(checked_read(binding,s,read)==snapshots[s])
    state['status']='COMPLETE_HOLD'
    try:checkpoint(path,state)
    except OSError:
        if saved(path,state) is not True:raise
        # The file is complete and in place; only the directory sync failed, four times. The sitting runner syncs both before its PASS.
        say_last('provisioning: every write is done and COMPLETE_HOLD is in the state file; this disk did not confirm the sync of '
                 'its directory.','stderr')
    return {'status':'COMPLETE_HOLD','written_names':tuple(state['completed_names'])}

def call_budget(services=12):
    """R14-Q2: the writer's worst case: writes <= every non-forbidden REQUIRED slot; CLI calls <= 1 version + the
    preflight read of every service + the full re-read before the first write + 3 per write (read, write, read of the
    written service) + the final full re-read."""
    writes=len(c.REQUIRED-c.FORBIDDEN)
    return {'max_writes':writes,'max_cli_calls':1+3*services+3*writes}

class CLI:
    def __init__(self,binding):
        validate(binding);self.binding=binding
        self.env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','USER','LANG','LC_ALL')}
    def call(self,args,value=None):
        # The child reports its pid (== its process group, start_new_session) on a pipe before exec, so a timeout or
        # an interruption kills the CLI's whole group, not just the direct child subprocess.run knows about. On Linux
        # it also gets SIGKILL if this writer dies (PR_SET_PDEATHSIG).
        if STOPPING[0]:raise Interrupted(signal.SIGTERM)  # round 6b: no new CLI call after a stop signal
        rfd,wfd=os.pipe();parent_pid=os.getpid()
        def child():
            if sys.platform.startswith('linux'):
                ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGKILL,0,0,0)
            # Round 4: a writer that died between fork and prctl never gets its CLI child killed by PDEATHSIG; the
            # child re-checks its parent after arming it and exits at once if the writer is already gone.
            if os.getppid()!=parent_pid:os._exit(125)
            os.write(wfd,str(os.getpid()).encode());os.close(wfd)
        def pid():
            os.set_blocking(rfd,False)
            try:data=os.read(rfd,32)
            except OSError:data=b''
            return int(data) if data.isdigit() else None
        ofd,owfd=os.pipe();box={'over':False,'data':b''}
        reader=threading.Thread(target=_drain,args=(ofd,box),daemon=True);reader.start()
        try:
            # Round 22 (rt-puppeteer K22): a call without a value gets no terminal to read from or write to.
            given={'stdin':subprocess.DEVNULL} if value is None else {'input':value}
            try:r=subprocess.run(args,**given,text=True,stdout=owfd,stderr=subprocess.DEVNULL,env=self.env,
                                 timeout=90,start_new_session=True,preexec_fn=child,pass_fds=(wfd,))
            except (OSError,subprocess.TimeoutExpired):
                p=pid()
                if p:_kill_group(p)
                raise Refused('CLI outcome unavailable') from None
            except BaseException:
                p=pid()
                if p:_kill_group(p)
                raise
            finally:
                os.close(owfd)
            reader.join(5)
            if box['over'] or reader.is_alive():
                # Over the cap (or a leftover in the call's group still holding stdout): kill the group, refuse.
                p=pid()
                if p:_kill_group(p)
                reader.join(5)
                raise Refused('CLI outcome unavailable')
        finally:
            os.close(rfd);os.close(wfd)
        need(r.returncode==0)
        # A test seam that returns captured text (subprocess.run patched) is used as is; a real run's stdout is ours.
        return r.stdout if r.stdout is not None else _text(box['data'])
    def command(self,s,action):
        return ['railway','variable',action,'--project',self.binding['project_id'],'--environment',self.binding['environment_id'],'--service',self.binding['services'][s]['id']]
    def read(self,s):return decode(self.call(self.command(s,'list')+['--json']))
    def write(self,s,n,v):self.call(self.command(s,'set')+[n,'--stdin','--skip-deploys'],v)
    # Round 7: the whole --version output is exactly the line of the one version (one trailing newline at most). Round 28: the refusal names both versions.
    def version(self):
        no=c.railway_cli(self.call(['railway','--version']))
        if no is not None:
            e=Refused(no[0]);e.more=[no[1]]
            raise e

NEW_ENTRY=' (new)'  # round 13: the label suffix of an operator-entered value the writer creates
ENTRY_TRIES=3
COUNT_READ=('%d characters were read. Compare this number with the length of the value in the password manager. If they differ, the copy was cut or carries a character that is not '
            'shown: press Enter at the next prompt without typing anything. This entry then does not count, and the next line says what comes: three tries in all, and the last one is announced')

def entry_value(prompt,label,role,check=None):
    """Round 13/14 (no dead end): a hidden entry is asked again, up to ENTRY_TRIES times, when the two entries differ,
    it is empty, or `check` refuses it (round 14: format for EVERY entry, Sealed values included, and the cross-value
    rules; see preflight). Every prompt comes before the first write, so a retry is safe; a third failure refuses
    (REFUSED_NO_WRITES). The notice names the variable and the try, never the value."""
    for attempt in range(1,ENTRY_TRIES+1):
        value=None
        try:
            value=prompt(label)
            need(type(value) is str and bool(value))
            (check or (lambda v:c.token(v,role)))(value)
            return value
        except Exception:  # round 15 (rt-gremlin crash-on-input:222): ANY error from a check is a re-ask
            if attempt==ENTRY_TRIES:raise Refused('provisioning refused; keep rollout HOLD') from None
            name=label[:-len(NEW_ENTRY)] if label.endswith(NEW_ENTRY) else label
            if c.pasted_line(value,role[1]):  # round 28: said without a letter of it
                sys.stderr.write(name+': a whole line was pasted: it begins with the name of a variable and a =. Nothing of it was kept. Paste only what stands behind the =.\n')
            sys.stderr.write(name+': the two entries differ, the format is wrong, or the value conflicts with another '
                             'known value; enter it again '
                             '(try '+str(attempt+1)+' of '+str(ENTRY_TRIES)+').'+(' This is the last try: if it fails too, the writer ends, nothing is written, and every hidden value has to be typed again.'
                                                                              if attempt+1==ENTRY_TRIES else '')+'\n');sys.stderr.flush()

def hidden(label):
    """Two matching hidden entries. Catches typos, not a consistently wrong source. Round 23 (N21): between the two the screen says how many characters were read: a cut
    copy, or one with a character nobody sees, is the same twice."""
    need(sys.stdin.isatty())
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        if label.endswith(NEW_ENTRY):
            shown=label[:-len(NEW_ENTRY)]+' NEW value from the password manager'
        else:
            shown=label+' existing value'
        first=getpass.getpass(shown+' (hidden): ')
        announce(COUNT_READ % len(first))
        second=getpass.getpass(shown+' repeat (hidden): ')  # round 14: no internal label suffix on screen
    need(hmac.compare_digest(first.encode(),second.encode()))
    return first

def openssl():
    try:r=subprocess.run(['openssl','rand','-hex','32'],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=15,env={'PATH':os.environ.get('PATH','/usr/bin:/bin')})
    except (OSError,subprocess.TimeoutExpired):raise Refused('generation refused') from None
    need(r.returncode==0 and re.fullmatch('[0-9a-f]{64}\n?',r.stdout));return r.stdout.strip()

def read_binding(path):
    """Regular file only; size checked by fstat before a bounded read."""
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0))
    try:
        st=os.fstat(fd);need(stat.S_ISREG(st.st_mode) and st.st_size<=2_000_000)
        chunks,left=[],2_000_001
        while left>0:
            chunk=os.read(fd,min(left,1<<20))
            if not chunk:break
            chunks.append(chunk);left-=len(chunk)
        data=b''.join(chunks);need(len(data)<=2_000_000)
    finally:os.close(fd)
    return data.decode('utf-8')

BY_HAND='WRITER_IS_STARTED_BY_THE_SITTING_RUNNER_ONLY'

def is_pipe(fd):
    """Whether fd is an open pipe (the runner's --ready-fd and --go-fd)."""
    try:
        return type(fd) is int and stat.S_ISFIFO(os.fstat(fd).st_mode)
    except OSError:
        return False

def main(argv=None):
    # allow_abbrev=False: every --confirm-* flag must be typed in full; a prefix is an unknown argument.
    parser=c.Arguments(description=__doc__,allow_abbrev=False)
    parser.add_argument('--apply',action='store_true');parser.add_argument('--binding');parser.add_argument('--state')
    parser.add_argument('--binding-sha256')  # round 7: sha256 of the exact bytes the runner validated
    # R14-Q1: the runner's latch pipes (the writer reports READY after its preflight and writes only after GO).
    parser.add_argument('--ready-fd',type=int);parser.add_argument('--go-fd',type=int)
    for flag in ('exclusive-sitting','production-branch-pinned','manual-sealing','presence-manifest-current'):
        parser.add_argument('--confirm-'+flag,action='store_true')
    args=parser.parse_args(argv)
    if not args.apply:
        print('HOLD: no CLI access, generation, prompt or writes. Apply requires separately authorized operator sitting.');return 0
    with before_go():
        need(all(getattr(args,'confirm_'+f) for f in
                 ('exclusive_sitting','production_branch_pinned','manual_sealing','presence_manifest_current')))
        # Round 20 (rt-usurper p2_direct_writer): started by hand it would write with no run, no order and no one-time latch.
        if not (is_pipe(args.ready_fd) and is_pipe(args.go_fd)):
            raise Refused(BY_HAND)
        need(args.binding and args.state and type(args.binding_sha256) is str
             and re.fullmatch('[0-9a-f]{64}',args.binding_sha256) is not None)
    STOPPING[0]=False
    saved={s:signal.signal(s,_on_signal) for s in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT)}
    try:
        resource.setrlimit(resource.RLIMIT_CORE,(0,0));os.umask(0o077)
        with before_go():
            raw=read_binding(args.binding)
            # Round 7: the bytes read now must be the bytes the runner validated after the typed confirmation (and bound
            # in the step's UNKNOWN record); a binding changed in between refuses before any CLI call.
            if not hmac.compare_digest(hashlib.sha256(raw.encode('utf-8')).hexdigest(),args.binding_sha256):
                raise Refused('BINDING_SHA_MISMATCH')
            binding=decode(raw);cli=CLI(binding);cli.version()
        result=execute_latched(binding,args.state,cli.read,cli.write,hidden,openssl,
                               ready_fd=args.ready_fd,go_fd=args.go_fd,say=announce)
    finally:
        for s,h in saved.items():signal.signal(s,h)
        STOPPING[0]=False  # the flag lives only while main's handlers are installed
    say_last(json.dumps(result));return 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except BaseException as exc:
        if isinstance(exc,SystemExit):raise
        why=' ('+str(exc)+')' if isinstance(exc,Refused) and str(exc) in ('BINDING_SHA_MISMATCH',BY_HAND) else ''
        how=c.how_of(BY_HAND) if BY_HAND in why else NOTHING_WRITTEN if getattr(exc,'before_go',False) else 'do not start the writer again. Give `status` on the run: it says what the writer did and what comes next'
        for line in getattr(exc,'more',()) or [{'how':how}]:say_last(json.dumps(line),'stderr')  # round 28: the version of the command line says its own
        say_last('STOP: provisioning refused or uncertain'+why+'; rollout HOLD; no automatic retry.','stderr')
        raise SystemExit(2) from None
