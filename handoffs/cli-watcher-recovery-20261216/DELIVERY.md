# CLI 换新后漏转回复：2026-12-16 交接

本会话修复已交付，没有待实现或待部署事项。手机新一轮显示尚待用户实际观察；收到新反馈后再按证据排查。

## 已完成

- 修复提交 `44830b2` 已推送修复分支 `fix/cli-watcher-recovery-20261216` 并合入、推送 `main`。
- 输入前把最早日志字节偏移、目标 Topic/backend、输入哈希持久落盘；后续请求不覆盖最早锚点。新日志从零开始，已有日志从输入前位置开始。
- 每两秒重试补绑；Worker 重启继续接续，解析当前活 pane，校验 Topic/backend，恢复过程不重发 prompt。
- 注册和 Claude SessionStart 先保存初始转发位置，再启动 watcher 和清理 pending；写入失败保留恢复请求。
- 用输入哈希和原生日志字节位置抑制恢复时的重复 TG 用户回显。
- 专项 67 项、全量 513 项通过。相关契约见 `docs/TELEGRAM-INTERACTION.md`。
- 23:21 SGT 仅重启 Runtime/Guardian Workers；health 恢复 10+1。全部 tmux pane/PID、Gateway 和 OpenCode 进程保持不变。
- 23:22 SGT 补回 SeaTalk Topic 4703 在 17:34 已完成却漏转的原始公开回复，TG message `19975`，明确标注原始时间及“当时的状态，非重新核验”。未重新执行 SeaTalk 业务请求。

## 证据与约定

- 本机单一真相源为 `recon/PROGRESS.md`；详细诊断为 `recon/wiki/cli-rotation-missed-reply-20261216.md`。recon 目录保持既有忽略策略，本文件是可推送的精简交接。
- 部署前后快照及补发回执位于 `logs/recovery-cli-watcher-20261216/`；补发脚本检测已有回执就退出，`sending` 状态也不自动重试。
- 主仓任务开始前已有 `browser-upload/`、`log/`、`typescript` 三项未跟踪文件，未改动、未提交。修复 worktree 干净且已推送。
- Guardian 的另一条 `fix/cli-log-binding-20261216` 分支提交 `096a66e` 是未验证、未部署的独立 WIP，本修复没有采用它，不要再次合并覆盖。
- Guardian 节点管理讨论属于另一会话，当前会话不接管、不据此改实现或发协调消息。
- 不以单元测试和服务健康冒充手机 UI 验收。既有恢复范围为六小时 / 1 MiB；Telegram 已接收消息、cursor 尚未保存时突然崩溃仍有重复窗口，不宣称事务级 exactly-once。

## 下一步

等待用户实际使用反馈。若再次出现无回复，先比对该轮原生用户/公开回复时间、当前 pane/session、watcher 绑定偏移和 TG 发送回执，再针对证据修复。不要重放历史业务输入、整段旧日志或已补回的回复。部署若确需重启，仅操作必要的 Worker 并保留 Agent 进程。
