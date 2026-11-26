/** Apply standalone Markdown page breaks to both Word converters. */
const marker = token => token.type === 'html_block' && /^<!--\s*pagebreak\s*-->$/i.test(token.content.trim());

function startOnNewPage(paragraph, Paragraph) {
  // docx-js has already built this paragraph's styled runs, list IDs and links.
  // Add the native property in Word's pPr schema order without recreating them.
  const properties = paragraph.properties.root;
  if (properties.some(property => property.rootKey === 'w:pageBreakBefore')) return;
  const beforeBreak = ['w:pStyle', 'w:keepNext', 'w:keepLines'];
  const index = properties.findIndex(property => !beforeBreak.includes(property.rootKey));
  const breakProperty = new Paragraph({pageBreakBefore: true}).properties.root[0];
  properties.splice(index < 0 ? properties.length : index, 0, breakProperty);
}

export async function withPageBreaks(tokens, render, Paragraph, PageBreak) {
  if (!tokens.some(marker)) return render(tokens);
  let start = 0;
  let pending = 0;
  const output = [];
  for (let i = 0; i <= tokens.length; i++) {
    if (i < tokens.length && !marker(tokens[i])) continue;
    const chunk = tokens.slice(start, i);
    const blocks = chunk.length ? await render(chunk) : [];
    if (pending && (blocks.length || i === tokens.length)) {
      if (pending === 1 && output.length && blocks.length) {
        if (blocks[0] instanceof Paragraph) {
          startOnNewPage(blocks[0], Paragraph);
        } else {
          // A table has no top-level paragraph properties. Its one-twip anchor
          // starts the next page and stays with the table's first row.
          output.push(new Paragraph({pageBreakBefore: true, keepNext: true,
            spacing: {before: 0, after: 0, line: 1, lineRule: 'exact'}}));
        }
      } else {
        // Leading, trailing and consecutive markers can intentionally create blank pages.
        for (let n = 0; n < pending; n++) output.push(new Paragraph({children: [new PageBreak()]}));
      }
      pending = 0;
    }
    output.push(...blocks);
    if (i < tokens.length) pending++;
    start = i + 1;
  }
  return output;
}
