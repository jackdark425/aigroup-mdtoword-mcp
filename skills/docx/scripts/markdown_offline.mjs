/** Local Markdown-to-DOCX adapter, AIGroup. Requires Node.js 18 or later. */
import { readFile, writeFile, rename, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { dirname, resolve, extname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import engine from './vendor/converter.cjs';
import { withPageBreaks } from './markdown_pagebreaks.mjs';

const { Converter, ExternalHyperlink, InternalHyperlink, TextRun, PageBreak, Paragraph, ImageRun,
        imageSize, Table, TableCell, TableRow, WidthType } = engine;

class LocalConverter extends Converter {
  constructor(source) {
    super();
    this.source = source;
  }

  async createImageRun(token) {
    const src = token.attrGet('src');
    let buffer;
    if (/^data:/i.test(src)) {
      const match = src.match(/^data:image\/(?:png|jpe?g|gif|bmp);base64,([a-z0-9+/=\s]+)$/i);
      if (!match) throw new Error('不支持此内嵌图片格式。请使用 PNG、JPEG、GIF 或 BMP。');
      buffer = Buffer.from(match[1], 'base64');
    } else {
      const url = new URL(src, pathToFileURL(this.source));
      if (url.protocol !== 'file:' || url.hostname) {
        throw new Error('请将图片保存在输入文件旁，用相对路径引用：' + src);
      }
      buffer = await readFile(fileURLToPath(url));
    }
    const { width, height, type } = imageSize(buffer);
    if (!width || !height || !['png','jpg','gif','bmp'].includes(type)) {
      throw new Error('无法嵌入此图片。请使用 PNG、JPEG、GIF 或 BMP。');
    }
    const scale = Math.min(1, 540 / width, 570 / height);
    const label = token.content || token.attrGet('title') || '图片';
    return new ImageRun({type, data: buffer,
      transformation: {width: Math.round(width * scale), height: Math.round(height * scale)},
      altText: {title:label, description:label, name:label}});
  }

  async processInlineContentAsync(token, headingLevel, mathBlocks) {
    const runs = [];
    const style = this.convertTextStyleToDocx(this.getTextStyle(headingLevel));
    const stack = [];
    let link = null;
    for (const part of token.children || []) {
      let destination = link ? link.children : runs;
      if (part.type === 'link_open') {
        link = {target: part.attrGet('href'), children: []};
      } else if (part.type === 'link_close' && link) {
        const {target, children} = link;
        runs.push(target.startsWith('#')
          ? new InternalHyperlink({anchor: target.slice(1),children})
          : new ExternalHyperlink({link: target,children}));
        link = null;
      } else if (['strong_open','em_open','s_open'].includes(part.type)) {
        stack.push(part.type.split('_')[0]);
      } else if (['strong_close','em_close','s_close'].includes(part.type)) {
        stack.pop();
      } else if (part.type === 'image') {
        destination.push(await this.createImageRun(part));
      } else if (part.type === 'softbreak' || part.type === 'hardbreak') {
        destination.push(new TextRun({break:1}));
      } else if (part.type === 'text' || part.type === 'code_inline') {
        if (part.type === 'text' && !link && !stack.length && /\[MATH_(?:BLOCK|INLINE)_\d+\]/.test(part.content)) {
          destination.push(...await super.processInlineContentAsync({children:[part]},headingLevel,mathBlocks));
        } else {
          const runStyle = {...style};
          if (part.type === 'code_inline') runStyle.font = 'Courier New';
          if (link) Object.assign(runStyle,{color:'096B80',underline:{}});
          if (stack.includes('strong')) runStyle.bold = true;
          if (stack.includes('em')) runStyle.italics = true;
          if (stack.includes('s')) runStyle.strike = true;
          destination.push(new TextRun({...runStyle, text:part.content}));
        }
      }
    }
    return runs;
  }

  createTable(rows) {
    return new Table({width:{size:100,type:WidthType.PERCENTAGE},
      rows:rows.map((cells,i) => new TableRow({tableHeader:i === 0, children:cells.map(children =>
        new TableCell({children:[new Paragraph({children})],
          shading:i === 0 ? {fill:'D9E9ED'} : undefined,
          margins:{left:100,right:100,top:65,bottom:65}}))}))});
  }

  async processTokens(tokens, mathBlocks) {
    if (tokens.some(token => token.type === 'fence' && token.info.trim().toLowerCase() === 'mermaid')) {
      throw new Error('请先将 Mermaid 图导出为 PNG，再将图片插入 Markdown。');
    }
    return withPageBreaks(tokens, chunk => super.processTokens(chunk, mathBlocks), Paragraph, PageBreak);
  }
}

async function main() {
  const [input, output, ...rest] = process.argv.slice(2);
  if (!input || !output || rest.length) throw new Error('用法：node markdown_to_word.mjs input.md output.docx');
  const source = resolve(input);
  const target = resolve(output);
  if (source === target || extname(target).toLowerCase() !== '.docx') {
    throw new Error('请选择独立的 .docx 输出文件。');
  }
  const converter = new LocalConverter(source);
  const bytes = await converter.convert(await readFile(source,'utf8'));
  const temp = resolve(dirname(target),'.aigroup-' + randomUUID() + '.tmp');
  try {
    await writeFile(temp, bytes, {flag:'wx'});
    await rename(temp,target);
  } finally {
    await rm(temp, {force:true});
  }
  console.log(JSON.stringify({docx:target,bytes:bytes.length}));
}
main().catch(error => { console.error(error.message); process.exitCode=1; });
