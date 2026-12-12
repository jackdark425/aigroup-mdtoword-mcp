# Markdown 转 Word · Machine Pay 调用版

这是一个免费的 Agent Skill。它把 Markdown 发送到在线转换服务，付款确认后将生成的可编辑 `.docx` 保存到本机。支持中文、标题、列表和表格。试用服务暂不嵌入外链图片。

**调用版免费下载。文档转换按份收费，金额以每笔支付宝报价为准。** 目前采用邀请试用。需要调用密钥的用户可以在 [GitHub Issues](https://github.com/jackdark425/aigroup-mdtoword-mcp/issues) 留言说明用途，维护者通过双方确认的私密渠道发放密钥。请勿在 Issue 中贴文档、密钥或付款信息。

## 安装和使用

1. 在 GitHub 下载本分支，将 `markdown-to-word-paid` 文件夹放进你的 Agent 的技能目录。Codex 可以放到项目的 `.agents/skills/`。
2. 准备 Node.js 20 或更新版本、可联网的运行环境和[支付宝官方 `alipay-bot`](https://github.com/alipay/payment-skills)。把维护者发给你的密钥在本机设为环境变量 `WORD_CONVERT_API_KEY`。
3. 告诉 Agent「用 `markdown-to-word-paid` 把 `文件.md` 转成 Word，先给我看报价」。逐笔确认金额，完成支付宝付款后，让 Agent 查询并保存文件。

命令行用户可以从仓库根目录运行：

```bash
node markdown-to-word-paid/scripts/word.mjs quote 文件.md --state .word-order.json
node markdown-to-word-paid/scripts/word.mjs pay --state .word-order.json --approve "<报价中的数字金额>" --session-id "<当前 Agent 会话 ID>"
node markdown-to-word-paid/scripts/word.mjs collect --state .word-order.json
```

仅在确认转换价格和收款方后执行 `pay`。付款确认页由支付宝提供。`collect` 只查询原订单并取件。订单文件包含原始 Markdown 和取件信息，应留在本机。转换请求和付款后的取件流程会通过网络处理输入。测试时请使用示例内容或获准提交的材料。
