import json, tempfile, unittest, zipfile
from pathlib import Path
from publisher import build, parse, notation, command, Client, destination, fingerprint, NS

REF={'id':'r1','title':'Test article','type':'article-journal','author':[{'family':'Smith'}]}

def odt(path,body,style=''):
    ns=' '.join(f'xmlns:{k}="{v}"' for k,v in NS.items() if k!='xml')
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('styles.xml',f'<office:document-styles {ns}>{style}</office:document-styles>')
        z.writestr('content.xml',f'<office:document-content {ns}><office:body><office:text>{body}</office:text></office:body></office:document-content>')
        z.writestr('Pictures/test.png',b'\x89PNG\r\n\x1a\n'+b'x'*10)

class PublisherTest(unittest.TestCase):
    def export(self,body,managed=None,bib='',style=''):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'doc.odt'; odt(path,body,style)
            return build(path,{'r1':REF},managed or {},bib,'Title','post','draft','apa')
    def test_commands(self):
        for name,args in [('cite',{'id':'r1'}),('note',{'text':'A "quoted" note'}),('bibliography',{}),('tooltip',{'term':'Word','definition':'Meaning'})]:
            self.assertEqual(parse(notation(name,args))[0][2],command(name,args))
        self.assertEqual(parse('$cite(id=“r1”)')[0][2]['args'],{'id':'r1'})
        for bad in ('$cite(id="r1",)', '$cite(id="r1", id="r2")', '$cite(id="x") [cite id="r1"]', '$unknown()', '$cite(id="bad id")', '$note(text="a[b]")'):
            with self.subTest(bad=bad), self.assertRaises(ValueError): parse(bad)
    def test_publisher_commands_and_styles(self):
        p,media,_=self.export('<text:h text:outline-level="2">Title</text:h><text:p>See <text:span text:style-name="Bold">$cite(</text:span>id="r1") and <text:span text:style-name="Bold">bold</text:span>.</text:p><text:p>$bibliography()</text:p>',style='<style:style style:name="Bold"><style:text-properties fo:font-weight="bold"/></style:style>')
        self.assertEqual(p['references'],[REF]); self.assertEqual(p['csl_style'],'apa'); self.assertEqual(p['blocks'][0]['heading'],2)
        atoms=p['blocks'][1]['atoms']; self.assertEqual(atoms[1],command('cite',{'id':'r1'})); self.assertTrue(any(a.get('bold') and a.get('text')=='bold' for a in atoms)); self.assertEqual(media,[])
    def test_document_mode_conversion(self):
        p,_,_=self.export('<text:p>See <text:bookmark-start text:name="CiteKitCitation_a"/>(Smith, 2026)<text:bookmark-end text:name="CiteKitCitation_a"/>.</text:p><text:p><text:bookmark-start text:name="CiteKitBibliography_a"/>References</text:p><text:p>Smith. Article.<text:bookmark-end text:name="CiteKitBibliography_a"/></text:p>',{'CiteKitCitation_a':'r1'},'CiteKitBibliography_a')
        self.assertEqual(len(p['blocks']),2); self.assertEqual(p['blocks'][0]['atoms'][1],command('cite',{'id':'r1'})); self.assertEqual(p['blocks'][1]['atoms'],[command('bibliography',{})]); self.assertEqual(p['references'],[REF])
    def test_native_footnotes(self):
        p,_,_=self.export('<text:p>Text<text:note text:note-class="footnote"><text:note-citation>1</text:note-citation><text:note-body><text:p>Note $cite(id="r1")</text:p></text:note-body></text:note></text:p>')
        self.assertEqual(p['blocks'][0]['atoms'][1]['kind'],'footnote'); self.assertEqual(p['blocks'][-1]['atoms'],[command('footnotes',{})]); self.assertEqual(p['references'],[REF])
    def test_table_list_and_image(self):
        body='<text:list text:style-name="L"><text:list-item><text:p>Item</text:p></text:list-item></text:list><table:table><table:table-row><table:table-cell><text:p>Cell</text:p></table:table-cell></table:table-row></table:table><text:p><draw:frame text:anchor-type="as-char"><draw:image xlink:href="Pictures/test.png"/><svg:desc>Image alt</svg:desc></draw:frame></text:p>'
        p,media,_=self.export(body,style='<text:list-style style:name="L"><text:list-level-style-bullet text:level="1"/></text:list-style>')
        self.assertFalse(p['blocks'][0]['ordered']); self.assertEqual(p['blocks'][1]['rows'][0][0][0]['atoms'][0]['text'],'Cell'); self.assertEqual(p['blocks'][2]['atoms'][0]['alt'],'Image alt'); self.assertEqual(media[0][1],'image/png'); self.assertEqual(p['csl_style'],'')
    def test_fail_closed(self):
        for body,managed,bib in [('<text:p>$cite(id="missing")</text:p>',{},''),('<text:p>$bibliography() $bibliography()</text:p>',{},''),('<text:p><text:a xlink:href="https://example.org">$cite(id="r1")</text:a></text:p>',{},''),('<text:p>Text</text:p>',{'a':'r1'},''),('<text:p><text:bookmark-start text:name="CiteKitCitation_orphan"/>Text</text:p>',{},''),('<text:p><draw:frame text:anchor-type="paragraph"/></text:p>',{},'')]:
            with self.subTest(body=body),self.assertRaises(ValueError): self.export(body,managed,bib)
    def test_destination_and_submission(self):
        self.assertEqual(destination('https://citekit.com/','ckp_'+'a'*64)[0],'https://citekit.com')
        for bad in ('http://citekit.com','https://localhost','https://site.com/../x','https://site.com?key=x','https://127.0.0.1'):
            with self.subTest(bad=bad),self.assertRaises(ValueError): destination(bad,'ckp_'+'a'*64)
        c=Client('https://citekit.com','ckp_'+'a'*64); calls=[]
        def request(path,data=None,content_type='application/json',request_id=None):
            calls.append((path,data,content_type,request_id)); return {'ok':True,'slot':int(path.split('/')[-1])} if path.startswith('/media/') else {'ok':True,'post_id':123,'status':'draft'}
        c.request=request
        p,_,_=self.export('<text:p>Hi</text:p>'); media=[('image-1','image/png',b'a'*262145)]
        result=c.submit(p,media,'12345678-0000-4000-8000-123456789abc')
        self.assertEqual(result['post_id'],123); self.assertEqual([len(x[1]) for x in calls[:2]],[262144,1]); self.assertEqual(json.loads(calls[-1][1])['assets'][0]['count'],2); self.assertEqual(len(set(x[3] for x in calls)),1)
        self.assertNotEqual(fingerprint(p,media),fingerprint(p,[('image-1','image/png',b'b')]))

if __name__=='__main__': unittest.main()
