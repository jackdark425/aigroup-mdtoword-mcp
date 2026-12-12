---
name: markdown-to-word-paid
description: 使用按份付费的 Markdown 转 Word 服务生成可编辑 DOCX，支持中文、标题、列表、表格。用户明确要求使用这个在线服务、查询转 Word 报价，或继续取回该服务的已付费文件时使用。
---

# Markdown 转 Word

需要 Node.js 20 或更新版本、联网权限、提供者签发的 `WORD_CONVERT_API_KEY` 和支付宝官方 `alipay-bot`。每份转换独立报价。请求会把用户提供的 Markdown 发给在线服务，支付宝客户端会在取件时重放原请求。让用户确认处理内容和支付金额，避免把包含隐私或机密的材料放进测试订单。

- 报价时运行 `node scripts/word.mjs quote <Markdown路径> --state <当前工作目录的私有订单文件>`。相对脚本路径从本 Skill 的目录解析。需要自定义 DOCX 名称时可传 `--filename`。向用户报告服务和报价，等待该笔付款授权。
- 用户授权后，用 `node scripts/word.mjs pay --state <同一文件> --approve <准确金额>`。Codex 从 `CODEX_THREAD_ID` 取当前会话标识，其他 Agent 用 `--session-id` 传入当前真实会话标识。如果支付宝返回确认链接，原样交给用户并等待其确认。该命令可能按用户的钱包授权完成实际付款。
- 用户说已付款后，运行 `node scripts/word.mjs collect --state <同一文件>`。付款已完成时一律查询这笔订单。确认报告已保存 DOCX，再给用户文件链接。

密钥通过 `WORD_CONVERT_API_KEY` 传给脚本。请提示用户通过提供者的私密渠道申请和设置密钥。保留同一个订单状态文件以便恢复交付。状态不明确时先查原订单，避免重复付款。
