/** Select the built-in renderer or the original full AIGroup converter for rich content. */
import { readFile } from 'node:fs/promises';
import { extname, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import engine from './vendor/converter.cjs';

function needsFullEngine(token, base) {
  if (token.type === 'fence' && /^mermaid\b/i.test(token.info.trim())) return true;
  if ((token.type === 'html_inline' || token.type === 'html_block') && /<img\b/i.test(token.content)) return true;
  if (token.type === 'image') {
    const src = token.attrGet('src');
    if (/^data:/i.test(src)) return !/^data:image\/(png|jpe?g|gif|bmp);base64,/i.test(src);
    const url = new URL(src, base);
    if (url.protocol !== 'file:' || url.hostname || !/\.(png|jpe?g|gif|bmp)$/i.test(url.pathname)) return true;
  }
  return token.children?.some(child => needsFullEngine(child, base)) || false;
}

async function main() {
  const [input, output, ...rest] = process.argv.slice(2);
  if (!input || !output || rest.length) throw new Error('用法：node markdown_to_word.mjs input.md output.docx');
  const source = resolve(input);
  if (source === resolve(output) || extname(output).toLowerCase() !== '.docx') {
    throw new Error('请选择独立的 .docx 输出文件。');
  }
  const markdown = await readFile(source, 'utf8');
  const parser = new engine.Converter().md;
  const base = pathToFileURL(source);
  // A formula can appear inside bold or a hyperlink, including Markdown headings and cells.
  const rich = process.env.AIGROUP_MDTOWORD_ROOT || /\$[^$]+\$/m.test(markdown) ||
    parser.parse(markdown, {}).some(token => needsFullEngine(token, base));
  await import(rich ? './markdown_full.mjs' : './markdown_offline.mjs');
}
main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
