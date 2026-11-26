"""Targeted regression cases for the Word skill's unique-phrase editor."""

from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from edit_text import edit, replace_once


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_xml(content):
    return f'<w:document xmlns:w="{W}"><w:body>{content}</w:body></w:document>'.encode()


class EditTextTest(unittest.TestCase):
    def test_spanning_styles_preserves_unrelated_parts_and_neighbour_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = (Path(tmp) / name for name in ("原稿.docx", "修订.docx"))
            document = Document()
            p = document.add_paragraph()
            p.add_run("正文第一").bold = True
            p.add_run("轮后缀").italic = True
            document.sections[0].header.paragraphs[0].text = "独立页眉"
            document.save(before)
            original = before.read_bytes()
            edit(before, after, "第一轮", "第二轮次")
            self.assertEqual(original, before.read_bytes())
            with ZipFile(before) as a, ZipFile(after) as b:
                self.assertEqual(a.namelist(), b.namelist())
                self.assertEqual([n for n in a.namelist() if a.read(n) != b.read(n)], ["word/document.xml"])
            runs = Document(after).paragraphs[0].runs
            self.assertEqual([r.text for r in runs], ["正文第二", "轮次后缀"])
            self.assertTrue(runs[0].bold)
            self.assertTrue(runs[1].italic)
            with self.assertRaises(FileExistsError):
                edit(before, after, "第一轮", "意外覆盖")

    def test_protected_and_duplicate_text(self):
        wrappers = [
            '<w:hyperlink><w:r><w:t>样纸</w:t></w:r></w:hyperlink>',
            '<w:ins><w:r><w:t>样纸</w:t></w:r></w:ins>',
            '<w:fldSimple w:instr="AUTHOR"><w:r><w:t>样纸</w:t></w:r></w:fldSimple>',
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> AUTHOR </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>样纸</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>',
        ]
        for protected in wrappers:
            with self.subTest(protected=protected):
                with self.assertRaisesRegex(ValueError, "未找到"):
                    replace_once(make_xml("<w:p>"+protected+"</w:p>"), "样纸", "卡纸")
                all_text = "<w:p>" + protected + "<w:r><w:t>样纸</w:t></w:r></w:p>"
                with self.assertRaisesRegex(ValueError, "多个"):
                    replace_once(make_xml(all_text), "样纸", "卡纸")

    def test_does_not_cross_field_bookmark_or_paragraph(self):
        xml = make_xml('<w:p><w:r><w:t>一</w:t></w:r><w:bookmarkStart w:id="1" w:name="m"/>'
                       '<w:r><w:t>轮</w:t></w:r></w:p><w:p><w:r><w:t>后记</w:t></w:r></w:p>')
        for text in ("一轮", "轮后"):
            with self.assertRaisesRegex(ValueError, "未找到"):
                replace_once(xml, text, "改")
        result = etree.fromstring(replace_once(xml, "后记", " 结语 "))
        node = result.findall(f".//{{{W}}}t")[-1]
        self.assertEqual(node.get("{http://www.w3.org/XML/1998/namespace}space"), "preserve")

    def test_ambiguous_overlapping_phrase(self):
        xml = make_xml("<w:p><w:r><w:t>aaaa</w:t></w:r></w:p>")
        with self.assertRaisesRegex(ValueError, "多个"):
            replace_once(xml, "aaa", "b")
