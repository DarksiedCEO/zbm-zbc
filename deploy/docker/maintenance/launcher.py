"""Explicit enabled cold owner; disabled entrypoint remains unchanged."""
import os,sys,signal
sys.path.insert(0,'/opt/zbm-maintenance')
from cold_config import config,prerequisites

def main():
 if os.getuid()!=0:raise ValueError('root opt-in required')
 cfg=config(dict(os.environ),sys.argv[1:])
 sys.path.insert(0,'/opt/zbm-maintenance/cold')
 from capacity_policy import initialize
 initialize(dict(os.environ),required=True)
 if cfg['recovery']:
  from recovery_owner_boot import run,over
  from volume_layout import member_root
  if not over(member_root(cfg['member'],cfg['app_env']),cfg['member']):return run(cfg)
 else:
  from restore_files import unfinished
  from volume_layout import member_root
  if unfinished(member_root(cfg['member'],cfg['app_env'])):raise ValueError('a restore was cut off on this volume: BACKUP_RECOVERY_MODE=1, then recover-trigger')
 cfg.pop('recovery')
 prerequisites(cfg)
 from owner import Owner
 from owner_wire import Server
 owner=Owner(cfg);server=Server(('::',27002),owner.token,owner.dispatch)
 def stop(*_):raise KeyboardInterrupt
 signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
 try:server.serve_forever(poll_interval=.1)
 finally:server.server_close();owner.cleanup()
 return 0
if __name__=='__main__':
 try:raise SystemExit(main())
 except Exception as exc:
  try:
   if '/opt/zbm-maintenance/cold' not in sys.path:sys.path.insert(0,'/opt/zbm-maintenance/cold')
   from supervisor_log import refused
   member=os.environ.get('BACKUP_MEMBER');refused('owner',exc,member=member if member in ('ledger','finance','legal','compliance','seo') else None)
  except Exception:pass
  print('maintenance launcher: cold owner refused',file=sys.stderr);raise SystemExit(1)
