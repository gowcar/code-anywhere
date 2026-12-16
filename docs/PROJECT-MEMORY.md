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

## Telegram 与原生会话

Guardian `/memory` 先选择项目，再按候选/启用/停用列表查看。详情显示适用场景、做法、验证、来源、版本和修订次数；可逐字段纠正，填写原因后保存，也能启用/停用或导出完整历史。新增经验经过标题、场景、做法、验证、来源和预览确认，先保存为候选。`/cancel` 退出；重开 `/memory` 接续未完成步骤。其他向导不会捕获记忆输入，过期版本和其他用户的确认不会覆盖内容。

新 `/new` 项目自动附加固定项目范围的 `project_memory` MCP：`search_memory`、`get_memory`、`propose_memory`、`revise_memory`。搜索只返回 active，提炼保存默认 candidate；原生模型已实际调用搜索并返回真实内容及记忆 ID。新项目协约也包含按场景读取记忆的说明。已有项目可从 Guardian 管理同一文件；本次不强制改写所有正在工作的已有项目 MCP 配置。跨 Session 原生插件现已补齐每回合刷新：同一已有 Session 纠正后下一轮读到新值、停用后不再注入，真实隔离模型验证通过；该能力随跨 Session 改造发布，不要求重建项目或会话。

## 远程节点

远程项目使用既有签名授权调用 `memory.read`/`memory.write`，分别要求 fs.read/fs.write，验证真实项目范围并通过目录 FD 防止符号链接逃逸。记忆只写在节点的权威 recon 中；没有服务器副本。读权限不能用于写记忆，停用 grant 立即拒绝访问。内置模块随新 Agent release 分发。

旧 Agent 没有 `project-memory-v1` 时明确提示从节点详情设置默认工作区并启用管理服务，或点击已注册节点的“更新 Agent”；不会偷偷升级、扩大授权或落到服务器文件。离线不宣称已经读写；发送后断线仍是“结果待确认”，不自动重发写入。真实隔离 Linux 用户和 SSH 服务验证了远端新增、启用、检索与过期版本拒写；m4 的旧 Agent 未为测试而重装。

## 复盘转能力

提炼时只保留对未来判断有用的模式：触发场景、可执行做法、独立验收与证据；一次环境现象不写成全局事实。用户明确约束可直接启用，推断先候选，经验经独立验证再启用；用户纠正需要修改旧条目并留下原因，不能把互相矛盾的新旧结论一起留作 active。

本轮节点复盘的便携初始条目见 `docs/memory/node-lessons-20261217.json`。它是可审阅的初始化资产，运行时以项目 `recon/wiki/MEMORY.json` 的当前内容与修订史为准，后续不会用初始文件覆盖纠正。不会自动把项目经验提升为所有项目的用户记忆。
