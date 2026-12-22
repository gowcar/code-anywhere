"""recon — 项目"外脑"机制：防上下文压缩失忆

三态分层（对齐全局协作规范）：
- recon/PROGRESS.md  ：活的状态（当前位置 / 活跃分支 / 最近决策 / 资产索引）
- recon/wiki/        ：稳定知识（每篇一主题，递进式按需加载）
- recon/decisions/   ：旧决策归档（给 PROGRESS 瘦身）

本模块零第三方依赖（只用 stdlib），因此 bot 进程和 SessionStart hook 都能安全 import。

职责：
- ensure_skeleton(cwd)          : 项目无 recon/ 时生成骨架（绝不覆盖已有文件）
- build_session_context(cwd)    : SessionStart 注入用——只给「当前位置」+ wiki 索引，控量、递进式
- audit_project(cwd)            : 只读检查当前进度、知识页、历史卷的行数与字节体量
- cleanup_attachments(cwd)      : 清理 .attachments 旧文件，避免目录膨胀
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

# —— 防膨胀红线 & 注入控量 ——
PROGRESS_SOFT_LIMIT_LINES = 120
PROGRESS_HARD_LIMIT_LINES = 250
PROGRESS_SOFT_LIMIT_BYTES = 8 * 1024
PROGRESS_HARD_LIMIT_BYTES = 16 * 1024
KNOWLEDGE_REVIEW_LINES = 400
KNOWLEDGE_REVIEW_BYTES = 24 * 1024
SESSION_CTX_MAX_BYTES = 2048         # 单次 SessionStart 注入上限（控制 session 上下文总量）
ATTACHMENTS_KEEP = 20                # .attachments 保留最近 N 个附件

RECON_DIR = "recon"


def _home_dirs() -> set[Path]:
    """Both $HOME and the account home (they differ when HOME is overridden)."""
    homes: set[Path] = set()
    candidates = [os.environ.get("HOME", "")]
    try:
        import pwd
        candidates.append(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError):
        pass
    for raw in candidates:
        if not raw:
            continue
        try:
            homes.add(Path(raw).expanduser().resolve())
        except OSError:
            continue
    return homes


def resolve_project_root(cwd: str) -> Path:
    """Resolve a session cwd to the project root used by recon.

    Prefer the nearest ancestor that already owns a recon/PROGRESS.md.  This
    preserves nested projects with their own external brain.  For a new
    project, fall back to the Git worktree root; only non-Git directories use
    cwd itself.

    Home directories are never inherited as an ancestor: a recon/ in ~ belongs
    to the project living in ~ itself, not to every project created under it.
    """
    root = Path(cwd).expanduser()
    try:
        root = root.resolve()
    except OSError:
        root = root.absolute()

    if not root.is_dir():
        return root

    homes = _home_dirs()
    for candidate in (root, *root.parents):
        if candidate != root and candidate in homes:
            continue
        if (candidate / RECON_DIR / "PROGRESS.md").is_file():
            return candidate

    try:
        result = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        )
        git_root = Path(result.stdout.strip()).resolve()
        if git_root.is_dir():
            return git_root
    except (OSError, subprocess.SubprocessError):
        pass

    return root


# ————————————————————————————————————————————————————————————————
# 模板（用 {{NAME}} 占位，避免与 markdown 的 {} 冲突）
# ————————————————————————————————————————————————————————————————

_PROGRESS_TMPL = """# PROGRESS — {{NAME}} 外脑

> 单一真相源。新 session 第一件事读「📍 当前位置」。
> 只放活的状态；日常目标 ≤{{TARGET}} 行且 ≤8 KiB，上限 {{LIMIT}} 行或16 KiB。
> 阶段结束先备份再收敛：稳定知识合并到主文档，历史分卷，未完成事项与授权边界必须保留。

## 📍 当前位置
<一两句话：现在在干什么、最近一次结论、下一步动作>

## 🎯 目标
<一句话终极目标>

## 🌲 活跃分支
<只列进行中 🟡 / 未启 ⚪。已结论 🟢 写一句话结论 + 资产路径后迁入 wiki；已废 🔴 写原因后归档>

## 📒 决策日志
> 仅保留当前有效决定；历史按月份／主题分卷到 `recon/decisions/`，archive.md 只作索引。

| 日期 | 决策 | 背景 | 影响 |
|---|---|---|---|

## 🗂 资产索引
<重要文件 / 脚本 / 物料路径速查>
"""

_CLAUDE_TMPL = """# {{NAME}} — 项目协约

本项目启用 `recon/` 外脑机制（防上下文压缩失忆）。**单一真相源 = `recon/PROGRESS.md`。**

## Session 纪律
- 开局先读 `recon/PROGRESS.md` 的「📍 当前位置」（Claude 由 SessionStart 自动注入摘要；Codex 需自己先读）。
- 稳定知识查 `recon/wiki/`——**按需 Read 单篇，不要一次全读**（递进式加载省上下文）。
- 结构化经验在 `recon/wiki/MEMORY.json`；先按当前任务检索，只采用 active 条目，用户新指示优先；候选经验须有来源和验证才能启用。
- 做完一步实质工作 → **先回 PROGRESS 落一行再继续**（事件驱动，别攒到最后一次性写）。
- 出结论标 🟢 + 资产路径；走不通标 🔴 + 原因；用户做决策 → 写决策日志（带日期）。

## 外脑的沉淀与收敛
- 阶段结束、交接或结束会话前检查；PROGRESS 日常目标 ≤{{TARGET}} 行且 ≤8 KiB，达到任一阈值即整理，上限 {{LIMIT}} 行或16 KiB。
- 先备份原文到本机忽略／私有目录并记来源与哈希；保留未完成事项、授权、用户叫停、阻塞与下一动作，更新已有状态而非追加流水。
- 复用已有知识库；跨项目知识按既有接入与写权限归并现有主库，项目只留引用，不另建平行库。项目专属知识查现有主文档并合并去重，注明适用范围、来源、核验日期；维护 wiki/README.md 短索引和替代关系。
- 历史决定按月份／主题分卷到 recon/decisions/，archive.md 只作索引；知识页／历史卷达到400行或24 KiB时检查拆分，不自动删证据。
- 在线、PID、版本、令牌到期等观测带日期与证据，后续操作前重查；原始日志与备份不注入会话。
- 整理不扩大执行／发布授权，不自动接入或写入其他知识库；提交前脱敏，只提交本次已审阅的文件。

## 图片 / 大产物（控上下文）
- 图片、截图**看过后把关键结论提炼成文字**写进 PROGRESS/wiki；图本身可随 compact 丢弃。
- 不要依赖"上下文里还留着那张图"——落盘的文字才是长期记忆。
"""

_WIKI_README_TMPL = """# wiki — {{NAME}} 项目专属知识索引

每篇一个本项目主题（协议 / 架构 / 规则 / 环境配置）；跨项目知识按权限归并已有知识库，此处仅留必要引用，不另建平行库。

**递进式加载**：需要某主题时再 Read 对应文件，不要一次全读——这是控制 session 上下文总量的关键。

先查已有主文档，再合并核实过的知识；注明适用范围、来源、核验日期和替代关系。
一主题一主文档，已有正式文档只引用；过程流水和原始健康快照不搬进知识页。
每篇达到400行或24 KiB时检查拆分与去重；其他知识库仍遵守其原有接入和写权限。

| 主题 | 主文档 | 适用范围／最近核验 |
|---|---|---|
"""


def _render(tmpl: str, name: str) -> str:
    return (tmpl.replace("{{NAME}}", name)
            .replace("{{TARGET}}", str(PROGRESS_SOFT_LIMIT_LINES))
            .replace("{{LIMIT}}", str(PROGRESS_HARD_LIMIT_LINES)))


# ————————————————————————————————————————————————————————————————
# 骨架生成
# ————————————————————————————————————————————————————————————————

def ensure_skeleton(cwd: str) -> bool:
    """项目无 recon/ 时生成骨架。绝不覆盖任何已存在的文件。

    Returns: True 表示本次新建了 PROGRESS.md（首次建骨架）。
    """
    try:
        root = resolve_project_root(cwd)
        if not root.is_dir():
            return False
        recon = root / RECON_DIR
        progress = recon / "PROGRESS.md"
        created = False

        if not progress.exists():
            (recon / "wiki").mkdir(parents=True, exist_ok=True)
            (recon / "decisions").mkdir(parents=True, exist_ok=True)
            name = root.name
            progress.write_text(_render(_PROGRESS_TMPL, name), encoding="utf-8")
            created = True

            wiki_readme = recon / "wiki" / "README.md"
            if not wiki_readme.exists():
                wiki_readme.write_text(_render(_WIKI_README_TMPL, name), encoding="utf-8")

            archive = recon / "decisions" / "archive.md"
            if not archive.exists():
                archive.write_text(f"# {name} — 历史索引\n\n> 决策按 YYYY-MM.md 或主题分卷，保留日期、来源和替代关系；此处只列入口，不追加整份 PROGRESS。\n", encoding="utf-8")

        # 项目 CLAUDE.md：仅当完全不存在时创建，避免破坏用户已有协约
        claude_md = root / "CLAUDE.md"
        if not claude_md.exists():
            claude_md.write_text(_render(_CLAUDE_TMPL, root.name), encoding="utf-8")

        return created
    except Exception:
        return False


# ————————————————————————————————————————————————————————————————
# SessionStart 注入（控量 + 递进式）
# ————————————————————————————————————————————————————————————————

def _extract_current_position(progress_text: str) -> str:
    """截取「## 📍 当前位置」到下一个 `## ` 之间的内容。"""
    m = re.search(r"^##\s*📍[^\n]*\n(.*?)(?=^##\s|\Z)", progress_text, re.S | re.M)
    if not m:
        return ""
    body = m.group(1)
    # 只取第一个横向分隔线之前——`---` 之后通常是"上一分支/历史"，不属于当前位置
    body = re.split(r"\n-{3,}\s*\n", body, maxsplit=1)[0]
    return body.strip()


def _file_health(text: str, *, progress: bool = False) -> dict:
    lines = len(text.splitlines())
    size = len(text.encode("utf-8"))
    line_limit = PROGRESS_SOFT_LIMIT_LINES if progress else KNOWLEDGE_REVIEW_LINES
    byte_limit = PROGRESS_SOFT_LIMIT_BYTES if progress else KNOWLEDGE_REVIEW_BYTES
    status = "review" if lines >= line_limit or size >= byte_limit else "ok"
    if progress and (lines >= PROGRESS_HARD_LIMIT_LINES or size >= PROGRESS_HARD_LIMIT_BYTES):
        status = "priority"
    return {"lines": lines, "bytes": size, "status": status}


def audit_project(cwd: str) -> dict:
    """Report sizes of the brain's own Markdown, never backups or symlinks.

    No skeleton creation, semantic cleanup or knowledge-base access. Read errors
    are surfaced to the caller rather than mistaken for a healthy empty brain.
    """
    root = resolve_project_root(cwd)
    if not root.is_dir():
        raise ValueError("项目目录不存在")
    recon = root / RECON_DIR
    if recon.is_symlink():
        raise ValueError("recon 是符号链接，请在实际项目目录检查")
    progress = recon / "PROGRESS.md"
    if progress.is_symlink():
        raise ValueError("不跟随 PROGRESS.md 符号链接")
    paths = [progress]
    for name in ("wiki", "decisions"):
        directory = recon / name
        if directory.is_symlink():
            continue
        if directory.is_dir():
            paths.extend(sorted(directory.glob("*.md")))
    files = []
    for path in paths:
        if path.is_symlink():
            continue
        if path != progress and not path.is_file():
            continue
        body = path.read_text(encoding="utf-8")
        files.append({"path": path.relative_to(root).as_posix(),
                      **_file_health(body, progress=path == progress)})
    return {"root": str(root), "files": files,
            "needs_maintenance": any(item["status"] != "ok" for item in files)}


def _clip_utf8(value: str, budget: int, suffix: str = "…") -> str:
    raw = value.encode("utf-8")
    if len(raw) <= budget:
        return value
    marker = suffix.encode("utf-8")[:max(0, budget)].decode("utf-8", errors="ignore")
    return raw[:max(0, budget - len(marker.encode("utf-8")))].decode("utf-8", errors="ignore") + marker


def _wiki_index(wiki_dir: Path) -> list[str]:
    """Prefer a curated topic index; otherwise read only bounded title snippets."""
    if wiki_dir.is_symlink() or not wiki_dir.is_dir():
        return []
    readme = wiki_dir / "README.md"
    if readme.is_file() and not readme.is_symlink():
        try:
            with readme.open(encoding="utf-8", errors="replace") as stream:
                if re.search(r"\[[^]\n]+\]\([^)]+\)", stream.read(4096)):
                    return ["- README.md — 主题主文档与历史入口索引（按需读取）"]
        except OSError:
            pass
    items: list[str] = []
    for path in sorted(wiki_dir.glob("*.md")):
        if path.is_symlink() or not path.is_file() or path.name.lower() == "readme.md":
            continue
        desc = ""
        try:
            with path.open(encoding="utf-8", errors="replace") as stream:
                for _ in range(16):
                    line = stream.readline(256)
                    if not line:
                        break
                    desc = line.strip().lstrip("#").strip()
                    if desc:
                        break
        except OSError:
            pass
        items.append(f"- {path.name} — {desc}" if desc else f"- {path.name}")
        if len(items) >= 3:
            break
    return items


def build_session_context(cwd: str) -> str | None:
    """Bounded SessionStart recall; maintenance warning cannot be clipped away."""
    try:
        recon = resolve_project_root(cwd) / RECON_DIR
        progress = recon / "PROGRESS.md"
        if not progress.exists():
            return None
        body = progress.read_text(encoding="utf-8", errors="replace")
        health = _file_health(body, progress=True)
        pos = _extract_current_position(body)
        wiki = _wiki_index(recon / "wiki")

        from src.project_memory import MemoryStore
        memory = ""
        try:
            if not (recon / "wiki").is_symlink() and not (recon / "wiki/MEMORY.json").is_symlink():
                memory = MemoryStore(recon.parent).summary(pos[:1000], max_bytes=850)
        except (OSError, ValueError, KeyError, TypeError):
            memory = "项目记忆暂不可读；原文件保留，请检查 recon/wiki/MEMORY.json。"

        parts = ["本项目使用 recon/ 外脑；完整当前状态见 recon/PROGRESS.md。"]
        if health["status"] != "ok":
            urgency = "优先收敛" if health["status"] == "priority" else "需收敛"
            parts.append(f"外脑维护：PROGRESS.md {health['lines']}行/{health['bytes']}字节，{urgency}；"
                         "目标≤120行且≤8 KiB，上限250行或16 KiB。先备份，保留未完成事项与授权，知识合并主文档，历史分卷。")
        # Reserve recall and index BEFORE allocating the current-position budget.
        tail = []
        if memory:
            tail.append(_clip_utf8(memory, 850))
        if wiki:
            tail.append("知识入口（按需读取）：recon/wiki/\n" + _clip_utf8("\n".join(wiki), 240))
        tail.append("阶段结束或交接前检查外脑；更新已有状态，知识去重，历史索引；只在原有授权内整理。")
        title = "📍 当前位置："
        fixed = "\n\n".join(parts + [title, *tail])
        budget = max(0, SESSION_CTX_MAX_BYTES - len(fixed.encode("utf-8")) - 1)
        excerpt = _clip_utf8(pos or "（PROGRESS.md 尚未填写当前位置，是一份空白模板。）", budget)
        return "\n\n".join(parts + [title + "\n" + excerpt, *tail])
    except Exception:
        return None


# ————————————————————————————————————————————————————————————————
# 附件清理（控上下文的磁盘侧配合）
# ————————————————————————————————————————————————————————————————

def cleanup_attachments(cwd: str, keep: int = ATTACHMENTS_KEEP) -> int:
    """保留 .attachments 最近 keep 个文件，删更旧的。返回删除数量。

    图片处理完的价值应已由 claude 落盘成文字（见项目 CLAUDE.md 协约），
    这里清磁盘避免目录膨胀；上下文里的旧图由 Claude CLI 的 compact 自然回收。
    """
    try:
        d = Path(cwd) / ".attachments"
        if not d.is_dir():
            return 0
        files = [f for f in d.iterdir() if f.is_file()]
        if len(files) <= keep:
            return 0
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        removed = 0
        for f in files[keep:]:
            try:
                f.unlink()
                removed += 1
            except Exception:
                pass
        return removed
    except Exception:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读检查项目外脑体量；不改写或删除文件")
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="检查 PROGRESS、知识页与历史卷")
    check.add_argument("cwd", nargs="?", default=".")
    check.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    try:
        report = audit_project(args.cwd)
    except (OSError, ValueError, UnicodeError) as exc:
        if args.as_json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            print(f"外脑检查失败：{exc}")
        return 2
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in report["files"]:
            print(f"{item['status']}: {item['path']} — {item['lines']}行 / {item['bytes']}字节")
    return 1 if report["needs_maintenance"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
