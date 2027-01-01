"""Durably mirror logical Threads to Telegram Topics without replaying old history."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from telegram.error import BadRequest, Forbidden
from src import renderer

from .keyboard import session_keyboard

log = logging.getLogger(__name__)
PLACEHOLDER_TITLES = {'new conversation', 'new session', 'new thread', 'opencode', 'untitled', '新对话', '新会话'}


def conversation_title(*candidates):
    for candidate in candidates:
        title = ' '.join(candidate.split()) if isinstance(candidate, str) else ''
        if title and title.casefold() not in PLACEHOLDER_TITLES and not title.startswith('ses_'):
            return title
    return None


def topic_name(directory, title):
    project = Path(directory).name[:36]
    title = title or '新对话'
    suffix = f' · {project}' if project and title != project else ''
    return title[:128 - len(suffix)] + suffix


class TopicSync:
    def __init__(self, bot, client, store, chat_id, *, public_url='', interval=10):
        self.bot, self.client, self.store, self.chat_id = bot, client, store, chat_id
        self.public_url, self.interval = public_url.rstrip('/'), interval

    async def run(self):
        while True:
            try:
                await self.sync_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Thread Topic synchronization deferred (%s)', type(exc).__name__)
            await asyncio.sleep(self.interval)

    async def sync_once(self):
        if not self.chat_id:
            return
        threads = (await self.client.request('GET', '/ca/threads'))['data']
        for thread in threads:
            try:
                await self.sync_thread(thread)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Thread Topic not ready thread=%s error=%s', thread['id'], type(exc).__name__)

    async def sync_thread(self, thread):
        sid, tid = thread['canonical_sid'], thread['id']
        job = self.store.topic_job(tid)
        bound = next((t for t in self.store.threads() if t['session_id'] == sid), None)
        if bound:
            active = thread.get('active_sid', sid)
            key = f'thread-generation:{tid}:{active}'
            announce = active != sid and not self.store.sent(key)
            awaiting_title = bool(job and job['topic_id'] == bound['topic_id'] and job['title_pending'])
            if not announce and not awaiting_title:
                return
            info = await self.client.session(sid)
            if info.get('time', {}).get('archived'):
                return
            if announce:
                message = await self.bot.send_message(chat_id=bound['chat_id'], message_thread_id=bound['topic_id'],
                    text='已切换新会话。继续在此 Topic 聊天即可。')
                self.store.mark(key, message.message_id)
            title = conversation_title(info.get('title'), thread.get('title'))
            if awaiting_title and title and self.store.topic_job(tid)['title_pending']:
                try:
                    await self.bot.edit_forum_topic(chat_id=bound['chat_id'], message_thread_id=bound['topic_id'],
                        name=topic_name(thread['directory'], title))
                except BadRequest as exc:
                    if 'not modified' not in str(exc).lower() and 'topic_not_modified' not in str(exc).lower():
                        raise
                self.store.finish_topic_title(bound['topic_id'])
            return
        info = await self.client.session(sid)
        # The wizard owns its Topic and must finish model readiness first.
        if info.get('metadata', {}).get('code_anywhere_project_wizard') or info.get('time', {}).get('archived'):
            return
        if job and job['phase'] == 'creating':
            # A network/process failure can leave createForumTopic's result
            # unknown. Never blindly create a duplicate on restart.
            return
        title = conversation_title(info.get('title'), thread.get('title'))
        name = topic_name(thread['directory'], title)
        if not job or job['phase'] == 'pending':
            self.store.topic_phase(tid, 'creating')
            try:
                topic = await self.bot.create_forum_topic(chat_id=self.chat_id, name=name)
            except (BadRequest, Forbidden):
                self.store.topic_phase(tid, 'pending')
                raise
            self.store.topic_phase(tid, 'topic', topic.message_thread_id, title_pending=title is None)
            job = self.store.topic_job(tid)
        # Snapshot existing replies before binding. They remain in WebUI/history
        # but must not flood a newly discovered Topic on the next SSE reconnect.
        async for message in self.client.messages(sid):
            mid = message['id']
            parts = []
            if message['type'] == 'user':
                parts.append((f'{sid}:{mid}:user', '👤 ' + message.get('text', '')))
            elif message['type'] == 'assistant' and message.get('time', {}).get('completed'):
                texts = [p['text'] for p in message.get('content', []) if p['type'] == 'text']
                parts.extend((f'{sid}:{mid}:text:{i}', text) for i, text in enumerate(texts))
            elif message['type'] == 'idle':
                parts.append((f'{sid}:{mid}:terminal', '已停止。'))
            for key, text in parts:
                for index, _ in enumerate(renderer.split_message(text)):
                    self.store.mark(f'{key}:{index}')
                self.store.mark(key + ':files')
        self.store.bind(self.chat_id, job['topic_id'], sid, thread['directory'])
        self.store.topic_phase(tid, 'bound')
        await self.bot.send_message(chat_id=self.chat_id, message_thread_id=job['topic_id'],
            text=f"{name} 已就绪。直接在此 Topic 对话，后台更换会话后仍在这里继续。\n点「⏹ 中断」或发送 /stop 可停止当前会话。",
            reply_markup=await session_keyboard(self.client, sid))
