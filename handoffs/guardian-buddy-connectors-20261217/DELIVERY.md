# Buddy Connector 接入交付（2026-12-17）

当前已按用户要求提升为本部署OpenCode全项目默认Google只读访问，原生ei-sdlc模型已真实读取此前401的Google Docs正文；最新范围、验收与使用方式见 `GLOBAL-GOOGLE-DOCS.md`。下文保留首轮单项目验证记录。

原生 `work-codeanywhere` 验收项目已接通 Buddy 标准 HTTP MCP。Google 账号确认为 `kong@shopee.com`，真实原生模型经 `buddy_google_workspace` 成功执行 Gmail 和 Drive 各 1 条列表查询；两次 ok=true，回合 succeeded，验收 Session 已归档。

## 配置与用户使用

用户在 Guardian 指定受保护输入文件，Token 持久保存在账号私有 `~/.config/code-anywhere/secrets/buddy-token`（0600，父目录0700）；附件原件也已从0644收紧为0600。完整 Token 没有进入聊天、命令参数、仓库或交接快照。

当前有效配置位于验收项目 `.opencode/opencode.json`，仅通过 `{file:绝对路径}` 引用凭据。配置模板见 `buddy-project-mcp.example.json`；模板不是全局安装器，不要覆盖其他项目已有配置。

用户可在原生 Work Code Anywhere 项目中要求“通过 Buddy 查看我的邮件”或“通过 Buddy 搜索 Google Drive”。其他业务项目需明确启用范围后，在其标准项目配置中合并 `mcp.servers.buddy`，再核对该 Location 的连接状态和一次只读查询。

## 真实验证与边界

- 可信 TLS 可达；未认证 initialize 为401，带Token为200，服务端digital-buddy，协议2025-03-26。
- 实际线上14个工具均readOnlyHint=true，包括Google Workspace与SeaTalk；Gmail/Drive capabilities和真实Google身份读取成功。SeaTalk没有调用验收。
- 标准项目配置热加载后 `/api/mcp` 为buddy connected；产品源码项目回读无Buddy，未全局启用。
- 原生模型yard/gpt-6.1-sol仅允许buddy_google_workspace，其他工具deny；Gmail search_messages请求1条，Drive search_files请求1条且仅ID字段，均成功；未读取邮件或文档正文。
- 四核心服务active，两health为200/ok，原生PID与17个既有pane/PID保持；没有部署、重启或业务写入。
- 本轮未测试Token过期、撤销、轮换，也没有把Token分发到m4、独立Codex/Claude CLI或其他项目。
- TG「我的连接」、项目启停按钮、多账号管理仍待产品实现；SPACE/Confluence尚不对外Account Token开放。

运行发行版默认关闭project_overlay，初次personal overlay尝试未生效且已移除；实际采用标准项目配置，不启用全局实验flag，不调用会重建所有Location的reload。Buddy源码含gmail_list_unread而实际线上目录尚无此工具，验收使用已上线的google_workspace。

## 回退与后续

回退本项目：移除项目配置的 `mcp.servers.buddy` 或置disabled:true，等热加载后回读；撤销外部Token需在Buddy管理页操作，本地断开不等于远端撤销。

本轮无产品代码变更；验证采用实际MCP认证/身份/能力、原生模型两次真实查询、项目范围对照及服务会话核验。未来优先在此基础上实现TG状态、账号和项目绑定管理。

当前完整事实见同目录 `personal-connectors-buddy-20261217.md` 与 `PROGRESS.md`；私有原始验收汇总留在Guardian的 `state/buddy-connectors-20261217/`，不含邮件/文件内容，不随本交付提交。
