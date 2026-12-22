"""Read-only CiteKit cloud transport. No document text is transmitted."""
import json
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE = 'https://api.citekit.com/v1'
LIMIT = 5 * 1024 * 1024
ID = re.compile(r'[a-z0-9][a-z0-9._-]{0,35}\Z')
REQUIRED = {'workspace:read', 'references:read', 'sets:read'}

class CloudError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def valid_id(value):
    return isinstance(value, str) and bool(ID.fullmatch(value)) and value not in ('__proto__','constructor','prototype')

class Client:
    def __init__(self, token):
        if valid_id(token):
            raise CloudError('This is a workspace ID, not an access key. Paste the full ckw_ key (68 characters).')
        if not re.fullmatch(r'ckw_[0-9a-f]{64}', token):
            raise CloudError('Paste a valid ckw_ workspace access key (68 characters), not an account token.')
        self._token = token
        self._opener = build_opener(NoRedirect())

    def get(self, path):
        req = Request(BASE + path, headers={'Authorization':'Bearer '+self._token, 'Accept':'application/json', 'User-Agent':'CiteKit-Writer/0.4.5'})
        try:
            with self._opener.open(req, timeout=12) as response:
                data = response.read(LIMIT+1)
        except HTTPError as e:
            status = e.code
            e.close()
            raise CloudError({401:'Workspace key expired or revoked.',403:'Workspace key lacks read permissions.',404:'Workspace not available.',429:'Rate limit reached. Retry later.'}.get(status, 'Cloud request failed (HTTP %s).' % status), status) from None
        except (URLError, OSError, TimeoutError):
            raise CloudError('Cannot reach CiteKit Cloud. Check your connection.') from None
        if len(data)>LIMIT:
            raise CloudError('Cloud response exceeds supported size.')
        try:
            obj=json.loads(data)
        except (ValueError, UnicodeError):
            raise CloudError('Invalid cloud response.') from None
        if not isinstance(obj,dict):
            raise CloudError('Invalid cloud response.')
        return obj

    def connection(self):
        obj=self.get('/connection')
        w=obj.get('workspace'); scopes=obj.get('scopes')
        if not isinstance(w,dict) or not valid_id(w.get('id')) or not isinstance(w.get('name'),str) or not isinstance(scopes,list) or not all(isinstance(s,str) for s in scopes):
            raise CloudError('Invalid workspace response.')
        if not REQUIRED.issubset(scopes):
            raise CloudError('Key needs workspace:read, references:read and sets:read.')
        return {'id':w['id'],'name':w['name']}

    def library(self, wid):
        if not valid_id(wid): raise CloudError('Invalid workspace ID.')
        return self.get('/workspaces/'+wid+'/library')

    def changes(self, wid, revision):
        if not valid_id(wid) or type(revision) is not int or revision<0: raise CloudError('Invalid sync cursor.')
        return self.get('/workspaces/'+wid+'/sync/changes?since='+str(revision))
