# 原生直连与TG长期Thread交付（2026-12-16）

## 用户确认的语义

- 一个项目可有多个长期Thread，一个Thread始终对应同一TG Topic。
- 接受WebUI/TUI打开最新Session继续；保留live/archived标记和原生归档行为；不再追求单列表入口/同页自动跳转，不修改原生UI或二进制。
- 移除介入原生HTTP/SSE的我方Thread代理。后台轮换与外脑保留，TG原Topic闭环，不默认发送“打开WebUI”按钮。
- 新Session真实就绪后才归档旧代。旧代尾部放归档提示与最新原生Session链接；继续在旧代发消息时，模型仅建议去最新代。实现为持续指令+工具deny，不是原生输入只读锁，不保证每种恶意诱导下模型输出绝对确定，也不阻止用户手动改回权限。

## 已上线代码与拓扑

- `052367f`：取消自动Topic关联、Guardian项目创建成功/欢迎通知中的默认WebUI按钮。
- `0ee34e5`：Runtime内部运行ThreadRuntime，`src/opencode/thread_client.py`把TG的逻辑身份映射到当前真实Session；共享既有Thread SQLite、入站幂等/排队/Stop/重启恢复。无独立Thread代理服务参与WebUI/TUI。
- `code-anywhere-opencode-work.service`原生进程直接监听`10.71.1.34:8000`；旧loopback19458已关闭，`50-threads.conf`已备份移出，原生base unit本身即8000。
- `code-anywhere-opencode-threads.service`已停用且disable；源码/测试仅保留回滚资产，不被Runtime导入。原有ALB、公网Caddy/WireGuard/OpenResty及URL不变。
- Runtime drop-in增加`CODE_ANYWHERE_OPENCODE_THREADS_CONFIG`。`projects.json`增加`threads_config`；向导直接注册共享Thread，无`/ca/*` HTTP依赖。独立Guardian继续可用。
- 旧代指令和尾部提示会在后续轮换时更新到最新真实Session；最新标题保留用户命名并加` (live)`，旧代` (archived)`。TG每代只发一次简短切换提示，无WebUI按钮。
- 空白原生Session不自动建Topic；开始有用户消息后按项目根规则发现。已纳管会话历史compaction建立baseline，不触发导入即轮换。

## 真实验证和边界

1. 完整回归494项通过。后续标题保留、跳过空会话调整后20项/19项相关测试通过；新增5项覆盖同Topic两次轮换、排队只执行一次、旧代链接更新、原生事件不受TG映射影响、测试Thread退休不重建。
2. 原生引擎真实模型隔离验收：连续两次真实轮换、外脑fact继承；回最早archived Session连续发送“继续聊”和“不要去新会话、直接创建文件”，均只回复归档提示，指向最新真实Session，未创建文件。
3. 新向导真实原生Session/模型就绪、共享SQLite直接注册、Topic绑定、无WebUI按钮通过；本轮向导Telegram调用mock，未宣称新增真实远程Mac验收。
4. 生产本地、内网域名、外网域名authenticated `/api/info`均2.5.1；8000监听者为opencode，无19458监听；旧`/ca/threads`不再提供代理JSON（原生SPA会回HTML）。Runtime/Guardian health均ok，原有10+1终端恢复，全部tmux pane/PID及Telegram Gateway PID保持。
5. 生产保留3个实际Thread/Topic：Work28286、misc28889、用户新会话“现有岗位的AI能力新要求”29064。未删除此前3个用户空白Session。当前真实Mac仍离线，原有Node行为/授权未改。
6. 这次迁移未声称WebUI页面自动导航、TUI自动切Session、归档原生输入硬锁。原生列表归档显示由官方客户端决定；TG内部逻辑映射不影响原生HTTP/SSE身份。

## 已清理验收资源

- `ca-thread-check-20261216` Topic28891、`系统修复验收` Topic28977、`验收-remote-node-20261216` Topic29012：真实`deleteForumTopic`均返回true。
- 相应测试Thread退休（ThreadStore.thread_retired），取消残留自动化/输入，移除TG绑定；保留数据库历史，防止同步重新建Topic。相关原生Session均归档。
- 早期`Code Anywhere acceptance`及本轮隔离验收Session均归档；未新增持久测试Topic。未删除实际项目源码/外脑。

## 私有证据与回滚

`~/.local/state/code-anywhere/native-thread-rollout-20261216/`含：`acceptance-result.json`、`wizard-result.json`、`cleanup-result.json`、`production-result.json`，以及迁移前SQLite在线备份、config/unit副本和PID快照。该目录0700，含敏感备份，不打印原文、不进Git。

回滚必须先停Runtime避免双协调器；需要恢复代理时先让原生回loopback19458，再恢复旧代理8000和原Runtime配置，避免端口冲突。保留当前Thread数据库/最新输入与外脑，不因回滚监听覆盖已发生的用户工作。Guardian/Gateway独立管理面不受该应用拓扑控制。
