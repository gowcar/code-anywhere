# 原生 Thread 与 CLI 的跨会话协作

适用于已验证的 OpenCode 2.5.1-ca.1 与当前 CLI MCP；不代理、更换或重建原生会话。

## 用户路径

用户授权 Agent 向指定项目/Topic 提问后，Agent 先发现真实会话，再选准确目标，投递一次并查询同一个 request_id。同项目多个会话分别列出；不会猜“最近一个”。普通请求遇到忙碌目标不插队，紧急投递仅供用户明确要求紧急的事项。

原生目标以 `opencode:<Thread ID>` 表示，发送时由已有协调器解析 active Session；轮换不更换目标身份或 Topic。CLI 继续使用实际 PID/启动标记身份及既有休眠项目恢复机制，不悄悄选择同项目另一个终端。

复杂请求仍是一句话加详情 Markdown 绝对路径，同时传 `details_path`。平台只从发送方项目授权范围读取 UTF-8 Markdown（至多 64 KiB），以内容快照传给接收方：原生会话收到附件，CLI 收到受保护的快照路径。接收方不必读取另一台设备的原始路径，来源权限也不会因此扩大。

接收方用 `reply_to` 显式关联原请求。答案已被平台记录时，发问方可从反馈查询到 `reply_text`；回信进入原生/CLI 的投递状态单独列出。原会话忙碌时不为送答案而中断它，也不会因等待其空闲而丢失已回传的答案。

## 状态必须区分

| 状态 | 证明了什么 |
| --- | --- |
| accepted | 已进入持久 Thread 队列，尚未确认进入原生用户消息日志 |
| received | 目标原生 API 或 CLI 用户日志确认该 request_id 对应消息，未证明任务完成 |
| replied | 指定原请求的实际接收方已记录显式关联的答复；`reply_text` 可查，`reply_delivery_status` 单独显示回信投递 |
| not_sent | 明确未投递，例如忙碌、权限/源文件错误、已退休目标；恢复后新请求可使用新 ID |
| unconfirmed | 可能已派发，继续查询原 ID，不换 ID 盲目重发 |

同 ID 同请求返回已有记录；更换来源、目标、内容、紧急标志或关联关系时拒绝复用。附件按首次请求快照保存，之后源文件修改/删除不重新读取。原生使用确定的消息 ID，协调器重启/网络失败后继续既有队列；旧代原生 ID 不作为换目标的依据。

`replied` 只代表存在已验证来源的关联答复。它与 `received` 都不是“原业务任务已经完成”；最近一条普通输出不自动被认作答案。

## 两个工具入口，共用投递服务

CLI `local-sessions` MCP：

- `list_sessions()` 同时发现 CLI 与原生 Thread。
- `send_message(session_id,text,request_id,reply_to?,details_path?)`。
- `send_urgent_message(...)`，只供明确紧急场景。
- `get_session_feedback(session_id,request_id)`。

原生引擎插件：

- `ca_sessions_list`、`ca_sessions_send`、`ca_sessions_urgent`、`ca_sessions_feedback`。
- `ca_sessions_reply(reply_to,text,request_id,details_path?)` 自动选择原请求的真实发送方。

原生入口使用 SDK 工具执行上下文，CLI 使用 stdio MCP；不能把原生插件误称为靠祖先 PID 识别发送者的 stdio 服务。

已有 stdio 进程不会热更新函数参数，但无需为了基本互通或显式关联回复重启 Agent。旧客户端可在一句话正文前加 `[Reply to 原请求ID]`，有详情时加 `[Details: /发送方项目/详情.md]`；平台仍校验原请求双方与文件范围。这两个标记可组合，不能与新参数矛盾。没有真实 CLI 来源身份的更早客户端仍拒绝冒名，需重连 MCP。

## 原生来源验证与记忆刷新

原生共享引擎没有每 Session 独立 CLI 祖先。插件从真实执行器取得 Session、assistant message、call ID 和工具名，使用引擎适配器私有密钥签名原始请求，并校验时间和 nonce。Runtime 再回读该 Session 中真实存在且为 running 的同一工具调用，验证其为已管理根 Thread 的当前代、目录一致、未归档。模型参数没有发送者字段，单有一个项目共享密钥和模型填写的 source ID 不构成本实现的来源证明。

同一插件在每轮模型请求构建时按当前用户任务读取权威项目 memory，用户纠正/停用下一轮就生效，不在 Session 中冻存过期快照。Runtime/Node 暂不可用时明确标记未读取，并退避；不阻断普通原生聊天，也不回落服务器文件。现有 Codex CLI 继续按项目协约主动读取外脑，不虚构其 SessionStart 注入。

工具面向平台管理的根 Thread；临时子会话、归档旧代与已退休 Thread 不作为有效的原生发送者。所有来源验证针对平台工具调用；主机本身的账户隔离沿用现有运行环境。

## 安装与维护

Runtime 在已启用原生 Thread 配置时启动同进程投递服务和 owner-only 回执库，Guardian 启动不依赖它。密钥在 `PROCESS_STATE_DIR/native-adapter.key`，只引用路径，不进入源码或模型参数。

```sh
CODE_ANYWHERE_NO_BOT_TOKEN=1 .venv/bin/python scripts/install-native-session-tools.py \
  --config /运行实例的配置目录/opencode/opencode.json \
  --key-file /该实例状态目录/native-adapter.key \
  --endpoint http://127.0.0.1:5000/agent/native
```

配置指向 `plugins/code-anywhere-v2/` 包目录，包 manifest 再导出入口；只填入口文件会被当前加载器忽略。安装器保留其他 provider、plugin 和 permission 配置，密钥为 0600；实际操作前应保留该实例的私有配置备份。配置文件热激活已验证保留原生 PID、运行中的真实工具和已存在 Session，下轮出现新工具与 memory；不需要更换二进制或重新创建用户会话。

## Telegram 管理

Guardian `/manage` 或 `/start` 是对象管理首页：项目与会话、新项目、远程节点、项目记忆、协作消息与回执、运行状态。已有 `/new`、`/nodes`、`/memory` 可直接使用。项目详情列出各主题与实际位置，消息详情区分关联答复与回信投递，可按原 ID 刷新。

返回首页保留未完成流程但暂停其文本捕获；“继续未完成的设置”恢复到当前面板。旧后台状态/远程读取慢回包不会覆盖新页面。配置仍是确定处理器执行，不交给模型猜测。私聊 Topic 的进入提示与群组 Topic 链接分别处理，不伪造不可用的私聊链接。

该首页复用已实现功能；个人 Connector 为独立方案，尚未承诺“我的连接”等全部规划菜单已实现。方案见 `V2-PERSONAL-CONNECTORS.md`。

## 验证

- Python 场景：原生/CLI 来源、幂等与回执、普通/紧急、轮换、显式回复、详情快照、旧客户端格式、TG 导航/暂停输入/旧 DB 迁移和慢回包。
- JS 真实 HTTP 签名：模型提供的假来源/紧急参数不进入原生执行上下文，记忆逐轮更新、停用及故障退避。
- 独立原生引擎/两项目/Yard 真实模型：发现、发问、回传、running 工具上下文回读与同 Session 记忆初值/纠正/停用。
- 独立 Codex TUI/stdio MCP：CLI 发问原生、原生回信进入真实终端日志、原生再问 CLI、CLI 关联回传；仅测试会话，未向业务项目发消息。
- 真实模型附件：接收方只用收到的 Markdown 内容回答，没有重新读取发送方服务器路径。
- 热激活：隔离已有长工具运行时新增插件，原生 PID 保留、工具完成，原 Session 下轮新工具和记忆可用。
