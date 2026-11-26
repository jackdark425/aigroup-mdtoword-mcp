import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import accept_changes as ac


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
INLINE = ('<w:commentRangeStart w:id="9"/>'
          '<w:del w:id="0"><w:r><w:delText>旧</w:delText></w:r></w:del>'
          '<w:ins w:id="1"><w:r><w:rPr><w:b/></w:rPr><w:t>新</w:t></w:r></w:ins>'
          '<w:commentRangeEnd w:id="9"/><w:r><w:commentReference w:id="9"/></w:r>')
COMPLEX = '<w:pPr><w:rPr><w:del w:id="3"/></w:rPr></w:pPr><w:r><w:t>前</w:t></w:r>'
CLEAN = '<w:r><w:t>已接受</w:t></w:r>'


def make_sample(path, text, footer=None):
    with ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="link" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.invalid/review" TargetMode="External"/><Relationship Id="pic" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/keep"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body><w:p>{text}</w:p></w:body></w:document>')
        if footer:
            z.writestr("word/footer1.xml", f'<w:ftr xmlns:w="{W}"><w:p>{footer}</w:p></w:ftr>')
        z.writestr("word/media/keep", b"ordinary test payload")
        z.writestr("word/comments.xml", f'<w:comments xmlns:w="{W}"><w:comment w:id="9"/></w:comments>')


class AcceptTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.source = self.root / "source.docx"
        self.output = self.root / "existing.docx"
        self.output.write_bytes(b"previous result")

    def test_accepts_inline_in_all_stories_preserving_anchors_and_untouched_parts(self):
        make_sample(self.source, INLINE, INLINE)
        with patch.object(ac.subprocess, "run", side_effect=AssertionError("Inline acceptance started a renderer")):
            self.assertFalse(ac.accept_changes(str(self.source), str(self.output))[1].startswith("Error"))
        with ZipFile(self.source) as src, ZipFile(self.output) as out:
            self.assertEqual(out.read("word/comments.xml"), src.read("word/comments.xml"))
            self.assertEqual(out.read("word/media/keep"), src.read("word/media/keep"))
            for name in ("word/document.xml", "word/footer1.xml"):
                root = etree.fromstring(out.read(name))
                self.assertEqual(root.xpath("//w:t/text()", namespaces=NS), ["新"])
                self.assertEqual(root.xpath("count(//w:ins | //w:del | //w:delText)", namespaces=NS), 0)
                self.assertEqual([etree.QName(e).localname for e in root.xpath("//w:p/*", namespaces=NS)],
                                 ["commentRangeStart", "r", "commentRangeEnd", "r"])
                self.assertTrue(root.xpath("//w:r/w:rPr/w:b", namespaces=NS))

    @patch.object(ac.shutil, "which", return_value="soffice")
    def test_timeout_keeps_existing_destination(self, _which):
        make_sample(self.source, COMPLEX)
        with patch.object(ac.subprocess, "run", side_effect=subprocess.TimeoutExpired("soffice", 30)):
            message = ac.accept_changes(str(self.source), str(self.output))[1]
            self.assertTrue(message.startswith("Error"))
            self.assertIn("timed out", message)
        self.assertEqual(self.output.read_bytes(), b"previous result")

    @patch.object(ac.shutil, "which", return_value="soffice")
    def test_false_success_from_unmodified_macro_is_rejected(self, _which):
        make_sample(self.source, COMPLEX)
        with patch.object(ac.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            self.assertTrue(ac.accept_changes(str(self.source), str(self.output))[1].startswith("Error"))
        self.assertEqual(self.output.read_bytes(), b"previous result")

    def test_no_revisions_is_identical_and_same_file_is_rejected(self):
        make_sample(self.source, CLEAN)
        with patch.object(ac.subprocess, "run", side_effect=AssertionError("Unnecessary conversion")):
            self.assertFalse(ac.accept_changes(str(self.source), str(self.output))[1].startswith("Error"))
            self.assertTrue(ac.accept_changes(str(self.source), str(self.source))[1].startswith("Error"))
        self.assertEqual(self.source.read_bytes(), self.output.read_bytes())

    def test_output_extension_is_protected(self):
        make_sample(self.source, CLEAN)
        unrelated = self.root / "table.xlsx"
        unrelated.write_bytes(b"my spreadsheet")
        self.assertTrue(ac.accept_changes(str(self.source), str(unrelated))[1].startswith("Error"))
        self.assertEqual(unrelated.read_bytes(), b"my spreadsheet")

    @patch.object(ac.shutil, "which", return_value="soffice")
    def test_complex_result_rejects_lost_opc_text_image_or_link(self, _which):
        extra = ('<w:hyperlink xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="link"><w:r><w:t>示例</w:t></w:r></w:hyperlink>'
                 '<w:r><w:drawing><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:embed="pic"/></w:drawing></w:r>')
        make_sample(self.source, COMPLEX + extra)
        for scenario, body in [("opc", CLEAN), ("text", extra), ("link", '<w:r><w:t>前示例</w:t></w:r>' + extra[extra.index("<w:r><w:drawing"):]),
                               ("picture", '<w:r><w:t>前</w:t></w:r>' + extra.split("<w:r><w:drawing")[0])]:
            with self.subTest(scenario=scenario):
                def damage(staged, profile):
                    if scenario == "opc":
                        with ZipFile(staged, "w") as z:
                            z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body/></w:document>')
                    else:
                        make_sample(staged, body)
                with patch.object(ac, "run_libreoffice", side_effect=damage):
                    self.assertTrue(ac.accept_changes(str(self.source), str(self.output))[1].startswith("Error"))
                self.assertEqual(self.output.read_bytes(), b"previous result")

    def test_intentional_deletion_of_entire_row_with_image_and_link(self):
        alive = '<w:r><w:t>保留行</w:t></w:r>'
        picture = '<w:r><w:drawing><a:blip xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:embed="pic"/></w:drawing></w:r>'
        link = '<w:hyperlink xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="link"><w:r><w:t>已删除记录</w:t></w:r></w:hyperlink>'
        row = '</w:p><w:tbl><w:tr><w:trPr><w:del w:id="7"/></w:trPr><w:tc><w:p>' + link + picture + '</w:p></w:tc></w:tr></w:tbl><w:p>'
        make_sample(self.source, alive + row)
        with patch.object(ac, "run_libreoffice", side_effect=lambda staged, _: make_sample(staged, alive)):
            self.assertFalse(ac.accept_changes(str(self.source), str(self.output))[1].startswith("Error"))

    def test_damaged_picture_causes_failure_when_no_revisions_remain(self):
        make_sample(self.source, CLEAN)
        data = self.source.read_bytes().replace(b"ordinary test", b"changed! test")
        self.source.write_bytes(data)
        message = ac.accept_changes(str(self.source), str(self.output))[1]
        self.assertTrue(message.startswith("Error"))
        self.assertEqual(self.output.read_bytes(), b"previous result")

    @patch.object(ac.shutil, "which", return_value="soffice")
    def test_independent_profiles_for_concurrent_complex_operations(self, _which):
        make_sample(self.source, COMPLEX)
        profiles = set()
        def run(command, **kwargs):
            profiles.add(next(a for a in command if a.startswith("-env:UserInstallation=")))
            return subprocess.CompletedProcess([], 0, "", "")
        with patch.object(ac.subprocess, "run", side_effect=run), ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda i: ac.accept_changes(str(self.source), str(self.root / f"out{i}.docx")), range(2)))
        self.assertEqual(len(profiles), 2)
        self.assertTrue(all(msg.startswith("Error") for _, msg in statuses))


if __name__ == "__main__":
    unittest.main()
