"""Replace one uniquely identifiable phrase in ordinary Word body/table text."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import tempfile
from zipfile import BadZipFile, ZipFile

from lxml import etree


def paragraph_text(body, w):
    """Return visible text and editable run groups, without traversing other stories."""
    hidden = {w + tag for tag in ("del", "moveFrom")}
    wrappers = {w + tag for tag in ("ins", "moveTo", "sdt", "fldSimple", "hyperlink", "drawing", "pict")}
    depth = 0
    for paragraph in body.iter(w + "p"):
        ancestors = {node.tag for node in paragraph.iterancestors()}
        if hidden & ancestors:
            continue
        protected_paragraph = bool(wrappers & ancestors)
        field_depth = 0 if protected_paragraph else depth
        visible, groups = [], []
        group = None
        walk = etree.iterwalk(paragraph, events=("start",))
        for _, node in walk:
            if node is paragraph:
                continue
            if node.tag in {w + "rPr", w + "pPr"}:
                walk.skip_subtree()
                continue
            if node.tag in hidden:
                group = None
                walk.skip_subtree()
                continue
            if node.tag == w + "p" or node.tag in {w + "drawing", w + "pict", w + "object"}:
                # Embedded text boxes have their own paragraphs and field state.
                visible.append("\0")
                group = None
                walk.skip_subtree()
                continue
            if node.tag == w + "t" and node.text:
                visible.append(node.text)
                run = node.getparent()
                if (not protected_paragraph and not field_depth and run.tag == w + "r"
                        and run.getparent() is paragraph
                        and run.find(w + "rPr/" + w + "rPrChange") is None):
                    if group is None:
                        group = []
                        groups.append(group)
                    group.append(node)
                    continue
            if node.tag == w + "r" and node.getparent() is paragraph:
                continue
            group = None
            if node.tag == w + "fldChar":
                kind = node.get(w + "fldCharType")
                if kind == "begin":
                    field_depth += 1
                elif kind == "end":
                    field_depth = max(0, field_depth - 1)
            elif node.tag in {w + "tab", w + "br", w + "cr", w + "sym"}:
                visible.append("\0")
        if not protected_paragraph:
            depth = field_depth
        yield "".join(visible), groups


def replace_once(xml, old, new):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
    root = etree.fromstring(xml, parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("Word 主文档含 DTD，无法处理。")
    w = "{" + etree.QName(root).namespace + "}"
    body = root.find(w + "body")
    if body is None or not old or any(c in old + new for c in "\n\r\t"):
        raise ValueError("请输入一个段落内可唯一定位的普通文本。")
    match = None
    seen = False
    for text, groups in paragraph_text(body, w):
        start = text.find(old)
        if start < 0:
            continue
        if seen or text.find(old, start + 1) >= 0:
            raise ValueError("找到多个匹配，请提供更长且唯一的原文。")
        seen = True
        for group in groups:
            offset = "".join(node.text for node in group).find(old)
            if offset >= 0:
                match = group, offset
                break
    if match is None:
        raise ValueError("未找到唯一可编辑的正文文本；超链接、域和修订等受保护元素需定向编辑。")

    nodes, start = match
    end, position, left = start + len(old), 0, new
    for node in nodes:
        value = node.text
        next_position = position + len(value)
        if position < end and next_position > start:
            lo = max(0, start - position)
            hi = min(len(value), end - position)
            count = hi - lo if next_position < end else len(left)
            node.text = value[:lo] + left[:count] + value[hi:]
            left = left[count:]
            if node.text[:1].isspace() or node.text[-1:].isspace():
                node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        position = next_position
    tree = root.getroottree()
    prolog = xml.lstrip().startswith(b"<?xml")
    options = {"standalone": tree.docinfo.standalone} if prolog else {}
    return etree.tostring(tree, encoding=tree.docinfo.encoding or "UTF-8",
                          xml_declaration=prolog, **options)


def edit(source, destination, old, new):
    source, destination = source.resolve(strict=True), destination.resolve()
    if destination.exists():
        raise FileExistsError(f"输出已存在，请选择新的文件名：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix="word-edit-") as tmp:
        staged = Path(tmp) / "edited.docx"
        with ZipFile(source) as original:
            part = "word/document.xml"
            if original.namelist().count(part) != 1:
                raise ValueError("Word 主文档缺失或重复。")
            patched = replace_once(original.read(part), old, new)
            with ZipFile(staged, "w") as revised:
                revised.comment = original.comment
                for info in original.infolist():
                    if info.filename == part:
                        revised.writestr(info, patched)
                    else:
                        with original.open(info) as src, revised.open(info, "w") as dst:
                            shutil.copyfileobj(src, dst)
        try:
            os.link(staged, destination)
        except FileExistsError:
            raise
        except OSError:
            with staged.open("rb") as src, destination.open("xb") as out:
                try:
                    shutil.copyfileobj(src, out)
                except BaseException:
                    out.close()
                    with suppress(FileNotFoundError):
                        destination.unlink()
                    raise
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--compare", action="store_true", help="保存修订稿后核对两个版本")
    parser.add_argument("--output-root", type=Path, help="核对报告目录，默认是修订稿的上级目录")
    opts = parser.parse_args()
    if opts.output_root is not None and not opts.compare:
        parser.error("--output-root 需和 --compare 一起使用")
    try:
        saved = edit(opts.before, opts.after, opts.old, opts.new)
    except (OSError, ValueError, KeyError, BadZipFile, etree.Error) as exc:
        parser.exit(1, f"修订未完成：{exc}\n")
    if opts.compare:
        try:
            from compare_docx import compare
            output = compare(opts.before, saved, opts.output_root or saved.parent, 120)
        except Exception as exc:
            parser.exit(1, f"修订稿已保存：{saved}。核对未完成：{exc}。可用 compare_docx.py 对原稿和已保存的修订稿单独重试。\n")
        print(json.dumps({"document": str(saved), "report": str(output / "核对报告.html"),
                          "json": str(output / "comparison.json")}, ensure_ascii=False))
    else:
        print(saved)
