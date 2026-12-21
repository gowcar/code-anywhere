# 原生 OpenCode 浏览器工具

`code-anywhere-v2` 引擎插件向平台管理的根 Thread 提供44个带 `ca_browser_*` 前缀的官方 Playwright MCP 浏览器工具，以及 `ca_browser_request_help`、`ca_browser_help_status`、`ca_browser_resource_check`。参考 Buddy 的有头 Chromium、持久登录身份和同实例人工接管设计，实际复用本机 Code Anywhere 浏览器池；不连接或复制 Buddy 云端浏览器的 profile。

## 使用

对确实需要真实网页交互的任务，直接要求 Agent 在浏览器操作。普通查询、文档读取和截图查看仍优先 API、CLI、抓取或本地文件；Google Docs 继续走 Buddy Connector，不因安装浏览器改用网页登录。

需要资源检查时用 `ca_browser_resource_check`，在部署服务器执行浏览器池自己的固定槽位与内存保护检查；远端Node项目无需服务器Shell权限。Chrome冷启动最多等待60秒，同槽位并发初始化串行；只握手未建立WebSocket的客户端也会归还租用。

2026-12-21 起优先遵守单一渠道闭环：WebUI 任务先使用同渠道安全登录或接管入口；普通登录不自动转 TG。只有必要 MFA/独立设备批准或当前渠道缺少必需安全能力，说明原因并按用户选择后，才跨渠道。`ca_browser_request_help` 目前只提供 TG 接管，不能伪称是已有 WebUI 接管入口；任务原本在 TG 或用户选择此必要方式时，Agent 才先打开相应页面再调用它。该 Thread 的 Telegram Topic 会出现浏览器接管按钮，用户操作同一实例；期间工具操作被阻断。用户完成后通知通过稳定 Thread 队列送到当前代，不会发给同目录的另一个 CLI。然后用 `ca_browser_help_status` 查询并取新快照继续。没有绑定 Topic 时明确返回不可用。

截图以原生图片内容返回，支持快照、点击、输入、标签页等。不要退出账号、清除登录资料或关闭共享浏览器；仅关闭自己不再使用的标签。`ca_browser_close` 不暴露给原生工具。

这组工具独立于 OpenCode 的桌面 `browser.*` 命名空间。直接复用 `browser_navigate` 等名称会被内置插件覆盖为仅桌面可用的工具，因此服务器工具统一使用 `ca_` 前缀。

## 身份与生命周期

引擎签名真实 Session/message/call/tool 上下文；Runtime 回读确认这一次工具正在执行，且来源是平台管理根 Thread 的当前代。模型不能传入另一个 Thread 作为浏览器 owner。

每个稳定 Thread 懒启动一个官方 MCP stdio 客户端，首次实际操作才租浏览器槽位；同项目不同 Thread 独立，轮换后复用原租用。空闲10分钟关闭客户端，连接断开后沿用浏览器池的归还宽限期；池满时明确等待，不另起无限浏览器。超时或断连不自动重放可能已经提交的动作。

所有项目仍共用同一登录身份，既有 Cookie/localStorage 同步方式保持；槽位与标签操作独占不等于账号或系统进程隔离。浏览器运行在部署服务器；远端 Node 项目也可用此浏览器，远端文件和Shell权限仍由Node原规则决定。

## 安装与维护

沿用 `scripts/install-native-session-tools.py` 安装原生引擎适配器。浏览器依赖用 `./setup --only browser` 安装或修复；本次工具目录取自已安装的 `@playwright/mcp 0.0.83`，caps 为 vision,pdf,devtools，目录记录在插件 `browser-tools.json`。Runtime 调用前还核对实际安装工具是否存在。

新增代码在Runtime加载，原生插件可通过配置事件热加载；Guardian无需依赖或启动浏览器。普通聊天、协作和项目记忆不因浏览器尚未启动而阻塞。停止Runtime时回收其MCP客户端，槽位Chromium仍遵循原浏览器池生命周期。

定向测试覆盖来源防冒名、同目录Thread分离、跨代复用、接管暂停、回调归属、状态JSON与不确定动作不重放；原生插件测试覆盖真实执行签名和截图内容转换。实际网页交互、原生模型和手机接管效果分别记录，不能用工具注册出现代替真实验收。
