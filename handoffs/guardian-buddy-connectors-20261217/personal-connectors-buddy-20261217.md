# 个人 Connector 统一复用 Buddy（2026-12-17）

## 用户决定与当前事实

用户说明 Buddy 已有 Connector，要求 Code Anywhere 一起整合到 Buddy；后续优先让 Buddy 管理外部账号连接与授权，Code Anywhere 作为消费端，避免另起一套 Google OAuth/凭据中心。

只读核对完成，尚未创建 Token、接通 Code Anywhere、读取邮件/云盘内容或更改部署。此前 Code Anywhere 的“我的连接”只是方案，并非可点击的已交付入口。

## 复用依据（本机源码，不等同本轮 LIVE 验收）

Buddy 工程：`/home/toc/SSE/workspace/digital-buddy`。

- `docs/ACCOUNT_API_TOKENS.md` 与 `services/server/openapi/ACCOUNT_API_TOKENS.md`：账号级 API Token 支持 Google Workspace 和 SeaTalk 的 read/full；标准 Streamable HTTP MCP 为 `https://mcp.buddy.shopee.io/mcp`，Bearer 认证；另有 HTTP Tool API。
- `web/app.js` 的 `renderApiTokens`、`startTokenEditor`：Web 侧 API tokens 页面可创建、修改权限、轮换、撤销、查看调用记录；创建时必须勾选已连接的服务，完整 Token 仅创建/轮换返回一次。
- `services/server/src/buddy-agent-mcp-gateway.mjs`：MCP 同时接受内部 Turn grant 与外部 Account Token；按授权注册工具。
- `services/server/src/buddy-tool-registry.mjs`：Account Token 可调用已实现的 Gmail/Drive/Docs/Sheets/Slides/Calendar 等 Google 能力及 SeaTalk；SPACE/Confluence 仅内部 Agent Turn，当前不能宣称对外开放全部 Connector；外部 Token 写入保持 Buddy 的确认流程。
- OpenCode 工程 `packages/schema/src/mcp.ts` 支持 remote/url/headers/oauth:false；`packages/core/src/config/variable.ts` 支持 env/file 引用，可避免把 Token 写入仓库或聊天。实际接入须再核对运行配置层级与项目作用范围。

## 实施下一步

1. Buddy Web 的 API tokens 新建 `Code Anywhere` 专用 Token；本次需求先启用 Google Workspace read，可选用户需要的 SeaTalk；不要求重新做已经有效的 Google Connector 授权。
2. Token 经受保护输入保存在 Code Anywhere 的执行环境，不索要聊天明文，不读取/复制 Buddy 底层 Google refresh token，不借用内部 Turn grant。
3. Code Anywhere 挂接 Buddy MCP，并明确启用范围；验证真实身份、工具发现及一次用户要求的邮件/Drive 只读查询，再报告接通。不同设备/CLI 的配置分发与账号授权是两件事，不能宣称已经全局装配。
4. 后续 TG 管理入口以展示连接状态、项目启用和跳转 Buddy 管理为主；需新增的服务、对外能力或登录体验另按实际缺口实现，不把已有 API 说成现成统一 TG 管理界面。

接入尚缺专用 Token 的受保护配置及实际调用验收，不应写为“已集成”。本轮未向 Buddy 会话发消息，未改 Buddy 仓库；其工作分支干净。Code Anywhere 主仓仍仅既有 browser-upload/、log/、typescript 未跟踪；agent:todo 查询为空。
