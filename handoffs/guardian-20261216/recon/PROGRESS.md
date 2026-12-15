# Project Context — Guardian

> 单一真相源；稳定知识按需读wiki，全文≤250行。

## 📍 当前位置

2026-12-16 🟢 **长期Thread与Guardian /new项目向导已完成并上线**。行为代码`3ad8d83`（文档交接提交另记）；最终全量465项通过。用户要求保留官方WebUI/二进制，不改原生；独立HTTP/SSE网关保持稳定入口，3次新completed压缩后安全换代，先就绪再切换归档，Web同页/默认每Thread一条、TUI同进程、TG同Topic，均已真实验收。

- 🟢 正式链路：默认`~/workspace`真实向导创建目录/外脑/模型可用首Session/Thread/Topic/Runtime绑定；3次真实压缩自动轮换；轮换中Runtime重复同一入站仅执行一次；随机fact外脑交接；TG终态签收；旧代归档；停网关后的入站在恢复后续投且同代同Topic。
- 🟢 `misc`已自动建立并绑定TG Topic 28889（名称含misc），原会话/历史保留，旧历史不灌屏。原有Work Topic28286保留。测试项目原生会话已归档；测试Topic标“验收归档”，私聊Topic不支持closeForumTopic，保留证据，不删除数据。
- 🟢 正式拓扑：原有ALB/公网入口不改，`10.71.1.34:8000`→Thread网关→原生`127.0.0.1:19458`；独立systemd user `code-anywhere-opencode-threads`。Guardian/Gateway/Runtime保持独立，Guardian pane/PID及Telegram Gateway PID保留。owner-only配置threads.json/projects.json在~/.config/code-anywhere。
- 🟢 故障保护：输入幂等/持久队列、准备失败保旧、慢归档不挡新输入、Stop不补发/不自动恢复旧任务、新用户指令优先于旧continue、外脑并发校验、临时错误指数回退恢复、15秒SSE comment保活。真实空闲53秒3条heartbeat通过；已修原生SW拦截自定义/thread链接，用户链接统一用原生/server/.../session/<canonical>。
- 🟡 环境边界：Mac反向SSH40222当前拒绝连接，misc远程文件/外脑轮换需原Node恢复；当前保旧代，未复制服务器外脑、未强制轮换misc。原生项目栏仍按最近打开记录显示；首次可从TG“打开WebUI”进入。Automations是原生2.5.1菜单。
- 🟢 交付/操作/回滚：`wiki/opencode-long-lived-threads-20261216.md`；详细实施旧日志`wiki/thread-implementation-log-20261216.md`。持久真实证据及受保护前后快照在`~/.local/state/code-anywhere/thread-rollout-20261216/`；快照含秘密，禁止进Git/回复。

当前不需要继续扩展原生UI。若有用户反馈，先按上述wiki和服务/Thread状态定位，避免将“讨论过”当作“已实现”。旧维护事项：Codex OAuth真实到期refresh未验、DeepSeek由用户填、专用备份timer未新增；不冒充本轮已完成。

## 🎯 职责与工程

- Guardian是独立break-glass管理Agent；源码在 `/home/toc/SSE/workspace/code-anywhere`，Guardian目录不放产品源码且不是Git仓库。
- 主仓原有未跟踪 `browser-upload/`、`log/`、`typescript` 不属于本任务，不改不提交；recon被gitignore，交接快照用明确文件单独提交。
- 可用worktree `/home/toc/SSE/worktrees/code-anywhere/node-provider-migration`，分支 `feature/node-provider-migration`，截至交接前与main同为ba68454；后续以git实际状态为准。

## 🟢 已验证事实

- 内网 `https://code.buddy.test.shopee.io`：用户自建test/sg90 Private WAN ALB，listener493159，TLS由ALB平台管理，HTTP后端 `10.71.1.34:8000`；公网DNS不解析此私有域名。
- 外网 `https://work-ca.sxf.im`：HK Caddy→WireGuard→myserver OpenResty19452→原生8000；4096/19453已关闭。不要改用户管理的ALB/DNS，不恢复旧A直连443或公网ACME方案。
- 证书监控ba68454已部署：显式新域名/ALB，区分DNS/证书/连接错误；换目标清告警状态。8tests+9subtests通过，真实oneshot exit0/healthy、TLS验证成功，剩余26.57天（2026-12-15观测）；每6小时timer active。
- 最新完整回归465项通过；另有真实Web/TUI/三次压缩自动轮换/TG投递/服务恢复验收。证据见长期Thread交付wiki。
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
