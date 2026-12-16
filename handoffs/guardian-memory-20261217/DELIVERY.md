# 项目记忆管理首版（2026-12-17）

已上线：3f78387、b9ecf0c、ad877ae、71cb793；main/origin 同步。

- 单一项目存储 `recon/wiki/MEMORY.json`，区分候选、启用和停用；每条包含适用场景、做法、验证和证据。修订携带版本与原因，完整保留历史；过期版本不覆盖并发纠正。
- Guardian `/memory` 提供项目列表、分类列表、按场景检索、来源详情、分步新增候选、逐字段纠正、启停和完整导出。取消、其他向导共存、重启接续、旧按钮与其他用户确认均有场景验收。
- 新 `/new` 项目自动附加固定项目作用域的 memory MCP；既有原生项目不强制改写其工作中的 MCP 配置，可从 Guardian 管理同一文件。CLI 与 Claude SessionStart 可检索或限量召回；Codex 仍遵守先读外脑，不虚构 SessionStart 注入。
- Node 直接读写远端唯一外脑，沿现有 fs.read/fs.write 授权、签名和安全目录 FD；旧 Agent 明确提示启用管理服务/更新 Agent。已注册节点详情有独立更新入口，必须明确确认重启，有运行任务时拒绝；普通连接/工作区维护不重启。
- 节点复盘提炼为 4 条证据可查的项目经验，幂等初始化至产品项目记忆，便携初始化资产为 `docs/memory/node-lessons-20261217.json`；后续纠正以运行时外脑为准，不以初始化资产覆盖。未提升为全部项目的全局规则。

验证：567 项 Python 回归通过；真实 stdio 初始化/工具 schema；隔离原生 Session/Yard 模型实际执行 `project_memory_search_memory`，工具完成且最终回答包含文件中的口令和记忆 ID；真实独立 Linux 用户/SSH/用户服务远端新增、启用、检索和过期修改拒绝；全部隔离资源清理。线上 Guardian `/memory` 经 Worker 完整处理并真实回传 Telegram，目录含源码项目和远端权威外脑。

发布：仅更新 Runtime/Guardian，Gateway、原生引擎、全部 Agent pane/PID 保持；m4 签名健康在线，全部项目 grants 保持。未为 memory 测试重装 m4。

验证方法：在 Guardian 发送 /memory，选择 code-anywhere 查看已启用的 4 条经验，可检索“节点”、打开来源或导出；新增先保存为候选，修正/启停需填写原因；/cancel 退出，重开 /memory 接续未完成设置。

实际边界：手机操作最终体验待用户反馈；旧 m4 Agent 需在节点详情启用管理服务后才能使用新 memory 协议，现有文件工具不受影响；既有原生 Session 没有每回合自动刷新记忆的插件，跨 Session 原生/CLI 互通与统一管理首页继续独立实施；个人 Connector 本轮授权为方案，未连接账号。

详见 `docs/PROJECT-MEMORY.md`、`docs/NODE-AGENT.md`。
