"""CiteKit protocol 1 publisher. No dependencies beyond Python's standard library."""
import hashlib, json, re, uuid, zipfile
from pathlib import PurePosixPath
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from xml.etree import ElementTree as ET

FIELDS = {'cite': ('id','also'), 'note': ('text',), 'tooltip': ('term','definition'), 'term': ('slug',), 'refs': ('id',), 'footnotes': (), 'bibliography': (), 'glossary': ()}
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z')
COMMAND = re.compile(r'\$([A-Za-z][A-Za-z0-9_]*)(?=\()')
BRACKETS = re.compile(r'\[/?(?:cite|footnote|footnotes|bibliography|reference_set|tooltip|term|glossary)\b', re.I)
NS = {'office':'urn:oasis:names:tc:opendocument:xmlns:office:1.0','text':'urn:oasis:names:tc:opendocument:xmlns:text:1.0','table':'urn:oasis:names:tc:opendocument:xmlns:table:1.0','draw':'urn:oasis:names:tc:opendocument:xmlns:drawing:1.0','style':'urn:oasis:names:tc:opendocument:xmlns:style:1.0','fo':'urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0','xlink':'http://www.w3.org/1999/xlink','svg':'urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0','xml':'http://www.w3.org/XML/1998/namespace'}
def q(name):
    prefix, local = name.split(':'); return '{'+NS[prefix]+'}'+local

def command(name,args):
    name={'footnote':'note','reference_set':'refs'}.get(name,name)
    if name not in FIELDS or set(args)-set(FIELDS[name]) or any(k not in args for k in FIELDS[name] if k!='also'):
        raise ValueError('Invalid arguments for $'+name)
    for k,v in args.items():
        if not isinstance(v,str) or not v.strip() or len(v.encode())>4000 or re.search(r'[\x00-\x1f\[\]$]',v): raise ValueError('Unsafe or missing command value: '+k)
        if k in ('id','slug') and not ID.fullmatch(v): raise ValueError('Invalid identifier: '+v)
        if k=='also' and not all(ID.fullmatch(x.strip()) for x in v.split(',')): raise ValueError('Invalid additional reference ID.')
    if name=='tooltip' and any(c in args['definition'] for c in '\"\''): raise ValueError('Tooltip definitions cannot contain quotation marks.')
    return {'kind':'command','name':name,'args':dict(args)}

def notation(name,args):
    c=command(name,args); return '$'+c['name']+'('+', '.join(k+'='+json.dumps(v,ensure_ascii=False) for k,v in c['args'].items())+')'

def parse(text):
    """Return command spans; reject malformed commands rather than exporting them as prose."""
    if BRACKETS.search(text): raise ValueError('Use Publisher $commands instead of bracket shortcodes.')
    pos=0; out=[]
    while (m:=COMMAND.search(text,pos)):
        j=m.end()+1; args={}
        def ws():
            nonlocal j
            while j<len(text) and text[j].isspace(): j+=1
        ws()
        while j<len(text) and text[j]!=')':
            k=re.match(r'[A-Za-z][A-Za-z0-9_]*',text[j:])
            if not k: raise ValueError('Malformed $'+m[1])
            key=k[0]; j+=len(key); ws()
            if text[j:j+1]!='=': raise ValueError('Expected named argument.')
            j+=1; ws(); quote=text[j:j+1]; j+=1
            if quote not in ('"','“'): raise ValueError('Use quoted command arguments.')
            end='”' if quote=='“' else '"'; value=''
            while j<len(text) and text[j]!=end:
                c=text[j]; j+=1
                if c=='\\':
                    c=text[j:j+1]; j+=1
                    if c not in ('\\','"','“','”'): raise ValueError('Invalid command escape.')
                value+=c
            if j>=len(text) or key in args: raise ValueError('Unclosed or duplicate argument.')
            j+=1; args[key]=value; ws()
            if text[j:j+1]==',':
                j+=1; ws()
                if text[j:j+1]==')': raise ValueError('Unexpected trailing comma.')
            elif text[j:j+1]!=')' and not re.match(r'[A-Za-z][A-Za-z0-9_]*\s*=',text[j:]): raise ValueError('Expected closing parenthesis or another argument.')
        if text[j:j+1]!=')': raise ValueError('Unclosed command.')
        pos=j+1; out.append((m.start(),pos,command(m[1],args)))
    return out

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def destination(site,key):
    site=site.strip().rstrip('/'); key=key.strip()
    m=re.fullmatch(r'https://([A-Za-z0-9.-]+)(/[A-Za-z0-9._~/-]*)?',site)
    if not m or '.' not in m[1] or not m[1][-1].isalpha() or any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?',x) for x in m[1].split('.')) or re.search(r'\.(local|internal|localhost|test|invalid|onion|lan|home|example)$',m[1],re.I) or any(p in ('.','..') for p in (m[2] or '').split('/')):
        raise ValueError('Enter a public HTTPS WordPress site URL without credentials or query parameters.')
    if not re.fullmatch(r'ckp_[a-f0-9]{64}',key): raise ValueError('Enter a complete CiteKit publishing key (ckp_ + 64 hexadecimal characters).')
    return site,key

class Client:
    def __init__(self,site,key): self.site,self.key=destination(site,key); self.opener=build_opener(NoRedirect())
    def request(self,path,data=None,content_type='application/json',request_id=None):
        headers={'X-CiteKit-Publishing-Key':self.key,'Accept':'application/json','User-Agent':'CiteKit-LibreOffice/1.0.0'}
        if data is not None: headers['Content-Type']=content_type
        if request_id: headers['Idempotency-Key']=request_id
        req=Request(self.site+'/wp-json/citekit/v1/publications'+path,data=data,headers=headers,method='POST' if data is not None else 'GET')
        try:
            with self.opener.open(req,timeout=45) as response:
                raw=response.read(1024*1024+1)
                if len(raw)>1024*1024: raise ValueError('WordPress response too large.')
        except HTTPError as e:
            # Never disclose credentials or untrusted HTML in the dialog.
            msg=''
            try: msg=str(json.loads(e.read(8192)).get('message',''))[:300].replace(self.key,'[redacted]')
            except Exception: pass
            raise ValueError('WordPress returned HTTP '+str(e.code)+('. '+msg if msg else '')+'. Check destination before retrying.') from None
        except (URLError,TimeoutError,OSError): raise ValueError('WordPress connection interrupted. Check destination before retrying.') from None
        try: v=json.loads(raw)
        except Exception: raise ValueError('Invalid WordPress response. Check destination before retrying.') from None
        if not isinstance(v,dict): raise ValueError('Invalid WordPress response.')
        return v
    def types(self): return self.request('/types')
    def submit(self,payload,media,request_id):
        p=dict(payload); assets=[]; slot=0
        for id_,mime,data in media:
            start=slot
            for offset in range(0,len(data),262144):
                if slot>108: raise ValueError('Too many image chunks.')
                r=self.request('/media/'+str(slot),data[offset:offset+262144],'application/octet-stream',request_id)
                if r.get('ok') is not True or r.get('slot')!=slot: raise ValueError('Media upload not confirmed. Retry the same preview.')
                slot+=1
            assets.append(dict(id=id_,mime=mime,size=len(data),sha256=hashlib.sha256(data).hexdigest(),start=start,count=slot-start))
        p['assets']=assets
        raw=json.dumps(p,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
        if len(raw)>28*1024*1024: raise ValueError('Publication exceeds 28 MB.')
        r=self.request('',raw,request_id=request_id)
        if r.get('ok') is not True or type(r.get('post_id')) is not int or r['post_id']<=0 or r.get('status') not in ('draft','pending','publish'): raise ValueError('Publication not confirmed. Check WordPress before retrying.')
        return {'post_id':r['post_id'],'status':r['status'],'edit_url':self.site+'/wp-admin/post.php?post='+str(r['post_id'])+'&action=edit'}

def text_atom(text,fmt): return dict(kind='text',text=text,**{k:bool(fmt.get(k)) for k in ('bold','italic','underline','strike')},link=fmt.get('link',''))

class Exporter:
    def __init__(self,z,refs,managed,bib):
        self.z=z; self.refs=refs; self.managed=managed; self.bib=bib; self.used={}; self.media=[]; self.active=None; self.seen=set(); self.bibs=0; self.notes=0; self.footlists=0; self.destination_ids=False; self.styles={}; self.liststyles={}; self.listcount=0
        for path in ('styles.xml','content.xml'):
            root=self.xml(path)
            for s in root.iter(q('style:style')): self.styles[s.get(q('style:name'))]=s
            for s in root.iter(q('text:list-style')): self.liststyles[s.get(q('style:name'))]=s
            if path=='styles.xml':
                for name in ('style:header','style:footer','style:header-left','style:footer-left','style:header-first','style:footer-first'):
                    for el in root.iter(q(name)):
                        if ''.join(el.itertext()).strip() or list(el.iter(q('draw:frame'))): raise ValueError('Nonempty page headers or footers are unsupported.')
        self.root=root
    def xml(self,path):
        if self.z.getinfo(path).file_size>30*1024*1024: raise ValueError('ODT XML too large.')
        raw=self.z.read(path)
        if re.search(rb'<!\s*(DOCTYPE|ENTITY)',raw,re.I): raise ValueError('Unsafe XML.')
        return ET.fromstring(raw)
    def style(self,name,fmt,seen=()):
        if not name or name not in self.styles: return dict(fmt)
        if name in seen: raise ValueError('Circular document style.')
        s=self.styles[name]; result=self.style(s.get(q('style:parent-style-name')),fmt,seen+(name,)); p=s.find(q('style:text-properties'))
        if p is not None:
            for prop,key in [('fo:font-weight','bold'),('fo:font-style','italic'),('style:text-underline-style','underline'),('style:text-line-through-style','strike')]:
                v=p.get(q(prop))
                if v is not None: result[key]=v not in ('none','normal','400')
        return result
    def emit(self,a):
        if a['kind']=='command':
            name=a['name']; args=a['args']
            if name=='cite':
                for id_ in [args['id']]+([x.strip() for x in args['also'].split(',')] if 'also' in args else []):
                    r=self.refs.get(id_)
                    if not isinstance(r,dict) or r.get('id')!=id_ or not isinstance(r.get('title'),str) or not r['title'].strip() or not isinstance(r.get('type'),str) or not r['type']: raise ValueError('Missing or invalid reference: '+id_)
                    self.used[id_]=r
            elif name=='bibliography':
                self.bibs+=1
                if self.bibs>1: raise ValueError('Only one bibliography is allowed.')
            elif name=='footnotes': self.footlists+=1
            elif name in ('refs','term','glossary'): self.destination_ids=True
        return a
    def flush(self,runs,atoms):
        if not runs: return
        text=''.join(t for t,f in runs); spans=parse(text); offset=0; bounds=[]
        for t,f in runs: bounds.append((offset,offset+len(t),f)); offset+=len(t)
        def plain(a,b):
            for s,e,f in bounds:
                lo,hi=max(a,s),min(b,e)
                if lo<hi: atoms.append(text_atom(text[lo:hi],f))
        pos=0
        for a,b,cmd in spans:
            plain(pos,a)
            if any(f.get('link') and s<b and e>a for s,e,f in bounds): raise ValueError('Publishing commands cannot be inside hyperlinks.')
            atoms.append(self.emit(cmd)); pos=b
        plain(pos,len(text)); runs.clear()
    def image(self,node):
        if node.get(q('text:anchor-type')) not in ('as-char','char'): raise ValueError('Use inline (as-character) images before publishing.')
        images=node.findall(q('draw:image'))
        if len(images)!=1 or any(c.tag not in (q('draw:image'),q('svg:title'),q('svg:desc')) for c in node): raise ValueError('Unsupported frame or drawing.')
        path=images[0].get(q('xlink:href'),'')
        if path.startswith('./'):
            path=path[2:]
        if not path.startswith('Pictures/') or '..' in PurePosixPath(path).parts or path not in self.z.namelist(): raise ValueError('Embed images instead of linking them.')
        if self.z.getinfo(path).file_size>8*1024*1024: raise ValueError('Image exceeds 8 MB.')
        data=self.z.read(path); mime= 'image/png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if data.startswith(b'\xff\xd8') else 'image/gif' if data[:6] in (b'GIF87a',b'GIF89a') else 'image/webp' if data[:4]==b'RIFF' and data[8:12]==b'WEBP' else None
        if not mime or not data or len(self.media)>=30 or sum(len(x[2]) for x in self.media)+len(data)>20*1024*1024: raise ValueError('Unsupported image or image limit exceeded.')
        id_='image-'+str(len(self.media)+1); self.media.append((id_,mime,data)); alt=node.findtext(q('svg:desc')) or node.findtext(q('svg:title')) or ''
        if len(alt.encode())>4096: raise ValueError('Image description exceeds limit.')
        return dict(kind='image',id=id_,alt=alt)
    def paragraph(self,node):
        atoms=[]; runs=[]
        def add(t,f):
            if t and self.active is None: runs.append((t,f))
        def visit(el,fmt):
            tag=el.tag; fmt=self.style(el.get(q('text:style-name')),fmt)
            if tag in (q('text:bookmark-start'),q('text:bookmark-end'),q('text:bookmark')):
                name=el.get(q('text:name'))
                if name not in self.managed and name!=self.bib:
                    if name and name.startswith(('CiteKitCitation_','CiteKitBibliography_')): raise ValueError('Unknown CiteKit bookmark. Refresh the document.')
                    return
                self.flush(runs,atoms)
                if tag==q('text:bookmark-start'):
                    if self.active or name in self.seen: raise ValueError('Overlapping or duplicate managed range.')
                    self.active=name; self.seen.add(name)
                    atoms.append(self.emit(command('bibliography',{}) if name==self.bib else command('cite',{'id':self.managed[name]})))
                elif tag==q('text:bookmark-end'):
                    if self.active!=name: raise ValueError('Invalid managed range.')
                    self.active=None
                else: raise ValueError('Empty managed range. Refresh citations.')
                return
            if tag in (q('text:p'),q('text:h'),q('text:span'),q('text:a')):
                if tag==q('text:a'):
                    link=el.get(q('xlink:href'),'')
                    if not re.match(r'^(https?://|mailto:)',link,re.I) or re.search(r'[\x00-\x20\[\]$]',link) or len(link)>2048: raise ValueError('Unsupported hyperlink.')
                    fmt=dict(fmt,link=link)
                add(el.text,fmt)
                for child in el: visit(child,fmt); add(child.tail,fmt)
            elif tag==q('text:s'):
                n=int(el.get(q('text:c'),'1'))
                if not 1<=n<=100000: raise ValueError('Invalid whitespace.')
                add(' '*n,fmt)
            elif tag==q('text:tab'): add('\t',fmt)
            elif tag==q('text:line-break'): add('\n',fmt)
            elif self.active is not None: raise ValueError('Unsupported element inside managed citation or bibliography.')
            elif tag==q('draw:frame'): self.flush(runs,atoms); atoms.append(self.image(el))
            elif tag==q('text:note'):
                self.flush(runs,atoms); body=el.find(q('text:note-body'))
                if el.get(q('text:note-class'))!='footnote' or body is None or any(p.tag!=q('text:p') for p in body): raise ValueError('Only native text footnotes are supported.')
                paras=[self.paragraph(p) for p in body]
                if not any(a['kind']=='command' or a.get('text','').strip() for p in paras for a in p) or any(a['kind']!='text' and not(a['kind']=='command' and a['name']=='cite') for p in paras for a in p): raise ValueError('Unsupported or empty footnote.')
                atoms.append(dict(kind='footnote',paragraphs=paras)); self.notes+=1
            elif tag in (q('text:soft-page-break'),q('text:reference-mark'),q('text:reference-mark-start'),q('text:reference-mark-end')): return
            else: raise ValueError('Unsupported inline element: '+tag.split('}')[-1])
        visit(node,{}); self.flush(runs,atoms); return atoms
    def blocks(self,container,depth=0):
        if depth>3: raise ValueError('Unsupported table nesting.')
        out=[]
        for node in container:
            tag=node.tag
            if tag in (q('text:p'),q('text:h')):
                was_bib=bool(self.bib and self.active==self.bib); atoms=self.paragraph(node)
                if not atoms and was_bib: continue
                heading=int(node.get(q('text:outline-level'),'1')) if tag==q('text:h') else 0
                if not 0<=heading<=6: raise ValueError('Unsupported heading level.')
                out.append(dict(kind='paragraph',heading=heading,atoms=atoms))
            elif tag==q('text:list'):
                self.listcount+=1; listid=str(self.listcount); style=self.liststyles.get(node.get(q('text:style-name')))
                if style is None: raise ValueError('Cannot determine list type.')
                level=next((x for x in style if x.get(q('text:level'))=='1'),None)
                if level is None or level.tag not in (q('text:list-level-style-number'),q('text:list-level-style-bullet')): raise ValueError('Unsupported list type.')
                for item in node:
                    if item.tag!=q('text:list-item') or len(item)!=1 or item[0].tag!=q('text:p'): raise ValueError('Nested or multi-paragraph lists are unsupported.')
                    out.append(dict(kind='list_item',list_id=listid,ordered=level.tag==q('text:list-level-style-number'),atoms=self.paragraph(item[0])))
            elif tag==q('table:table'):
                rows=[]
                def row(r):
                    if r.tag!=q('table:table-row') or r.get(q('table:number-rows-repeated'),'1')!='1': raise ValueError('Unsupported repeated table row.')
                    cells=[]
                    for c in r:
                        if c.tag!=q('table:table-cell') or any(c.get(q('table:'+k),'1')!='1' for k in ('number-columns-spanned','number-rows-spanned','number-columns-repeated')): raise ValueError('Merged or repeated cells are unsupported.')
                        cells.append(self.blocks(c,depth+1))
                    if not cells or len(cells)>30 or (rows and len(cells)!=len(rows[0])): raise ValueError('Irregular table.')
                    rows.append(cells)
                for n in node:
                    if n.tag in (q('table:table-column'),q('table:table-columns')): continue
                    if n.tag==q('table:table-header-rows'):
                        for r in n: row(r)
                    else: row(n)
                if not rows or len(rows)>200: raise ValueError('Unsupported table size.')
                out.append(dict(kind='table',rows=rows))
            elif tag in (q('text:sequence-decls'),q('text:user-field-decls'),q('text:variable-decls'),q('text:tracked-changes')):
                if tag==q('text:tracked-changes') and len(node): raise ValueError('Accept or reject tracked changes first.')
            else: raise ValueError('Unsupported block: '+tag.split('}')[-1])
        return out
    def build(self,title,post_type,status,style):
        if not title.strip() or len(title)>300 or not re.fullmatch(r'[a-z0-9_-]{1,20}',post_type) or status not in ('draft','pending','publish'): raise ValueError('Invalid publication settings.')
        body=self.root.find('office:body/office:text',NS)
        if body is None: raise ValueError('Expected a Writer document.')
        blocks=self.blocks(body)
        if self.active or set(self.managed)|({self.bib} if self.bib else set()) != self.seen: raise ValueError('Missing or incomplete managed range. Refresh citations.')
        if self.notes and not self.footlists: blocks.append(dict(kind='paragraph',heading=0,atoms=[self.emit(command('footnotes',{}))]))
        if len(self.used)>500: raise ValueError('Maximum 500 cited references.')
        # Existing WordPress 4.7.1 accepts only this exact protocol client ID.
        def style_used(v):
            if isinstance(v,list): return any(style_used(x) for x in v)
            if isinstance(v,dict): return v.get('kind')=='command' and v.get('name') in ('cite','bibliography','refs') or any(style_used(x) for x in v.values())
            return False
        return dict(protocol=1,client='citekit-google-docs-v6',title=title.strip(),post_type=post_type,status=status,csl_style=style if style_used(blocks) else '',blocks=blocks,references=[self.used[k] for k in sorted(self.used)],assets=[])

def build(path,refs,managed,bib,title,post_type,status,style=''):
    with zipfile.ZipFile(path) as z:
        e=Exporter(z,refs,managed,bib); p=e.build(title,post_type,status,style)
        return p,e.media,e.destination_ids

def fingerprint(payload,media):
    return hashlib.sha256(json.dumps([payload,[(i,m,hashlib.sha256(d).hexdigest()) for i,m,d in media]],sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
