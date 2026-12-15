# Project Context — Guardian

> 单一真相源；开局先读「📍 当前位置」。稳定细节按需查 wiki，全文不超过250行。

## 📍 当前位置
2026-12-15会话轮换交接：🟢 OpenCode 2.5.1 已交付，代码基线 main=origin/main=ba68454；Node/4路provider/misc会话迁移及监控修复已完成，当前没有进行中的部署。最后用户问原生UI为何Codex只有4模型，已解释：后端目录22条enabled（含旧版/速度档），原生UI按family/release_date默认显示Luna/Terra/Sol/Astra四款，不是订阅4模型上限，也未声称22条全部实测可调用。

🟡 明确剩余：Runtime持久配置 `~/.config/systemd/user/code-anywhere-runtime.service.d/opencode.conf` 的 `CODE_ANYWHERE_OPENCODE_INTERNAL_URL` 仍为旧 `https://codeanywhere.buddy.shopee.io`；下一步先核对其使用点与当前Runtime活动，修成 `https://code.buddy.test.shopee.io`，验证展示/配置；仅在安全时应用必要重启，不为此中断活跃任务或重启Guardian/Gateway。证书监控已经独立修复，不要再次误认监控未迁。

🟡 用户侧/待反馈：DeepSeek官网按用户要求只留占位，由用户填凭据；原生自动刷新逻辑已接管Codex但未强制触发真实refresh，不宣称轮转已实测。独立模型面板原型已给用户体验，但正式WebUI/TG未替换；用户最新说原生UI“现在这样就还可以”，未授权继续替换，等其具体反馈。多Node能力已实现，用户只需知道可添加，不主动新增设备。

交接快照随本轮文档提交推送至产品仓 `handoffs/guardian-20261215/recon/PROGRESS.md`；Guardian原位外脑继续为准。稳定详情：`wiki/opencode-node-provider-migration-20261215.md`、`wiki/opencode-monitor-models-20261215.md`、`wiki/platform-handoff.md`。

## 🎯 职责与工程

- Guardian是独立break-glass管理Agent；源码在 `/home/toc/SSE/workspace/code-anywhere`，Guardian目录不放产品源码且不是Git仓库。
- 主仓原有未跟踪 `browser-upload/`、`log/`、`typescript` 不属于本任务，不改不提交；recon被gitignore，交接快照用明确文件单独提交。
- 可用worktree `/home/toc/SSE/worktrees/code-anywhere/node-provider-migration`，分支 `feature/node-provider-migration`，截至交接前与main同为ba68454；后续以git实际状态为准。

## 🟢 已验证事实

- 内网 `https://code.buddy.test.shopee.io`：用户自建test/sg90 Private WAN ALB，listener493159，TLS由ALB平台管理，HTTP后端 `10.71.1.34:8000`；公网DNS不解析此私有域名。
- 外网 `https://work-ca.sxf.im`：HK Caddy→WireGuard→myserver OpenResty19452→原生8000；4096/19453已关闭。不要改用户管理的ALB/DNS，不恢复旧A直连443或公网ACME方案。
- 证书监控ba68454已部署：显式新域名/ALB，区分DNS/证书/连接错误；换目标清告警状态。8tests+9subtests通过，真实oneshot exit0/healthy、TLS验证成功，剩余26.57天（2026-12-15观测）；每6小时timer active。
- 最近全量测试为前一代码基线4d3f7c0的404tests+25subtests；ba68454只补跑监控定向8tests+9subtests，不把旧全量结果冒充新全量结果。
- 最近原生8000/内网/外网均HTTP200读取同一misc会话；Gateway/Guardian/Runtime/OpenCode与监控timer均active；GitHub agent:todo为空（2026-12-15交接前检查）。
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
