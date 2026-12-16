# Project Context — Guardian

> 单一真相源；稳定知识按需读wiki，全文≤250行。

## 📍 当前位置

2026-12-16 🟢 节点管理复盘已正式回复用户，本轮仅文档，无节点代码/配置/部署改动。结论：需求缩成工程清单→沿用既有SSH前提→菜单随代码拼接→内部迁移状态外露→测试跟实现走→交付范围夸大；初版即存在，不能归因后续压缩。证据/预防：wiki/node-management-retrospective-20261216.md；截图事实：wiki/node-management-restate-20261216.md。

下一步：等待用户对复盘/继续实施的指示，保留“先别动手”边界，不自行开始节点改造。实施时先给简短用户流程、菜单样例、前置条件/假设，再按独立用户场景验收；明确已实现/缺失/待真人验证，不以测试数代替完成。

节点目标已明确：/nodes默认全部已注册节点+在线/离线；点节点进入二级详情与增删查改/检查，可在选中节点创建远程项目；注册新节点逐步说明安装、执行、连接与验证直至成功。全局/new可并存，默认项目根~/workspace；远端离线时Thread仍可聊天，文件读写须明确返回节点离线，不回落服务器执行。work-mac是旧misc grant技术ID被用作名称，正式registry为空；并非新设备或离线的证明。此前“节点内不应有新建项目”的结论已撤回。

2026-12-16 🟢 交接核对发现CLI漏转已由另一会话独立完成：44830b2修复、db0eb30交付已在main/origin；其交付记录称67专项/513全量通过，23:21仅重启Workers、health10+1、Agent/Gateway/OpenCode进程保留，SeaTalk旧回复已补回。详见主仓handoffs/cli-watcher-recovery-20261216/DELIVERY.md；本会话未重复验收/部署。独立WIP096a66e已被替代，不合并、不重复补发或重放业务输入。手机后续轮次表现仍待用户反馈。

交接快照路径：主仓handoffs/guardian-retrospective-20261216/（含本页与复盘/截图事实wiki），本次按用户要求提交推送；Guardian目录本身非Git仓库。主仓原有browser-upload/、log/、typescript未跟踪项勿动。

2026-12-16 🟢 按用户要求先完成misc免反复授权、全局新会话默认Full：misc项目配置/当前Session首条*规则ask→allow，保留Node原目录cap及服务器工具deny；原生global permissions设*allow，文件热加载无需重启。原生permission接口实际验证默认shell/read/edit/subagent与misc node_info/fs_read/fs_write/skill均effect=allow无pending；misc服务器shell为deny。隔离权限检查Session均归档，未创建Topic，私有备份/证据~/.local/state/code-anywhere/full-access-default-20261216/。新远程项目向导已移除覆盖全局偏好的*ask规则，允许继承默认Full并保留Node工具allow/服务器工具deny；33项相关测试通过，ab3871a已提交推送并仅重启Guardian上线，其他服务/Agent PID保留；交付wiki/opencode-access-defaults-20261216.md。

2026-12-16 CLI漏转历史诊断见wiki/stability-audit-20261216.md；缺口现已由44830b2处理，以顶部最新交接为准，旧WIP不再待完成。

2026-12-16 🟡 最新a4967e9在17:28已补草稿/状态卡原生回合与网络窗口竞态，502全量通过，手机最终显示待用户验（主仓wiki/telegram-draft-card-lifecycle-20261216.md）。服务active、health10+1、OpenCode队列/rotation积压0，内外网原生API正常。Mac状态已变化：40222与mac-misc授权node.info均在线；真实Mac创建项目向导仍待线上验，OAuth真实到期refresh仍待验证。不能统称全部不稳定问题都已收口。

2026-12-16 🟢 空Topic侧栏问题由用户刷新网页验证恢复，清理闭环：先前API删除成功、空入口为页面旧列表状态；不再要求Telegram网页登录，接管f1f6d0b0已取消并释放临时查看。真实会话29064（1条提问+1条回答）保留。排查顺带修Guardian浏览器接管路由d7b9b62并上线，45专项/500全量通过，详见wiki/guardian-browser-help-routing-20261216.md。以后遇到已删空入口先请刷新验证，再考虑登录/浏览器操作。

2026-12-16 🟢 字号已核验当前v2.5.1官方源码：浏览器版外观页无独立字号控件，字体选项只换family；缩放UI仅desktop平台提供，web无zoom hook。可用用户设备浏览器站点缩放110%大一档，无需改原生UI；未替用户设备设置或声称全局默认已改。证据wiki/opencode-webui-font-size-20261216.md。

2026-12-16 🟢 用户16:50旧验收截图已解释并修大蓝头像`e8d70d9`：截图Topic28891已于15:59真实删除，ACCEPT/FACT/离线均是00:38/00:39轮换与主动断网验收；无text compaction被误当user转发为“👤”，4条实际原生/投递回执验证。统一过滤控制/空白/内部记录，真实跨端文字与幂等保留。24专项/497全量通过，Runtime已更新、health10+1，Gateway/原生/Guardian/tmux PID均保留。截图文字证据`wiki/telegram-compaction-avatar-20261216.md`。

2026-12-16 🟢 用户16:34状态截图问题已修并上线`62bf68e`：运行中无工具不再误称整轮空闲；状态卡出现后停止并抑制重复“正在处理”占位，真实正文预览/卡片中断保留。43分钟为原生15:49起真实累计回合时长，任务日志持续更新。40专项/496全量通过，Runtime/Guardian重启health10+1、tmux/Gateway/OpenCode PID均保留。截图结论/证据`wiki/telegram-status-card-clarity-20261216.md`。

2026-12-16 🟢 **按用户决定移除Thread协议代理，恢复原生直连；TG长期Thread闭环已上线**。main/origin行为`0ee34e5`，按钮简化`052367f`；完整回归494项通过，后续小调整相关20/19项通过。详细交付与边界：`wiki/native-direct-thread-lifecycle-20261216.md`。

- 一个Thread始终一个TG Topic；轮换后只发“已切换新会话”，消息自动投新代；无需跳WebUI，默认跳转按钮已取消。
- Web/TUI原生直连8000，接受打开新的`(live)`Session继续；旧代`(archived)`。原生UI/二进制未改；不再承诺单列表入口/同页导航/自动切TUI Session。
- 协调器移入Runtime，原独立Thread代理停用/disable，loopback19458关闭；ALB/公网代理/URL不变。Gateway PID、全部原Agent pane/PID保留，Runtime/Guardian health10+1恢复。
- 新代模型就绪后才切换归档旧代；持续指令+禁用工具让旧代只提示去最新Session，后续每代更新更早归档链接。真实模型连续2次轮换/fact继承/最早旧代强行对话和要求写文件均通过。**不是原生硬输入锁**，不得宣称任意模型输出绝对强制。
- 三个测试Topic28891/28977/29012已真实删除，相关Thread退休且取消自动同步、Session归档。保留实际Work28286/misc28889/“现有岗位的AI能力新要求”29064及3个用户空会话，项目源码和外脑未删。
- Guardian `/new` 默认`~/workspace`、`/nodes`命名/注册/检查与本机/远程向导保留；向导改共享Thread直接注册。真实原生模型+注册/绑定通过（本轮向导TG mock），原Mac仍离线，不冒充远端新验收。Node授权/离线聊天规则未改。
- 当前未完成项以顶部交接为准，旧CLI轮换漏绑定已修待用户实际观察；其他后续按用户真实使用反馈。旧维护事项（OAuth真实到期refresh、用户填DeepSeek、专用备份timer）未冒充完成。

私有证据/备份：`~/.local/state/code-anywhere/native-thread-rollout-20261216/`（含秘密，禁止打印/进Git）。旧Node交付见`wiki/guardian-nodes-remote-projects-20261216.md`；旧代理方案仅历史见`wiki/opencode-long-lived-threads-20261216.md`。

## 🎯 职责与工程

- Guardian是独立break-glass管理Agent；源码在 `/home/toc/SSE/workspace/code-anywhere`，Guardian目录不放产品源码且不是Git仓库。
- 主仓原有未跟踪 `browser-upload/`、`log/`、`typescript` 不属于本任务，不改不提交；recon被gitignore，交接快照用明确文件单独提交。
- 可用worktree `/home/toc/SSE/worktrees/code-anywhere/node-provider-migration`，分支 `feature/node-provider-migration`，截至交接前与main同为ba68454；后续以git实际状态为准。

## 🟢 已验证事实

- 内网 `https://code.buddy.test.shopee.io`：用户自建test/sg90 Private WAN ALB，listener493159，TLS由ALB平台管理，HTTP后端 `10.71.1.34:8000`；公网DNS不解析此私有域名。
- 外网 `https://work-ca.sxf.im`：HK Caddy→WireGuard→myserver OpenResty19452→原生OpenCode8000；4096/19453已关闭。不要改用户管理的ALB/DNS，不恢复旧A直连443或公网ACME方案。
- 证书监控ba68454已部署：显式新域名/ALB，区分DNS/证书/连接错误；换目标清告警状态。8tests+9subtests通过，真实oneshot exit0/healthy、TLS验证成功，剩余26.57天（2026-12-15观测）；每6小时timer active。
- 最新主仓交付记录513项通过；真实原生直连/两次轮换/归档持续指引已验；手机展示与CLI恢复实际体验待用户反馈，不以测试通过冒充全部完成。
- 8000现为原生OpenCode；内外网认证info成功，Thread代理inactive/disabled，Guardian/Runtime/Gateway/OpenCode正常；health10+1，GitHub agent:todo为空（2026-12-16）。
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
