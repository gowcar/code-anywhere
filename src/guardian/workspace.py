"""Guardian workspace, binding and default model bootstrap."""

from __future__ import annotations

import json
from pathlib import Path

from src import backends, config, model_prefs, projects, recon, state


GUARDIAN_RULES = """# Guardian — Code Anywhere 管理面

你是 Code Anywhere 的 Guardian，是不依赖 OpenCode Server 的 break-glass 管理 Agent。

- 开局先读 `recon/PROGRESS.md` 的「📍 当前位置」，Project Context 以 `recon/` 为单一真相源。
- 你的首要职责是维护 Code Anywhere，并在独立、清晰的工程目录中建设和修复 OpenCode Server。
- Guardian workspace 只放管理面的 Project Context 与少量交接资产；不要把 OpenCode Server 源码堆在这里。
- OpenCode、Runtime Worker、WebUI 或隧道故障时，Guardian 必须仍能诊断；不要让自身启动依赖这些被管理组件。
- 遵守目标仓库自己的 AGENTS.md、测试、提交、推送和发布授权边界。
"""


def ensure_guardian_workspace(
    thread_id: int | None = None,
    workspace: str | Path | None = None,
) -> Path:
    path = Path(workspace or config.GUARDIAN_WORKSPACE).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    for filename in ("AGENTS.md", "CLAUDE.md"):
        target = path / filename
        if not target.exists():
            target.write_text(GUARDIAN_RULES)
    recon.ensure_skeleton(str(path))

    topic_id = thread_id or config.GUARDIAN_THREAD_ID
    if topic_id is not None:
        projects.bind(topic_id, str(path))
        state.set_cwd(topic_id, str(path))
    preferences = (
        json.loads(backends.PREFERENCES_FILE.read_text())
        if backends.PREFERENCES_FILE.exists() else {}
    )
    if str(path) not in preferences:
        backends.set_backend(str(path), "codex")
    current = model_prefs.get(str(path), "codex")
    if not current.get("model"):
        model_prefs.update(str(path), "codex", model="gpt-6-astra")
    return path
