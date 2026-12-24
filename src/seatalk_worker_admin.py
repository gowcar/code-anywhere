"""Read-only SeaTalk Worker/ADS administration in the bound Telegram topic."""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from src import config, projects


PROJECT = str(Path(__file__).resolve().parents[2] / "digital-buddy-seatalk")
ADMIN_USER_ID = 1706605082
PAGE_SIZE = 8
_actions: dict[str, tuple[float, tuple]] = {}


def authorized(*, chat_id, thread_id, user_id, chat_type) -> bool:
    """One configured Telegram user, the existing chat and this project's topic."""
    return (chat_type in {"private", "supergroup"} and chat_id == config.CHAT_ID
            and thread_id is not None and thread_id == projects.get_topic(PROJECT)
            and config.ALLOWED_USERS == {ADMIN_USER_ID} and not config.ALLOW_ALL
            and user_id == ADMIN_USER_ID)


def _api(path: str) -> dict:
    origin = os.getenv("SEATALK_WORKER_ADMIN_URL", "https://st.buddy.shopee.io").rstrip("/")
    key = os.getenv("SEATALK_WORKER_ADMIN_KEY", "")
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment or not re.fullmatch(r"[a-fA-F0-9]{64}", key)
            or not path.startswith("/_internal/admin/workers")):
        raise RuntimeError("SeaTalk Worker admin API is not configured")
    try:
        response = httpx.get(origin + path, headers={"Authorization": "Bearer " + key,
                                                    "Accept": "application/json"},
                             timeout=8, follow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError("SeaTalk Worker admin API unavailable")
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError("Invalid admin response")
        return result
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError("SeaTalk Worker admin API unavailable") from exc


async def _get(path: str) -> dict:
    return await asyncio.to_thread(_api, path)


def _button(text: str, action: tuple) -> InlineKeyboardButton:
    if len(_actions) > 1000:
        now = time.monotonic()
        for old, (expires, _) in list(_actions.items()):
            if expires < now:
                _actions.pop(old, None)
    token = secrets.token_urlsafe(9)
    _actions[token] = (time.monotonic() + 600, action)
    return InlineKeyboardButton(text, callback_data="sw:" + token)


def _keyboard(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(rows)


def _time(value) -> str:
    if not isinstance(value, (int, float)) or value <= 0:
        return "未知"
    return datetime.fromtimestamp(value / 1000, timezone(timedelta(hours=8))).strftime("%m-%d %H:%M:%S SGT")


def _account_label(worker: dict) -> str:
    email = worker.get("accountEmail")
    if isinstance(email, str) and len(email) <= 254 and re.fullmatch(r"[^\s@]+@[^\s@]+", email):
        return email
    return "邮箱未记录" if worker.get("accountId") else "未绑定账号"


def _conversation_name(item: dict) -> str:
    kind = {"group": "群聊", "buddy": "单聊", "notice": "通知"}.get(item.get("type"), "会话")
    value = item.get("displayName")
    name = value.strip() if isinstance(value, str) else ""
    if not name or len(name) > 160 or name.isdecimal() or any(ord(char) < 32 or ord(char) == 127 for char in name):
        name = "未命名" + kind
    return name


def _conversation_label(item: dict) -> str:
    typ, cid = item.get("type", ""), str(item.get("id", ""))
    kind = {"group": "群聊", "buddy": "单聊", "notice": "通知"}.get(typ, "会话")
    name = _conversation_name(item)
    return f"{name} · {kind} ID {cid}"


def _conversation_button(item: dict) -> str:
    label = _conversation_label(item)
    if len(label) <= 60:
        return label
    typ, cid = item.get("type", ""), str(item.get("id", ""))
    kind = {"group": "群聊", "buddy": "单聊", "notice": "通知"}.get(typ, "会话")
    short_id = cid if len(cid) <= 24 else cid[:8] + "…" + cid[-8:]
    suffix = f" · {kind} ID {short_id}"
    return _conversation_name(item)[:60 - len(suffix)] + suffix


async def _list(page: int):
    data = await _get("/_internal/admin/workers")
    workers = data.get("workers", [])
    if not isinstance(workers, list):
        raise RuntimeError("Invalid Worker list")
    page = min(page, max(0, (len(workers) - 1) // PAGE_SIZE))
    selected = workers[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    lines = [f"SeaTalk Worker · {len(workers)} 个有效租约/本机候选 · 第 {page + 1} 页", f"查询：{_time(data.get('queriedAt'))}"]
    rows = []
    for worker in selected:
        wid = worker.get("id", "")
        scope = "本实例" if worker.get("local", True) else "其他实例"
        account = _account_label(worker)
        lines.append(f"• {account} · 账号 ID {worker.get('accountId') or '未绑定'} · {worker.get('phase') or '未知'} · {scope}")
        title = account if account not in {"邮箱未记录", "未绑定账号"} else f"账号 {worker.get('accountId') or '未绑定'}"
        rows.append([_button(title[:60], ("worker", wid))])
    if not selected:
        lines.append("暂无注册 Worker")
    nav = []
    if page:
        nav.append(_button("上一页", ("list", page - 1)))
    if (page + 1) * PAGE_SIZE < len(workers):
        nav.append(_button("下一页", ("list", page + 1)))
    if nav:
        rows.append(nav)
    rows.append([_button("刷新", ("list", page))])
    return "\n".join(lines), _keyboard(rows)


async def _worker(wid: str):
    from urllib.parse import quote
    data = await _get("/_internal/admin/workers/" + quote(wid, safe=""))
    worker = data.get("worker") or {}
    ads = data.get("ads") or {}
    snapshot = ads.get("snapshot") or {}
    connection = data.get("connection") or {}
    connection_text = ("其他实例持有，未直接核实" if connection.get("state") == "not-local"
                       else f"{connection.get('state') or '未知'} / {connection.get('phase') or '未知'}")
    lines = [f"账号：{_account_label(worker)} · ID {worker.get('accountId') or '未绑定'}", f"Worker：{worker.get('id')}",
             f"注册状态：{worker.get('phase') or '未知'}", f"上游连接：{connection_text}",
             f"ADS 切流门禁：{ads.get('state') or '无账号'}", f"快照会话：{snapshot.get('conversations', '未知')} · 观测 {_time(snapshot.get('observedAt'))}",
             f"同步更新：{_time((ads.get('sync') or {}).get('updatedAt'))}",
             f"查询：{_time(data.get('queriedAt'))}"]
    if ads.get("blockers"):
        lines.append("未就绪项：" + ", ".join(ads["blockers"][:8]))
    rows = [[_button("ADS 会话", ("sessions", wid, 0))], [_button("返回 Worker 列表", ("list", 0))]]
    return "\n".join(lines), _keyboard(rows)


async def _sessions(wid: str, page: int):
    from urllib.parse import quote
    data = await _get("/_internal/admin/workers/" + quote(wid, safe="") + f"/conversations?page={page}")
    worker = data.get("worker") or {}
    lines = [f"{_account_label(worker)} · ADS 会话 {data.get('total', 0)} · 第 {page + 1} 页",
             f"账号 ID {worker.get('accountId') or '未绑定'} · Worker {wid}",
             f"快照：{data.get('phase') or '未知'} · {_time(data.get('observedAt'))}"]
    rows = []
    if not data.get("available"):
        lines.append("ADS 暂不可用或 Worker 尚未绑定账号")
    for item in data.get("conversations", []):
        typ, cid = item.get("type", ""), str(item.get("id", ""))
        coverage = "快照外" if not item.get("inSnapshot", True) else "快照内"
        lines.append(f"• {_conversation_label(item)} · {coverage} · {item.get('messageCount', 0)} 条 · 最近 {_time(item.get('latestAt'))}")
        rows.append([_button(_conversation_button(item), ("conversation", wid, typ, cid, page))])
    nav = []
    if page:
        nav.append(_button("上一页", ("sessions", wid, page - 1)))
    if data.get("hasNext"):
        nav.append(_button("下一页", ("sessions", wid, page + 1)))
    if nav:
        rows.append(nav)
    rows.append([_button("返回 Worker", ("worker", worker.get("id") or wid))])
    return "\n".join(lines), _keyboard(rows)


async def _conversation(wid: str, typ: str, cid: str, page: int):
    return await _conversation_history(wid, typ, cid, page, (None,))


def _message_path(wid: str, typ: str, cid: str) -> str:
    from urllib.parse import quote
    return ("/_internal/admin/workers/" + quote(wid, safe="") + "/conversations/"
            + quote(typ, safe="") + "/" + quote(cid, safe=""))


def _message_line(item: dict) -> str:
    sender = str(item.get("sender") or "未知成员").replace("\n", " ")[:70]
    body = str(item.get("text") or "[内容不可用]")
    body = re.sub(r"[\x00-\x1f\x7f]+", " ", body).strip()
    if len(body) > 280:
        body = body[:280] + "…"
    thread = " · Thread 回复" if item.get("threadId") else ""
    return f"{_time(item.get('sentAt'))} · {sender}{thread}\n{body}"


async def _conversation_history(wid: str, typ: str, cid: str, page: int,
                                cursors: tuple[str | None, ...]):
    path = _message_path(wid, typ, cid)
    data, history_page = await asyncio.gather(
        _get(path), _get(path + "/messages" + ("?before=" + cursors[-1] if cursors[-1] else "")))
    page_messages = history_page.get("messages")
    if not isinstance(page_messages, list) or len(page_messages) > PAGE_SIZE:
        raise RuntimeError("Invalid SeaTalk history page")
    history = data.get("history") or {}
    group = data.get("groupSync") or {}
    worker = data.get("worker") or {}
    lines = [f"ADS 会话 {_conversation_label(data)}", f"账号：{_account_label(worker)} · ID {worker.get('accountId') or '未绑定'} · Worker {wid}",
             f"当前快照：{'包含' if data.get('inSnapshot') else '未包含'} · {_time(data.get('snapshotAt'))}",
             f"已存消息：{data.get('messages', 0)} · 最近 {_time(data.get('latestMessageAt'))}",
             f"历史覆盖：{('完整' if history.get('complete') else '未证实完整') if history else '未知'} · {_time(history.get('updatedAt'))}",
             f"历史目标观测：{_time(data.get('historyTargetAt'))}"]
    if group:
        lines.append(f"群同步：{'追平' if group.get('caughtUp') else '未追平'} · {_time(group.get('updatedAt'))}")
    lines.append(f"\n最近已存历史 · 第 {len(cursors)} 页 · 本页 {len(page_messages)} 条")
    if not page_messages:
        lines.append("暂无已存消息")
    for item in page_messages:
        lines.append(_message_line(item))
    if history.get("complete") is not True:
        lines.append("历史覆盖未证实完整")
    rows = []
    nav = []
    if len(cursors) > 1:
        nav.append(_button("较新", ("history", wid, typ, cid, page, cursors[:-1])))
    if history_page.get("hasMore") and history_page.get("nextBefore"):
        nav.append(_button("更早", ("history", wid, typ, cid, page,
                                  cursors + (history_page["nextBefore"],))))
    if nav:
        rows.append(nav)
    rows.append([_button("总结摘要（最近消息）", ("summary", wid, typ, cid, page, cursors))])
    rows.append([_button("返回会话列表", ("sessions", wid, page))])
    return "\n\n".join(lines), _keyboard(rows)


async def _summary(wid: str, typ: str, cid: str, page: int,
                   cursors: tuple[str | None, ...] = (None,)):
    from src.seatalk_conversation_summary import summarize
    path = _message_path(wid, typ, cid)
    history_page = await _get(path + "/messages?limit=30")
    messages = history_page.get("messages", [])
    if not isinstance(messages, list):
        raise RuntimeError("Invalid SeaTalk history")
    summary = await asyncio.to_thread(summarize, messages)
    coverage = "历史覆盖未证实完整" if history_page.get("historyComplete") is not True else ""
    lines = [f"{_conversation_label(history_page)} · 最近 {len(messages)} 条已存消息摘要", summary]
    if coverage:
        lines.append(coverage)
    return "\n\n".join(lines), _keyboard([
        [_button("返回会话历史", ("history", wid, typ, cid, page, cursors))],
        [_button("返回会话列表", ("sessions", wid, page))]])


async def _render(action: tuple):
    kind, *args = action
    if kind == "list":
        return await _list(*args)
    if kind == "worker":
        return await _worker(*args)
    if kind == "sessions":
        return await _sessions(*args)
    if kind == "conversation":
        return await _conversation(*args)
    if kind == "history":
        return await _conversation_history(*args)
    if kind == "summary":
        return await _summary(*args)
    raise ValueError("Invalid Worker action")


async def cmd_workers(update, context):
    message = update.effective_message
    if not authorized(chat_id=message.chat_id, thread_id=message.message_thread_id,
                      user_id=update.effective_user.id, chat_type=message.chat.type):
        return
    try:
        text, markup = await _list(0)
    except RuntimeError:
        await message.reply_text("SeaTalk Worker 后台暂不可用；请稍后重试。")
        return
    await message.reply_text(text, reply_markup=markup)


async def handle_callback(update) -> bool:
    query = update.callback_query
    if not isinstance(query.data, str) or not query.data.startswith("sw:"):
        return False
    message = query.message
    if not message or not authorized(chat_id=message.chat_id, thread_id=message.message_thread_id,
                                     user_id=query.from_user.id, chat_type=message.chat.type):
        await query.answer("此话题无权限", show_alert=True)
        return True
    token = query.data[3:]
    entry = _actions.get(token)
    if not entry or entry[0] < time.monotonic():
        await query.answer("按钮已过期，请重新发送 /workers", show_alert=True)
        return True
    await query.answer()
    try:
        text, markup = await _render(entry[1])
        await query.edit_message_text(text, reply_markup=markup)
    except (RuntimeError, ValueError):
        await message.reply_text("Worker 状态已变化或后台暂不可用；请重新发送 /workers。")
    return True
