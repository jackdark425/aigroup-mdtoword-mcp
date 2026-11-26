import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from change_evidence import build_evidence
from comparison_report import write_report


class ChangeEvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.old = self.root / "before"
        self.new = self.root / "after"
        self.old.mkdir()
        self.new.mkdir()

    def images(self, left, right, marks=(), footer=False):
        for folder, n, mark in ((self.old, left, False), (self.new, right, True)):
            image = Image.new("RGB", (100, 100), "white")
            if footer:
                image.putpixel((n, 96), (0, 0, 0))
            if mark:
                for point in marks:
                    image.putpixel(point, (0, 0, 0))
            image.save(folder / f"page-{n}.png")

    def run_case(self, rows, old_pages=(), new_pages=()):
        with patch("change_evidence.layout", side_effect=[old_pages, new_pages]) as get_layout:
            evidence = build_evidence(rows, (self.old / "a.pdf", self.old),
                                      (self.new / "b.pdf", self.new), self.root)
        return evidence, get_layout.call_count

    def test_moved_value_only_matches_the_aligned_pair(self):
        self.images(2, 3, [(45, 50)], footer=True)
        def line(text, number):
            return 100, 100, [(10, 48, 70, 53, [text]), (1, 95, 4, 98, [str(number)])]
        pair = {"before": 2, "after": 3, "reasons": ["text", "visual"]}
        evidence, _ = self.run_case([pair], [line("首页", 1), line("27", 2)],
                                    [line("首页", 1), line("空页", 2), line("26", 3)])
        entry = evidence["2-3"]
        content = (self.root / entry["text"]).read_text()
        self.assertIn("-27", content)
        self.assertIn("+26", content)
        self.assertNotIn("\n+3\n", content)
        with Image.open(self.root / entry["visual"]) as image:
            self.assertNotEqual(image.getpixel((45, 50)), image.getpixel((75, 75)))
            self.assertEqual(image.getpixel((2, 96)), image.getpixel((75, 75)))
        data = {"pages": {"changed_pages": [pair], "aligned_pages": [pair], "before_pages": 2, "after_pages": 3},
                "before": {"name": "<script>alert(1)</script>"}, "page_evidence": evidence}
        html = write_report(data, self.root / "report.html").read_text()
        self.assertIn(f'href="{entry["text"]}"', html)
        self.assertIn(f'href="{entry["visual"]}"', html)
        self.assertNotIn("<script>", html)
        self.assertNotIn(str(self.root), html)

    def test_literal_margin_digit_survives_page_shift_in_text_and_visual_evidence(self):
        self.images(1, 2, marks=[(81, 96)])
        old = [(100, 100, [(80, 94, 86, 98, ["7"])])]
        new = [(100, 100, [(20, 40, 70, 54, ["Intro"])]),
               (100, 100, [(80, 94, 86, 98, ["8"])])]
        rows = [{"before": 1, "after": 2, "reasons": ["text", "visual"]}]
        evidence, _ = self.run_case(rows, old, new)
        entry = evidence["1-2"]
        diff = (self.root / entry["text"]).read_text()
        self.assertIn("-7", diff)
        self.assertIn("+8", diff)
        with Image.open(self.root / entry["visual"]) as image:
            self.assertNotEqual(image.getpixel((81, 96)), image.getpixel((5, 5)))

    def test_poppler_padded_page_names(self):
        self.images(2, 2, [(45, 50)])
        for folder in (self.old, self.new):
            (folder / "page-2.png").rename(folder / "page-02.png")
        evidence, _ = self.run_case([{"before": 2, "after": 2, "reasons": ["visual"]}])
        self.assertTrue((self.root / evidence["2-2"]["visual"]).is_file())

    def test_visual_only_does_not_invent_text_changes(self):
        self.images(1, 1, [(80, 40)])
        rows = [{"before": 1, "after": 1, "reasons": ["visual"]}]
        evidence, calls = self.run_case(rows)
        self.assertEqual(set(evidence["1-1"]), {"visual"})
        self.assertEqual(calls, 0)

    def test_url_only_and_unchanged_pages_create_no_evidence(self):
        rows = [{"before": 2, "after": 2, "reasons": ["external_links"]}]
        for case in (rows, []):
            self.assertEqual(self.run_case(case), ({}, 0))
        self.assertFalse((self.root / "evidence").exists())

    def test_larger_paper_highlights_new_white_margin(self):
        self.images(1, 1)
        Image.new("RGB", (110, 100), "white").save(self.new / "page-1.png")
        evidence, _ = self.run_case([{"before": 1, "after": 1, "reasons": ["page_dimensions"]}])
        with Image.open(self.root / evidence["1-1"]["visual"]) as image:
            self.assertEqual(image.size, (110, 100))
            self.assertNotEqual(image.getpixel((105, 40)), image.getpixel((50, 40)))


if __name__ == "__main__":
    unittest.main()
