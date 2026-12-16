# TG状态卡与重复占位修复（2026-12-16）

用户截图：`.attachments/20261216_163409_802302_photo_AQADFRNrG4xBEVV-.jpg`，SeaTalk Topic4703在16:33显示“运行中43m58s/上下文已用72%”和“当前空闲·无活动”，同时有“正在处理…”占位气泡。正文提到media.text图片解析与服务端partial，属于该业务会话进度，Guardian未干预该业务任务。

核对原生Codex lifecycle：07:49:51Z（15:49:51 SGT）task_started，无对应task_complete；截图时43分钟为真实本轮累计用时，不是卡片计时错误。截图后rollout持续新增，不能仅据卡片判定任务卡死。

根因与修复：
- `card_text`原来把“没有active tool/后台terminal”直接渲染为整个会话“当前空闲”。现在回合仍running时用“⏳ 本轮尚未结束 · 暂无工具执行”，等待/重试等状态使用中性“暂无工具执行”；真实idle文案保留。
- CLI私聊的Thinking占位草稿和liveness卡片各自更新，造成重复。成功显示状态卡后，只停止没有真实正文的占位草稿；卡片存在时`start_typing`不再重建占位。实际正文delta预览继续，卡片中断/看终端按钮保留。卡片出现前的短等待占位保留。
- 这次不改真实任务状态、运行时长、模型上下文或其他项目源码，不把无工具执行猜测为模型的具体思考过程。

代码`62bf68e`，main/origin已推送；40项专项与496项全量测试通过。回归覆盖状态卡出现后停占位且不重建、真实正文预览不受影响、并行工具完成后仍显示剩余工具。

16:38 SGT重启Runtime/Guardian，health10+1恢复，OpenCode3个实际Thread重连；全部tmux pane/PID、Gateway和原生OpenCode PID保持。SeaTalk原任务日志继续更新。私有部署证据`~/.local/state/code-anywhere/status-card-rollout-20261216/result.json`。

# 压缩事件误发为蓝色人像（2026-12-16）

用户16:50上传的截图拍摄于13:10，Topic为“验收归档 · Thread 自动轮换”，14条消息含00:38的FACT_f3d403997283ecc3、ACCEPT_STEP_1/2、ACCEPT_AFTER，以及00:39离线排队提示和RESTART_INPUT_PRESERVED。

这些是Guardian此前做轮换记忆继承、投递和主动断线恢复验收的消息，不是用户操作指令。核对production-result.json的Topic28891与cleanup-result.json，正是15:59清理且deleteForumTopic=true的测试Topic；截图不说明清理后又在测试。底部离线提示来自那次故意断线，当前原生info在线2.5.1。

大蓝人像是实际展示bug：Bridge.event的session.inbox.delivered分支没检查原生记录类型，把无text的compaction记录拼成“👤 ”发送，TG客户端把单独emoji放大。原生消息与TG delivered回执交叉核对，19459/19461/19466/19469均对应type=compaction、text长度0。

修复e8d70d9：统一echo_user，实时/重连同步仅回显有正文的真实user记录；compaction、其他控制记录、空白user、内部交接和TG自己输入不回显。真实Web/TUI用户文字和投递幂等保留。回归模拟先收实时compaction/空记录再重连，确保不产生头像且真实文字只送一次。

24项专项、497项全量通过，代码已推送并重启Runtime上线。health10+1，原生OpenCode/Gateway/Guardian及全部tmux pane/PID不变；本轮未向正式Topic投测试文本。私有部署证据`~/.local/state/code-anywhere/compaction-echo-rollout-20261216/result.json`。原测试Topic已删除，未重新创建。
