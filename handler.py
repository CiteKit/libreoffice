import json
import os
import uuid
import sys
import threading
from datetime import datetime, timezone
from functools import cmp_to_key
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "pythonpath"))
import csl_manager as csl
import cloud_api
import cloud_sync

# Credentials are retained only in this Writer process, never in a document or cache.
CLOUD_SESSION = {}
_MANAGER_ACTIVE = False
import uno
import unohelper
from com.sun.star.frame import XDispatchProvider, XDispatch
from com.sun.star.lang import XInitialization
from com.sun.star.awt import XActionListener, XItemListener, XTextListener, XCallback
from com.sun.star.awt.grid import XGridSelectionListener
from com.sun.star.ui.dialogs import TemplateDescription

VERSION = '1.0.0'
IMPL = 'com.citekit.citeproc.Handler'
SERVICES = ('com.sun.star.frame.ProtocolHandler',)
MENU_COMMANDS = ('citekit-citeproc:manager', 'citekit-citeproc:publisher',
                 'citekit-citeproc:publish', 'citekit-citeproc:getting-started')

def load_library(path):
    if os.path.getsize(path) > 10*1024*1024:
        raise ValueError('Library exceeds 10 MB prototype limit.')
    with open(path, encoding='utf-8-sig') as f:
        data = json.load(f)
    if isinstance(data, list):
        name, refs = os.path.basename(path), data
    elif isinstance(data, dict) and data.get('schema_version') == 1:
        name, refs = data.get('name', os.path.basename(path)), data.get('references')
    else:
        raise ValueError('Expected a CSL-JSON array or CiteKit library schema version 1.')
    if not isinstance(refs, list):
        raise ValueError('References must be an array.')
    seen = set()
    for r in refs:
        if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not r['id'].strip() or not isinstance(r.get('title'), str) or not r['title'].strip():
            raise ValueError('Each reference needs a non-empty string id and title.')
        if r['id'] in seen:
            raise ValueError('Duplicate reference ID: '+r['id'])
        seen.add(r['id'])
        if not isinstance(r.get('author', []), list) or any(not isinstance(a, dict) for a in r.get('author', [])):
            raise ValueError('Invalid author list for '+r['id'])
    return str(name), refs

def year(r):
    try:
        return str(r['issued']['date-parts'][0][0])
    except (KeyError, IndexError, TypeError):
        return 'n.d.'

def authors(r):
    return [str(a.get('literal') or a.get('family') or a.get('given') or 'Unknown') for a in r.get('author', [])]

def citation(r):
    a = authors(r)
    label = (a[0]+' et al.') if len(a)>2 else ' & '.join(a) if a else r['title']
    return '('+label+', '+year(r)+')'

def bibliography_entry(r):
    names=[]
    for a in r.get('author', []):
        if a.get('literal'):
            names.append(str(a['literal']))
        else:
            given=' '.join(p[0]+'.' for p in str(a.get('given','')).split() if p)
            names.append(str(a.get('family',''))+(', '+given if given else ''))
    name=', '.join(names[:-1])+', & '+names[-1] if len(names)>2 else ' & '.join(names)
    title=r['title']
    base=(name.rstrip('.')+'. ' if name else '')+'('+year(r)+'). '+title.rstrip('.')+'.'
    for k in ('container-title','publisher'):
        if r.get(k): base+=' '+str(r[k]).rstrip('.')+'.'
    if r.get('DOI'): base+=' https://doi.org/'+str(r['DOI'])
    elif r.get('URL'): base+=' '+str(r['URL'])
    return base

# Native controls inherit the host theme, including high-contrast settings.
def add_control(model,name,service,x,y,w,h,**props):
    c=model.createInstance('com.sun.star.awt.UnoControl'+service+'Model')
    for k,v in dict(Name=name,PositionX=x,PositionY=y,Width=w,Height=h,**props).items():
        setattr(c,k,v)
    model.insertByName(name,c)
    return c


def brand_header(model,title,width):
    # Subdialogs retain their layout but no longer force background or text colours.
    c=add_control(model,'brand','FixedText',8,7,width-16,22,Label=title)
    c.FontWeight=150.0


def section(model,name,label,x,y,w):
    return add_control(model,name,'FixedText',x,y,w,11,Label=label)


# Compact, fixed-size native dialog. Connection management is a separate modal.
def manager_model(m,library_name):
    m.Title='CiteKit — Document mode'; m.Width=366; m.Height=347
    section(m,'librarylabel','Library',9,12,36)
    add_control(m,'library','ListBox',48,8,243,18,Dropdown=True,TabIndex=0,HelpText='Current portable reference library.')
    add_control(m,'sync','Button',232,8,59,18,Label='Sync now',Enabled=False,TabIndex=1,HelpText='Pull cloud changes. Existing document citations are not modified.')
    add_control(m,'library_button','Button',296,8,61,18,Label='Manage...',TabIndex=2)
    add_control(m,'connection_state','FixedText',48,30,235,12,Label='Local storage · Offline available')
    add_control(m,'revision','FixedText',285,30,72,12,Label='',Align=2)
    add_control(m,'line1','FixedLine',9,44,348,2)
    section(m,'searchlabel','Search references',9,51,211)
    section(m,'setlabel','Reference set',233,51,124)
    add_control(m,'search','Edit',9,64,216,17,Text='',TabIndex=3,HelpText='Search by reference title, author or year.')
    add_control(m,'sets','ListBox',233,64,124,17,Dropdown=True,Enabled=False,TabIndex=4)
    grid=m.createInstance('com.sun.star.awt.grid.UnoControlGridModel')
    for k,v in dict(Name='refs',PositionX=9,PositionY=86,Width=348,Height=115,
                    ShowColumnHeader=True,ShowRowHeader=False,Border=1,TabIndex=5,
                    SelectionModel=uno.Enum('com.sun.star.view.SelectionType','SINGLE')).items():
        setattr(grid,k,v)
    grid.RowHeight=17; grid.ColumnHeaderHeight=15
    # An empty (not void) color sequence uses the native field color for every row.
    grid.RowBackgroundColors=()
    columns=grid.ColumnModel
    for i,(title,width,flex) in enumerate((('Title',214,True),('Author',87,False),('Year',40,False))):
        col=columns.createColumn(); col.Title=title; col.DataColumnIndex=i
        col.ColumnWidth=width; col.MinWidth=24; col.Resizeable=True
        col.Flexibility=1 if flex else 0; columns.addColumn(col)
    m.insertByName('refs',grid)
    add_control(m,'count','FixedText',9,205,240,11,Label='0 references')
    add_control(m,'selection','FixedText',252,205,105,11,Label='No selection',Align=2)
    add_control(m,'ref_title','FixedText',9,220,348,18,Label='No reference selected',MultiLine=True,FontWeight=150.0)
    add_control(m,'ref_meta','FixedText',9,239,348,12,Label='')
    add_control(m,'line2','FixedLine',9,253,348,2)
    section(m,'stylelabel','Citation style',9,263,65)
    add_control(m,'styles','ListBox',76,259,195,18,Dropdown=True,TabIndex=6)
    add_control(m,'manage','Button',276,259,81,18,Label='Manage styles...',TabIndex=7)
    section(m,'previewlabel','Citation preview',9,283,348)
    add_control(m,'preview','Edit',9,295,348,25,Text='Select a reference and a citation style.',ReadOnly=True,MultiLine=True,Border=1,FontHeight=12.0,FontName='Liberation Serif',TabIndex=8,HelpText='Preview estimates the citation at the end of the sequence; insertion uses the actual cursor position.')
    add_control(m,'bib','Button',145,326,79,19,Label='Bibliography',TabIndex=9,HelpText='Insert or update the bibliography.')
    add_control(m,'insert','Button',229,326,80,19,Label='Insert citation',Enabled=False,FontWeight=150.0,TabIndex=10)
    add_control(m,'close','Button',314,326,43,19,Label='Close',PushButtonType=2,TabIndex=11)
    add_control(m,'line3','FixedLine',9,350,348,2)
    add_control(m,'status','FixedText',9,355,275,20,Label='Local library · No account required',MultiLine=True)
    add_control(m,'shortcut','FixedText',290,355,67,12,Label='Ctrl+Alt+R',Align=2,HelpText='Tip: Use Ctrl+Alt+R to launch the Reference Manager.')
    add_control(m,'publisher','Button',9,382,106,20,Label='Publisher mode…')
    add_control(m,'publish','Button',119,382,118,20,Label='Publish to WordPress…')
    add_control(m,'footnote','Button',241,382,116,20,Label='Insert footnote…')
    add_control(m,'refresh_doc','Button',9,326,131,19,Label='Refresh document')
    m.Height=409
    return m


def reference_row(ref):
    names=authors(ref)
    author=names[0]+(' et al.' if len(names)>1 else '') if names else '—'
    return (' '.join(ref['title'].split()),' '.join(author.split()),year(ref))


class GridListener(unohelper.Base, XGridSelectionListener):
    def __init__(self,callback): self.callback=callback
    def selectionChanged(self,event): self.callback()
    def disposing(self,event): pass

class Listener(unohelper.Base, XActionListener, XItemListener, XTextListener):
    def __init__(self, callback): self.callback=callback
    def actionPerformed(self, event): self.callback()
    def itemStateChanged(self, event): self.callback()
    def textChanged(self, event): self.callback()
    def disposing(self, event): pass

class UICompletion(unohelper.Base, XCallback):
    def __init__(self, fn): self.fn=fn
    def notify(self, data):
        fn=self.fn; self.fn=None
        if fn: fn()

def cloud_job(ctx, work, done):
    """Network only on worker; all UI and document operations on UNO event loop."""
    dispatcher=ctx.ServiceManager.createInstanceWithContext('com.sun.star.awt.AsyncCallback',ctx)
    if dispatcher is None: raise RuntimeError('Async callbacks unavailable in this Writer version.')
    def run():
        try: result,error=work(),None
        except Exception as exc: result,error=None,exc
        callback=UICompletion(lambda: done(result,error))
        dispatcher.addCallback(callback,None)
    threading.Thread(target=run,daemon=True).start()

class Handler(unohelper.Base, XInitialization, XDispatchProvider, XDispatch):
    def __init__(self, ctx):
        self.ctx=ctx; self.sm=ctx.ServiceManager; self.frame=None
    def initialize(self, args):
        self.frame=args[0] if args else None
    def queryDispatch(self, url, target, flags):
        return self if url.Complete in MENU_COMMANDS else None
    def queryDispatches(self, requests):
        return tuple(self.queryDispatch(r.FeatureURL,r.FrameName,r.SearchFlags) for r in requests)
    def addStatusListener(self, listener, url):
        from com.sun.star.frame import FeatureStateEvent
        e=FeatureStateEvent(); e.Source=self; e.FeatureURL=url; e.IsEnabled=True; e.Requery=False
        listener.statusChanged(e)
    def removeStatusListener(self, listener, url): pass
    def dispatch(self, url, args):
        global _MANAGER_ACTIVE
        command=url.Complete
        if command not in MENU_COMMANDS or _MANAGER_ACTIVE: return
        _MANAGER_ACTIVE=True
        def launch():
            global _MANAGER_ACTIVE
            try:
                doc=self.frame.getController().getModel()
                if doc.supportsService('com.sun.star.text.TextDocument'):
                    manager=Manager(self.ctx,self.frame,doc)
                    if command == MENU_COMMANDS[0]: manager.show()
                    elif command == MENU_COMMANDS[3]: manager.show_getting_started()
                    else: manager.show_direct(command)
            except Exception as e:
                self.message('CiteKit',str(e))
            finally:
                _MANAGER_ACTIVE=False
        try:
            # Return from keyboard/menu dispatch before entering a modal loop.
            self.launch_dispatcher=self.sm.createInstanceWithContext('com.sun.star.awt.AsyncCallback',self.ctx)
            if self.launch_dispatcher is None: raise RuntimeError('Async callbacks unavailable.')
            self.launch_callback=UICompletion(launch)
            self.launch_dispatcher.addCallback(self.launch_callback,None)
        except Exception as e:
            _MANAGER_ACTIVE=False
            self.message('CiteKit',str(e))
    def message(self,title,msg):
        parent=self.frame.getContainerWindow(); toolkit=parent.getToolkit()
        box=toolkit.createMessageBox(parent,uno.Enum('com.sun.star.awt.MessageBoxType','ERRORBOX'),1,title,msg)
        box.execute(); box.dispose()

class Manager:
    def __init__(self,ctx,frame,doc):
        self.ctx=ctx; self.sm=ctx.ServiceManager; self.frame=frame; self.doc=doc
        self.refs=[]; self.filtered=[]; self.listeners=[]; self.name='No library loaded'
        self.cursor=doc.getCurrentController().getViewCursor()
        self.props=doc.getDocumentProperties().getUserDefinedProperties()
        self.used=self.read_used()
        self.style_id=self.read_prop('CiteKitStyleV1','')
        self.order=self.read_prop('CiteKitOrderV2',[])
        self.anchors=self.read_prop('CiteKitAnchorsV3',[])
        self.styles=[]
        self.loading_styles=False
        self.bib_name=self.read_prop('CiteKitBibliographyV1','')
        self.expected=self.read_prop('CiteKitRenderedV1',{})
        self.bib_expected=self.read_prop('CiteKitBibliographyTextV1','')
        self.bib_detached=self.read_prop('CiteKitBibliographyDetachedV1',False)
        self.busy=False; self.alive=False; self.cloud_pending=False; self.refreshing_refs=False
        self.initializing=True
        self.cloud_workspace=None; self.cloud_library=None; self.set_ids=[]
        self.mode='local'; self.local_name='My Library'; self.mode_changing=False; self.connection_state='local'; self.last_synced_at=None
        self.config=os.path.join(os.path.expanduser('~'),'.config','citekit-citeproc','library.json')
    def create(self,service): return self.sm.createInstanceWithContext(service,self.ctx)
    def read_prop(self,key,default):
        try: return json.loads(self.props.getPropertyValue(key))
        except Exception: return default
    def write_prop(self,key,value):
        value=json.dumps(value,ensure_ascii=False)
        if self.props.getPropertySetInfo().hasPropertyByName(key): self.props.setPropertyValue(key,value)
        else: self.props.addProperty(key,128,value)
    def read_used(self):
        try:
            value=json.loads(self.props.getPropertyValue('CiteKitReferencesV1'))
            return value if isinstance(value,dict) else {}
        except Exception: return {}
    def save_used(self):
        value=json.dumps(self.used,ensure_ascii=False)
        if self.props.getPropertySetInfo().hasPropertyByName('CiteKitReferencesV1'):
            self.props.setPropertyValue('CiteKitReferencesV1',value)
        else: self.props.addProperty('CiteKitReferencesV1',128,value)
    def show(self):
        m=manager_model(self.create('com.sun.star.awt.UnoControlDialogModel'),self.name)
        self.dialog=self.create('com.sun.star.awt.UnoControlDialog'); self.dialog.setModel(m)
        self.dialog.createPeer(self.frame.getContainerWindow().getToolkit(),self.frame.getContainerWindow())
        self.ctl('sync').setVisible(False)
        self.bind('library_button','Action',self.manage_library); self.bind('search','Text',self.refresh); self.bind('refs','Selection',self.preview)
        self.bind('library','Item',self.choose_library); self.bind('sync','Action',self.sync_cloud)
        self.bind('sets','Item',self.refresh); self.bind('manage','Action',self.manage_styles); self.bind('styles','Item',self.choose_style)
        self.bind('insert','Action',self.insert); self.bind('bib','Action',self.insert_bib)
        self.bind('publisher','Action',self.open_publisher); self.bind('publish','Action',self.open_publish); self.bind('footnote','Action',self.open_footnote); self.bind('refresh_doc','Action',self.refresh_document)
        self.startup_controls=('library','library_button','sync','search','sets','refs','styles','manage','bib','insert','publisher','publish','footnote','refresh_doc')
        for name in self.startup_controls: self.ctl(name).getModel().Enabled=False
        self.status('Loading local library and citation styles…')
        self.alive=True
        try:
            self.startup_dispatcher=self.create('com.sun.star.awt.AsyncCallback')
            if self.startup_dispatcher is None: raise RuntimeError('Async callbacks unavailable.')
            self.startup_callback=UICompletion(self.start_loading)
            self.startup_dispatcher.addCallback(self.startup_callback,None)
            self.dialog.execute()
        finally:
            self.alive=False
            self.dialog.dispose()

    def start_loading(self):
        if not self.alive: return
        restore_cloud=False
        config=self.config
        def work():
            styles=csl.installed()
            local=None; cached=None; warning=''
            try:
                with open(config,encoding='utf-8') as f: path=json.load(f)['path']
                local=load_library(path)
            except FileNotFoundError: pass
            except Exception as e: warning='Local library unavailable: '+str(e)
            if restore_cloud:
                try: cached=cloud_sync.read_cache()
                except Exception as e: warning='Cloud cache unavailable: '+str(e)
            return styles,local,cached,warning
        def done(result,error):
            if not self.alive: return
            try:
                for name in self.startup_controls: self.ctl(name).getModel().Enabled=True
                self.ctl('insert').getModel().Enabled=False
                if error: raise error
                styles,local,cached,warning=result
                self.refresh_styles(styles)
                if local:
                    self.local_name=local[0]
                if restore_cloud:
                    if cached:
                        self.use_cloud(cached['workspace'],cached['library'],cached_only=True,synced_at=cached.get('last_synced_at'))
                    else:
                        self.mode='cloud'; self.connection_state='disconnected'; self.name='No workspace connected'
                        self.update_sets(); self.update_panel(); self.refresh()
                else:
                    if local: self.name,self.refs=local
                    self.update_sets(); self.update_panel(); self.refresh()
                self.status(warning or ('Edited bibliography preserved. Automatic updates paused.' if self.bib_detached else 'Ready. Select a reference.'))
            except Exception as e:
                self.status('Startup error: '+str(e))
            finally:
                self.ctl('refs').deselectAllRows()
                self.initializing=False
                self.preview()
                if self.bib_detached: self.ctl('bib').getModel().Label='Create new bibliography'
                self.ctl('search').setFocus()
        try: cloud_job(self.ctx,work,done)
        except Exception as e: done(None,e)
    def show_direct(self,command):
        # The menu route does not require the Document mode dialog to be open.
        # Only local data is read; no cloud connection or network request is made.
        from publisher_ui import CommandDialog, PublishDialog
        try:
            with open(self.config,encoding='utf-8') as f: path=json.load(f)['path']
            self.name,self.refs=load_library(path)
        except FileNotFoundError:
            pass
        if command == MENU_COMMANDS[1]: CommandDialog(self).show()
        elif command == MENU_COMMANDS[2]: PublishDialog(self).show()
    def show_getting_started(self):
        from publisher_ui import GettingStartedDialog
        GettingStartedDialog(self).show()
    def publisher_listener(self,fn): return Listener(fn)
    def publisher_job(self,work,done): return cloud_job(self.ctx,work,done)
    def open_publisher(self):
        from publisher_ui import CommandDialog
        if CommandDialog(self).show(): self.dialog.endExecute()
    def open_publish(self):
        from publisher_ui import PublishDialog
        PublishDialog(self).show()
    def open_footnote(self):
        from publisher_ui import FootnoteDialog
        if FootnoteDialog(self).show(): self.dialog.endExecute()
    def ctl(self,n): return self.dialog.getControl(n)
    def bind(self,n,kind,fn):
        def safe():
            if self.initializing or self.busy or self.refreshing_refs or self.mode_changing: return
            self.busy=True
            try: fn()
            except Exception as e: self.status('Error: '+str(e))
            finally: self.busy=False
        listener=GridListener(safe) if kind=='Selection' else Listener(safe)
        self.listeners.append(listener); getattr(self.ctl(n),'add'+kind+'Listener')(listener)
    def status(self,s): self.ctl('status').getModel().Label=s
    def choose_library(self):
        pos=self.ctl('library').getSelectedItemPos()
        if pos==0: self.switch_mode('local')

    def manage_library(self):
        if self.cloud_pending: return
        action,client=LibraryDialog(self).show()
        if action=='open': self.pick()
        elif action=='cloud': self.switch_mode('cloud'); self.manage_library()
        elif action=='connect': self.connect_cloud(client)
        elif action=='disconnect': self.disconnect_cloud()
        elif action=='forget': self.forget_cloud()

    def sync_stamp(self):
        if not self.last_synced_at: return 'unknown'
        try: return datetime.fromisoformat(self.last_synced_at.replace('Z','+00:00')).astimezone().strftime('%b %d, %H:%M')
        except (TypeError,ValueError): return 'unknown'

    def update_panel(self):
        cloud=self.mode=='cloud'; active=cloud and self.cloud_workspace is not None
        client=bool(CLOUD_SESSION.get('client'))
        self.mode_changing=True
        try:
            box=self.ctl('library')
            # Keep both entries selectable, with the currently known workspace name.
            local_name=self.name if not cloud else getattr(self,'local_name','My Library')
            workspace_name=self.cloud_workspace['name'] if active else 'Cloud workspace'
            labels=(('Local: '+local_name) if local_name!='No library loaded' else 'Local library',)
            if tuple(box.getItems())!=labels:
                if box.getItemCount(): box.removeItems(0,box.getItemCount())
                box.addItems(labels,0)
            box.selectItemPos(0,True)
        finally: self.mode_changing=False
        if cloud:
            state={'connected':'Connected','offline':'Offline — cached','syncing':'Synchronizing…','connecting':'Connecting…','disconnected':'Not connected','cached':'Disconnected — cached'}.get(self.connection_state,'Disconnected')
            label=state+(' · Last synced '+self.sync_stamp() if active else ' · Manage to connect')
        else: label='Local storage · Offline available'
        box.getModel().HelpText=labels[0]
        self.ctl('connection_state').getModel().Label=label
        self.ctl('revision').getModel().Label='Revision '+str(self.cloud_library['revision']) if active else ''
        self.ctl('sync').getModel().Enabled=False
        self.ctl('sync').setVisible(False)
        for n in ('library','library_button'): self.ctl(n).getModel().Enabled=not self.cloud_pending

    def switch_mode(self,mode):
        if self.cloud_pending or self.mode_changing or mode==self.mode: return
        self.ctl('search').setText('')
        if mode=='local':
            self.mode='local'; self.connection_state='local'; CLOUD_SESSION['active']=False
            self.cloud_workspace=None; self.cloud_library=None; self.refs=[]; self.name='No library loaded'
            try:
                with open(self.config,encoding='utf-8') as f: path=json.load(f)['path']
                self.load(path); return
            except Exception: pass
            self.update_sets(); self.update_panel(); self.refresh(); self.status('Local mode · Open a portable library.')
            return
        self.mode='cloud'; CLOUD_SESSION['active']=True
        self.cloud_workspace=None; self.cloud_library=None; self.refs=[]; self.name='No workspace connected'
        try: cached=cloud_sync.read_cache()
        except (OSError,cloud_api.CloudError):
            cached=None
        if cached:
            self.use_cloud(cached['workspace'],cached['library'],cached_only=True,synced_at=cached.get('last_synced_at'))
        else:
            CLOUD_SESSION.pop('client',None); CLOUD_SESSION.pop('workspace_id',None)
            self.cloud_workspace=None; self.cloud_library=None; self.refs=[]; self.name='No workspace connected'
            self.connection_state='disconnected'; self.last_synced_at=None
            self.update_sets(); self.update_panel(); self.refresh(); self.status('Connect a workspace to synchronize references.')

    def connect_cloud(self,client):
        if self.cloud_pending: return
        def work():
            w=client.connection(); return w,cloud_sync.validate(client.library(w['id']),w['id'])
        def done(result,error):
            if not self.alive: return
            self.cloud_pending=False
            try:
                if error: raise error
                w,lib=result; stamp=cloud_sync.write_cache(w,lib)
                CLOUD_SESSION['client']=client; CLOUD_SESSION['workspace_id']=w['id']
                self.use_cloud(w,lib,synced_at=stamp)
            except Exception as exc:
                self.connection_state='cached' if self.cloud_library else 'disconnected'
                self.status(str(exc)+' Cached references are unchanged.'); self.update_panel()
        self.cloud_pending=True; self.connection_state='connecting'; self.update_panel(); self.status('Connecting… You can close this dialog.')
        try: cloud_job(self.ctx,work,done)
        except Exception:
            self.cloud_pending=False; self.connection_state='disconnected'; self.update_panel(); raise

    def disconnect_cloud(self):
        CLOUD_SESSION.pop('client',None); CLOUD_SESSION.pop('workspace_id',None)
        self.connection_state='cached' if self.cloud_library else 'disconnected'
        self.update_panel(); self.status('Disconnected. Cached references are still available.')

    def pick(self):
        p=self.create('com.sun.star.ui.dialogs.FilePicker')
        try:
            p.initialize((TemplateDescription.FILEOPEN_SIMPLE,)); p.appendFilter('JSON library','*.json'); p.setCurrentFilter('JSON library')
            if p.execute()==1:
                path=uno.fileUrlToSystemPath(p.getFiles()[0]); self.load(path)
                try:
                    os.makedirs(os.path.dirname(self.config),exist_ok=True)
                    with open(self.config,'w',encoding='utf-8') as f: json.dump({'path':path},f)
                except OSError: pass
        finally: p.dispose()
    def load(self,path):
        self.name,self.refs=load_library(path); self.local_name=self.name
        self.cloud_workspace=None; self.cloud_library=None; CLOUD_SESSION['active']=False
        self.mode='local'; self.connection_state='local'
        self.set_ids=[]; self.update_sets(); self.update_panel()
        self.refresh(); self.status('Local library · No account required')
    def update_sets(self,preserve=False):
        box=self.ctl('sets'); pos=box.getSelectedItemPos()
        previous=self.set_ids[pos-1] if preserve and 0<pos<=len(self.set_ids) else None
        if box.getItemCount(): box.removeItems(0,box.getItemCount())
        self.set_ids=sorted(self.cloud_library['sets'],key=lambda k:self.cloud_library['sets'][k]['name'].casefold()) if self.cloud_library else []
        box.addItems(tuple(['All references']+[self.cloud_library['sets'][k]['name'] for k in self.set_ids]),0)
        box.selectItemPos(self.set_ids.index(previous)+1 if previous in self.set_ids else 0,True); box.getModel().Enabled=bool(self.set_ids)
    def use_cloud(self,workspace,library,cached_only=False,synced_at=None):
        same=bool(self.cloud_workspace and self.cloud_workspace['id']==workspace['id'])
        self.mode='cloud'; self.cloud_workspace=workspace; self.cloud_library=library; CLOUD_SESSION['active']=True
        if CLOUD_SESSION.get('workspace_id')!=workspace['id']:
            CLOUD_SESSION.pop('client',None); CLOUD_SESSION.pop('workspace_id',None)
        self.name=workspace['name']; self.refs=[cloud_sync.to_csl(r) for r in library['references'].values()]
        self.last_synced_at=synced_at
        self.connection_state='connected' if CLOUD_SESSION.get('client') else 'cached'
        self.update_sets(preserve=same); self.update_panel(); self.refresh()
        self.status('Cloud library · Read-only synchronization' if not cached_only else ('Cached library · Sync now to check for changes.' if CLOUD_SESSION.get('client') else 'Cached library · Manage to reconnect.'))
    def sync_cloud(self):
        client=CLOUD_SESSION.get('client')
        if not client or not self.cloud_library: raise ValueError('Connect a workspace first.')
        if self.cloud_pending: return
        workspace,library=self.cloud_workspace,self.cloud_library
        def work():
            w=client.connection()
            if w['id']!=workspace['id']: raise cloud_api.CloudError('Key belongs to a different workspace. Reconnect.')
            return w,cloud_sync.merge(library,client.changes(w['id'],library['revision']))
        def done(result,error):
            if not self.alive: return
            self.cloud_pending=False
            try:
                if error: raise error
                w,lib=result; stamp=cloud_sync.write_cache(w,lib)
                self.use_cloud(w,lib,synced_at=stamp)
            except Exception as exc:
                if isinstance(exc,cloud_api.CloudError) and exc.status in (401,403,404):
                    CLOUD_SESSION.pop('client',None); CLOUD_SESSION.pop('workspace_id',None)
                    self.connection_state='cached'
                else: self.connection_state='offline'
                self.status(str(exc)+' Cached references are unchanged.')
            finally: self.update_panel()
        self.cloud_pending=True; self.connection_state='syncing'; self.update_panel()
        self.status('Synchronizing cloud library… You can close this dialog.')
        try: cloud_job(self.ctx,work,done)
        except Exception:
            self.cloud_pending=False; self.connection_state='offline'; self.update_panel(); raise
    def forget_cloud(self):
        cloud_sync.clear_cache(); CLOUD_SESSION.clear()
        self.cloud_workspace=None; self.cloud_library=None; self.refs=[]; self.name='No workspace connected'
        self.mode='cloud'; self.connection_state='disconnected'; self.last_synced_at=None; CLOUD_SESSION['active']=True
        self.update_sets(); self.update_panel(); self.refresh(); self.status('Cloud cache removed. Connect a workspace or switch to Local library.')
    def refresh(self):
        previous=self.selected()
        previous_id=previous['id'] if previous else None
        q=self.ctl('search').getText().strip().casefold()
        pos=self.ctl('sets').getSelectedItemPos()
        allowed=None
        if self.cloud_library is not None and 0<pos<=len(self.set_ids):
            allowed=set(self.cloud_library['sets'][self.set_ids[pos-1]]['refs'])
        filtered=[r for r in self.refs if (allowed is None or r['id'] in allowed) and q in (' '.join(authors(r))+' '+r['title']+' '+year(r)).casefold()]
        box=self.ctl('refs'); data=box.getModel().GridDataModel
        if filtered == self.filtered and data.RowCount == len(filtered):
            self.ctl('count').getModel().Label=str(len(filtered))+' / '+str(len(self.refs))+' total'
            return
        self.refreshing_refs=True
        try:
            box.deselectAllRows()
            data.removeAllRows()
            self.filtered=filtered
            if filtered:
                data.addRows(tuple(r['id'] for r in filtered),tuple(reference_row(r) for r in filtered))
                match=next((i for i,r in enumerate(filtered) if r['id']==previous_id),None)
                if match is not None: box.selectRow(match)
        finally: self.refreshing_refs=False
        n=len(filtered)
        self.ctl('count').getModel().Label=str(n)+(' reference' if n==1 else ' references')+' / '+str(len(self.refs))+' total'
        self.preview()
    def selected(self):
        if not hasattr(self,'dialog'): return None
        box=self.ctl('refs'); rows=box.getSelectedRows(); data=box.getModel().GridDataModel
        if not rows or not 0<=rows[0]<data.RowCount: return None
        # Use the invisible row heading as stable ID, not an assumed display order.
        key=data.getRowHeading(rows[0])
        return next((r for r in self.filtered if r['id']==key),None)
    def refresh_styles(self,styles=None):
        self.loading_styles=True
        try:
            self.styles=csl.installed() if styles is None else styles; box=self.ctl('styles')
            if box.getItemCount(): box.removeItems(0,box.getItemCount())
            box.addItems(tuple(['Select CSL style...']+[x['title'] for x in self.styles]),0)
            self.restore_style_selection()
        finally: self.loading_styles=False
        self.preview()
    def restore_style_selection(self):
        old=self.loading_styles; self.loading_styles=True
        try:
            pos=next((i+1 for i,x in enumerate(self.styles) if x['id']==self.style_id),0)
            self.ctl('styles').selectItemPos(pos,True)
        finally: self.loading_styles=old
    def choose_style(self):
        if self.loading_styles: return
        pos=self.ctl('styles').getSelectedItemPos()
        new=self.styles[pos-1]['id'] if 0<pos<=len(self.styles) else ''
        if new==self.style_id: return
        if not new:
            self.restore_style_selection(); return
        try:
            if self.order or self.used:
                body = self.doc.getText()
                saved = body.createTextCursorByRange(self.doc.getCurrentController().getViewCursor().getEnd())
                saved.collapseToEnd()
                self.regenerate(new)
                self.restore_writing_cursor(saved)
            else:
                self.style_id=new; self.write_prop('CiteKitStyleV1',new)
            self.status('Document style updated. Check numbering of any custom citations.')
        except Exception:
            self.restore_style_selection(); raise
        self.preview()
    def manage_styles(self):
        StyleDialog(self).show(); self.refresh_styles()
    def compare(self,a,b):
        # UNO returns +1 when the first range precedes the second.
        return -self.doc.getText().compareRegionStarts(a,b)
    def records(self):
        if len(self.anchors)!=len(self.order) or (self.used and not self.order and not self.expected):
            raise ValueError('Untracked legacy citations. Use a new ODT document.')
        if len(set(self.anchors))!=len(self.anchors): raise ValueError('Duplicate citation anchors.')
        bookmarks=self.doc.getBookmarks(); body=self.doc.getText(); rows=[]
        legacy={}
        if self.order and not self.expected:
            old,_=csl.render(self.style_id,list(self.used.values()),self.order)
            legacy=dict(zip(self.anchors,old))
        for name,key in zip(self.anchors,self.order):
            if not bookmarks.hasByName(name): continue
            anchor=bookmarks.getByName(name).getAnchor()
            body.compareRegionStarts(anchor,body.getStart())
            expected=self.expected.get(name,legacy.get(name))
            if expected is None:
                raise ValueError('Citation metadata missing; cannot safely refresh this citation.')
            if not anchor.getString(): continue
            if key not in self.used: raise ValueError('Reference snapshot missing.')
            rows.append((name,key,anchor))
        rows.sort(key=cmp_to_key(lambda a,b:self.compare(a[2].getStart(),b[2].getStart())))
        for a,b in zip(rows,rows[1:]):
            if self.compare(a[2].getEnd(),b[2].getStart())>0: raise ValueError('Overlapping citation bookmarks.')
        return rows
    def manual_overrides(self,rows):
        # Compare visible text with the last generated citation, not with
        # freshly rendered output. Preserve edits across style changes.
        baseline=self.expected
        if self.order and not baseline:
            old,_=csl.render(self.style_id,list(self.used.values()),self.order)
            baseline=dict(zip(self.anchors,old))
        return {name:anchor.getString() for name,key,anchor in rows
                if name in baseline and anchor.getString()!=baseline[name]}
    def bibliography_anchor(self):
        # A changed range may contain ordinary prose. Never replace it.
        if not self.bib_name:
            return None
        bookmarks = self.doc.getBookmarks()
        if not bookmarks.hasByName(self.bib_name):
            return None
        anchor = bookmarks.getByName(self.bib_name).getAnchor()
        return anchor if anchor.getString() == self.bib_expected else None

    def detach_changed_bibliography(self):
        if not self.bib_name or self.bibliography_anchor() is not None:
            return False
        # Keep the visible text intact. Forget the unsafe range, not its text.
        self.bib_name=''; self.bib_expected=''; self.bib_detached=True
        self.write_prop('CiteKitBibliographyV1','')
        self.write_prop('CiteKitBibliographyTextV1','')
        self.write_prop('CiteKitBibliographyDetachedV1',True)
        self.ctl('bib').getModel().Label='Create new bibliography'
        return True

    def writing_end(self, anchor):
        """Return a point before the bibliography's external separator."""
        body = self.doc.getText()
        point = body.createTextCursorByRange(anchor.getStart())
        if not self.bib_expected.startswith('\n'):
            # New bibliographies have an external paragraph separator.
            if point.goLeft(1, True) and point.getString() == '\n':
                point.collapseToStart()
                return point
            point.collapseToEnd()
        # Legacy bibliography includes its initial separator. Do not
        # insert at its start, where Writer may expand the bookmark.
        if not point.goLeft(1, False):
            raise ValueError('Place the writing cursor before the bibliography manually.')
        return point

    def restore_writing_cursor(self, saved, force=False):
        view = self.doc.getCurrentController().getViewCursor()
        anchor = self.bibliography_anchor()
        if anchor is not None and (force or self.compare(saved, anchor.getStart()) >= 0):
            saved = self.writing_end(anchor)
        view.gotoRange(saved, False)

    def plan(self,style,rows,refs):
        order=[row[1] for row in rows]
        if not order: return [],''
        return csl.render(style,[refs[k] for k in dict.fromkeys(order)],order)
    def render(self,r=None):
        if not self.style_id: raise ValueError('Select an installed citation style first.')
        rows=self.records(); refs=dict(self.used)
        if r:
            refs.setdefault(r['id'],r)
            rows.append(('',r['id'],None))
        return self.plan(self.style_id,rows,refs)
    def preview(self):
        r=self.selected(); self.ctl('insert').getModel().Enabled=False
        self.ctl('selection').getModel().Label='1 selected' if r else 'No selection'
        self.ctl('ref_title').getModel().Label=' '.join(r['title'].split()) if r else 'No reference selected'
        if r:
            full=[]
            for a in r.get('author',[]):
                full.append(a.get('literal') or ' '.join(str(a.get(k,'')) for k in ('given','family','suffix')).strip())
            kind={'article-journal':'Journal article','webpage':'Web resource','book':'Book','report':'Report','chapter':'Book chapter'}.get(r.get('type'),str(r.get('type','Reference')).replace('-',' ').capitalize())
            self.ctl('ref_meta').getModel().Label=' · '.join([', '.join(full) or 'Unknown author',year(r),kind])
            self.ctl('ref_title').getModel().HelpText=r['title']
        else:
            self.ctl('ref_meta').getModel().Label=''
            self.ctl('ref_title').getModel().HelpText=''
        if self.initializing or not r or not self.style_id:
            self.ctl('preview').getModel().Text='Select a reference and a citation style.'; return
        try:
            cites,_=self.render(r)
            overrides=self.manual_overrides(self.records())
            warning=' | Custom citations preserved; check numbering.' if overrides else ''
            if self.bib_detached or (self.bib_name and self.bibliography_anchor() is None):
                warning += ' | Edited bibliography: automatic updates paused.'
            self.ctl('preview').getModel().Text=cites[-1]+warning
            self.ctl('insert').getModel().Enabled=True
        except Exception as e: self.ctl('preview').getModel().Text=str(e)
    def put_bookmark(self,name,point,text,existing=False):
        body=self.doc.getText(); bookmarks=self.doc.getBookmarks()
        cursor=body.createTextCursorByRange(point.getStart())
        cursor.gotoRange(point.getEnd(),True)
        if existing: body.removeTextContent(bookmarks.getByName(name))
        cursor.setString(text)
        bookmark=self.doc.createInstance('com.sun.star.text.Bookmark'); bookmark.setName(name)
        body.insertTextContent(cursor,bookmark,True)
    def persist(self,style,rows,refs,cites):
        self.style_id=style; self.anchors=[r[0] for r in rows]; self.order=[r[1] for r in rows]
        self.used={k:refs[k] for k in dict.fromkeys(self.order)}
        self.expected=dict(zip(self.anchors,cites))
        self.save_used(); self.write_prop('CiteKitStyleV1',style)
        self.write_prop('CiteKitOrderV2',self.order); self.write_prop('CiteKitAnchorsV3',self.anchors)
        self.write_prop('CiteKitRenderedV1',self.expected)
        self.write_prop('CiteKitBibliographyV1',self.bib_name)
        self.write_prop('CiteKitBibliographyTextV1',self.bib_expected)
        self.write_prop('CiteKitBibliographyDetachedV1',self.bib_detached)
    def apply(self,style,rows,refs,cites,bib,make_bib=False):
        existing_bib=self.bibliography_anchor(); body=self.doc.getText()
        detached=bool(self.bib_name and existing_bib is None)
        # Preflight all ranges before any document mutation.
        if any(not t for t in cites): raise ValueError('Empty citation output is unsupported.')
        overrides=self.manual_overrides(rows)
        edits=[(name,anchor,overrides.get(name,text))
               for (name,key,anchor),text in zip(rows,cites)]
        if existing_bib is not None:
            for _,anchor,_ in edits:
                if self.compare(anchor.getStart(),existing_bib.getEnd())<0 and self.compare(existing_bib.getStart(),anchor.getEnd())<0:
                    raise ValueError('A citation overlaps the bibliography.')
        undo=self.doc.getUndoManager(); undo.enterUndoContext('CiteKit: update document')
        self.doc.lockControllers()
        try:
            # Work backwards and resolve each existing anchor again before replacement.
            for name,anchor,text in reversed(edits):
                bookmarks=self.doc.getBookmarks(); exists=bookmarks.hasByName(name)
                point=bookmarks.getByName(name).getAnchor() if exists else anchor
                if not exists or point.getString()!=text: self.put_bookmark(name,point,text,exists)
            if detached or (existing_bib is not None and self.bibliography_anchor() is None):
                self.detach_changed_bibliography()
                existing_bib=None
                make_bib=False
            if existing_bib is not None or make_bib:
                text=('\nReferences\n'+bib+'\n' if self.bib_expected.startswith('\n') and existing_bib is not None else 'References\n'+bib) if bib else ''
                if existing_bib is not None:
                    point=self.doc.getBookmarks().getByName(self.bib_name).getAnchor()
                    if text:
                        if point.getString()!=text: self.put_bookmark(self.bib_name,point,text,True)
                    else:
                        cursor=body.createTextCursorByRange(point.getStart()); cursor.gotoRange(point.getEnd(),True)
                        body.removeTextContent(self.doc.getBookmarks().getByName(self.bib_name)); cursor.setString(''); self.bib_name=''
                elif text:
                    self.bib_name='CiteKitBibliography_'+uuid.uuid4().hex
                    # Keep the separator outside the managed range.
                    body.insertString(body.getEnd(),'\n\n',False)
                    self.put_bookmark(self.bib_name,body.getEnd(),text)
                self.bib_expected=text
                self.bib_detached=False
                self.ctl('bib').getModel().Label='Insert / update bibliography'
            # Persist the generated baseline, not the custom visible text.
            self.persist(style,rows,refs,cites)
        finally:
            self.doc.unlockControllers(); undo.leaveUndoContext()
    def regenerate(self,style,make_bib=False):
        if not style: raise ValueError('Select a citation style first.')
        rows=self.records(); refs=dict(self.used); cites,bib=self.plan(style,rows,refs)
        self.apply(style,rows,refs,cites,bib,make_bib)
    def refresh_document(self):
        self.regenerate(self.style_id); self.status('Citations and managed bibliography refreshed.'); self.preview()
    def insert(self):
        r=self.selected()
        if not r: return
        if not self.style_id: raise ValueError('Select a citation style first.')
        rows=self.records(); body=self.doc.getText()
        point=body.createTextCursorByRange(self.doc.getCurrentController().getViewCursor().getEnd()); point.collapseToEnd()
        for _,_,anchor in rows:
            if self.compare(anchor.getStart(),point)<=0 and self.compare(point,anchor.getEnd())<0:
                raise ValueError('Place cursor outside existing citations.')
        ba=self.bibliography_anchor()
        if ba is not None and self.compare(ba.getStart(),point)<=0 and self.compare(point,ba.getEnd())<0:
            raise ValueError('Place cursor outside the bibliography.')
        new_name = 'CiteKitCitation_'+uuid.uuid4().hex
        rows.append((new_name,r['id'],point))
        rows.sort(key=cmp_to_key(lambda a,b:self.compare(a[2].getStart(),b[2].getStart())))
        refs=dict(self.used); refs.setdefault(r['id'],r)
        cites,bib=self.plan(self.style_id,rows,refs)
        self.apply(self.style_id,rows,refs,cites,bib)
        inserted = self.doc.getBookmarks().getByName(new_name).getAnchor()
        self.doc.getCurrentController().getViewCursor().gotoRange(inserted.getEnd(),False)
        # Return to writing; avoid a second synchronous CSL render after insertion.
        self.dialog.endExecute()
    def insert_bib(self):
        if not self.style_id:
            raise ValueError('Select a citation style first.')
        choice=BibliographyDialog(self).show()
        if choice is None: return
        scope,placement=choice
        if scope==0:
            self.insert_managed_bib(); return
        if scope==1: refs=list(self.refs)
        elif scope==2: refs=list(self.filtered)
        elif scope==3:
            ref=self.selected(); refs=[ref] if ref else []
        else:
            refs=[self.used[k] for k in dict.fromkeys(row[1] for row in self.records())]
        if not refs: raise ValueError('No references in the selected scope.')
        # Static output never changes the managed citation ledger.
        _,bib=csl.render(self.style_id,refs,[r['id'] for r in refs])
        if not bib.strip(): raise ValueError('This style produces no bibliography.')
        body=self.doc.getText(); view=self.doc.getCurrentController().getViewCursor()
        point=body.createTextCursorByRange(body.getEnd() if placement==0 else view.getEnd())
        point.collapseToEnd()
        # Do not insert into or immediately beside an existing tracked range.
        protected=[row[2] for row in self.records()]
        if self.bib_name:
            bookmarks=self.doc.getBookmarks()
            if bookmarks.hasByName(self.bib_name):
                protected.append(bookmarks.getByName(self.bib_name).getAnchor())
        for anchor in protected:
            if self.compare(anchor.getStart(),point)<=0 and self.compare(point,anchor.getEnd())<=0:
                raise ValueError('Place the cursor outside tracked citations and bibliographies, or add a separate paragraph.')
        undo=self.doc.getUndoManager(); undo.enterUndoContext('CiteKit: insert static bibliography')
        try:
            self.doc.lockControllers()
            try:
                point.setString('\n\nReferences\n'+bib+'\n\n')
                point.collapseToStart()
                view.gotoRange(point,False)
            finally: self.doc.unlockControllers()
        finally: undo.leaveUndoContext()
        self.dialog.endExecute()

    def insert_managed_bib(self):
        if not self.records(): self.status('Insert a citation first.'); return
        if self.detach_changed_bibliography():
            self.status('Edited bibliography preserved. Remove it manually if unwanted; click Create new bibliography to generate a separate one.'); return
        body = self.doc.getText()
        view = self.doc.getCurrentController().getViewCursor()
        saved = body.createTextCursorByRange(view.getEnd())
        saved.collapseToEnd()
        old_bib = self.bibliography_anchor()
        at_end = self.compare(saved, body.getEnd()) == 0
        inside = old_bib is not None and self.compare(saved, old_bib.getStart()) >= 0
        self.regenerate(self.style_id,True)
        self.restore_writing_cursor(saved, force=at_end or inside)
        self.status('Edited bibliography preserved; automatic updates paused.' if self.bib_detached else 'Bibliography updated. Writing cursor restored.'); self.preview()

class BibliographyDialog:
    def __init__(self,manager):
        self.m=manager; self.listeners=[]; self.choice=None
    def ctl(self,n): return self.dialog.getControl(n)
    def bind(self,n,kind,fn):
        listener=Listener(fn); self.listeners.append(listener)
        getattr(self.ctl(n),'add'+kind+'Listener')(listener)
    def update(self):
        managed=self.ctl('scope').getSelectedItemPos()==0
        self.ctl('placement').getModel().Enabled=not managed
        self.ctl('hint').getModel().Label=(
            'Updates from tracked citations. Requires at least one citation.' if managed else
            'Ordinary editable text. Cite manually using this list. Automatic citations are not linked to its numbering.')
    def accept(self):
        self.choice=(self.ctl('scope').getSelectedItemPos(),self.ctl('placement').getSelectedItemPos())
        self.dialog.endExecute()
    def show(self):
        m=self.m.create('com.sun.star.awt.UnoControlDialogModel')
        m.Title='CiteKit — Bibliography'; m.Width=320; m.Height=155
        add_control(m,'scope_label','FixedText',10,9,300,12,Label='References and mode')
        add_control(m,'scope','ListBox',10,24,300,18,Dropdown=True)
        add_control(m,'placement_label','FixedText',10,50,300,12,Label='Placement')
        add_control(m,'placement','ListBox',10,64,300,18,Dropdown=True)
        add_control(m,'hint','FixedText',10,90,300,30,MultiLine=True,Label='')
        add_control(m,'ok','Button',150,128,90,18,Label='Insert / update')
        add_control(m,'cancel','Button',245,128,65,18,Label='Cancel',PushButtonType=2)
        self.dialog=self.m.create('com.sun.star.awt.UnoControlDialog'); self.dialog.setModel(m)
        parent=self.m.dialog.getPeer(); self.dialog.createPeer(parent.getToolkit(),parent)
        try:
            scope=self.ctl('scope'); scope.addItems(('Managed — cited references','Static — entire library','Static — visible references','Static — selected reference','Static — cited references'),0)
            scope.selectItemPos(0 if self.m.order else 1,True)
            placement=self.ctl('placement'); placement.addItems(('End of document','Current cursor position'),0); placement.selectItemPos(0,True)
            self.bind('scope','Item',self.update); self.bind('ok','Action',self.accept)
            self.update(); self.dialog.execute()
            return self.choice
        finally: self.dialog.dispose()

class LibraryDialog:
    def __init__(self,manager):
        self.m=manager; self.listeners=[]; self.action=None; self.client=None
    def ctl(self,n): return self.dialog.getControl(n)
    def bind(self,n,fn):
        def safe():
            try: fn()
            except Exception as e: self.ctl('status').getModel().Label=str(e)
        l=Listener(safe); self.listeners.append(l); self.ctl(n).addActionListener(l)
    def finish(self,action):
        self.action=action; self.dialog.endExecute()
    def connect(self):
        self.client=cloud_api.Client(self.ctl('key').getText().strip())
        self.ctl('key').setText(''); self.finish('connect')
    def forget(self):
        parent=self.dialog.getPeer(); toolkit=parent.getToolkit()
        box=toolkit.createMessageBox(parent,uno.Enum('com.sun.star.awt.MessageBoxType','QUERYBOX'),3,
            'Forget cached library?', 'Remove the local cloud cache and disconnect? Remote references and existing document citations will not be deleted.')
        try:
            if box.execute()==2: self.finish('forget')
        finally: box.dispose()
    def show(self):
        m=self.m.create('com.sun.star.awt.UnoControlDialogModel'); m.Width=300
        cloud=self.m.mode=='cloud'; connected=bool(CLOUD_SESSION.get('client')) and cloud
        def add(n,t,x,y,w,h,**props): return add_control(m,n,t,x,y,w,h,**props)
        def prop(n,label,value,y):
            add(n+'label','FixedText',10,y,82,12,Label=label)
            add(n,'FixedText',94,y,196,12,Label=value,HelpText=value)
        if cloud:
            m.Title='CiteKit — Cloud workspace'; m.Height=200 if not connected else 180
            add('heading','FixedText',10,10,280,15,Label=self.m.cloud_workspace['name'] if self.m.cloud_workspace else 'No workspace connected',FontWeight=150.0)
            prop('state','Connection',self.m.connection_state.capitalize(),33)
            prop('permissions','Permissions','Read references and sets' if connected else 'Read-only key required',48)
            prop('last','Last sync',self.m.sync_stamp(),63)
            prop('cache','Offline cache','Available' if self.m.cloud_library else 'Empty',78)
            add('line','FixedLine',10,94,280,2)
            if connected:
                add('hint','FixedText',10,102,280,24,Label='Disconnecting retains cached references. The key stays in this Writer session only.',MultiLine=True)
                add('disconnect','Button',10,152,85,18,Label='Disconnect')
                add('forget','Button',100,152,95,18,Label='Forget cache',Enabled=bool(self.m.cloud_library))
                y=152
            else:
                add('keylabel','FixedText',10,102,280,12,Label='Workspace access key (ckw_)')
                add('key','Edit',10,116,280,18,Text='',EchoChar=42,HelpText='Paste the complete workspace access key, not the workspace ID.')
                add('status','FixedText',10,138,280,27,Label='Paste a 68-character workspace access key. The key is not stored on disk.',MultiLine=True)
                add('forget','Button',10,172,95,18,Label='Forget cache',Enabled=bool(self.m.cloud_library))
                add('connect','Button',167,172,60,18,Label='Connect')
                y=172
        else:
            m.Title='CiteKit — Local library'; m.Height=150
            add('heading','FixedText',10,10,280,15,Label=self.m.name,FontWeight=150.0,HelpText=self.m.name)
            prop('storage','Storage','Portable JSON library',33)
            prop('refs_count','References',str(len(self.m.refs)),48)
            add('hint','FixedText',10,65,280,22,Label='Local mode does not upload references to CiteKit.',MultiLine=True)
            add('open','Button',10,121,104,18,Label='Open library...')
            y=121
        if not m.hasByName('status'): add('status','FixedText',10,y-22,280,20,Label='',MultiLine=True)
        add('close','Button',232,y,58,18,Label='Close',PushButtonType=2)
        self.dialog=self.m.create('com.sun.star.awt.UnoControlDialog'); self.dialog.setModel(m)
        parent=self.m.dialog.getPeer(); self.dialog.createPeer(parent.getToolkit(),parent)
        for n,fn in [('open',lambda:self.finish('open')),('cloud',lambda:self.finish('cloud')),('connect',self.connect),('disconnect',lambda:self.finish('disconnect')),('forget',self.forget)]:
            if m.hasByName(n): self.bind(n,fn)
        try: self.dialog.execute()
        finally:
            if m.hasByName('key'): self.ctl('key').setText('')
            self.dialog.dispose()
        return self.action,self.client

class StyleDialog:
    def __init__(self,manager): self.m=manager; self.listeners=[]; self.rows=[]; self.browse=False
    def ctl(self,n): return self.dialog.getControl(n)
    def status(self,s): self.ctl('status').getModel().Label=str(s)
    def bind(self,n,kind,fn):
        def safe():
            try: fn()
            except Exception as e: self.status('Error: '+str(e))
        l=Listener(safe); self.listeners.append(l); getattr(self.ctl(n),'add'+kind+'Listener')(l)
    def show(self):
        m=self.m.create('com.sun.star.awt.UnoControlDialogModel'); m.Title='CiteKit — CSL Styles'; m.Width=340; m.Height=248
        def add(name,service,x,y,w,h,**props):
            c=m.createInstance('com.sun.star.awt.UnoControl'+service+'Model')
            for k,v in dict(Name=name,PositionX=x,PositionY=y,Width=w,Height=h,**props).items(): setattr(c,k,v)
            m.insertByName(name,c)
        brand_header(m,'Citation styles',340)
        add('installed','Button',8,34,75,17,Label='Installed')
        add('browse','Button',88,34,75,17,Label='Browse styles')
        add('import','Button',168,34,75,17,Label='Import CSL...')
        add('refresh','Button',248,34,84,17,Label='Refresh list')
        add('query','Edit',8,58,240,16,Text='')
        add('exact','Button',252,58,80,16,Label='Install by ID')
        add('list','ListBox',8,80,324,105,Dropdown=False)
        add('download','Button',8,191,100,18,Label='Install / update')
        add('remove','Button',114,191,75,18,Label='Remove')
        add('close','Button',250,191,82,18,Label='Close',PushButtonType=2)
        add('status','FixedText',8,217,324,25,Label='No styles are bundled. Import a local file or browse online.',MultiLine=True)
        self.dialog=self.m.create('com.sun.star.awt.UnoControlDialog'); self.dialog.setModel(m)
        self.dialog.createPeer(self.m.frame.getContainerWindow().getToolkit(),self.m.frame.getContainerWindow())
        for n,fn in [('installed',self.show_installed),('browse',self.show_browse),('import',self.import_file),('refresh',self.reload),('exact',self.exact),('download',self.download),('remove',self.remove)]: self.bind(n,'Action',fn)
        self.bind('query','Text',self.populate); self.show_installed()
        try: self.dialog.execute()
        finally: self.dialog.dispose()
    def show_installed(self): self.browse=False; self.populate(); self.status('Installed styles. Import or browse to add more.')
    def show_browse(self): self.names=csl.catalog(); self.browse=True; self.populate(); self.status('Search repository style IDs. Select a style to download.')
    def reload(self): self.names=csl.catalog(True); self.browse=True; self.populate(); self.status('Repository index refreshed.')
    def populate(self):
        q=self.ctl('query').getText().casefold().strip()
        self.rows=([(s,s) for s in self.names if q in s.casefold()][:500] if self.browse else [(s['title'],s['id']) for s in csl.installed() if q in s['title'].casefold()])
        box=self.ctl('list'); count=box.getItemCount()
        if count: box.removeItems(0,count)
        if self.rows: box.addItems(tuple(x[0] for x in self.rows),0)
        self.ctl('download').getModel().Enabled=self.browse
        self.ctl('remove').getModel().Enabled=not self.browse
    def selection(self):
        i=self.ctl('list').getSelectedItemPos()
        if i<0 or i>=len(self.rows): raise ValueError('Select a style first.')
        return self.rows[i][1]
    def exact(self): self.finish(csl.download(self.ctl('query').getText().strip()))
    def download(self):
        if self.browse: self.finish(csl.download(self.selection()))
    def finish(self,meta):
        self.ctl('query').setText(''); self.show_installed(); self.status('Installed: '+meta['title']+' (select it in the reference manager).')
    def import_file(self):
        p=self.m.create('com.sun.star.ui.dialogs.FilePicker')
        try:
            p.initialize((TemplateDescription.FILEOPEN_SIMPLE,)); p.appendFilter('CSL style','*.csl'); p.setCurrentFilter('CSL style')
            if p.execute()==1:
                from pathlib import Path
                path=Path(uno.fileUrlToSystemPath(p.getFiles()[0]))
                if path.stat().st_size>csl.LIMIT: raise ValueError('Style file too large')
                self.finish(csl.install(path.read_bytes()))
        finally: p.dispose()
    def remove(self):
        id_=self.selection()
        if id_==self.m.style_id: raise ValueError('Cannot remove the active document style.')
        csl.remove(id_); self.populate(); self.status('Style removed locally.')

g_ImplementationHelper=unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(Handler,IMPL,SERVICES)
