"""HTTP API Server — 接收 Claude Code Hook 回调 + web 客户端总线

Hook 端点：
  POST /session_start  — 终端 Claude 启动
  POST /session_stop   — 终端 Claude 停止
  POST /notification   — Claude 输出通知
  POST /permission     — 工具权限审批请求

Web client 总线（web admin 接入用）：
  GET  /sessions/active           — 当前活跃终端会话列表
  GET  /events/stream?session_id= — SSE，订阅指定 session 的 transcript 事件
  POST /sessions/{id}/input       — 通过 tmux send-keys 注入用户输入

通用：
  GET  /health                    — 健康检查
"""

import asyncio
import json
import logging
import os
import re
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from aiohttp import web

from src.config import BOT_PORT, WORKER_ROLE
from src import backends
from src import liveness
from src import projects
from src import state
import src.config as config

log = logging.getLogger("code-anywhere.api")

# 权限审批等待队列：request_id → {event, decision}
pending_permissions: dict[str, dict] = {}

# 终端活跃会话：session_id → {topic_id, chat_id, tmux_pane, ...}
terminal_sessions: dict[str, dict] = {}

# 从 TG 注入的用户消息队列：topic_id → [text, ...]
# bot.py 注入 tmux 后 mark_tg_input；watcher 看到匹配的 user event 时 pop 并 skip 显示
# 避免 TG 端"自己气泡 + bot ephemeral 👤"的重复
_pending_tg_inputs: dict[int, list[str]] = {}


def mark_tg_input(topic_id: int, text: str) -> None:
    if topic_id is None:
        return
    _pending_tg_inputs.setdefault(topic_id, []).append(text)


# Claude Code 新版把粘贴进来的文本（TG 多行消息走 tmux bracketed paste）在记录里包成
# <pasted_content id="…">…</pasted_content id="…">：比对去重和回显前先还原成原文
_PASTE_TAG_RE = re.compile(r'</?pasted_content(?:\s+id="[^"]*")?\s*>')


def unwrap_pasted(text: str) -> str:
    if "pasted_content" not in text:
        return text
    return _PASTE_TAG_RE.sub("", text).strip()


def _consume_tg_input(topic_id: int, text: str) -> bool:
    q = _pending_tg_inputs.get(topic_id)
    if not q:
        return False
    wanted = unwrap_pasted(text).strip()
    for i, pending in enumerate(q):
        if pending == text or unwrap_pasted(pending).strip() == wanted:
            del q[i]
            break
    else:
        return False
    if not q:
        _pending_tg_inputs.pop(topic_id, None)
    return True


# 从 TG 触发的下一轮 assistant 输出应该 quote-reply 到哪条用户消息
# bot.py 注入 tmux 前 mark_tg_reply_target；watcher 首条 assistant text 消耗
# 每轮只 quote 一次，后续 chunk 都是普通消息
_pending_tg_reply: dict[int, int] = {}


def mark_tg_reply_target(topic_id: int, message_id: int) -> None:
    if topic_id is None or not message_id:
        return
    # 用户连发覆盖：只 quote 最新那条
    _pending_tg_reply[topic_id] = message_id


def _consume_tg_reply(topic_id: int) -> int | None:
    return _pending_tg_reply.pop(topic_id, None)


# ============ Agent 选择题 → TG inline keyboard ============
# Claude AskUserQuestion 是阻塞式终端菜单，提交时注入方向键；Codex
# request_user_input_async 是非阻塞提问，按钮答案作为新的用户消息注入。
_pending_menus: dict[str, dict] = {}
# token → {topic_id, chat_id, pane, msg_id,
#          questions:[{header,question,multiSelect,options:[label,...]}],
#          selections:{qi: int|None(单选) | set(多选)}, submit_mode: keys|message}


def _menu_token(tool_use_id: str) -> str:
    return (tool_use_id or uuid.uuid4().hex)[:12]


def _menu_keyboard(token: str):
    """按当前 selections 渲染键盘。单问单选无提交键（点即提交），其余带「提交选择」。"""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    m = _pending_menus[token]
    qs = m["questions"]
    multi_q = len(qs) > 1
    rows = []
    for qi, q in enumerate(qs):
        sel = m["selections"].get(qi)
        answered = bool(sel) if q["multiSelect"] else (sel is not None)
        if multi_q:  # 多页时用一行标注每问（占位按钮，点了忽略）
            rows.append([InlineKeyboardButton(
                f"{'☑' if answered else '▫'} {q['header'] or ('问' + str(qi + 1))}",
                callback_data="mnop")])
        for oi, label in enumerate(q["options"]):
            picked = (oi in sel) if q["multiSelect"] else (sel == oi)
            rows.append([InlineKeyboardButton(
                f"{'✅ ' if picked else ''}{label}"[:60],
                callback_data=f"ms:{token}:{qi}:{oi}")])
    single_radio = len(qs) == 1 and not qs[0]["multiSelect"]
    if not single_radio:
        rows.append([InlineKeyboardButton("✅ 提交选择", callback_data=f"mok:{token}")])
    return InlineKeyboardMarkup(rows)


def menu_keyboard_for(token: str):
    """给 bot callback 刷新键盘用；token 失效返回 None。"""
    return _menu_keyboard(token) if token in _pending_menus else None


async def _offer_menu(chat_id: int, topic_id: int, session_id: str,
                      tool_use_id: str, tinput: dict, submit_mode: str = "keys") -> bool:
    """Structured agent question → TG inline keyboard. True means handled."""
    import html as _html

    questions = tinput.get("questions") or []
    if not questions:
        return False
    sess = terminal_sessions.get(session_id) or {}
    pane = sess.get("tmux_pane")
    if not pane or not _bot:
        return False

    qs = []
    for q in questions:
        opts = []
        for option in q.get("options") or []:
            label = option if isinstance(option, str) else option.get("label")
            if label:
                opts.append(str(label))
        if not opts:
            return False
        qs.append({
            "header": q.get("header") or "",
            "question": q.get("question") or q.get("title") or "",
            "multiSelect": bool(q.get("multiSelect")),
            "options": opts,
        })

    token = _menu_token(tool_use_id)
    _pending_menus[token] = {
        "topic_id": topic_id, "chat_id": chat_id, "pane": pane, "msg_id": None,
        "questions": qs,
        "selections": {qi: (set() if q["multiSelect"] else None) for qi, q in enumerate(qs)},
        "submit_mode": submit_mode,
    }

    if len(qs) == 1:
        q = qs[0]
        tail = "（可多选，选完点提交）" if q["multiSelect"] else ""
        body = f"❓ <b>{_html.escape(q['header'] or '请选择')}</b>{tail}\n{_html.escape(q['question'])}"
    else:
        lines = [f"❓ <b>请依次作答（{len(qs)} 问），选完点「提交选择」</b>"]
        for qi, q in enumerate(qs):
            mark = "（多选）" if q["multiSelect"] else ""
            lines.append(f"{qi + 1}. {_html.escape(q['question'] or q['header'])}{mark}")
        body = "\n".join(lines)

    try:
        from src.bot import stop_typing
        stop_typing(topic_id)
    except Exception:
        pass
    msg = await _bot.send_message(
        chat_id=chat_id, message_thread_id=topic_id,
        text=body, parse_mode="HTML",
        reply_markup=_menu_keyboard(token),
    )
    try:
        _pending_menus[token]["msg_id"] = msg.message_id
    except Exception:
        pass
    log.info(f"[menu] offered token={token} topic={topic_id} questions={len(qs)}")
    return True


async def _recover_codex_async_menus(path: Path, session_id: str, pane: str,
                                     chat_id: int, topic_id: int) -> set[str]:
    """Re-offer Codex async questions that remain queued across a bot restart."""
    try:
        screen = await backends.command("tmux", "capture-pane", "-p", "-t", pane)
    except Exception:
        return set()
    if "Queued follow-up inputs" not in screen:
        return set()
    match = re.search(r"\?\s+(\d+)\s+questions?\b", screen)
    if not match or int(match.group(1)) <= 0:
        return set()
    pending_count = int(match.group(1))
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(0, size - 4 * 1024 * 1024))
            if handle.tell():
                handle.readline()
            rows = handle.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    questions = []
    for row in rows:
        try:
            parsed = backends.codex_async_question(json.loads(row))
        except (ValueError, TypeError):
            parsed = None
        if parsed and parsed.get("id"):
            questions.append(parsed)
    selected = []
    remaining = pending_count
    for question in reversed(questions):
        selected.append(question)
        remaining -= max(1, len(question.get("questions") or []))
        if remaining <= 0:
            break
    recovered = set()
    for question in reversed(selected):
        if await _offer_menu(
            chat_id, topic_id, session_id, question["id"],
            {"questions": question["questions"]}, submit_mode="message",
        ):
            recovered.add(question["id"])
    if recovered:
        log.info("[menu] recovered Codex async questions topic=%s ids=%s", topic_id, sorted(recovered))
    return recovered


async def _inject_keys(pane: str, keys: list[str]):
    """一次性 tmux send-keys 多个具名按键。"""
    if not keys:
        return
    proc = await asyncio.create_subprocess_exec(
        "tmux", "send-keys", "-t", pane, *keys,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    await proc.wait()


async def _inject_key_seq(pane: str, keys: list[str]):
    """逐键注入：Enter/Tab 会切页/提交，其后留停顿让 TUI 跟上，避免漏键。"""
    for k in keys:
        await _inject_keys(pane, [k])
        await asyncio.sleep(0.25 if k in ("Enter", "Tab") else 0.04)


def _build_keys(m: dict) -> list[str]:
    """据 selections 生成完整按键序列（见顶部机制注释）。"""
    qs = m["questions"]
    keys: list[str] = []
    for qi, q in enumerate(qs):
        sel = m["selections"].get(qi)
        if not q["multiSelect"]:
            idx = sel if isinstance(sel, int) else 0
            keys += ["Down"] * idx + ["Enter"]  # 选中 + 自动前进（末页则到 Submit）
        else:
            prev = 0
            for idx in sorted(sel or []):
                keys += ["Down"] * (idx - prev) + ["Space"]
                prev = idx
            keys += ["Tab"]  # 前进到下一页签
    single_radio = len(qs) == 1 and not qs[0]["multiSelect"]
    if not single_radio:
        keys += ["Enter"]  # Submit 页提交
    return keys


async def _submit_menu(token: str) -> bool:
    m = _pending_menus.pop(token, None)
    if not m:
        return False
    if m.get("submit_mode") == "message":
        answers = []
        for qi, q in enumerate(m["questions"]):
            selected = m["selections"].get(qi)
            if isinstance(selected, set):
                labels = [q["options"][i] for i in sorted(selected)]
                answer = "、".join(labels)
            elif isinstance(selected, int):
                answer = q["options"][selected]
            else:
                answer = ""
            if len(m["questions"]) == 1:
                answers.append(answer)
            else:
                answers.append(f"{qi + 1}. {q['question']}：{answer}")
        text = "\n".join(answers)
        mark_tg_input(m["topic_id"], text)
        from src.bot import _inject_tmux
        await _inject_tmux(m["pane"], text)
        log.info("[menu] submitted async answer token=%s text=%s", token, text)
    else:
        keys = _build_keys(m)
        await _inject_key_seq(m["pane"], keys)
        log.info(f"[menu] submitted token={token} keys={keys}")
    return True


async def handle_menu_select(token: str, qi: int, oi: int) -> str | None:
    """点某问某项。更新 selections；单问单选→即提交('submitted')；否则返回'updated'刷新键盘。"""
    m = _pending_menus.get(token)
    if not m:
        return None
    if qi >= len(m["questions"]):
        return "updated"
    q = m["questions"][qi]
    if oi >= len(q["options"]):
        return "updated"
    if q["multiSelect"]:
        s = m["selections"][qi]
        if not isinstance(s, set):
            s = set()
            m["selections"][qi] = s
        s.discard(oi) if oi in s else s.add(oi)
    else:
        m["selections"][qi] = oi
    if len(m["questions"]) == 1 and not q["multiSelect"]:
        await _submit_menu(token)
        return "submitted"
    return "updated"


async def handle_menu_submit(token: str) -> str | None:
    """点「提交选择」。"""
    if token not in _pending_menus:
        return None
    await _submit_menu(token)
    return "submitted"


# ── Web client bus ───────────────────────────────────────────────────────────
# SSE 订阅者池：session_id → [asyncio.Queue, ...]
# 每个 web 客户端订阅时挂一个 Queue；watcher 解析 JSONL 后 fan-out 给所有 queue。
_sse_subs: dict[str, list[asyncio.Queue]] = defaultdict(list)

# 每个 session 最近 N 条事件缓存，供 web 端晚到时回放（reconnect / 刷新页面）
_event_replay: dict[str, deque] = defaultdict(lambda: deque(maxlen=200))


def broadcast_event(session_id: str, event: dict) -> None:
    """Watcher 解析出一条 JSONL 事件后，扇出给所有 web SSE 订阅者。

    同时写入 replay 缓存（最近 200 条），让刚连上的 web 端能拉到最近的对话。
    """
    _event_replay[session_id].append(event)
    subs = _sse_subs.get(session_id)
    if not subs:
        return
    dead = []
    for q in subs:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            log.warning(f"[sse] subscriber queue full, dropping for session={session_id[:12]}")
        except Exception as e:
            log.warning(f"[sse] broadcast fail: {e}")
            dead.append(q)
    for q in dead:
        try:
            subs.remove(q)
        except ValueError:
            pass

# Bot 实例引用（启动时设置）
_bot = None
_tg_app = None


def _spawn_rotation(session_id: str, cwd: str, topic_id, path: str) -> None:
    """一轮结束：后台推进自动换新会话，不阻塞读记录。"""
    pane = (terminal_sessions.get(session_id) or {}).get("tmux_pane")
    if not pane or not cwd:
        return
    from src import rotation

    async def run():
        try:
            await rotation.on_turn_end(session_id, cwd, topic_id, pane, path)
        except Exception:
            log.warning("[rotation] 推进失败 sid=%s", session_id, exc_info=True)
    asyncio.create_task(run())


def set_bot(bot, tg_app):
    global _bot, _tg_app
    _bot = bot
    _tg_app = tg_app


def retire_project_watchers(cwd: str, backend: str, keep_sid: str | None = None):
    """Remove inactive backend / stale native sessions for this project."""
    for sid, info in list(terminal_sessions.items()):
        if info.get("cwd") != cwd:
            continue
        if info.get("backend", "claude") == backend and (keep_sid is None or sid == keep_sid):
            continue
        task = _watchers.pop(sid, None)
        if task:
            task.cancel()
        terminal_sessions.pop(sid, None)


async def _claude_identity(pane_id: str, cwd: str) -> dict | None:
    info = await backends.claude_session(pane_id, cwd)
    if info:
        return info
    # 钩子标签上线前启动的终端：沿用内存里钩子登记过的会话，并补写标签
    info = next(({**v, "session_id": key} for key, v in terminal_sessions.items()
                 if v.get("cwd") == cwd and v.get("tmux_pane") == pane_id
                 and v.get("backend", "claude") == "claude" and v.get("transcript_path")), None)
    if info:
        try:
            await backends.remember_claude(pane_id, info)
        except Exception:
            log.warning("[register_pane] 补写 pane 会话标签失败 pane=%s", pane_id, exc_info=True)
    return info


def expect_pane_watcher(pane_id: str, cwd: str, start_offsets: dict[str, int],
                        input_text: str | None = None) -> None:
    """Persist before Enter; registration/recovery must not advance this anchor."""
    from src import watcher_recovery
    topic_id = projects.get_topic(cwd)
    if topic_id:
        digest = watcher_recovery.input_hash(unwrap_pasted(input_text)) if input_text else None
        watcher_recovery.expect(cwd, backends.get_backend(cwd), pane_id, topic_id, start_offsets, digest)


async def register_pane_watcher(pane_id: str, cwd: str, start_offsets: dict[str, int] | None = None,
                                resume_saved: bool = False, *, _attempts: int = 10) -> bool:
    if not _bot or not config.CHAT_ID:
        return False
    topic_id = projects.get_topic(cwd)
    if not topic_id:
        return False
    backend = backends.get_backend(cwd)
    from src import cli_delivery, watcher_recovery
    if start_offsets is not None:
        expect_pane_watcher(pane_id, cwd, start_offsets)
    pending = watcher_recovery.get(cwd, backend, topic_id)
    if pending:
        start_offsets = pending['offsets']
    if not await backends.pane_processes(pane_id, backend):
        return False
    latest = None
    sid = None
    claude_info = None
    for attempt in range(_attempts):
        if backend == "codex":
            found = await backends.codex_transcript(pane_id, cwd)
            if found:
                sid, path = found
                latest = Path(path)
        elif claude_info := await _claude_identity(pane_id, cwd):
            # 钩子给出的准确身份优先：jsonl 还没生成、或同项目有更新的旧会话时都不会认错
            sid, latest = claude_info["session_id"], Path(claude_info["transcript_path"])
            if pending and (successor := cli_delivery.claude_successor(cwd, topic_id, latest, projects.claude_dir(cwd))):
                latest, sid = successor, successor.stem
                claude_info = {"session_id": sid, "cwd": cwd, "transcript_path": str(latest)}
                await backends.remember_claude(pane_id, claude_info)
        else:  # 兼容没有 pane 标签的老终端：按日志文件推断
            proj_path = projects.claude_dir(cwd)
            files = list(proj_path.glob("*.jsonl")) if proj_path else []
            if start_offsets is not None:
                # After an injection only the log that received it counts, never an older session.
                files = [p for p in files if p.stat().st_size > start_offsets.get(str(p.resolve()), 0)]
            if files:
                latest = max(files, key=lambda x: x.stat().st_mtime)
                sid = latest.stem
        if latest:
            break
        if attempt + 1 < _attempts:
            await asyncio.sleep(0.5)
    if not latest or not sid:
        log.log(logging.DEBUG if _attempts == 1 else logging.WARNING,
                "[register_pane] no %s transcript: %s pane=%s", backend, cwd, pane_id)
        return False
    if backend == "codex":
        backends.remember_codex(cwd, sid)
    retire_project_watchers(cwd, backend, keep_sid=sid)
    existing = _watchers.get(sid)
    if sid in terminal_sessions and existing and not existing.done():
        terminal_sessions[sid]["tmux_pane"] = pane_id
        if pending and not cli_delivery.awaiting_receipt(cwd, topic_id):
            watcher_recovery.complete(cwd, pending['id'])
        return True
    model = ""
    permission_mode = None
    if backend == "codex":
        # Model changes are recorded in turn_context, including resumed sessions.
        with latest.open() as f:
            for line in f:
                try:
                    ev = json.loads(line)
                    if ev.get("type") == "turn_context":
                        model = ev.get("payload", {}).get("model", model)
                        permission_mode = backends.normalize_codex(ev).get("permission_mode")
                except ValueError:
                    continue
    if claude_info:
        model = claude_info.get("model", "")
        permission_mode = backends.claude_permission_mode(
            {"permission_mode": await backends.claude_runtime_mode(pane_id, claude_info)})
    if backend == "codex":
        # A restart's launch flags take effect before the next turn_context exists.
        tagged_mode = await backends.command("tmux", "display-message", "-p", "-t", pane_id, "#{@ca_permission}")
        if tagged_mode in {"full", "workspace", "read-only"}:
            permission_mode = tagged_mode
    terminal_sessions[sid] = {
        "permission_mode": permission_mode,
        "topic_id": topic_id, "chat_id": config.CHAT_ID, "cwd": cwd,
        "tmux_pane": pane_id, "model": model, "backend": backend,
        "transcript_path": str(latest),
    }
    old = _watchers.pop(sid, None)
    if old:
        old.cancel()
    # Establish byte offset NOW, before callers can inject the first message.
    file_size = latest.stat().st_size if latest.exists() else 0
    start_pos = _prepare_watch_offset(latest, file_size, start_offsets, resume_saved, pending)
    recovered_question_ids = set()
    if backend == "codex" and start_pos == file_size:
        recovered_question_ids = await _recover_codex_async_menus(
            latest, sid, pane_id, config.CHAT_ID, topic_id)
    watch_kwargs = {"start_pos": start_pos}
    if recovered_question_ids:
        watch_kwargs["suppressed_async_question_ids"] = recovered_question_ids
    _watchers[sid] = asyncio.create_task(_watch_transcript(
        sid, str(latest), topic_id, config.CHAT_ID, **watch_kwargs))
    if pending and not cli_delivery.awaiting_receipt(cwd, topic_id):
        watcher_recovery.complete(cwd, pending['id'])
    log.info("[register_pane] %s %s pane=%s sid=%s topic=%s offset=%s", backend, Path(cwd).name, pane_id, sid, topic_id, start_pos)
    return True


async def handle_session_start(request: web.Request) -> web.Response:
    """终端 Claude 启动 → 找到对应话题 → 启动 JSONL 监听"""
    data = await request.json()
    session_id = data.get("session_id")
    cwd = data.get("cwd", "")
    source = data.get("source", "startup")
    model = data.get("model", "")
    tmux_pane = data.get("tmux_pane", "")
    transcript_path = data.get("transcript_path", "")

    log.info(f"[session_start] session={session_id} cwd={cwd} source={source} tmux={tmux_pane}")

    # Bot spawn 的 Claude 已通过 CODE_ANYWHERE_SKIP 环境变量跳过 hook
    # 这里只会收到终端会话的回调，所以不再排除自身项目

    if not _bot or not config.CHAT_ID:
        return web.json_response({"ok": True})

    # 单 session 模式：每个项目唯一 topic
    topic_id = projects.get_topic(cwd)
    if not topic_id:
        log.info(f"[session_start] 项目 {cwd} 未绑定话题，跳过")
        return web.json_response({"ok": True})

    # 非交互式会话（无 tmux pane）跳过 — 由其他服务自行管理（如 claude-agent）
    if not tmux_pane:
        log.info(f"[session_start] {Path(cwd).name} 无 tmux pane，跳过（非交互式）")
        return web.json_response({"ok": True})

    if backends.get_backend(cwd) != "claude":
        return web.json_response({"ok": True, "ignored": "inactive backend"})
    retire_project_watchers(cwd, "claude", keep_sid=session_id)
    # resume 时部分 CLI 版本的 hook 不带模型和权限：模型沿用原登记，权限看进程启动参数
    model = model or terminal_sessions.get(session_id, {}).get("model", "")
    data["model"] = model
    data["permission_mode"] = await backends.claude_runtime_mode(tmux_pane, data)
    try:
        await backends.remember_claude(tmux_pane, data)
    except Exception:
        log.warning("[session_start] 写 pane 会话标签失败: %s", tmux_pane, exc_info=True)

    # 记录终端会话
    terminal_sessions[session_id] = {
        "topic_id": topic_id,
        "chat_id": config.CHAT_ID,
        "cwd": cwd,
        "tmux_pane": tmux_pane,
        "model": model,
        "backend": "claude",
        "permission_mode": backends.claude_permission_mode(data),
        "transcript_path": transcript_path,
    }

    project_name = Path(cwd).name
    log.info(f"[session_start] {project_name} sid={session_id[:8]} → topic {topic_id}")

    # 启动 JSONL 监听（流式同步终端输出到 TG）— watcher 按 sid 索引，多 session 互不踩
    if transcript_path:
        old_task = _watchers.pop(session_id, None)
        if old_task:
            old_task.cancel()
        # 起点在登记时就定下：等 watcher 首次运行再取文件大小，会跳过这期间写入的首条回复
        path = Path(transcript_path)
        from src import watcher_recovery
        pending = watcher_recovery.get(cwd, 'claude', topic_id)
        start_pos = _prepare_watch_offset(path, path.stat().st_size if path.exists() else 0,
                                         pending=pending)
        _watchers[session_id] = asyncio.create_task(
            _watch_transcript(session_id, transcript_path, topic_id, config.CHAT_ID,
                              start_pos=start_pos)
        )
        if pending:
            watcher_recovery.complete(cwd, pending['id'])

    return web.json_response({"ok": True})


# JSONL Watcher 任务：session_id → Task（多 session 改造后按 sid 索引）
_watchers: dict[str, asyncio.Task] = {}

# 已完整转发到的位置（按日志文件）：服务重启后从这里接着转发，不丢重启间隙里的回复
WATCH_OFFSETS_FILE = config.STATE_ROOT / ".watch-offsets.json"
WATCH_RESUME_MAX_AGE = 6 * 3600      # 停机太久不补发，免得一次性刷屏
WATCH_RESUME_MAX_BACKLOG = 1 << 20   # 积压超过 1MB 同理
_watch_offsets: dict[str, list] | None = None


def _offsets() -> dict[str, list]:
    global _watch_offsets
    if _watch_offsets is None:
        try:
            _watch_offsets = json.loads(WATCH_OFFSETS_FILE.read_text())
        except (OSError, ValueError):
            _watch_offsets = {}
    return _watch_offsets


def save_watch_offset(path: str, pos: int, *, strict: bool = False, metadata: dict | None = None) -> None:
    offsets = _offsets()
    key = str(Path(path).resolve())
    prior = offsets.get(key, [])
    meta = metadata if metadata is not None else (prior[2] if len(prior) > 2 else None)
    entry = [pos, time.time(), meta] if meta else [pos, time.time()]
    tmp = WATCH_OFFSETS_FILE.with_suffix(".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump({**offsets, key: entry}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(WATCH_OFFSETS_FILE)
        offsets[key] = entry
    except OSError:
        log.warning("[watcher] 保存转发位置失败", exc_info=True)
        if strict:
            raise


def saved_watch_offset(path: str, file_size: int) -> int | None:
    entry = _offsets().get(str(Path(path).resolve()))
    if not entry:
        return None
    pos, saved_at = entry[:2]
    if pos > file_size or time.time() - saved_at > WATCH_RESUME_MAX_AGE \
            or file_size - pos > WATCH_RESUME_MAX_BACKLOG:
        return None
    return pos


def _prepare_watch_offset(path: Path, file_size: int, start_offsets: dict | None = None,
                          resume_saved: bool = False, pending: dict | None = None) -> int:
    if pending:
        start_offsets = pending['offsets']
    start_pos = file_size if start_offsets is None else min(
        start_offsets.get(str(path.resolve()), 0), file_size)
    saved = saved_watch_offset(str(path), file_size)
    if pending and saved is not None:
        start_pos = max(start_pos, saved)
    elif resume_saved and start_offsets is None and saved is not None:
        start_pos = saved
    metadata = None
    if pending:
        prior = _offsets().get(str(path.resolve()), [])
        metadata = dict(prior[2]) if len(prior) > 2 else {}
        if metadata.get('recovery_id') != pending['id']:
            receipts = list(metadata.get('input_receipts', []))
            receipts.extend({'hash': digest, 'end': None} for digest in pending.get('input_hashes', []))
            metadata.update(recovery_id=pending['id'], input_receipts=receipts)
    # Persist before task creation / intent removal, including the SessionStart hook.
    save_watch_offset(str(path), start_pos, strict=bool(pending), metadata=metadata)
    return start_pos


def _consume_recovered_input(path: str, text: str, event_end: int) -> bool:
    """Suppress only the recorded TG input occurrence, also after a crash replay."""
    from src.watcher_recovery import input_hash
    entry = _offsets().get(str(Path(path).resolve()), [])
    metadata = entry[2] if len(entry) > 2 else {}
    digest = input_hash(text)
    records = metadata.get('input_receipts', [])
    if any(r['hash'] == digest and r['end'] == event_end for r in records):
        return True
    for record in records:
        if record['hash'] == digest and record['end'] is None:
            record['end'] = event_end
            save_watch_offset(path, entry[0], metadata=metadata)
            return True
    return False


async def stop_watchers() -> None:
    """停服务时先停监听，再关 TG 连接：避免“处理了却发送失败”的消息被当成已转发。"""
    global _binding_recovery_task, _liveness_task
    if _binding_recovery_task:
        _binding_recovery_task.cancel()
        await asyncio.gather(_binding_recovery_task, return_exceptions=True)
        _binding_recovery_task = None
    tasks = list(_watchers.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    if _liveness_task:
        _liveness_task.cancel()
        await asyncio.gather(_liveness_task, return_exceptions=True)
        _liveness_task = None
    from src.telegram_ui import drafts
    await drafts.close()


async def _tg_send(**kwargs):
    """正式回复的发送：遇到 TG 限流按要求等待后重发，不丢消息（同一会话按顺序处理，只是晚到）。"""
    from telegram.error import RetryAfter
    for attempt in range(4):
        try:
            return await _bot.send_message(**kwargs)
        except RetryAfter as exc:
            wait = exc.retry_after.total_seconds() if hasattr(exc.retry_after, "total_seconds") else float(exc.retry_after)
            liveness.note_flood(wait)  # 状态卡同时让路
            if attempt == 3:
                raise
            log.warning("[watcher] TG 限流，%.0f 秒后重发（第 %s 次）", wait, attempt + 1)
            await asyncio.sleep(wait + 1)


async def _watch_transcript(session_id: str, path: str, topic_id: int, chat_id: int,
                            start_pos: int | None = None,
                            suppressed_async_question_ids: set[str] | None = None):
    """监听 JSONL 文件，流式转发终端输出到 TG"""
    import base64 as _b64
    import io as _io
    from src.renderer import format_tool_use, split_message, split_user_message, send_ephemeral

    seen_ids = set()
    sent_image_tool_ids: set[str] = set()  # 已发图的 tool_use_id（按 sid 维度去重）
    tool_use_image_paths: dict[str, str] = {}  # tool_use_id → 原图绝对路径（按白名单从 tool_use 块抓）
    codex_async_question_ids: set[str] = set(suppressed_async_question_ids or ())
    last_pos = 0

    IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

    def _abs_image_path(p: str) -> str | None:
        """相对路径按 session cwd 拼绝对；后缀必须是图片"""
        if not p:
            return None
        pp = Path(p)
        if not pp.is_absolute():
            cwd = (terminal_sessions.get(session_id) or {}).get("cwd") or ""
            if not cwd:
                return None
            pp = Path(cwd) / p
        if pp.suffix.lower() not in IMAGE_EXTS:
            return None
        return str(pp)

    # 跳到文件末尾（只监听新内容）
    try:
        last_pos = Path(path).stat().st_size if start_pos is None else start_pos
    except Exception:
        pass

    log.info(f"[watcher] start session={session_id} path={path}")

    async def _pane_alive(sid):
        """检查 session 对应的 tmux pane 是否还活着"""
        info = terminal_sessions.get(sid)
        if not info:
            return False
        pane = info.get("tmux_pane")
        if not pane:
            return sid in terminal_sessions
        try:
            proc = await asyncio.create_subprocess_exec(
                "tmux", "has-session", "-t", pane,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            return proc.returncode == 0
        except Exception:
            return False

    backend = terminal_sessions.get(session_id, {}).get("backend", "claude")
    cwd = terminal_sessions.get(session_id, {}).get("cwd", "")
    pane_check_counter = 0
    from src import turn_status
    if backend == "codex":
        turn_status.bootstrap(session_id, path, last_pos)
    next_failure_notice = 0.0
    processed_pos = last_pos  # 上一批已完整处理的位置；批中途被取消时不前移
    try:
        while True:
            await asyncio.sleep(0.5)
            if last_pos != processed_pos:
                processed_pos = last_pos
                save_watch_offset(path, processed_pos)
            if backend == "codex" and asyncio.get_running_loop().time() >= next_failure_notice:
                next_failure_notice = asyncio.get_running_loop().time() + 5
                try:
                    await turn_status.notify_failure(_bot, session_id, Path(cwd).name, chat_id, topic_id)
                except Exception:
                    next_failure_notice = asyncio.get_running_loop().time() + 30
                    log.warning("[watcher] failure notification delivery failed sid=%s", session_id, exc_info=True)
            if cwd and backends.get_backend(cwd) != backend:
                break
            # 每 30 秒检查一次 pane 是否还活着
            pane_check_counter += 1
            if pane_check_counter >= 60:
                pane_check_counter = 0
                if not await _pane_alive(session_id):
                    log.info(f"[watcher] pane dead, stopping session={session_id}")
                    terminal_sessions.pop(session_id, None)
                    break
            try:
                file_size = Path(path).stat().st_size
            except Exception:
                continue
            if file_size <= last_pos:
                continue

            diff = file_size - last_pos
            log.info(f"[watcher] new data +{diff} bytes")

            with open(path, "rb") as f:
                f.seek(last_pos)
                new_bytes = f.read()
            end = new_bytes.rfind(b"\n")
            if end < 0:
                continue
            event_end = last_pos
            last_pos += end + 1
            for raw_line in new_bytes[:end + 1].splitlines(keepends=True):
                event_end += len(raw_line)
                line = raw_line.decode('utf-8', errors='replace')
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # 自动换新会话：压缩计数、一轮结束时推进交接（事件驱动，见 src/rotation.py）
                from src import rotation
                if rotation.is_compaction(event):
                    rotation.on_compaction(session_id)
                if rotation.is_turn_end(event, backend):
                    _spawn_rotation(session_id, cwd, topic_id, path)
                if backend == "codex":
                    async_question = backends.codex_async_question(event)
                    if async_question:
                        offered = await _offer_menu(
                            chat_id, topic_id, session_id,
                            async_question.get("id") or "",
                            {"questions": async_question["questions"]},
                            submit_mode="message",
                        )
                        if offered and async_question.get("id"):
                            codex_async_question_ids.add(async_question["id"])
                        continue
                    lifecycle = turn_status.lifecycle(event)
                    if lifecycle:
                        current = turn_status.observe(session_id, event)
                        # Suppress obsolete lifecycle events, including late completions.
                        if (current.get("timestamp") != (lifecycle.get("timestamp") or current.get("timestamp"))
                                or (lifecycle.get("turn_id") and current.get("turn_id") != lifecycle["turn_id"])):
                            continue
                        terminal_sessions.get(session_id, {})["turn_status"] = current
                        if current.get("activity") == "running":
                            from src.bot import start_typing
                            start_typing(_bot, chat_id, topic_id)
                        if current.get("activity") in {"failed", "idle", "interrupted"}:
                            from src.bot import stop_typing
                            stop_typing(topic_id)
                        if current.get("activity") == "idle":  # 正常完成才标 👌；失败/中断保持 👀
                            liveness.turn_finished(topic_id)
                            _spawn_rotation(session_id, cwd, topic_id, path)
                    event = backends.normalize_codex(event)
                    if event is None:
                        continue
                    if event.get("type") == "system":
                        terminal_sessions.get(session_id, {})["model"] = event.get("model", "")
                        if event.get("permission_mode"):
                            terminal_sessions.get(session_id, {})["permission_mode"] = event["permission_mode"]
                    elif event.get("type") == "result":
                        from src.bot import stop_typing
                        stop_typing(topic_id)
                event_type = event.get("type")
                event_uuid = event.get("uuid")

                # 用 type+uuid 去重（file-history-snapshot 的 messageId 会和 user 的 uuid 重复）
                dedup_key = f"{event_type}:{event_uuid}" if event_uuid else None
                if dedup_key:
                    if dedup_key in seen_ids:
                        continue
                    seen_ids.add(dedup_key)

                if event_type in ("user", "assistant"):
                    log.info(f"[watcher] {event_type} event id={event_uuid}")

                if event_type == "assistant" and event_uuid in codex_async_question_ids:
                    codex_async_question_ids.discard(event_uuid)
                    continue

                # Fan-out 给 web SSE 订阅者（不阻塞 TG 发送）
                try:
                    broadcast_event(session_id, event)
                except Exception as e:
                    log.warning(f"[watcher] broadcast fail: {e}")

                try:
                    if event_type == "image_view" and backend == "codex":
                        from src.image_delivery import send_viewed_attachment
                        await send_viewed_attachment(
                            _bot, event.get("path", ""),
                            terminal_sessions.get(session_id, {}).get("cwd", ""),
                            chat_id, topic_id,
                        )
                    elif event_type == "user":
                        content = event.get("message", {}).get("content", "")
                        text = ""
                        if isinstance(content, str):
                            text = content
                        elif isinstance(content, list):
                            # 扫 tool_result 触发发图
                            # 触发条件（任一满足，且 tool_use_id 没发过图）：
                            #  a) tool_use 阶段记了原图路径 → 文件落盘后发原图（send_document）
                            #  b) tool_result inner 含 image block → 没原图时退化用 base64 缩略图（send_photo）
                            for c in content:
                                if c.get("type") != "tool_result":
                                    continue
                                tool_use_id = c.get("tool_use_id", "")
                                if tool_use_id:
                                    await liveness.on_tool_finished(topic_id, tool_use_id)
                                if not tool_use_id or tool_use_id in sent_image_tool_ids:
                                    continue
                                inner = c.get("content")
                                imgs = [x for x in inner if isinstance(x, dict) and x.get("type") == "image"] if isinstance(inner, list) else []
                                orig_path = tool_use_image_paths.pop(tool_use_id, None)
                                if not orig_path and not imgs:
                                    continue  # 跟图无关

                                sent = False
                                if orig_path and Path(orig_path).is_file():
                                    # 原图永远走 send_document：TG 的 send_photo 会客户端压缩到 ~1280 长边 + 转 JPEG，长图会糊
                                    try:
                                        size = Path(orig_path).stat().st_size
                                        with open(orig_path, "rb") as f:
                                            await _bot.send_document(
                                                chat_id=chat_id,
                                                message_thread_id=topic_id,
                                                document=f,
                                                filename=Path(orig_path).name,
                                            )
                                        log.info(f"[img] sent ORIG-doc {size}B path={orig_path} tool_use_id={tool_use_id[:12]}")
                                        sent = True
                                    except Exception as e:
                                        log.warning(f"[img] send orig fail ({orig_path}): {e}")

                                if not sent:
                                    # Fallback：原图缺失（如 Bash 截屏未落文件、或工具没在白名单），用 base64 缩略图
                                    for item in imgs[:4]:
                                        src = item.get("source", {}) or {}
                                        if src.get("type") != "base64":
                                            continue
                                        raw_b64 = src.get("data") or ""
                                        if not raw_b64:
                                            continue
                                        media_type = src.get("media_type", "image/png")
                                        ext = "jpg" if "jpeg" in media_type else (
                                            "png" if "png" in media_type else
                                            "webp" if "webp" in media_type else
                                            "gif" if "gif" in media_type else "bin"
                                        )
                                        try:
                                            raw = _b64.b64decode(raw_b64)
                                        except Exception as e:
                                            log.warning(f"[img] base64 decode fail: {e}")
                                            continue
                                        size = len(raw)
                                        bio = _io.BytesIO(raw)
                                        bio.name = f"claude.{ext}"
                                        try:
                                            if size <= 10 * 1024 * 1024:
                                                await _bot.send_photo(
                                                    chat_id=chat_id,
                                                    message_thread_id=topic_id,
                                                    photo=bio,
                                                )
                                            else:
                                                bio.seek(0)
                                                await _bot.send_document(
                                                    chat_id=chat_id,
                                                    message_thread_id=topic_id,
                                                    document=bio,
                                                    filename=bio.name,
                                                )
                                            log.info(f"[img] sent THUMB {size}B (no orig) tool_use_id={tool_use_id[:12]} media={media_type}")
                                        except Exception as e:
                                            log.warning(f"[img] send thumb fail: {e}")
                                sent_image_tool_ids.add(tool_use_id)
                            # 再走原有 user 文本逻辑（用户在终端输入的内容）
                            for c in content:
                                if c.get("type") == "text":
                                    text = c["text"]
                                    break
                        text = unwrap_pasted(text)
                        if text.strip():
                            # 只 echo 真人消息（origin.kind == 'human'）。
                            # compact 摘要(isCompactSummary)、harness 注入([Your previous
                            # response had no visible output...])、[Request interrupted by user]
                            # 等都是 origin=None 的非真人条目 —— 永久 echo 会污染 topic，静默跳过。
                            _origin = event.get("origin") or {}
                            _is_human = isinstance(_origin, dict) and _origin.get("kind") == "human"
                            # 来源是 TG → TG 端已有用户气泡，skip 避免重复
                            # 来源是 web/终端真人 → 在 TG 永久显示 👤，保证 3 端历史一致
                            from_tg = _consume_tg_input(topic_id, text)
                            recovered_tg = _consume_recovered_input(path, text, event_end)
                            receipt = None
                            if cwd and not event.get('isCompactSummary') and not event.get('isMeta'):
                                from src import cli_delivery
                                receipt = cli_delivery.accept(chat_id, topic_id, cwd, backend, path,
                                                              event_end - len(raw_line), text)
                                if receipt is not None:
                                    log.info("[receipt] accepted message=%s native_session=%s", receipt, session_id)
                                    if chat_id < 0 and topic_id:
                                        liveness.note_user_message(topic_id, receipt)
                                        asyncio.create_task(liveness.react(_bot, chat_id, receipt, "👀"))
                            if _is_human and not from_tg and not recovered_tg and receipt is None:
                                liveness.note_activity(topic_id)
                                try:
                                    for chunk in split_user_message(text):
                                        await _tg_send(
                                            chat_id=chat_id,
                                            message_thread_id=topic_id,
                                            text=chunk,
                                            parse_mode=None,
                                        )
                                except Exception as e:
                                    log.warning(f"[watcher] user echo 发送失败: {e}")

                    elif event_type == "assistant":
                        content = event.get("message", {}).get("content", [])
                        for block in content:
                            if block.get("type") == "text":
                                text = block.get("text", "").strip()
                                if text:
                                    from src.telegram_ui import drafts
                                    await drafts.pause(topic_id)
                                    liveness.note_activity(topic_id)  # 状态卡之后有了正式回复
                                    from src.image_delivery import send_linked_attachments
                                    await send_linked_attachments(
                                        _bot, text,
                                        terminal_sessions.get(session_id, {}).get("cwd", ""),
                                        chat_id, topic_id,
                                    )
                                    # Claude 出真正的回复了 → 停掉注入路径的 typing
                                    try:
                                        from src.bot import stop_typing
                                        stop_typing(topic_id)
                                    except Exception:
                                        pass
                                    chunks = split_message(text, render=True)
                                    # 每轮首条 assistant text quote-reply 到触发的用户消息；后续 chunk 不 quote
                                    reply_to = _consume_tg_reply(topic_id)
                                    for index, (rendered, raw) in enumerate(chunks):
                                        send_kwargs = dict(
                                            chat_id=chat_id, message_thread_id=topic_id,
                                            text=f"✦ {rendered}",
                                            parse_mode="HTML",
                                        )
                                        if index == 0 and chat_id > 0 and topic_id:
                                            from src.bot import cli_keyboard
                                            send_kwargs["reply_markup"] = cli_keyboard(cwd, topic_id, transcript_path=path)
                                        if reply_to:
                                            send_kwargs["reply_to_message_id"] = reply_to
                                            reply_to = None  # 只用一次
                                        try:
                                            await _tg_send(**send_kwargs)
                                        except Exception as e:
                                            log.warning(f"[watcher] HTML 发送失败: {e}")
                                            from telegram.error import BadRequest
                                            if isinstance(e, BadRequest):
                                                fb = {**send_kwargs, "text": f"✦ {raw}"}
                                                fb.pop("parse_mode", None)
                                                await _tg_send(**fb)
                                            else:
                                                try:
                                                    await _tg_send(
                                                        **send_kwargs,
                                                        read_timeout=30,
                                                        connect_timeout=15,
                                                    )
                                                except Exception:
                                                    fb = {**send_kwargs, "text": f"✦ {raw}"}
                                                    fb.pop("parse_mode", None)
                                                    await _tg_send(**fb)
                                    if backend == "codex" and event.get("phase") == "commentary":
                                        from src.bot import start_typing
                                        start_typing(_bot, chat_id, topic_id)
                            elif block.get("type") == "tool_use":
                                tname = block.get("name", "?")
                                tinput = block.get("input", {}) or {}
                                tid = block.get("id", "")
                                # Codex 公共日志只在 CommandExecution 完成后才写 item_completed；
                                # 这不是“工具开始”，不能把已结束的命令显示成仍在运行。
                                if block.get("completed"):
                                    continue
                                # AskUserQuestion → 转 TG inline keyboard（阶段1: 单问单选）
                                if tname == "AskUserQuestion":
                                    try:
                                        if await _offer_menu(chat_id, topic_id, session_id, tid, tinput):
                                            continue  # 已接管，不再走原工具展示
                                    except Exception as e:
                                        log.warning(f"[menu] offer 失败: {e}")
                                # 白名单：抓原图路径供 tool_result 阶段读取真图
                                cand: str | None = None
                                if tname == "mcp__Playwright__browser_take_screenshot":
                                    cand = tinput.get("filename")
                                elif tname in ("Read", "Write", "MultiEdit", "NotebookEdit"):
                                    cand = tinput.get("file_path")
                                if tid and cand:
                                    abs_p = _abs_image_path(cand)
                                    if abs_p:
                                        tool_use_image_paths[tid] = abs_p
                                desc = format_tool_use(tname, tinput)
                                from src.renderer import tool_card_line
                                if not await liveness.on_tool(topic_id, tool_card_line(tname, tinput), tid):  # 进状态卡
                                    await send_ephemeral(
                                        _bot, chat_id,
                                        desc,
                                        message_thread_id=topic_id,
                                    )
                except Exception as e:
                    log.error(f"[watcher] TG 发送失败: {e}", exc_info=True)

    except asyncio.CancelledError:
        pass
    except Exception as e:
        log.error(f"[watcher] error: {e}")
    finally:
        save_watch_offset(path, processed_pos)
        log.info(f"[watcher] stop session={session_id}")


async def handle_session_stop(request: web.Request) -> web.Response:
    """终端 Claude 一轮结束（不是进程退出）"""
    data = await request.json()
    session_id = data.get("session_id")
    stop_reason = data.get("stop_reason", "")

    log.info(f"[session_stop] session={session_id} reason={stop_reason}")

    # 兜底：本轮结束 → 停掉注入路径的 typing（防止 assistant 无文本块的边缘情况）
    info = terminal_sessions.get(session_id)
    if info and info.get("topic_id"):
        try:
            from src.bot import stop_typing
            stop_typing(info["topic_id"])
            liveness.turn_finished(info["topic_id"])
        except Exception:
            pass

    # 不移除 session，不杀 watcher
    # Stop Hook 是每轮回复结束都会触发，不代表进程退出
    # Watcher 会通过文件监听继续工作

    return web.json_response({"ok": True})


async def handle_notification(request: web.Request) -> web.Response:
    """Claude 输出通知 → 转发到 TG"""
    data = await request.json()
    session_id = data.get("session_id")
    message = data.get("message", "")
    title = data.get("title", "")

    if not message:
        return web.json_response({"ok": True})

    log.info(f"[notification] session={session_id} title={title} msg={message[:80]}")

    info = terminal_sessions.get(session_id)
    if not info or not _bot:
        return web.json_response({"ok": True})

    try:
        import html
        from src.renderer import send_ephemeral
        text = html.escape(message[:4000])
        if title:
            text = f"<b>{html.escape(title)}</b>\n{text}"
        await send_ephemeral(
            _bot, info["chat_id"],
            text,
            message_thread_id=info["topic_id"],
        )
    except Exception as e:
        log.warning(f"[notification] TG 发送失败: {e}")

    return web.json_response({"ok": True})


async def handle_permission(request: web.Request) -> web.Response:
    """工具权限审批 → TG 按钮 → 等用户点击 → 返回决策"""
    data = await request.json()
    session_id = data.get("session_id")
    tool_name = data.get("tool_name", "?")
    description = data.get("description", "")
    chat_id = data.get("chat_id")
    thread_id = data.get("thread_id")
    timeout = data.get("timeout", 120)
    is_terminal = not chat_id  # 没有 TELEGRAM_CHAT_ID → 终端会话

    # 终端会话从 terminal_sessions 获取 topic
    if not thread_id and session_id in terminal_sessions:
        info = terminal_sessions[session_id]
        chat_id = info["chat_id"]
        thread_id = info["topic_id"]

    if not _bot or not chat_id or not thread_id:
        # Bot 不可达 → 不干预，Claude 走默认权限
        return web.json_response({"decision": "allow"})

    request_id = str(uuid.uuid4())[:8]
    event = asyncio.Event()
    pending_permissions[request_id] = {"event": event, "decision": None, "msg": None}

    source_tag = "🖥️ 终端" if is_terminal else "🤖 Bot"
    log.info(f"[permission] req={request_id} tool={tool_name} source={source_tag} timeout={timeout}s")

    try:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        import html
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ 允许", callback_data=f"pa:{request_id}"),
            InlineKeyboardButton("❌ 拒绝", callback_data=f"pd:{request_id}"),
        ]])
        msg = await _bot.send_message(
            chat_id=int(chat_id),
            message_thread_id=int(thread_id),
            text=f"🔐 <b>权限请求</b> ({source_tag})\n\n{html.escape(description[:500])}",
            reply_markup=keyboard,
            parse_mode="HTML",
        )
        pending_permissions[request_id]["msg"] = msg
    except Exception as e:
        log.warning(f"[permission] TG 发送失败: {e}")
        pending_permissions.pop(request_id, None)
        return web.json_response({"decision": "allow"})

    # 等待用户决策
    try:
        await asyncio.wait_for(event.wait(), timeout=timeout)
        decision = pending_permissions[request_id]["decision"]
    except asyncio.TimeoutError:
        if is_terminal:
            # 终端会话超时 → fallback 到 CLI，更新 TG 消息
            decision = "fallback"
            try:
                await msg.edit_text("🔐 <b>权限请求</b> (⏰ 已超时，等待 CLI 处理)", parse_mode="HTML")
            except Exception:
                pass
        else:
            # Bot 会话超时 → deny
            decision = "deny"
            try:
                await msg.edit_text("🔐 <b>权限请求</b> (⏰ 超时自动拒绝)", parse_mode="HTML")
            except Exception:
                pass
    finally:
        pending_permissions.pop(request_id, None)

    log.info(f"[permission] req={request_id} decision={decision}")
    return web.json_response({"decision": decision})


async def handle_permission_callback(request_id: str, decision: str):
    """TG 按钮回调 → 唤醒等待的权限请求"""
    perm = pending_permissions.get(request_id)
    if perm:
        perm["decision"] = decision
        perm["event"].set()


async def handle_health(request: web.Request) -> web.Response:
    return web.json_response({
        "status": "ok",
        "terminal_sessions": len(terminal_sessions),
        "pending_permissions": len(pending_permissions),
        "sse_subscribers": {sid: len(qs) for sid, qs in _sse_subs.items() if qs},
    })


# ── Web client bus endpoints ─────────────────────────────────────────────────
async def handle_sessions_active(request: web.Request) -> web.Response:
    """GET /sessions/active — 列出当前活跃的终端会话。

    供 web 端展示会话列表。每条带 title / last_activity_at（JSONL mtime），
    前端按 last_activity_at 分组（今天/昨天/...），title 走 ChatGPT 风格。
    """
    import subprocess

    # 一次 tmux 调用拿 window_name 做默认 title 兜底
    pane_window: dict[str, str] = {}
    try:
        cp = subprocess.run(
            ["tmux", "list-panes", "-a", "-F", "#{pane_id}\t#{window_name}"],
            capture_output=True, text=True, timeout=2,
        )
        for line in (cp.stdout or "").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                pane_window[parts[0]] = parts[1]
    except Exception:
        pass

    sessions = []
    for sid, info in terminal_sessions.items():
        cwd = info.get("cwd", "")
        pane = info.get("tmux_pane", "")
        window_name = pane_window.get(pane, "")
        # title 优先级：看起来像人起的 window_name > "项目名 · #短sid"
        # 排除 fish/zsh/bash 这种 shell 名；排除 "2.1.114" 这种版本号；排除带 [tmux] 字样
        wn_looks_human = bool(window_name) and not (
            window_name in ("fish", "zsh", "bash", "sh", "node", "python", "claude")
            or all(c.isdigit() or c == "." for c in window_name)
            or "[tmux]" in window_name
            or window_name.startswith("kin-")  # 我们自动生成的默认 name
        )
        if wn_looks_human:
            title = window_name
        else:
            title = f"{Path(cwd).name} · #{sid[:8]}"
        # last_activity_at：取 JSONL 文件 mtime
        transcript_path = info.get("transcript_path", "")
        last_activity = 0.0
        if transcript_path:
            try:
                last_activity = Path(transcript_path).stat().st_mtime
            except Exception:
                pass
        sessions.append({
            "session_id": sid,
            "cwd": cwd,
            "project": Path(cwd).name if cwd else "",
            "title": title,
            "tmux_pane": pane,
            "model": info.get("model", ""),
            "backend": info.get("backend", "claude"),
            "permission_mode": info.get("permission_mode"),
            "topic_id": info.get("topic_id"),
            "subscribers": len(_sse_subs.get(sid, [])),
            "last_activity_at": last_activity,
        })
    return web.json_response({"sessions": sessions})


async def handle_events_stream(request: web.Request) -> web.StreamResponse:
    """GET /events/stream?session_id=...&replay=1

    SSE 长连接。先回放最近事件（如果 replay=1），再实时推流。
    每 15s 一个 keepalive comment 防代理掐断。
    """
    session_id = request.query.get("session_id", "").strip()
    if not session_id:
        return web.json_response({"error": "session_id required"}, status=400)

    replay = request.query.get("replay", "1") not in ("0", "false", "no")

    resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # nginx 别缓
        },
    )
    await resp.prepare(request)
    await resp.write(b": connected\n\n")

    # 把这个订阅者挂上
    q: asyncio.Queue = asyncio.Queue(maxsize=500)
    _sse_subs[session_id].append(q)
    log.info(f"[sse] subscribe session={session_id[:12]} total_subs={len(_sse_subs[session_id])}")

    async def _send_event(ev: dict):
        payload = json.dumps(ev, ensure_ascii=False)
        await resp.write(f"data: {payload}\n\n".encode("utf-8"))

    try:
        # 回放：让刚连上的 web 端看到最近 200 条历史
        if replay:
            history = list(_event_replay.get(session_id, []))
            for ev in history:
                await _send_event(ev)
            await resp.write(b": replay-done\n\n")

        # 实时推流
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=15.0)
                await _send_event(ev)
            except asyncio.TimeoutError:
                # keepalive
                await resp.write(b": ping\n\n")
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    except Exception as e:
        log.warning(f"[sse] stream error: {e}")
    finally:
        try:
            _sse_subs[session_id].remove(q)
        except ValueError:
            pass
        log.info(f"[sse] unsubscribe session={session_id[:12]} remaining={len(_sse_subs.get(session_id, []))}")

    return resp


async def handle_session_input(request: web.Request) -> web.Response:
    """POST /sessions/{id}/input — body={"text": "..."}

    通过 tmux send-keys 把用户文本注入终端 Claude 的输入。
    复用 bot._inject_tmux，与 TG → 终端的链路完全一致。
    """
    session_id = request.match_info["id"]
    info = terminal_sessions.get(session_id)
    if not info:
        return web.json_response({"error": "session not found"}, status=404)

    if backends.get_backend(info["cwd"]) != info.get("backend", "claude"):
        return web.json_response({"error": "inactive backend; refresh sessions"}, status=409)
    pane = info.get("tmux_pane")
    if not pane:
        return web.json_response({"error": "non-interactive session (no tmux pane)"}, status=400)

    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid JSON body"}, status=400)

    text = (data.get("text") or "").rstrip("\n")
    if not text:
        return web.json_response({"error": "text required"}, status=400)

    # 懒导入避免循环
    from src.bot import _inject_tmux, _project_locks
    try:
        async with _project_locks.setdefault(info["cwd"], asyncio.Lock()):
            if backends.get_backend(info["cwd"]) != info.get("backend", "claude"):
                return web.json_response({"error": "inactive backend"}, status=409)
            if not await backends.pane_processes(pane, info.get("backend", "claude")):
                return web.json_response({"error": "terminal is no longer running"}, status=409)
            await _inject_tmux(pane, text)
    except Exception as e:
        log.warning(f"[web-input] inject fail: {e}")
        return web.json_response({"error": f"inject failed: {e}"}, status=500)

    log.info(f"[web-input] session={session_id[:12]} pane={pane} text={text[:60]!r}")
    return web.json_response({"ok": True})


def create_api_app() -> web.Application:
    app = web.Application(client_max_size=2 * 1024 * 1024)
    from src import agent_sessions
    app.router.add_get("/agent/sessions", agent_sessions.handle_list)
    app.router.add_get("/agent/sessions/{id}", agent_sessions.handle_status)
    app.router.add_get("/agent/sessions/{id}/feedback", agent_sessions.handle_feedback)
    app.router.add_post("/agent/sessions/{id}/messages", agent_sessions.handle_send)
    async def native_tools(request):
        if agent_sessions.hub is None:
            return web.json_response({'error':'Native collaboration adapter is not enabled'},status=503)
        return await agent_sessions.hub.native_request(request)
    app.router.add_post('/agent/native',native_tools)
    if WORKER_ROLE != 'guardian':
        from src.node_agent.relay import add_routes as node_routes
        node_routes(app)
    from src import browser_pool
    browser_pool.add_routes(app)
    # Hook callbacks
    app.router.add_post("/session_start", handle_session_start)
    app.router.add_post("/session_stop", handle_session_stop)
    app.router.add_post("/notification", handle_notification)
    app.router.add_post("/permission", handle_permission)
    # Web client bus (read-only + input passthrough)
    app.router.add_get("/sessions/active", handle_sessions_active)
    app.router.add_get("/events/stream", handle_events_stream)
    app.router.add_post("/sessions/{id}/input", handle_session_input)
    # Common
    app.router.add_get("/health", handle_health)
    return app


async def start_api_server():
    app = create_api_app()
    runner = web.AppRunner(app)
    await runner.setup()
    if os.getenv("CODE_ANYWHERE_PRIVATE_API") == "1":
        from src.config import IPC_DIR
        IPC_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        if IPC_DIR.stat().st_mode & 0o077:
            raise PermissionError("Private API requires an owner-only IPC directory")
        address = str(IPC_DIR / f"{WORKER_ROLE}-api.sock")
        site = web.UnixSite(runner, address)
    else:
        address = f"http://127.0.0.1:{BOT_PORT}"
        site = web.TCPSite(runner, "127.0.0.1", BOT_PORT)
    await site.start()
    log.info("[api] HTTP 服务启动 %s", address)

    # 私聊先从磁盘认领卡片，避免 watcher 恢复时新发。等终端绑定恢复后，再判断旧卡是否应清理。
    from src import liveness
    monitor = liveness.Monitor(_bot, config.CHAT_ID) if _bot and config.CHAT_ID else None
    await _recover_active_sessions()
    global _binding_recovery_task, _liveness_task
    if monitor:
        _liveness_task = asyncio.create_task(monitor.run(), name='ca:liveness')
    _binding_recovery_task = asyncio.create_task(_retry_watcher_bindings(), name='ca:watcher-recovery')


_binding_recovery_task: asyncio.Task | None = None
_liveness_task: asyncio.Task | None = None


async def retry_watcher_bindings_once() -> None:
    from src import watcher_recovery
    from src.bot import _find_pane_for_project, _project_locks
    for cwd, entry in watcher_recovery.pending().items():
        if projects.get_topic(cwd) != entry['topic_id'] or backends.get_backend(cwd) != entry['backend']:
            continue  # never route a pending reply into a reassigned Topic/backend
        async with _project_locks.setdefault(cwd, asyncio.Lock()):
            try:
                pane = await _find_pane_for_project(cwd)
                if pane:
                    await register_pane_watcher(pane, cwd, resume_saved=True, _attempts=1)
            except Exception:
                log.warning('[watcher-recovery] attachment deferred cwd=%s', cwd, exc_info=True)


async def _retry_watcher_bindings() -> None:
    while True:
        try:
            await retry_watcher_bindings_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('[watcher-recovery] retry failed; durable requests retained')
        await asyncio.sleep(2)


async def _recover_active_sessions():
    """Recover only selected native CLI processes, including Codex after restart."""
    if not _bot or not config.CHAT_ID:
        return
    from src.bot import _find_pane_for_project, _project_locks
    for topic_id, cwd in projects.all_bindings().items():
        async with _project_locks.setdefault(cwd, asyncio.Lock()):
            try:
                pane = await _find_pane_for_project(cwd)
                if pane:
                    await register_pane_watcher(pane, cwd, resume_saved=True)
            except Exception:
                log.exception("[recover] failed project=%s", cwd)
