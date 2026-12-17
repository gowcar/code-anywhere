# 个人 Connector 统一复用 Buddy（2026-12-17）

> 当前范围已于2026-12-17扩展为本部署OpenCode全部项目；最新交付见 `GLOBAL-GOOGLE-DOCS.md`。

## 首轮单项目交付（历史）

原生 **work-codeanywhere** 验收项目已接通 Buddy 标准 HTTP MCP；真实 Google 身份为 `kong@shopee.com`，模型完成 Gmail 和 Drive 各 1 条列表查询，两次工具均成功、回合 succeeded。验收 Session 已归档，没有向现有业务会话投递测试。

本次是单项目的实际接入。通用 TG「我的连接」、项目启停按钮、多账号选择尚未实现；其他原生项目、独立 Codex/Claude CLI 和 m4 本机 CLI 未自动配置。SeaTalk 工具已随 Token 暴露，未实际查询；SPACE/Confluence 不属于对外 Account Token 已开放能力。

## 用户决定与凭据

- 用户要求个人 Connector 统一复用 Buddy，优先邮件和 Google Drive；复用其现有 Google 授权，不另做 Google OAuth，不复制底层 refresh token，也不借用内部 Turn grant。
- 本轮用户提供 Token 文件 `/home/toc/SSE/workspace/guardian/.attachments/digital-buddy-key.txt`，因此可从指定文件安全读取并用于此次接入；原文件权限从 0644 收紧为 0600。
- 持久凭据：`/home/toc/SSE/.config/code-anywhere/secrets/buddy-token`，文件 0600，目录 0700。完整 Token 未进聊天、命令参数、日志、仓库或交接快照。
- 项目配置只含 `{file:绝对路径}` 引用。后续轮换须由用户在 Buddy 创建/轮换后安全更新文件；本轮未测试到期、撤销、轮换，不宣称其已验收。

## 实际配置与范围

运行中原生为 `2.5.1-ca.1`，systemd 服务 `code-anywhere-opencode-work`；实际全局目录：
`/home/toc/SSE/.local/share/code-anywhere/opencode/work/config/opencode`。

本次有效配置：`/home/toc/SSE/workspace/work-codeanywhere/.opencode/opencode.json`。
采用 `mcp.servers.buddy`、`type:remote`、标准 `https://mcp.buddy.shopee.io/mcp`、Bearer 文件引用、`oauth:false`、`protocol:legacy`、`codemode:false`；连接/目录超时 30 秒，执行超时 60 秒。工具直接显示为 `buddy_google_workspace` 等。

标准项目配置实际热加载成功，`GET /api/mcp` 的该 Location 为 `buddy:connected`；产品源码目录 `/home/toc/SSE/workspace/code-anywhere` 查询为无 Buddy，证明本轮未全局启用。没有重启任何服务，也未调用会重建所有 Location 的 `/api/location/reload`。

注意发行版默认关闭 `project_overlay`：最初尝试的全局 `project/<id>/opencode.json` 未进入实际配置，已移除；不要重复写该目录后声称接通，也不要为此开启全局实验 flag。

## 真实验证

| 检查 | 结果 |
| --- | --- |
| 系统可信 TLS、未带 Token initialize | HTTP 401 |
| 带 Token initialize | HTTP 200，digital-buddy，协议 2025-03-26 |
| 实际工具发现 | 14 个，全部 readOnlyHint=true；包括 Google Workspace 和 SeaTalk |
| Gmail / Drive capabilities | 均成功 |
| Gmail profile GET | `kong@shopee.com` |
| 原生真实模型 Gmail search_messages | 仅请求 1 条，ok=true，返回 1 条 |
| 原生真实模型 Drive search_files | 仅请求 1 条、仅文件 ID 字段，ok=true，返回 1 条 |
| 模型回合 | yard/gpt-6.1-sol，经 buddy_google_workspace 两次调用，succeeded |
| 验收隔离 | 新建独立 Session，仅允许 buddy_google_workspace，其余工具 deny；结束归档 |
| 服务与会话 | 四核心服务 active、两 health=200/ok，原生 PID 和 17 个既有 pane/PID 保持 |

未抓取邮件正文或文档正文，未发送邮件、SeaTalk 消息、修改已读状态或写入 Google 数据。工具结果在模型验收 Session 内，私有验收文件仅保留状态、数量、工具名及真实身份，不另存邮件主题、正文或文件名。

实际线上工具目录没有 `gmail_list_unread`；本机 Buddy 源码虽已包含该能力，不能把源码当成线上已发布。当前验证使用已上线的 `google_workspace`。

私有证据：`state/buddy-connectors-20261217/` 下 initialize-result.json、tool-catalog.json、direct-readonly-result.json、native-mcp-result.json、native-model-result.json、runtime-before.json、final-readonly-result.json；acceptance-session.json 仅用于查验收 Session，不复制到产品仓库。

## 用户使用与后续

当前在原生 Work Code Anywhere 项目中，可直接要求“通过 Buddy 查看我的邮件”或“通过 Buddy 搜索 Google Drive”。其他项目需要各自在标准项目配置添加引用同一个受保护凭据的 Buddy MCP；远端 Node 项目的工具依旧由服务器原生引擎消费，不自动把 Token 分发到 m4 或其他设备。

后续产品实现：在 TG 展示 Buddy 连接状态、已验证账号、项目启用范围及 Buddy 管理入口；账号授权和 Token 生命周期由 Buddy 管理。此部分仍待实现，不能将本文的实际配置当作 TG 按钮已交付。

回退本项目接入：从该项目 `.opencode/opencode.json` 移除 `mcp.servers.buddy`（或置 disabled:true），等热加载后回读项目 MCP 状态；若要撤销 Token 则在 Buddy 管理页执行，不能用本地断开冒充远端撤销。本轮没有撤销现有 Token。

## 接口依据

Buddy 工程 `/home/toc/SSE/workspace/digital-buddy`：docs/ACCOUNT_API_TOKENS.md、services/server/openapi/ACCOUNT_API_TOKENS.md、buddy-agent-mcp-gateway.mjs、buddy-tool-registry.mjs。Account Token 按已授权工具注册，SPACE/Confluence 仅内部 Agent Turn；写入仍受 Buddy 的确认流程控制。

OpenCode 工程 `/home/toc/SSE/workspace/opencode-webui`：packages/schema/src/mcp.ts、packages/core/src/config/variable.ts、config/discovery.ts、config/plugin/mcp.ts。运行配置及真实调用优先于本机源码推断。
