# SeaTalk M4 Node Agent 回连排查

日期 2026-12-28，时间均为新加坡时间。

## 已核验

- M4 已登记，执行模式为 Trusted Full。21:55 和 21:57 从设备发现入口实测传输不可达，状态查询使用真实 Node Agent 应答。
- 服务器直连 HTTPS、公开 HTTPS 和本机 relay 的轮询路由均返回预期的认证拒绝。探针使用空请求，没有提交凭据或设备命令。21:52 最后一组真实节点轮询已通过认证。
- SeaTalk 当前 Codex 会话仍绑定原项目和 Telegram 话题，诊断和执行授权仍指向同一话题与设备。原话题 21:52:40 的 `pwd` 任务已有持久回执，21:52:47 本机 relay 还有 RPC 入站记录。截至 21:58，最后一次已认证的 M4 poll 仍是 21:52:40。访问日志中的 21:52:52 是长轮询返回时间。
- 21:02 至 22:08 间只在约 21:18、21:37、21:52 收到短暂的成功回连，两组之间相隔约 15 至 18 分钟。旧 SSH 反向隧道的监听也缺失。现有证据将中断定位到设备回连一侧。设备睡眠、网络暂停和本机 Agent 状态仍需设备端记录区分。
- Relay、项目话题授权与诊断的 15 个定向测试通过，包含真实 HTTP 双端点切换、断线任务不重放和同话题换会话后的授权续接。
- 22:08:16 收到新认证轮询。22:08:20 和 22:08:40 的真实健康检查通过，Agent 分别报告走公开备用入口与首选入口。22:09 和 22:12 再查均不可达，监测期间旧 SSH 端口始终未监听。已通知 SeaTalk 原话题复测。需在 M4 保持唤醒联网时完成复测，并核对中断时段的设备日志。
- SeaTalk 原话题 22:09 实测，在线查询、既有 `pwd` 回执查询与限时诊断读取均失败。22:14 起继续记录真实轮询间隔、实际 Agent 应答及两条 HTTPS 入口。下次通知前先观察至少两分钟连续回连，并在这段时间内多次核验 Agent 健康。

## 恢复后的只读复测

1. 唤醒 M4 并保持联网，确认 `ca nodes m4` 持续返回 `online`。
2. 在原 SeaTalk Codex 话题执行 `ca node-job <21:52 已返回的任务 ID>`。预期 `completed`、退出码 `0`、输出 `/`。继续轮询同一个 ID。
3. 在同一话题执行 `ca node-logs '2026-12-28T21:51:00+08:00' '2026-12-28T21:54:00+08:00'`。预期诊断接口可读。日志已轮转或窗口内无诊断事件时，以读取状态和文件元数据判定通道是否可用。
4. 回报实际时间、节点状态、任务输出和限时日志可读性。恢复后如再次中断，从 M4 侧核对对应时刻的睡眠与唤醒事件、网络状态和 Node Agent 回连状态。

## M4 本机只读取证

在设备可操作时检查 LaunchAgent 状态和电源事件，并比对 Node Agent 的 `state`、`reason`、`last_success`。这些字段可区分睡眠期间进程暂停、HTTPS 重连错误和本地服务退出。

```sh
launchctl print "gui/$(id -u)/im.sxf.code-anywhere.node-agent" | awk '/^[[:space:]]*(state|last exit code) =/'
pmset -g log | awk '$1 == "2026-12-28" && $2 >= "21:00:00" && $4 ~ /^(Sleep|DarkWake|Wake)$/ { print $1, $2, $3, $4 }'
python3 -c 'import json, pathlib; p=pathlib.Path.home()/".local/share/code-anywhere/node-agent/state/connection.json"; d=json.loads(p.read_text()); print({k:d.get(k) for k in ("state","reason","last_success","updated_at")})'
```
