# Codex /new 选择框吞掉下一条 Telegram 输入

## 用户截图与证据（2026-12-16）

截图 `.attachments/20261216_234405_420774_photo_AQADpRNrG4xBEVV-.jpg` 是23:35的未签收告警，原文为“你应该给所有的会话加上 /stop指令用来中断当前模型的处理”。不是普通网络错误。

- Topic4699，pane `%2`：23:24:36旧会话回复“交接完成：无待办”；23:24:52自动轮换报 `/new 已提交，但 Codex 未能进入新会话输入框`。
- 23:35:30把用户输入20069按字面文字+Enter注入终端；23:35:31恰好创建新session；23:35:47签收检查15秒超时，TG告警20070。
- 旧日志 `01a27486-5651-7091-8b1b-fae961d9efcc` 最后停在23:24交接；新日志 `01a27f7e-91b1-7be0-ba49-ad555fc8f70f` 到23:44:07收到本轮截图才落盘，session_meta创建时间为23:35:31；两份记录都没有原业务输入。
- 日志位置：`logs/runtime-worker.log` 的23:24:52、23:35:30/47与23:44:07；`logs/code-anywhere.log`有对应TG回执。

## 隔离复现

在独立临时Git仓库 `/tmp/ca-codex-new-probe-5wah78h0` 启动同版Codex0.170.0，仅操作诊断tmux session `ca-new-picker-probe`，没有向业务会话发送消息或调用模型。真实屏幕：

```text
Where should the new conversation run?
› 1. Use current Git worktree  Keep using the current working directory
  2. Create new Git worktree   Create a separate checkout of this repository in
                               another directory
enter select · esc back
```

现有 `_codex_new_location_prompt` 只匹配 `Current checkout`，故无法识别上述实际选项；`screen_state`同样漏判。输入文字不会作为对话提交，Enter会确认所选位置。原生记录与隔离屏幕共同支持此因果链。

## 修复与验证

已实现：共用`src/codex_ui.py`兼容旧/新选项并同步local-sessions状态识别；明确选择当前工作目录，若光标在新worktree则先移回并复核；Telegram投递前处理遗留选择框并验证空输入框/真实运行状态，未就绪或已有草稿时阻止写入且提示“本条没有发出”。不自动重发无法确认的历史输入。

隔离真CLI实测：旧解析无法识别的真实选择框，现`_codex_input_ready`返回True、屏幕恢复空的`Ask Codex to do anything`，没有创建新worktree、没有触发模型请求。70项专项回归通过（`test_codex_input_ready`、rotation、receipt、menu/idle、backends）；修复提交`fca0eab`已推main/origin。

完整真CLI验证也通过：`clear_session`真实发送`/new`并完成新位置菜单，返回`(True, /new)`；再故意把光标移到“Create new Git worktree”，`_codex_input_ready`先移回当前目录再确认并返回True，`git worktree list --porcelain`始终只有原有一个worktree。全量524项测试通过（30.405秒），日志`/tmp/ca-new-picker-tests-20261216.log`。

23:50:58 SGT仅重启Runtime/Guardian Worker，PID353426/353425→366291/366290，health恢复10+1，pending_permissions均0；所有tmux pane、shell PID与Agent PID/start token前后完全一致。Gateway52784、OpenCode307351未变。部署证据`handoffs/cli-new-picker-20261216/processes-{before,after}.json`。部署后Guardian真实用户输入20125于23:51:07确认签收，证明新就绪门禁在真实忙碌会话上可通过；本轮未注入测试业务消息。

用户截图对应的23:35历史输入没有自动重放；不把一般签收超时都当作本次同一根因。未来CLI再次更换菜单/占位文案时，就绪门禁会阻止未知屏幕投递并提示用户检查。手机上下一次自然自动轮换仍需用户观察。

任务开始main/origin/main=`52e3343`，原有`browser-upload/`、`log/`、`typescript`不属于本任务。`/stop`实现已由该提交提供，本轮只修输入丢失。

诊断tmux session已在验证后清理，业务终端保持原样；主仓检查GitHub无`agent:todo`，仅任务前已有3项未跟踪内容保留。
