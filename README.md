# Code Anywhere V2

**用 Telegram 管理服务器上的 Codex、Claude Code 和 OpenCode 会话。**

Telegram 私聊的每个项目话题连接一段会话。Codex 和 Claude Code 复用服务器上已有的 tmux 终端。启用 OpenCode 后，同一原生会话也可从 WebUI 或 OpenCode CLI 打开。Guardian 是独立的管理话题，可以创建项目、连接节点和管理权限。

**已有节点升级**用 `ca upgrade`。**新节点安装**可以从下面的快速开始入手。OpenCode Web、远程 Node Agent 的部署和回滚步骤见 [V2 安装与升级](docs/V2-INSTALL-UPGRADE.md)。GitHub Releases 提供固定版本及可用的构建产物。

```mermaid
flowchart LR
    phone["📱 Telegram 私聊<br/>Thread = 项目"] <-->|Bot API| gateway["Telegram Gateway<br/>唯一持有 Bot Token"]
    gateway <--> guardian["Guardian Worker<br/>独立管理面"]
    gateway <--> runtime["Runtime Worker<br/>普通项目"]
    runtime <-->|tmux 注入 / 读取会话日志| cli1["Claude Code<br/>项目 A"]
    runtime <--> cli2["Codex<br/>项目 B"]
    runtime <-->|原生 API / SSE| native["OpenCode<br/>WebUI / CLI"]
    guardian <--> cli3["Codex<br/>Guardian"]
    laptop["💻 电脑终端<br/>tmux attach"] <--> cli1
```

## 快速开始（5 步）

**1. 准备好这些**
- 一台启用 systemd 用户服务的 Linux 主机，作为完整 V2 的服务器。Mac 可运行单进程 CLI 桥接，也可作为 Linux 服务器的远程 Node。
- Telegram 账号和所选模型的凭据。Guardian 使用 Codex CLI。OpenCode 有独立的模型配置。

**2. 建一个新 bot**：Telegram 找 [@BotFather](https://t.me/BotFather) → `/newbot` → 记下 token。再发 `/mybots` → 选这个 bot → Bot Settings → **Threaded Mode** → 打开。
> 一个 bot 同一时间只能被一台机器接收，新机器请用新 bot。

**3. 安装 Telegram 桥接**
```sh
curl -fsSL https://raw.githubusercontent.com/gowcar/code-anywhere/main/install.sh | bash
```
按安装提示在服务器终端配置 Bot Token，在 Bot 私聊里发送一条消息完成账号绑定，并完成所选 CLI 的登录。以后可重复执行 `./setup` 补齐依赖。使用 `./setup --check` 自检。

装好以后用 `ca` 命令管理（不用再记 curl 那一行）：

| 命令 | 作用 |
|---|---|
| `ca upgrade` | 升级到最新版（拉代码、补装缺的、自动重启服务） |
| `ca status` | 版本、服务是否在跑、接管了几个会话 |
| `ca doctor` | 全面体检，并让 Claude / Codex 各真的回答一句 |
| `ca config` | 修改配置文件（`ca config show` 只看状态） |
| `ca logs` / `ca restart` / `ca uninstall` | 看日志 / 重启服务 / 卸载 |

所有密钥和设置（bot token、Claude / Codex 的 key 或自建网关地址、端口……）都在一个文件里：`~/.config/code-anywhere/config.env`，用 `ca config` 修改，保存后自动检查并重启服务生效。

卸载（装了一半也能清理干净；只删 code-anywhere 自己装的东西，你的其他配置不动）：
```sh
curl -fsSL https://raw.githubusercontent.com/gowcar/code-anywhere/main/install.sh | bash -s -- --uninstall
```

**4. 开始用**：Linux 部署会建立 **Guardian**、**code-anywhere** 和 **issue-desk**。普通话题里的 `/new 项目名 codex` 创建 CLI 项目。启用 OpenCode 后，进入 Guardian 发送 `/new` 可使用 OpenCode 项目向导。

**5. 按需接入 OpenCode 和远程设备**。在 Linux 上完成 [OpenCode 安装与桥接](docs/V2-INSTALL-UPGRADE.md#启用-opencode-webcli-与-telegram) 后，可通过 Guardian 的 `/nodes` 注册其他电脑。需要 GitHub/GitLab 反馈流或远程浏览器时，进入对应话题配置。

它会问你需要的东西，然后帮你配好。

**复用设计系统**：V2 可在 Web、TUI、Telegram 发现已登记的 **EI 设计系统**及其知识库权威入口。Digital Buddy 是使用方，其产品素材单列为应用实例。对话中可说“请按 EI 设计系统设计这个页面”；可用资源通过 `ca design list` 查询，接入方式见[设计系统资源](docs/DESIGN-SYSTEMS.md)。

## 日常怎么用

**开始一个项目**：在私聊里发 `/new 项目名`（默认 Claude，`/new 项目名 codex` 用 Codex），立刻出现同名 Thread，进去直接说话。已有的目录也可以：在服务器上进入目录运行一次 `claude` 或 `codex` 说句话，5 分钟内自动出现话题。

**在话题里**：

| 你做的事 | 效果 |
|---|---|
| 直接发文字 | 送进该项目的 CLI 会话，回复实时推回来 |
| 发截图、文件 | 存到项目的 `.attachments/`，CLI 直接能看 |
| 发视频 | 只保存到 `.attachments/videos/`（上限 20MB），不发给模型，回复保存路径 |
| Claude 要执行需审批的操作 | 话题里弹出审批按钮，点一下允许 / 拒绝 |
| CLI 向你提问（单选、多选、表单） | 以 TG 按钮菜单呈现，点选即可 |
| CLI 生成或查看了图片 | 自动上传到话题 |

**命令**：

| 命令 | 作用 |
|---|---|
| `/new 名字` | 在服务器上建项目目录 + 话题并启动 CLI，全程不用登录服务器 |
| `/screen` | 当前项目终端的截图（保留排版和颜色） |
| `/vnc` | 打开共享浏览器的画面：看 Agent 在浏览器里干什么，或提前登录网站（所有项目共用登录状态） |
| `/abort` | 中断正在跑的回合，并丢弃已发出但还没处理的排队消息（会把丢弃的原文回给你） |
| `/model` | 查看当前模型；`/model list` 列出全部；`/model claude sonnet high full` 一句切换引擎、模型、effort、权限，历史不丢 |
| `/permissions` | Codex 权限：`full` / `workspace` / `read-only` |
| `/status` | 所有会话的活动状态（进行中、空闲、失败） |
| `/issues` | issue（GitHub / GitLab）按状态汇总，待验证的附验证方法；每条带按钮：✅ 通过 / ↩️ 不通过 / 🗑 放弃（见下文） |
| `/projects` `/sessions` | 项目列表、历史会话 |
| `/trust` `/whoami` | 项目信任开关、你的 TG ID |

**在电脑上**：`t` 打开 tmux 会话选择器，进入任意项目的会话，和手机上看到的是同一个。

## 它为什么稳

作者日常重度使用了几个月，下面这些都是踩过坑后的设计：

- **管理面与项目运行时隔离**：Linux 上 Telegram Gateway、Guardian Worker、Runtime Worker 是三个进程；普通 Runtime 故障时 Guardian 仍可维护和恢复。
- **服务挂了会自己起来**：systemd / launchd 常驻，开机自启，异常退出后自动重启。
- **服务重启后接续工作**：本地保存会话绑定、转发断点和 OpenCode 输入队列。
- **只认真实的 CLI 会话**：按 tmux 进程和会话日志定位，不会把消息投错项目。
- **新目录首次启动不吞消息**：自动处理 Claude / Codex 的“信任此目录”确认框。
- **私聊快捷操作**：输入框下方有模型、看终端和中断。点模型打开 `/model`，点击中断只作用于当前话题。若客户端把这一排收起了，可点输入框旁的快捷键盘图标。
- **进度与告警**：CLI 状态卡原地更新，显示用时、用量和当前动作。OpenCode 私聊用临时预览展示工具活动和实际回复流。CLI 长时间无真实进展时会提醒。
- **失败看得见**：Codex 的模型限流、网关报错等失败会推到话题里，不会默默卡住。
- **防失忆**：每个项目自动维护 `recon/PROGRESS.md`，会话压缩或重开后先读它接续进度。

## 进阶

### 会话之间互相协作

内置 `local-sessions` MCP（Claude 和 Codex 都已注册），让一个项目的 Agent 能给另一个项目的 Agent 派活、查进度。约定：消息只写一句话，复杂内容放进 md 文件、消息里给路径。详见 [docs/session-mcp.md](docs/session-mcp.md)。

### 共享浏览器：Agent 用浏览器，需要登录时你在手机上接管

所有会话共用一个浏览器池（默认 2 个槽位，有界面，跑在虚拟屏幕里），通过 `browser` MCP 提供官方 Playwright MCP 的全部能力。每个会话第一次用浏览器时自动分到一个独占槽位，空闲 10 分钟自动归还；所有项目共用一个登录身份。

遇到登录、SSO、二次验证、验证码时，Agent 调用 `request_browser_help`，你在它的 Thread 里收到 **[🖥 打开浏览器] [✅ 我弄好了]**：点开就在手机上通过 noVNC 直接操作同一个浏览器，密码只由你自己输入，模型看不到。你也可以随时发 `/vnc` 打开画面。

远程画面默认经 **Cloudflare 免费临时隧道**送到手机（`https://….trycloudflare.com`，不用注册、不用配置），用完即关、地址作废，画面还有一次性密码。想走自己的隧道（中转机或公网地址），在 code-anywhere 的 Thread 里说一声即可（Agent 手册：`docs/REMOTE-VIEW-SETUP.md`）。目前只支持 Linux。

### 用 issue 管理反馈（GitHub / GitLab）

内置的 **issue-desk** Thread 专门收问题。第一次用前，在 code-anywhere 的 Thread 里说“配置 issue 流程”，它会问你用 GitHub 还是 GitLab、接哪些仓库，然后帮你配好：

```mermaid
flowchart LR
    you["你在 issue-desk 说<br/>“App 聊天界面滚动有问题”"] --> desk["issue-desk<br/>判断仓库、整理、附截图"]
    desk -->|gh / glab| gl[("issue<br/>agent:todo")]
    desk -->|一句话通知| dev["对应项目会话"]
    dev -->|修复、评论、验证方法| gl2[("agent:to-verify")]
    gl2 -->|/issues 查看| you2["你验证后在 issue-desk 说<br/>“#1 验证通过”→ 关闭"]
```

- issue-desk 维护一张**别名路由表**（“App”→ App 仓库，“服务端”→ 后端仓库……），想加仓库或改说法，在 code-anywhere 里说一声。
- 状态：`agent:todo` → `agent:doing` → `agent:to-verify` → 你验证后关闭；`agent:blocked` 表示需要你决定。
- 在 TG 发 `/issues` 就能处理：点 **✅ 通过** 直接关闭；点 **↩️ 不通过** 退回待处理，并可直接回复原因（会写进 issue、通知负责会话）；不想做了点 **🗑 放弃**（二次确认）。负责会话按项目的 git 远端自动找到。
- 截图会附到 issue 里（GitHub 存在仓库的 `issue-assets` 分支），同时在本机留原件，项目会话用 `issue-images <仓库> <编号>` 直接取。

## 常见问题

- **一个 bot 能给两台机器用吗？** 不能，同一时间只能被一台机器接收。换机器就新建 bot，或先停掉旧机器的服务。
- **服务怎么重启 / 看日志？** 用 `ca restart` / `ca logs`。Linux 三进程分别是 `code-anywhere-telegram-gateway`、`code-anywhere-runtime`、`code-anywhere-guardian`；不要用 `./code-anywhere.sh start`，会起第二个实例抢消息。
- **换了 Node 版本后 CLI 起不来？** 重跑 `./setup`，它会按新位置重写服务的 PATH。

## 开发

```sh
uv venv .venv
uv pip install --python .venv/bin/python -r requirements-mcp.txt
.venv/bin/python -m unittest discover -s tests -q
```

代码入口有 `src/telegram_gateway/`、`src/guardian/`、`src/runtime/`、`src/opencode/` 和 `src/node_agent/`。`provision/` 是安装和服务模板，`plugins/code-anywhere-v2/` 是 OpenCode 原生插件，`patches/opencode/` 包含可重建的 WebUI 补丁。
