# Project Context — Guardian

> 单一真相源；稳定知识按需读wiki，全文≤250行。

## 📍 当前位置

2026-12-16 🟢 **Guardian Node注册及服务器/远程项目向导已交付上线**，行为版本`788d53f`，最终完整回归489项通过；文档交接提交另记。原生WebUI/二进制不改，未扩Thread网关职责。Guardian已发送生产/nodes菜单，重复命令去重。

- `/nodes`：固定名字/设备身份、SSH连接、工作区检查与确认注册；清单/检查/配置。SSH需既有授权与已验证主机密钥，不收密码/私钥。设备注册与per-project grant分开，旧grant只发现、不自动扩大父目录授权。
- `/new`：选择服务器或已注册Node→名称→真实目录/范围确认→目录/外脑/授权/首Session模型就绪/Thread/Topic；默认服务器`~/workspace`，远程使用该Node确认的工作区。失败/重启恢复，不覆盖现有目录，不把远端recon复制到服务器。
- Node离线：Thread普通聊天继续；文件/命令明确离线，已发送结果未知不重放。远程项目服务器工具默认deny防回落；已有misc本地代理、会话/项目离线策略已热更新，Mac端和grant的secret/roots/caps/SSH命令未动。
- 验收：真实隔离SSH注册/Agent/签名读写/越权拒绝/幂等；实际Telegram按钮处理链；实际OpenCode模型远程写读；停Node后普通聊天与明确离线错误/写前阻断均通过。真实Mac当前仍离线，未声称其新向导在线验收。
- 部署仅重启Guardian，Native/Runtime/Thread/Telegram Gateway PID及Guardian终端pane/PID保持；health10+1。临时SSH监听/别名/Node测试服务已清理，生产未加入测试设备。
- `work-mac`为现有设备，`mac-misc`为项目授权；/nodes显示已有项目关联、待完善注册，确认未来工作区后才用于新远程项目。现有misc会话/Topic28889仍保留；Node当前不可达，不能实际新建远端目录，聊天不受影响。
- 同期线上故障已修`f937617`：原生无标题New session被网关误报失败，真实Web点击新建→首条消息HTTP200→回复通过，先前3个用户空会话未删改。缺省标题与附加纳管失败均兼容。
- 权限入口：原生2.5.1项目设置Auto-accept permissions（默认/On/Off），快捷键mod+shift+a；TG /permissions full/workspace/read-only。未替用户切浏览器偏好。
- 架构讨论：已如实说明Thread网关为我方新增非官方协议代理，会介入原生请求/SSE；仅说“原生UI未改”不完整，创建故障为我方bug。Node/项目管理不需要协议代理；稳定Web/TUI入口是其价值，接受live/archived切换则可去掉。用户未决定停用，禁止自行切换架构。

完整交付/边界/证据：`wiki/guardian-nodes-remote-projects-20261216.md`；历史实施`wiki/node-wizard-implementation-log-20261216.md`。保护证据/原配置备份在`~/.local/state/code-anywhere/node-wizard-rollout-20261216/`，包含秘密，禁止打印/进Git。此前长期Thread轮换交付见`wiki/opencode-long-lived-threads-20261216.md`，线上8000网关→原生loopback19458保持。

当前功能无待实施项；后续以用户验证/架构选择为准。旧维护事项（OAuth真实到期refresh、用户填DeepSeek、专用备份timer）未冒充本轮完成。

## 🎯 职责与工程

- Guardian是独立break-glass管理Agent；源码在 `/home/toc/SSE/workspace/code-anywhere`，Guardian目录不放产品源码且不是Git仓库。
- 主仓原有未跟踪 `browser-upload/`、`log/`、`typescript` 不属于本任务，不改不提交；recon被gitignore，交接快照用明确文件单独提交。
- 可用worktree `/home/toc/SSE/worktrees/code-anywhere/node-provider-migration`，分支 `feature/node-provider-migration`，截至交接前与main同为ba68454；后续以git实际状态为准。

## 🟢 已验证事实

- 内网 `https://code.buddy.test.shopee.io`：用户自建test/sg90 Private WAN ALB，listener493159，TLS由ALB平台管理，HTTP后端 `10.71.1.34:8000`；公网DNS不解析此私有域名。
- 外网 `https://work-ca.sxf.im`：HK Caddy→WireGuard→myserver OpenResty19452→Thread网关8000→原生127.0.0.1:19458；4096/19453已关闭。不要改用户管理的ALB/DNS，不恢复旧A直连443或公网ACME方案。
- 证书监控ba68454已部署：显式新域名/ALB，区分DNS/证书/连接错误；换目标清告警状态。8tests+9subtests通过，真实oneshot exit0/healthy、TLS验证成功，剩余26.57天（2026-12-15观测）；每6小时timer active。
- 最新完整回归489项通过；另有真实Web/TUI/三次压缩自动轮换/TG投递/服务恢复验收。证据见长期Thread交付wiki。
- 8000现为Thread网关，原生127.0.0.1:19458；内外网认证info/Thread API成功；Gateway/Guardian/Runtime/OpenCode/Thread均active，health10+1，GitHub agent:todo为空（2026-12-16）。
- provider：Codex订阅、Compass DQP、Compass SQP、Yard各一次真实推理通过；DeepSeek官网占位未实测。Codex OAuth经原生credential接口导入，access到期2026-12-19T14:00:22Z，绝不输出token或原始配置API。
- misc会话 `ses_d9ecb5de4ffet6c0uQkksoA8fn` / SuuntoLive 1.0.25 广播发现失败，原1140messages/2186blocks完整；服务器context `/home/toc/SSE/workspace/node-projects/misc`，真实调用node_info通过，Mac原会话/源码保留。
- Mac经myserver既有反向SSH127.0.0.1:40222（别名seatalk-m4）连接；Node launchd常驻，grant仅 `/Users/kong/workspace/targets/misc`；双端授权/沙箱越界拒绝/重连/取消实测通过，不把服务器shell当作Mac执行。

## 📒 关键约定（2026-12-15）

- 原生OpenCode WebUI从未被本任务修改；独立模型原型不会切换正式聊天模型/原生收藏。原生收藏与显隐各浏览器保存，原型偏好服务器保存，不能混称已解决原生跨设备收藏。
- 模型偏好分档：SOTA Fable/GPT旗舰；主力GPT Sol/Opus/DeepSeek Pro；日常GPT5.6/Sonnet/DeepSeek Flash；不同provider同型号再聚合。仅记录方向，正式改造等反馈。
- DeepSeek凭据占位 `~/.local/share/code-anywhere/opencode/work/deepseek.env`，用户自行配置后才需要重启OpenCode；不再追问凭据。
- 管理面独立于OpenCode/Runtime/隧道；不能因应用故障让Guardian失联。TG共用Gateway，但Guardian/Runtime独立进程与状态。
- 不向其他会话发消息、不主动派子Agent；共享浏览器只用于无API替代的真实交互，读网页/图片不用。
- 凭据与原型能力链接不进入Git/日志/回复；私有原型URL仅在本机0600 `~/.local/state/code-anywhere/previews/model-picker-url.txt`。

## 🗂 资产索引

- 用户访问/交付手册：产品仓 `docs/OPENCODE-SERVER.md`、`docs/NODE-AGENT.md`、`docs/OPENCODE-PROVIDER-MIGRATION.md`。
- 服务密码：`~/.local/share/code-anywhere/opencode/work/password`，仅在内存使用；provider env/auth同目录，绝不整份打印。
- 原型服务 `code-anywhere-model-picker-preview` →127.0.0.1:19456；源码 `prototypes/model-picker/`、`src/opencode/model_preview.py`；不属于正式WebUI。
- 旧ALB/本机证书决策均已归档 `recon/decisions/archive.md`；以本页当前入口为准。
