"""Native Writer smoke test (LibreOffice isolated instance, synthetic API only).
Launch soffice with --accept='socket,host=127.0.0.1,port=20996;urp;StarOffice.ServiceManager'.
Run with /usr/bin/python3 and matching DISPLAY; scrot optional via CK_SCREENSHOT_DIR.
"""
import os, time, threading, subprocess, tempfile, json
from pathlib import Path
from unittest.mock import Mock
import uno, handler, cloud_sync, cloud_api
ctx=uno.getComponentContext(); resolver=ctx.ServiceManager.createInstanceWithContext('com.sun.star.bridge.UnoUrlResolver',ctx)
for i in range(40):
    try:
        remote=resolver.resolve('uno:socket,host=127.0.0.1,port=20996;urp;StarOffice.ComponentContext'); break
    except Exception: time.sleep(.25)
else: raise RuntimeError('Could not reach Writer')
sm=remote.ServiceManager
def snapshot(name):
    if os.environ.get('CK_SCREENSHOT_DIR'):
        time.sleep(.6); subprocess.run(['scrot','-o',str(Path(os.environ['CK_SCREENSHOT_DIR'])/name)],check=True)
def check_model(m):
    for n in m.getElementNames():
        c=m.getByName(n); assert c.PositionX+c.Width<=m.Width and c.PositionY+c.Height<=m.Height,n
m=handler.manager_model(sm.createInstanceWithContext('com.sun.star.awt.UnoControlDialogModel',remote),'No library loaded'); check_model(m)
assert not m.hasByName('key') and not m.hasByName('panel')
assert m.getByName('refs').RowBackgroundColors == (), 'Grid must use uniform native row backgrounds'
print('Native model bounds / no inline credentials passed',flush=True)
desktop=sm.createInstanceWithContext('com.sun.star.frame.Desktop',remote)
doc=desktop.loadComponentFromURL('private:factory/swriter','_blank',0,())
frame=doc.getCurrentController().getFrame(); d=sm.createInstanceWithContext('com.sun.star.awt.UnoControlDialog',remote); d.setModel(m)
d.createPeer(frame.getContainerWindow().getToolkit(),frame.getContainerWindow())
manager=handler.Manager(remote,frame,doc); manager.dialog=d; manager.alive=True
manager.bind('refs','Selection',manager.preview); manager.bind('library','Item',manager.choose_library)
tmp=tempfile.TemporaryDirectory(); cloud_sync.CACHE=Path(tmp.name)/'cloud.json'; manager.config=str(Path(tmp.name)/'portable-config.json')
handler.CLOUD_SESSION.clear()
refs=[{'id':'kuhn','title':'The Structure of Scientific Revolutions','type':'book','author':[{'given':'Thomas S.','family':'Kuhn'}],'issued':{'date-parts':[[1962]]}}, {'id':'popper','title':'The Logic of Scientific Discovery','type':'book','author':[{'given':'Karl','family':'Popper'}],'issued':{'date-parts':[[1959]]}}, {'id':'fair','title':'The FAIR Guiding Principles for scientific data management and stewardship','type':'article-journal','author':[{'family':'Wilkinson'},{'family':'Dumontier'}],'issued':{'date-parts':[[2016]]}}, {'id':'csl','title':'Citation Style Language','type':'webpage','author':[{'literal':'Citation Style Language'}]}, {'id':'prov','title':'PROV-Overview: An Overview of the PROV Family of Documents','type':'report','author':[{'literal':'World Wide Web Consortium'}],'issued':{'date-parts':[[2013]]}}]
portable=Path(tmp.name)/'local.json'; portable.write_text(json.dumps({'schema_version':1,'name':'My Library','references':refs})); Path(manager.config).write_text(json.dumps({'path':str(portable)}))
manager.load(str(portable)); d.setVisible(True); time.sleep(.4)
# Native controls and metadata preview are real. Stub only citation rendering, not the UI or cloud validation.
manager.style_id='apa'; manager.ctl('styles').addItems(('APA Style 7th edition',),0); manager.ctl('styles').selectItemPos(0,True)
manager.render=lambda r: (['('+handler.authors(r)[0]+', '+handler.year(r)+')'],'')
manager.ctl('refs').selectRow(0); manager.preview(); assert manager.ctl('preview').getText()=='(Kuhn, 1962)'; assert manager.ctl('ref_meta').getModel().Label.startswith('Thomas S. Kuhn')
snapshot('ck45-local.png')
manager.switch_mode('cloud'); assert not manager.refs and not manager.ctl('sync').getModel().Enabled
W={'id':'6e4d986126404ea44785b4d8787de597','name':'Personal'}
R={'id':'r1','title':'Updated from External Integration','type':'book','creators':[{'type':'person','family':'Smith','given':'John'}],'issued':'2026'}
L={'schema_version':1,'workspace_id':W['id'],'revision':2,'updated_at':None,'references':{'r1':R},'sets':{'s1':{'id':'s1','name':'Cloud Integration Test','refs':['r1']}}}
client=Mock(); client.connection.return_value=W; client.library.return_value=L
# Execute a real modal dialog. Drive its controls from another thread while the modal event loop runs.
orig_client=handler.cloud_api.Client
handler.cloud_job=lambda ctx,work,done:done(work(),None)
def exercise_dialog(action, screenshot=None):
    dialog=handler.LibraryDialog(manager); errors=[]
    def drive():
        try:
            for _ in range(60):
                if hasattr(dialog,'dialog'):
                    try:
                        if dialog.dialog.isVisible(): break
                    except Exception: pass
                time.sleep(.1)
            else: raise RuntimeError('Subdialog did not become visible')
            check_model(dialog.dialog.getModel())
            if screenshot: snapshot(screenshot)
            if action=='connect':
                dialog.ctl('key').setText(W['id'])
                try: dialog.connect()
                except cloud_api.CloudError: pass
                else: raise AssertionError('Workspace ID accepted as token')
                dialog.ctl('key').setText('ckw_'+'a'*64)
                # Validate real credential format before substituting fake transport.
                handler.cloud_api.Client=lambda token: (orig_client(token),client)[1]
                dialog.connect()
            else: dialog.finish(action)
        except Exception as e:
            errors.append(e)
            try: dialog.dialog.endExecute()
            except Exception: pass
    t=threading.Thread(target=drive,daemon=True); t.start(); result=dialog.show(); t.join(5); handler.cloud_api.Client=orig_client
    if errors: raise errors[0]
    assert not t.is_alive() and result[0]==action, result
    return result
_,testclient=exercise_dialog('connect','ck45-manage.png'); manager.connect_cloud(testclient)
assert manager.cloud_workspace==W and manager.ctl('sync').getModel().Enabled and manager.last_synced_at
assert manager.selected()['id']=='r1' and manager.ctl('preview').getText()=='(Smith, 2026)'
assert manager.ctl('revision').getModel().Label=='Revision 2'
snapshot('ck45-cloud.png')
manager.ctl('sets').selectItemPos(1,True)
client.changes.return_value={'mode':'delta','revision':3,'references':{'r1':dict(R,title='Updated Again')},'sets':{},'deleted_references':[],'deleted_sets':[]}
manager.sync_cloud(); assert manager.cloud_library['revision']==3 and manager.refs[0]['title']=='Updated Again'
assert cloud_sync.read_cache()['last_synced_at']==manager.last_synced_at and manager.ctl('sets').getSelectedItemPos()==1
manager.ctl('search').setText('no match'); manager.refresh(); assert manager.selected() is None and not manager.ctl('insert').getModel().Enabled
manager.ctl('search').setText(''); manager.refresh(); assert manager.selected()['id']=='r1'
exercise_dialog('disconnect'); manager.disconnect_cloud(); assert not manager.ctl('sync').getModel().Enabled and manager.refs
manager.switch_mode('local'); assert manager.mode=='local' and len(manager.refs)==5
manager.switch_mode('cloud'); assert manager.refs and manager.connection_state=='cached'
manager.forget_cloud(); assert not manager.refs and not cloud_sync.CACHE.exists()
manager.switch_mode('local'); assert len(manager.refs)==5
print('Native modal connection, metadata, preview UI, sync, set preservation, filtering, mode switching, disconnect and forget passed (mock transport/render).',flush=True)
d.dispose(); doc.close(True); desktop.terminate()
