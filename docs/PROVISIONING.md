# 新机器部署（./setup）

首次部署先按 [V2 安装与升级](V2-INSTALL-UPGRADE.md) 选择机器角色和发布标签。本文说明安装器各步骤及选项。

以下命令在已检出的 Code Anywhere 目录运行，可重复执行。

```bash
./setup                           # 安装或修复所有默认步骤
./setup --ask                     # 逐项确认安装器提出的改动
./setup --check                   # 检查已安装的环境
./setup --only telegram,service   # 只处理绑定和服务
```

安装器会在需要 Bot Token、登录或系统授权时停在目标机终端。首次运行若系统 Python 低于 3.10，入口脚本会先尝试通过 uv 准备 Python。部分安装使用同样的 `--only` 列表自检。

## 步骤

| 步骤 | 做什么 |
|---|---|
| deps | 全部自动装：git / curl / tmux（自动识别 apt、dnf、yum、pacman、zypper、apk、brew；Mac 无 Homebrew 时先装它）、uv、claude、Node 22（从 nodejs.org 下载到 `~/.local/share/node`，免 sudo）、codex（npm 装到 `~/.local`）、glab。Python 3.10+ 由入口脚本 `./setup` 先行安装 |
| python | 用 uv 建 `.venv`，装 `requirements-mcp.txt`（含 `requirements.txt`） |
| config | 创建权限为 `600` 的 `~/.config/code-anywhere/config.env`，或合并旧 `.env` 里尚未迁移的配置 |
| tools | issue 相关工具（`issue-platform`、`issue-upload`、`issue-images`、`local-issue` 等）→ `~/.local/bin`；会话选择器 `t` / `tmux-tui` 只在没有同名命令时安装。不改你的 tmux 配置 |
| auth | 检查 Claude 与 Codex 登录或本机模型配置 |
| telegram | 验证 Bot Token。默认使用私聊 Thread 模式，用户在 BotFather 打开 Threaded Mode，再在 Bot 私聊发消息，安装器将绑定结果写入 `config.env`。也兼容话题群组。 |
| hooks | Claude hooks 写入 `~/.claude/settings.json` |
| mcp | 向 Claude 和 Codex 注册 local-sessions、browser、vision、ca_nodes、ca_design |
| browser | 安装 Playwright MCP、Chromium、远程查看组件和 shared-browser 技能。Linux 使用 Xvfb / x11vnc，macOS 使用桌面 Chrome 和系统屏幕共享。 |
| rules | `provision/templates/global-rules.md` 写入 `~/.claude/CLAUDE.md`、`~/.codex/AGENTS.md` 的标记块，不动其他内容 |
| issues | 检查可选的 issue 平台配置。接入方式见 [issue 流程](ISSUE-FLOW-SETUP.md)。 |
| service | Linux：systemd 管理 Telegram Gateway / Guardian Worker / Runtime Worker 三进程并自动建立 Guardian Thread；macOS 暂沿用单进程 launchd。PATH 按 claude/codex/node 实际位置生成，换 node 版本后重跑即可 |
| models | 使用桥接配置调用已安装的 Claude 和 Codex，可能产生模型费用。 |
| verify | 健康检查，并可往 Telegram 发一条上线消息 |

## 注意

- **一个 bot 同一时间只能被一台机器接收**。新机器新建 bot，或先停掉旧机器服务；setup 检测到 409 冲突会提示。
- 凭据不随仓库迁移：Claude/Codex 登录、GitLab 令牌、git SSH 公钥都在新机器上重新做。
- 话题与目录的绑定（`.bindings.json`）不迁移：新机器路径不同，项目首次在 claude/codex 里说话后 5 分钟内自动建话题。
- 服务由 systemd/launchd 管理，**不要**再用 `./code-anywhere.sh start`，会起第二个实例抢消息。Linux 用 `code-anywhere.target` 统一拉起三进程。
- Guardian 的绑定、模型选择、watcher 断点独立保存在 `~/.local/state/code-anywhere/guardian/`，Hook API 默认使用 Runtime 端口加一（默认 5001，可用 `GUARDIAN_PORT` 配置）；重启或停止 Runtime 不影响 Guardian。
- 全局规则以仓库模板为准：要改跨 session 规则或 issue 规则，改 `provision/templates/global-rules.md` 后重跑 `./setup --only rules`。
