#!/usr/bin/env python3
"""PRACTICE, on the Mac: asks running containers through `railway ssh` what nobody can see from outside, judges the answers and keeps them in files. Prints no secret: of variables only whether they are there.
  python3 -B practice_look.py --project ID --environment ID --out FOLDER [--all]
  python3 -B practice_look.py --project ID --environment ID --do kill-seo|reopen|test-alert-1
Each call first asks Railway for the name of the project, and goes on only in gate5-practice.
  python3 -B practice_look.py --print SERVICE      the one command, to paste into the console of Railway's page if `railway ssh` does not work"""
import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ASK = r"""
import os,json,time,socket,fcntl,http.client
from pathlib import Path
o={'uid':os.getuid(),'my_parent':os.getppid()}
def t(name,f):
 try:o[name]=f()
 except Exception as e:o[name]='ERROR '+type(e).__name__
t('process_1',lambda:Path('/proc/1/cmdline').read_bytes().decode().split('\0')[:4])
t('processes',lambda:{p.name:(p/'comm').read_text().strip() for p in Path('/proc').iterdir() if p.name.isdigit()})
t('variables_there',lambda:{n:n in os.environ for n in ('BACKUP_COORD_TOKEN','SEO_SERVICE_TOKEN','RAILWAY_PROJECT_NAME')})
t('project',lambda:os.environ.get('RAILWAY_PROJECT_NAME'))
t('names',lambda:{n:sorted({'IPv6' if a[0]==socket.AF_INET6 else 'IPv4' for a in socket.getaddrinfo(n+'.railway.internal',27001)}) for n in ('coordinator','ledger')})
def port(n,p):
 with socket.create_connection((n+'.railway.internal',p),5):return 'answers'
for n,p in (('coordinator',27001),('coordinator',27002),('observer',27003),('ledger',27002),('ledger',27003)):t('%s_%d'%(n,p),lambda:port(n,p))
v=next((x for x in ('/data','/volume') if os.path.ismount(x) or os.path.isdir(x)),None)
def disk():
 s=os.statvfs(v);return {'where':v,'mount':os.path.ismount(v),'there':sorted(os.listdir(v)),'free_mb':s.f_bavail*s.f_frsize//1048576,'free_files':s.f_favail}
t('volume',disk)
def sync():
 p=v+'/practice-look.tmp';began=time.monotonic()
 try:
  with open(p,'wb') as f:
   fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for _ in range(20):f.write(b'x'*512);f.flush();os.fsync(f.fileno())
 finally:
  if os.path.exists(p):os.unlink(p)
 return round((time.monotonic()-began)*50,2)
t('ms_for_one_sync',sync)
def through():
 e=os.environ;c=http.client.HTTPConnection('coordinator.railway.internal',27001,timeout=20)
 c.request('GET','/seo/v1/status',headers={'Authorization':'Bearer '+e['SEO_SERVICE_TOKEN'],'X-SEO-Caller-Token':json.loads(e['SEO_CALLER_TOKENS'])['dashboard'],'X-Andre-Approval-Token':e['SEO_ANDRE_APPROVAL_TOKEN']})
 a=c.getresponse();a.read();return a.status
if 'SEO_SERVICE_TOKEN' in os.environ:t('through_the_coordinator',through)
def peak():
 for f in ('/sys/fs/cgroup/memory.peak','/sys/fs/cgroup/memory/memory.max_usage_in_bytes'):
  if os.path.exists(f):return int(Path(f).read_text())//1000000
 return 'not shown here'
t('memory_peak_mb',peak)
t('clock',lambda:time.time())
print('PRACTICE_LOOK '+json.dumps(o,sort_keys=True))
"""
SERVICES = ("seo", "ledger", "coordinator")
ALL = (*SERVICES, "legal", "compliance", "finance", "observer")
PROGRAM = {"coordinator": "admin_launcher.py", "observer": "admin_launcher.py"}
ADMIN = "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py "
# kills the application below the supervisor, as a crash would; process 1 itself cannot be killed from inside its own container
KILL = "for p in /proc/[0-9]*; do if grep -q 'cold/native_entrypoin[t]' $p/cmdline 2>/dev/null; then kill -9 ${p#/proc/} && echo KILLED ${p#/proc/}; fi; done"


def command():
    """One line for a shell: the program travels as one hexadecimal word, so no quote can be lost on the way."""
    return "/usr/local/bin/python3 -I -B -c " + shlex.quote("exec(bytes.fromhex('%s'))" % ASK.encode().hex())


# service, command, and what its answer has to hold exactly once: nobody knows whether `railway ssh` hands on the exit code
DO = {"kill-seo": ("seo", KILL, r"^KILLED [0-9]+\s*$"), "reopen": ("coordinator", ADMIN + "repair reopen", r'"phase": ?"DONE"'), "test-alert-1": ("coordinator", ADMIN + "test-alert 1", r'"delivery": ?"ACCEPTED"')}


def faults(service, said):
    """What is not as the programs need it. said: one answer of ASK."""
    bad = [k + ": " + str(v) for k, v in said.items() if str(v).startswith("ERROR")]
    if not any(PROGRAM.get(service, "launcher.py") in x for x in said["process_1"]):
        bad.append("process 1 is not our program: %s" % said["process_1"])
    if said["uid"] != 0:
        bad.append("not root: %s" % said["uid"])
    if not said["variables_there"]["BACKUP_COORD_TOKEN"]:
        bad.append("the session does not have the variables of the service")
    bad += ["no IPv4 address for " + n for n, kinds in said["names"].items() if "IPv4" not in kinds] if type(said["names"]) is dict else []
    if type(said["volume"]) is dict and not said["volume"]["mount"]:
        bad.append("its folder is no volume")
    if service == "seo" and said.get("through_the_coordinator") != 200:
        bad.append("no 200 through the coordinator service: %s" % said.get("through_the_coordinator"))
    return bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--project")
    p.add_argument("--environment")
    p.add_argument("--out")
    p.add_argument("--print", dest="show", choices=ALL)
    p.add_argument("--all", action="store_true")
    p.add_argument("--do", choices=sorted(DO))
    p.add_argument("--print-kill", action="store_true", help="the command that kills the application of a service, for step 1.10")
    a = p.parse_args()
    if a.print_kill:
        print(KILL)
        return 0
    if a.show:
        print(command())
        return 0
    if not (a.project and a.environment and (a.out or a.do)):
        p.error("--project, --environment and --out (or --do) are needed")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import practice_values
    railway = practice_values.Railway(a.project, a.environment)
    if a.do:
        service, line, wanted = DO[a.do]
        railway.read(service)  # stops if this is not gate5-practice
        try:
            r = subprocess.run(["railway", "ssh", "--project", a.project, "--environment", a.environment, "--service", service, "--", line], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=400)
        except (OSError, subprocess.TimeoutExpired) as e:
            print("NOT KNOWN (%s): it may have worked. Give nothing again, tell Claude" % type(e).__name__)
            return 1
        print((r.stdout + r.stderr).strip()[-700:])
        good = r.returncode == 0 and len(re.findall(wanted, r.stdout, re.M)) == 1
        print("DONE" if good else "NOT DONE (%d): tell Claude" % r.returncode)
        return not good
    good, clocks, no_v6 = True, {}, []
    services = ALL if a.all else SERVICES
    for n in services:
        railway.read(n)
    for n in services:
        began = time.time()
        try:
            r = subprocess.run(["railway", "ssh", "--project", a.project, "--environment", a.environment, "--service", n, "--", command()], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
            said = re.search(r"PRACTICE_LOOK (\{.*\})", r.stdout)
            kept = {"answer": json.loads(said[1]) if said else None, "exit": r.returncode, "error": r.stderr[-400:] if not said else ""}
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            kept = {"answer": None, "error": type(e).__name__}
        if kept["answer"]:
            kept["not_right"] = faults(n, kept["answer"])
            no_v6.append(type(kept["answer"]["names"]) is dict and any("IPv6" not in k for k in kept["answer"]["names"].values()))
            clocks[n] = kept["answer"]["clock"] - (began + time.time()) / 2
            kept["its_clock_against_the_mac"] = round(clocks[n], 1)
        Path(a.out).expanduser().joinpath("look-%s.json" % n).write_text(json.dumps(kept, indent=1))
        good &= kept["answer"] is not None and not kept["not_right"]
        print("%s: %s" % (n, "NO ANSWER (%s)" % kept["error"].strip()[:200] if not kept["answer"] else "good, peak of memory %s MB" % kept["answer"]["memory_peak_mb"] if not kept["not_right"] else "NOT RIGHT: " + "; ".join(kept["not_right"])[:600]))
    if any(no_v6):
        print("For Claude: a private name has no IPv6 address")
    if clocks and max(clocks.values()) - min(clocks.values()) > 2:  # as far as the way there lets it be seen
        good = False
        print("NOT RIGHT: the clocks seem to be %.1f s apart" % (max(clocks.values()) - min(clocks.values())))
    print("GOOD" if good else "NOT GOOD: tell Claude")
    return not good


if __name__ == "__main__":
    sys.exit(main())
