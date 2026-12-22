"""Native Writer dialogs for Publisher mode. Imported lazily by the existing handler."""
import os, tempfile, uuid
import uno
from com.sun.star.beans import PropertyValue
import publisher as pub

# Session only: no credential in ODT properties, disk, or log.
SESSION={}
# Retain uncertain requests across dialog reopen in this Writer process.
REQUESTS={}

class Dialog:
    def __init__(self,m):
        self.m=m; self.listeners=[]; self.alive=False; self.pending=False
    def model(self,title,w,h):
        self.model_obj=self.m.create('com.sun.star.awt.UnoControlDialogModel'); self.model_obj.Title=title; self.model_obj.Width=w; self.model_obj.Height=h
    def add(self,n,t,x,y,w,h,**props):
        # Avoid circular dependency on the UNO-registered handler module name.
        c=self.model_obj.createInstance('com.sun.star.awt.UnoControl'+t+'Model')
        for k,v in dict(Name=n,PositionX=x,PositionY=y,Width=w,Height=h,**props).items(): setattr(c,k,v)
        self.model_obj.insertByName(n,c); return c
    def label(self,n,text,x,y,w): self.add(n,'FixedText',x,y,w,12,Label=text)
    def edit(self,n,text,x,y,w,h=18,**kw): self.add(n,'Edit',x,y,w,h,Text=text,**kw)
    def button(self,n,text,x,y,w,**kw): self.add(n,'Button',x,y,w,19,Label=text,**kw)
    def listbox(self,n,items,x,y,w): self.add(n,'ListBox',x,y,w,18,Dropdown=True,StringItemList=tuple(items))
    def prepare(self):
        self.dialog=self.m.create('com.sun.star.awt.UnoControlDialog'); self.dialog.setModel(self.model_obj)
        p=self.m.dialog.getPeer() if hasattr(self.m,'dialog') else self.m.frame.getContainerWindow()
        self.dialog.createPeer(p.getToolkit(),p)
    def ctl(self,n): return self.dialog.getControl(n)
    def text(self,n): return self.ctl(n).getText()
    def status(self,msg): self.ctl('status').getModel().Label=str(msg)
    def enable(self,n,state): self.ctl(n).getModel().Enabled=bool(state)
    def bind(self,n,kind,fn):
        def safe():
            if self.pending: return
            try: fn()
            except Exception as e: self.status('Error: '+str(e))
        # Existing handler supplies listener class (not importable by name in UNO loader).
        l=self.m.publisher_listener(safe); self.listeners.append(l); getattr(self.ctl(n),'add'+kind+'Listener')(l)
    def execute(self):
        self.alive=True
        try: self.dialog.execute()
        finally:
            self.alive=False; self.dialog.dispose()

class CommandDialog(Dialog):
    names=list(pub.FIELDS)
    labels=('Citation ($cite)','Footnote ($note)','Tooltip ($tooltip)','Glossary term ($term)','Reference set ($refs)','Footnotes ($footnotes)','Bibliography ($bibliography)','Glossary ($glossary)')
    def show(self):
        self.ref=self.m.selected(); self.inserted=False
        # A direct menu launch has no selected grid row. Offer references here.
        self.ref_options=list({r['id']:r for r in list(self.m.used.values())+self.m.refs}.values())
        self.model('CiteKit — Publisher mode',340,237)
        self.label('heading','Insert publishing commands',9,8,322)
        self.label('ref_label','Reference (optional for non-citation commands)',9,23,322)
        self.listbox('ref',('Select a reference…',)+tuple(r['title']+' ['+r['id']+']' for r in self.ref_options),9,35,322)
        self.listbox('command',self.labels,9,63,322)
        self.label('label1','Reference ID',9,87,322); self.edit('arg1','',9,100,322)
        self.label('label2','Additional reference IDs (optional)',9,122,322); self.edit('arg2','',9,135,322)
        self.add('status','FixedText',9,161,322,37,Label='Commands are inserted as editable text for web publication.',MultiLine=True)
        self.button('insert','Insert command',9,208,102); self.button('publish','Publish to WordPress…',119,208,145); self.button('close','Close',273,208,58,PushButtonType=2)
        self.prepare(); self.ctl('command').selectItemPos(0,True)
        index=next((i+1 for i,r in enumerate(self.ref_options) if self.ref and r['id']==self.ref['id']),0)
        self.ctl('ref').selectItemPos(index,True); self.update()
        self.bind('ref','Item',self.change_ref); self.bind('command','Item',self.update); self.bind('insert','Action',self.insert); self.bind('publish','Action',self.publish)
        self.execute(); return self.inserted
    def change_ref(self):
        pos=self.ctl('ref').getSelectedItemPos()
        self.ref=self.ref_options[pos-1] if 1<=pos<=len(self.ref_options) else None
        if self.names[self.ctl('command').getSelectedItemPos()]=='cite':
            self.ctl('arg1').setText(self.ref['id'] if self.ref else '')
    def update(self):
        n=self.names[self.ctl('command').getSelectedItemPos()]; fields=pub.FIELDS[n]
        labels={'id':'Reference ID' if n=='cite' else 'Destination reference set ID','also':'Additional reference IDs (optional)','text':'Footnote text','term':'Tooltip term','definition':'Tooltip definition','slug':'Destination glossary slug'}
        for i in (0,1):
            field=fields[i] if i<len(fields) else None; self.ctl('label'+str(i+1)).getModel().Label=labels[field] if field else ''
            self.enable('arg'+str(i+1),bool(field)); self.ctl('arg'+str(i+1)).setText(self.ref['id'] if n=='cite' and i==0 and self.ref else '')
    def insert(self):
        name=self.names[self.ctl('command').getSelectedItemPos()]; args={k:self.text('arg'+str(i+1)).strip() for i,k in enumerate(pub.FIELDS[name])}; args={k:v for k,v in args.items() if k!='also' or v}
        text=pub.notation(name,args); m=self.m
        snapshots=m.read_prop('CiteKitPublisherReferencesV1',{}); refs={r['id']:r for r in m.refs}
        if name=='cite':
            for id_ in [args['id']]+([x.strip() for x in args['also'].split(',')] if 'also' in args else []):
                r=refs.get(id_) or m.used.get(id_) or snapshots.get(id_)
                if not r or not r.get('type'): raise ValueError('Reference not found: '+id_)
                if id_ in snapshots and snapshots[id_]!=r or id_ in m.used and m.used[id_]!=r: raise ValueError('Conflicting reference snapshot: '+id_)
                snapshots[id_]=r
        body=m.doc.getText(); point=body.createTextCursorByRange(m.doc.getCurrentController().getViewCursor().getEnd()); point.collapseToEnd()
        for a in [r[2] for r in m.records()]+([m.bibliography_anchor()] if m.bibliography_anchor() is not None else []):
            if m.compare(a.getStart(),point)<=0 and m.compare(point,a.getEnd())<=0: raise ValueError('Place the cursor outside managed citations and bibliography.')
        if name=='cite': m.write_prop('CiteKitPublisherReferencesV1',snapshots)
        point.setString(text); point.collapseToEnd(); m.doc.getCurrentController().getViewCursor().gotoRange(point,False)
        self.inserted=True; self.dialog.endExecute()
    def publish(self):
        PublishDialog(self.m).show()

class PublishDialog(Dialog):
    def show(self):
        self.review=None; self.types_data=None; self.request_id=None; self.closed=False
        m=self.m; title=m.doc.getDocumentProperties().Title or 'Untitled publication'
        self.model('CiteKit — Publish to WordPress',376,348)
        self.label('site_label','WordPress site URL',9,8,358); self.edit('site',SESSION.get('site',''),9,21,358)
        self.label('key_label','CiteKit publishing key (session only)',9,43,358); self.edit('key',SESSION.get('key',''),9,56,254,EchoChar=42); self.button('connect','Connect / check',270,56,97)
        self.label('title_label','Publication title',9,81,358); self.edit('title',title,9,94,358)
        self.label('type_label','Post type',9,117,150); self.listbox('type',('Post (post)','Page (page)'),9,130,172); self.label('status_label','Publication status',190,117,177); self.listbox('state',('Save as draft','Submit for review','Publish immediately'),190,130,177)
        self.label('style_label','Destination CSL style',9,154,358); self.listbox('style',('Site default',),9,167,358)
        self.button('preview','Preview publication',9,191,150); self.add('preview_text','Edit',9,216,358,61,Text='Connect to your WordPress site, then preview the publication.',ReadOnly=True,MultiLine=True,VScroll=True)
        self.add('ack','CheckBox',9,282,358,15,Label='I reviewed the content and authorize transfer to this site.',State=0)
        self.add('status','FixedText',9,301,358,18,Label='Nothing is published until you confirm submission.',MultiLine=True)
        self.button('submit','Submit to WordPress',9,324,133,Enabled=False); self.button('close','Close',309,324,58,PushButtonType=2)
        self.prepare(); self.types=['post','page']; self.styles=['']; self.ctl('type').selectItemPos(0,True); self.ctl('state').selectItemPos(0,True); self.ctl('style').selectItemPos(0,True)
        for n,k in [('site','Text'),('key','Text'),('title','Text'),('type','Item'),('state','Item'),('style','Item')]: self.bind(n,k,self.invalidate)
        self.bind('ack','Item',self.update_submit); self.bind('connect','Action',self.connect); self.bind('preview','Action',self.preview); self.bind('submit','Action',self.submit)
        self.execute()
    def invalidate(self):
        self.review=None; self.ctl('ack').setState(0); self.update_submit()
        self.ctl('preview_text').setText('Settings changed. Preview before submitting.')
    def update_submit(self): self.enable('submit',self.review is not None and self.ctl('ack').getState()==1 and not self.pending)
    def client(self): return pub.Client(self.text('site'),self.text('key'))
    def job(self,work,done):
        self.pending=True
        for n in ('site','key','connect','title','type','state','style','preview','ack','submit','close'): self.enable(n,False)
        def complete(value,error):
            if not self.alive: return
            self.pending=False
            for n in ('site','key','connect','title','type','state','style','preview','ack','close'): self.enable(n,True)
            try:
                if error: raise error
                done(value)
            except Exception as e: self.status('Error: '+str(e))
            finally: self.update_submit()
        try: self.m.publisher_job(work,complete)
        except Exception as e: complete(None,e)
    def connect(self):
        c=self.client(); self.invalidate(); self.status('Checking WordPress connection…')
        def done(v):
            raw=v.get('types')
            if not isinstance(raw,list) or not raw: raise ValueError('No authorized destination post types.')
            # WP types response uses {name,label} or {type,label}; see server contract.
            types=[]; labels=[]
            for x in raw:
                if isinstance(x,str): code=x; label=x
                elif isinstance(x,dict): code=x.get('slug') or x.get('name') or x.get('type') or x.get('value'); label=x.get('label') or code
                else: continue
                if isinstance(code,str) and __import__('re').fullmatch(r'[a-z0-9_-]{1,20}',code): types.append(code); labels.append(str(label)+' ('+code+')')
            if not types: raise ValueError('No authorized destination post types.')
            self.types=types; self.ctl('type').getModel().StringItemList=tuple(labels); self.ctl('type').selectItemPos(0,True)
            self.styles=['']; names=['Site default'+(' ('+v['default_style']+')' if isinstance(v.get('default_style'),str) else '')]
            for x in v.get('styles',[]):
                if isinstance(x,dict) and isinstance(x.get('value'),str) and x['value'] and x['value'] not in self.styles:
                    self.styles.append(x['value']); names.append(str(x.get('label') or x['value']))
            self.ctl('style').getModel().StringItemList=tuple(names); self.ctl('style').selectItemPos(0,True)
            self.types_data=(c.site,c.key,v); SESSION.update(site=c.site,key=c.key); self.status('Connected. Select settings and preview.')
        self.job(c.types,done)
    def build(self):
        m=self.m; c=self.client()
        if not self.types_data or self.types_data[:2]!=(c.site,c.key): raise ValueError('Connect to this destination first.')
        title=self.text('title'); type_=self.types[self.ctl('type').getSelectedItemPos()]; state=('draft','pending','publish')[self.ctl('state').getSelectedItemPos()]; style=self.styles[self.ctl('style').getSelectedItemPos()]
        if state=='publish' and any(isinstance(t,dict) and t.get('slug')==type_ and t.get('publish') is False for t in self.types_data[2].get('types',[])): raise ValueError('This publishing key does not permit immediate publication. Choose draft or review.')
        rows=m.records()
        if m.manual_overrides(rows): raise ValueError('Managed citations were manually edited. Resolve edits before publishing.')
        if m.bib_detached or (m.bib_name and m.bibliography_anchor() is None): raise ValueError('Managed bibliography was edited or detached. Resolve it before publication.')
        managed={name:id_ for name,id_,a in rows}
        refs={r['id']:r for r in m.refs}
        for source in (m.used,m.read_prop('CiteKitPublisherReferencesV1',{})):
            for id_,r in source.items():
                if id_ in refs and refs[id_]!=r: raise ValueError('Conflicting library and document snapshots: '+id_)
                refs[id_]=r
        # Save a temporary COPY using the ODT filter, never change original path or format.
        with tempfile.TemporaryDirectory(prefix='citekit-publish-') as d:
            path=os.path.join(d,'document.odt'); prop=PropertyValue(); prop.Name='FilterName'; prop.Value='writer8'; overwrite=PropertyValue(); overwrite.Name='Overwrite'; overwrite.Value=True
            m.doc.storeToURL(uno.systemPathToFileUrl(path),(prop,overwrite))
            p,media,dest_ids=pub.build(path,refs,managed,m.bib_name,title,type_,state,style)
        if media and not self.types_data[2].get('media_chunks'): raise ValueError('Destination does not support chunked image publishing.')
        def contains_note(v):
            if isinstance(v,list): return any(contains_note(x) for x in v)
            if isinstance(v,dict): return v.get('kind')=='footnote' or any(contains_note(x) for x in v.values())
            return False
        if contains_note(p['blocks']) and not self.types_data[2].get('native_footnotes'): raise ValueError('Destination does not support native footnotes.')
        return c,p,media,dest_ids
    def preview(self):
        c,p,media,dest_ids=self.build(); fp=pub.fingerprint(p,media); key=(c.site,c.key,fp)
        def preview_atoms(a):
            return ''.join(x['text'] if x['kind']=='text' else pub.notation(x['name'],x['args']) if x['kind']=='command' else '[Image: '+x.get('alt','')+']' if x['kind']=='image' else '[Footnote: '+ ' / '.join(preview_atoms(v) for v in x['paragraphs'])+']' for x in a)
        def preview_blocks(b):
            return '\n'.join('\n'.join(' | '.join(preview_blocks(cell) for cell in row) for row in x['rows']) if x['kind']=='table' else preview_atoms(x['atoms']) for x in b)
        self.review=(c.site,c.key,fp,REQUESTS.setdefault(key,str(uuid.uuid4())))
        self.ctl('preview_text').setText(f"{p['title']}\n{c.site} · {p['post_type']} · {p['status']}\n{len(p['references'])} references · {len(media)} images\n"+('Destination reference sets / glossary IDs must already exist.\n' if dest_ids else '')+'\n'+preview_blocks(p['blocks']))
        self.ctl('ack').setState(0); self.status('Review the preview and confirm transfer.'); self.update_submit()
    def submit(self):
        if not self.review or self.ctl('ack').getState()!=1: raise ValueError('Preview and confirm before submission.')
        c,p,media,dest_ids=self.build(); fp=pub.fingerprint(p,media)
        if self.review[:3]!=(c.site,c.key,fp): self.invalidate(); raise ValueError('Document or destination changed. Preview again.')
        rid=self.review[3]; self.status('Submitting to WordPress…')
        def done(r):
            self.review=None; self.ctl('ack').setState(0)
            self.ctl('preview_text').setText('Publication confirmed.\nStatus: '+r['status']+'\nPost ID: '+str(r['post_id'])+'\n'+r['edit_url']); self.status('Success. Publication confirmed by WordPress.')
        self.job(lambda:c.submit(p,media,rid),done)

class FootnoteDialog(Dialog):
    def show(self):
        self.inserted=False; self.model('CiteKit — Insert footnote',300,145)
        self.label('label','Footnote text',9,8,282); self.edit('note','',9,23,282,65,MultiLine=True,VScroll=True)
        self.add('status','FixedText',9,92,282,20,Label='Insert a native Writer footnote at the cursor.',MultiLine=True)
        self.button('insert','Insert footnote',9,117,110); self.button('close','Close',233,117,58,PushButtonType=2)
        self.prepare(); self.bind('insert','Action',self.insert); self.execute(); return self.inserted
    def insert(self):
        text=self.text('note').strip()
        if not text: raise ValueError('Enter footnote text.')
        m=self.m; body=m.doc.getText(); point=body.createTextCursorByRange(m.doc.getCurrentController().getViewCursor().getEnd()); point.collapseToEnd()
        for a in [r[2] for r in m.records()]+([m.bibliography_anchor()] if m.bibliography_anchor() is not None else []):
            if m.compare(a.getStart(),point)<=0 and m.compare(point,a.getEnd())<=0: raise ValueError('Place the cursor outside managed citations and bibliography.')
        note=m.doc.createInstance('com.sun.star.text.Footnote'); body.insertTextContent(point,note,False); note.setString(text); self.inserted=True; self.dialog.endExecute()


class GettingStartedDialog(Dialog):
    # Each topic describes the actual 1.0.0 controls; no network access needed.
    TOPICS = (
        ('1. Add or import references',
         'Open a portable reference library\n\n'
         '1. Export references as CiteKit portable JSON or CSL-JSON from your reference manager. A library can contain one reference or many.\n'
         '2. In Writer, select CiteKit > Document mode.\n'
         '3. Beside Library, click Manage..., then click Open library...\n'
         '4. Select the .json file and click Open. The references appear in the Title, Author and Year table.\n'
         '5. Use Search references to find a source by title, author or year. Select its row to view its details.\n\n'
         'Add a reference manually\n\n'
         'This version does not have an Add Reference form. Add the source in your external reference manager and export again, or edit the JSON file in a plain-text editor. For example, a one-reference CSL-JSON library is:\n\n'
         '[{"id":"smith-2024","type":"book","title":"Example book","author":[{"family":"Smith","given":"Jane"}],"issued":{"date-parts":[[2024]]}}]\n\n'
         'Save as a UTF-8 .json file. Use a unique, stable ID for each reference. For multiple references, put each record in the same JSON array, separated by commas. Reopen the file using Manage... > Open library...\n\n'
         'Important: opening a library replaces the active library, not merges it. CiteKit remembers the last opened file. Existing tracked citations retain their document snapshots. Local authoring does not require a CiteKit account.'),
        ('2. Insert a citation — Document mode',
         'Use Document mode for formatted citations in Writer, such as (Smith, 2024) or [1].\n\n'
         '1. Click in the document where the citation should appear. Place the cursor outside any existing CiteKit citation or bibliography.\n'
         '2. Select CiteKit > Document mode (or press Ctrl+Alt+R). Wait for the library and styles to load.\n'
         '3. Search for the reference, then select its row in the reference table.\n'
         '4. Select an installed style from the Citation style dropdown. If no style is installed, click Manage styles..., then Browse styles. Search for a style, select it, click Install / update, then Close. Alternatively, click Import CSL... and select a local .csl file. Back in Document mode, select the installed style. Online style retrieval requires internet access.\n'
         '5. Check Citation preview, then click Insert citation. The citation is inserted at the cursor and the dialog closes. Repeat these steps for each citation.\n\n'
         'How updates work\n\n'
         'CiteKit tracks inserted citations with Writer bookmarks and stores their reference metadata in the document. Save as ODT to retain this information. The preview estimates the next citation at the end of the sequence; actual numbering depends on its position in the document.\n'
         'After moving or deleting citations, reopen Document mode and click Refresh document. Selecting another citation style also updates tracked citations and a managed bibliography. Avoid manually changing generated citation text or bookmarks; custom edits can prevent automatic updates and publishing.\n\n'
         'For a native footnote, position the cursor, open Document mode, click Insert footnote..., enter the text and click Insert footnote.'),
        ('3. Insert a citation — Publisher mode',
         'Use Publisher mode when authoring for a WordPress site running CiteKit. It inserts editable commands rather than formatted citations in Writer.\n\n'
         '1. Open a reference library in Document mode first if you have not already done so.\n'
         '2. Place the cursor where the citation should appear.\n'
         '3. Select CiteKit > Publisher mode.\n'
         '4. Select a reference from the Reference dropdown, then select Citation ($cite) in the command dropdown. The Reference ID field is filled automatically.\n'
         '5. Optionally enter additional reference IDs, separated by commas, to cite several sources together. All IDs must exist in the library or document snapshots.\n'
         '6. Click Insert command. The dialog closes and a command such as $cite(id="smith-2024") appears in your document.\n\n'
         'The command remains visible as text in Writer. It is converted to an interactive citation by CiteKit when published to WordPress. No local CSL style is needed for Publisher commands.\n\n'
         'Other commands\n\n'
         'Select Footnote ($note), Tooltip ($tooltip), Glossary term ($term), Reference set ($refs), Footnotes ($footnotes), Bibliography ($bibliography) or Glossary ($glossary). Fill any enabled fields, then click Insert command. Glossary terms and reference sets must already exist on the destination WordPress site.\n\n'
         'Do not put commands inside tracked citations or the managed bibliography. You can also publish a document authored in Document mode; its tracked citations are converted automatically.'),
        ('4. Insert a bibliography',
         'Document mode: insert a formatted bibliography\n\n'
         '1. Insert at least one tracked citation for a managed bibliography.\n'
         '2. Select CiteKit > Document mode, then select the desired Citation style.\n'
         '3. Click Bibliography (or Insert / update bibliography).\n'
         '4. In References and mode, select Managed — cited references to generate a bibliography from citations actually used in the document.\n'
         '5. Click Insert / update. CiteKit places the managed bibliography at the end of the document. Refresh document and further citation insertions update it automatically.\n\n'
         'Static bibliography options\n\n'
         'Instead of Managed, select Static — entire library, Static — visible references, Static — selected reference or Static — cited references. Select End of document or Current cursor position under Placement, then click Insert / update. Static output is ordinary editable text and does not update or share numbering with tracked citations.\n'
         'If you manually edit a managed bibliography, CiteKit preserves the edits and pauses automatic updates. Remove the old text manually if unwanted, then use Create new bibliography to generate a new one.\n\n'
         'Publisher mode: insert a web bibliography\n\n'
         '1. Place the cursor where the bibliography should appear.\n'
         '2. Select CiteKit > Publisher mode, then select Bibliography ($bibliography).\n'
         '3. Click Insert command. Writer displays $bibliography(); WordPress generates the bibliography on publication.\n\n'
         'Use only one managed bibliography or $bibliography() command per publication. A managed Document mode bibliography is converted automatically; do not add another Publisher bibliography to it.'),
        ('5. Publish to WordPress',
         'Before you begin: install a compatible CiteKit Reference Manager 4.7.1 release on your WordPress site and generate a CiteKit publishing key in its publishing settings. Use an HTTPS site URL and a complete ckp_ publishing key, not a reference-transfer or cloud key.\n\n'
         '1. Finish the document and save it. In Writer, select CiteKit > Publish to WordPress.\n'
         '2. Enter WordPress site URL and CiteKit publishing key (session only), then click Connect / check. Wait for the connection to succeed.\n'
         '3. Enter Publication title. Select an authorized Post type, then select Publication status: Save as draft, Submit for review or Publish immediately. Start with Save as draft. Immediate publication requires permission from the destination key/account.\n'
         '4. Under Destination CSL style, select Site default or an available style from the site. This controls the web citation style, not the Writer style.\n'
         '5. Click Preview publication. Review the text, references, images, destination and status. The preview is a text representation, not the final web layout.\n'
         '6. Select I reviewed the content and authorize transfer to this site, then click Submit to WordPress.\n'
         '7. Wait for publication confirmation, including the post ID and edit URL. Open the URL in your browser, review the draft and check citations, bibliography, images and tables.\n\n'
         'Important details\n\n'
         'Publishing supports tracked Document mode citations and Publisher commands, supported headings, lists, tables, links, images and footnotes. Unsupported elements or conflicting reference snapshots may stop export. Resolve any warning before retrying. The original document is not converted in place. Changing the document or settings requires a new preview. If submission is uncertain, check WordPress before retrying to avoid duplicate posts. The key stays in the current Writer session; do not share it or include it in documents.'),
    )

    def show(self):
        self.model('CiteKit — Getting started',390,303)
        self.add('heading','FixedText',10,9,370,16,Label='Getting started with CiteKit',FontWeight=150.0,FontHeight=12.0)
        self.label('intro','Select an action below for step-by-step instructions.',10,28,370)
        self.listbox('topic',tuple(t[0] for t in self.TOPICS),10,43,370)
        self.add('topic_heading','FixedText',10,67,370,16,Label=self.TOPICS[0][0],FontWeight=150.0)
        self.edit('guide',self.TOPICS[0][1],10,86,370,181,ReadOnly=True,MultiLine=True,VScroll=True,Border=1)
        self.add('status','FixedText',10,279,130,12,Label='1 of '+str(len(self.TOPICS)))
        self.button('previous','Previous',162,274,67)
        self.button('next','Next',235,274,67)
        self.button('close','Close',322,274,58,PushButtonType=2)
        self.prepare(); self.ctl('topic').selectItemPos(0,True); self.update_topic()
        self.bind('topic','Item',self.update_topic)
        self.bind('previous','Action',lambda:self.step(-1))
        self.bind('next','Action',lambda:self.step(1))
        self.execute()

    def update_topic(self):
        pos=self.ctl('topic').getSelectedItemPos()
        if not 0<=pos<len(self.TOPICS): return
        title,body=self.TOPICS[pos]
        self.ctl('topic_heading').getModel().Label=title
        guide=self.ctl('guide'); guide.setText(body)
        # Reset the text view to the start of the newly selected topic.
        from com.sun.star.awt import Selection
        guide.setSelection(Selection(0,0))
        self.enable('previous',pos>0); self.enable('next',pos<len(self.TOPICS)-1)
        self.status(str(pos+1)+' of '+str(len(self.TOPICS)))

    def step(self,delta):
        pos=self.ctl('topic').getSelectedItemPos()+delta
        if 0<=pos<len(self.TOPICS):
            self.ctl('topic').selectItemPos(pos,True); self.update_topic()
