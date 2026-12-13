# Markdown 转 Word · Machine Pay 调用版

这是一个免费的 Agent Skill。它把 Markdown 发送到在线转换服务，付款确认后将生成的可编辑 `.docx` 保存到本机。支持中文、标题、列表和表格。在线服务暂不嵌入外链图片。

**直接调用，支付宝按份付款。** 免费下载调用版即可报价，无需申请 API 密钥。金额以每笔支付宝报价为准。

## 安装和使用

1. 在 GitHub 下载本分支，将 `markdown-to-word-paid` 文件夹放进你的 Agent 的技能目录。Codex 可以放到项目的 `.agents/skills/`。
2. 准备 Node.js 20 或更新版本、可联网的运行环境和[支付宝官方 `alipay-bot`](https://github.com/alipay/payment-skills)。
3. 告诉 Agent「用 `markdown-to-word-paid` 把 `文件.md` 转成 Word，先给我看报价」。逐笔确认金额，完成支付宝付款后，让 Agent 查询并保存文件。

命令行用户可以从仓库根目录运行：

```bash
node markdown-to-word-paid/scripts/word.mjs quote 文件.md --state .word-order.json
node markdown-to-word-paid/scripts/word.mjs pay --state .word-order.json --approve "<报价中的数字金额>" --session-id "<当前 Agent 会话 ID>"
node markdown-to-word-paid/scripts/word.mjs collect --state .word-order.json
```

仅在确认转换价格和收款方后执行 `pay`。付款确认页由支付宝提供。`collect` 只查询原订单并取件。订单文件包含原始 Markdown 和取件信息，应留在本机。转换请求和付款后的取件流程会通过网络处理输入。测试时请使用示例内容或获准提交的材料。

## 直接调用 API

对 `https://aigroup-mdtoword-pay-test.jackdark425.workers.dev/convert` 发 `POST`，提交 JSON 格式的 `markdown` 和以 `.docx` 结尾的 `filename`，并把随机 UUID v4 放进 `Idempotency-Key`。首次请求返回 `402` 和 `amtPaymentLink`，在支持 Machine Pay 的客户端中使用它发起付款。付款后，客户端用同一个请求体和 `Idempotency-Key` 重试，并带上支付宝 `Payment-Proof`。服务核验凭证后返回 `.docx`。带 `?format=json` 时返回包含 `docx_base64` 的 JSON。

自己接入时给请求设置能标识应用的 `User-Agent`，例如 `MyWordClient/1.0`。Cloudflare 的 `workers.dev` 会拦截部分库的默认标识，例如 Python `urllib`。[Cloudflare 使用说明](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-1xxx-errors/error-1010/)

[支付宝接入说明](https://aipay.alipay.com/docs/ai-receive/MACHINE_PAY.html) · [反馈问题](https://github.com/jackdark425/aigroup-mdtoword-mcp/issues)
