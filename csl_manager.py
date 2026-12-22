"""Local CSL store. No citation styles are shipped with the extension."""
import hashlib, json, os, re, tempfile
import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent / "pythonpath"))
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote
import xml.etree.ElementTree as ET

ROOT = Path(os.environ.get('XDG_DATA_HOME', str(Path.home()/'.local/share')))/'citekit'
NS = {'c':'http://purl.org/net/xbiblio/csl'}
RAW = 'https://raw.githubusercontent.com/citation-style-language/styles/master/'
INDEX = 'https://api.github.com/repos/citation-style-language/styles/git/trees/master?recursive=1'
LIMIT = 2*1024*1024
SLUG = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}$')

def atomic(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name); f.write(data)
    try: os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)

def fetch(url, limit=LIMIT):
    with urlopen(Request(url,headers={'User-Agent':'CiteKit-Writer/0.3.0','Accept':'application/json' if url==INDEX else '*/*'}),timeout=15) as r:
        data=r.read(limit+1)
    if len(data)>limit: raise ValueError('Download exceeds size limit')
    return data

def parse(data):
    if len(data)>LIMIT or re.search(rb'<!\s*(DOCTYPE|ENTITY)',data,re.I): raise ValueError('Unsafe or oversized CSL XML')
    root=ET.fromstring(data)
    if root.tag!='{'+NS['c']+'}style': raise ValueError('Expected a CSL style XML document')
    id_=root.findtext('c:info/c:id',namespaces=NS); title=root.findtext('c:info/c:title',namespaces=NS)
    if not id_ or not title: raise ValueError('CSL style must have a title and ID')
    parent=next((x.get('href') for x in root.findall('c:info/c:link',NS) if x.get('rel')=='independent-parent'),None)
    if not parent and root.find('c:citation',NS) is None: raise ValueError('Missing CSL citation definition')
    return {'id':id_,'title':title,'parent':parent,'class':root.get('class','in-text'),'locale':root.get('default-locale','en-US')}

def style_path(id_): return ROOT/'styles'/(hashlib.sha256(id_.encode()).hexdigest()+'.csl')
def installed():
    out=[]
    for p in (ROOT/'styles').glob('*.csl'):
        try: out.append(dict(parse(p.read_bytes()),path=p))
        except (ValueError,ET.ParseError,OSError): pass
    return sorted(out,key=lambda x:x['title'].casefold())

def catalog(refresh=False):
    p=ROOT/'cache/styles-index.json'
    if refresh or not p.exists():
        data=json.loads(fetch(INDEX,12*1024*1024))
        if data.get('truncated'): raise ValueError('Repository index truncated; use Import or exact style ID instead')
        names=sorted(x['path'][:-4] for x in data['tree'] if x['type']=='blob' and x['path'].endswith('.csl') and ('/' not in x['path'] or x['path'].startswith('dependent/')))
        atomic(p,json.dumps(names).encode())
    return json.loads(p.read_text())

def get_style(slug):
    if slug.startswith('dependent/'): prefix='dependent/'; slug=slug[10:]
    else: prefix=''
    if not SLUG.fullmatch(slug) or slug in ('.','..'): raise ValueError('Invalid style ID')
    return fetch(RAW+prefix+quote(slug)+'.csl')

def ensure_parent(meta,seen):
    parent=meta['parent']
    if not parent: return
    if parent in seen: raise ValueError('Circular CSL dependency')
    path=style_path(parent)
    if path.exists(): data=path.read_bytes()
    else:
        # Only retrieve dependencies from the official style repository.
        slug=parent.rstrip('/').rsplit('/',1)[-1]
        data=get_style(slug)
    pmeta=parse(data)
    if pmeta['id']!=parent and pmeta['id'].replace('https://','http://')!=parent.replace('https://','http://'): raise ValueError('Parent style ID mismatch')
    ensure_parent(pmeta,seen|{parent}); atomic(path,data)

def install(data):
    meta=parse(data); ensure_parent(meta,{meta['id']}); atomic(style_path(meta['id']),data); return meta

def download(slug): return install(get_style(slug))

def effective(id_):
    path=style_path(id_); meta=parse(path.read_bytes()); seen={id_}; locale=meta['locale']
    while meta['parent']:
        parent=meta['parent']
        if parent in seen: raise ValueError('Circular CSL dependency')
        seen.add(parent); path=style_path(parent); meta=parse(path.read_bytes())
    return path,locale,meta['class']

def remove(id_):
    if any(s['parent']==id_ for s in installed()): raise ValueError('Style is required by another installed style')
    style_path(id_).unlink()

def processor():
    try:
        from citeproc import CitationStylesStyle, CitationStylesBibliography, Citation, CitationItem, formatter
        from citeproc.source.json import CiteProcJSON
        from lxml import etree
    except ImportError as exc:
        raise RuntimeError('Bundled citeproc-py or lxml could not load: ' + str(exc)) from exc
    return CitationStylesStyle, CitationStylesBibliography, Citation, CitationItem, formatter, CiteProcJSON


def render(style_id, refs, order):
    """Render document-order citation instances using local citeproc-py."""
    order = list(order)
    if not order:
        return [], ''
    by_id = {}
    for ref in refs:
        key = ref.get('id')
        if not isinstance(key, str) or not key:
            raise ValueError('Reference must have a nonempty string ID')
        if key in by_id:
            raise ValueError('Duplicate reference ID: ' + key)
        by_id[key] = ref
    if any(key not in by_id for key in order):
        raise ValueError('Missing reference snapshot for a citation')
    path, locale, kind = effective(style_id)
    if kind == 'note':
        raise ValueError('Note styles are not supported in this release')
    Style, Bibliography, Citation, Item, formatter, Source = processor()
    keys = {k: 'ck' + hashlib.sha256(k.encode()).hexdigest() for k in dict.fromkeys(order)}
    data = [dict(by_id[k], id=v) for k, v in keys.items()]
    # Validate XML before passing it to the third-party parser.
    parse(path.read_bytes())
    style = Style(str(path), locale=locale, validate=False)
    bibliography = Bibliography(style, Source(data), formatter.plain)
    clusters = [Citation([Item(keys[k])]) for k in order]
    for cluster in clusters:
        bibliography.register(cluster)
    bibliography.sort()
    def missing(item):
        raise ValueError('Citation processor could not resolve: ' + str(item))
    citations = [str(bibliography.cite(cluster, missing)) for cluster in clusters]
    entries = [str(entry) for entry in bibliography.bibliography()]
    if any(not text.strip() for text in citations):
        raise ValueError('Empty citation output')
    return citations, '\n\n'.join(entries)
