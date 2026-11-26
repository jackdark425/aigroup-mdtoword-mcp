"""Inspect editable Word structures and identify items needing human review, without rendering or editing."""
import argparse
from collections import Counter, defaultdict
import json
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from asset_comparison import FIELD_TOKEN, W, active_stories, field_destination, local, rel_attr, word_attr, xml_part


Q = "{" + W + "}"
HEADING_LEVELS = {str(i): i + 1 for i in range(9)}
DECORATIVE = "{http://schemas.microsoft.com/office/drawing/2017/decorative}decorative"


def value(parent, path):
    item = parent.find(path)
    return word_attr(item, "val") if item is not None else None


def outline_level(paragraph, styles, default_style, default_outline):
    """Use the saved outline property cascade, including an explicit body-text override."""
    level = value(paragraph, Q+"pPr/"+Q+"outlineLvl")
    style = value(paragraph, Q+"pPr/"+Q+"pStyle") or default_style
    seen = set()
    while level is None and style and style in styles and style not in seen:
        seen.add(style)
        node = styles[style]
        level = value(node, Q+"pPr/"+Q+"outlineLvl")
        if level is None and word_attr(node, "customStyle").lower() not in ("1", "on", "true"):
            # Word built-in paragraph styles can omit the otherwise effective outlineLvl.
            name = (value(node, Q+"name") or "").strip()
            builtin = re.fullmatch(r"heading ([1-9])", name, re.IGNORECASE)
            localized = re.fullmatch(r"标题 *([1-9])", name)
            if builtin:
                return int(builtin[1])
            if localized and style.casefold() == "heading" + localized[1]:
                return int(localized[1])
        style = value(node, Q+"basedOn")
    if level is None:
        level = default_outline
    return HEADING_LEVELS.get(level)


def notice(result, code, location, message):
    result["notices"].append({"code": code, **location, "message": message})


def record_field(instruction, kind, loc, nested=False):
    tokens = [m[0] for m in FIELD_TOKEN.finditer(instruction)]
    name = tokens[0].upper() if tokens else ""
    if name == "HYPERLINK":
        dest = field_destination(instruction)
        if dest and not dest[0] and dest[1]:
            field = {"type":name, "kind": kind, **loc}
            if nested:
                field["target_status"] = "needs_review"
            else:
                field["target"] = dest[1]
            return field
        return None
    if name not in {"TOC", "REF", "PAGEREF", "PAGE", "NUMPAGES", "SECTIONPAGES"}:
        return None
    field = {"type": name, "kind": kind, **loc}
    arguments = tokens[1:]
    if name == "TOC":
        flags = [i for i,t in enumerate(arguments) if t.lower() == r"\b"]
        if not flags:
            return field
        arguments = arguments[flags[0]+1:]
    if name in ("REF", "PAGEREF", "TOC"):
        target = arguments[0] if arguments else ""
        if target.startswith('"') and target.endswith('"') and len(target) > 1:
            target = target[1:-1].replace('""', '"')
        if nested or not target or target.startswith(("\\", '"', "{")):
            field["target_status"] = "needs_review"
        else:
            field["target"] = target
    return field


def collect_fields(root, locations, part, result):
    # Keep completed nested fields pending until their surrounding field closes.
    stack = []
    for node in root.iter():
        loc = locations.get(node, {"part": part})
        field = None
        if node.tag == Q+"fldSimple":
            if stack and not stack[-1]["result"]:
                stack[-1]["nested"] = True
            field = record_field(word_attr(node,"instr"), "simple", loc)
        elif node.tag == Q+"instrText" and stack and not stack[-1]["result"]:
            stack[-1]["code"].append(node.text or "")
        elif node.tag == Q+"fldChar":
            marker = word_attr(node,"fldCharType")
            if marker == "begin":
                if stack and not stack[-1]["result"]:
                    stack[-1]["nested"] = True
                stack.append({"code": [], "result": False, "nested": False,
                              "children": [], "loc": loc})
            elif marker == "separate" and stack:
                stack[-1]["result"] = True
            elif marker == "end" and stack:
                closed = stack.pop()
                field = record_field("".join(closed["code"]), "complex", closed["loc"], closed["nested"])
                dest = stack[-1]["children"] if stack else result["fields"]
                if field is not None:
                    dest.append(field)
                dest.extend(closed["children"])
                continue
            elif marker in ("end","separate"):
                notice(result, "field_unmatched_marker", loc, "遇到未配对的域标记，请在 Word 中查看域代码。")
        if field is not None:
            (stack[-1]["children"] if stack else result["fields"]).append(field)
    for opened in stack:
        notice(result, "field_unclosed", opened["loc"], "复杂域没有结束标记，未据此判定引用目标。")


def collect_bookmarks(root, locations, part, result):
    starts, ends = defaultdict(list), defaultdict(list)
    for i, node in enumerate(root.iter()):
        if node.tag == Q+"bookmarkStart":
            starts[word_attr(node, "id")].append((i,node))
        elif node.tag == Q+"bookmarkEnd":
            ends[word_attr(node, "id")].append(i)
    for unpaired in ends.keys() - starts.keys():
        notice(result, "bookmark_incomplete", {"part":part}, f"书签结束标记 {unpaired} 没有对应的开始标记。")
    for key, group in starts.items():
        for idx, node in group:
            name = word_attr(node,"name")
            loc = locations.get(node, {"part":part})
            paired = bool(key and name and len(group)==1 and len(ends[key])==1 and idx<ends[key][0])
            result["bookmarks"].append({"name":name, "id":key, "paired":paired, **loc})
            if not paired:
                notice(result, "bookmark_incomplete", loc, f"书签 {name or key} 缺少唯一且顺序正确的起止标记。")


def check_targets(result):
    names = defaultdict(list)
    for item in result["bookmarks"]:
        names[item["name"].casefold()].append(item)
    for field in [*result["fields"], *result["internal_links"]]:
        target = field.get("target")
        loc = {k: field[k] for k in ("part","paragraph") if k in field}
        if not target:
            if field.get("target_status") == "needs_review":
                notice(result, "field_target_review", loc, "域的目标由嵌套域产生或无法静态解析，请在 Word 中检查。")
            continue
        matches = names[target.casefold()]
        if not matches:
            field["target_status"] = "missing"
            notice(result, "bookmark_missing", loc, f"在检查范围内未找到 {field['type']} 引用的书签 {target}。")
        elif len(matches)==1 and matches[0]["paired"] and matches[0]["name"] == target:
            field["target_status"] = "found"
        else:
            field["target_status"] = "needs_review"
            notice(result, "bookmark_ambiguous", loc, f"书签 {target} 的标记、拼写或唯一性需要确认。")


def read_images(paragraph, loc, result):
    for drawing in paragraph.iter():
        if drawing.tag not in (Q+"drawing", Q+"pict"):
            continue
        nodes = list(drawing.iter())
        if not any(local(n.tag) in ("blip", "imagedata", "svgBlip") for n in nodes):
            continue
        owner = next((n for n in nodes if local(n.tag) in ("docPr","shape")), None)
        props = owner.attrib if owner is not None else {}
        decor = any(x.tag == DECORATIVE and x.get("val","1").lower() in ("1","true","on")
                    for x in nodes)
        desc = (props.get("descr") or props.get("alt") or "").strip()
        status = "decorative" if decor else ("described" if desc else "needs_review")
        item = {**loc, "name":props.get("name") or props.get("id",""), "alt_status":status}
        if desc:
            item["description"] = desc
        result["images"].append(item)
        if status == "needs_review":
            notice(result, "image_alt_review", loc,
                   f"图片 {item['name'] or len(result['images'])} 未发现替代说明；请判断是否为装饰图或需添加描述。")


def inspect_docx(path):
    result = {"scope": "正文的标题、表格、DrawingML/VML 图片；正文、引用的页眉页脚及脚尾注的书签与常见域。"
                       "跳过文本框及已删除内容。结构预检供人工复核，未更新域或检查外部网址。段号按部件内顺序计。",
              "headings": [], "images": [], "fields": [], "internal_links": [], "bookmarks": [], "notices": []}
    tables = 0
    with ZipFile(path) as package:
        warnings = []
        for part, root, rels in active_stories(package, warnings):
            for parent in root.iter():
                for box in parent.findall(Q+"txbxContent"):
                    parent.remove(box)
            # Footnotes and endnotes can share one physical part but start separate stories.
            label = part
            if root.tag in (Q+"footnote",Q+"endnote"):
                label += "#"+word_attr(root,"id")
            main = part == "word/document.xml"
            if main:
                style_path = next((t for kind,t,external in rels.values() if kind=="styles" and not external),None)
                style_root = xml_part(package,style_path) if style_path else None
                styles = {word_attr(s,"styleId"): s for s in style_root.findall(Q+"style")
                          if word_attr(s,"type")=="paragraph"} if style_root is not None else {}
                default_style = next((sid for sid,s in styles.items()
                                      if word_attr(s,"default") in ("1","true","on")), None)
                default_outline = value(style_root,Q+"docDefaults/"+Q+"pPrDefault/"+Q+"pPr/"+Q+"outlineLvl") if style_root is not None else None
                tables = sum(1 for _ in root.iter(Q+"tbl"))
            locations = {}
            for idx, par in enumerate(root.iter(Q+"p"),1):
                loc = {"part":label, "paragraph":idx}
                locations.update((n,loc) for n in par.iter())
                if main:
                    level = outline_level(par,styles,default_style,default_outline)
                    if level:
                        text = "".join(n.text or "" for n in par.iter(Q+"t"))
                        if result["headings"] and level > result["headings"][-1]["level"]+1:
                            notice(result,"heading_level_jump",loc,"标题层级跳跃，请确认层次安排。")
                        result["headings"].append({**loc,"level":level,"text":text[:120]})
                    read_images(par,loc,result)
            for link in root.iter(Q+"hyperlink"):
                anchor = word_attr(link,"anchor")
                # r:id takes precedence and may target a bookmark in another file.
                if anchor and not rel_attr(link,"id"):
                    result["internal_links"].append({"type":"HYPERLINK", "kind":"element", "target":anchor,
                                                     **locations.get(link, {"part":label})})
            collect_bookmarks(root,locations,label,result)
            collect_fields(root,locations,label,result)
        for message in warnings:
            notice(result,"story_unresolved",{},message)
    check_targets(result)
    result["summary"] = {"tables":tables,"headings":len(result["headings"]),"images":len(result["images"]),
                         "field_counts":dict(Counter(field["type"] for field in result["fields"])),
                         "internal_link_elements":len(result["internal_links"]), "notices":len(result["notices"])}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_docx(args.document), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, BadZipFile) as error:
        parser.exit(1, f"无法检查文档：{error}\n")
