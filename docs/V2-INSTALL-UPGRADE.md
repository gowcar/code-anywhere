# Code Anywhere V2 安装与升级

## 交给安装 Agent

负责安装的 Agent 在**目标机器**按顺序执行下面的步骤。先确认机器角色及是否已有安装，再核对 [GitHub 当前发布版](https://github.com/gowcar/code-anywhere/releases/latest)。目标机有 `gh` 时可用 `gh release view --repo gowcar/code-anywhere --json tagName,publishedAt` 查询。

先查 `uname -s`、`uname -m`、`command -v git curl ca`。如已有 `ca`，用 `ca status` 找到安装目录并检查服务和 Git 状态。目标机环境自行检查，只请用户完成 BotFather、模型登录、设备配对等需要本人操作的步骤。最后回报机器角色、标签和提交号、服务状态，以及实际验证过的 Telegram 或节点步骤。

## 1. 确认目标机器

| 角色 | 前置条件与安装路径 |
| --- | --- |
| Linux V2 服务器 | 使用要运行服务的普通账号。需要可用的 systemd 用户会话，运行 `systemctl --user show-environment >/dev/null` 验证。Gateway、Runtime 和 Guardian 是三个用户服务。OpenCode Web 可另行启用。 |
| macOS 本机 CLI 桥接 | 使用已登录 macOS 桌面的账号。在该账号的 Terminal 中安装，launchd 会运行一个桥接服务。支持从 Telegram 操作本机 Codex、Claude Code。 |
| macOS 或 Linux 远程节点 | 如果已有 V2 服务器，只需从它的 Guardian 发 `/nodes` → **注册新节点**。按向导确认设备身份、验证 SSH 指纹并完成安装，见 [Node Agent](NODE-AGENT.md#guardian-registration-and-project-creation)。 |
| 已有 Code Anywhere 安装 | 用原账号进入原安装目录，按[升级与迁移](#升级与迁移)处理。 |

服务器和 macOS 桥接都需要 `git`、`curl`，并能访问 GitHub、Telegram 和所选模型服务。缺少 Git 的 Mac 可在终端运行 `xcode-select --install`。安装器会检查 Python 3.10+、tmux、Node.js 和 CLI；安装系统依赖时，包管理器可能要求用户在目标机授权。以上路径原生运行，无需 Docker。

## 2. 安装与绑定

1. 在 [@BotFather](https://t.me/BotFather) 用 `/newbot` 新建 Bot，在 `/mybots` → Bot Settings → **Threaded Mode** 打开话题。为独立部署准备独立 Bot；同一个 Bot 同时只能由一套服务接收。
2. 在目标机的交互式终端运行下面的命令。默认目录已存在时，先检查它是否属于已有部署。此例固定 `v2.0.0`，需要其他发布版时使用 GitHub 显示的标签。

```bash
git clone --branch v2.0.0 https://github.com/gowcar/code-anywhere.git "$HOME/workspace/code-anywhere"
cd "$HOME/workspace/code-anywhere"
git rev-parse --short HEAD

setup_steps=deps,python,config,tools,auth,telegram,hooks,mcp,rules,service,verify
./setup --only "$setup_steps"
```

3. 按提示完成所选模型的登录。要用 Linux 上的 Guardian 对话，也要完成 Codex 登录或配置其模型提供商。Bot Token 由用户直接输入终端，使用 API Key 时也在本机输入。基础配置保存在 `~/.config/code-anywhere/config.env`，文件权限为 `600`。安装器等待 Telegram 绑定时，用户在新 Bot 私聊发送 `hello`。如刚建 Bot，先点 **Start**。
4. 执行[验收](#3-验收)。失败时可补齐缺项再重复相同的 `./setup --only ...`。新装时浏览器、issue 接入和双模型探测可按需启用。安装器的各步骤见[安装器参考](PROVISIONING.md)。

如明确要跟随开发分支，在同一位置用 `git clone https://github.com/gowcar/code-anywhere.git "$HOME/workspace/code-anywhere"`，然后继续相同的安装步骤。仓库里的 `install.sh` 也会克隆默认分支或快进更新现有分支。

## 3. 验收

在安装目录运行：

```bash
export PATH="$HOME/.local/bin:$PATH"
ca status
./setup --check --only deps,python,config,tools,auth,telegram,hooks,mcp,rules,service,verify
```

单引擎安装可能会提示另一 CLI 尚未登录。以已选引擎的真实回复及其服务状态作为验收结果，并记录该提示。若只缺 CLI 登录，按提示使用 `codex login` 或 `claude auth login`，然后以同一服务账号重跑检查。已选引擎的登录错误需解决。安装日志位于检出目录的 `logs/setup.log`。

**Linux** 应显示三个 `active`，Runtime 和 Guardian 两个本地 API 应返回健康响应。

```bash
systemctl --user is-active code-anywhere-{telegram-gateway,runtime,guardian}
curl -fsS http://127.0.0.1:5000/health
curl -fsS http://127.0.0.1:5001/health
```

**macOS** 应有正在运行的 LaunchAgent，桥接 API 应返回健康响应。

```bash
launchctl print "gui/$(id -u)/com.code-anywhere"
curl -fsS http://127.0.0.1:5000/health
```

如果设置了 `BOT_PORT` 或 `GUARDIAN_PORT`，用实际端口。Guardian 的默认端口是 Runtime 端口加一。Linux 上若服务需要注销后仍运行，检查 `loginctl show-user "$(id -un)" -p Linger` 为 `Linger=yes`。

**Telegram 实测**。在 Bot 私聊发 `/new ca-smoke codex`，用 Claude Code 时发 `/new ca-smoke claude`。打开新话题，发送「只回复 OK」，等待实际回复，再用 `/screen` 核对是该项目的终端。Linux V2 还应出现独立 Guardian 话题。只有完成这一步才算验证了模型和 Telegram 的双向链路。

**远程设备实测**。仅安装 Node Agent 时，在 V2 服务器运行 `ca nodes <设备名或 ID>` 查询实时连接，并在 Guardian 核对设备与项目权限。若已有项目文件权限，可以读取一个用户同意的测试文件验证文件链路。节点登记、连通和执行授权分别记录。

## 升级与迁移

升级前用原账号在检出目录执行 `git status --short --branch`、`git rev-parse --short HEAD` 和 `ca status`。如有本地改动，先确认其来源。备份本机配置、项目的 `recon/`、CLI 会话数据，以及安装目录和 `~/.local/state/code-anywhere/` 中的绑定与队列。仍在运行的 SQLite 数据库用在线备份；覆盖式恢复前先停止对应服务。

- **跟踪分支的实例**用 `ca upgrade` 快进更新。此前使用部分安装步骤的实例，将同一组 `--only …` 传给 `ca upgrade`。没有 `ca` 时，进入原检出目录执行 `git pull --ff-only`，再重跑原安装步骤。
- **固定标签的实例**用 `git fetch --tags origin` 获取发布标签，再用 `git switch --detach <发布标签>` 切到确认过的版本，重跑原安装步骤。若决定改为跟随 `main`，先 `git fetch origin`，再 `git switch main`，后续用 `ca upgrade`。
- **更换主机**时，新实例用新 Bot，或在启用原 Token 前停止旧 Gateway（macOS 停止旧 LaunchAgent）。项目文件、话题绑定和会话数据需要分别迁移。切换后核对旧话题是否仍指向正确的目录，再发送测试消息。

更新后按对应平台的健康检查和实际对话验收。OpenCode 服务的引擎版本和数据目录独立维护。只安装 Node Agent 的设备按 Guardian `/nodes` 和 [Node Agent 手册](NODE-AGENT.md)更新。

## 启用 OpenCode Web/CLI 与 Telegram

以下使用一台已通过上面健康检查的 Linux 服务器，OpenCode v2.5.1 官方 Linux x64 或 arm64 构建，以及你有权使用的 OpenAI Responses 兼容端点。初次启用时，为新建的话题选择专用项目根目录，Runtime 会发现该目录下已经有用户消息的原生会话。

```bash
# 在 Code Anywhere 检出根目录运行。用你自己的服务地址和模型 ID。
read -rsp 'OpenCode provider API key: ' CA_MODEL_API_KEY; printf '\n'
export CA_MODEL_API_KEY
.venv/bin/python scripts/setup-opencode.py \
  --workspace "$HOME/ca-projects/hello" \
  --base-url https://provider.example/v1 --model YOUR_MODEL_ID \
  --api-key-env CA_MODEL_API_KEY --start
unset CA_MODEL_API_KEY

# 先只读检查原生 API，然后写入本机配置，只重启 Runtime Worker。
.venv/bin/python scripts/setup-opencode-bridge.py --workspace-root "$HOME/ca-projects" --check
.venv/bin/python scripts/setup-opencode-bridge.py --workspace-root "$HOME/ca-projects" --restart
```

安装器会生成本机 OpenCode 登录密码和独立数据目录。默认的 `127.0.0.1:4096` 可以通过 SSH 转发访问。在电脑上建立 `ssh -N -L 4096:127.0.0.1:4096 USER@HOST` 后打开 `http://127.0.0.1:4096`。在 WebUI 选择密码登录，使用 OpenCode 根目录 `~/.local/share/code-anywhere/opencode/work/password` 中的密码。模型 API Key 用于推理，Web 登录使用前述服务器密码。也可配置自己的 HTTPS 入口，并在桥接配置时传 `--public-url`。

在 Guardian 发 `/new` 创建一个测试项目，或者用原生 WebUI 在该根目录的子目录创建会话并发送一句话。确认对应 Telegram 话题出现，收到回复，在原生 WebUI 也看得到同一次对话。已有自定义 Runtime drop-in 时，继续使用那份配置并按 [Thread 部署说明](THREAD-LIFECYCLE.md#deployment-and-compatibility) 核对路径。

安装原生跨会话、记忆和浏览器插件时，可用仓库中的 `scripts/install-native-session-tools.py`，说明见 [原生协作](NATIVE-COLLABORATION.md)。`--key-file` 使用 Runtime 所用的 `native-adapter.key`。个人服务的账号和授权需在目标节点单独配置。

### 可选 WebUI 补丁构建

Code Anywhere v2.0.0 的 GitHub Release 包含 Linux x64 的 OpenCode `2.5.1-ca.2`，内置项目发现、模型列表和新会话默认模型两张 WebUI 补丁。可用 `gh` 下载，或从 Release 页面把以下两个文件下载到同一目录。

```bash
release_dir="$HOME/.local/share/code-anywhere/releases/v2.0.0"
mkdir -p "$release_dir"
gh release download v2.0.0 --repo gowcar/code-anywhere --dir "$release_dir" \
  --pattern SHA256SUMS --pattern opencode-2.5.1-ca.2-linux-x64.tar.gz
(cd "$release_dir" && sha256sum -c SHA256SUMS && tar -xzf opencode-2.5.1-ca.2-linux-x64.tar.gz)
```

在上节 `setup-opencode.py` 命令中加入 `--binary "$release_dir/opencode-2.5.1-ca.2-linux-x64/opencode"`。需要在其他架构重建补丁版时，见 [WebUI 补丁](OPENCODE-WEB-PATCHES.md)。

## 检查与回退

- Telegram 返回 `409` 时，检查同一个 Bot 是否已被其他机器、实例或程序接收。独立部署用新 Bot；迁移时确认原接收端已停止，再重跑 `./setup --only telegram,service,verify`。
- Linux 上 `systemctl --user` 无法连接时，先用运行服务的普通账号建立有效的用户会话。macOS 上 `launchctl` 找不到 `gui/<UID>` 时，从已登录桌面的账号终端重跑 `./setup --only service,verify`。
- `ca logs` 查看 Gateway、Runtime 和 Guardian；`journalctl --user -u code-anywhere-opencode-work` 查看独立 OpenCode 服务。先区分 Telegram 鉴权、模型凭据、原生服务和节点配对的问题。
- 若需要撤销这次 OpenCode 桥接，可备份并移走本手册写入的 `code-anywhere-runtime.service.d/45-open-code-v2.conf`，再执行 `systemctl --user daemon-reload` 和 `systemctl --user restart code-anywhere-runtime`。该操作停用 Runtime 的 OpenCode 接入。
- 若要回到旧 Code Anywhere 版本，在维护窗口停止相应服务，检出升级前的提交并使用该版本安装器恢复服务定义。保留当前私有状态和会话数据。此前版本可能不认识新版数据格式，恢复旧备份前先保留本轮新增数据。

GitHub 发布的是源码、模板、补丁和列出的构建产物。Token、模型凭据、SSH 密钥、节点配对状态、会话数据库、日志、截图及项目文件都应保存在各自节点的私有目录里。
