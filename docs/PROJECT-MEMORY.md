# 项目记忆管理

记忆与进度分工：`recon/PROGRESS.md` 保存活的目标、已完成答复、待办和下一步；普通稳定知识继续写 `recon/wiki/*.md`；可复用经验由 `recon/wiki/MEMORY.json` 保存。该文件是结构化记忆的唯一内容源，没有会话私藏副本或第二套向量数据库。

每条必须有类型（用户约束/决策/经验/事实）、适用场景、动作、独立验证方法和来源证据；标签用于检索。经验应写成“遇到什么→如何决策/行动→怎样验收”，不能只复制复盘或对话。

新增默认 `candidate`，检索与启动摘要只采用 `active`。纠正或停用保留之前的内容、版本和修改原因；旧版本按钮/请求不能覆盖新修改。`retired` 不再被召回，重新抽取相同内容也不会自动复活。项目范围明确，不自动提升为全局用户规则；用户新指示和项目协约优先。

本地 CLI：

```sh
python3 -m src.project_memory --project /absolute/project search '节点管理'
python3 -m src.project_memory --project /absolute/project search --all
python3 -m src.project_memory --project /absolute/project show mem_0123456789ab
python3 -m src.project_memory --project /absolute/project add --file /private/entry.json
python3 -m src.project_memory --project /absolute/project revise mem_0123456789ab --version 1 --reason '用户纠正' --file /private/changes.json
python3 -m src.project_memory --project /absolute/project export
```

新增 JSON 字段为 `title`, `kind`, `trigger`, `action`, `verification`, `evidence`（来源数组）、可选 `tags`，状态默认 `candidate`；启用/停用时修改 `state` 为 `active`/`retired`。修订 JSON 只包含修改字段，必须携带读到的版本和修改原因。导出包含完整修订史，可由用户归档备份；存储超过 256 KiB 会明确拒绝继续写入并保留原文件，不暗中截断。

启动摘要按当前任务检索，优先带用户约束；不把所有知识一次注入。原有 SessionStart 控量为 2048 字节，现连截断提示也计入预算；过长进度不会吃掉全部记忆空间。Codex 仍必须按项目协约主动读进度；本模块没有给 Codex 虚构 SessionStart 注入。

当前阶段：存储、治理、CLI 和 SessionStart 已实现；TG 管理、原生新会话接入与 Node 远端访问在同一开发分支继续。远程项目不得在服务器建立第二份记忆或回落本机文件。
