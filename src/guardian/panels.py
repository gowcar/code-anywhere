"""One resumable management panel per wizard, without stale state rewrites."""
from __future__ import annotations

import asyncio
from contextvars import ContextVar
import uuid
from telegram.error import BadRequest
from src.telegram_ui import SCREEN_TEXT, STOP_TEXT, is_model_key

_views = {}
_current_view = ContextVar('guardian_panel_view', default=None)


def is_quick_action(text):
    return text in (SCREEN_TEXT, STOP_TEXT) or is_model_key(text)


def begin_navigation(message, panel_id=None):
    key=(message.chat_id,panel_id or getattr(message,'message_id',id(message)))
    token=uuid.uuid4().hex
    _views[key]=token
    _current_view.set((key,token))


def navigation_current():
    view=_current_view.get()
    return view is None or _views.get(view[0])==view[1]


def bind_navigation(message):
    view=_current_view.get()
    if view and navigation_current() and type(getattr(message,'message_id',None)) is int:
        key=(getattr(message,'chat_id',view[0][0]),message.message_id)
        _views[key]=view[1]
        _current_view.set((key,view[1]))


async def present_panel(message, job, state, topic, text, markup):
    async with state.panel_locks.setdefault(job['id'], asyncio.Lock()):
        if not navigation_current():return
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
        bind_navigation(sent)
        if type(getattr(sent, 'message_id', None)) is int:
            state.update_data(job['id'], panel_id=sent.message_id)
