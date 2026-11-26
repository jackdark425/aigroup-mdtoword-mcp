"""Compare active picture and hyperlink references in saved Word documents."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote
from zipfile import ZipFile

from defusedxml import ElementTree as ET


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
VML = "urn:schemas-microsoft-com:vml"
STRICT = {"http://purl.oclc.org/ooxml/wordprocessingml/main": W,
          "http://purl.oclc.org/ooxml/officeDocument/relationships": R}
FIELD_TOKEN = re.compile(r'''"(?:[^"]|"")*"|'[^']*'|[^\s]+''')
SCOPE = ("正文、节引用的页眉页脚、正文引用的脚注和尾注。图片按实际引用次数统计；"
         "外链图片只比较地址；兼容分支取一种表示。图表、SmartArt 等嵌套对象内部资源不在此清单。")


def local(tag):
    return tag.rsplit("}", 1)[-1]


def word_attr(element, key):
    return element.get(f"{{{W}}}{key}", "")


def rel_attr(element, key):
    return element.get(f"{{{R}}}{key}", "")


def xml_part(package, part):
    try:
        root = ET.fromstring(package.read(part))
    except (KeyError, ET.ParseError, ValueError) as exc:
        raise ValueError(f"无法读取 Word 部件 {part}：{exc}") from exc
    for node in root.iter():
        for strict, transitional in STRICT.items():
            if node.tag.startswith("{" + strict + "}"):
                node.tag = node.tag.replace(strict, transitional, 1)
            for key in list(node.attrib):
                if key.startswith("{" + strict + "}"):
                    node.set(key.replace(strict, transitional, 1), node.attrib.pop(key))
    # Inspect the modern representation once; its VML fallback normally draws
    # the same object. Exclude deleted content from the current saved view.
    for parent in root.iter():
        for i, child in reversed(list(enumerate(parent))):
            if child.tag in (f"{{{W}}}del", f"{{{W}}}moveFrom", f"{{{W}}}sectPrChange"):
                parent.remove(child)
            elif child.tag == f"{{{MC}}}AlternateContent":
                choices = list(child)
                parent.remove(child)
                if choices:
                    for offset, node in enumerate(choices[0]):
                        parent.insert(i + offset, node)
    return root


def relationships(package, part):
    folder, filename = posixpath.split(part)
    name = posixpath.join(folder, "_rels", filename + ".rels")
    if name not in package.NameToInfo:
        return {}
    result = {}
    for node in xml_part(package, name):
        target = node.get("Target", "")
        external = node.get("TargetMode") == "External"
        resolved = target if external else posixpath.normpath(
            posixpath.join(folder, unquote(target))).lstrip("/")
        result[node.get("Id")] = (local(node.get("Type", "")).rsplit("/", 1)[-1], resolved, external)
    return result


def active_stories(package, warnings):
    main = "word/document.xml"
    body = xml_part(package, main)
    rels = relationships(package, main)
    yield main, body, rels
    used = set()
    for node in body.iter():
        if local(node.tag) not in ("headerReference", "footerReference"):
            continue
        kind, target, external = rels.get(rel_attr(node, "id"), ("", "", False))
        if kind not in ("header", "footer") or external or target not in package.NameToInfo:
            warnings.append(f"{main} 中有未解析的页眉或页脚。")
        elif target not in used:
            used.add(target)
            yield target, xml_part(package, target), relationships(package, target)
    for note in ("footnote", "endnote"):
        ids = {word_attr(n, "id") for n in body.iter(f"{{{W}}}{note}Reference")}
        if not ids:
            continue
        target = next((t for k, t, e in rels.values() if k == note + "s" and not e), None)
        if target not in package.NameToInfo:
            warnings.append(f"{main} 的 {note} 引用缺少对应部件。")
            continue
        notes = xml_part(package, target)
        note_rels = relationships(package, target)
        for child in notes:
            if word_attr(child, "id") in ids:
                yield target, child, note_rels


def visible_text(element):
    return "".join(child.text or "" for child in element.iter() if local(child.tag) == "t").strip()


def target_parts(address, anchor=""):
    base, _, fragment = address.partition("#")
    return base, anchor or fragment or None


def field_destination(instruction):
    words = []
    for match in FIELD_TOKEN.finditer(instruction):
        token = match[0]
        if len(token) >= 2 and token[0] in ("'", '"') and token[0] == token[-1]:
            token = token[1:-1].replace('""', '"')
        words.append(token)
    if not words or words[0].upper() != "HYPERLINK":
        return None
    address = anchor = ""
    tokens = iter(words[1:])
    for token in tokens:
        flag = token.lower()
        if flag == r"\l":
            anchor = next(tokens, "")
        elif flag in (r"\o", r"\t", r"\*"):
            next(tokens, None)
        elif flag not in (r"\m", r"\n") and not address:
            address = token
    return target_parts(address, anchor)


@dataclass
class FieldState:
    code: list = field(default_factory=list)
    result: list = field(default_factory=list)
    in_result: bool = False


def field_links(root, part):
    def record(code, label):
        destination = field_destination(code)
        if destination is not None:
            return {"part": part, "kind": "field", "target": destination[0],
                    "anchor": destination[1], "text": label.strip()}

    active = []
    for n in root.iter():
        tag = local(n.tag)
        if tag == "fldSimple":
            link = record(word_attr(n, "instr"), visible_text(n))
            if link:
                yield link
        elif tag == "fldChar":
            marker = word_attr(n, "fldCharType")
            if marker == "begin":
                active.append(FieldState())
            elif marker == "separate" and active:
                active[-1].in_result = True
            elif marker == "end" and active:
                state = active.pop()
                link = record("".join(state.code), "".join(state.result))
                if link:
                    yield link
        elif active and tag == "instrText" and not active[-1].in_result:
            active[-1].code.append(n.text or "")
        elif active and tag == "t":
            for state in active:
                if state.in_result:
                    state.result.append(n.text or "")


def inventory(path):
    images, links, bookmarks, warnings = [], [], [], []
    fingerprints = {}
    with ZipFile(path) as package:
        for part, root, rels in active_stories(package, warnings):
            owners = {}
            for drawing in root.iter():
                if local(drawing.tag) in ("drawing", "pict"):
                    info = next((n for n in drawing.iter() if local(n.tag) == "docPr"), None)
                    if info is not None:
                        for child in drawing.iter():
                            owners[child] = info.attrib
            for node in root.iter():
                tag = local(node.tag)
                if tag in ("blip", "imagedata", "svgBlip"):
                    # DrawingML SVG often comes with a PNG fallback on the same
                    # a:blip. Compare both representations as one image use.
                    if tag == "svgBlip":
                        continue
                    rid = rel_attr(node, "embed") or rel_attr(node, "link") or rel_attr(node, "id")
                    variant = next((x for x in node.iter() if local(x.tag) == "svgBlip"), None)
                    rids = [rid]
                    if variant is not None:
                        rids.append(rel_attr(variant, "embed"))
                    sources = []
                    for source_rid in rids:
                        kind, target, external = rels.get(source_rid, ("", "", False))
                        if kind != "image" or (not external and target not in package.NameToInfo):
                            warnings.append(f"{part} 的图片引用 {source_rid or '（无标识）'} 缺少关系或资源。")
                            continue
                        if external:
                            sources.append((target, None, True))
                        else:
                            if target not in fingerprints:
                                fingerprints[target] = sha256(package.read(target)).hexdigest()
                            sources.append((target, fingerprints[target], False))
                    if sources:
                        target, digest, external = sources[0]
                        owner = owners.get(node, {})
                        images.append({"part": part, "occurrence": len(images) + 1,
                                       "target": target, "sha256": digest, "external": external,
                                       "relationship": rid, "drawing_id": owner.get("id", ""),
                                       "label": owner.get("descr") or owner.get("name") or "",
                                       "resource_key": [(("external", t) if e else ("sha256", h))
                                                        for t, h, e in sources]})
                elif tag in ("hyperlink", "hlinkClick"):
                    rid = rel_attr(node, "id")
                    kind, address, _ = rels.get(rid, ("", "", False))
                    anchor = word_attr(node, "anchor")
                    if rid and kind != "hyperlink":
                        warnings.append(f"{part} 的超链接引用 {rid} 缺少关系。")
                        continue
                    if not address and not anchor:
                        continue
                    target, anchor = target_parts(address, anchor)
                    links.append({"part": part, "kind": "graphical" if tag == "hlinkClick" else "hyperlink",
                                  "target": target, "anchor": anchor, "relationship": rid,
                                  "text": visible_text(node) or node.get("tooltip", "")})
                elif tag == "bookmarkStart":
                    bookmarks.append({"part": part, "name": word_attr(node, "name"),
                                      "id": word_attr(node, "id")})
            links.extend(field_links(root, part))
    return {"images": images, "hyperlinks": links, "bookmarks": bookmarks, "warnings": warnings}


def pair(before, after, key, unique=False):
    """Consume disjoint matching uses. Preserve multiplicity for exact matches."""
    old, new = defaultdict(list), defaultdict(list)
    for index, record in enumerate(before):
        if (value := key(record)) is not None:
            old[value].append(index)
    for index, record in enumerate(after):
        if (value := key(record)) is not None:
            new[value].append(index)
    pairs = []
    for value in old.keys() & new.keys():
        if not unique or len(old[value]) == len(new[value]) == 1:
            pairs.extend(zip(old[value], new[value]))
    pairs.sort()
    used_old = {i for i, _ in pairs}
    used_new = {j for _, j in pairs}
    return ([r for i, r in enumerate(before) if i not in used_old],
            [r for j, r in enumerate(after) if j not in used_new],
            [{"before": before[i], "after": after[j]} for i, j in pairs])


def image_key(record):
    return tuple(record["resource_key"])


def image_diff(before, after):
    def identity(r):
        return r["part"], image_key(r)

    # Identical artwork can be used repeatedly. Match the surviving drawings
    # first so the removed occurrence keeps its actual label where available.
    old, new, _ = pair(before, after, lambda r: (
        identity(r), r["target"], r["drawing_id"], r["label"]))
    old, new, _ = pair(old, new, lambda r: (identity(r), r["target"]))
    old, new, _ = pair(old, new, identity)
    old, new, replacements = pair(old, new, lambda r: (
        (r["part"], r["drawing_id"]) if r["drawing_id"] else None), unique=True)
    # The media filename often survives replacement. Consume only unmatched
    # uses with this name; insertions which shift following drawings stay single.
    old, new, named = pair(old, new, lambda r: (r["part"], r["target"]), unique=True)
    return {"removed": old, "added": new, "changed_content": replacements + named}


def link_diff(before, after):
    def family(r):
        return r["part"], r["kind"] == "graphical"

    old, new, _ = pair(before, after, lambda r: (family(r), r["target"], r["anchor"], r["text"]))
    old, new, destinations = pair(old, new, lambda r: (
        (family(r), r["text"]) if r["text"] else None), unique=True)
    old, new, labels = pair(old, new, lambda r: (family(r), r["target"], r["anchor"]), unique=True)
    return {"before_count": len(before), "after_count": len(after), "removed": old, "added": new,
            "changed_destination": destinations, "changed_label": labels}


def counts(story):
    return {"image_instances": len(story["images"]),
            "unique_images": len({image_key(r) for r in story["images"]}),
            "hyperlinks": len(story["hyperlinks"]), "bookmarks": len(story["bookmarks"])}


def compare_assets(before: Path, after: Path) -> dict:
    old, new = inventory(before), inventory(after)
    lost, added, _ = pair(old["bookmarks"], new["bookmarks"], lambda r: (r["part"], r["name"]))
    return {"before": counts(old), "after": counts(new),
            "images": image_diff(old["images"], new["images"]),
            "hyperlinks": link_diff(old["hyperlinks"], new["hyperlinks"]),
            "bookmarks": {"removed": lost, "added": added},
            "coverage": SCOPE, "warnings": {"before": old["warnings"], "after": new["warnings"]}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare_assets(args.before, args.after), ensure_ascii=False, indent=2))
