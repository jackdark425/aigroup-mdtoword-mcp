"""Align two sets of rendered Word pages and compare their appearance and link targets."""

from collections import Counter
import csv
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
from itertools import groupby
import io
from math import ceil, floor
from pathlib import Path
import re
import subprocess
import unicodedata

from PIL import Image, ImageChops, ImageDraw, ImageStat
from pypdf import PdfReader

from preview_docx import poppler_tool


# Only a whole, isolated line in a page margin qualifies as a page number.
ROMAN_VALUES = dict(zip("ivxlcdm", (1, 5, 10, 50, 100, 500, 1000)))
NUMERAL = r"(?:[0-9０-９]+|[ivxlcdm]+)"
PAGINATION = re.compile(
    rf"[-–—·]*\s*(?:第\s*|page\s+)?(?P<current>{NUMERAL})\s*(?:页)?"
    rf"(?:\s*[,，/]?\s*(?:共|of|/)\s*{NUMERAL}\s*页?)?\s*[-–—·]*", re.I)


@dataclass
class Page:
    number: int
    text: str
    full_hash: bytes
    body_hash: bytes
    size: tuple
    thumbnail: Image.Image
    links: tuple
    blank: bool


def layout(pdf):
    # The TSV form retains empty pages and coordinates without serializing PDF metadata.
    proc = subprocess.run([poppler_tool("pdftotext"), "-tsv", "-enc", "UTF-8", str(pdf), "-"],
                          capture_output=True, check=True, encoding="utf-8", timeout=150)
    pages = []
    for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] == "1":
            lines = []
            pages.append((float(row["width"]), float(row["height"]), lines))
        elif row["level"] == "4":
            words = []
            x, y, w, h = (float(row[k]) for k in ("left", "top", "width", "height"))
            lines.append((x, y, x + w, y + h, words))
        elif row["level"] == "5":
            words.append(row["text"])
    return pages


def link_targets(pdf):
    reader = PdfReader(str(pdf))
    pages = []
    for page in reader.pages:
        annotations = []
        refs = page.get("/Annots")
        for ref in refs.get_object() if refs else ():
            obj = ref.get_object()
            action = obj.get("/A")
            action = action.get_object() if action else {}
            if obj.get("/Subtype") == "/Link" and action.get("/URI"):
                rect = tuple(round(float(x), 2) for x in obj.get("/Rect", []))
                annotations.append((str(action["/URI"]), rect))
        pages.append(tuple(sorted(annotations)))
    return pages


def running_number_lines(positions):
    """Accept margin numerals only when the printed and physical page indices advance together."""
    groups = {}
    numeric = set()
    for page, (width, height, lines) in enumerate(positions):
        for index, (x0, y0, x1, y1, words) in enumerate(lines):
            if not (y1 < height * .12 or y0 > height * .87):
                continue
            line = unicodedata.normalize("NFKC", " ".join(words).strip())
            match = PAGINATION.fullmatch(line)
            if not match:
                continue
            numeric.add((page, index))
            current = match["current"].lower()
            if current.isdecimal():
                if len(current) > 9:  # A long numeric identifier is not a page index.
                    continue
                printed = int(current)
            else:
                values = [ROMAN_VALUES[c] for c in current]
                printed = sum(-value if value < following else value
                              for value, following in zip(values, values[1:] + [0]))
            center = (x0 + x1) / 2
            x = x0 if center < width * .4 else x1 if center > width * .6 else center
            key = (width, height, round(x), round(y0), printed - page,
                   line[:match.start("current")].lower(), line[match.end("current"):].lower())
            groups.setdefault(key, []).append((page, index))
    running = {item for group in groups.values() if len({p for p, _ in group}) > 1 for item in group}
    return running, numeric - running


def margin_marks(ink, top, bottom, from_bottom=False):
    """Keep the exact colors and coordinates of each band of ink, measured from the edge."""
    band = ink.crop((0, top, ink.width, bottom))
    rows = band.getprojection()[1]
    marks = []
    for present, group in groupby(enumerate(rows), key=lambda row: bool(row[1])):
        if present:
            rows_in_band = [y for y, _ in group]
            first, end = rows_in_band[0], rows_in_band[-1] + 1
            pixels = band.crop((0, first, band.width, end))
            marks.append((top + first, top + end, sha256(pixels.tobytes()).digest()))
    return tuple(reversed(marks)) if from_bottom else tuple(marks)


def load_pages(pdf, folder):
    positions = layout(pdf)
    links = link_targets(pdf)
    images = sorted(folder.glob("page-*.png"), key=lambda p: int(p.stem[5:]))
    if not images or len(images) != len(positions) or len(links) != len(positions):
        raise ValueError(f"PDF 页数与逐页图片不一致：{pdf}")
    pages = []
    running, literal_numbers = running_number_lines(positions)
    reference_margins = {}
    candidates = []
    for number, (png, pos, annotations) in enumerate(zip(images, positions, links), 1):
        if int(png.stem[5:]) != number:
            raise ValueError(f"缺少第 {number} 页预览：{folder}")
        with Image.open(png) as raw:
            image = raw.convert("RGB")
        full_hash = sha256(image.tobytes()).digest()
        draw = ImageDraw.Draw(image)
        width, height, lines = pos
        scale_x, scale_y = image.width / width, image.height / height
        body_text = []
        has_body_text = False
        has_literal_number = False
        for index, (x0, y0, x1, y1, words) in enumerate(lines):
            position = (number - 1, index)
            if position in running:
                # Mask only the glyph box; other content in the same footer is compared.
                draw.rectangle((floor(x0 * scale_x)-2, floor(y0 * scale_y)-2,
                                ceil(x1 * scale_x)+2, ceil(y1 * scale_y)+2), fill="white")
            else:
                body_text.extend(words)
                has_body_text |= bool(words) and y1 >= height * .12 and y0 <= height * .87
                has_literal_number |= position in literal_numbers
        body_hash = sha256(image.tobytes()).digest()
        text = " ".join(" ".join(body_text).split())
        # Margin recognition affects only blank classification. Leave the page comparison
        # hashes and thumbnail intact so a changed running logo still registers as a visual edit.
        ink = ImageChops.invert(image)
        top, bottom = floor(image.height * .12), ceil(image.height * .87)
        has_body = has_body_text or ink.crop((0, top, image.width, bottom)).getbbox() is not None
        blank = not text and ink.getbbox() is None
        if not blank:
            margins = (margin_marks(ink, 0, top), margin_marks(ink, bottom, image.height, True))
            if has_body:
                reference_margins.setdefault(image.size, []).append(margins)
            elif not has_literal_number and any(margins):
                candidates.append((number - 1, margins))
        pages.append(Page(number, text, full_hash, body_hash, image.size,
                          image.resize((48, 64), Image.Resampling.BILINEAR), annotations, blank))
    for index, (header, footer) in candidates:
        references = reference_margins.get(pages[index].size, [])
        # A body title may also fall in the margin band, farther inward than the running
        # header. Compare the outer marks in order; never simply discard the whole margin.
        matches = sum(h[:len(header)] == header and f[:len(footer)] == footer for h, f in references)
        pages[index].blank = matches > 0 and matches >= min(2, len(references))
    return pages


def similarity(a, b):
    if a.body_hash == b.body_hash and a.size == b.size:
        return 1.0
    if a.blank != b.blank:
        return 0.0
    diff = ImageChops.difference(a.thumbnail, b.thumbnail)
    visual = 1 - sum(ImageStat.Stat(diff).mean) / (3 * 255)
    if not a.text and not b.text:
        return visual
    text = SequenceMatcher(None, a.text, b.text).ratio()
    return .7 * text + .3 * visual


def align_segment(old, new):
    """Between exact visual anchors, prefer similar pages while preserving order."""
    if not old or not new:
        return [(p, None) for p in old] + [(None, p) for p in new]
    if len(old) == len(new) == 1:
        return [(old[0], new[0])]
    n, m = len(old), len(new)
    scores = [[0.] * (m + 1) for _ in range(n + 1)]
    moves = [bytearray(m + 1) for _ in range(n + 1)]
    for i, a in enumerate(old, 1):
        for j, b in enumerate(new, 1):
            # Favor preserving useful matches even when both pages are heavily edited.
            match = scores[i-1][j-1] + .1 + similarity(a, b)
            delete, insert = scores[i-1][j], scores[i][j-1]
            best = max(match, delete, insert)
            scores[i][j] = best
            moves[i][j] = 0 if best == match else (1 if best == delete else 2)
    pairs = []
    while n or m:
        if not m or (n and moves[n][m] == 1):
            n -= 1
            pairs.append((old[n], None))
        elif not n or moves[n][m] == 2:
            m -= 1
            pairs.append((None, new[m]))
        else:
            n -= 1
            m -= 1
            pairs.append((old[n], new[m]))
    return pairs[::-1]


def align(old, new):
    keys_old = [(p.size, p.body_hash) for p in old]
    keys_new = [(p.size, p.body_hash) for p in new]
    anchors = SequenceMatcher(None, keys_old, keys_new, autojunk=False)
    pairs = []
    for kind, i, j, k, l in anchors.get_opcodes():
        if kind == "equal":
            pairs.extend(zip(old[i:j], new[k:l]))
        else:
            pairs.extend(align_segment(old[i:j], new[k:l]))
    counts_old, counts_new = Counter(keys_old), Counter(keys_new)
    ambiguous = any(counts_new[key] and count != counts_new[key] and max(count, counts_new[key]) > 1
                    for key, count in counts_old.items())
    return pairs, ambiguous


def compare_pages(before_pdf, before_dir, after_pdf, after_dir):
    before = load_pages(Path(before_pdf), Path(before_dir))
    after = load_pages(Path(after_pdf), Path(after_dir))
    added, removed, changed, aligned = [], [], [], []
    pairs, duplicates = align(before, after)
    for a, b in pairs:
        if a is None:
            added.append({"page": b.number, "blank": b.blank})
            continue
        if b is None:
            removed.append({"page": a.number, "blank": a.blank})
            continue
        reasons = []
        if a.text != b.text:
            reasons.append("text")
        if a.size != b.size:
            reasons.append("page_dimensions")
        elif a.body_hash != b.body_hash:
            reasons.append("visual")
        elif a.full_hash != b.full_hash and a.number == b.number and len(before) == len(after):
            reasons.append("visual")
        if a.links != b.links:
            reasons.append("external_links")
        if a.blank != b.blank:
            reasons.append("blank_state")
        row = {"before": a.number, "after": b.number, "before_blank": a.blank,
               "after_blank": b.blank, "reasons": reasons}
        aligned.append(row)
        if reasons:
            changed.append(row)
    return {
        "before_pages": len(before), "after_pages": len(after),
        "changed_pages": changed, "added_pages": added, "removed_pages": removed,
        "old_blank_pages": [p.number for p in before if p.blank],
        "new_blank_pages": [p.number for p in after if p.blank],
        "new_blank_pages_added": [p["page"] for p in added if p["blank"]],
        "pages_became_blank": [p["after"] for p in changed if p["after_blank"] and not p["before_blank"]],
        "pages_became_nonblank": [p["after"] for p in changed if p["before_blank"] and not p["after_blank"]],
        "aligned_pages": aligned,
        "alignment": {"repeated_page_ambiguity": duplicates, "external_link_annotations": True},
    }
