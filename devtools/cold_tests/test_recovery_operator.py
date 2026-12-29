import _runtime_path
import contextlib,hashlib,io,json,re,unittest
import admin_entrypoint,last_good,supervisor_log
from unittest.mock import Mock
from owner_wire import NoAnswer,Refused,canonical
from b2_catalog import CATBASE
from recovery_operator import wait_result,request_from_text
AT=1793664000 # 2026-11-03
PLACE={'schema':'b2-catalog-locator-v1','set_id':'cold-'+'a'*32,'repository':CATBASE+'cold-'+'a'*32,**{k:'5'*64 for k in ('snapshot','catalog_sha256','members_sha256','seals_sha256')}}
class Operator(unittest.TestCase):
 def test_nonsecret_exact_request_only(self):
  run='cold-'+'a'*32;loc={'schema':'b2-catalog-locator-v1','set_id':run,'repository':CATBASE+run,**dict.fromkeys(('snapshot','catalog_sha256','members_sha256','seals_sha256'),'b'*64)}
  scope={'account':'acct_1','mode':'TEST','accepted':'none'}
  entry=last_good.entry(AT,loc);request={'kind':'recover','selection':entry,'scope':scope}
  takes={'kind':'recover','selection':{'locator':loc,'cutoff_utc':'2026-11-03T00:00:00Z'},'scope':scope}
  self.assertEqual(request_from_text(json.dumps(request),AT+3600),(takes,'This is the backup of 2026-11-03 00:00 UTC, 1 hours old. What was written since is not in it'))
  for field,value in (('kind is not recover, or something is in it that does not belong',dict(request,password='not-allowed')),('scope',dict(request,scope=dict(scope,mode='other'))),('scope',dict(request,scope=dict(scope,invoice='x'))),
    ('selection.cutoff_utc is missing',dict(request,selection={'check':entry['check'],'locator':loc})),('selection.check is missing',dict(request,selection=takes['selection'])),('selection.',dict(request,selection=[entry])),
    ('selection.locator.snapshot.',dict(request,selection=dict(entry,locator=dict(loc,snapshot='b'*63)))),('selection.locator.',dict(request,selection=dict(entry,locator=dict(loc,more=1)))),('selection.cutoff_utc.',dict(request,selection=dict(entry,cutoff_utc=AT))),
    ('selection.check does not fit',dict(request,selection=dict(entry,cutoff_utc='2099-01-01T00:00:00Z'))),('selection.check does not fit',dict(request,selection=dict(entry,locator=dict(loc,snapshot='b'*63+'c')))),
    ('scope is missing',{k:v for k,v in request.items() if k!='scope'}),('older names another',dict(request,older='cold-'+'c'*32)),('kind is not',dict(request,kind='other'))):
   self.refuses(json.dumps(value),field)
  for raw,says in (('x'*16385,'it is empty or too long'),('','it is empty'),(None,'it is empty'),('"selection":{}','it does not begin with'),(json.dumps(request)[:-1],'it breaks off'),('{"kind":'+'9'*5000+'}','it breaks off or is damaged'),('{"kind":'*2000,'it breaks off'),
    (json.dumps(request).replace('recover','recover\udcff'),'a character stands there'),(json.dumps(request).replace('acct_1','acct_1\x07'),'a character stands there'),('{"kind":"recover","kind":"recover"}','a name stands in it twice')):self.refuses(raw,says)
 def refuses(self,raw,says):
  """The person reads what is wrong, and the log has a word of its own. Nothing that was pasted is told: nobody knows what it was."""
  env={'BACKUP_LAUNCH_ENABLED':'1','BACKUP_COORD_TOKEN':'a'*64,**({} if raw is None else {'BACKUP_RECOVERY_REQUEST':raw})};out=io.StringIO()
  with contextlib.redirect_stdout(out):
   with self.assertRaises(Refused) as no:admin_entrypoint.main(env,['recover-trigger'])
   admin_entrypoint.say_refused(no.exception)
  first,log=out.getvalue().splitlines()
  self.assertRegex(first,'^By this request nothing is begun. BACKUP_RECOVERY_REQUEST, line [0-9]+: '+re.escape(says));self.assertIn('THE_RECOVERY_REQUEST_CANNOT_BE_READ',log);self.assertNotIn('not-allowed',out.getvalue())
 def test_as_a_person_really_has_it(self):
  """Item 114. The line of the mail, or an entry of a volume's file, on its way through a mail program, a reply and an editor."""
  scope='"scope":{"account":"acct_x","mode":"LIVE","accepted":"none"}}';full='{"kind":"recover","selection":'+canonical(last_good.entry(AT,PLACE)).decode()+','+scope
  want=request_from_text(full,AT)[0];wrap=lambda n,j:j.join(full[i:i+n] for i in range(0,len(full),n))
  forms={'wrapped':wrap(76,'\n'),'wrapped at 20, indented':wrap(20,'\r\n    '),'a reply':'> '+wrap(74,'\n> '),'a reply to a reply':'>> '+wrap(74,'\n>> '),'quoted-printable':wrap(75,'=\r\n'),'smart quotes':full.replace('"','\u201d'),'German quotes':full.replace('{"','{\u201e'),
   'no-break blanks':full.replace(',',',\u00a0').replace(':"',':\u00a0"'),'a link':full.replace('s3:https://','s3:<https://').replace('","schema','>","schema'),'pretty':json.dumps(json.loads(full),indent=2),'blanks around it':'\ufeff \n'+full+'\r\n\r\n'}
  for name,raw in forms.items():
   with self.subTest(name):self.assertNotEqual(raw,full);self.assertEqual(request_from_text(raw,AT)[0],want)
  lines=wrap(76,'\n').splitlines()
  for i in range(1+next(i for i,x in enumerate(lines) if '"scope' in x)): # a whole line is lost, or one character of it; of the account another one says so (recovery_controller.account)
   for raw in ('\n'.join(lines[:i]+lines[i+1:]),'\n'.join([*lines[:i],lines[i][:3]+lines[i][4:],*lines[i+1:]])):
    with self.subTest(i):
     with self.assertRaises(Refused) as no:request_from_text(raw,AT)
     self.assertIn('BACKUP_RECOVERY_REQUEST, line ',no.exception.says)
  with self.assertRaises(Refused) as no:request_from_text(json.dumps(json.loads(full),indent=1).replace('LIVE','LIFE'),AT)
  self.assertIn('line %d: scope.'%(1+next(i for i,x in enumerate(json.dumps(json.loads(full),indent=1).splitlines()) if '"scope"'in x)),no.exception.says)
 def test_how_old_it_is(self):
  """Item 115. Older than 48 hours, or of a time that has not come: only with one more word, which names exactly this backup."""
  v=json.dumps({'kind':'recover','selection':last_good.entry(AT,PLACE),'scope':{'account':'acct_x','mode':'LIVE','accepted':'none'}})
  for hours,old in ((0,False),(31,False),(48,False),(49,True),(900,True)):
   with self.subTest(hours):
    if not old:self.assertIn('2026-11-03 00:00 UTC, %d hours old. '%hours,request_from_text(v,AT+hours*3600)[1]);continue
    with self.assertRaises(Refused) as no:request_from_text(v,AT+hours*3600)
    self.assertEqual(supervisor_log.word(no.exception),'THE_BACKUP_IS_OLDER_THAN_TWO_DAYS_THE_LINE_BEFORE_SAYS_WHAT_TO_DO');self.assertIn('%d hours old'%hours,no.exception.says)
    more=re.search(',"older":"cold-[0-9a-f]{32}"',no.exception.says)[0] # as it says
    self.assertEqual(request_from_text(v[:-1]+more+'}',AT+hours*3600)[0],request_from_text(v,AT)[0])
  self.assertIn(' 0 hours old',request_from_text(v,AT-900)[1]) # two clocks are never quite the same
  with self.assertRaises(Refused) as no:request_from_text(v,AT-901) # item 119
  self.assertEqual(supervisor_log.word(no.exception),'THE_TIME_OF_THE_BACKUP_HAS_NOT_COME_THE_LINE_BEFORE_SAYS_WHAT_TO_DO')
  self.assertIn('Here it is 2026-11-02 23:44 UTC: compare',no.exception.says);self.assertNotIn('hours',no.exception.says)
  takes,about=request_from_text(v[:-1]+re.search(',"older":"cold-[0-9a-f]{32}"',no.exception.says)[0]+'}',AT-901)
  self.assertEqual((takes,'one of the two clocks is wrong'in about),(request_from_text(v,AT)[0],True))
 def test_a_lost_submit_is_the_very_same_once_more(self):
  request={'kind':'recover'};digest=hashlib.sha256(canonical(request)).hexdigest();client=Mock()
  client.call.side_effect=[NoAnswer('TimeoutError'),{'state':'RUNNING'},{'state':'RUNNING','request_sha256':digest,'why':None,'tries':1,'command':None},{'state':'OPEN','request_sha256':digest,'why':None,'tries':1,'command':None}]
  times=iter([0,1,2]);result=wait_result(client,request,clock=lambda:next(times),sleep=lambda _:None)
  self.assertEqual(result['state'],'OPEN');self.assertEqual([x.args[0] for x in client.call.call_args_list],['/submit','/submit','/status','/status'])
 def test_conflict_locked_or_unbound_cannot_succeed(self):
  req={'kind':'recover'};digest=hashlib.sha256(canonical(req)).hexdigest()
  for response in ({'state':'OPEN','request_sha256':'a'*64,'why':None,'tries':1,'command':None},{'state':'LOCKED','request_sha256':digest,'why':None,'tries':1,'command':None},{'state':'WAIT','request_sha256':None,'why':None,'tries':1,'command':None}):
   client=Mock();client.call.side_effect=[{},response]
   with self.assertRaises(Refused):wait_result(client,req,clock=lambda:0,sleep=lambda _:None)
 def test_whole_deadline(self):
  req={'kind':'recover'};client=Mock();times=iter([0,7201])
  with self.assertRaises(Refused):wait_result(client,req,clock=lambda:next(times),sleep=lambda _:None)
  self.assertEqual(client.call.call_count,1)
if __name__=='__main__':unittest.main()
