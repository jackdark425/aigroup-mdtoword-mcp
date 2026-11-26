import { readFile, writeFile, rename, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { statSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { withPageBreaks } from './markdown_pagebreaks.mjs';

const [input, output] = process.argv.slice(2);
if (!input || !output) {
  throw new Error('Usage: node markdown_to_word.mjs input.md output.docx');
}
const source = resolve(input);
const destination = resolve(output);
if (source === destination) {
  throw new Error('Choose a separate .docx output file.');
}
// A skill installed on its own can also use a separately built checkout.
const checkout = fileURLToPath(new URL('../../../', import.meta.url));
const checkoutManifest = join(checkout, 'package.json');
const isProjectCheckout = !process.env.AIGROUP_MDTOWORD_ROOT &&
  statSync(checkoutManifest, { throwIfNoEntry: false })?.isFile() &&
  JSON.parse(await readFile(checkoutManifest, 'utf8')).name === 'aigroup-mdtoword-mcp' &&
  statSync(join(checkout, 'dist/converter/markdown.js'), { throwIfNoEntry: false })?.isFile();
const root = process.env.AIGROUP_MDTOWORD_ROOT ||
  (isProjectCheckout ? checkout : join(homedir(), 'codex', 'aigroup-mdtoword-mcp'));
const moduleUrl = pathToFileURL(join(root, 'dist', 'converter', 'markdown.js'));
if (!statSync(moduleUrl, {throwIfNoEntry: false})?.isFile()) {
  throw new Error('此稿件需要墨稿大师完整转换器。请将 AIGROUP_MDTOWORD_ROOT 指向已构建的 aigroup-mdtoword-mcp 全功能目录。');
}
const { DocxMarkdownConverter } = await import(moduleUrl.href);
// Use the same docx ESM constructors as this converter's packer.
const docxPackage = join(root, 'node_modules', 'docx');
const { module: esmEntry } = JSON.parse(await readFile(join(docxPackage, 'package.json'), 'utf8'));
const { ExternalHyperlink, InternalHyperlink, Paragraph, PageBreak } =
  await import(pathToFileURL(join(docxPackage, esmEntry)).href);

class RichConverter extends DocxMarkdownConverter {
  async processTokens(tokens, math) {
    return withPageBreaks(tokens, chunk => super.processTokens(chunk, math), Paragraph, PageBreak);
  }

  async processInlineContentAsync(token, heading, math) {
    if (!token.children?.some(c => c.type === 'link_open')) {
      return super.processInlineContentAsync(token, heading, math);
    }
    const render = children => super.processInlineContentAsync({...token, children}, heading, math);
    const result = [];
    let pending = [];
    let link;
    for (const child of token.children) {
      if (child.type === 'link_open') {
        result.push(...await render(pending));
        pending = [];
        link = child.attrGet('href');
      } else if (child.type === 'link_close') {
        const children = await render(pending);
        result.push(link.startsWith('#')
          ? new InternalHyperlink({anchor: link.slice(1), children})
          : new ExternalHyperlink({link, children}));
        pending = [];
        link = undefined;
      } else {
        pending.push(child);
      }
    }
    result.push(...await render(pending));
    return result;
  }
}
const converter = new RichConverter(undefined, dirname(source));
// markdown-it stores image destinations as URLs. The local image loader expects filesystem paths.
converter.md.core.ruler.after('inline', 'local_image_paths', ({ tokens }) => {
  for (const block of tokens) {
    for (const token of block.children || []) {
      if (token.type !== 'image') continue;
      const src = token.attrGet('src');
      if (!src || /^(?:https?:|data:|\/\/)/i.test(src)) continue;
      const imagePath = fileURLToPath(new URL(src, pathToFileURL(source)));
      if (!statSync(imagePath, { throwIfNoEntry: false })?.isFile()) {
        throw new Error(`Markdown 图片文件不存在：${imagePath}`);
      }
      token.attrSet('src', imagePath);
    }
  }
});
const document = await converter.convert(await readFile(source, 'utf8'));
const temporary = join(dirname(destination), '.aigroup-' + randomUUID() + '.tmp');
try {
  await writeFile(temporary, document, {flag: 'wx'});
  await rename(temporary, destination);
} finally {
  await rm(temporary, {force: true});
}
console.log(JSON.stringify({docx: destination, bytes: document.length}));
