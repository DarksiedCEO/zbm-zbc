"""Fixed authenticated cold repair orchestration; no caller health/path inputs.

The coordinator constructs this adapter over its retained fixed roster. This
module is also the CLI command contract; secret custody remains parent stdin.
"""
import copy,time
import advice
from owner_wire import Refused,MEMBERS,lost,again
from repair_state import digest
from owner_wire import canonical
from given_up import FIRST

def until(status,began,end):
 """A person's command waits as long as the work itself may take."""
 w=status.get('under_way');return max(end,began+w['seconds']) if w else end
def owner_resolution(c,member,operation,command):
 v=c.status(member,operation);record=v['operations'].get(operation)
 if record is None:raise Refused('original owner incident missing')
 body={'member':member,'boot':c.doc['boots'][member],'run':c.doc['run'],'incident':operation,'incident_sha256':digest(record),'command':command}
 # Fixed identity is journaled by owner before dispatch. A lost submit response
 # may only poll the same incident; it cannot create another repair identity.
 try:c.clients[member].call('/repair',body)
 except Refused:pass
 from under_way import repair_step
 end=time.monotonic()+repair_step(command,c.doc['seals'][member])
 while time.monotonic()<end:
  out=again(lambda:c.clients[member].call('/repair-status',{'member':member,'boot':body['boot'],'incident':operation,'command':command}))
  if out.get('identity')!={'member':member,'run':body['run'],'operation':operation} or out.get('incident_sha256')!=body['incident_sha256']:raise Refused('repair original binding mismatch')
  p=out.get('repair')
  if p is not None:
   if p.get('boot')!=body['boot'] or p.get('command')!=command:raise Refused('repair boot/command mismatch')
   if p.get('phase')=='RESOLVED':
    result=p.get('result')
    if not isinstance(result,dict) or any(result.get(k)!=body[k] for k in ('member','boot','run')) or result.get('action')!=record['action']:raise Refused('repair completion binding')
    return result
   if p.get('phase')=='UNRESOLVED':raise Refused('repair remains unresolved')
  time.sleep(.05)
 raise Refused('repair completion unknown')

def operator_reopen(client):
 """One submit that names the last one it saw; then only reads. A lost answer never opens twice."""
 seen=again(lambda:client.call('/repair-status',{'command':'reopen'}))
 if seen['end_backup_first']:
  print(canonical({'comes_first':seen['end_backup_first']}).decode(),flush=True)
  raise Refused(FIRST)
 patience=10
 try:client.call('/repair',{'command':'reopen','after':seen['number']})
 except Refused as exc:
  if not lost(exc):raise
  patience=75 # it may begin only when the coordinator has ended a look
 began=time.monotonic();end=began+900;idle=0
 while time.monotonic()<end:
  try:v=client.call('/repair-status',{'command':'reopen'})
  except Refused:
   time.sleep(.2);continue
  end=until(v,began,end)
  if v['number']>seen['number'] and v['last']['phase']=='DONE' and not v['active']:return v['last'] # the gate opens after the record
  if v['number']>seen['number'] and v['last']['phase']=='VERIFIED':patience=300 # all are published; the next look of the coordinator asks them once more
  # Ended without DONE, or refused before anything was touched: the coordinator's log line has the word.
  idle=0 if v['active'] else idle+1
  if idle>patience:
   if v.get('older'):print(canonical(v['older']).decode(),flush=True)
   why=v['why'] or {'reason':'it stays shut','member':None};exc=Refused(why['reason']);exc.member=why['member'];raise exc
  time.sleep(.2)
 raise Refused('rearm status deadline; original intent retained; restore fallback required')

def operator_command(client,command,run=None):
 if command=='end-backup':
  from given_up import operator_end
  return operator_end(client,run)
 if command=='reopen':return operator_reopen(client)
 if command=='finish-repaired-run':
  from repaired_retirement import operator_finish
  return operator_finish(client)
 if command not in ('inspect','retry-upload','finish-cleanup','recover-catalog'):raise Refused('fixed command required')
 status=again(lambda:client.call('/repair-status',{'kind':'repair_inspect'}))
 if command=='inspect':return status
 body={'command':command,'run':status['run'],'incident_sha256':status['incident_sha256']}
 if command=='finish-cleanup' and status.get('repair')is not None:
  prior=status['repair'].get('request',{})
  if set(prior)!={'command','run','incident_sha256'} or prior['command']!=command or prior['run']!=status['run']:raise Refused('different retained cleanup command')
  body=copy.deepcopy(prior)
 try:client.call('/repair',body)
 except Refused as exc: # a lost answer is asked for below, never with a new identity
  if not lost(exc):raise
 began=time.monotonic();end=began+3600
 while time.monotonic()<end:
  status=again(lambda:client.call('/repair-status',{'kind':'repair_inspect'}));end=until(status,began,end);r=status.get('repair')
  if r and r.get('request')==body and r.get('phase')in ('RESOLVED','UNRESOLVED'):
   if r['phase']!='RESOLVED':raise Refused('repair unresolved')
   return status
  time.sleep(.2)
 raise Refused('repair status deadline; original intent retained')

def main():
 """Local operator command: token arrives through bounded stdin, never argv."""
 import sys
 from owner_wire import Client,decode,canonical
 if len(sys.argv)!=2:raise Refused('fixed command required')
 raw=sys.stdin.buffer.readline(1025)
 if len(raw)>1024:raise Refused('credential input bound')
 value=decode(raw)
 if set(value)!={'coord_token'}:raise Refused('fixed credential input')
 client=Client('coordinator','127.0.0.1',27002,value['coord_token'])
 print(canonical(operator_command(client,sys.argv[1])).decode())
if __name__=='__main__':
 try:main()
 except Exception as exc:
  import sys
  print('REPAIR_REFUSED: '+type(exc).__name__,file=sys.stderr);raise SystemExit(2)
