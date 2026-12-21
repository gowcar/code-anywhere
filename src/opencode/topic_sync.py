"""Durably mirror logical Threads to Telegram Topics without replaying old history."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from telegram.error import BadRequest, Forbidden
from src import renderer

from .keyboard import session_keyboard

log = logging.getLogger(__name__)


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
        if any(t['session_id'] == sid for t in self.store.threads()):
            active = thread.get('active_sid', sid)
            key = f'thread-generation:{tid}:{active}'
            if active != sid and not self.store.sent(key):
                info = await self.client.session(sid)
                if not info.get('time', {}).get('archived'):
                    bound = next(t for t in self.store.threads() if t['session_id'] == sid)
                    message = await self.bot.send_message(chat_id=bound['chat_id'], message_thread_id=bound['topic_id'],
                        text='已切换新会话。继续在此 Topic 聊天即可。')
                    self.store.mark(key, message.message_id)
            return
        info = await self.client.session(sid)
        # The wizard owns its Topic and must finish model readiness first.
        if info.get('metadata', {}).get('code_anywhere_project_wizard') or info.get('time', {}).get('archived'):
            return
        job = self.store.topic_job(tid)
        if job and job['phase'] == 'creating':
            # A network/process failure can leave createForumTopic's result
            # unknown. Never blindly create a duplicate on restart.
            return
        if not job or job['phase'] == 'pending':
            self.store.topic_phase(tid, 'creating')
            try:
                project = Path(thread['directory']).name
                label = project if project == thread['title'] else project + ' · ' + thread['title']
                topic = await self.bot.create_forum_topic(chat_id=self.chat_id,
                    name=(label[:110] or 'OpenCode') + ' · OpenCode')
            except (BadRequest, Forbidden):
                self.store.topic_phase(tid, 'pending')
                raise
            self.store.topic_phase(tid, 'topic', topic.message_thread_id)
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
            text=f"{thread['title']} 已就绪。直接在此 Topic 对话，后台更换会话后仍在这里继续。\n点「⏹ 中断」或发送 /stop 可停止当前会话。",
            reply_markup=await session_keyboard(self.client, sid))
