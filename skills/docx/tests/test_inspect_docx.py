import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from inspect_docx import inspect_docx

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
DECL = f'xmlns:w="{W}" xmlns:r="{R}"'
STYLE = ('<w:style w:type="paragraph" w:styleId="L2"><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>'
         '<w:style w:type="paragraph" w:styleId="自定义"><w:basedOn w:val="L2"/></w:style>')


def p(content):
    return '<w:p>'+content+'</w:p>'


def text(s):
    return '<w:r><w:t>'+s+'</w:t></w:r>'


def instr(s):
    return '<w:r><w:instrText>'+s+'</w:instrText></w:r>'


def mark(t):
    return f'<w:r><w:fldChar w:fldCharType="{t}"/></w:r>'


def simple(s):
    return f'<w:fldSimple w:instr="{s}">{text("结果")}</w:fldSimple>'


def picture(description='',decorative=False):
    alt = f' descr="{description}"' if description else ''
    deco = '<adec:decorative val="1"/>' if decorative else ''
    return ('<w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:adec="http://schemas.microsoft.com/office/drawing/2017/decorative">'
            f'<wp:docPr id="1" name="Picture 1"{alt}>{deco}</wp:docPr><a:blip r:embed="rIdImg"/></wp:inline></w:drawing></w:r>')


class InspectTests(unittest.TestCase):
    def examine(self,body,footer='',styles=STYLE):
        with tempfile.TemporaryDirectory() as t:
            file=Path(t)/'fixture.docx'
            with ZipFile(file,'w') as z:
                z.writestr('word/document.xml',f'<w:document {DECL}><w:body>{body}<w:sectPr><w:footerReference r:id="f"/></w:sectPr></w:body></w:document>')
                z.writestr('word/_rels/document.xml.rels',f'<Relationships xmlns="{PKG}"><Relationship Type="{R}/styles" Target="base/custom.xml" Id="s"/><Relationship Type="{R}/footer" Target="footer.xml" Id="f"/></Relationships>')
                z.writestr('word/base/custom.xml',f'<w:styles {DECL}>{styles}</w:styles>')
                z.writestr('word/footer.xml',f'<w:ftr {DECL}>{p(footer)}</w:ftr>')
            before=file.read_bytes()
            result=inspect_docx(file)
            self.assertEqual(before,file.read_bytes())
            return result

    def test_heading_inheritance_and_overrides(self):
        inherited='<w:pPr><w:pStyle w:val="自定义"/></w:pPr>'
        body=p(inherited+text('标题'))+p(text('Heading 1'))+p('<w:pPr><w:pStyle w:val="自定义"/><w:outlineLvl w:val="9"/></w:pPr>'+text('正文'))+p('<w:pPr><w:outlineLvl w:val="3"/></w:pPr>'+text('细节'))
        r=self.examine(body)
        self.assertEqual([(h['level'],h['text']) for h in r['headings']],[(2,'标题'),(4,'细节')])
        self.assertIn('heading_level_jump',[n['code'] for n in r['notices']])

    def test_builtin_heading_and_custom_lookalike(self):
        styles=(STYLE + '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="Heading 1"/></w:style>'
                + '<w:style w:type="paragraph" w:styleId="copy"><w:basedOn w:val="Heading1"/></w:style>'
                + '<w:style w:type="paragraph" w:styleId="fake" w:customStyle="1"><w:name w:val="Heading 5"/></w:style>')
        body=''.join(p(f'<w:pPr><w:pStyle w:val="{s}"/></w:pPr>'+text(s)) for s in ('Heading1','copy','fake'))
        result=self.examine(body,styles=styles)
        self.assertEqual([h['text'] for h in result['headings']],['Heading1','copy'])

    def test_complex_simple_and_incomplete_fields(self):
        b='<w:bookmarkStart w:id="4" w:name="章节"/>'+text('章')+'<w:bookmarkEnd w:id="4"/>'
        body=(p(b+text('PAGEREF ThisIsJustText'))+p(mark('begin')+instr(' PA')+instr('GEREF 章节 ')+mark('separate')+text('7')+mark('end'))+
              p(simple('REF 不存在'))+p(simple(r'TOC \b 章节 \h'))+p(mark('begin')+instr(' REF 假缺失')))
        r=self.examine(body,simple(' PAGE '))
        self.assertEqual([f['type'] for f in r['fields']],['PAGEREF','REF','TOC','PAGE'])
        self.assertEqual([f['target_status'] for f in r['fields'][:3]],['found','missing','found'])
        self.assertEqual(sum(n['code']=='bookmark_missing' for n in r['notices']),1)
        self.assertIn('field_unclosed',[n['code'] for n in r['notices']])
        self.assertEqual(r['fields'][-1]['part'],'word/footer.xml')

    def test_nested_result_fields_and_deleted_or_textbox_content(self):
        good = '<w:bookmarkStart w:id="8" w:name="Fig1"/><w:bookmarkEnd w:id="8"/>'
        body = (p(good+mark('begin')+instr('TOC')+mark('separate')+mark('begin')+instr('PAGEREF Fig1')+mark('end')+mark('end'))
                + '<w:del>'+p(simple('REF Deleted'))+'</w:del>'
                +p('<w:r><w:drawing><w:txbxContent>'+p(simple('REF TextBox'))+'</w:txbxContent></w:drawing></w:r>'))
        result = self.examine(body)
        self.assertEqual([field['type'] for field in result['fields']], ['TOC','PAGEREF'])
        self.assertEqual(result['fields'][1]['target_status'],'found')
        self.assertFalse(result['notices'])

    def test_local_hyperlinks_and_external_bookmark_are_distinguished(self):
        body=p('<w:bookmarkStart w:id="2" w:name="main"/>'+text('正文')+'<w:bookmarkEnd w:id="2"/>'
               + '<w:hyperlink w:anchor="main">'+text('已有')+'</w:hyperlink>'
               + '<w:hyperlink w:anchor="lost">'+text('跳转')+'</w:hyperlink>'
               + '<w:hyperlink r:id="external" w:anchor="elsewhere">'+text('跨文件')+'</w:hyperlink>'
               + simple(r'HYPERLINK \l main'))
        r=self.examine(body)
        self.assertEqual([item['target_status'] for item in r['internal_links']], ['found','missing'])
        self.assertEqual([f['target_status'] for f in r['fields']],['found'])
        self.assertEqual([(n['code'],n['paragraph']) for n in r['notices']],[('bookmark_missing',1)])

    def test_decorative_described_and_undocumented_pictures(self):
        body=p(picture('纸张折叠顺序')+picture(decorative=True)+picture())
        r=self.examine(body)
        self.assertEqual([i['alt_status'] for i in r['images']],['described','decorative','needs_review'])
        self.assertEqual(sum(n['code']=='image_alt_review' for n in r['notices']),1)

    def test_incomplete_duplicate_and_dynamic_bookmarks_not_asserted_missing(self):
        b='<w:bookmarkStart w:id="1" w:name="Incomplete"/>'
        body=p(b+simple('REF Incomplete'))+p(mark('begin')+instr(' REF ')+mark('begin')+instr('PAGE')+mark('end')+mark('end'))
        r=self.examine(body)
        self.assertIn('bookmark_incomplete',[x['code'] for x in r['notices']])
        self.assertFalse(any(x['code']=='bookmark_missing' for x in r['notices']))
        self.assertEqual([f['target_status'] for f in r['fields'] if f['type']=='REF'],['needs_review','needs_review'])


if __name__=='__main__':
    unittest.main()
