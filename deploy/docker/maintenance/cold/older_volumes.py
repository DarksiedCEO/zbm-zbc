"""A volume that lacks what the coordinator has seen on it, or that could not be compared, never opens by a reopening. There are two ways out: the right volumes back, or the ordinary recovery from the backup.

The coordinator keeps on its own volume how far the log of each of the five had come (condition.remember). That a service agrees with the Ledger proves only that these two are equally old. All of this is read only, and
before anybody is started: a service that starts writes on its own log and on the Ledger, and a sound one that has written on an older Ledger does not fit the right one any more.
If the coordinator's own volume is older too, it cannot know it; a person has to (advice.PUT_BACK)."""
import time
import advice,log_reconcile
from condition import ends
from leftover import there
from owner_wire import MEMBERS,Refused,again
SILENT=log_reconcile.UNREAD_NOW
UNREADABLE='what was seen on the volumes cannot be read; recover from the backup'
def ask(c,m,key,**question):
 """No answer, or one that says nothing: None. It is never taken for a good one."""
 try:return again(lambda:c.clients[m].call('/status',{'member':m,'boot':'discover',**question}),5).get(key)
 except Refused:return None
def lacking(c,states):
 """Asked anew each time, of those that are not open. -> (who lacks something, who could not be compared, of whom the memory says nothing)."""
 known,lost=ends(c.root);out=[];silent=[]
 for m in MEMBERS:
  if m not in known or states[m].get('phase')=='OPEN':continue
  end,sha,lines,at=known[m]
  for left in (2,1,0): # one read that failed says nothing: it is asked again for a moment
   said=ask(c,m,'compared',inspect='log',known=[end,sha])
   if not left or type(said)is not dict or type(said.get('reaches'))is bool:break
   time.sleep(1)
  if type(said)is not dict or type(said.get('reaches'))is not bool:silent.append(m)
  elif not said['reaches']:
   here=(said.get('here') or [0,None,0])[2] # as many lines are missing at least; a log that went another way may have as many as were seen, and nobody can say how many of them are the same
   out.append({'member':m,'missing_at_least':lines-here if lines>here else 'unknown','lines_seen':lines,'lines_here':here,'last_seen':time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime(at)),'at':at})
 return out,silent,[m for m in lost if states[m].get('phase')!='OPEN']
def agree(c,states):
 """Each service has the Ledger vouch for a line before it writes it. So in a sound state the Ledger never holds less than a service: if it does, its volume is an older one, also if this coordinator has never seen it. And a service
 that is not open, and holds less than the Ledger, would not start: by more than one line its volume is an older one; one line may also be a write that was cut off, which its own start settles if a person has set its variable (SEO
 alone). All of this is known before anybody is shut, so nobody is shut for it (item 71). The services are asked first: what is written meanwhile puts none ahead, and one that works is never called behind.
 -> {'ahead': who holds more than the Ledger, 'silent': who gave no answer, 'older': [(who, lines missing)], 'behind': who lacks one line and would not settle it}."""
 said={m:said_of(c,m) for m in MEMBERS if m!='ledger'};marks=ask(c,'ledger','anchors',inspect='agrees');out={'ahead':[],'silent':[],'older':[],'behind':[]}
 if type(marks)is not dict:out['silent']=['ledger'];return out
 for m,v in said.items():
  tip=v.get('tip');mark=marks.get(m) or [0,'']
  if not tip:out['silent'].append(m)
  elif tip!=mark and tip[0]>=mark[0]:out['ahead'].append(m)
  elif tip[0]<mark[0] and states[m].get('phase')!='OPEN':
   n=mark[0]-tip[0] # a list of more than one line needs its exact name, never only the wish to see it
   if n>1 and not states[m].get('names_a_list') or m=='seo' and not v.get('settles'):out['older'].append((m,n))
   elif not v.get('settles'):out['behind'].append(m)
 return out
def said_of(c,m):
 try:v=again(lambda:c.clients[m].call('/status',{'member':m,'boot':'discover','inspect':'agrees'}),5);return v if type(v)is dict else {}
 except Refused:return {}
def way_out(c,who):
 """Without a complete backup there is only one: what lies there. A recovery was from a complete one."""
 return (advice.OLDER if backed_up(c) else advice.NO_BACKUP_YET)%{'who':who.replace(',',', ')}
def way_lost(c,who):
 """Both copies of the memory are bad and something is shut: nobody can say of any volume that it is the right one, so none helps."""
 return advice.MEMORY_GONE if backed_up(c) else advice.NO_BACKUP_YET%{'who':who.replace(',',', ')}
def backed_up(c):return bool(c.doc.get('last_success')) or there(c.root/'recovery-service-result.json')
def shown(c):
 rows=getattr(c,'older',None);return {'volumes':rows,'what_to_do':way_out(c,','.join(r['member'] for r in rows))} if rows else None
def notices(rows):
 """For the mail: what was last seen, and when. It asks nothing."""
 return [{'word':'A_VOLUME_LACKS_WHAT_WAS_SEEN_ON_IT','member':r['member'],'what':None,'used':0 if r['missing_at_least']=='unknown' else r['missing_at_least'],'limit':r['at']} for r in rows]
