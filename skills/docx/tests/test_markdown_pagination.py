import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
BREAK = "<!-- pagebreak -->"


@unittest.skipUnless(shutil.which("node"), "Markdown conversion requires Node.js")
class MarkdownPaginationTest(unittest.TestCase):
    def blocks(self, root, parts, script="markdown_offline.mjs"):
        source = root / "input.md"
        result = root / "result.docx"
        source.write_text("\n\n".join(parts), encoding="utf-8")
        subprocess.run(["node", str(SCRIPTS / script), str(source), str(result)],
                       capture_output=True, check=True)
        with ZipFile(result) as package:
            body = ET.fromstring(package.read("word/document.xml")).find(W + "body")
        return [node for node in body if node.tag != W + "sectPr"]

    def test_page_break_is_on_next_heading_or_paragraph(self):
        with tempfile.TemporaryDirectory() as folder:
            for next_block in ("## 新标题", "新段落"):
                with self.subTest(next_block=next_block):
                    blocks = self.blocks(Path(folder), ["旧内容", BREAK, next_block])
                    self.assertEqual(len(blocks), 2)
                    self.assertIsNotNone(blocks[1].find(f"{W}pPr/{W}pageBreakBefore"))
                    self.assertIsNone(blocks[1].find(f".//{W}br"))

    def test_rich_formula_and_native_page_break(self):
        checkout = SCRIPTS.parents[2]
        preferred = os.environ.get("AIGROUP_MDTOWORD_ROOT")
        roots = [Path(preferred)] if preferred else [checkout, Path.home() / "codex/aigroup-mdtoword-mcp"]
        if not any((root / "dist/converter/markdown.js").is_file() for root in roots):
            self.skipTest("Full formula converter is optional")
        with tempfile.TemporaryDirectory() as folder:
            blocks = self.blocks(Path(folder), ["公式 $x^2$", BREAK, "## 验算"], "markdown_to_word.mjs")
        self.assertEqual(len(blocks), 2)
        math = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
        self.assertIsNotNone(blocks[0].find(f".//{math}oMath"))
        self.assertIsNotNone(blocks[1].find(f"{W}pPr/{W}pageBreakBefore"))

    def test_edge_and_repeated_markers_keep_intentional_pages(self):
        with tempfile.TemporaryDirectory() as folder:
            blocks = self.blocks(Path(folder), [BREAK, "甲", BREAK, BREAK, "乙", BREAK])
        hard_breaks = [b for b in blocks if b.find(f".//{W}br[@{W}type='page']") is not None]
        self.assertEqual(len(hard_breaks), 4)

    def test_break_before_table_uses_tiny_following_page_anchor(self):
        with tempfile.TemporaryDirectory() as folder:
            blocks = self.blocks(Path(folder), ["甲", BREAK, "| 表头 |\n| --- |\n| 乙 |", BREAK, "丙"])
        self.assertEqual([b.tag for b in blocks], [W+"p", W+"p", W+"tbl", W+"p"])
        self.assertIsNotNone(blocks[1].find(f"{W}pPr/{W}pageBreakBefore"))
        self.assertEqual(blocks[1].find(f"{W}pPr/{W}spacing").get(W+"line"), "1")
        self.assertIsNotNone(blocks[-1].find(f"{W}pPr/{W}pageBreakBefore"))
