"""Track one uniquely identified body/table replacement and optionally anchor a Word comment."""
import argparse
import os
import shutil
import tempfile
from copy import copy, deepcopy
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from lxml import etree as ET

from edit_text import paragraph_text
from office.helpers import opc_target


DOCUMENT = "word/document.xml"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
COMMENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def read_xml(archive, name):
    root = ET.fromstring(archive.read(name), ET.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError(f"无法编辑含 DTD 的文档部件：{name}")
    return root


def find_range(doc, w, old):
    """Return adjacent, plain runs and the start offset within the first run."""
    match = None
    seen = False
    for visible, groups in paragraph_text(doc.find(w + "body"), w):
        offset = visible.find(old)
        if offset < 0:
            continue
        if seen or visible.find(old, offset + 1) >= 0:
            raise ValueError("原文匹配多处，请提供一个段落内唯一的原文。")
        seen = True
        for group in groups:
            value = "".join(node.text for node in group)
            offset = value.find(old)
            if offset < 0:
                continue
            runs = list(dict.fromkeys(node.getparent() for node in group))
            start = offset
            selected = []
            for run in runs:
                length = sum(len(t.text or "") for t in run.findall(w + "t"))
                if offset < length and offset + len(old) > 0:
                    if not selected:
                        start = offset
                    selected.append(run)
                offset -= length
            if not selected:
                continue
            parent = selected[0].getparent()
            if (list(parent)[parent.index(selected[0]):parent.index(selected[-1])+1] != selected
                    or any(n.tag not in (w+"t", w+"rPr") for run in selected for n in run)
                    or any(n.tag not in {w+"tbl", w+"tr", w+"tc", w+"body", w+"document"}
                           for n in parent.iterancestors())):
                continue
            match = selected, start
    if not match:
        raise ValueError("找不到唯一可编辑的普通文本，或原文涉及域、链接、批注边界及其他复杂格式。")
    return match


def text_run(template, w, text, tag="t"):
    run = deepcopy(template)
    for old in run.findall(w + "t"):
        run.remove(old)
    node = ET.SubElement(run, w + tag)
    node.text = text
    if text[:1].isspace() or text[-1:].isspace():
        node.set(XML_SPACE, "preserve")
    return run


def insert_review(runs, offset, old, new, w, author, date, revision_id, comment_id):
    parent = runs[0].getparent()
    index = parent.index(runs[0])
    attrs = {w+"author": author, w+"date": date, w+"id": str(revision_id)}
    deleted = ET.Element(w + "del", attrs)
    inserted = ET.Element(w + "ins", {**attrs, w+"id": str(revision_id+1)})
    before, after = [], []
    old_left, new_left = len(old), new
    for run in runs:
        text = "".join(t.text or "" for t in run.findall(w + "t"))
        end = min(len(text), offset + old_left)
        snippet = text[offset:end]
        if offset:
            before.append(text_run(run, w, text[:offset]))
        if end < len(text):
            after.append(text_run(run, w, text[end:]))
        deleted.append(text_run(run, w, snippet, "delText"))
        old_left -= len(snippet)
        count = len(snippet) if old_left else len(new_left)
        part, new_left = new_left[:count], new_left[count:]
        if part:
            inserted.append(text_run(run, w, part))
        parent.remove(run)
        offset = 0
    elements = [deleted, inserted] if new else [deleted]
    if comment_id is not None:
        cid = {w + "id": str(comment_id)}
        elements.insert(1 if new else 0, ET.Element(w + "commentRangeStart", cid))
        elements.append(ET.Element(w + "commentRangeEnd", cid))
        reference = ET.Element(w + "r")
        ET.SubElement(reference, w + "commentReference", cid)
        elements.append(reference)
    for pos, node in enumerate([*before, *elements, *after], index):
        parent.insert(pos, node)


def next_markup_id(archive, doc, w):
    """Account for revision IDs in headers, footnotes and other document stories."""
    types = read_xml(archive, TYPES)
    story_types = ("header+xml", "footer+xml", "footnotes+xml", "endnotes+xml", "comments+xml",
                   "glossary+xml")
    roots = [doc]
    for item in types:
        content_type = item.get("ContentType", "")
        if content_type.rsplit(".", 1)[-1] in story_types:
            name = opc_target(item.get("PartName", ""), DOCUMENT)
            if name and name != DOCUMENT:
                roots.append(read_xml(archive, name))
    ids = (value for root in roots for value in root.xpath(".//@w:id", namespaces={"w": w[1:-1]}))
    return max((int(value) for value in ids if value.isdecimal()), default=-1) + 1


def attach_comment(archive, changes, w, text, author, date, cid):
    names = archive.namelist()
    rels = read_xml(archive, RELS) if RELS in names else ET.Element(
        "{%s}Relationships" % REL_NS, nsmap={None: REL_NS})
    rel_base = ("http://purl.oclc.org/ooxml/officeDocument/relationships" if "purl.oclc.org" in w
                else "http://schemas.openxmlformats.org/officeDocument/2006/relationships")
    links = [r for r in rels if r.get("Type") == rel_base + "/comments"]
    if links:
        dest = opc_target(links[0].get("Target"), DOCUMENT, links[0].get("TargetMode", ""))
        if len(links) != 1 or dest not in names:
            raise ValueError("原文的批注关系不完整或不唯一。")
        comments = read_xml(archive, dest)
        if comments.tag != w + "comments":
            raise ValueError("批注部件的类型不正确。")
    else:
        dest = "word/comments.xml"
        if dest in names:
            raise ValueError("文档存在未关联的批注部件。")
        used = {r.get("Id") for r in rels}
        rid = next(i for i in range(1, len(used)+2) if f"rId{i}" not in used)
        ET.SubElement(rels, "{%s}Relationship" % REL_NS, Type=rel_base+"/comments",
                      Target="comments.xml", Id=f"rId{rid}")
        changes[RELS] = rels
        types = read_xml(archive, TYPES)
        overrides = [el for el in types if el.get("PartName") == "/"+dest]
        if not overrides:
            ET.SubElement(types, ET.QName(ET.QName(types).namespace, "Override"),
                          PartName="/"+dest, ContentType=COMMENT_TYPE)
            changes[TYPES] = types
        elif len(overrides) != 1 or overrides[0].get("ContentType") != COMMENT_TYPE:
            raise ValueError("原文的批注内容类型不正确。")
        comments = ET.Element(w+"comments", nsmap={"w": w[1:-1]})
    entry = ET.SubElement(comments, w+"comment", {w+"id": str(cid), w+"author": author, w+"date": date})
    for line in text.split("\n"):
        p = ET.SubElement(entry, w+"p")
        t = ET.SubElement(ET.SubElement(p, w+"r"), w+"t")
        t.set(XML_SPACE, "preserve")
        t.text = line
    changes[dest] = comments



def review(source, destination, old, new, author, comment=None):
    source, destination = Path(source).resolve(strict=True), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(f"输出文件已存在：{destination}")
    if (not old or old == new or any(c in old+new for c in "\r\n\t")
            or not author.strip() or (comment is not None and not comment.strip())):
        raise ValueError("请提供单段内不同的原文和新文、审阅人姓名，以及非空的可选批注。")
    with ZipFile(source) as original:
        if len(set(original.namelist())) != len(original.infolist()):
            raise ValueError("文档包含重复的部件。")
        doc = read_xml(original, DOCUMENT)
        w = "{%s}" % ET.QName(doc).namespace
        if doc.find(w+"body") is None:
            raise ValueError("文档缺少正文。")
        runs, offset = find_range(doc, w, old)
        changes = {DOCUMENT: doc}
        date = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        rid = next_markup_id(original, doc, w)
        cid = rid + 2 if comment else None
        if comment:
            attach_comment(original, changes, w, comment, author, date, cid)
        insert_review(runs, offset, old, new, w, author, date, rid, cid)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            stage = Path(tmp)/"review.docx"
            with ZipFile(stage, "w", compression=ZIP_DEFLATED) as revised:
                revised.comment = original.comment
                for info in original.infolist():
                    if info.filename not in changes:
                        with original.open(info) as src, revised.open(copy(info), "w") as dst:
                            shutil.copyfileobj(src, dst)
                for name, root in changes.items():
                    info = copy(original.getinfo(name)) if name in original.NameToInfo else name
                    revised.writestr(info, ET.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True))
            os.link(stage, destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--author", required=True)
    parser.add_argument("--comment")
    args = parser.parse_args()
    try:
        print(review(args.before, args.after, args.old, args.new, args.author, args.comment))
    except (OSError, ValueError, KeyError, BadZipFile, ET.Error) as error:
        parser.exit(1, f"修订未完成：{error}\n")
