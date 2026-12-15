# 长期 Thread 与 Guardian 项目向导交付（2026-12-16）

## 交付语义

一个 Project 可有多个长期 Thread，一个 Thread 对应一个 TG Topic，Thread 底层可有多代原生 Session。原生 WebUI、官方二进制均未修改。统一入口通过外部 HTTP/SSE 网关投影稳定 Session 身份；Web 默认列表每 Thread 一条，同页继续输入；原生 TUI 连接统一入口后保持同一终端进程；TG 维持同一 Topic。不是要求原生 Session ID 永久不变。

每代累计三次新的 completed compaction 后，等当前执行、inbox、后台 job 结束；模型只读生成交接，控制器写外脑并回读验证；新代禁工具创建及模型就绪探测；原子切换后归档旧代并放当前原生会话链接。准备期间入站持久排队，失败保留旧代，模型/权限设置继承；旧代清理不阻塞新输入。已完成答案、待回复问题、约束、下一步通过外脑交接；新输入和 Stop 优先于旧任务的自动续接。临时故障指数回退，最多15分钟后再试，不会失败三次后永久停用。

## 实施位置

- 主仓 `src/opencode/thread_store.py`：Thread、代次、轮换、输入幂等及身份投影。
- `thread_runtime.py`：外脑交接、就绪检查、原子切换、续接与停止。
- `thread_gateway.py` / `thread_server.py`：原生 HTTP/SSE/WS、跨代历史/导出/durable log、默认列表过滤；15秒 SSE comment heartbeat，不伪造模型输出。
- `src/guardian/project_wizard.py`：Guardian Topic `/new` 按钮向导，默认 `~/workspace`（本机对应 `/home/toc/SSE/workspace`）。创建目录、AGENTS/recon、首个模型可用 Session、Thread、TG Topic、Runtime 绑定并返回“打开 WebUI”。后台执行，不阻塞 Guardian；重试/重启复用已有步骤，同名已有目录不覆盖。
- `src/opencode/topic_sync.py`：新原生 root 自动纳管后，每10秒补 TG Topic；wizard owner 防竞态；导入历史预置签收，避免灌屏。
- `docs/THREAD-LIFECYCLE.md` / `docs/OPENCODE-SERVER.md`：使用、协议、运行及回滚说明。

## 线上拓扑

保留内网 ALB、公网 Caddy/WireGuard/OpenResty 路由与外部 URL。`10.71.1.34:8000` 为新 Thread 网关；官方 OpenCode 改监听 `127.0.0.1:19458`。

- `code-anywhere-opencode-threads.service` 独立 systemd user 服务，默认开机启动。
- 原生端口覆盖 `code-anywhere-opencode-work.service.d/50-threads.conf`。
- owner-only `~/.config/code-anywhere/threads.json` 与 `projects.json`。
- `~/.local/state/code-anywhere/opencode-threads.sqlite3` 为 Thread 真相，`opencode-work.sqlite3` 为 TG 绑定/投递签收，`project-wizards.sqlite3` 为正式向导步骤。
- 原有 Work Code Anywhere Topic 28286 保留；misc 自动建立 Topic 28889，标题含 `misc`，原会话/历史保留。
- Guardian 不依赖 OpenCode/Thread 网关启动；Worker 重启保留 Guardian pane/PID 和 Telegram Gateway PID。

## 验收证据

最终代码基线 `3ad8d83`（其后的发布文档提交不改行为）；最终完整回归465项通过。

1. 隔离真实模型：随机 fact 外脑传承、fresh native context、单默认条目、history/export、真实 SSE delta、轮换中输入队列通过。
2. 原生 TUI：累计3代，同 pane、同 pane PID，前后真实消息回复通过。
3. 原生 Web：累计4代，同一已打开原生 `/server/.../session/<canonical>` 页面地址，前后消息真实回复、composer可用。浏览器真实交互由 shared-browser 完成。
4. 正式统一入口：真实向导在默认 workspace 建测试项目；三次真实 completed compaction 自动轮换；轮换中经 Runtime Unix RPC 重复同一验收入站只执行一次；随机 fact 到新代；TG 终态签收；单默认条目；旧代已归档。
5. 正式服务恢复：停 Thread 网关后 Runtime 保存入站，恢复后同代、同 Topic 回复已签收；未重建 Thread。
6. 正式 idle SSE 连续53秒，3条 heartbeat comment，连接未断。此前空闲45秒触发反复重连已修。
7. 本地/内网/外网均 authenticated info + Thread API 成功；Runtime/Guardian health为10+1终端；原生和三管理进程健康。

机器持久证据：`~/.local/state/code-anywhere/thread-rollout-20261216/` 的 `production-result.json`、`restart-result.json`、`heartbeat-result.json` 与隔离结果副本。重启前后备份含敏感信息，仅本机0700保存，不进Git。验收项目原生会话已归档，TG Topic已改名“验收归档”；私聊Topic调用closeForumTopic会返回not a supergroup forum，因此保留Topic及证据，不删除数据。

## 真实交互发现的问题

- 原生 Service Worker 会把 `/thread/...` 自定义地址当 SPA 路由，跳过服务器302并报 Unrecognised route。用户可见链接均改为原生 `/server/<base64-origin>/session/<canonical>`，未改原生 SW。别重新使用 `/thread` 作为 Web 用户入口。
- 相邻两次 `/compact` 之间没有新的对话时，原生会返回 `compaction.unavailable: Nothing to compact yet`；验收增加真实对话后，三个 completed 才计数。失败压缩不计数。
- Stop 在 cutover 后、归档期间按下，也必须持久禁用旧任务自动 continue；已经送达的新用户输入同样优先，不只检查 pending 队列。

## 边界与后续

- 只有连接统一入口的会话受 Thread 层管理；独立启动自有服务或绕过到19458，不具备此投影。
- 原生Web项目栏仍按客户端最近打开记录显示，不在原生UI加按钮或强行修改本地偏好；可从Topic“打开WebUI”进入项目。Automations 是原生2.5.1界面。
- Mac 反向 SSH 40222 当前 connection refused；misc 的远程文件访问及电脑外脑轮换必须等原有 Node 连接恢复。绝不复制出第二份服务器外脑或因离线退休旧代；Topic同步本身已完成。
- Telegram创建Topic无幂等键：明确拒绝可重试，响应丢失/进程中断导致结果不确定时，持久停止盲目重建。确认已存在的Topic后填入相应wizard/topic_sync步骤再续，不猜Topic ID。
- native OpenCode仍pin2.5.1；升级只需复核适配层API合同，不需重打原生前端/二进制补丁。
- 原生 `/clear` 不等价于受控轮换；Web `/compact` 是同代摘要，TUI `/clear` 回新会话入口。
- OAuth refresh真实到期验证、用户自填DeepSeek与专用定时备份仍属旧维护事项，未冒充本轮验收完成。

## 回滚

停 Thread 服务；移走本轮native端口drop-in，daemon-reload并重启原生，使原8000恢复直连；如保留已切换Thread，应按持久 active_sid 选择当前原生代。保持三份数据库、各代原生Session与recon不删。Guardian/Gateway继续独立可用。恢复数据库必须停对应服务并保留 WAL 一致性，不将回滚等同于删除用户会话。
