"""Validated cloud snapshots, private local cache and canonical-to-CSL conversion."""
import copy
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from cloud_api import CloudError, valid_id, LIMIT

# One explicitly selected cached workspace, separate from portable library configuration.
CACHE = Path.home()/'.config'/'citekit-citeproc'/'cloud'/'library.json'
TYPES = {'web':'webpage','journal':'article-journal','book':'book','chapter':'chapter',
         'report':'report','news':'article-newspaper','thesis':'thesis','dataset':'dataset',
         'standard':'standard','video':'motion_picture','social':'post','wiki':'entry-encyclopedia',
         'code':'software','ai':'personal_communication','film':'motion_picture','tv':'broadcast',
         'podcast':'broadcast','music':'song','audiobook':'book'}
FIELDS = {'container':'container-title','publisher':'publisher','volume':'volume','issue':'issue',
          'pages':'page','doi':'DOI','isbn':'ISBN','issn':'ISSN','url':'URL','language':'language',
          'place':'publisher-place','edition':'edition','number':'number','genre':'genre','version':'version',
          'pmid':'PMID','pmcid':'PMCID'}

def date(value):
    if isinstance(value,str) and re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?',value):
        return {'date-parts':[[int(p) for p in value.split('-')]]}
    return None

def to_csl(ref):
    # Preserve the stable cloud ID. Do not copy private notes or document text.
    out={'id':ref['id'],'type':TYPES.get(ref.get('type'),'webpage'),
         'title':ref.get('title') or ref.get('url') or ref.get('doi') or ref.get('isbn') or ref.get('pmid') or ref['id']}
    for src,dst in FIELDS.items():
        if ref.get(src): out[dst]=ref[src]
    for key in ('issued','accessed'):
        value=date(ref.get(key))
        if value: out[key]=value
    for creator in ref.get('creators',[]):
        role=creator.get('role','author') or 'author'
        if role not in ('author','editor','translator'): continue
        if creator.get('type')=='organization' or not creator.get('family'):
            name={'literal':creator.get('name') or creator.get('family')}
        else:
            name={k:creator[k] for k in ('family','given','suffix') if creator.get(k)}
        out.setdefault(role,[]).append(name)
    return out

def validate(obj,wid):
    if not isinstance(obj,dict) or obj.get('schema_version')!=1 or obj.get('workspace_id')!=wid or not valid_id(wid) or type(obj.get('revision')) is not int or obj['revision']<0:
        raise CloudError('Invalid cloud library snapshot.')
    refs,sets=obj.get('references'),obj.get('sets')
    if not isinstance(refs,dict) or not isinstance(sets,dict): raise CloudError('Invalid library records.')
    for rid,r in refs.items():
        if not valid_id(rid) or not isinstance(r,dict) or r.get('id')!=rid: raise CloudError('Invalid reference ID.')
        if any(k in r and not isinstance(r[k],str) for k in set(FIELDS)|{'title','type','issued','accessed'}): raise CloudError('Invalid reference metadata.')
        creators=r.get('creators',[])
        if not isinstance(creators,list) or any(not isinstance(c,dict) or not all(isinstance(v,str) for v in c.values()) or not (c.get('name') or c.get('family')) for c in creators): raise CloudError('Invalid creators.')
    for sid,s in sets.items():
        if not valid_id(sid) or not isinstance(s,dict) or s.get('id')!=sid or not isinstance(s.get('name'),str) or not isinstance(s.get('refs'),list) or any(not isinstance(r,str) or r not in refs for r in s['refs']): raise CloudError('Invalid reference set.')
    return {k:copy.deepcopy(obj.get(k)) for k in ('schema_version','workspace_id','revision','updated_at','references','sets')}

def merge(base,delta):
    wid=base['workspace_id']
    if delta.get('mode')=='snapshot':
        result=validate(delta,wid)
        if result['revision']<base['revision']: raise CloudError('Cloud revision moved backwards.')
        return result
    if delta.get('mode')!='delta' or type(delta.get('revision')) is not int or delta['revision']<base['revision']:
        raise CloudError('Invalid cloud delta.')
    result=copy.deepcopy(base)
    for field,deleted in [('references','deleted_references'),('sets','deleted_sets')]:
        records=delta.get(field); removals=delta.get(deleted)
        if not isinstance(records,dict) or not isinstance(removals,list) or any(not valid_id(k) for k in removals): raise CloudError('Invalid cloud changes.')
        for k in removals: result[field].pop(k,None)
        result[field].update(records)
    result['revision']=delta['revision']
    return validate(result,wid)

def write_cache(workspace,library,path=None):
    path=Path(path or CACHE)
    stamp=datetime.now(timezone.utc).isoformat()
    obj={'workspace':workspace,'library':validate(library,workspace['id']),'last_synced_at':stamp}
    data=json.dumps(obj,ensure_ascii=False).encode('utf-8')
    if len(data)>LIMIT: raise CloudError('Cache exceeds supported size.')
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,tmp=tempfile.mkstemp(dir=str(path.parent))
    try:
        with os.fdopen(fd,'wb') as f: f.write(data)
        os.replace(tmp,str(path))
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    return stamp

def read_cache(path=None):
    path=Path(path or CACHE)
    if not path.exists(): return None
    with path.open('rb') as f: data=f.read(LIMIT+1)
    if len(data)>LIMIT: raise CloudError('Cache exceeds supported size.')
    try:
        obj=json.loads(data); w=obj['workspace']
        if not isinstance(w['name'],str): raise ValueError()
        return {'workspace':{'id':w['id'],'name':w['name']},'library':validate(obj['library'],w['id']),'last_synced_at':obj.get('last_synced_at')}
    except (ValueError,TypeError,KeyError): raise CloudError('Invalid local cloud cache.') from None

def clear_cache(path=None):
    Path(path or CACHE).unlink(missing_ok=True)

def connect(client):
    w=client.connection(); lib=validate(client.library(w['id']),w['id'])
    write_cache(w,lib)
    return w,lib

def refresh(client,workspace,library):
    w=client.connection()
    if w['id']!=workspace['id']: raise CloudError('Key belongs to a different workspace. Reconnect.')
    lib=merge(library,client.changes(w['id'],library['revision']))
    write_cache(w,lib)
    return w,lib
