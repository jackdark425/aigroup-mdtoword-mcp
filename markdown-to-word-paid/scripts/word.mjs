#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { existsSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { basename, extname, resolve } from 'node:path';
import { parseArgs } from 'node:util';

const endpoint = 'https://aigroup-mdtoword-pay-test.jackdark425.workers.dev/convert?format=json';
const docxType = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const expiryMs = 20 * 60 * 1000;
const maxBodyBytes = 96 * 1024;
const saleName = 'Markdown 转 Word';

function fail(message) {
  throw new Error(message);
}

function saveState(file, order, create = false) {
  const data = JSON.stringify(order);
  const temporary = `${file}.${randomUUID()}.pending-lock`;
  writeFileSync(create ? file : temporary, data, { mode: 0o600, flag: 'wx' });
  if (create) return;
  try {
    renameSync(temporary, file);
  } finally {
    rmSync(temporary, { force: true });
  }
}

function loadState(file) {
  if (!existsSync(file)) fail('订单文件不存在。请先获取报价。');
  const order = JSON.parse(readFileSync(file, 'utf8'));
  if (!/^[a-f0-9-]{36}$/.test(order.idempotencyKey) || typeof order.body !== 'string' ||
      (order.keyHash !== null && !/^[a-f0-9]{64}$/.test(order.keyHash ?? ''))) {
    fail('订单文件格式无效。请用原订单文件。');
  }
  return order;
}

function amount(value) {
  return typeof value === 'string' && /^\d{1,2}\.\d{2}$/.test(value) && Number(value) > 0 && Number(value) <= 50;
}

function requestHeaders(order) {
  const headers = {
    'Content-Type': 'application/json',
    'Idempotency-Key': order.idempotencyKey,
    'User-Agent': 'AIGroup-Word-Machine-Pay/1.1',
  };
  if (order.keyHash === null) return headers;
  const key = process.env.WORD_CONVERT_API_KEY ?? '';
  if (!/^word-client-v1\.[a-f0-9]{64}$/.test(key) || createHash('sha256').update(key).digest('hex') !== order.keyHash) {
    fail('旧的邀请试用订单需要原 WORD_CONVERT_API_KEY 才能继续。');
  }
  return { ...headers, 'X-Word-Client-Key': key };
}

function requestArgs(order) {
  const headers = Object.entries(requestHeaders(order)).flatMap(([name, value]) => ['--header', `${name}:${value}`]);
  return ['--resource-url', endpoint, '--method', 'POST', '--data', order.body,
    ...headers, '--json'];
}

function alipay(args) {
  const result = spawnSync('alipay-bot', args, { encoding: 'utf8', timeout: 60000, maxBuffer: 8 * 1024 * 1024 });
  if (result.error?.code === 'ENOENT') return { cliUnavailable: true };
  try {
    return JSON.parse(result.stdout);
  } catch {
    fail('支付宝客户端没有返回可核验的结果。先确认原订单状态。');
  }
}

function buyerOrder(value) {
  return typeof value === 'string' && /^\d{32}$/.test(value) && value.slice(10, 14) === '8282';
}

function confirmLink(result) {
  const value = result.shortAccessUrl ?? result.confirmPaymentDTO?.shortUrl ?? result.accessUrl;
  if (typeof value !== 'string') fail('支付宝没有返回付款确认链接。');
  const url = new URL(value);
  if (url.protocol !== 'https:' || url.username || url.password ||
      (url.hostname !== 'u.alipay.cn' && !url.hostname.endsWith('.alipay.com'))) {
    fail('付款确认链接未通过支付宝域名检查。');
  }
  return value;
}

function requestedOutput(order, chosen) {
  const original = JSON.parse(order.body).filename;
  if (!/^[\p{L}\p{N} _.-]{1,115}\.docx$/u.test(original)) fail('订单中的输出文件名无效。');
  const output = resolve(chosen ?? original);
  if (existsSync(output)) fail('输出文件已存在。请用 --output 选择新位置。');
  return output;
}

function saveDocument(result, order, file, output) {
  if (result.amount !== order.amount || result.resourceResponse?.status !== 200) {
    fail('支付宝还没有返回这笔订单的 Word 文件。请查询原订单。');
  }
  const payload = typeof result.resourceResponse.body === 'string'
    ? JSON.parse(result.resourceResponse.body) : result.resourceResponse.body;
  const { order_id, filename, content_type, bytes, docx_base64 } = payload ?? {};
  if (order_id !== order.merchantOrder || filename !== JSON.parse(order.body).filename ||
      content_type !== docxType || !Number.isInteger(bytes) || bytes < 4 || typeof docx_base64 !== 'string') {
    fail('转换结果与原订单不匹配。');
  }
  const data = Buffer.from(docx_base64, 'base64');
  if (data.length !== bytes || data.toString('base64') !== docx_base64 ||
      data.readUInt32LE(0) !== 0x04034b50 || !data.includes(Buffer.from('word/document.xml'))) {
    fail('转换结果不是完整的 DOCX 文件。');
  }
  writeFileSync(output, data, { mode: 0o600, flag: 'wx' });
  const next = { ...order, savedFile: output, fulfillment: result.fulfillmentResponse?.isFulfillmentSuccess === true };
  saveState(file, next);
  console.log(JSON.stringify({ status: 'saved', amount: order.amount, path: output, fulfillment: next.fulfillment }));
}

async function quote(input, filename, file) {
  if (!input) fail('报价需要一个 Markdown 文件。');
  if (statSync(input).size > maxBodyBytes) fail('Markdown 文件超过调用版大小限制。');
  const markdown = readFileSync(input, 'utf8');
  if (!markdown.trim() || markdown.trim().length > 50000) fail('请输入 1 到 50,000 字符的 Markdown。');
  const suggested = basename(input, extname(input));
  const output = filename ?? `${suggested.replace(/[^\p{L}\p{N} _.-]/gu, '_').slice(0, 115) || 'document'}.docx`;
  if (!/^[\p{L}\p{N} _.-]{1,115}\.docx$/u.test(output)) fail('文件名须以 .docx 结尾。');
  const body = JSON.stringify({ markdown, filename: output });
  if (Buffer.byteLength(body) > maxBodyBytes) fail('转换请求超过调用版大小限制。');
  const hasState = existsSync(file);
  const order = hasState ? loadState(file) : { body, idempotencyKey: randomUUID(), keyHash: null, createdAt: Date.now() };
  if (order.body !== body || order.startedAt) fail('这个订单文件已用于其他内容或已进入付款流程。');
  if (!hasState) saveState(file, order, true);
  const response = await fetch(endpoint, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(17000), body,
    headers: requestHeaders(order),
  });
  if (response.status === 401) fail('服务拒绝了这笔请求。旧邀请试用订单须使用原密钥。');
  if (response.status === 429) fail('请求过于频繁。请稍后用同一订单文件重试。');
  if (response.status === 410) fail('原报价已过期。确认没有扣款后，可用新的订单文件重新报价。');
  if (response.status !== 402) fail(`服务暂时无法报价（HTTP ${response.status}）。可用同一订单文件重试。`);
  const { amount: price, currency, order_id } = await response.json();
  const link = response.headers.get('amtPaymentLink');
  if (!amount(price) || currency !== 'CNY' || !/^[a-f0-9]{32}$/.test(order_id) || !/^[!-~]{1,256}$/.test(link ?? '')) {
    fail('服务返回的报价格式异常。');
  }
  if (order.link && (order.link !== link || order.amount !== price || order.merchantOrder !== order_id)) {
    fail('现有订单的报价不一致。');
  }
  saveState(file, { ...order, link, amount: price, merchantOrder: order_id });
  console.log(JSON.stringify({ status: 'quoted', service: saleName, amount: price, currency, state: file }));
}

function pay(order, values, file) {
  if (!amount(order.amount) || values.approve !== order.amount || !order.link) fail('先获取报价，再用 --approve 输入你确认的金额。');
  if (order.startedAt) fail('本订单已发起付款。请用 collect 查询。');
  if (Date.now() >= order.createdAt + expiryMs) fail('报价已过期。请用新的订单文件重新报价。');
  const sessionId = values['session-id'] ?? process.env.CODEX_THREAD_ID;
  if (!sessionId?.trim()) fail('请用 --session-id 传入当前 Agent 的会话标识。');
  const output = requestedOutput(order, values.output);
  const replay = requestArgs(order);
  const started = { ...order, startedAt: Date.now() };
  saveState(file, started);
  const result = alipay(['402-buyer-pay', '--session-id', sessionId, '--amt-payment-link', order.link,
    '--intent-summary', `原始请求：将已确认的 Markdown 转换为 Word，用户授权本次支付 ¥${order.amount}。`,
    ...replay]);
  if (result.cliUnavailable) {
    saveState(file, order);
    fail('找不到 alipay-bot。请按支付宝官方说明安装后重试。');
  }
  const pending = buyerOrder(result.outShakeNo) ? { ...started, outShakeNo: result.outShakeNo } : started;
  saveState(file, pending);
  if (result.amount !== order.amount) fail('支付宝结果金额与原报价不一致。请核对原订单。');
  if (result.resourceResponse?.status === 200) return saveDocument(result, pending, file, output);
  if (result.status === 'OPEN_LINK_CREATED' && pending.outShakeNo) {
    console.log(JSON.stringify({ status: 'awaiting_confirmation', amount: order.amount, url: confirmLink(result) }));
    return;
  }
  fail('支付宝尚未交付 Word 文件。请查询原订单，避免重复付款。');
}

function collect(order, values, file) {
  if (order.savedFile && existsSync(order.savedFile)) {
    console.log(JSON.stringify({ status: 'saved', amount: order.amount, path: order.savedFile, fulfillment: order.fulfillment }));
    return;
  }
  if (!buyerOrder(order.outShakeNo)) fail('当前状态没有支付宝查询单号。请先在支付宝核对这笔订单。');
  const output = requestedOutput(order, values.output);
  const result = alipay(['402-query-payment-status', '--out-shake-no', order.outShakeNo, ...requestArgs(order)]);
  if (result.cliUnavailable) fail('找不到 alipay-bot。请按支付宝官方说明安装。');
  if (result.outShakeNo && result.outShakeNo !== order.outShakeNo) fail('支付宝返回了其他订单。');
  if (result.resourceResponse?.status !== 200) {
    fail(result.paymentCompleted === true
      ? '支付宝确认付款成功，文件暂未取回。保留原订单文件并联系维护者。'
      : '暂未取得已付费文件。请核对支付宝付款状态，再查询同一订单。');
  }
  saveDocument(result, order, file, output);
}

async function main() {
  const [command, ...args] = process.argv.slice(2);
  if (!command || command === '--help') {
    console.log('用法：word.mjs quote <file.md> --state <order.json> | pay --state <order.json> --approve <amount> | collect --state <order.json>');
    return;
  }
  const { values, positionals } = parseArgs({ args, allowPositionals: true, options: {
    state: { type: 'string' }, filename: { type: 'string' }, output: { type: 'string' }, approve: { type: 'string' },
    'session-id': { type: 'string' },
  } });
  if (!values.state) fail('请用 --state 指定私有订单文件。');
  const file = resolve(values.state);
  if (!['quote', 'pay', 'collect'].includes(command)) fail('请选择 quote、pay 或 collect。');
  const lock = `${file}.pending-lock`;
  try {
    writeFileSync(lock, '', { mode: 0o600, flag: 'wx' });
  } catch (error) {
    if (error.code === 'EEXIST') fail('该订单正在处理。若上一次运行异常中断，请先核对付款状态。');
    throw error;
  }
  try {
    if (command === 'quote') return await quote(positionals[0], values.filename, file);
    const order = loadState(file);
    return command === 'pay' ? pay(order, values, file) : collect(order, values, file);
  } finally {
    rmSync(lock, { force: true });
  }
}

main().catch(error => {
  console.error(error instanceof SyntaxError ? '订单文件或服务返回格式异常。' : error.message);
  process.exitCode = 1;
});
