# 新机器部署（./setup）

一条命令完成 code-anywhere 的安装与自检，可反复执行：每一步先检查，缺什么才问你要不要补。

```sh
curl -fsSL https://raw.githubusercontent.com/gowcar/code-anywhere/main/install.sh | bash   # 首次安装 / 升级
cd ~/workspace/code-anywhere
./setup            # 安装 / 修复：不问“要不要装”，安全的直接做，会改动你已有文件的跳过；只在要 bot token、登录时停下
./setup --check    # 只检查，不改任何东西
./setup --only telegram,service   # 只跑部分步骤
```

## 步骤

| 步骤 | 做什么 |
|---|---|
| deps | 全部自动装：git / curl / tmux（自动识别 apt、dnf、yum、pacman、zypper、apk、brew；Mac 无 Homebrew 时先装它）、uv、claude、Node 22（从 nodejs.org 下载到 `~/.local/share/node`，免 sudo）、codex（npm 装到 `~/.local`）、glab。Python 3.10+ 由入口脚本 `./setup` 先行安装 |
| python | 用 uv 建 `.venv`，装 `requirements-mcp.txt`（含 `requirements.txt`） |
| tools | issue 相关工具（`issue-platform`、`issue-upload`、`issue-images`、`local-issue` 等）→ `~/.local/bin`；会话选择器 `t` / `tmux-tui` 只在没有同名命令时安装。不改你的 tmux 配置 |
| auth | Claude（`claude auth status` 或 `.env` 的 `ANTHROPIC_API_KEY`）、Codex（登录或 config.toml 网关） |
| telegram | 验证 BOT_TOKEN（getMe）；默认私聊 Thread 模式：你在 BotFather 打开 Threaded Mode，再在和 bot 的私聊里发一句话，自动识别你的 TG 用户 ID 写入 `.env`（ALLOWED_USERS 只放你自己）。也兼容话题群组 |
| hooks | Claude hooks 写入 `~/.claude/settings.json` |
| mcp | local-sessions、browser（共享浏览器）注册到 Claude 用户级配置与 Codex |
| browser | 共享浏览器：Playwright MCP、Chromium、Xvfb / x11vnc、远程查看（cloudflared、websockify、noVNC，免 sudo）、技能 shared-browser。仅 Linux |
| rules | `provision/templates/global-rules.md` 写入 `~/.claude/CLAUDE.md`、`~/.codex/AGENTS.md` 的标记块，不动其他内容 |
| gitlab | 可选：令牌存 `~/.config/gitlab-token`（600）并登录 glab；创建 `~/workspace/issue-desk`（Sonnet 5 / medium / bypass） |
| service | Linux：systemd 用户服务 + linger；macOS：launchd。PATH 按 claude/codex/node 实际位置生成，换 node 版本后重跑即可 |
| codex-freshness | macOS：独立 launchd 任务每六小时运行 `codex update`，从新版 CLI 目录发现新模型，先经当前网关实测，再加入自定义模型目录；现有会话和默认模型不自动切换 |
| verify | 健康检查，并可往 Telegram 发一条上线消息 |

## 注意

- **一个 bot 同一时间只能被一台机器接收**。新机器新建 bot，或先停掉旧机器服务；setup 检测到 409 冲突会提示。
- 凭据不随仓库迁移：Claude/Codex 登录、GitLab 令牌、git SSH 公钥都在新机器上重新做。
- 话题与目录的绑定（`.bindings.json`）不迁移：新机器路径不同，项目首次在 claude/codex 里说话后 5 分钟内自动建话题。
- 服务由 systemd/launchd 管理，**不要**再用 `./code-anywhere.sh start`，会起第二个实例抢消息。
- 全局规则以仓库模板为准：要改跨 session 规则或 issue 规则，改 `provision/templates/global-rules.md` 后重跑 `./setup --only rules`。
- Codex 自动更新状态保存在 `~/.local/share/code-anywhere/codex-freshness/status.json`，运行日志在同目录的 `launchd.log`。可用 `./setup --check --only codex-freshness` 检查定时任务；需要立即检查时运行 `.venv/bin/python -m provision.codex_freshness --force`。首次写入自定义模型目录时会创建 `.before-code-anywhere` 备份；新模型验证失败时保留原目录，下一次定时任务重试。
