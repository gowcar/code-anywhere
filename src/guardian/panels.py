"""One resumable management panel per wizard, without stale state rewrites."""
from __future__ import annotations

import asyncio
from telegram.error import BadRequest

QUICK_ACTIONS = {'⏹ 中断', '📸 看终端'}


async def present_panel(message, job, state, topic, text, markup):
    async with state.panel_locks.setdefault(job['id'], asyncio.Lock()):
        current = state.get(job['id'])
        content = lambda data: {k: v for k, v in data.items() if k != 'panel_id'}
        if current['state'] != job['state'] or content(current['data']) != content(job['data']):
            return
        panel = current['data'].get('panel_id')
        if panel and hasattr(message, 'get_bot'):
            try:
                await message.get_bot().edit_message_text(chat_id=job['chat_id'], message_id=panel,
                    text=text, parse_mode=None, reply_markup=markup)
                return
            except BadRequest as exc:
                reason = str(exc).lower()
                if 'message is not modified' in reason:
                    return
                if 'message to edit not found' not in reason and "message can't be edited" not in reason:
                    raise
        sent = await message.reply_text(text, message_thread_id=topic, parse_mode=None, reply_markup=markup)
        if type(getattr(sent, 'message_id', None)) is int:
            state.update_data(job['id'], panel_id=sent.message_id)
