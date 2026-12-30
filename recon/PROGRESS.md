# PROGRESS — code-anywhere

## 📍 当前位置

- **2026-12-30 runner-coach 投递漏失与误报 🟡**：09:45:26 的“周卡持久化”消息由 bot 写入 `%177`，但当天 Codex rollout 中无对应 user 记录，确实漏投；09:47:33 的“继续继续”出现在新 rollout `01a2c49f` 的 user 记录，bot 却在 09:47:49 误报没收到。`src/tg_delivery.py` 私有 SQLite outbox、稳定消息标记、原生 user 日志跨 rollout 签收及补投已提交推送 `a9ca4a2`，313 项测试通过；原 bridge 已部署到 PID 19748，`/health` 正常。原消息 `tg:1706605082:5229` 已入队；实机发现空 Codex 输入框的分隔线被 `codex_input` 误当成人工草稿，导致补投暂缓，现修复并补回归；见 `docs/DELIVERY-RELIABILITY.md`。待重启并验收签收。
- **2026-12-30 Codex 自动追新 🟢**：`provision/codex_freshness.py` 已在开发机由 `com.code-anywhere.codex-freshness` 每六小时运行（launchd 已加载，首次退出码 0）；内置更新器把 CLI 0.172.0 升至 0.180.0，新模型逐个经 Yard 隔离实测后原子更新目录，原目录有备份。`/model` 目录函数已列出 `gpt-6.3-astra`、两个 6.2 模型与 persistent effort；状态见 `~/.local/share/code-anywhere/codex-freshness/status.json`，操作说明见 `docs/PROVISIONING.md`。相关 21 项测试通过；全量 306 项有两项既有 `test_agent_sessions` 失败（macOS `/var` 与 `/private/var` 路径及会话 ID），与本次修改无关。
- **2026-12-29 Telegram 投递误报 🟡**：12:10:33 用户消息“这都是咋了”已进入 Codex 当前 rollout，但 bot 在 12:10:48 报“会话没收到”；12:13:41 watcher 才从旧会话 `01a09fc5` 重绑到当前 `01a2bf58`。`src/backends.py:codex_transcript` 的旧日志绑定是首要线索；待修复、测试并确认回复转发时机。另 Claude 会话报组织禁用订阅访问，本机 bridge `/health` 为 200，属独立鉴权问题。
- **2026-12-28 Suunto 接入 🟢**：runner-coach 项目级 MCP 配置已提交到该仓库 `main`（`421da7a`，`.codex/config.toml`）；Codex OAuth 完成，`codex mcp list` 显示 `suunto` 为 `Auth=OAuth`。原 runner-coach Codex 会话在同一原生会话 ID 下重载，项目权限持久设为 `full`，模型和 Suunto 工具均已正常调用。接入过程要点：`codex mcp login --no-browser` 不监听回环端口，授权后的完整回调 URL 要粘回等待中的 CLI；回调页打不开不表示授权失败。
- **76 节课下发 🟡**：用户明确授权把现有 76 节课原样同步到 Suunto，已通知 runner-coach，不要再重复询问是否继续。Suunto MCP 当前可读账号、设备和现有计划；其写入工具仅见 Suunto Coach 模板的草案、确认和激活，不能直接导入任意自定义单课。runner-coach 正调查 TrainingPeaks 合作链路；已向用户发出共享浏览器登录/注册请求，**截至本次交接仍待用户操作**。项目会话同时准备 `.runtime/suunto-20270328/workouts.json` 的新导入资产：非周三公路课按 1 km Lap，周三场地课保持原结构；先校验并用一节测试课验证，再批量写入与全量回读。**尚未上传 76 节，不能宣称完成。**后续详情以 runner-coach 的 `recon/PROGRESS.md` 为准，不要在本会话重复导入。
- **权限与启动原因 🟢 / 系统修复 🟡**：`src/backends.py:codex_launch_args` 固定 `-a never`；已信任项目若无覆盖，`src/permissions.py:get_mode` 默认 `workspace-write`，所以受沙盒限制的 local-sessions/browser 调用不能临时审批。runner-coach 已设置项目级 `full`。手动重载该会话时首次漏传网关环境变量，出现 `Missing environment variable: ANTHROPIC_API_KEY`；随后用 `backends.launch_env_args('codex')` 补传并恢复同一会话，现已正常。系统默认权限是否调整尚未决定，不要静默把其他项目提权。
- **Mac 共享浏览器 🟡**：本机 noVNC 目前连接 macOS 系统屏幕共享端口 5900，因此显示整张桌面并要求系统登录。试做的 CDP 单页页面因手机画面过小被用户明确否定，已在 `db73e9d` 完整撤回。用户要求沿用 noVNC；若要只看浏览器，后续需评估独立虚拟显示屏与 VNC 后端，不要再临时自造接管页面。现有 Linux 方案见 `docs/BROWSER-POOL-FEASIBILITY-20261022.md`。
- **本机服务 🟡**：实际 bridge 跑在 `code-anywhere-daemon` tmux pane（上次为 `%191`），健康检查接管 14 个会话；launchd plist 存在但服务未加载，`ca restart` 会报找不到 `com.code-anywhere`。本轮曾在原 tmux pane 正常停旧、确认 5000 端口释放后 respawn；不要启动第二个 Bot。后续需修复 `ca restart` 与实际托管方式不一致、缺自动拉起的问题。
- **工作区**：任务开始前已有未跟踪 `.ap-browser-eval-test.json`，属既有残留，不要清理或混入提交。原 250 行 PROGRESS 已归档到本机 `recon/decisions/archive.md`；稳定历史按需查 `recon/wiki/`。

## 下一步

1. 等 TrainingPeaks 登录回执；runner-coach 负责确认写入链路、资产结构、测试课和 76 节全量回读。需要用户再次登录时只通过共享浏览器请求，不索取聊天中的密码或验证码。
2. 若 TrainingPeaks 无法承载现有课表，明确报告功能边界与可验证的替代路线，不用 Suunto Coach 模板冒充原课表。
3. Suunto 交付稳定后，修本机服务托管与权限提示；评估 noVNC 独立显示屏方案。其它历史线索按需查 `recon/wiki/windowserver-crash-timeline-20261218.md`、`recon/wiki/yard-session-incident-20261204.md`。

## 决策日志

- **2026-12-30** 用户要求开发机 Codex 与模型列表持续自动跟进；实现为六小时检查，网关实际验证通过的新模型才进入菜单，现有会话与默认模型不自动切换。
- **2026-12-28** 用户授权导入全部 76 节课；Suunto 官方 MCP 缺自定义导入工具时，允许继续调查 TrainingPeaks 路线，必要的第三方登录由用户本人在共享浏览器完成。
- **2026-12-28** 用户要求撤回临时 CDP 接管页，沿用 noVNC；浏览器单独画面须基于独立显示屏再设计。
