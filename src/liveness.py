"""会话运行状态可见性：话题名状态符号、运行中状态卡、疑似卡住告警。

每 POLL 秒读一次各项目终端屏幕与会话日志：
- 判定 running / waiting（等审批或回答）/ retrying（API 重试）/ idle；
- “还活着”只认真实进展：token 数、会话日志大小、屏幕内容（去掉计时行）有变化。
  计时在模型接口卡住时也会走，不能当作进展；
- running 超过 STALL 秒无进展判为 stalled，告警一次，恢复后改成“已恢复”。
"""
import asyncio
import hashlib
import html
import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from src.config import STATE_ROOT as PROJECT_ROOT

log = logging.getLogger("code-anywhere.liveness")

POLL = 10            # 采样间隔（秒）
CARD_AFTER = 15      # 一轮超过这么久才出状态卡，快速回答不打扰
CARD_EVERY = 15      # 没有工具调用时（如长时间思考）状态卡的刷新间隔
MOVE_EVERY = 45      # 状态卡挪到底部（删旧发新）的最小间隔，太频繁会触发 TG 限流
TOOL_LINES = 4       # 卡片里滚动显示的最近动作条数
BUDGET = 15          # 状态卡每分钟最多占用的 TG 调用次数；撞上限流会整体暂停，正式回复遇限流会等待重发
SPINNER = "◐◓◑◒"
PRIVATE_CARD_EVERY = 8   # 私聊模式：没有工具动作时卡片的刷新间隔
STALL = 300          # 运行中无进展超过这么久判为疑似卡住
TITLE_STABLE = 20    # 状态稳定这么久才改话题名
TITLE_GAP = 60       # 同一话题两次改名的最小间隔
NAMES_FILE = PROJECT_ROOT / ".topic-names.json"
CARDS_FILE = PROJECT_ROOT / ".liveness-cards.json"  # 只存话题与卡片 ID，供 Worker 重启恢复

EMOJI = {"running": "🟢", "waiting": "🟡", "retrying": "🔴", "stalled": "🔴", "idle": ""}
_KNOWN_PREFIX = re.compile(r"^(?:🟢|🟡|🔴|🟠|⚪)\s*|\s*(?:🟢|🟡|🔴|🟠|⚪)$")


# ---------------------------------------------------------------- 屏幕解析（纯函数）

@dataclass
class Snapshot:
    state: str = "idle"          # running / waiting / retrying / idle
    elapsed: str = ""            # CLI 自报的本轮用时，如 "3m 12s"
    tokens: str = ""             # 如 "↓ 51.3k"
    context: str = ""            # 如 "58%" 已用 / "97% 剩余"
    detail: str = ""             # retrying 等状态的原因
    fingerprint: str = ""        # 去掉计时/状态栏后的屏幕摘要，用于判断进展
    total_out: int = 0           # Codex：会话累计输出 token（屏幕上没有，取自会话日志），用来算本轮用量
    terminal_active: int = 0     # Codex 屏幕明确报告的后台终端命令数


_CLAUDE_SPINNER = re.compile(r"^\s*\S\s+(\S+…)\s*\(([^)]*)\)", re.MULTILINE)
_CLAUDE_CONTEXT = re.compile(r"(\d+)% \(\d+K/\d+K\)")
_CODEX_WORKING = re.compile(r"Working \(([^•)]+?)\s*•")
_CODEX_CONTEXT = re.compile(r"(\d+)% context left")
_CODEX_TERMINALS = re.compile(r"(\d+) background terminals? running")
_TOKENS = re.compile(r"([↓↑])\s*([\d.]+k?)\s*tokens")
_RETRY = re.compile(r"(?:Retrying in \d+\s*\w*.*?|Reconnecting.*?|retrying.*?attempt \d+.*?)$", re.IGNORECASE | re.MULTILINE)
_WAITING = ("Do you want to proceed", "Do you want to make this edit", "Enter to select", "Esc to cancel")
_VOLATILE = re.compile(r"\d+(?:\.\d+)?k?\s*tokens|\(\d+[hms][^)]*\)|\d+%|Working \([^)]*\)|\d+m \d+s|\d+s\b")


_NOISE = ("Tip:", "context left", "bypass permissions", "-- INSERT --", "esc to interrupt", "shift+tab")


def _fingerprint(screen: str) -> str:
    """屏幕的“实质内容”摘要。运行状态行的动词与动画符号、轮换的 Tip、状态栏会自己变，
    算进来就永远判不出卡住，所以整行排除；其余行再去掉计时、百分比等数字。"""
    lines = []
    for line in screen.splitlines():
        if (not line.strip() or _CLAUDE_SPINNER.match(line) or _CODEX_WORKING.search(line)
                or any(noise in line for noise in _NOISE) or _CLAUDE_CONTEXT.search(line)):
            continue
        lines.append(_VOLATILE.sub("", line))
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:16]


def parse_screen(screen: str, backend: str) -> Snapshot:
    snap = Snapshot(fingerprint=_fingerprint(screen))
    if retry := _RETRY.search(screen):
        snap.state, snap.detail = "retrying", retry.group(0).strip()[:120]
    if backend == "codex":
        if m := _CODEX_WORKING.search(screen):
            snap.state = snap.state if snap.state == "retrying" else "running"
            snap.elapsed = m.group(1).strip()
        if m := _CODEX_CONTEXT.search(screen):
            snap.context = f"剩余 {m.group(1)}%"
        if m := _CODEX_TERMINALS.search(screen):
            snap.terminal_active = int(m.group(1))
    else:
        if m := _CLAUDE_SPINNER.search(screen):
            snap.state = snap.state if snap.state == "retrying" else "running"
            inside = m.group(2)
            if t := re.search(r"(\d+h\s*)?(\d+m\s*)?\d+s", inside):
                snap.elapsed = t.group(0).strip()
            if t := _TOKENS.search(inside):
                snap.tokens = f"{t.group(1)} {t.group(2)}"
        if m := _CLAUDE_CONTEXT.search(screen):
            snap.context = f"已用 {m.group(1)}%"
    tail = "\n".join(screen.splitlines()[-25:])
    if snap.state == "idle" and any(marker in tail for marker in _WAITING):
        snap.state = "waiting"
    return snap


def codex_usage(path: str | None) -> tuple[int | None, int]:
    """Codex 屏幕上不显示 token 与上下文用量，从会话日志最后一条 token_count 取：(上下文已用 %, 累计输出 token)。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - (512 << 10)))
            tail = f.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return None, 0
    for line in reversed(tail.splitlines()):
        if '"token_count"' not in line:
            continue
        try:
            info = json.loads(line)["payload"]["info"]
            window = info.get("model_context_window") or 0
            used = info["last_token_usage"]["input_tokens"]
            return (round(used * 100 / window) if window else None), info["total_token_usage"]["output_tokens"]
        except (ValueError, KeyError, TypeError):
            continue
    return None, 0


def context_used(topic_id: int) -> int | None:
    topic = _topics.get(topic_id)
    value = topic.snapshot.context if topic else ""
    if match := re.fullmatch(r"(剩余|已用) (\d+)%", value):
        percent = int(match[2])
        return 100 - percent if match[1] == "剩余" else percent
    return None


def human_tokens(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def base_title(name: str) -> str:
    return _KNOWN_PREFIX.sub("", name).strip()


def titled(base: str, state: str) -> str:
    """状态灯放在名字末尾：放开头会被 Telegram 拿去当 Thread 图标，出现一大一小两个灯、还挡住字母图标。"""
    emoji = EMOJI.get(state, "")
    if not emoji:
        return base
    # 名字原样保留、不缩写（2026-10-23 用户：不能乱改名，名字过长由用户自己控制，点进去标题栏能看到灯）
    return f"{base} {emoji}"


def human_elapsed(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}秒"
    if seconds < 3600:
        return f"{seconds // 60}分{seconds % 60:02d}秒"
    return f"{seconds // 3600}小时{seconds % 3600 // 60:02d}分"


# ---------------------------------------------------------------- 每个话题的运行状态

@dataclass
class Topic:
    topic_id: int
    state: str = "idle"
    state_since: float = field(default_factory=time.time)
    turn_started: float | None = None
    last_progress: float = field(default_factory=time.time)
    progress_key: tuple = ()
    snapshot: Snapshot = field(default_factory=Snapshot)
    card_id: int | None = None
    card_activity: int = 0
    card_updated: float = 0.0
    card_posted: float = 0.0
    card_updating: bool = False          # 保持卡片移位/网络等待期间的展示归属
    frame: int = 0                       # 转圈动画帧：每次刷新换一帧，停了就说明没在刷新
    out_base: int = 0                    # Codex：本轮开始时的累计输出 token
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # 定时检查与工具事件可能同时到：防止各发一张卡
    alert_id: int | None = None
    title_applied_at: float = 0.0


_topics: dict[int, Topic] = {}
_activity: dict[int, int] = {}          # 群组话题里“正式消息”计数，用于卡片置底
_last_tool: dict[int, deque] = {}       # 每个话题最近几条工具动作 (描述, 时间)
_active_tools: dict[int, dict[str, tuple[str, float, int]]] = {}  # tool_use_id → (描述, 开始时间, 本轮步数)
_tool_count: dict[int, int] = {}         # 这一轮第几步
_monitor: "Monitor | None" = None
_names: dict[str, dict] | None = None


_user_msgs: dict[int, list[int]] = {}   # 本轮已送进会话、还没回应“完成”的用户消息


def note_user_message(topic_id: int, message_id: int) -> None:
    _user_msgs.setdefault(topic_id, []).append(message_id)


async def react(bot, chat_id: int, message_id: int, emoji: str) -> None:
    """在用户消息上点表情：不发新消息、不响通知，告诉用户“收到了 / 做完了”。"""
    from telegram import ReactionTypeEmoji
    try:
        await bot.set_message_reaction(chat_id=chat_id, message_id=message_id, reaction=[ReactionTypeEmoji(emoji)])
    except Exception as exc:
        log.debug("[liveness] 表情回应失败 msg=%s: %s", message_id, exc)


def turn_finished(topic_id: int) -> None:
    """一轮正常完成（Claude Stop 钩子 / Codex 回合结束）：把本轮的 👀 改成 👌。
    比等状态采样从 running 变 idle 更准——10 秒内答完的快速回合采样可能根本看不到 running。"""
    pending = _user_msgs.pop(topic_id, [])
    if pending and _monitor:
        for message_id in pending:
            asyncio.create_task(react(_monitor.bot, _monitor.chat_id, message_id, "👌"))


def note_activity(topic_id: int) -> None:
    if not _monitor or not _monitor.private_mode:
        _activity[topic_id] = _activity.get(topic_id, 0) + 1


def note_tool(topic_id: int, description: str, tool_id: str) -> None:
    """description 是渲染好的一行 HTML（renderer.tool_card_line），卡片里原样显示最新一条。"""
    description = description.replace("\n", " ").strip()
    started = time.time()
    step = _tool_count.get(topic_id, 0) + 1
    _last_tool.setdefault(topic_id, deque(maxlen=TOOL_LINES)).append((description, started))
    _active_tools.setdefault(topic_id, {})[tool_id] = (description, started, step)
    _tool_count[topic_id] = step


async def on_tool(topic_id: int, description: str, tool_id: str = "") -> bool:
    """工具动作进状态卡滚动显示，替代一条条单独发、几秒后删的消息。返回 False 时调用方照旧单独发。"""
    # 正常 watcher 都会给 tool_use_id；保留无 id 兼容旧调用与测试，但每次也要是独立条目。
    tool_id = tool_id or f"legacy:{_tool_count.get(topic_id, 0) + 1}"
    note_tool(topic_id, description, tool_id)
    if _monitor is None:
        return False
    await _monitor.tool_event(topic_id)
    return True


async def on_tool_finished(topic_id: int, tool_id: str) -> None:
    """收到 tool_result：只清对应工具；并行工具仍保留，全部结束后卡片立即显示无活动。"""
    active = _active_tools.get(topic_id)
    if not active or tool_id not in active:
        return
    active.pop(tool_id, None)
    if not active:
        _active_tools.pop(topic_id, None)
    if _monitor is not None:
        await _monitor.tool_finished_event(topic_id)


def _load_names() -> dict:
    global _names
    if _names is None:
        try:
            _names = json.loads(NAMES_FILE.read_text())
        except (OSError, ValueError):
            _names = {}
    return _names


def _save_names() -> None:
    tmp = NAMES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_names, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(NAMES_FILE)


def remember_topic_name(topic_id: int, name: str) -> None:
    """建话题时登记原始名称；改状态时只改前缀，不丢自定义的名字。"""
    names = _load_names()
    names[str(topic_id)] = {"base": base_title(name), "applied": name}
    _save_names()


def _save_cards() -> None:
    cards = {str(t.topic_id): t.card_id for t in _topics.values() if t.card_id}
    try:
        tmp = CARDS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cards))
        tmp.replace(CARDS_FILE)
    except OSError:
        log.warning("[liveness] 保存卡片编号失败", exc_info=True)


def _load_cards() -> dict[int, int]:
    try:
        cards = json.loads(CARDS_FILE.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(cards, dict):
        return {}
    return {int(tid): mid for tid, mid in cards.items()
            if tid.isdecimal() and int(tid) > 0 and type(mid) is int and mid > 0}


def draft_id(topic_id: int, frame: int = 0) -> int:
    """每次刷新换一个编号：同编号的更新会被客户端做“逐字打出”的动画，开头一变就从头重打，
    2.5 秒刷新一次时永远只显示出第一个字。换编号则直接整条替换。"""
    return topic_id * 1000 + frame % 1000 + 1


def has_status_card(topic_id: int) -> bool:
    topic = _topics.get(topic_id)
    return bool(topic and (topic.card_id or topic.card_updating) and topic.state != 'idle')


def card_text(topic: Topic, now: float, live: bool = False) -> str:
    snap = topic.snapshot
    # 草稿每 2～3 秒刷新，用自己的时钟让秒数持续走动；卡片刷新慢，用 CLI 自报的用时
    took = human_elapsed(now - (topic.turn_started or now)) if live else (snap.elapsed or human_elapsed(now - (topic.turn_started or now)))
    spinner = SPINNER[topic.frame % len(SPINNER)]
    head = {"running": f"{spinner} 正在处理", "retrying": "🔁 接口重试中", "stalled": "⚠️ 疑似卡住",
            "waiting": "🟡 等你审批或回答", "idle": "已就绪"}.get(topic.state, f"{spinner} 正在处理")
    # 只有一个主状态；没有真实工具活动时不再追加“空闲/暂无工具”等竞争性状态。
    # 第二行仅展示实际动作或需要用户关注的异常原因。
    # 以 HTML 发送：命令放进 <code>，否则 Telegram 会把 /home/... 这类路径识别成蓝色的 bot 命令链接
    facts = [x for x in (snap.tokens.replace(" tokens", "") if snap.tokens else "",
                         f"上下文{snap.context}" if snap.context else "") if x]
    lines = [html.escape(" · ".join([f"{head} · {took}", *facts]))]
    if topic.state in ("retrying", "stalled"):
        quiet = human_elapsed(now - topic.last_progress)
        lines.append(html.escape(f"{quiet}无进展" + (f"：{snap.detail}" if snap.detail else "")))
    active = _active_tools.get(topic.topic_id)
    if active:
        desc, at, step = next(reversed(active.values()))
        lines.append(f"{desc} · 第{step}步 · {human_elapsed(now - at)}前")
    elif snap.terminal_active:
        lines.append(f"⚡ {snap.terminal_active} 个终端命令执行中")
    return "\n".join(lines)


# ---------------------------------------------------------------- 主循环

class Monitor:
    def __init__(self, bot, chat_id: int):
        global _monitor
        self.bot, self.chat_id = bot, chat_id
        self.paused_until = 0.0  # TG 限流时暂停所有状态卡/改名调用，把额度让给正式回复
        self._flush: dict[int, asyncio.Task] = {}
        self._calls: deque = deque()
        # 私聊 Thread 在原消息上刷新，避免挪动状态卡产生新的未读消息。
        self.private_mode = int(chat_id) > 0
        self.card_every = PRIVATE_CARD_EVERY if self.private_mode else CARD_EVERY
        if self.private_mode:
            # Adopt persisted IDs before watcher recovery can publish progress.
            for topic_id, message_id in _load_cards().items():
                _topics.setdefault(topic_id, Topic(topic_id, state="unknown", card_id=message_id))
        _monitor = self

    def _min_gap(self) -> float:
        """同一张卡两次编辑的最小间隔：活跃卡越多越慢，整体控制在 TG 每分钟额度内。"""
        active = sum(1 for t in _topics.values() if t.card_id)
        return max(2.0, 1.5 * active) if self.private_mode else max(5.0, 4.0 * active)

    async def tool_event(self, topic_id: int, now: float | None = None):
        now = now or time.time()
        topic = _topics.setdefault(topic_id, Topic(topic_id))
        if topic.turn_started is None:  # 有工具调用就是在干活，不必等满 CARD_AFTER
            topic.turn_started, topic.last_progress = now, now
            topic.state, topic.state_since = "running", now
        topic.last_progress = now
        wait = topic.card_updated + self._min_gap() - now if topic.card_id else 0
        if self._paused():
            wait = max(wait, 10.0)  # 额度用完：动作先攒着，稍后合并进一次编辑
        if wait <= 0:
            await self.update_card(topic, now, force=True)
        elif topic_id not in self._flush or self._flush[topic_id].done():
            async def later():  # 节流期间的动作合并到下一次编辑
                await asyncio.sleep(wait)
                await self.update_card(topic, time.time(), force=True)
            self._flush[topic_id] = asyncio.create_task(later())

    async def tool_finished_event(self, topic_id: int, now: float | None = None):
        """工具结束也属于进展；立即刷新卡片，避免上一条命令看起来仍在执行。"""
        now = now or time.time()
        topic = _topics.get(topic_id)
        if not topic or topic.state == "idle":
            return
        topic.last_progress = now
        await self.update_card(topic, now, force=True)

    def _paused(self) -> bool:
        """限流暂停中，或本分钟额度已用完。"""
        now = time.time()
        while self._calls and now - self._calls[0] > 60:
            self._calls.popleft()
        return now < self.paused_until or len(self._calls) >= BUDGET

    def _spend(self):
        self._calls.append(time.time())

    def _note_error(self, exc: Exception):
        retry = getattr(exc, "retry_after", None)
        if retry:
            seconds = retry.total_seconds() if hasattr(retry, "total_seconds") else float(retry)
            self.paused_until = max(self.paused_until, time.time() + seconds + 5)
            log.warning("[liveness] TG 限流，暂停 %.0f 秒", seconds + 5)

    async def run(self):
        if not self.private_mode:
            for message_id in _load_cards().values():
                await self._delete(message_id)
            _save_cards()
        # 重启前改过名的话题（如还挂着 🟢）先纳入检查，状态稳定后自动恢复
        for tid, entry in _load_names().items():
            if entry.get("applied") != entry.get("base"):
                _topics.setdefault(int(tid), Topic(int(tid), state="unknown"))
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("[liveness] tick failed")
            await asyncio.sleep(POLL)

    async def tick(self, now: float | None = None):
        from src import api_server, backends, projects
        now = now or time.time()
        seen = set()
        for sid, info in list(api_server.terminal_sessions.items()):
            topic_id, pane, cwd = info.get("topic_id"), info.get("tmux_pane"), info.get("cwd")
            if not topic_id or not pane or topic_id in seen or projects.get_path(topic_id) != cwd:
                continue
            backend = info.get("backend", "claude")
            if backends.get_backend(cwd) != backend:
                continue
            seen.add(topic_id)
            try:
                screen = await backends.command("tmux", "capture-pane", "-p", "-t", pane)
            except Exception:
                screen = ""
            snap = parse_screen(screen, backend) if screen else Snapshot()
            if backend == "codex":
                from src import turn_status
                # A commentary/tool transition may temporarily hide Working in
                # the TUI. Missing spinner is not a completed native turn.
                # After Worker restart, recover status from the durable store.
                native = info.get("turn_status") or turn_status.get(sid)
                if native.get("activity") == "retrying":
                    snap.state = "retrying"
                elif snap.state == "idle" and native.get("activity") in {"running", "error_pending"}:
                    snap.state = "running"
                pct, snap.total_out = codex_usage(info.get("transcript_path"))
                if pct is not None and not snap.context:
                    snap.context = f"已用 {pct}%"
            if any(p.get("session_id") == sid for p in _pending_permission_events()):
                snap.state = "waiting"
            restored = _topics.get(topic_id)
            if (not screen and snap.state == "idle" and restored
                    and restored.state == "unknown" and restored.card_id):
                continue  # 终端已绑定，但还没读到状态，保留旧卡到下一次采样
            size = _size(info.get("transcript_path"))
            await self.observe(topic_id, snap, size, now)
        for topic_id in list(_topics):
            if topic_id not in seen:
                await self.observe(topic_id, Snapshot(), 0, now)

    async def observe(self, topic_id: int, snap: Snapshot, size: int, now: float):
        topic = _topics.setdefault(topic_id, Topic(topic_id))
        key = (snap.tokens, size, snap.fingerprint)
        if key != topic.progress_key:
            topic.progress_key, topic.last_progress = key, now
        active = snap.state in ("running", "retrying")
        if topic.turn_started is None and (active or (snap.state == "waiting" and topic.card_id)):
            topic.turn_started, topic.last_progress = now, now
            topic.out_base = snap.total_out
        if snap.total_out and not snap.tokens:  # Codex：本轮输出 token = 累计 - 本轮开始时
            if not topic.out_base:
                topic.out_base = snap.total_out
            snap.tokens = f"↓ {human_tokens(snap.total_out - topic.out_base)}"
        state = snap.state
        if active and now - topic.last_progress >= STALL:
            state = "stalled"
        topic.snapshot = snap
        if state != topic.state:
            previous = topic.state
            topic.state, topic.state_since = state, now
            await self.on_change(topic, previous, now)
        if active or (state in ("stalled", "waiting") and topic.turn_started):
            await self.update_card(topic, now)
        await self.update_title(topic, now)

    async def on_change(self, topic: Topic, previous: str, now: float):
        log.info("[liveness] topic=%s %s → %s", topic.topic_id, previous, topic.state)
        if topic.state == "waiting":
            asyncio.create_task(self.offer_screen_menu(topic.topic_id))
        if topic.state == "stalled" and not topic.alert_id:
            await self.send_alert(topic, now)
        if previous == "stalled" and topic.state != "stalled" and topic.alert_id:
            await self._edit(topic.alert_id, "✅ 已恢复进展" if topic.state != "idle" else "✅ 这一轮已结束")
            topic.alert_id = None
        if topic.state == "idle":
            # update_card 可能正在“删旧卡→发新卡”的网络等待中。结束清理必须共用同一把锁，
            # 否则旧卡删完后，那个在途任务仍会把切 idle 前生成的“运行中”文本重新发出来。
            async with topic.lock:
                if topic.state != "idle":  # 等锁期间已经开始下一轮，不能清掉新一轮状态
                    return
                topic.turn_started = None
                _last_tool.pop(topic.topic_id, None)
                _active_tools.pop(topic.topic_id, None)
                _tool_count.pop(topic.topic_id, None)
                card_id, topic.card_id = topic.card_id, None
                _save_cards()
                if card_id:  # 正常结束：回答本身已说明完成，卡片删掉
                    await self._delete(card_id)
            for message_id in _user_msgs.pop(topic.topic_id, []):  # 这一轮做完：👀 → 👌
                await react(self.bot, self.chat_id, message_id, "👌")

    async def update_card(self, topic: Topic, now: float, force: bool = False):
        async with topic.lock:
            topic.card_updating = True
            try:
                await self._update_card(topic, now, force)
            finally:
                topic.card_updating = False

    async def _update_card(self, topic: Topic, now: float, force: bool):
        if not topic.turn_started or (not force and not topic.card_id and now - topic.turn_started < CARD_AFTER):
            return
        if topic.state == "idle" or self._paused():
            return
        # 群组的新消息可以触发卡片置底，私聊保留原消息 ID。
        move = (not self.private_mode and topic.card_id is not None
                and _activity.get(topic.topic_id, 0) != topic.card_activity
                and now - topic.card_posted >= MOVE_EVERY)
        if not force and not move and topic.card_id and now - topic.card_updated < max(self.card_every, self._min_gap()) \
                and topic.state == "running":
            return
        topic.frame += 1
        text = card_text(topic, now)
        if move:
            old_card = topic.card_id
            await self._delete(old_card)  # 后面有了新消息：删掉旧卡，在底部重发
            if topic.card_id == old_card:
                topic.card_id = None
            # 删除请求等待期间可能已经收到回合结束；这时绝不能再发旧的“运行中”文本。
            if topic.state == "idle" or not topic.turn_started:
                _save_cards()
                return
        inline = None if self.private_mode else buttons(topic.topic_id)
        if topic.card_id:
            if not await self._edit(topic.card_id, text, markup=inline):
                topic.card_id = None  # 卡片已不存在（被删或过旧）：下次重发
        else:
            new_card = await self._send(topic.topic_id, text, silent=True, markup=inline)
            # send_message 本身也会让出执行权；若期间切到 idle，立即删除刚发出的孤儿卡。
            if topic.state == "idle" or not topic.turn_started:
                if new_card:
                    await self._delete(new_card)
                _save_cards()
                return
            topic.card_id = new_card
            topic.card_posted = now
            topic.card_activity = _activity.get(topic.topic_id, 0)
            _save_cards()
        topic.card_updated = now
        if topic.card_id and self.private_mode:
            from src.telegram_ui import drafts
            await drafts.pause_placeholder(topic.topic_id)

    async def offer_screen_menu(self, topic_id: int, delay: float = 4.0):
        """选择题没变成 TG 按钮时，把屏上的题目和选项发过去。

        按钮靠会话日志里的 AskUserQuestion 生成；Claude 有时要等整条回复结束才把它写进日志，
        这期间 TG 只看得到“等你回答”，看不到题（2026-10-25 flower-ios）。
        """
        await asyncio.sleep(delay)  # 给日志里的题转成按钮留点时间，免得重复发
        from src import api_server, bot as bot_module
        if any(m.get("topic_id") == topic_id for m in api_server._pending_menus.values()):
            return
        pane = next((v.get("tmux_pane") for v in api_server.terminal_sessions.values()
                     if v.get("topic_id") == topic_id and v.get("tmux_pane")), None)
        if not pane:
            return
        screen = await bot_module._capture_pane(pane)
        if not bot_module.menu_open(screen):
            return
        await self._send(topic_id, "🟡 终端在等你回答选择题：\n" + screen_excerpt(screen, 24)
                         + "\n回复数字选择当前这一问的对应项；发其他文字会取消这道题，把你的话直接交给会话。",
                         silent=False)

    async def send_alert(self, topic: Topic, now: float):
        snap = topic.snapshot
        reason = snap.detail or "token、会话日志和屏幕内容都没有变化"
        text = (f"⚠️ 疑似卡住：已 {human_elapsed(now - topic.last_progress)} 没有进展\n原因线索：{html.escape(reason)}\n"
                "可以先看终端，确认后再决定是否中断。")
        inline = None if self.private_mode else buttons(topic.topic_id)
        topic.alert_id = await self._send(topic.topic_id, text, silent=False, markup=inline)

    async def update_title(self, topic: Topic, now: float):
        entry = _load_names().get(str(topic.topic_id))
        if entry is None:  # 不知道原名的话题（可能被手动改过名）一律不碰，免得冲掉自定义名字
            return
        wanted = titled(entry["base"], topic.state)
        # 话题名比卡片刷新重要且改得少：不受每分钟额度限制，只在真正限流时暂停
        if wanted == entry["applied"] or now - topic.state_since < TITLE_STABLE \
                or now - topic.title_applied_at < TITLE_GAP or time.time() < self.paused_until:
            return
        try:
            self._spend()
            await self.bot.edit_forum_topic(chat_id=self.chat_id, message_thread_id=topic.topic_id, name=wanted)
            entry["applied"], topic.title_applied_at = wanted, now
            _save_names()
        except Exception as exc:
            log.warning("[liveness] 改话题名失败 topic=%s: %s", topic.topic_id, exc)
            self._note_error(exc)
            topic.title_applied_at = now

    async def _send(self, topic_id: int, text: str, silent: bool, markup=None) -> int | None:
        try:
            self._spend()
            msg = await self.bot.send_message(chat_id=self.chat_id, message_thread_id=topic_id, text=text,
                                              disable_notification=silent, reply_markup=markup, parse_mode="HTML")
            return msg.message_id
        except Exception as exc:
            log.warning("[liveness] 发送失败 topic=%s: %s", topic_id, exc)
            self._note_error(exc)
            return None

    async def _edit(self, message_id: int, text: str, markup=None) -> bool:
        """返回 False 表示这条消息已经不存在，调用方应改为重发。"""
        try:
            self._spend()
            await self.bot.edit_message_text(chat_id=self.chat_id, message_id=message_id, text=text,
                                             reply_markup=markup, parse_mode="HTML")
        except Exception as exc:
            if "not found" in str(exc).lower() or "message_id_invalid" in str(exc).lower():
                return False
            if "not modified" not in str(exc):
                log.warning("[liveness] 编辑失败 msg=%s: %s", message_id, exc)
            self._note_error(exc)
        return True

    async def _delete(self, message_id: int):
        try:
            self._spend()
            await self.bot.delete_message(chat_id=self.chat_id, message_id=message_id)
        except Exception as exc:
            log.warning("[liveness] 删除失败 msg=%s: %s", message_id, exc)
            self._note_error(exc)


def buttons(topic_id: int):
    """Inline controls for group chats that use status messages as their entry point."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from src.telegram_ui import SCREEN_TEXT, STOP_TEXT
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(SCREEN_TEXT, callback_data=f"lv:shot:{topic_id}", style="primary"),
        InlineKeyboardButton(STOP_TEXT, callback_data=f"lv:abort:{topic_id}", style="danger"),
    ]])


def note_flood(seconds: float) -> None:
    """其他地方（正式回复）撞上限流时调用：状态卡整体暂停，把额度让出来。"""
    if _monitor:
        _monitor.paused_until = max(_monitor.paused_until, time.time() + seconds + 5)


def topic_for_stopped_draft(payload: dict) -> int | None:
    """stopped_message_generation 更新 → 话题 ID（优先用 message_thread_id，否则由 draft_id 反查）。"""
    thread = payload.get("message_thread_id")
    if thread:
        return int(thread)
    wanted = payload.get("draft_id")
    return wanted // 1000 if isinstance(wanted, int) and wanted >= 1000 else None


def note_abort(topic_id: int) -> int | None:
    """/abort 之后：卡片改成“已中断”保留（返回卡片 id 供调用方编辑），状态回到 idle。"""
    topic = _topics.get(topic_id)
    if not topic:
        return None
    _user_msgs.pop(topic_id, None)  # 被中断的保持 👀，不标“完成”
    _active_tools.pop(topic_id, None)
    card, topic.card_id, topic.turn_started = topic.card_id, None, None
    _save_cards()
    return card


def _size(path: str | None) -> int:
    try:
        return Path(path).stat().st_size if path else 0
    except OSError:
        return 0


def _pending_permission_events() -> list[dict]:
    from src import api_server
    return [p.get("event") or {} for p in api_server.pending_permissions.values()]


def screen_excerpt(screen: str, lines: int = 40) -> str:
    body = "\n".join(line.rstrip() for line in screen.splitlines() if line.strip())
    tail = "\n".join(body.splitlines()[-lines:])
    return f"<pre>{html.escape(tail[-3500:])}</pre>"
