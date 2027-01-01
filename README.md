<div align="center">
  <img src="assets/avatar.jpg" width="128" alt="Code Anywhere 标志">
  <h1>Code Anywhere</h1>
  <p><strong>在 Telegram 里继续电脑上的 AI 编程会话</strong></p>
  <p>把 Codex、Claude Code 和 OpenCode 接到项目话题。手机发任务，回到终端或 OpenCode Web 继续同一会话。</p>
  <p>
    <a href="docs/V2-INSTALL-UPGRADE.md">新机安装</a> ·
    <a href="docs/V2-INSTALL-UPGRADE.md#交给安装-agent">交给 Agent</a> ·
    <a href="https://github.com/gowcar/code-anywhere/releases/latest">GitHub Release</a> ·
    <a href="docs/NODE-AGENT.md">远程设备</a>
  </p>
</div>

## 选安装方式

| 你想做什么 | 这台机器怎么装 |
| --- | --- |
| 部署完整 V2，使用 Guardian、项目话题和可选 OpenCode Web | [Linux V2 服务器](docs/V2-INSTALL-UPGRADE.md#1-确认目标机器)。用 systemd 用户服务原生运行。 |
| 在 Mac 上用 Telegram 操作本机 Codex 或 Claude Code | [macOS 基础桥接](docs/V2-INSTALL-UPGRADE.md#1-确认目标机器)。用 macOS 的 launchd 运行，无需 Docker 或 Linux 虚拟机。 |
| 让已运行的 V2 服务器访问这台 Mac 或 Linux 的项目文件 | [远程 Node Agent](docs/NODE-AGENT.md#guardian-registration-and-project-creation)。在服务器的 Guardian 用 `/nodes` 配对，设备可只运行 Agent。 |
| 更新或迁移正在使用的实例 | [升级与迁移](docs/V2-INSTALL-UPGRADE.md#升级与迁移)。先确认安装目录、版本和 Bot 归属。 |

## 新机快速开始

1. 在 [@BotFather](https://t.me/BotFather) 用 `/newbot` 建一个新 Bot。在 `/mybots` → Bot Settings 启用 **Threaded Mode**。
2. 用目标机上实际运行服务的普通账号，在交互式终端安装。下面固定 Code Anywhere 的发布标签 `v2.0.0`。完整说明见[安装手册](docs/V2-INSTALL-UPGRADE.md#2-安装与绑定)。

```bash
git clone --branch v2.0.0 https://github.com/gowcar/code-anywhere.git "$HOME/workspace/code-anywhere"
cd "$HOME/workspace/code-anywhere"
./setup --only deps,python,config,tools,auth,telegram,hooks,mcp,rules,service,verify
```

3. 按提示完成模型登录，直接在目标机的终端输入 Bot Token。安装器等待绑定时，在新 Bot 的 Telegram 私聊发送 `hello`。
4. 运行 `~/.local/bin/ca status`。然后在 Bot 私聊发 `/new ca-smoke codex`（Claude Code 用 `/new ca-smoke claude`），进入该话题发一句测试消息，确认模型回复。已建过同名测试项目时，换一个名字。

> **复制给负责安装的 Agent**
>
> 请在目标机器阅读 https://github.com/gowcar/code-anywhere/blob/main/docs/V2-INSTALL-UPGRADE.md ，识别机器角色和已有安装，按手册安装 GitHub 当前发布版并验收。需要我用 BotFather 或登录时，告诉我下一步在目标机或 Telegram 上做什么。

## 从手机到项目会话

```mermaid
flowchart LR
    TG["Telegram 项目话题"] <-->|Bot API| G["Telegram Gateway"]
    G <--> M["Guardian · 项目与设备管理"]
    G <--> R["Runtime · 会话与消息"]
    R <-->|tmux| CLI["Codex / Claude Code"]
    R <-->|API / SSE| OC["OpenCode"]
    PC["电脑终端"] <--> CLI
    WEB["OpenCode Web / CLI"] <--> OC
```

上图展示 Linux V2 的分工。手机和电脑可进入同一个终端或 OpenCode 会话。

| 在项目话题里 | 可以做什么 |
| --- | --- |
| 发文字、图片和文件 | 向会话提交任务。附件保存在项目的 `.attachments/` 下。 |
| `/model`、`/screen`、`/abort` | 查看或调整模型、看终端、停止当前话题的运行。 |
| `/projects`、`/sessions` | 查项目和历史会话。 |
| `/permissions`、`/trust` | 调整支持的会话权限与项目信任设置。 |
| `/status`、`/delivery` | 查会话状态。回复某条用户消息发送 `/delivery` 可查该消息的投递回执。 |

电脑上可用 `t` 选择 tmux 会话。已有项目也可以先在目录里运行一次受支持的 CLI 并发一条消息，让桥接发现它。

## 常用命令

| 命令 | 用途 |
| --- | --- |
| `ca status` / `ca logs` | 看提交、服务状态和日志。 |
| `./setup --check` | 在安装目录自检。仅安装了部分步骤时，带上同一组 `--only`。 |
| `ca doctor` | 自检并实际调用模型，会产生少量模型费用。 |
| `ca config show` / `ca config` | 看配置状态，或在目标机编辑配置。 |
| `ca restart` | 重启当前安装的服务。 |
| `ca upgrade` | 快进更新当前跟踪分支并重新运行安装器。固定标签的安装按[升级说明](docs/V2-INSTALL-UPGRADE.md#升级与迁移)更新。 |

## 按需扩展

- [OpenCode Web 和 CLI](docs/V2-INSTALL-UPGRADE.md#启用-opencode-webcli-与-telegram)可和 Telegram 共用原生会话。
- [共享浏览器](docs/NATIVE-BROWSER.md)给 Agent 提供 Playwright 操作，Telegram 的 `/vnc` 可打开远程画面。Linux 使用虚拟屏，macOS 的基础配置使用系统屏幕共享。自定义连接见[远程查看](docs/REMOTE-VIEW-SETUP.md)。
- [远程 Node Agent](docs/NODE-AGENT.md)让项目访问配对设备。用 `ca nodes` 查看登记和当前连通状态。
- [跨会话协作](docs/session-mcp.md)与[项目记忆](docs/PROJECT-MEMORY.md)帮助多个 Agent 分工和接续。可通过 `ca design list` 查[已登记的设计资源](docs/DESIGN-SYSTEMS.md)。
- [issue 流程](docs/ISSUE-FLOW-SETUP.md)通过 `issue-desk` 收集 GitHub 或 GitLab 反馈，在 Telegram 用 `/issues` 查看验证结果。

## 开发

```bash
uv venv .venv
uv pip install --python .venv/bin/python -r requirements-mcp.txt
.venv/bin/python -m unittest discover -s tests -q
```

服务入口在 `src/telegram_gateway/`、`src/guardian/`、`src/runtime/`、`src/opencode/` 和 `src/node_agent/`。安装器与服务模板在 `provision/`，OpenCode 插件和 WebUI 补丁在 `plugins/code-anywhere-v2/` 与 `patches/opencode/`。
