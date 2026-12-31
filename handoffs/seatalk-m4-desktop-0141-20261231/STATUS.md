# SeaTalk Desktop 0.1.41 M4 安装交接

2026-12-31 新加坡时间。用户在 SeaTalk 原话题授权 M4 构建并安装 0.1.41。验收范围为本机安装及私有 DMG 回传，业务图文由用户在真实 Thread 查看，上架及业务发送保留原授权边界。

## 构建与回传结果

- SeaTalk 原话题已从固定 `7a867fa7cd3b754eeafa7c4a3c721ec529a60d46` 构建，Mac 本机测试 88/88 通过。13:14 已安装到 `/Applications/SeaTalk Buddy.app`，13:17 原话题回读确认版本和 build、主进程运行、`codesign --verify --deep --strict` 通过，且已登录、同步完成、SQLite 就绪、非白屏。
- M4 上的旧 App 备份为 `~/workspace/seatalk-buddy-builds/build-20261231-131142.PzYSBD/SeaTalk Buddy-before-261231051215.app`。原话题已确认文件在位。
- 服务器独立校验 arm64 DMG 通过。版本 `0.1.41`，build `261231051215`，签名元数据 `ad-hoc-test`，长度 `159799524` 字节，SHA-256 `04d53c33cffdd096e4866ae55d23c7583de65e8cae882615a849bc598f56c1af`。
- 私有产物相对于 Code Anywhere 根目录为 `private/seatalk-m4-desktop-0141-20261231/build-root/.release/buddy/0.1.41/261231051215/SeaTalk-Buddy-0.1.41-261231051215-mac-arm64.dmg`。同目录保留元数据，独立验证回执在 `private/seatalk-m4-desktop-0141-20261231/verified-dmg.json`。

## 命令入口与源码

- M4 `work-mac` 返回 `online`。已检查 SeaTalk 项目的命令 grant、原 Telegram 话题、当前 Codex 进程与原生会话记录均匹配。旧 `seatalk_m4` MCP 固定原生会话 ID，当前使用同话题授权的 `ca node-shell` 和 `ca node-job`。
- 先从原话题执行 `ca node-shell --cwd /tmp 'pwd'` 并查询同一任务 ID，确认 `completed` 与输出 `/tmp`。由原话题提交一次构建任务并记录任务 ID。若回执不明，使用已有 ID 或先回查安装状态。
- 唯一构建输入为 `7a867fa7cd3b754eeafa7c4a3c721ec529a60d46`，版本 0.1.41。`kong/feature/server-migration-v0` 的公开 HEAD 已前移到交接文档提交 `382e55d`。服务端已准备私有 Git 源目录，里面的同名分支固定到授权 SHA。通过 `SEATALK_BUILD_REMOTE_ROOT` 指向此目录，官方脚本保持原样，构建输出也只进入该私有目录。

## M4 构建命令

把下列脚本作为单个命令交给原话题 `ca node-shell --cwd /tmp --timeout 3600`，取返回的任务 ID 用 `ca node-job` 查询。安装目标使用官方脚本的默认路径，随后独立回读安装状态。

```bash
set -euo pipefail
root=/home/toc/SSE/workspace/code-anywhere/private/seatalk-m4-desktop-0141-20261231/build-root
branch=kong/feature/server-migration-v0
commit=7a867fa7cd3b754eeafa7c4a3c721ec529a60d46
script=$(mktemp /tmp/seatalk-buddy-0141.XXXXXX)
trap 'rm -f -- "$script"' EXIT
curl -fsSL --proto '=https' https://st.buddy.shopee.io/release/build_mac_dmg.sh -o "$script"
echo "5126b722961360b126c0f2ce4f5138da2bd3c833575d95a6ba6a4602576aec02  $script" | shasum -a 256 -c -
resolved=$(ssh -n -o BatchMode=yes myserver "git -C '$root' ls-remote origin 'refs/heads/$branch'" | awk 'NR==1 {print $1}')
test "$resolved" = "$commit"
AUTO_INSTALL=1 SEATALK_BUDDY_RETURN_DMG=1 SEATALK_BUILD_BRANCH="$branch" SEATALK_BUILD_REMOTE_ROOT="$root" /bin/bash "$script"
```

## 验收

- 从 M4 核对已安装的 0.1.41、build、`codesign --verify --deep --strict`、进程和登录、同步、非白屏的脱敏状态。记录官方脚本的旧 App 备份路径。
- 回传后在服务器运行原 SeaTalk 仓库的 `scripts/verify-buddy-handoff.mjs DMG METADATA 7a867fa7cd3b754eeafa7c4a3c721ec529a60d46 BUILD`，核对版本、源码、长度、SHA-256。私有回传目录是上面 `build-root` 的 `.release/buddy/0.1.41/`。
- 只回传版本、build、digest、产物及回退路径和脱敏健康状态。构建失败时回报精确阶段，以及已知的安装/回传状态。
