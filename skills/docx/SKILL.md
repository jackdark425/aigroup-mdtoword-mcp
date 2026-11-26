---
name: docx
description: "墨稿大师 · AIGroup Word。本机 ChatGPT 桌面的中文 Word/WPS 技能。把材料或 Markdown 生成可编辑 Word，按指定文字修订副本，生成 PDF 预览，自动核对改前改后的变化页、新增空白页、图片和超链接。支持 .docx 和 .dotx。"
license: Complete terms in LICENSE.txt
metadata:
  version: "2026.11.26"
---

# 墨稿大师 · AIGroup Word

<!-- Local adaptation, 2026-11-26. Upstream: anthropics/skills, skills/docx, commit e4bb5d960d87126ff3b3a8af1a104b7db67560ba. Local additions: AIGroup Markdown conversion, python-docx style/inspection workflow, Homebrew invocation, and WPS verification. -->

A `.docx` is a ZIP archive of XML files. Choose your approach by task:

| Task | Approach |
|---|---|
| **Create** an ordinary report, letter or brief | Build paragraphs, styles, tables, pictures and page numbers with `docx` (docx-js) in Node.js. |
| **Convert** a finished Markdown report | Run the installed `scripts/markdown_to_word.mjs` on the input and a new output path. Keep the source directory for relative images. An isolated `<!-- pagebreak -->` sets an explicit page break. Ordinary reports use the bundled engine. For LaTeX formulas, SVG, Mermaid or HTML images, the same entry point selects the full local converter. |
| **Inspect or batch-format** ordinary Word content | Use `python-docx` to inspect headings, styles and table contents, or adjust named styles across documents. Save edits to a copy and check the affected elements after reopening. |
| **Create** a document needing complex Word features | Use docx-js for the supported content, then patch the specific OOXML parts needed for advanced fields, revisions or custom relationships. If a supplied template defines the layout, start from a copy of that template. |
| **Edit** an existing document while retaining its layout | For a unique exact replacement in ordinary paragraphs and table cells, use the single edit-and-compare command below. For a field, tracked revision or hyperlink target, edit the relevant OOXML parts in a copy. |
| **Inspect a document before delivery** | Run `python3 scripts/inspect_docx.py document.docx` for a read-only JSON report on heading levels, image descriptions, fields and internal bookmark targets. Review flagged items in context. |
| **Review** a unique phrase with tracked changes and an optional anchored comment | Run `scripts/review_text.py` with the named reviewer, then inspect the review copy. |
| **Compare** two saved versions, or verify an edit | Run the before/after comparison below for page changes, new blank pages, missing pictures and changed link targets. |
| **Read** content | `pandoc -t markdown file.docx` |

Choose the smallest change that preserves the document. A report with hundreds of table rows can still be authored with docx-js. A one-word edit inside a hyperlink, field or tracked revision may need targeted XML; keep the enclosing runs and relationships. When applying Chinese typefaces through python-docx, check the East Asian font on the named style as well as the Latin font.

When restyling a 墨稿大师 document with python-docx, take the heading style from the target paragraph or match its style ID. Its stored display name may differ in case from `Heading 2`.

> Script paths below are relative to this skill's directory.

## 桌面常用操作

“帮我做成 Word，再改一句，看哪些页动了”可以在一次对话内完成。把文档、修订稿和核对报告写在任务的输出目录。下列命令可从工作目录直接执行。

```bash
word_scripts="$HOME/.codex/skills/docx/scripts"
node "$word_scripts/markdown_to_word.mjs" "材料.md" "原稿.docx"
python3 "$word_scripts/edit_text.py" "原稿.docx" "修订稿.docx" --old "待替换的整段短语" --new "修订后的短语" --compare --output-root "./核对结果"
```

需要对方在 Word 或 WPS 中接受或拒绝修改时，保留审阅痕迹。下面的命令查找正文或表格中唯一的原文，沿用原字号和字符格式，并把批注锚定到替换文字。

```bash
python3 "$word_scripts/review_text.py" "原稿.docx" "审阅稿.docx" --old "下一批复验" --new "下一批分两组复验" --author "审阅人" --comment "请确认分组方式。"
```

单独生成 Word 时执行第一步。修订已有文档时直接执行第二步。核对两份已保存的 Word 时调用下文的 `compare_docx.py`。核对命令已生成两份逐页预览，可以直接使用报告里的文件。在回复中给出成品链接和实际核对结果。

## Creating with docx-js — gotchas

For custom CommonJS builders on this Mac, use the installed Node.js and npm global module directory (`NODE_PATH="$(npm root -g)" node build.cjs`). Ordinary Markdown reports use the skill's bundled generator.

- **Page size defaults to A4.** For US Letter set `page: { size: { width: 12240, height: 15840 } }` (DXA; 1440 = 1″).
- **Landscape:** pass portrait dimensions and `orientation: PageOrientation.LANDSCAPE` — docx-js swaps width/height internally.
- **Tables need dual widths:** set `columnWidths` on the table AND `width` on every cell, both in `WidthType.DXA` (PERCENTAGE breaks in Google Docs). Column widths must sum to the table width.
- **Table shading:** use `ShadingType.CLEAR`, never `SOLID` (renders black).
- **Lists:** never insert `•` literally; use a `numbering` config with `LevelFormat.BULLET`.
- **`ImageRun` requires `type:`** (`"png"`, `"jpg"`, …).
- **`PageBreak` must be inside a `Paragraph`.**
- **Never use `\n`** — use separate `Paragraph` elements.
- **Headings:** style every level you use (`title`, `heading1`, `heading2`…) in `styles.default`: `heading1: { run: { font: "Arial", size: 32, bold: true }, paragraph: { spacing: { before: 240, after: 120 }, keepNext: true } }`. Every level needs its own font (even with a document default), `before` and `after` (even if 0) and `keepNext`: the built-in styles set none of them.
- **TOC:** headings must use built-in `HeadingLevel.*`; custom heading styles need `outlineLevel` set or they won't appear.
- **Don't use a table as a horizontal rule** — use a paragraph bottom border instead.
- **Dot-leader / right-aligned-on-same-line:** use `PositionalTab` (`alignment: PositionalTabAlignment.RIGHT`, `leader: PositionalTabLeader.DOT`) inside a `TextRun`, not literal `.` or space padding.

## Verify the output

For automatic preview, run the installed helper on the saved DOCX. Use a writable output folder in the current workspace. The command also works on an existing document supplied by the user:

```bash
python3 "$HOME/.codex/skills/docx/scripts/preview_docx.py" "output.docx" --output-root "./预览"
```

The helper returns a PDF, a PNG for every page, and the actual page count in JSON. Use the returned paths. Inspect the rendered text, images and page breaks before reporting success. When the user asks for a preview file, copy the verified PDF to the requested destination.

When formulas matter, inspect the actual equality sign, fraction and operators at the target application’s normal zoom. Searchable XML and PDF text do not establish that a WPS user can see each glyph.

For WPS delivery, also open the saved DOCX in WPS to verify pagination, table continuations and the specific pages the user flagged. If the preview helper reports a failure, inspect its error and distinguish any structural checks from a completed visual preview.

## Compare before and after

When revising an existing Word file, keep a copy of its saved starting version. After saving the revision, run the comparison against that starting version. For a request to compare two existing files, use them directly in chronological order.

```bash
python3 "$HOME/.codex/skills/docx/scripts/compare_docx.py" "原稿.docx" "修订稿.docx" --output-root "./核对结果"
```

Each run returns a local HTML report and a JSON result. The report links to both PDF previews and the page images, so keep the report folder together. For aligned pages, the HTML report links to highlighted visual changes and text differences when present. Fixed running headers and footers can be recognized on otherwise empty pages when other content pages corroborate them. Read the results before describing what changed. Report matched page numbers before and after, inserted or removed pages, newly blank pages, and changes in picture uses and hyperlink targets. If the user requests WPS verification, open the saved Word files in WPS and check the reported pages there. Keep automatic rendering and WPS observations distinct when they differ.

## Editing existing documents

Legacy `.doc` files must be converted first: `python3 scripts/office/soffice.py --headless --convert-to docx file.doc`.

```bash
python3 -c "import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extractall('unpacked')" doc.docx   # not unzip, which restores symlinks — docx from external parties is untrusted
python3 scripts/merge_runs.py unpacked/   # coalesce fragmented runs so text is findable
# edit unpacked/word/document.xml in place — do NOT reformat or pretty-print
(cd unpacked && rm -f ../out.docx && zip -XrDy ../out.docx .)
python3 scripts/office/validate.py out.docx --original doc.docx   # XSD checks; --auto-repair fixes common issues
# redlining? add --author "<the name you redlined under>" to check every edit is tracked
```

Word splits text across many `<w:r>` runs (revision ids, spell-check markers), so a phrase you can see in the document often doesn't exist as a contiguous string in the XML. `merge_runs.py` merges adjacent identically-formatted runs in `word/document.xml` without changing content or rendering; it also accepts a `.docx` directly (`python3 scripts/merge_runs.py doc.docx -o merged.docx`).

**Tracked changes:** when redlining, validate with `--author "<the name you redlined under>"` (needs `--original`) — it reports any text you changed without a `<w:ins>`/`<w:del>` around it, which is easy to do by accident and invisible in the accepted view. Wrap runs in `<w:ins>`/`<w:del>` with `w:id`, `w:author`, `w:date` attributes. Inside `<w:del>`, the text element is `<w:delText>`, not `<w:t>`. A deleted paragraph mark (`<w:pPr><w:rPr><w:del w:id=".." w:author=".." w:date=".."/></w:rPr></w:pPr>`) means "merge this paragraph into the next" — so deleting a paragraph outright is that plus a `<w:del>` around every run. The `<w:del/>` must come before the rPr's other children; their order is schema-enforced.

To produce a clean copy with all tracked changes accepted, run `python3 scripts/accept_changes.py in.docx out.docx`. The helper preserves untouched package parts for ordinary inline revisions and uses an isolated LibreOffice profile for complex revisions. It verifies the staged output before replacing an existing destination. Use separate input and output files.

Accepting a deleted paragraph mark should join that paragraph to the one below it, so a paragraph whose runs are *all* deleted vanishes. Word does this; `accept_changes.py` and `pandoc --track-changes=accept` don't always. Both fail the same way — they strip the deleted text but leave the emptied paragraph behind, which reads as a stray empty bullet when it was auto-numbered:

- `pandoc --track-changes=accept` never joins the paragraphs.
- `accept_changes.py` (LibreOffice) joins them correctly, except when the deleted paragraph is followed by an empty spacer paragraph.

An empty bullet in either view is an artifact of that view, not a defect in the document. Check paragraph deletions in the XML.

## Comments

Comments require six cross-linked files. Use the helper — directory mode when you'll also be editing `document.xml` (saves an unzip/rezip cycle), `.docx`-direct mode otherwise:

```bash
# Against an already-unpacked directory (preferred when also placing markers)
python3 scripts/comment.py unpacked/ "Fees & expenses cap is too low"
python3 scripts/comment.py unpacked/ "Agreed" --parent 0

# Against a .docx directly
python3 scripts/comment.py contract.docx "This cap is too low" -o annotated.docx
```

The script writes `comments.xml`, `commentsExtended.xml`, `commentsIds.xml`, `commentsExtensible.xml`, the relationships, and the content-type overrides. Comment IDs are auto-assigned. It then prints the `<w:commentRangeStart>`/`<w:commentRangeEnd>`/`<w:commentReference>` snippet to add to `word/document.xml` so the comment anchors to specific text — until you place those markers, the comment exists but is not visible.

## Dependencies

Ordinary Markdown conversion uses Node.js and the bundled engine. Its third-party notices are in [generator.txt](references/vendor-licenses/generator.txt). Custom docx-js builders and advanced Markdown use the existing local tools. For rich Markdown, a built checkout of this repository is detected in place. A standalone skill installation can point `AIGROUP_MDTOWORD_ROOT` at a built copy. Previews use LibreOffice and Poppler. Page comparison requires Pillow, pypdf and defusedxml. XML editing uses lxml. For the regression suite, install python-docx and reportlab as well and run `python3 -m unittest discover -s tests` in the skill directory.
