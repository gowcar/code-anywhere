# OpenCode 全项目默认读取 Google Docs（2026-12-17）

用户已明确授权本次部署的 OpenCode 全部现有项目和以后新建的项目使用 Google Docs。Buddy MCP 已从 work-codeanywhere 单项目配置提升到原生实际 XDG 全局配置，复用已有专用只读 Token；不再逐项目询问，也不需要重新登录 Google。

## 当前使用

在 ei-sdlc 原会话直接要求“通过 Buddy 重新读取刚才那份 Google Docs，继续对照分析”。其他项目同样可直接提供 Google Docs 链接。连接和全局指引均已热加载，无需新建 Session 或重启服务。

全局有效文件：`~/.local/share/code-anywhere/opencode/work/config/opencode/opencode.json`；`mcp.servers.buddy` 仅引用私有 `~/.config/code-anywhere/secrets/buddy-token`，其文件权限0600、目录0700。原验收项目重复配置已移除。全局指引文件为同配置目录下 `instructions/buddy-google-docs.md`，由全局 `instructions` 引用；随此交付提供无凭据副本。

全局权限保留此前 Full 等规则，追加 Buddy 默认deny和 `buddy_google_workspace` allow；Session 自定义规则优先。其中 work-codeanywhere 一个旧 Session 的 ask 规则曾覆盖全局，本次仅追加 Google allow，其他既有权限保持。ei-sdlc、misc、work-codeanywhere 的现有业务 Session 均实际评估为 Google allow。

## ei-sdlc 的 401 与正文读取

历史工具记录确认它识别了 Docs 链接，但用 webfetch 直接抓取私有页面/导出，未经过 Buddy 的账号授权链路。全局使用指引要求 Docs 链接优先走 `buddy_google_workspace`，不能只因普通抓取401就要求用户上传PDF/Word。

同一文档实际验证还发现第二个问题：Buddy `docs.get_document` 取完整结构会超过其响应大小限制，返回 `GOOGLE_WORKSPACE_RESPONSE_TOO_LARGE`。这不等于Token失效。使用 `docs.request` 的固定Google API GET，并用 fields 去掉大体积图片/样式元数据、保留段落与表格 textRun，已成功读取102299个字符、4078个text runs。未把标题或正文写入日志和交接文档。

全局指引包括这一已验证的降级方式；它取首个tab中的指定正文结构，不将未返回的其他tab/脚注/深层表格说成已完整读取。工具的截断摘要也不能冒充完整原文。

独立原生模型 Session 位于 ei-sdlc，未设置专用权限覆盖；仅给它文档链接与只读验收任务，没有在prompt中提供Token或具体fields。真实回合先调用docs.get_document遇到大小限制，再按全局指引经docs.request成功读到正文，最终read_ok=true、body_nonempty=true、outcome=succeeded；结束后已归档。没有向既有业务 Session 注入消息或重放旧请求。

## 授权的实际边界

Buddy 服务端校验 Account Token，并按其授权控制调用；Google底层OAuth凭据保留在Buddy。原生工具权限也是真实的软件门禁，prompt仅负责正确选路。当前所有项目共享同一原生进程和Token，没有按项目建立操作系统级凭据隔离；以相同系统账号运行并有Full文件权限的Agent可读取该账号的0600文件。以上边界已直接向用户说明。

本轮没有业务写入、没有修改Buddy部署，没有把Token分发给m4本机或独立Codex/Claude CLI。TG统一账号管理入口仍待实现。全局默认只允许Google工具，但已有Session自定义规则可覆盖默认，不能把此配置说成不可绕过的项目隔离。

## 核验与回退

- ei-sdlc、misc远程节点项目、work-codeanywhere、产品源码目录，原生MCP回读均buddy connected；全局默认由新项目继承。
- 三个现有项目的原业务Session，Google工具权限均allow。
- 四核心服务active、所有服务PID及17个既有pane/PID保持，两health=200/ok；无服务重启。
- GitHub agent:todo为空；本轮只有配置、指引和交付文档变更，没有产品代码变更。

回退：在全局配置移除Buddy MCP、这次追加的指引和Buddy权限规则，并回读状态；如需恢复那一个旧Session的Google ask，移除其本次追加的Google allow。私有变更前备份和逐项验收汇总均在Guardian `state/buddy-global-google-docs-20261217/`，不提交包含运行配置或文档引用的私有文件。
