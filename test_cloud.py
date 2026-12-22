import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from io import BytesIO
import cloud_api as api
import cloud_sync as sync

W={'id':'6e4d986126404ea44785b4d8787de597','name':'Personal'}
R={'id':'r1','type':'journal','title':'Article','creators':[{'family':'Smith','given':'Jane','type':'person'},{'name':'Research Group','type':'organization'},{'family':'Editor','role':'editor'}],'issued':'2026-12-11','container':'Journal','pages':'10-12','doi':'10.1234/test'}
S={'schema_version':1,'workspace_id':W['id'],'revision':1,'updated_at':None,'references':{'r1':R},'sets':{'s1':{'id':'s1','name':'Reading','refs':['r1']}}}
D={'mode':'delta','revision':2,'references':{'r1':dict(R,title='Updated')},'sets':{},'deleted_references':[],'deleted_sets':[]}

class TestCloud(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.cache=Path(tmp.name)/'cloud'/'library.json'
        p=patch.object(sync,'CACHE',self.cache); p.start(); self.addCleanup(p.stop)
    def test_conversion(self):
        c=sync.to_csl(R)
        self.assertEqual(c['id'],'r1'); self.assertEqual(c['type'],'article-journal')
        self.assertEqual(c['issued'],{'date-parts':[[2026,12,11]]})
        self.assertEqual(c['author'],[{'family':'Smith','given':'Jane'},{'literal':'Research Group'}])
        self.assertEqual(c['editor'],[{'family':'Editor'}]); self.assertEqual(c['page'],'10-12')
        self.assertEqual(c['DOI'],'10.1234/test'); self.assertEqual(c['container-title'],'Journal')
    def test_missing_title(self):
        self.assertEqual(sync.to_csl({'id':'r','doi':'10.1/x'})['title'],'10.1/x')
    def test_connection_and_cache(self):
        client=Mock(); client.connection.return_value=W; client.library.return_value=S
        self.assertEqual(sync.connect(client),(W,S)); self.assertEqual(sync.read_cache()['library'],S)
        client.library.assert_called_once_with(W['id']); self.assertNotIn('token',self.cache.read_text())
        if __import__('os').name=='posix': self.assertEqual(self.cache.stat().st_mode & 0o777,0o600)
        sync.clear_cache(); self.assertIsNone(sync.read_cache())
    def test_sync_timestamp_and_legacy_cache(self):
        from datetime import datetime
        stamp=sync.write_cache(W,S)
        self.assertIsNotNone(datetime.fromisoformat(stamp).tzinfo)
        self.assertEqual(sync.read_cache()['last_synced_at'],stamp)
        raw=json.loads(self.cache.read_text()); del raw['last_synced_at']
        self.cache.write_text(json.dumps(raw))
        self.assertIsNone(sync.read_cache()['last_synced_at'])
        self.assertEqual(sync.read_cache()['library'],S)
    def test_delta(self):
        client=Mock(); client.connection.return_value=W; client.changes.return_value=D
        w,lib=sync.refresh(client,W,S)
        self.assertEqual(lib['revision'],2); self.assertEqual(lib['references']['r1']['title'],'Updated')
        self.assertEqual(S['references']['r1']['title'],'Article'); self.assertEqual(lib['sets'],S['sets'])
        client.changes.assert_called_once_with(W['id'],1)
    def test_delete_delta(self):
        d=dict(D,references={},sets={'s1':{'id':'s1','name':'Reading','refs':[]}},deleted_references=['r1'])
        self.assertEqual(sync.merge(S,d)['references'],{})
    def test_snapshot_fallback(self):
        snap=dict(S,mode='snapshot',revision=7); self.assertEqual(sync.merge(S,snap)['revision'],7)
    def test_empty_delta(self):
        d=dict(D,revision=1,references={}); self.assertEqual(sync.merge(S,d),S)
    def test_bad_delta_preserves_cache(self):
        sync.write_cache(W,S); client=Mock(); client.connection.return_value=W
        client.changes.return_value=dict(D,references={},deleted_references=['r1'])
        with self.assertRaises(api.CloudError): sync.refresh(client,W,S)
        self.assertEqual(sync.read_cache()['library'],S)
    def test_wrong_workspace(self):
        client=Mock(); client.connection.return_value={'id':'other','name':'Other'}
        with self.assertRaises(api.CloudError): sync.refresh(client,W,S)
        client.changes.assert_not_called()
    def test_token_scope(self):
        with self.assertRaises(api.CloudError): api.Client('cka_'+'a'*64)
        c=api.Client('ckw_'+'a'*64); c.get=Mock(return_value={'workspace':W,'scopes':['workspace:read']})
        with self.assertRaises(api.CloudError): c.connection()
        c.get.return_value['scopes']=list(api.REQUIRED); self.assertEqual(c.connection(),W)
    def test_workspace_id_not_token(self):
        self.assertTrue(api.valid_id(W['id']))
        with self.assertRaisesRegex(api.CloudError,'workspace ID, not an access key'): api.Client(W['id'])
    def test_no_redirect(self):
        self.assertIsNone(api.NoRedirect().redirect_request(None,None,302,'',{},'https://other.invalid'))
    def test_auth_error_sanitized(self):
        c=api.Client('ckw_'+'a'*64); c._opener=Mock(); c._opener.open.side_effect=HTTPError('https://api.citekit.com/v1/connection',401,'bad',{},BytesIO(b'secret'))
        with self.assertRaises(api.CloudError) as e: c.connection()
        self.assertEqual(e.exception.status,401); self.assertNotIn('secret',str(e.exception))
    def test_cache_stays_when_offline(self):
        sync.write_cache(W,S); client=Mock(); client.connection.side_effect=api.CloudError('offline')
        with self.assertRaises(api.CloudError): sync.refresh(client,W,S)
        self.assertEqual(sync.read_cache()['library'],S)

if __name__=='__main__': unittest.main()
