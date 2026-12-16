# Project Context — Guardian

> 单一真相源；仅保留活的状态，稳定知识按需读wiki，全文≤250行。

## 📍 当前位置

2026-12-17：用户要求逐项做好、完善并验证；节点→memory→原生跨Session/TG管理首页均已上线，当前完成最终交付与只读运行核验。产品 main/origin/main=`79caef4`，本轮源码无需再次部署。

### 用户交代的九项逐项状态

1. 🟢 **Telegram中断**：52e3343已上线；快捷按钮、/stop、/abort及状态页停止只处理当前Topic，真实模型busy→idle通过。手机手感待用户反馈。
2. 🟡 **原生Codex模型列表**：07304e1与2.5.1-ca.1已上线；recent/favorite保留provider入口、正确选择标记、各代基础型号与速度选择、尊重显式隐藏。13逻辑/5真实组件/全仓check35及lint通过；当前API openai22项（含速度变体），手机刷新后的列表待验证。
3. 🟡 **/new项目可见性**：07304e1已上线；原生客户端分页发现managed有效根Session项目，尊重手动关闭，过滤无关临时/归档/子会话。新客户端/轮换/跨页验收通过；用户ei-sdlc已手工添加，勿重复创建；下一次真实手机新建后自动出现仍待用户验证。
4. 🟢 **命名**：/new首Session省略强制title；真实模型验证就绪探测不命名、首条实际用户消息自动命名；项目/Topic不被改名，轮换沿主题live/archived。
5. 🟢 **节点管理**：2661edc已上线，/nodes全部节点+实时在线状态→详情CRUD/检查/更新Agent/连接/默认工作区/在此建项目；全新设备逐步安装接入。真实Linux/SSH全链与连接切换通过；现有Mac显示名m4、技术ID work-mac及grant保持，未重装或扩授权。手机全新设备接入待用户使用反馈。
6. 🟢 **/new交互**：f8ee0a8已上线；节点/实际目录/创建内容/返回修改/失败恢复明确，节点详情建项目绑定该节点；共享面板防慢回包覆盖。26专项及当时547全量通过，后续已纳入585全量。
7. 🟢 **memory模块与复盘能力**：71cb793及跨Session插件已上线；权威recon/wiki/MEMORY.json，候选/启用/停用、逐字段带原因纠错、完整修订史、场景检索/导出、限量召回；固定项目MCP与Node适配。4条节点经验已入产品项目记忆，未升全局；同原生Session纠正/停用下一轮生效已真实模型验证。旧m4需从节点详情启用管理服务或更新Agent后使用新协议，未代其升级。
8. 🟢 **个人Connector方案**：ca4d52e已推送，docs/V2-PERSONAL-CONNECTORS.md覆盖多账号/授权/状态/项目启用/重连/断开/能力缺口与验收。本项授权为方案，账号管理实现和连接新账号未做，不把示意菜单当交付。
9. 🟢 **跨Session MCP与TG管理**：79caef4已上线；原生/CLI可信来源、稳定Thread目标、跨代队列、幂等投递、关联答复、Markdown快照；/manage或/start按对象导航、回执、暂停/续接向导。真实两项目/Yard模型、Codex CLI双向矩阵、附件和热加载均通过；585全量+原生插件JS通过。没有向现有业务会话投递测试。

### 本次最终只读核验

2026-12-17 🟢 本轮完整流水已迁decisions/archive.md，当前PROGRESS精简为活状态；稳定交付wiki/v2-management-delivery-20261217.md与产品handoffs/guardian-v2-management-20261217/DELIVERY.md已补齐，修正memory文档的发布时态。

2026-12-17 🟢 四个核心服务active，Runtime/Guardian health=ok；原生code-anywhere-v2插件active、openai22项，待轮换0，m4签名在线，17个tmux pane；GitHub agent:todo为空。证据私有state/native-collaboration-20261217/final-readonly-result.json。

发布记录deployment-result.json确认只重启Runtime/Guardian，原生插件热激活；原生/Gateway PID及全部Agent pane保持，既有provider目录/插件状态和m4 grants保持；telegram-result.json确认真实/manage与/memory面板回传，发现13 CLI+4原生目标。

### 接下来与边界

- 最终交付清单与精简交接已写入产品handoffs/guardian-v2-management-20261217/；本次仅文档变更，提交推送后等待实际反馈，不重复部署。手机待验按上述项目分别保留，不冒充全部真人验收。
- 🟡 Compass维护观察：一个线上Location的/api/plugin未列compass-discovery；静态provider模型目录与推理可用，但不能称动态插件已激活；是否需要修复须按真实加载/刷新行为查证，不能仅据配置文件断言。未改M4配置或其OpenCode目录。
- 其他既有维护项：OAuth真实到期refresh仍待实际触发；DeepSeek凭据由用户填；专用备份timer未完成。本轮未宣称这些已完成。
- 不主动向其他业务会话发消息、不派子Agent；共享浏览器只用于无API替代的真实交互，读图不用。
- 既有CLI漏转/new吞字已由专门会话修复上线；不重放历史消息、不合入被替代的WIP096a66e。

## 🎯 职责与工程

- Guardian是不依赖OpenCode/Runtime/隧道的break-glass管理Agent；自身目录不是Git仓库。
- 产品源码：`/home/toc/SSE/workspace/code-anywhere`，主仓main已同步；主仓原有未跟踪browser-upload/、log/、typescript勿动，不混入提交。
- 原生WebUI独立工程`/home/toc/SSE/workspace/opencode-webui`；补丁与重建说明见产品docs/OPENCODE-WEB-PATCHES.md；不改用户M4既有工作区。
- 本轮稳定交付：wiki/v2-management-delivery-20261217.md；完整实施流水与旧决策：decisions/archive.md「2026-12-17 本轮实施与发布完整流水归档」。

## 📒 用户决策与约定

- 2026-12-16：先做节点，再基于完整实施优化memory；节点支持列表状态→详情维护→在节点建项目，全新设备逐步接入；此前“先别动手”边界已由实施指令解除。
- 2026-12-16：现有Mac显示名m4，保留work-mac技术身份与grant；远端离线仍可聊天，文件工具明确离线，不回落服务器执行。
- 2026-12-16：优先参考BotFather在TG内闭环，暂不额外建设独立Web管理控制台；Connector先整理个人多服务方案。
- 2026-12-16/17：记全待办，逐项完善验证；过午夜继续，不以单元测试冒充用户手机/真实设备完成。
- 全局新Session默认Full；远端项目仍保留Node目录cap与服务器工具deny，不能把Full当作节点越界授权。
- 一个长期Thread一个TG Topic；轮换后自动接新代，Web/TUI打开live新Session，旧代archived且指向最新；非原生硬输入锁。

## 🗂 稳定资产

- 产品docs/NATIVE-COLLABORATION.md、PROJECT-MEMORY.md、NODE-AGENT.md、V2-PERSONAL-CONNECTORS.md、V2-TELEGRAM-MANAGEMENT.md。
- 原生内网入口与公网入口、凭据私有路径、misc Node现状：wiki/platform-handoff.md及完整归档；不要打印原始配置、token或能力链接。
- 节点复盘/截图事实：wiki/node-management-retrospective-20261216.md、wiki/node-management-restate-20261216.md。
- 原生直连/长期Thread与恢复：wiki/native-direct-thread-lifecycle-20261216.md。
