import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import csl_manager as c

# Small synthetic styles for offline smoke testing, not shipped in the OXT.
STYLE = '''<style xmlns="http://purl.org/net/xbiblio/csl" version="1.0" class="in-text" default-locale="en-US"><info><title>Test numeric</title><id>https://example.invalid/ck-test</id><updated>2026-12-10T00:00:00Z</updated></info><citation><layout prefix="[" suffix="]"><text variable="citation-number"/></layout></citation><bibliography><layout><text variable="citation-number" suffix=". "/><text variable="title"/></layout></bibliography></style>'''
class TestCSL(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(c, 'ROOT', Path(self.tmp.name)); p.start(); self.addCleanup(p.stop)
        self.refs = [{'id':'a','type':'book','title':'Alpha'}, {'id':'b','type':'book','title':'Beta'}]
    def test_empty(self):
        self.assertEqual(c.render('', self.refs, []), ([], ''))
    def test_missing(self):
        with self.assertRaises(ValueError): c.render('',self.refs,['z'])
    def test_numeric(self):
        style = c.install(STYLE.encode())['id']
        cites,bib = c.render(style,self.refs,['a','b','a'])
        self.assertEqual(cites,['[1]','[2]','[1]'])
        self.assertEqual(bib.count('Alpha'),1)
        self.assertLess(bib.index('Alpha'),bib.index('Beta'))
        cites,bib = c.render(style,self.refs,['b','a'])
        self.assertEqual(cites,['[1]','[2]'])
        self.assertLess(bib.index('Beta'),bib.index('Alpha'))
    def test_author_date(self):
        style = STYLE.replace('Test numeric','Test author').replace('ck-test','ck-author').replace('<layout prefix="[" suffix="]"><text variable="citation-number"/></layout>','<layout prefix="(" suffix=")"><text variable="title"/></layout>')
        sid=c.install(style.encode())['id']
        self.assertEqual(c.render(sid,self.refs,['a','b','a'])[0],['(Alpha)','(Beta)','(Alpha)'])
