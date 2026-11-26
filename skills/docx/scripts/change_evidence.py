"""Write portable evidence only for changes found on corresponding rendered pages."""

from difflib import unified_diff
from math import ceil, floor

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from page_comparison import layout, running_number_lines


def _document_lines(pdf):
    pages = layout(pdf)
    running, _ = running_number_lines(pages)
    return [_lines_and_numbers(page, index, running) for index, page in enumerate(pages)]


def _lines_and_numbers(page, page_index, running):
    width, height, lines = page
    body, page_numbers = [], []
    for line_index, (x0, y0, x1, y1, words) in enumerate(lines):
        text = " ".join(" ".join(words).split())
        if (page_index, line_index) in running:
            page_numbers.append((x0 / width, y0 / height, x1 / width, y1 / height))
        elif text:
            body.append(text)
    return body, page_numbers


def _read_image(pages, page, omit):
    with Image.open(pages[page]) as source:
        image = source.convert("RGB")
    draw = ImageDraw.Draw(image)
    for left, top, right, bottom in omit:
        draw.rectangle((floor(left*image.width)-2, floor(top*image.height)-2,
                        ceil(right*image.width)+2, ceil(bottom*image.height)+2), fill="white")
    return image


def _highlight(before, after, target):
    width, height = max(before.width, after.width), max(before.height, after.height)
    canvas_size = width, height
    # A missing strip of paper must stay distinguishable even on an all-white page.
    masks = []
    canvases = []
    for image in (before, after):
        coverage = Image.new("L", canvas_size)
        coverage.paste(255, (0, 0, image.width, image.height))
        masks.append(coverage)
        canvas = Image.new("RGB", canvas_size, "white")
        canvas.paste(image)
        canvases.append(canvas)
    delta = ImageChops.difference(*canvases)
    red, green, blue = delta.split()
    changes = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    changes = ImageChops.lighter(changes, ImageChops.difference(*masks))
    if changes.getbbox() is None:
        return False
    mask = changes.point([0] + [255]*255).filter(ImageFilter.MaxFilter(5))
    background = ImageOps.colorize(ImageOps.grayscale(canvases[1]), "#747c85", "white")
    marked = ImageOps.colorize(ImageOps.grayscale(canvases[1]), "#961945", "#ffbb59")
    Image.composite(marked, background, mask).save(target)
    return True


def build_evidence(changed_rows, before_preview, after_preview, output):
    """Return relative image/text paths keyed by the two original alignment indices."""
    result = {}
    page_layouts = None
    image_paths = None
    for row in changed_rows:
        left, right, reasons = row["before"], row["after"], row["reasons"]
        text_changed = "text" in reasons
        visual_changed = bool({"visual", "page_dimensions"} & set(reasons))
        if not text_changed and not visual_changed:
            continue
        old_lines, new_lines, omit_old, omit_new = [], [], [], []
        if text_changed or left != right:
            if page_layouts is None:
                page_layouts = (_document_lines(before_preview[0]), _document_lines(after_preview[0]))
            old_lines, omit_old = page_layouts[0][left-1]
            new_lines, omit_new = page_layouts[1][right-1]
        folder = output / "evidence"
        folder.mkdir(exist_ok=True)
        key = f"{left}-{right}"
        files = {}
        if text_changed:
            delta = list(unified_diff(old_lines, new_lines, fromfile=f"改前第 {left} 页",
                                      tofile=f"改后第 {right} 页", n=2, lineterm=""))
            if delta:
                target = folder / f"page-{key}.txt"
                target.write_text("\n".join(delta) + "\n", encoding="utf-8")
                files["text"] = target.relative_to(output).as_posix()
        if visual_changed:
            # After an insertion the automatic footer number differs by design.
            if image_paths is None:
                image_paths = [{int(p.stem[5:]): p for p in folder.glob("page-*.png")}
                               for folder in (before_preview[1], after_preview[1])]
            old = _read_image(image_paths[0], left, omit_old if left != right else ())
            new = _read_image(image_paths[1], right, omit_new if left != right else ())
            target = folder / f"page-{key}.png"
            if _highlight(old, new, target):
                files["visual"] = target.relative_to(output).as_posix()
        if files:
            result[key] = files
    return result
