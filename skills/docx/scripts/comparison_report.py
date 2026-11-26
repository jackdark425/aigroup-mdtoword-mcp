"""Render a local HTML report from DOCX page and asset comparison results."""
from __future__ import annotations
from html import escape
from pathlib import Path
from urllib.parse import quote
import re
from typing import Any


def _esc(value: Any, limit: int = 600) -> str:
    text = "" if value is None else str(value)
    return escape(text[: limit - 1] + "…" if len(text) > limit else text)


def _href(value: Any, report: Path) -> str:
    if not value:
        return ""
    raw = str(value)
    if "://" in raw or raw.startswith(("#", "mailto:", "javascript:", "data:")):
        return ""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = (report.parent / path).resolve()
    if not path.is_file() or not path.resolve().is_relative_to(report.parent.resolve()):
        return ""
    return escape(quote(path.resolve().relative_to(report.parent.resolve()).as_posix(), safe="/"))


def _link(label: str, value: Any, report: Path) -> str:
    href = _href(value, report)
    return f'<a href="{href}">{_esc(label)}</a>' if href else _esc(label)


def _number(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("page") or value.get("number")
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _png_map(directory: Any, report: Path) -> dict[int, Path]:
    if not directory:
        return {}
    root = Path(str(directory)).expanduser()
    if not root.is_absolute():
        root = (report.parent / root).resolve()
    if not root.is_dir():
        return {}
    result: dict[int, Path] = {}
    for path in root.glob("*.png"):
        match = re.fullmatch(r"page-(\d+)\.png", path.name, re.I)
        if match:
            result.setdefault(int(match.group(1)), path)
    return result


def _thumb(path: Path | None, alt: str, report: Path) -> str:
    href = _href(path, report) if path else ""
    return f'<a href="{href}"><img src="{href}" alt="{_esc(alt)}"></a>' if href else ""


def _reason(item: dict[str, Any]) -> str:
    names = {
        "text": "文字内容或阅读顺序变化",
        "visual": "页面外观变化",
        "external_links": "可点击的网址或位置变化",
        "page_dimensions": "纸张尺寸变化",
        "blank_state": "空白状态变化",
    }
    return "、".join(names.get(v, v) for v in item["reasons"])


def _page_rows(pages: dict[str, Any], before: dict[str, Any], after: dict[str, Any], report: Path,
               evidence: dict[str, Any]) -> tuple[str, list[int]]:
    old_png, new_png = _png_map(before.get("pages_dir"), report), _png_map(after.get("pages_dir"), report)
    rows: list[str] = []
    blank = {_number(x) for x in pages.get("new_blank_pages_added", []) if _number(x) is not None}
    blank.update(_number(x) for x in pages.get("pages_became_blank", []) if _number(x) is not None)
    for item in pages.get("changed_pages", []):
        if not isinstance(item, dict):
            continue
        old, new = _number(item.get("before")), _number(item.get("after"))
        thumbs = _thumb(old_png.get(old), f"改前第{old}页", report) if old is not None else ""
        thumbs += _thumb(new_png.get(new), f"改后第{new}页", report) if new is not None else ""
        files = evidence.get(f"{old}-{new}", {})
        details = " · ".join(_link(label, files[kind], report) for kind, label in (
            ("visual", "查看差异高亮图"), ("text", "查看文字差异")) if files.get(kind))
        explanation = _esc(_reason(item)) + ("<br>" + details if details else "")
        rows.append(f'<tr><td>修改</td><td>{_esc(old)}</td><td>{_esc(new)}</td><td>{explanation}</td><td class="thumbs">{thumbs}</td></tr>')
    for key, label, lookup in (("added_pages", "新增", new_png), ("removed_pages", "删除", old_png)):
        for item in pages.get(key, []):
            number = _number(item)
            if number is None:
                continue
            is_blank = isinstance(item, dict) and item.get("blank")
            old_id, new_id = ("—", number) if key == "added_pages" else (number, "—")
            rows.append(f'<tr><td>{label}</td><td>{old_id}</td><td>{new_id}</td><td>{"（空白页）" if is_blank else ""}</td><td class="thumbs">{_thumb(lookup.get(number), f"{label}第{number}页", report)}</td></tr>')
    return "".join(rows) or '<tr><td colspan="5">未发现页面变化</td></tr>', sorted(blank)


def _label(record: dict[str, Any]) -> str:
    return str(record.get("text") or record.get("label") or record.get("name") or record.get("target") or record.get("part") or "项目")


def _target(record: dict[str, Any]) -> str:
    base = record.get("target") or ""
    anchor = record.get("anchor")
    return f"{base}#{anchor}" if anchor else str(base)


def _asset_rows(assets: dict[str, Any]) -> str:
    rows: list[str] = []
    groups = (("images", "图片", ("added", "removed", "changed_content")), ("hyperlinks", "超链接", ("added", "removed", "changed_destination", "changed_label", "changed_content")))
    statuses = {"added": "新增", "removed": "移除", "changed_content": "图片内容变化",
                "changed_destination": "链接目标变化", "changed_label": "链接文字变化"}
    for kind, label, states in groups:
        section = assets.get(kind, {})
        for state in states:
            for raw in section.get(state, []) if isinstance(section, dict) else []:
                item = raw if isinstance(raw, dict) else {"value": raw}
                if state.startswith("changed") and isinstance(item.get("before"), dict):
                    old, new = item["before"], item.get("after", {})
                    title = _label(new)
                    if state == "changed_label":
                        detail = f"{_label(old)} → {_label(new)}"
                    elif state == "changed_content":
                        detail = f"{old.get('sha256') or _target(old)} → {new.get('sha256') or _target(new)}"
                    else:
                        detail = f"{_target(old)} → {_target(new)}"
                else:
                    title, detail = _label(item), _target(item)
                rows.append(f'<tr><td>{label}</td><td>{statuses[state]}</td><td>{_esc(title)}</td><td class="doc-url">{_esc(detail)}</td></tr>')
    return "".join(rows) or '<tr><td colspan="4">未发现图片或超链接变化</td></tr>'


def _shifted_pages(pages):
    groups = []
    for row in pages["aligned_pages"]:
        old, new = row["before"], row["after"]
        if row["reasons"] or old == new:
            continue
        if groups and (groups[-1][1] + 1, groups[-1][3] + 1) == (old, new):
            groups[-1][1], groups[-1][3] = old, new
        else:
            groups.append([old, old, new, new])
    def span(start, end):
        return str(start) if start == end else f"{start}–{end}"
    return "".join(f"<p>改前第 {span(a,b)} 页 → 改后第 {span(c,d)} 页，仅页码位置变动。</p>"
                   for a, b, c, d in groups)


def write_report(data: dict[str, Any], destination: Path) -> Path:
    """Write *data* as a local report and return its path."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    before = data.get("before", {}) if isinstance(data.get("before"), dict) else {}
    after = data.get("after", {}) if isinstance(data.get("after"), dict) else {}
    pages = data.get("pages", {}) if isinstance(data.get("pages"), dict) else {}
    assets = data.get("assets", {}) if isinstance(data.get("assets"), dict) else {}
    rows, blank = _page_rows(pages, before, after, destination, data.get("page_evidence", {}))
    counts_before, counts_after = assets.get("before", {}), assets.get("after", {})
    issues = []
    for side, heading in (("before", "改前"), ("after", "改后")):
        for warning in assets.get("warnings", {}).get(side, []):
            issues.append(f"<li>{heading} · {_esc(warning)}</li>")
    coverage = _esc(assets.get("coverage", ""))
    asset_note = f"<h3>需复核的引用</h3><ul>{''.join(issues)}</ul>" if issues else ""
    alignment_note = ("<p>有外观相同的重复页，插入或删除的位置按文档顺序匹配。</p>"
                      if pages.get("alignment", {}).get("repeated_page_ambiguity") else "")
    html = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Word 改前改后核对</title><style>
body{{font-family:Inter,-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.5;color:#172033;background:#f5f7fb;margin:0}}main{{max-width:1120px;margin:auto;padding:28px}}h1{{margin:0 0 12px}}h2{{margin-top:28px;font-size:1.1rem}}.meta,.cards{{display:flex;gap:12px;flex-wrap:wrap}}.card{{background:#fff;border:1px solid #dce2ed;border-radius:10px;padding:12px 16px;min-width:145px}}.n{{display:block;font-size:1.5rem;font-weight:700}}table{{border-collapse:collapse;width:100%;background:#fff}}th,td{{border:1px solid #dce2ed;padding:8px;text-align:left;vertical-align:top}}th{{background:#eef2f8}}.thumbs{{display:flex;gap:8px;flex-wrap:wrap}}.thumbs img{{display:block;width:145px;max-height:205px;object-fit:contain;border:1px solid #ccd4e1}}.doc-url{{font-family:ui-monospace,monospace;overflow-wrap:anywhere;color:#48546b}}.note{{color:#5d687a;font-size:.92rem}}
</style></head><body><main><h1>Word 改前改后核对</h1><p class="note">两份 Word 使用同一引擎预览。空白页核对忽略页边独立页码，图片和超链接按文档中实际使用的次数统计。</p>
<div class="meta"><div class="card">改前：<b>{_esc(before.get("name") or "未命名")}</b><br>{_link("打开改前 PDF", before.get("pdf"), destination)}<br>{_esc(pages["before_pages"])} 页</div><div class="card">改后：<b>{_esc(after.get("name") or "未命名")}</b><br>{_link("打开改后 PDF", after.get("pdf"), destination)}<br>{_esc(pages["after_pages"])} 页</div></div>
<div class="cards"><div class="card"><span class="n">{len(pages.get("changed_pages", []))}</span>修改页</div><div class="card"><span class="n">{len(pages.get("added_pages", []))}</span>新增页</div><div class="card"><span class="n">{len(pages.get("removed_pages", []))}</span>删除页</div><div class="card"><span class="n">{_esc("、".join(map(str, blank)) or "无")}</span>新增空白页</div></div>
<h2>页面变化</h2><table><thead><tr><th>类型</th><th>改前页码</th><th>改后页码</th><th>说明</th><th>预览</th></tr></thead><tbody>{rows}</tbody></table>{_shifted_pages(pages)}{alignment_note}
<h2>图片和超链接</h2><p>图片：改前 {counts_before.get("image_instances", "?")} 个实例，改后 {counts_after.get("image_instances", "?")} 个实例。超链接：改前 {counts_before.get("hyperlinks", "?")} 个，改后 {counts_after.get("hyperlinks", "?")} 个。</p><table><thead><tr><th>类别</th><th>状态</th><th>文字/标签</th><th>目标或指纹</th></tr></thead><tbody>{_asset_rows(assets)}</tbody></table>
{asset_note}<details><summary>核对范围与文件指纹</summary><p class="note">{coverage}</p><p class="note">改前 SHA-256：<code>{_esc(before.get("sha256", ""),100)}</code><br>改后 SHA-256：<code>{_esc(after.get("sha256", ""),100)}</code></p></details></main></body></html>'''
    destination.write_text(html, encoding="utf-8")
    return destination
