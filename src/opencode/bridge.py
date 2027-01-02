"""Opt-in Telegram Threads backed by one independently managed OpenCode server."""
from __future__ import annotations

import asyncio
from collections import defaultdict
import hashlib
import json
import logging
from pathlib import Path
import aiohttp

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.ext import ApplicationHandlerStop, TypeHandler
from telegram.error import BadRequest

from src import renderer
from src.image_delivery import send_linked_attachments
from src.telegram_ui import PENDING_TEXT, PrivateDrafts, SCREEN_TEXT, STOP_TEXT, is_model_key

from .client import OpenCodeClient, OpenCodeError
from .store import Store, input_id
from .forms import Forms
from .keyboard import session_keyboard
from .topic_sync import TopicSync, conversation_title, topic_name

log = logging.getLogger("code-anywhere.opencode")
TERMINAL = {"session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"}


class Bridge:
    def __init__(self, bot, client: OpenCodeClient, store: Store, allowed_users: set[int], *, public_url="", internal_url="", chat_id=None):
        self.bot, self.client, self.store = bot, client, store
        self.allowed_users = allowed_users
        self.drafts = PrivateDrafts()
        self.ready = asyncio.Event()
        self.task = None
        self.outbox_task = None
        self.topic_task = None
        self.chat_id = chat_id
        self.input_lock = asyncio.Lock()
        self.public_url, self.internal_url = public_url, internal_url
        self.locks = defaultdict(asyncio.Lock)
        self.buffers = {}
        self.menu_options = {}
        self.albums = {}
        self.forms = Forms(self)

    def install(self, app):
        # Only durable opt-in bindings are intercepted; Guardian never loads this.
        app.add_handler(TypeHandler(Update, self.handle_update), group=-2)

    async def start(self):
        await self.client.__aenter__()
        self.task = asyncio.create_task(self.run(), name="ca:opencode-events")
        self.outbox_task = asyncio.create_task(self.retry_inputs(), name="ca:opencode-outbox")
        if self.chat_id:
            self.topic_task = asyncio.create_task(TopicSync(self.bot, self.client, self.store,
                self.chat_id, public_url=self.public_url).run(), name='ca:opencode-topic-sync')
        for key, messages in self.store.albums().items():
            chat_id, topic_id, _ = key.split(":", 2)
            thread = self.store.get(int(chat_id), int(topic_id))
            if thread:
                self.schedule_album(thread, key, None)

    async def close(self):
        tasks = [self.task, self.outbox_task, self.topic_task, *self.albums.values()]
        for task in tasks:
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in tasks if t), return_exceptions=True)
        await self.drafts.close()
        await self.client.__aexit__()
        self.store.close()

    def thread_for_session(self, session_id):
        return next((t for t in self.store.threads() if t["session_id"] == session_id), None)

    async def send(self, thread, text, **kwargs):
        message = await self.bot.send_message(chat_id=thread["chat_id"],
                                              message_thread_id=thread["topic_id"], text=text, **kwargs)
        log.info("OpenCode Telegram sent topic=%s message=%s", thread["topic_id"], message.message_id)
        return message

    async def text(self, thread, text, key, *, controls=False):
        for index, (rendered, plain) in enumerate(renderer.split_message(text)):
            part_key = f"{key}:{index}"
            if self.store.sent(part_key):
                continue
            markup = (await session_keyboard(self.client, thread['session_id'])
                      if controls and index == 0 and thread['chat_id'] > 0 else None)
            try:
                message = await self.send(thread, rendered, parse_mode="HTML", reply_markup=markup)
            except BadRequest as exc:
                if "parse" not in str(exc).lower():
                    raise
                message = await self.send(thread, plain, reply_markup=markup)
            self.store.mark(part_key, message.message_id)
        if not self.store.sent(key + ":files"):
            await send_linked_attachments(self.bot, text, thread["directory"],
                                          thread["chat_id"], thread["topic_id"])
            self.store.mark(key + ":files")

    async def flush_text(self, thread, message_id, ordinal, text):
        key = f"{thread['session_id']}:{message_id}:text:{ordinal}"
        await self.drafts.pause(thread["topic_id"])
        if text.strip():
            await self.text(thread, text, key, controls=True)
        self.buffers.pop((thread["session_id"], message_id, ordinal), None)

    async def echo_user(self, thread, message):
        # Inbox delivery also covers compaction/control records. They have no
        # user text and must never become an emoji-only Telegram message.
        text = message.get('text') or ''
        if (message.get('type') != 'user' or not text.strip()
                or self.store.is_own_input(message['id'])
                or (message.get('metadata') or {}).get('code_anywhere_internal')):
            return
        await self.text(thread, '👤 ' + text, f"{thread['session_id']}:{message['id']}:user")

    async def reconcile(self, thread):
        # Subscribe first, then reconcile. Durable receipts remove overlap between
        # HTTP history and queued live events, including text completed offline.
        async for message in self.client.messages(thread["session_id"]):
            if message["type"] == "user":
                await self.echo_user(thread, message)
            elif message["type"] == "assistant":
                # Running snapshots overlap queued volatile deltas, so only
                # completed text is reconciled into persistent output.
                completed = bool(message.get("time", {}).get("completed"))
                # v2 uses an ordinal per text fragment, independently of
                # reasoning/tool parts' positions in the message content array.
                ordinal = 0
                for part in message.get("content", []):
                    if part["type"] != "text":
                        continue
                    if completed:
                        await self.flush_text(thread, message["id"], ordinal, part["text"])
                    ordinal += 1
            elif message["type"] == "idle":
                await self.terminal_notice(thread, message["id"], message["outcome"])
        info = await self.client.session(thread["session_id"])
        times = info.get("time", {})
        if times.get("busy", 0) > times.get("idle", 0):
            self.drafts.begin(self.bot, thread["chat_id"], thread["topic_id"])
            partials = [text for (sid, _, _), text in self.buffers.items() if sid == thread["session_id"]]
            if partials:
                self.drafts.replace(thread["topic_id"], partials[-1])
        await self.pending_permissions(thread)
        await self.pending_forms(thread)

    async def run(self):
        delay = 1
        while True:
            try:
                async with self.client.events() as stream:
                    async for event in stream:
                        if event["type"] == "server.connected":
                            for thread in self.store.threads():
                                async with self.locks[thread["session_id"]]:
                                    await self.reconcile(thread)
                            self.ready.set()
                            await self.drain_inputs()
                            delay = 1
                            log.info("OpenCode events connected; threads=%s", len(self.store.threads()))
                        else:
                            await self.event(event)
                raise ConnectionError("OpenCode event stream closed")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.ready.clear()
                await self.drafts.close()
                # Never log HTTP response/model/config bodies or credentials.
                log.warning("OpenCode stream disconnected (%s); retry in %ss", type(exc).__name__, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)

    async def drain_inputs(self):
        async with self.input_lock:
            for item in self.store.pending():
                payload = json.loads(item["payload"])
                await self.client.prompt(item["session_id"], payload["text"], item["id"], files=payload.get("files"))
                self.store.accept(item["id"])

    async def retry_inputs(self):
        delay = 2
        while True:
            await asyncio.sleep(delay)
            if not self.ready.is_set():
                continue
            try:
                await self.drain_inputs()
                delay = 2
            except Exception as exc:
                log.warning("OpenCode input outbox retained (%s)", type(exc).__name__)
                delay = min(delay * 2, 30)

    async def event(self, event):
        kind, data = event["type"], event.get("data", {})
        thread = self.thread_for_session(data.get("sessionID") or data.get("form", {}).get("sessionID"))
        if not thread:
            return
        sid, tid = thread["session_id"], thread["topic_id"]
        async with self.locks[sid]:
            if kind == "session.execution.started":
                self.drafts.begin(self.bot, thread["chat_id"], tid)
            elif kind == "session.step.started":
                self.drafts.set_pending_text(tid, PENDING_TEXT)
            elif kind == "session.text.started":
                self.drafts.begin(self.bot, thread["chat_id"], tid)
                self.drafts.replace(tid, "")
            elif kind == "session.text.delta":
                key = (sid, data["assistantMessageID"], data["ordinal"])
                self.buffers[key] = self.buffers.get(key, "") + data["delta"]
                self.drafts.begin(self.bot, thread["chat_id"], tid)
                self.drafts.append(tid, data["delta"])
            elif kind == "session.text.ended":
                await self.flush_text(thread, data["assistantMessageID"], data["ordinal"], data["text"])
                self.drafts.begin(self.bot, thread["chat_id"], tid)
            elif kind == "session.inbox.delivered":
                if not self.store.is_own_input(data["inboxID"]):
                    message = (await self.client.request("GET", f"/api/session/{sid}/message/{data['inboxID']}"))["data"]
                    await self.echo_user(thread, message)
            elif kind == "permission.asked":
                await self.offer_permission(thread, data)
            elif kind == "form.created":
                await self.forms.offer(thread, data["form"])
            elif kind in TERMINAL:
                await self.drafts.pause(tid)
                # Preserve public partial output on cancellation; reasoning/tool
                # input events never reach text buffers or previews.
                for key, text in list(self.buffers.items()):
                    if key[0] == sid:
                        await self.flush_text(thread, key[1], key[2], text)
                if kind != "session.execution.succeeded":
                    # Upstream derives the durable idle message ID from the
                    # execution event ID. Reconciliation uses the same receipt.
                    if data.get("reason") != "shutdown":
                        message_id = event["id"].replace("evt_", "msg_", 1)
                        await self.terminal_notice(thread, message_id, "interrupted" if kind.endswith("interrupted") else "failed")
            elif kind == "session.tool.called":
                if thread["chat_id"] > 0:
                    self.drafts.set_pending_text(tid, "⚙️ OpenCode 正在调用工具")
                else:
                    await renderer.send_ephemeral(self.bot, thread["chat_id"], "⚙️ OpenCode 正在调用工具",
                                                   message_thread_id=tid)

    async def terminal_notice(self, thread, message_id, outcome):
        if outcome == "succeeded":
            return
        text = "已停止。" if outcome == "interrupted" else "OpenCode 执行失败，请检查 /status 或服务日志。"
        await self.text(thread, text, f"{thread['session_id']}:{message_id}:terminal", controls=True)

    async def pending_permissions(self, thread):
        result = await self.client.request("GET", f"/api/session/{thread['session_id']}/permission")
        for item in result.get("data", []) if isinstance(result, dict) else result:
            await self.offer_permission(thread, item)

    async def pending_forms(self, thread):
        result = await self.client.request("GET", f"/api/session/{thread['session_id']}/form")
        for item in result.get("data", []) if isinstance(result, dict) else result:
            await self.forms.offer(thread, item)

    async def offer_permission(self, thread, data):
        # A short local callback handle keeps Telegram's callback_data <=64 bytes.
        key = "p" + hashlib.sha256(data["id"].encode()).hexdigest()[:12]
        self.menu_options[key] = (thread["session_id"], data["id"])
        receipt = f"permission:{data['id']}"
        if self.store.sent(receipt):
            return
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("允许一次", callback_data=f"oc:{key}:once"),
            InlineKeyboardButton("拒绝", callback_data=f"oc:{key}:reject"),
        ]])
        message = await self.send(thread, f"OpenCode 请求权限：{data['action']}\n" + "\n".join(data.get("resources", []))[:2500],
                                  reply_markup=keyboard)
        self.store.mark(receipt, message.message_id)

    async def models(self, thread, query=None):
        result = await self.client.request("GET", "/api/model", params={"location[directory]": thread["directory"]})
        models = result.get("data", [])
        session = await self.client.session(thread["session_id"])
        current = session.get("model", {})
        rows = []
        for model in models:
            if model["providerID"] != current.get("providerID"):
                continue
            token = "m" + hashlib.sha256(f"{model['providerID']}/{model['id']}".encode()).hexdigest()[:12]
            self.menu_options[token] = {"id": model["id"], "providerID": model["providerID"]}
            rows.append([InlineKeyboardButton(model.get("name", model["id"]), callback_data=f"oc:{token}:model")])
        for variant in ["low", "medium", "high"]:
            rows.append([InlineKeyboardButton(f"Effort: {variant}", callback_data=f"oc:effort:{variant}")])
        text = f"OpenCode 模型：{current.get('providerID', '')}/{current.get('id', '')}\nEffort：{current.get('variant', '默认')}"
        await self.send(thread, text, reply_markup=InlineKeyboardMarkup(rows[:40]))

    async def status(self, thread):
        sid = thread['session_id']
        if self.ready.is_set():
            info = await self.client.session(sid)
            times = info.get('time') or {}
            activity = '正在处理' if (times.get('busy') or 0) > (times.get('idle') or 0) else '等待输入'
            name = topic_name(thread['directory'], conversation_title(info.get('title')))
            text = f"{name}\n状态：{activity}"
            if self.internal_url:
                text += f"\n内网：{self.internal_url}"
            if self.public_url:
                text += f"\n外网：{self.public_url}"
            text += f"\nOpenCode {info['id']}"
        else:
            text = "OpenCode 事件连接正在恢复；已保存的输入会自动重试。"
        if thread['chat_id'] > 0:
            markup = await session_keyboard(self.client, sid)
        else:
            from src.liveness import buttons
            markup = buttons(thread['topic_id'])
        await self.send(thread, text, reply_markup=markup)

    async def handle_update(self, update, context):
        message = update.effective_message
        stopped = (update.api_kwargs or {}).get("stopped_message_generation")
        chat = update.effective_chat
        tid = message.message_thread_id if message else None
        if stopped:
            chat_id = stopped.get("chat", {}).get("id")
            tid = stopped.get("message_thread_id") or stopped.get("draft_id", 0) // 1000
        else:
            chat_id = chat.id if chat else None
        thread = self.store.get(chat_id, tid) if chat_id and tid else None
        if not thread:
            target = self.store.archived_destination(chat_id, tid) if chat_id and tid else None
            if not target:
                return
            user = update.effective_user
            if user and (0 in self.allowed_users or user.id in self.allowed_users):
                if update.callback_query:
                    await update.callback_query.answer("本话题已归档，请进入当前项目。")
                elif message and (message.text or message.caption or message.effective_attachment):
                    await self.bot.send_message(chat_id=chat_id, message_thread_id=tid,
                                                text="本话题已归档，未执行请求。请前往 " + target)
            raise ApplicationHandlerStop
        user = update.effective_user
        if not stopped and (not user or (0 not in self.allowed_users and user.id not in self.allowed_users)):
            raise ApplicationHandlerStop
        command = ""
        try:
            if stopped:
                await self.stop(thread)
            elif (edit := getattr(message, 'forum_topic_edited', None)) and edit.name:
                self.store.finish_topic_title(tid)
            elif update.callback_query:
                query = update.callback_query
                if query.data in {'oc:stop:now', f"lv:abort:{thread['topic_id']}"}:
                    try:
                        await query.answer('正在中断当前会话')
                    except BadRequest:
                        pass
                    await self.stop(thread)
                elif query.data == f"lv:shot:{thread['topic_id']}":
                    command = '/screen'
                    try:
                        await query.answer()
                    except BadRequest:
                        pass
                    await self.status(thread)
                else:
                    async with self.locks[thread["session_id"]]:
                        await self.callback(thread, query)
            elif message and (message.text or message.caption or message.effective_attachment):
                text = message.text or message.caption or ""
                command = text.split(maxsplit=1)[0].split("@")[0] if text.startswith("/") else ""
                if command in {"/abort", "/stop"} or text == STOP_TEXT:
                    await self.stop(thread)
                elif command in {'/screen', '/status', '/sessions'} or text == SCREEN_TEXT:
                    command = '/screen' if text == SCREEN_TEXT else command
                    await self.status(thread)
                elif command == "/model" or (message.text and is_model_key(message.text)):
                    command = "/model"
                    await self.models(thread)
                elif command == "/permissions":
                    rows = [[InlineKeyboardButton(label, callback_data=f"oc:permissions:{value}")]
                            for label, value in [("只读", "read-only"), ("项目读写，命令需确认", "workspace"), ("全部允许", "full")]]
                    await self.send(thread, "设置 OpenCode 会话权限：", reply_markup=InlineKeyboardMarkup(rows))
                elif command:
                    await self.send(thread, "OpenCode 通道支持 /model、/permissions、/status、/stop（中断）；其他设置可在同一会话的 Web/CLI 操作。",
                                    reply_markup=await session_keyboard(self.client, thread['session_id']))
                elif text and await self.forms.text(thread, text):
                    pass
                elif message.media_group_id:
                    await self.collect_album(thread, message, context)
                else:
                    await self.input(thread, [message], context)
        except Exception as exc:
            log.warning("OpenCode Telegram operation failed (%s)", type(exc).__name__)
            if command in {'/model', '/permissions', '/screen', '/status', '/sessions'}:
                await self.send(thread, "查看会话失败，请稍后重试这条命令。")
            else:
                await self.send(thread, "OpenCode 操作失败。已保存的输入会在重连后接续，可用 /status 查看连接。")
        raise ApplicationHandlerStop

    async def stop(self, thread):
        # A debounced album must not restart work after Stop.
        prefix = f"{thread['chat_id']}:{thread['topic_id']}:"
        cancelled = []
        for key in set(self.albums) | set(self.store.albums()):
            if key.startswith(prefix):
                if task := self.albums.pop(key, None):
                    task.cancel()
                    cancelled.append(task)
                self.store.remove_album(key)
        await asyncio.gather(*cancelled, return_exceptions=True)
        async with self.locks[thread["session_id"]]:
            async with self.input_lock:
                # Serialize cancellation against retries so Stop cannot race a
                # saved prompt being sent immediately after interruption.
                for item in self.store.pending():
                    if item["session_id"] == thread["session_id"]:
                        self.store.accept(item["id"])
                try:
                    inbox = await self.client.request("GET", f"/api/session/{thread['session_id']}/inbox")
                    for item in inbox.get("data", []) if isinstance(inbox, dict) else inbox:
                        if item["type"] == "user":
                            await self.client.request("DELETE", f"/api/session/{thread['session_id']}/inbox/{item['id']}")
                    await self.client.interrupt(thread["session_id"])
                except (aiohttp.ClientError, TimeoutError, OpenCodeError):
                    await self.send(thread, "本地排队消息已取消；远端停止尚未确认，连接恢复后可用 /status 检查。")
                else:
                    await self.send(thread, '⏹ 中断请求已提交，当前会话的排队消息已取消。',
                                    reply_markup=await session_keyboard(self.client, thread['session_id']))
        await self.drafts.pause(thread["topic_id"])

    async def input(self, thread, messages, context):
        from src.bot import _download_attachment
        messages = sorted(messages, key=lambda m: m.message_id)
        message = messages[0]
        key = input_id(thread["chat_id"], thread["topic_id"], message.message_id)
        status = self.store.input_status(key)
        if status is not None:
            if status == 0 and self.ready.is_set():
                await self.drain_inputs()
            return True
        text = "\n".join(m.text or m.caption or "" for m in messages).strip()
        reply = message.reply_to_message
        if reply and (reply.text or reply.caption):
            text = f"[引用消息]\n{reply.text or reply.caption}\n[/引用消息]\n\n{text}"
        files = []
        for m in messages:
            if not m.effective_attachment:
                continue
            path, ext, error = await _download_attachment(m, context, thread["directory"])
            if error:
                await self.send(thread, error)
                return False
            if path:
                full = Path(thread["directory"]) / path
                text += f"\n附件：{path}"
                if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf"}:
                    files.append({"uri": full.as_uri(), "name": full.name})
        if not text and not files:
            return True
        self.store.enqueue(key, thread["session_id"], {"text": text, "files": files})
        if self.ready.is_set():
            self.drafts.begin(self.bot, thread["chat_id"], thread["topic_id"])
            async with self.locks[thread["session_id"]]:
                await self.drain_inputs()
        else:
            await self.drafts.pause(thread["topic_id"])
            await self.send(thread, "OpenCode 暂时离线，消息已保存；恢复后会自动继续。")
        return True

    async def collect_album(self, thread, message, context):
        key = f"{thread['chat_id']}:{thread['topic_id']}:{message.media_group_id}"
        # Persist Telegram file IDs before acknowledging an individual update.
        # A worker restart during the album debounce must not lose the photos.
        self.store.add_album_message(key, message.to_dict())
        self.schedule_album(thread, key, context)

    def schedule_album(self, thread, key, context):
        old = self.albums.get(key)
        if old:
            old.cancel()

        async def flush():
            try:
                await asyncio.sleep(1.2)
                messages = [Message.de_json(item, self.bot) for item in self.store.albums().get(key, [])]
                if messages:
                    if await self.input(thread, messages, context):
                        self.store.remove_album(key)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("OpenCode album retained for retry (%s)", type(exc).__name__)
                await self.send(thread, "相册已保存，处理失败；可重启 Runtime 重试。")
            finally:
                if self.albums.get(key) is asyncio.current_task():
                    self.albums.pop(key, None)

        self.albums[key] = asyncio.create_task(flush())

    async def callback(self, thread, query):
        try:
            await query.answer()
        except BadRequest as exc:
            # A valid queued update may outlive Telegram's callback-answer
            # window. Its authenticated selection still needs to be applied.
            reason = str(exc).lower()
            if "query is too old" not in reason and "query id is invalid" not in reason:
                raise
        fields = (query.data or "").split(":")
        if len(fields) != 3 or fields[0] != "oc":
            return
        _, token, value = fields
        sid = thread["session_id"]
        if token.startswith("f"):
            await self.forms.callback(thread, token, value)
        elif token == "effort":
            if value not in {"low", "medium", "high"}:
                return
            model = (await self.client.session(sid)).get("model", {})
            model["variant"] = value
            await self.client.request("POST", f"/api/session/{sid}/model", body={"model": model})
            await query.edit_message_text(f"OpenCode effort 已切换：{value}")
        elif token == "permissions":
            if value not in {"full", "workspace", "read-only"}:
                return
            rules = [{"action": "*", "resource": "*", "effect": "allow" if value == "full" else "ask"}]
            if value != "full":
                rules += [{"action": action, "resource": "*", "effect": "allow"} for action in ["read", "glob", "grep", "question"]]
                rules += [{"action": "edit", "resource": "*", "effect": "allow" if value == "workspace" else "deny"}]
                if value == "read-only":
                    rules += [{"action": action, "resource": "*", "effect": "deny"} for action in ["shell", "subagent", "execute"]]
            await self.client.request("PATCH", f"/api/session/{sid}", body={"permissions": rules})
            await query.edit_message_text(f"OpenCode 权限已切换：{value}")
        elif token.startswith("m"):
            model = self.menu_options.get(token)
            if not model:
                await self.models(thread)
                return
            await self.client.request("POST", f"/api/session/{sid}/model", body={"model": model})
            await query.edit_message_text(f"OpenCode 模型已切换：{model['providerID']}/{model['id']}")
        elif token.startswith("p"):
            target = self.menu_options.get(token)
            if not target or target[0] != sid:
                await self.pending_permissions(thread)
                return
            if value not in {"once", "reject"}:
                return
            await self.client.request("POST", f"/api/session/{sid}/permission/{target[1]}/reply", body={"decision": value})
            await query.edit_message_text("OpenCode 权限选择已提交。")
