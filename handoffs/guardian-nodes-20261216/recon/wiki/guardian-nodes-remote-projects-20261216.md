# Guardian 节点注册与远程项目向导（2026-12-16交付）

## 用户目标与已交付入口

用户要求设备正式注册、明确名字及配置，并把注册和服务器/远程项目创建统一放Guardian；Node离线仍能普通聊天，文件读写/命令明确失败，不准改用服务器目录。

- Guardian `/nodes`：节点清单、检查连接、配置已有设备、注册远程节点、新建项目按钮。
- 注册流程：固定名字→已有SSH连接名→默认远程工作区（可输入绝对目录）→只读检查→展示真实设备身份/主机/系统/解析后的目录→确认注册→安装并探测Node Agent。后台执行，Guardian仍可交谈。
- Guardian `/new`：服务器或已注册Node→项目名→真实目标目录/授权范围确认→创建并打开；`/new 名字`保留位置选择和最终确认。
- 默认服务器根目录仍为`~/workspace`；远程项目使用该Node注册时确认的工作区（默认远端`~/workspace`）。
- 原生WebUI、官方二进制及网关职责未在本功能中扩展。管理交互和SSH编排位于Guardian。

## 设备与项目授权分开

`~/.config/code-anywhere/node-registry.json`保存设备ID、名字、身份摘要、SSH连接、工作区和服务版本。字段由实际检查生成，不能仅手写registered=true来完成注册。文件owner-only，设备元数据不含项目签名密钥。

每项目每Node的Project Grant仍单独存于`~/.config/code-anywhere/nodes/`和远端`~/.config/code-anywhere/node-agent.json`，签名密钥不进聊天/日志/Git。项目授权仅为该目录，注册工作区本身不构成模型可用的文件授权。旧grant发现后标待完善注册，绝不默默扩到父目录。

SSH复用既有授权和反向隧道，强制BatchMode与StrictHostKeyChecking，用户需要先有可用的SSH连接和已验证主机密钥；不在聊天收密码/私钥。设备身份或已有node_id不同拒绝替换；有运行中任务时拒绝重启Agent。macOS使用原有launchd，Linux要求可用的持久user systemd，当前仅提供文件操作；不退回无沙箱命令。

## 创建、重试与离线行为

远端受控bootstrap只执行检查、注册、创建项目等有限动作。新目录原子no-replace创建，已有目录不覆盖，初始化AGENTS/recon并以operation marker复用。确认目录冲突后可改名；发送后结果未知则只重试同一幂等流程。远程就绪回执先保存，再建立服务器连接目录，避免后续失败重新造目录/授权。

服务器远程项目目录只有AGENTS/MCP配置，不创建第二份recon。Thread brain指向真实Node配置和远端recon。原生服务器read/write/edit/glob/grep/shell/execute/subagent等工具默认deny，Node MCP在其项目grant内allow。

- 普通聊天继续使用已有Thread上下文，不依赖远程文件当前可用。
- 读操作/写前node.info探测失败，明确报告命名节点离线，无法远程访问。
- 写入/命令发送后丢失响应，报告结果待确认，不自动重放；恢复后读回或查询既有job。
- 临时错误可在向导恢复后继续，SQLite保留步骤和actor；同一用户的Node/项目向导互不抢输入，重复按钮不长时间阻塞Worker。
- 私聊Topic回复显式传message_thread_id，过期callback answer不阻止已授权操作；确认按钮只接受原用户和原Topic。

## 现有work-mac

当前设备ID`work-mac`、项目grant`mac-misc`保留；本轮未在Mac安装/重启服务、未改secret/roots/capabilities或SSH命令。Node目前仍不可达，`/nodes`会显示已有项目关联、待完善注册；确认未来工作区后才用于新远程项目。旧Agent检查走已有签名node.info，不强迫升级/重新注册来查看状态。

misc服务器端MCP代理已发布新版本并通过原生API按项目热更新；追加普通聊天/离线/不回落服务器规则及服务器工具deny。原生、Runtime、Thread和Telegram Gateway进程保持，只有Guardian重启加载向导，Guardian终端pane/PID保持。

## 验收与发布

行为版本`788d53f`，最终完整回归489项通过。

1. 独立SSH测试环境：loopback/key-only/固定已验证主机密钥，实际注册、Linux user service启动、Unix socket健康探测、签名项目读写、越权拒绝、幂等重试通过。测试使用独立HOME和注册表，不冒充真实Mac在线验证。
2. 独立PTB应用经实际Telegram Gateway验证渲染按钮和处理链：命名、SSH、工作区、具体身份预览、确认、注册完成；/new选择Node、确认、创建、模型就绪、Thread与Topic通过。
3. 实际OpenCode模型通过Node工具写入远端文件并读回。停止Node Agent后，普通聊天仍回复；模型明确报告远程文件离线；写前探测阻止发送，未落替代文件。测试项目已归档。
4. 生产Guardian `/nodes`通过Worker IPC真实投递，重复update去重。内外网/管理health正常，原有10+1终端恢复。
5. 临时SSH监听19460、配置块和测试Node user service已清理，生产注册表未混入测试设备。

持久证据：`~/.local/state/code-anywhere/node-wizard-rollout-20261216/` 内 deployment-result、backend-result、ui-result、final-result与受保护的原配置/状态备份。备份含项目密钥，不进Git、不整份打印。实现代码在`src/guardian/node_wizard.py`、`project_wizard.py`与`src/node_agent/{registry,provision,bootstrap,proxy}.py`；使用说明`docs/NODE-AGENT.md`。

## 同期线上故障及架构沟通

`f937617`修原生Web无标题New session被网关误报失败：467项回归及真实点击新建→首条消息→模型回复通过。原生已创建会话不得因附加纳管失败被报创建失败，后续详情读取可重试纳管；用户先前空会话保留。

用户询问Full access/Auto：当前原生2.5.1提供项目设置Auto-accept permissions（默认/On/Off），会话快捷键mod+shift+a；TG /permissions仍有full/workspace/read-only。未替用户切换浏览器偏好，Node目录授权独立约束。

用户质疑Thread网关：已说明这是我方新增的非官方HTTP/SSE适配，未改前端并不等于未干预原生通信；本次创建故障属于我方兼容bug和验收遗漏。设备注册/项目管理不需要这层协议代理。若坚持后台换Session但Web/TUI同入口，需要某种身份映射；若接受live/archived手动切换可恢复原生直连。用户尚未决定移除网关，未擅自停用或扩大其职责。
