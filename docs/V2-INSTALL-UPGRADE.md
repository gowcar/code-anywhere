# Code Anywhere V2 安装与升级

## 选这台机器的角色

| 角色 | 安装路径 |
| --- | --- |
| Linux V2 服务器 | systemd 用户服务运行 Gateway、Runtime 和 Guardian。可选独立 OpenCode 服务。 |
| 已有 Linux 桥接 | 以原账号在原检出目录升级，复用 Bot、话题和会话日志。 |
| macOS CLI 桥接 | 基础安装使用 launchd 单进程。三进程管理面和本手册的 OpenCode 服务器安装器使用 Linux systemd。 |
| 远程 macOS 或 Linux 设备 | 从 V2 服务器的 Guardian `/nodes` 配对和更新 Node Agent。设备可只运行 Agent。 |

## 新服务器

1. 用要运行服务的普通账号登录目标机器，准备 `git`、`curl` 和 systemd 用户会话。安装器会检查 Python、tmux 和 CLI 依赖。
2. 在 Telegram 的 BotFather 创建这台服务器的 Bot，并开启 Threaded Mode。
3. 在服务器终端执行安装，按提示输入 Token、绑定 Telegram 账号和登录所选模型。

```bash
curl -fsSL https://raw.githubusercontent.com/gowcar/code-anywhere/main/install.sh | bash
```

4. 用 `ca status` 看版本。在 Linux 上可检查三进程和两个本地 API 入口。

```bash
systemctl --user is-active code-anywhere-{telegram-gateway,runtime,guardian}
curl -fsS http://127.0.0.1:5000/health
curl -fsS http://127.0.0.1:5001/health
```

使用了自定义 `BOT_PORT` 或 `GUARDIAN_PORT` 时，检查对应端口。进入 Telegram 的 Guardian 发送 `/status`，也可在工作话题运行 `/model` 或 `/screen`。既有话题的三键布局随回复附带，客户端收起时点输入框旁的快捷键盘图标。

## 已安装的节点

升级前用原账号检查代码目录的 `git status --short --branch`。记录当前提交号、服务状态和绑定数量。本机备份配置、项目中的 `recon/`、CLI 会话数据，以及安装目录和 `~/.local/state/code-anywhere/` 中的绑定与队列。还在运行的 SQLite 数据库可用在线备份，覆盖式恢复前需先停使用数据库的服务。

```bash
ca status
ca upgrade
ca status
```

没有 `ca` 时，进入原检出目录执行 `git pull --ff-only` 和 `./setup`。升级时保留原安装目录。Linux 安装器可在 Guardian 初始化成功后切换旧单进程桥接，随后按上面的健康检查核对三个进程和原有话题。旧 bot 要迁到另一台机器时，先停止旧 Gateway，再在新机器启用同一 Token。两台机器独立使用时分别创建 Bot。

`ca upgrade` 更新 Code Anywhere 和它管理的桥接服务。已经配置的 OpenCode 服务使用独立的固定版本和数据目录，按下节独立维护。只需远程执行的设备由 `/nodes` 更新 Node Agent，步骤见 [Node Agent](NODE-AGENT.md)。

在 V2 服务器上用 `ca nodes` 查看已接入设备，或用 `ca nodes <名称或 ID>` 查当前连接。Codex、Claude 的用户级节点查询工具和全局指引也可用 `./setup --only tools,mcp,rules` 补装。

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

- `ca logs` 查看 Gateway、Runtime 和 Guardian；`journalctl --user -u code-anywhere-opencode-work` 查看独立 OpenCode 服务。先区分 Telegram 鉴权、模型凭据、原生服务和节点配对的问题。
- 若需要撤销这次 OpenCode 桥接，可备份并移走本手册写入的 `code-anywhere-runtime.service.d/45-open-code-v2.conf`，再执行 `systemctl --user daemon-reload` 和 `systemctl --user restart code-anywhere-runtime`。该操作停用 Runtime 的 OpenCode 接入。
- 若要回到旧 Code Anywhere 版本，在维护窗口停止相应服务，检出升级前的提交并使用该版本安装器恢复服务定义。保留当前私有状态和会话数据。此前版本可能不认识新版数据格式，恢复旧备份前先保留本轮新增数据。

GitHub 发布的是源码、模板、补丁和列出的构建产物。Token、模型凭据、SSH 密钥、节点配对状态、会话数据库、日志、截图及项目文件都应保存在各自节点的私有目录里。
