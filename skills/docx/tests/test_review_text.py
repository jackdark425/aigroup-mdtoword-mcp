import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from review_text import review


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
ORT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"w": W}
OLD = '轻量样件'
NEW = '小型折纸样件'
BASE = ('<w:p><w:ins w:id="9" w:author="既有"><w:r><w:t>既有修订</w:t></w:r></w:ins></w:p>'
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>前轻</w:t></w:r>'
        '<w:r><w:rPr><w:b/></w:rPr><w:t>量样件后</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.src, self.dst = self.dir / 'before.docx', self.dir / 'after.docx'

    def package(self, body=BASE, existing=True):
        target = 'notes/thread.xml'
        with ZipFile(self.src, 'w') as out:
            out.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
            extra = f'<Relationship Type="{ORT}/comments" Target="{target}" Id="rId7"/>' if existing else ''
            out.writestr('word/_rels/document.xml.rels', f'<Relationships xmlns="{R}"><Relationship Type="{ORT}/image" Target="media/figure.png" Id="rId1"/>{extra}</Relationships>')
            types = f'<Override PartName="/word/{target}" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>' if existing else ''
            out.writestr('[Content_Types].xml', f'<Types xmlns="{CT}">{types}</Types>')
            out.writestr('word/media/figure.png', b'figure')
            if existing:
                out.writestr('word/' + target, f'<w:comments xmlns:w="{W}"><w:comment w:id="17" w:author="甲"><w:p><w:r><w:t>旧批注</w:t></w:r></w:p></w:comment></w:comments>')
        return self.src.read_bytes()

    def test_formatted_table_replacement_and_anchored_comment(self):
        original = self.package()
        review(self.src, self.dst, OLD, NEW, '审阅员', '核对 & 修订')
        self.assertEqual(self.src.read_bytes(), original)
        with ZipFile(self.src) as before, ZipFile(self.dst) as after:
            self.assertEqual(before.read('word/media/figure.png'), after.read('word/media/figure.png'))
            self.assertEqual(before.read('word/_rels/document.xml.rels'), after.read('word/_rels/document.xml.rels'))
            doc = ET.fromstring(after.read('word/document.xml'))
            p = doc.xpath('//w:tc/w:p', namespaces=NS)[0]
            self.assertEqual(''.join(p.xpath('w:del//w:delText/text()', namespaces=NS)), OLD)
            self.assertEqual(''.join(p.xpath('w:ins//w:t/text()', namespaces=NS)), NEW)
            self.assertEqual(''.join(p.xpath('.//w:t/text()', namespaces=NS)), '前'+NEW+'后')
            self.assertEqual(''.join(p.xpath('w:r/w:t/text()|w:del//w:delText/text()', namespaces=NS)), '前'+OLD+'后')
            self.assertEqual(len(p.xpath('w:ins/w:r/w:rPr/w:b|w:del/w:r/w:rPr/w:b', namespaces=NS)), 2)
            changes = doc.xpath('//w:ins|//w:del', namespaces=NS)
            ids = [a.get('{%s}id' % W) for a in changes]
            self.assertEqual(len(set(ids)),len(ids))
            self.assertTrue(all(a.get('{%s}author' % W)=='审阅员' for a in changes[1:]))
            comments = ET.fromstring(after.read('word/notes/thread.xml'))
            self.assertEqual(comments.xpath('//w:comment/w:p/w:r/w:t/text()', namespaces=NS), ['旧批注', '核对 & 修订'])
            cid = comments[-1].get('{%s}id' % W)
            self.assertNotEqual(cid,'17')
            self.assertEqual(comments[-1].get('{%s}author' % W), '审阅员')
            self.assertEqual(p.xpath('w:commentRangeStart/@w:id|w:commentRangeEnd/@w:id|w:r/w:commentReference/@w:id', namespaces=NS), [cid]*3)
            start = p.xpath('w:commentRangeStart',namespaces=NS)[0]
            self.assertEqual(start.getnext().tag,'{%s}ins' % W)
            self.assertEqual(start.getnext().getnext().tag,'{%s}commentRangeEnd' % W)

    def test_new_comments_part_and_second_edit(self):
        self.package(existing=False)
        review(self.src,self.dst,OLD,NEW,'乙','一')
        next_path = self.dir/'second.docx'
        review(self.dst,next_path,'后','尾','丙','二')
        with ZipFile(next_path) as z:
            rels = ET.fromstring(z.read('word/_rels/document.xml.rels'))
            links = [r.get('Target') for r in rels if r.get('Type') == ORT+'/comments']
            self.assertEqual(len(links), 1)
            name='word/'+links[0]
            comments=ET.fromstring(z.read(name))
            self.assertEqual(len({c.get('{%s}id' % W) for c in comments}),2)
            ct = ET.fromstring(z.read('[Content_Types].xml'))
            self.assertTrue(any(el.get('PartName')=='/'+name for el in ct))
            doc=ET.fromstring(z.read('word/document.xml'))
            self.assertEqual(len(doc.xpath('//w:commentReference',namespaces=NS)),2)

    def test_ambiguous_and_protected_and_mixed_runs_fail_without_output(self):
        for extra in ('<w:p><w:r><w:t>轻量样件</w:t></w:r></w:p>',
                      '<w:p><w:hyperlink><w:r><w:t>轻量样件</w:t></w:r></w:hyperlink></w:p>'):
            with self.subTest(extra=extra):
                self.package(BASE + extra)
                with self.assertRaises(ValueError):
                    review(self.src,self.dst,OLD,NEW,'甲')
                self.assertFalse(self.dst.exists())
        protected = [
            '<w:hyperlink><w:r><w:t>轻量样件</w:t></w:r></w:hyperlink>',
            '<w:r><w:t>轻量</w:t></w:r><w:bookmarkStart w:id="6" w:name="mark"/><w:r><w:t>样件</w:t></w:r>',
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:t>轻量样件</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>',
            '<w:r><w:t>轻量样件</w:t><w:tab/></w:r>',
        ]
        for content in protected:
            with self.subTest(content=content):
                self.package('<w:p>'+content+'</w:p>')
                with self.assertRaises(ValueError):
                    review(self.src,self.dst,OLD,NEW,'甲')
                self.assertFalse(self.dst.exists())

    def test_deletion_without_comment_creates_no_comment_parts_and_no_overwrite(self):
        self.package(existing=False)
        review(self.src,self.dst,OLD,'','甲')
        with ZipFile(self.dst) as z:
            self.assertFalse(any('comment' in n for n in z.namelist()))
            d=ET.fromstring(z.read('word/document.xml'))
            self.assertFalse(d.xpath('//w:tc//w:ins', namespaces=NS))
        existing=self.dst.read_bytes()
        with self.assertRaises(FileExistsError):
            review(self.src,self.dst,OLD,NEW,'甲')
        self.assertEqual(self.dst.read_bytes(),existing)


if __name__ == '__main__':
    unittest.main()
