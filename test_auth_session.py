import sys, unittest, json, time, hashlib, hmac, subprocess, os
from unittest.mock import patch
from urllib.parse import urlencode
import auth
class TestSession(unittest.TestCase):
 def test_token_lifecycle(self):
  with patch('auth.time.time',return_value=1000):
   token=auth.issue_session(42,'test-token'); self.assertEqual(auth.validate_session(token['token'],'test-token')[0]['uid'],42)
  with patch('auth.time.time',return_value=2000):
   parsed,err=auth.validate_session(token['token'],'test-token'); self.assertIsNone(err); renewed=auth.issue_session(parsed['uid'],'test-token',parsed['deadline']);self.assertEqual(renewed['deadline'],token['deadline'])
  with patch('auth.time.time',return_value=2800): self.assertEqual(auth.validate_session(token['token'],'test-token')[1],'session_expired')
  self.assertEqual(auth.validate_session(token['token'],'wrong')[1],'auth_failed')
 def test_signed_dates(self):
  def signed(date):
   fields={'auth_date':str(date),'user':json.dumps({'id':42},separators=(',',':'))}; msg='\n'.join(k+'='+v for k,v in sorted(fields.items())); key=hmac.new(b'WebAppData',b'test-token',hashlib.sha256).digest();fields['hash']=hmac.new(key,msg.encode(),hashlib.sha256).hexdigest();return urlencode(fields)
  with patch('auth.time.time',return_value=5000):
   self.assertEqual(auth.validate_init_data(signed(5000),'test-token'),42);self.assertIsNone(auth.validate_init_data(signed(5061),'test-token'));self.assertIsNone(auth.validate_init_data(signed(1399),'test-token'))
 def test_tampering_and_absolute_deadline(self):
  with patch('auth.time.time',return_value=1000):
   first=auth.issue_session(7,'key',deadline=3000)
   payload,signature=first['token'].split('.')
   tampered=payload+'.'+('0' if signature[0]!='0' else '1')+signature[1:]
   self.assertEqual(auth.validate_session(tampered,'key')[1],'auth_failed')
  with patch('auth.time.time',return_value=2700):
   data,error=auth.validate_session(first['token'],'key');self.assertIsNone(error)
   renewed=auth.issue_session(data['uid'],'key',data['deadline']);self.assertEqual(renewed['exp'],3000)
  with patch('auth.time.time',return_value=3000):
   self.assertEqual(auth.validate_session(renewed['token'],'key')[1],'session_expired')
   self.assertIsNone(auth.issue_session(7,'key',3000))
 def test_restart_and_other_key(self):
  issued=auth.issue_session(321,'test-token')
  code="import auth,sys; p,e=auth.validate_session(sys.argv[1],sys.argv[2]); print(p['uid'] if p else e)"
  def run(key):
   return subprocess.check_output([sys.executable,'-c',code,issued['token'],key],text=True).strip()
  self.assertEqual(run('test-token'),'321')
  self.assertEqual(run('another-token'),'auth_failed')
 def test_api_uid_and_browser_fallback(self):
  with patch.dict(os.environ,{'BOT_TOKEN':'test-only-token','SKIP_TELEGRAM_AUTH':'0','ALLOW_BROWSER_AUTH':'0'}):
   import api
   with patch.object(api.config,'BOT_TOKEN','test-only-token'), patch.object(api.config,'SKIP_TELEGRAM_AUTH',False), patch.object(api.config,'ALLOW_BROWSER_AUTH',True):
    token=auth.issue_session(77,'test-only-token')['token']
    self.assertEqual(api._authenticate({'uid':999,'session_token':token}),77)
    self.assertEqual(api._authenticate({'uid':999}),999)
    self.assertIsNone(api._authenticate({'uid':999,'init_data':'invalid'}))
    self.assertIsNone(api._authenticate({'uid':999,'session_token':token+'x'}))
if __name__=='__main__':unittest.main()
