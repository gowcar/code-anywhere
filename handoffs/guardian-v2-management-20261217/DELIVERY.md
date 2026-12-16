# Guardian v2 管理能力交付（2026-12-17）

实现已合入并推送 main，代码基线 `79caef4`。本交付记录补齐已发布状态，不需要再次部署。

## 用户交代的事项

| 事项 | 已交付行为 | 验证及边界 |
| --- | --- | --- |
| Telegram 中断 | 快捷按钮、/stop、/abort、状态页停止拦截当前 Topic，不作为业务输入交给模型 | 真实模型 busy→idle 通过；手机操作体验待反馈 |
| Codex subscription 模型列表 | provider 保留 recent/favorite 和已选项，基础型号跨代可见、速度选择保留，尊重显式隐藏 | `2.5.1-ca.1` 已上线；13 逻辑、5 真实组件、上游 check/lint 通过；当前 API 22 项含速度变体，手机需刷新 |
| 新项目自动发现 | 原生客户端分页发现 managed 根 Session 对应项目，尊重用户关闭，过滤临时/归档/子会话 | 新客户端、跨页及轮换验收通过；下一次手机真实 /new 后自动出现待反馈，ei-sdlc 不重复创建 |
| 项目与 Session 命名 | 项目/Topic 保持用户名称，Session 按首条实际用户消息自动命名；就绪探测不命名，轮换沿主题 | 隔离真实模型验证通过 |
| 节点管理 | 列表与实时状态、详情维护、连接/工作区、新设备逐步接入、节点内建项目、独立 Agent 更新入口 | 真实隔离 Linux/SSH 全链与连接切换通过；现有显示名 m4，技术身份与 grant 保持；未重装其 Agent |
| /new 交互 | 明确所在节点、实际目录和创建内容；返回修改、失败恢复、共享面板防慢回包覆盖 | 场景测试通过；手机新设备完整接入仍待使用反馈 |
| memory 管理与复盘提炼 | 项目唯一存储、候选/启用/停用、带原因和版本的纠错、历史、检索/导出、固定项目 MCP、Node 权威存储、原生逐轮刷新 | 4 条节点经验已入产品项目，未提升全局；真实模型纠正/停用和远端 SSH 读写通过；旧 m4 需启用管理服务或更新 Agent |
| 个人 Connector | 多账号、授权、状态、项目范围、重连、断开及验收方案 | 本项交付为方案，未连接新账号或实现完整账号管理；见 `docs/V2-PERSONAL-CONNECTORS.md` |
| 跨 Session MCP 与 TG 管理 | 原生/CLI 双向发现投递、可信来源、稳定 Thread 目标、幂等与关联回执、Markdown 快照；/manage 对象首页与向导暂停/续接 | 真实原生双项目及 Codex CLI 双向矩阵、附件、热加载通过；未向业务会话发测试消息；实际菜单见 `docs/NATIVE-COLLABORATION.md` |

## 测试与生产状态

最终 Python 回归 **585 项通过**，原生插件 JS 验证通过。真实模型验证包含实际 running 工具身份回读、发问/关联答复、Markdown 附件内容、同 Session 记忆初值→纠正→停用。隔离资源均已清理。

发布只重启 Runtime/Guardian，原生插件通过配置热加载激活；Gateway、原生引擎与全部 Agent pane/PID 保持，既有 provider 目录与插件状态、m4 grants、向导数据保持。

最后一次只读核验：四个核心服务 active，Runtime/Guardian health=ok，原生协作插件 active，Codex 目录 22 项，待轮换 0；m4 签名在线，17 个 tmux pane。真实 Telegram /manage 与 /memory 已经 Worker 处理并回传，发现 13 个 CLI 目标与 4 个原生目标。GitHub `agent:todo` 为空。

本记录不将自动化或服务器检查视为用户手机最终验收。刷新原生页面后验证模型列表；下一次创建新项目验证 Projects 自动出现；节点完整首次接入与停止手感等待真实使用反馈。

## 已知维护观察

- 一个原生 Location 没有列出 `compass-discovery` 已激活；声明式 provider 目录与推理可用。配置存在不能证明动态刷新正常，本项仍待单独核对实际加载与刷新行为；没有修改 M4 的 OpenCode 配置或工作目录。
- 旧 m4 Agent 尚需通过节点详情启用管理服务或更新后才能使用新的 memory 协议。
- 既有 OAuth 真实到期 refresh、用户填写 DeepSeek 凭据、专用备份 timer 不包含在已完成声明中。
- 完整 TG 设计中的个人连接账号管理及全部项目/会话 CRUD 仍是后续设计，不把菜单示意当成交付。

## 验证入口

验证方法：在 Guardian 发送 /manage 查看对象首页，/nodes 打开 m4 详情，/memory 选择 code-anywhere 查看 4 条已启用经验；在项目 Topic 用 /stop 停止当前会话；原生网页刷新加载 2.5.1-ca.1 后检查 Codex provider 仍包含已选/最近/收藏模型，下一次 /new 后检查 Projects 自动出现。

实现与使用边界见 `docs/NATIVE-COLLABORATION.md`、`docs/PROJECT-MEMORY.md`、`docs/NODE-AGENT.md`、`docs/OPENCODE-WEB-PATCHES.md`。Guardian 的当前交接快照为同目录 `PROGRESS.md`；旧实施流水已在其原位 recon 归档。
