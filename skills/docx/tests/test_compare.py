"""Functional regression cases for the local Word comparison skill."""

import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from lxml import etree
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from asset_comparison import compare_assets
from page_comparison import compare_pages
from preview_docx import poppler_tool


def render_sample(directory, name, content, keywords="word-comparison-test"):
    """Build PDF and PNG previews with body, footer, drawing and link cases."""
    folder = directory / name
    folder.mkdir()
    pdf = folder / "sample.pdf"
    canvas = Canvas(str(pdf), pagesize=(300, 400), invariant=True)
    canvas.setKeywords(keywords)
    for page in content:
        if "body" in page:
            canvas.drawString(35, 210, page["body"])
        if "footer" in page:
            canvas.drawCentredString(150, 12, page["footer"])
        if "graphic" in page:
            canvas.setFillColorRGB(*page["graphic"])
            canvas.rect(20, 9, 2, 2, fill=True, stroke=False)
        if "rule" in page:
            canvas.setStrokeColorRGB(*page["rule"])
            canvas.line(30, 28, 270, 28)
        if "logo" in page:
            canvas.setFillColorRGB(*page["logo"])
            canvas.rect(30, 18, 14, 14, fill=True, stroke=False)
        if "photo_y" in page:
            canvas.setFillColorRGB(0.2, 0.4, 0.8)
            canvas.rect(75, page["photo_y"], 14, 14, fill=True, stroke=False)
        if "header" in page:
            canvas.setFillColorRGB(0, 0, 0)
            canvas.drawString(20, 375, page["header"])
        if "uri" in page:
            canvas.linkURL(page["uri"], (35, 205, 110, 225), thickness=0)
        canvas.showPage()
    canvas.save()
    subprocess.run([poppler_tool("pdftoppm"), "-png", "-r", "72", str(pdf),
                    str(folder / "page")], check=True, capture_output=True)
    return pdf, folder


class ComparePagesTest(unittest.TestCase):
    def compare(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            before = render_sample(Path(tmp), "old", old)
            after = render_sample(Path(tmp), "new", new)
            return compare_pages(*before, *after)

    def test_empty_pdf_keywords_do_not_prevent_page_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            blank = render_sample(Path(tmp), "empty-metadata", [{}], keywords="")
            result = compare_pages(*blank, *blank)
            self.assertEqual(result["new_blank_pages"], [1])
            self.assertEqual(result["changed_pages"], [])

    def test_trailing_and_all_empty_pages(self):
        result = self.compare([{}], [{}, {}])
        self.assertEqual(result["new_blank_pages"], [1, 2])
        self.assertEqual(len(result["new_blank_pages_added"]), 1)
        self.assertEqual(result["changed_pages"], [])
        self.assertTrue(result["alignment"]["repeated_page_ambiguity"])

    def test_nonblank_page_becomes_blank(self):
        result = self.compare([{"body": "Title"}], [{}])
        self.assertEqual(result["pages_became_blank"], [1])
        self.assertEqual(result["new_blank_pages_added"], [])

    def test_sparse_text_and_small_footer_drawing(self):
        pages = [{"body": "7"}, {"body": "A"}, {"graphic": (1, 0, 0)}, {}]
        result = self.compare(pages, [*pages[:2], {"graphic": (0, 0, 1)}, {}])
        self.assertEqual(result["new_blank_pages"], [4])
        self.assertEqual([p["after"] for p in result["changed_pages"]], [3])

    def test_insert_with_renumbering_and_substantive_footer_edit(self):
        before = [{"body": "Start", "footer": "1"}, {"body": "Middle", "footer": "2"},
                  {"body": "End", "footer": "Internal"}]
        after = [before[0], {"footer": "2"}, {"body": "Middle", "footer": "3"},
                 {"body": "End", "footer": "Public"}]
        result = self.compare(before, after)
        self.assertEqual(result["added_pages"], [{"page": 2, "blank": True}])
        self.assertEqual(result["new_blank_pages_added"], [2])
        self.assertEqual([(p["before"], p["after"]) for p in result["changed_pages"]], [(3, 4)])
        self.assertEqual(result["removed_pages"], [])

    def test_blank_insert_among_pages_with_running_decoration(self):
        decoration = {"rule": (0.3, 0.3, 0.3), "logo": (0, 0.2, 0.3), "header": "Project"}
        before = [dict(decoration, body=body, footer=str(i))
                  for i, body in enumerate(("First", "Second", "Third"), 1)]
        after = [before[0], dict(decoration, footer="2"),
                 dict(before[1], footer="3"), dict(before[2], footer="4")]
        result = self.compare(before, after)
        self.assertEqual(result["added_pages"], [{"page": 2, "blank": True}])
        self.assertEqual(result["changed_pages"], [])

    def test_footer_drawing_and_boundary_content_are_preserved(self):
        decor = {"rule": (0.3, 0.3, 0.3), "logo": (0, 0.2, 0.3)}
        pages = [dict(decor, body="First", footer="1"), dict(decor, body="Second", footer="2"),
                 dict(decor, footer="3"), dict(decor, footer="4", photo_y=7),
                 dict(decor, footer="5", photo_y=46), dict(decor, footer="6", logo=(0.5, 0, 1)),
                 dict(decor, footer="Changed"), dict(decor, footer="77")]
        result = self.compare(pages, pages)
        self.assertEqual(result["new_blank_pages"], [3])
        revised = [*pages[:2],dict(pages[2], logo=(0.9, 0.2, 0)),*pages[3:]]
        changed = self.compare(pages, revised)
        self.assertIn("visual", changed["changed_pages"][0]["reasons"])
        self.assertEqual(changed["pages_became_nonblank"], [3])

    def test_edge_graphic_seen_only_once_among_three_body_pages_is_content(self):
        pages = [{"body": "A", "photo_y": 15}, {"body": "B"}, {"body": "C"}, {"photo_y": 15}]
        self.assertEqual(self.compare(pages, pages)["new_blank_pages"], [])

    def test_singleton_and_repeated_literal_margin_number_are_content(self):
        for pages in ([{"footer": "7"}], [{"body": "Body", "footer": "7"}, {"footer": "7"}]):
            result = self.compare(pages, pages)
            self.assertEqual(result["new_blank_pages"], [])

    def test_retarget_hyperlink_without_pixel_change(self):
        result = self.compare([{"body": "Source", "uri": "https://example.invalid/a"}],
                              [{"body": "Source", "uri": "https://example.invalid/b"}])
        self.assertEqual(result["changed_pages"][0]["reasons"], ["external_links"])


class CompareAssetsTest(unittest.TestCase):
    def test_orphan_resources_and_preserved_link_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = (Path(tmp) / name for name in ("before.docx", "after.docx"))
            doc = Document()
            pixel = io.BytesIO()
            Image.new("RGB", (8, 8), "navy").save(pixel, "PNG")
            pixel.seek(0)
            doc.add_picture(pixel)
            paragraph = doc.add_paragraph()
            link = OxmlElement("w:hyperlink")
            rel = doc.part.relate_to("https://example.invalid/source", RT.HYPERLINK, is_external=True)
            link.set(qn("r:id"), rel)
            run = paragraph.add_run("Source")
            link.append(run._r)
            paragraph._p.append(link)
            doc.save(before)

            with ZipFile(before) as src, ZipFile(after, "w") as dst:
                for item in src.infolist():
                    data = src.read(item)
                    if item.filename == "word/document.xml":
                        root = etree.fromstring(data)
                        drawing = next(root.iter(qn("w:drawing")))
                        drawing.getparent().remove(drawing)
                        hyperlink = next(root.iter(qn("w:hyperlink")))
                        hyperlink.getparent().replace(hyperlink, hyperlink[0])
                        data = etree.tostring(root)
                    dst.writestr(item, data)

            result = compare_assets(before, after)
            self.assertEqual(result["before"]["image_instances"], 1)
            self.assertEqual(result["after"]["image_instances"], 0)
            self.assertEqual(len(result["images"]["removed"]), 1)
            self.assertFalse(result["images"]["changed_content"])
            self.assertEqual(result["hyperlinks"]["removed"][0]["text"], "Source")
            self.assertEqual(result["after"]["hyperlinks"], 0)
            self.assertEqual(Document(after).paragraphs[-1].text, "Source")


if __name__ == "__main__":
    unittest.main()
