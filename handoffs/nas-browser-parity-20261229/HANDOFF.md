# 开发机（原 NAS）共享浏览器实现交接

2026-12-29，用户要求开发机上的 Code Anywhere 按 Digital Buddy Agent 的体验实现，并明确选择 macOS 原生独立浏览器桌面和 noVNC。此前的 Linux 容器方案已被该决定替代。请在开发机的项目会话完成实现、实机验收和可回滚切换。

## NAS 现状

- 开发机为 Intel Mac，macOS 15.5。`db73e9d` 已把手机上过小的 CDP 单页接管回退到 noVNC。当前旧版 noVNC 转发 macOS 系统屏幕共享，显示整个桌面。
- 开发机分支 `feature/nas-browser-desktop-20261229` 的 `b887640` 已在实机验证创建和回收 1280×800 原生虚拟扩展屏。主屏保持 1440×900。后续需要验证虚拟屏定向捕获与手机输入，随后连接持久 Chrome、MCP 和 noVNC。原先的 Colima 测试容器与镜像已由开发机会话清理。
- 先从开发机的 `recon/PROGRESS.md` 核对正在进行的网页登录和浏览器租用。通过独立测试 profile 验证方案，在旧接管空闲时切换。旧入口及原有 profile 用于回滚。

## 复刻 Digital Buddy 的用户路径

1. 用 macOS 原生虚拟扩展屏承载有头 Chrome。Chrome 使用 owner-only 的持久 profile，首版可用一个持久槽位和独占操作租约，避免并行打开同一 profile。验证 Chrome 的新窗口与登录弹窗也出现在该专用屏，并验证进程停掉、重启及锁屏时的表现。
2. 官方 Playwright MCP 和手机 noVNC 要连到同一 Chrome。MCP 经受控 CDP 代理连原生浏览器。noVNC 看专用虚拟屏，输入范围随该显示屏，Agent 接回同一个标签页。CDP、原始 VNC 和控制接口保留在本机或私有传输，外部查看由现有鉴权或限时接管链接进入。
3. 手机沿用 noVNC 全尺寸缩放和键盘。启动、准备中、用户接管、Agent 正在操作和运行失败均有可见状态。打开或重连 viewer 只复用同一实例，同一槽位只跑一次启动。纯观看可与 Agent 操作并行；开始人工接管后暂停 Agent 写操作，完成或超时后只关闭临时接管并恢复正确的会话。查看与回调优先在任务发起渠道内完成。
4. viewer 断线、服务慢探测和换对话都保留标签页、登录 profile 和运行实例。修复由 owner 租约串行，先分步检查显示、Chrome、MCP 和页面；重试读取状态时须保留原 Chromium。确认进程和 profile 属主后才能回收对应资源。带可见失败原因，修复有冷却期，常规聊天不因浏览器挂了而阻塞。关闭或回收浏览器前保护原 profile；自动流程不清理、替换或迁出登录资料，也不重放可能已提交的浏览器操作。

## 可复用代码入口

- Code Anywhere 的 `src/browser_pool.py` 已有 Chrome 槽位、CDP 代理、租用和接管门禁。开发机 `src/native/mac_browser_display.m` 和 `scripts/build-mac-browser-display` 提供实测过的虚拟显示屏。复用 MCP、手机接管回调和状态接口，接入原生显示屏的启动、健康、停止与 VNC 目标。
- 上游 `scripts/browser-mcp`、`src/browser_mcp.py` 是官方 MCP 包装，`tests/test_browser_pool.py` 和 `tests/test_native_browser.py` 覆盖租用、断开回收、SSO 弹窗接管时的握手、超时和动作不重放。本侧以 `87b5c35` 定向运行这两组测试，共 29 项通过。`7e23a56` 可对照冷启动和资源检查；`docs/NATIVE-BROWSER.md` 可对照会话归属与接管协议。
- Digital Buddy 实现的对应关系是 `sandbox-browser-mcp.mjs` 管持久 Chromium 和进程恢复，`sandbox-browser-desktop.mjs` 管 Xvfb 显示与桌面输入，`agent-browser-service.mjs` 管 viewer 启动去重和帧复用，`agent-browser-rfb.mjs` 管认证后的 noVNC、准备画面与状态。NAS 可用同一机制自行实现，所需功能都可用 Code Anywhere 本仓与现有浏览器组件完成。

## 验收与回报

1. NAS Agent 打开隔离测试网页，手机 noVNC 看到同一标签页，并可在手机完成点击、滚动、输入和缩放。测试表单变化能被 Agent 在同一个标签页的快照读取。手机看的是浏览器专用桌面。
2. 模拟断网重开 viewer 三次，保留刚开的标签与测试站登录态。让一组 Agent 工具正在执行时打开第二个 viewer，确认没有二次启动、黑屏重连循环或夺取输入。显式接管后 Agent 暂停，归还后原会话继续。
3. 验证冷启动期间有进度提示，后端失败有准确状态，未经授权的查看、输入、CDP 访问会拒绝。仅用测试账号或测试站验收，用户自己的网页登录走同一个受控接管入口。
4. 回报原生后端、当前分支和提交、手机及 MCP 的验收结果、旧入口与 profile 的回滚方法。若虚拟屏捕获、输入或手机入口有阻塞，记录实测症状与待完成步骤。
