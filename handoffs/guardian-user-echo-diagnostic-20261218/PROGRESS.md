# Project Context — Guardian

> 单一真相源；仅保留活的状态，稳定知识按需读wiki，全文≤250行。

## 📍 当前位置

2026-12-18 🟢 质疑复核交付见wiki/spscan-sampling-evidence-recheck-20261218.md与产品SAMPLING-EVIDENCE.md：新增两节点实际源码采集链路、文件时间/hash、独立nonlive覆盖写事故；代码/政策与本事件任务关联分开，主报告降为高证据支持候选解释，不能用UA完成身份确认。无部署/联系他人/业务重放。

2026-12-18 🟢 用户质疑安全重放合理性后新增物理证据：PAM只读取得两ALB部署源码同hash；sgw.lua按precheck→get_req_body，http/log.lua采样正文并发送WafRequest至Kafka，ctx.lua遍历请求Header+正文打包且此处未去认证头。证实ALB部署存在采集机制，不能证明12-16这条请求具体被选中/消息offset/消费者任务。另重读SSEC原文non-live携Token+POST/PUT，以及2025-06-17 SPScan覆盖nonlive静态文件真实复盘2790488893；未改运行态。

2026-12-18 🟢 用户追问实际过程证据，已重读ALB原日志与SSEC原文；明确纠正简述中的过强确定性：实证为SPScan标记请求经ALB进入/200+14异常ID同文；采样复制点/时间、当次认证头及任务身份仍未实证，官方机制说明不能冒充本次逐跳采集记录。详见wiki调查末节，本轮无部署。

2026-12-18 🟡 **重复输入最符合SPScan类扫描，具体任务/采样关联未闭合，防护尚未实施**：PAM只读取得两ALB节点原始日志，12-17 23:36:49–23:37:35两个出口143.92.74.132/.163共1580请求，UA精确含Shopee Application Security Team SPScan；237次prompt200生成14新ID、TG每ID仅一次。官方SSEC页1676218303 v32明确non-live流量抽样携Token重放，与test入口/夜间/旧正文完全吻合。正式任务ID/出口映射/当次Basic或Cookie头仍需平台补证，未代用户联系或填表。

2026-12-18 🟢 **扩窗影响核对完成**：保留日志筛出11239条扫描相关记录，成功API22:19:28–23:37:35；目标最近40消息接口127次成功，还读取会话/项目/位置/状态等，不能只算TG刷屏或称未读其他项目信息。全库19:00–05:00用户28条仅目标14异常ID；目标两assistant无工具、无其他真实写接口成功（goal/get为只读），后续探测至04:09为401；当前active0/inbox0、目标无新用户消息。原生默认省略成功日志，旧295是不完整样本；敏感文件200是HTML回退，非文件泄露证据。稳定wiki/telegram-repeated-user-echo-20261218.md；私有state/repeated-user-echo-20261218/含两节点原日志/统计/hash，0700/0600。

2026-12-18 🟢 **彻查交付/后续**：完整DIAGNOSIS及未发送SECURITY-COORDINATION已随6e5801c推送main/origin同步，逐文件diff及diff --check通过；尚未删消息、改认证/入口、部署防护或重启。平台正式排除与应用写入重放防护才可防复发；仅收紧ID/换密码/隐藏TG均不足。用户本轮是彻查；浏览器仍按原决策暂停。

2026-12-17 🟡 **用户要求暂停浏览器后续改动，现已停止实现/部署**：用户得知OpenCode内置browser后说“那先不用动了吧”；已说明内置能力面向桌面App附件浏览器，不等于本次Web部署已有服务器浏览器。此前服务器适配3b5c9ce→7e23a56→03c4d85已main/origin并仅更新Runtime上线，用户暂停后保留现状，不继续修复或擅自回滚。已归档3个独立验收Session、退休2个验收Thread、只停止自己的2个MCP客户端及fixture服务，不关Chromium、不动用户业务会话。

**浏览器实际状态**：47个ca_browser_*工具（44官方+接管/状态/资源检查），可信原生Thread绑定、共享登录身份、独立槽位、同实例TG接管代码在线；初轮613全量、最终42相关及JS通过。真实首Thread导航/快照/输入/点击/标签页/PNG截图15141B均通过；同项目双Thread租到不同槽位，但第二Thread点击因页面后台hidden而超时，未修复，不能称全部验收完成。冷启动20s门限及桌面同名覆盖已修。稳定记录wiki/native-browser-paused-20261217.md，私有state/native-browser-20261217/；手机接管未真人验收。后续仅等用户明确继续或撤回的指令。收尾记录3e01555已main/origin同步，浏览器租用已归还0，原生/Gateway/Guardian PID及全部既有pane保持，两health200。

**Connector补充**：SeaTalk已加入全局只读允许规则，原生模型查本人1条成功，无聊天读取/发消息/审批；Buddy当前Token实目录Google+13项SeaTalk，Confluence=0，源码合同明确Confluence仅Buddy内部Agent Turn，对外Account Token不开放。本轮未改Buddy服务或复制其PAT。Google全局接入保持。

2026-12-17 🟢 **Buddy Google读取已改为本部署OpenCode全局默认**：用户明确授权全部现有/新项目，实际XDG全局MCP及Docs指引已热加载，ei-sdlc/misc/work-codeanywhere及源码项目均connected。ei-sdlc原401来自webfetch直抓私有链接；同一份Docs经Buddy正文过滤真实读取102299字符，原生ei-sdlc独立模型亦get_document大响应失败→docs.request过滤正文成功，已归档验收Session；三个现有项目原Session Google权限均allow，work旧ask仅追加Google allow，原规则保持。Token仍只在账号私有文件；无重启，四核心PID及17个既有pane/PID保持，两health200。私有state/buddy-global-google-docs-20261217/；稳定交付wiki/buddy-global-google-docs-20261217.md及产品handoffs/guardian-buddy-connectors-20261217/GLOBAL-GOOGLE-DOCS.md；配置及真实验收完成，交付文档1459105已推送main/origin同步；原有3项untracked保留。

**使用与边界**：在原ei-sdlc会话直接说“通过Buddy重新读取刚才那份Google Docs，继续对照分析”；无需再逐项目授权。所有项目共享同一Buddy Token/原生进程，Buddy服务端认证和只读限制+原生工具权限是真实控制，prompt仅指导Docs走正确工具；没有项目OS级凭据隔离，Full同账号Agent可读600凭据文件，已向用户说明。全局规则默认仅允许Google工具，Session自定义规则有优先级；独立CLI/TG统一账号管理不在本轮装配范围。

2026-12-17 🟢 **当前值菜单5e11aec已main/origin并仅重启Guardian上线**，31相关通过，真实TG新面板按钮已确认名称m4、工作区尚未设置、连接seatalk-m4、执行权限可信Full、连接在线；未改节点设置，Runtime/Gateway/原生及全部Agent pane/PID保持。用户其余提问已查证：首图水平导航的四个顶部标签是已打开Session，左空白为阅读布局非列表区，可切侧边/列表导航；本次/nodes与按钮无CLI注入/停止事件，同一回合未终止，Agent须继续完成原问题，不能只追最后消息。“手动隐藏”仅用户主动不显示，不是已选/最近/收藏。证据wiki/ui-navigation-and-node-values-20261217.md，私有state/node-menu-current-values-20261217/deployment-result.json；手机效果待反馈。


2026-12-17 🟢 **EI FileLink Live已完成服务器与m4初始化，全部OpenCode全局装配**：两端CLI0.2.14；唯一ei-files-publish官方Skill新装，标准用户目录+共享引擎独立XDG链接，所有3原生项目API可见。用户亲自批准两终端配对，员工身份均kong@shopee.com/张旭，Key到期2027-03-17；服务器实际服务环境、真实原生模型skill+shell、Suunto真实Node whoami均通过。未读取或复制Key；未上传/建站/发布/改分享。安装和验证详情含实际路径：wiki/eifiles-live-20261217.md；私有无凭据证据state/eifiles-live-20261217/。不用重跑安装或登录；后续发布仍须用户任务授权。

本次补齐m4缺失的Node26.15/npm11.21及Homebrew标准依赖，保留旧eifiles启动器（新旧均0.2.14）；未重启服务/Agent。服务器独立XDG原本读不到同账号CLI凭据，以缓存目录symlink接续、未读文件内容；两端实际执行环境均无EIFILES_API_KEY覆盖。官方Skill建议新会话加载，现有原生API已可见，隔离新会话已真实加载成功。

2026-12-17 🟢 **可信设备Full已上线并在m4启用**，运行代码4314363、交付文档8d6e004均已推送，main/origin同步；/nodes→m4→执行权限可选Full/项目隔离、预览确认并实际回读。606全量+原生JS、真实M4隔离/Full/降级、真实模型同Session MCP热重载通过；Suunto经真实Node调用ssh nas只读成功，原会话保持，未发布业务。Guardian详情面板已真实发出，手机交互待用户反馈。

本次用户先要求只读诊断，随后明确接受可信设备Full并要求实施；本轮有权更新m4 Node Agent并启用Full，不扩大为Suunto业务发布。首轮远端Shell转义失败已修并用真实fish回归；旧Agent首次更新返回invalid、回读暂未就绪，同一operation重试成功，未臆断首轮底层异常。稳定交付wiki/node-trusted-full-20261217.md与产品handoffs/guardian-node-trusted-full-20261217/DELIVERY.md；完整流水归档，不重复执行。

2026-12-17 🟢 用户追问能否开始正式项目及模型列表：只读复核四核心服务active，原生实际版本2.5.1-ca.1，openai目录22项/9基础型号（含6.3-astra及速度变体）；07304e1的provider保留已选/最近/收藏与跨代默认可见修复仍在线。可开始正常项目；手机刷新加载补丁后的最终体验仍待用户确认，不把API目录当手机已验，也不混称Compass动态插件已修复。本轮无代码/配置/部署变更。


### 用户交代的九项逐项状态

1. 🟢 **Telegram中断**：52e3343已上线；快捷按钮、/stop、/abort及状态页停止只处理当前Topic，真实模型busy→idle通过。手机手感待用户反馈。
2. 🟡 **原生Codex模型列表**：07304e1与2.5.1-ca.1已上线；recent/favorite保留provider入口、正确选择标记、各代基础型号与速度选择、尊重显式隐藏。13逻辑/5真实组件/全仓check35及lint通过；当前API openai22项（含速度变体），手机刷新后的列表待验证。
3. 🟡 **/new项目可见性**：07304e1已上线；原生客户端分页发现managed有效根Session项目，尊重手动关闭，过滤无关临时/归档/子会话。新客户端/轮换/跨页验收通过；用户ei-sdlc已手工添加，勿重复创建；下一次真实手机新建后自动出现仍待用户验证。
4. 🟢 **命名**：/new首Session省略强制title；真实模型验证就绪探测不命名、首条实际用户消息自动命名；项目/Topic不被改名，轮换沿主题live/archived。
5. 🟢 **节点管理**：2661edc已上线，/nodes全部节点+实时在线状态→详情CRUD/检查/更新Agent/连接/默认工作区/在此建项目；全新设备逐步安装接入。真实Linux/SSH全链与连接切换通过；现有Mac显示名m4、技术ID work-mac及原项目grant保持；本次已按用户授权升级Agent并启用设备Full。手机全新设备接入待用户使用反馈。
6. 🟢 **/new交互**：f8ee0a8已上线；节点/实际目录/创建内容/返回修改/失败恢复明确，节点详情建项目绑定该节点；共享面板防慢回包覆盖。26专项及当时547全量通过，后续已纳入585全量。
7. 🟢 **memory模块与复盘能力**：71cb793及跨Session插件已上线；权威recon/wiki/MEMORY.json，候选/启用/停用、逐字段带原因纠错、完整修订史、场景检索/导出、限量召回；固定项目MCP与Node适配。4条节点经验已入产品项目记忆，未升全局；同原生Session纠正/停用下一轮生效已真实模型验证。m4已随可信Full改造升级，node.info已确认支持project-memory-v1，既有记忆内容未改。
8. 🟢 **个人Connector方案**：ca4d52e已推送，docs/V2-PERSONAL-CONNECTORS.md覆盖多账号/授权/状态/项目启用/重连/断开/能力缺口与验收。通用TG账号管理仍未实现；Buddy已在原生work-codeanywhere单项目真实接通邮件/Drive只读，EI FileLink Live另已双端登录，不把示意菜单当交付。
9. 🟢 **跨Session MCP与TG管理**：79caef4已上线；原生/CLI可信来源、稳定Thread目标、跨代队列、幂等投递、关联答复、Markdown快照；/manage或/start按对象导航、回执、暂停/续接向导。真实两项目/Yard模型、Codex CLI双向矩阵、附件和热加载均通过；585全量+原生插件JS通过。没有向现有业务会话投递测试。

### 本次最终只读核验

2026-12-17 🟢 本轮完整流水已迁decisions/archive.md，当前PROGRESS精简为活状态；稳定交付wiki/v2-management-delivery-20261217.md与产品handoffs/guardian-v2-management-20261217/DELIVERY.md已补齐，修正memory文档的发布时态。

2026-12-17 🟢 四个核心服务active，Runtime/Guardian health=ok；原生code-anywhere-v2插件active、openai22项，待轮换0，m4签名在线，17个tmux pane；GitHub agent:todo为空。证据私有state/native-collaboration-20261217/final-readonly-result.json。

发布记录deployment-result.json确认只重启Runtime/Guardian，原生插件热激活；原生/Gateway PID及全部Agent pane保持，既有provider目录/插件状态和m4 grants保持；telegram-result.json确认真实/manage与/memory面板回传，发现13 CLI+4原生目标。

### 接下来与边界

- 本轮新增交付：可信设备Full、双端执行范围、原有MCP热重载和每轮当前模式提示；m4已启用并验证NAS只读连接。可在/nodes→m4→执行权限切回隔离，正在执行的Full命令会停止；用户原业务不自动重发。

- 最终交付清单与精简交接已在产品handoffs/guardian-v2-management-20261217/随a31c9b6提交推送；文档diff检查通过，本轮未重跑已通过的585项代码测试、未再次部署。手机待验按上述项目分别保留，收到反馈再核对。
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

- 2026-12-17：用户获知OpenCode内置browser后要求先停止继续改动；此前服务器适配已上线，暂保留现状，不自行回滚或继续排障。

- 2026-12-17：用户明确默认授权本次部署的OpenCode所有现有/以后项目请求Google Docs，复用Buddy已有只读Token，无需逐项目再次询问；其他独立CLI不在此次范围。

- 2026-12-17：个人Connector优先统一放Buddy管理，Code Anywhere消费其MCP；先满足查看邮件/Google Drive。已有有效Google授权复用，对外Token仍需单独安全配置；不把SPACE/Confluence或所有设备CLI说成已接通。
- 2026-12-16：先做节点，再基于完整实施优化memory；节点支持列表状态→详情维护→在节点建项目，全新设备逐步接入；此前“先别动手”边界已由实施指令解除。
- 2026-12-16：现有Mac显示名m4，保留work-mac技术身份与grant；远端离线仍可聊天，文件工具明确离线，不回落服务器执行。
- 2026-12-16：优先参考BotFather在TG内闭环，暂不额外建设独立Web管理控制台；Connector先整理个人多服务方案。
- 2026-12-16/17：记全待办，逐项完善验证；过午夜继续，不以单元测试冒充用户手机/真实设备完成。
- 全局新Session默认工具自动确认；Node执行模式独立。2026-12-17用户明确批准m4可信设备Full，按登录账号文件/命令权限运行；其他设备不自动改，服务器回落deny和项目禁用/能力禁用仍保留。
- 一个长期Thread一个TG Topic；轮换后自动接新代，Web/TUI打开live新Session，旧代archived且指向最新；非原生硬输入锁。

## 🗂 稳定资产

- 产品docs/NATIVE-COLLABORATION.md、PROJECT-MEMORY.md、NODE-AGENT.md、V2-PERSONAL-CONNECTORS.md、V2-TELEGRAM-MANAGEMENT.md。
- 原生内网入口与公网入口、凭据私有路径、misc Node现状：wiki/platform-handoff.md及完整归档；不要打印原始配置、token或能力链接。
- 节点复盘/截图事实：wiki/node-management-retrospective-20261216.md、wiki/node-management-restate-20261216.md。
- 原生直连/长期Thread与恢复：wiki/native-direct-thread-lifecycle-20261216.md。
