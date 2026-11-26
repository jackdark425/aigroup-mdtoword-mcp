"""Accept tracked changes in a DOCX, publishing only a verified result.

Adapted from Anthropic's Apache-2.0 docx skill. AIGroup additions (2026-11-26):
preserve unrelated package parts for ordinary inline revisions, isolate each
LibreOffice process, and verify a temporary output before replacing the target.
"""

import argparse
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from lxml import etree

from asset_comparison import W, image_key, inventory, relationships, xml_part
from office.soffice import get_soffice_env


WML = {"http://schemas.openxmlformats.org/wordprocessingml/2006/main",
       "http://purl.oclc.org/ooxml/wordprocessingml/main"}
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
REVISIONS = set("""
    ins del delText delInstrText moveFrom moveTo moveFromRangeStart moveFromRangeEnd
    moveToRangeStart moveToRangeEnd customXmlInsRangeStart customXmlInsRangeEnd
    customXmlDelRangeStart customXmlDelRangeEnd customXmlMoveFromRangeStart
    customXmlMoveFromRangeEnd customXmlMoveToRangeStart customXmlMoveToRangeEnd
    cellIns cellDel cellMerge numberingChange pPrChange rPrChange sectPrChange
    tblGridChange tblPrChange tblPrExChange tcPrChange trPrChange
""".split())
CONFLICTS = set("""
    conflictIns conflictDel customXmlConflictInsRangeStart customXmlConflictInsRangeEnd
    customXmlConflictDelRangeStart customXmlConflictDelRangeEnd
""".split())

# A fresh LibreOffice profile registers Standard.Module1 on first startup.
# Opening the staged file explicitly avoids applying the command to the start screen.
MACRO = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE script:module PUBLIC "-//OpenOffice.org//DTD OfficeDocument 1.0//EN" "module.dtd">
<script:module xmlns:script="http://openoffice.org/2000/script" script:name="Module1" script:language="StarBasic">
Sub AcceptAllTrackedChanges
    Dim options(2) As New com.sun.star.beans.PropertyValue
    options(0).Name = "Hidden"
    options(0).Value = True
    options(1).Name = "MacroExecutionMode"
    options(1).Value = com.sun.star.document.MacroExecMode.NEVER_EXECUTE
    options(2).Name = "UpdateDocMode"
    options(2).Value = com.sun.star.document.UpdateDocMode.NO_UPDATE
    doc = StarDesktop.loadComponentFromURL("{uri}", "_blank", 0, options())
    dispatcher = createUnoService("com.sun.star.frame.DispatchHelper")
    dispatcher.executeDispatch(doc.CurrentController.Frame, ".uno:AcceptAllTrackedChanges", "", 0, Array())
    doc.store()
    doc.close(True)
    StarDesktop.terminate()
End Sub
</script:module>"""


def revision_nodes(root):
    for node in root.iter():
        if isinstance(node.tag, str):
            tag = etree.QName(node)
            if ((tag.namespace in WML and tag.localname in REVISIONS)
                    or (tag.namespace == W14 and tag.localname in CONFLICTS)):
                yield node


def check_opc(package):
    types = xml_part(package, "[Content_Types].xml")
    content_types = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    main_types = [entry.get("ContentType") for entry in types.findall(content_types + "Override")
                  if entry.get("PartName") == "/word/document.xml"]
    if not main_types:
        main_types = [entry.get("ContentType") for entry in types.findall(content_types + "Default")
                      if entry.get("Extension", "").lower() == "xml"]
    word_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
    root_rels = xml_part(package, "_rels/.rels")
    if (types.tag != content_types + "Types" or main_types != [word_type]
            or root_rels.tag != "{http://schemas.openxmlformats.org/package/2006/relationships}Relationships"
            or ("officeDocument", "word/document.xml", False) not in relationships(package, "").values()):
        raise ValueError("Invalid Word package content types or office document relationship")


def changed_parts(package):
    parts = {}
    if "word/document.xml" not in package.namelist():
        raise ValueError("Missing Word document part")
    for member in package.infolist():
        if not member.filename.startswith("word/") or not member.filename.endswith(".xml"):
            continue
        parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
        root = etree.fromstring(package.read(member), parser)
        if root.getroottree().docinfo.doctype:
            raise ValueError(f"Unsupported document type declaration in {member.filename}")
        if member.filename == "word/document.xml":
            tag = etree.QName(root)
            if tag.namespace not in WML or tag.localname != "document" or root.find(f"{{{tag.namespace}}}body") is None:
                raise ValueError("Invalid Word document body")
        nodes = list(revision_nodes(root))
        if nodes:
            parts[member.filename] = root, nodes
    return parts


def plain_inline(node):
    q = etree.QName(node)
    w = "{" + q.namespace + "}"
    parent = node.getparent()
    if q.localname == "delText":
        return parent is not None and parent.tag == w + "r" and parent.getparent() is not None and parent.getparent().tag == w + "del"
    if q.namespace not in WML or q.localname not in {"ins", "del"} or parent is None or parent.tag != w + "p":
        return False
    allowed = {w + "rPr", w + ("delText" if q.localname == "del" else "t")}
    return all(run.tag == w + "r" and all(child.tag in allowed for child in run) for run in node)


def accept_inline(source, staged, parts):
    with ZipFile(staged, "w") as target:
        target.comment = source.comment
        for member in source.infolist():
            data = source.read(member)
            if member.filename in parts:
                root, nodes = parts[member.filename]
                for node in nodes:
                    name = etree.QName(node).localname
                    if name in {"ins", "del"}:
                        if name == "ins":
                            for child in list(node):
                                node.addprevious(child)
                        node.getparent().remove(node)
                data = etree.tostring(root.getroottree(), encoding="UTF-8", xml_declaration=True)
            target.writestr(member, data)


def expected_view(staged, work, parts):
    """Remove revisions that intentionally delete whole table rows/cells before auditing."""
    removed = {}
    for part, (root, _) in parts.items():
        changed = False
        for element in list(root.iter()):
            if not isinstance(element.tag, str):
                continue
            name = etree.QName(element)
            if name.namespace not in WML:
                continue
            w = "{" + name.namespace + "}"
            delete = {"tr": "trPr/del", "tc": "tcPr/cellDel"}.get(name.localname)
            if delete and element.find("/".join(w + tag for tag in delete.split("/"))) is not None:
                element.getparent().remove(element)
                changed = True
        if changed:
            removed[part] = etree.tostring(root.getroottree(), encoding="UTF-8", xml_declaration=True)
    if not removed:
        return staged
    projected = work / "expected-view.docx"
    with ZipFile(staged) as src, ZipFile(projected, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, removed[item.filename] if item.filename in removed else src.read(item))
    return projected


def semantic_inventory(path):
    # xml_part excludes deleted runs, the sources of moves and old section properties.
    # Field results may legitimately recalculate on a LibreOffice round trip.
    with ZipFile(path) as package:
        root = xml_part(package, "word/document.xml")
        text_tags = {f"{{{W}}}t", "{http://schemas.openxmlformats.org/officeDocument/2006/math}t",
                     "{http://purl.oclc.org/ooxml/officeDocument/math}t"}
        paragraphs = []
        for paragraph in root.iter(f"{{{W}}}p"):
            if any(node.tag in {f"{{{W}}}fldChar", f"{{{W}}}fldSimple", f"{{{W}}}instrText", f"{{{W}}}p"}
                   for node in list(paragraph.iter())[1:]):
                continue
            text = "".join(node.text or "" for node in paragraph.iter() if node.tag in text_tags)
            if compact := "".join(text.split()):
                paragraphs.append(compact)
        all_text = "".join("".join((node.text or "").split()) for node in root.iter() if node.tag in text_tags)
    assets = inventory(path)
    images = Counter(image_key(record) for record in assets["images"])
    links = Counter((record["target"], record["anchor"]) for record in assets["hyperlinks"])
    return paragraphs, all_text, images, links, assets["warnings"]


def verify_semantics(before, result):
    paragraphs, original_text, pictures, links, input_warnings = before
    _, text, actual_pictures, actual_links, warnings = semantic_inventory(result)
    if input_warnings or warnings:
        raise ValueError("Unresolved document relationships: " + "; ".join(input_warnings + warnings))
    if original_text and not text:
        raise ValueError("LibreOffice returned an empty document body")
    offset = 0
    for paragraph in paragraphs:
        pos = text.find(paragraph, offset)
        if pos < 0:
            raise ValueError("LibreOffice output lost visible document text")
        offset = pos + len(paragraph)
    if pictures - actual_pictures or links - actual_links:
        raise ValueError("LibreOffice output lost or altered referenced images or hyperlink destinations")


def run_libreoffice(staged, profile):
    profile.mkdir()
    binary = shutil.which("soffice")
    if not binary:
        raise ValueError("LibreOffice executable not found")
    command = [binary, "--headless", "--norestore", "-env:UserInstallation=" + profile.as_uri()]
    env = get_soffice_env()
    subprocess.run([*command, "--terminate_after_init"], capture_output=True, check=True, timeout=20, env=env)
    macro_dir = profile / "user/basic/Standard"
    macro_dir.mkdir(parents=True, exist_ok=True)
    (macro_dir / "Module1.xba").write_text(MACRO.format(uri=staged.as_uri()), encoding="utf-8")
    subprocess.run([*command, "macro:///Standard.Module1.AcceptAllTrackedChanges"],
                   capture_output=True, check=True, timeout=45, env=env)


def accept_changes(input_file: str, output_file: str) -> tuple[None, str]:
    source, target = Path(input_file), Path(output_file)
    try:
        if not source.is_file() or source.suffix.lower() != ".docx":
            raise ValueError(f"Expected an existing .docx file: {source}")
        if target.suffix.lower() != ".docx":
            raise ValueError("Choose a .docx output file")
        if target.exists() and target.samefile(source):
            raise ValueError("Choose a separate output file")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".word-accept-", dir=target.parent.resolve()) as tmp:
            work = Path(tmp)
            staged = work / "staged.docx"
            shutil.copyfile(source, staged)
            with ZipFile(staged) as package:
                check_opc(package)
                parts = changed_parts(package)
                inline = all(plain_inline(node) for _, nodes in parts.values() for node in nodes)
                if parts and inline:
                    staged = work / "accepted.docx"
                    accept_inline(package, staged, parts)
            if parts and not inline:
                before = semantic_inventory(expected_view(staged, work, parts))
                run_libreoffice(staged, work / "profile")
            with ZipFile(staged) as result:
                check_opc(result)
                corrupt = result.testzip()
                if corrupt:
                    raise BadZipFile(f"Damaged package member: {corrupt}")
                remaining = changed_parts(result)
                if remaining:
                    raise ValueError("Unaccepted revision markup remains in " + ", ".join(remaining))
            if parts and not inline:
                verify_semantics(before, staged)
            shutil.copymode(target if target.exists() else source, staged)
            os.replace(staged, target)
    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile, etree.XMLSyntaxError, subprocess.SubprocessError) as exc:
        return None, f"Error: {exc}"
    return None, f"Successfully accepted all tracked changes: {source} -> {target}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Accept all tracked changes in a DOCX file")
    parser.add_argument("input_file")
    parser.add_argument("output_file")
    args = parser.parse_args()
    _, message = accept_changes(args.input_file, args.output_file)
    print(message)
    raise SystemExit(int(message.startswith("Error:")))
