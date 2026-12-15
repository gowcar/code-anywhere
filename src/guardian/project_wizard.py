"""Lazy, restart-safe Guardian /new wizard; independent of Agent startup."""
from __future__ import annotations

import asyncio
import ctypes
import errno
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from src.opencode.client import OpenCodeClient
from src.opencode.store import Store
from src.opencode.thread_store import conversation_url

log = logging.getLogger(__name__)

def valid_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= 80 and name == name.strip()
            and name[0].isalnum() and all(c.isalnum() or c in ' -_.' for c in name))


def rename_new_directory(source, target):
    """Linux no-replace rename protects an existing project from races."""
    library = ctypes.CDLL(None, use_errno=True)
    rename = getattr(library, 'renameat2', None)
    if rename is None:
        raise RuntimeError('Atomic project creation requires renameat2 on this server')
    result = rename(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


class WizardState:
    def __init__(self, path):
        self.path = Path(path)

    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        self.path.chmod(0o600)
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS project_wizards (
            id TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL)''')
        return db

    def get(self, wid):
        db = self.connection()
        try:
            row = db.execute('SELECT * FROM project_wizards WHERE id=?', (wid,)).fetchone()
            return {**dict(row), 'data': json.loads(row['data'])} if row else None
        finally:
            db.close()

    def active(self, chat, topic, user):
        db = self.connection()
        try:
            row = db.execute("""SELECT id FROM project_wizards WHERE chat_id=? AND topic_id=? AND user_id=?
                AND state NOT IN ('done','cancelled') ORDER BY created DESC LIMIT 1""", (chat, topic, user)).fetchone()
            return self.get(row['id']) if row else None
        finally:
            db.close()

    def create(self, chat, topic, user):
        wid = uuid.uuid4().hex
        db = self.connection()
        try:
            with db:
                db.execute('INSERT INTO project_wizards VALUES (?,?,?,?,?,?,?)',
                           (wid, chat, topic, user, 'name', '{}', time.time()))
        finally:
            db.close()
        return self.get(wid)

    def resumable(self):
        db = self.connection()
        try:
            return [self.get(row['id']) for row in db.execute(
                "SELECT id FROM project_wizards WHERE state IN ('creating','folder','session','thread','topic')")]
        finally:
            db.close()

    def save(self, job, state, **values):
        data = {**job['data'], **values}
        db = self.connection()
        try:
            with db:
                db.execute('UPDATE project_wizards SET state=?,data=? WHERE id=?', (state, json.dumps(data), job['id']))
        finally:
            db.close()
        return self.get(job['id'])


class ProjectWizard:
    def __init__(self, config_path, state_path, *, allowed_users, guardian_topic, client_factory=OpenCodeClient):
        self.config_path = Path(config_path)
        self.state = WizardState(state_path)
        self.allowed_users, self.guardian_topic = allowed_users, guardian_topic
        self.client_factory = client_factory
        self.locks = {}
        self.tasks = {}

    def install(self, app):
        app.add_handler(CommandHandler('new', self.start), group=-3)
        app.add_handler(CommandHandler('cancel', self.cancel), group=-3)
        app.add_handler(CallbackQueryHandler(self.callback, pattern=r'^newp:'), group=-3)
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.name), group=-3)
        before_start, before_close = app.post_init, app.post_shutdown

        async def resume(application):
            if before_start:
                await before_start(application)
            if self.config_path.exists():
                for job in self.state.resumable():
                    self.launch(application.bot, job)

        async def close(application):
            for task in self.tasks.values():
                task.cancel()
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
            if before_close:
                await before_close(application)

        app.post_init, app.post_shutdown = resume, close

    def launch(self, bot, job, message=None):
        task = self.tasks.get(job['id'])
        if not task or task.done():
            self.tasks[job['id']] = asyncio.create_task(self.finish(bot, job, message))

    async def finish(self, bot, job, message=None):
        async with self.locks.setdefault(job['id'], asyncio.Lock()):
            try:
                job = await self.create(bot, self.state.get(job['id']))
                data = job['data']
                text = (f"项目 {data['name']} 已创建。\n目录：{data['directory']}\n"
                        f"请在「{data['name']} · OpenCode」Topic 里开始对话。")
                markup = InlineKeyboardMarkup([[InlineKeyboardButton('打开 WebUI', url=data['web_url'])]])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Project creation paused job=%s error=%s', job['id'], type(exc).__name__)
                job = self.state.get(job['id'])
                if isinstance(exc, FileExistsError):
                    text = '同名目录已经存在，未改动已有项目。请修改项目名称后重试。'
                    job = self.state.save(job, 'confirm')
                    markup = self.keyboard(job, ('修改名称', 'rename'), ('取消', 'cancel'))
                else:
                    text = '创建尚未完成，已完成的步骤和数据已保留。'
                    text += (' Telegram Topic 结果待确认，已停止重复创建；请在 Guardian 中请求检查。'
                             if job['state'] == 'topic_unknown' else '可点击继续创建重试。')
                    markup = None if job['state'] == 'topic_unknown' else self.keyboard(job, ('继续创建', 'create'))
            if message:
                await message.reply_text(text, reply_markup=markup)
            else:
                await bot.send_message(chat_id=job['chat_id'], message_thread_id=job['topic_id'],
                                       text=text, reply_markup=markup)

    def permitted(self, update):
        user, message = update.effective_user, update.effective_message
        return (self.config_path.exists() and user and message and message.message_thread_id == self.guardian_topic
                and (0 in self.allowed_users or user.id in self.allowed_users))

    def config(self):
        if self.config_path.stat().st_mode & 0o077:
            raise PermissionError('Project wizard config must be owner-only')
        value = json.loads(self.config_path.read_text())
        value['workspace_root'] = str(Path(value.get('workspace_root', str(Path.home() / 'workspace'))).expanduser().resolve())
        return value

    @staticmethod
    def keyboard(job, *buttons):
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"newp:{job['id']}:{action}")
                                      for label, action in buttons]])

    async def start(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job:
            job = self.state.create(m.chat_id, m.message_thread_id, update.effective_user.id)
        if job['state'] == 'name' and getattr(context, 'args', None):
            name = ' '.join(context.args)
            if valid_name(name):
                job = self.state.save(job, 'confirm', name=name)
        await self.present(m, job)
        raise ApplicationHandlerStop

    async def present(self, message, job):
        if job['state'] == 'name':
            root = self.config()['workspace_root']
            await message.reply_text(f'新建项目\n默认根目录：{root}\n\n请输入项目名称，目录会自动创建。',
                                     reply_markup=self.keyboard(job, ('取消', 'cancel')))
        elif job['state'] == 'confirm':
            root = self.config()['workspace_root']
            await message.reply_text(f"项目：{job['data']['name']}\n目录：{Path(root) / job['data']['name']}\n\n"
                '将初始化外脑、创建会话和长期 Thread，并建立项目 TG Topic。',
                reply_markup=self.keyboard(job, ('创建项目', 'create'), ('修改名称', 'rename'), ('取消', 'cancel')))
        elif job['state'] == 'topic_unknown':
            await message.reply_text('项目和会话已就绪，但 Telegram 创建 Topic 的结果尚未确认。为避免重复 Topic，已停止重复创建；项目数据保留。')
        elif job['state'] == 'done':
            await message.reply_text(f"项目 {job['data']['name']} 已创建，请到对应 Topic 交谈。")
        else:
            await message.reply_text('这个项目的创建流程尚未完成，可继续重试；已完成的步骤会复用。',
                                     reply_markup=self.keyboard(job, ('继续创建', 'create')))

    async def name(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job['state'] != 'name':
            return
        if not valid_name(m.text):
            await m.reply_text('项目名请用字母、中文或数字开头，可包含空格、短横线、下划线和点，不能包含路径分隔符。')
        else:
            job = self.state.save(job, 'confirm', name=m.text)
            await self.present(m, job)
        raise ApplicationHandlerStop

    async def cancel(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        if job := self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id):
            if job['state'] in {'name', 'confirm'}:
                self.state.save(job, 'cancelled')
                await m.reply_text('已取消，未创建项目。')
            else:
                await m.reply_text('项目已开始创建，已有数据会保留；使用 /new 可继续查看和重试。')
            raise ApplicationHandlerStop

    async def callback(self, update, context):
        if not self.permitted(update):
            return
        query = update.callback_query
        _, wid, action = query.data.split(':', 2)
        job = self.state.get(wid)
        if not job or job['user_id'] != update.effective_user.id or job['chat_id'] != query.message.chat_id:
            await query.answer('这个操作不属于当前用户。')
            raise ApplicationHandlerStop
        await query.answer()
        async with self.locks.setdefault(wid, asyncio.Lock()):
            job = self.state.get(wid)
            if action == 'cancel' and job['state'] in {'name', 'confirm'}:
                self.state.save(job, 'cancelled')
                await query.edit_message_text('已取消，未创建项目。')
            elif action == 'rename' and job['state'] in {'name', 'confirm'}:
                await self.present(query.message, self.state.save(job, 'name'))
            elif action == 'create' and job['state'] not in {'name', 'cancelled', 'topic_unknown', 'done'}:
                if job['state'] == 'confirm':
                    job = self.state.save(job, 'creating')
                self.launch(context.bot, job, query.message)
                await query.edit_message_text('正在创建项目；完成后会通知你，可以继续在 Guardian 交谈。')
            elif job['state'] == 'done':
                await self.present(query.message, job)
        raise ApplicationHandlerStop

    def folder(self, job, root):
        name = job['data']['name']
        if not valid_name(name):
            raise ValueError('Invalid project name')
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        path = root / name
        temporary = root / ('.ca-new-' + job['id'])
        marker = '.code-anywhere-project'
        if path.exists():
            if not (path / marker).is_file() or (path / marker).read_text() != job['id']:
                raise FileExistsError(errno.EEXIST, 'Project directory already exists')
            return str(path)
        temporary.mkdir(exist_ok=True, mode=0o700)
        (temporary / marker).write_text(job['id'])
        (temporary / 'recon/wiki').mkdir(parents=True, exist_ok=True)
        (temporary / 'recon/decisions').mkdir(parents=True, exist_ok=True)
        (temporary / 'AGENTS.md').write_text(f'# {name}\n\nProject Context lives in recon/.\n'
            '- Read recon/PROGRESS.md before work and after context changes.\n'
            '- After a substantive step, update current progress, completed answers, pending user input and next action.\n'
            '- Keep PROGRESS at most 250 lines; move stable knowledge to recon/wiki and old decisions to recon/decisions.\n'
            '- Session changes do not authorize new work. Preserve user approval boundaries.\n')
        (temporary / 'recon/PROGRESS.md').write_text(f'# {name} — Project Context\n\n## 📍 当前位置\n'
            '项目已初始化，等待用户描述目标。尚未开始实现工作。\n\n## 已完成\n项目目录和外脑已创建。\n\n'
            '## 待用户回复\n项目目标和约束。\n\n## 下一步\n等待用户需求，确认目标后开始。\n')
        (temporary / 'recon/decisions/archive.md').write_text('# 已归档决策\n')
        rename_new_directory(temporary, path)
        return str(path)

    async def create(self, bot, job):
        if job['state'] == 'done':
            return job
        config = self.config()
        if job['state'] in {'confirm', 'creating'}:
            directory = self.folder(job, config['workspace_root'])
            job = self.state.save(job, 'folder', directory=directory, session_id='ses_project_' + job['id'])
        password = Path(config['password_file']).read_text().strip()
        async with self.client_factory(config['url'], password) as client:
            data = job['data']
            if job['state'] == 'folder':
                await client.create_session(data['session_id'], data['directory'], data['name'],
                    metadata={'code_anywhere_project_wizard': job['id']})
                info = await client.session(data['session_id'])
                if info['location']['directory'] != data['directory']:
                    raise RuntimeError('New project session location mismatch')
                ready = 'PROJECT_READY:' + job['id']
                probe = await client.request('POST', f"/api/session/{data['session_id']}/generate",
                    body={'prompt': f'This is a project readiness check only. Do not run tools. Reply exactly {ready}'}, timeout=180)
                if ready not in probe['data']['text']:
                    raise RuntimeError('Project model readiness not confirmed')
                job = self.state.save(job, 'session')
            if job['state'] == 'session':
                thread = (await client.request('POST', '/ca/threads', body={'session_id': data['session_id'],
                    'brain': {'path': str(Path(data['directory']) / 'recon/PROGRESS.md')}}))['data']
                job = self.state.save(job, 'thread', logical_thread_id=thread['id'],
                    web_url=conversation_url(config['public_url'], data['session_id']))
        data = job['data']
        bridge = Store(Path(config['bridge_state']))
        try:
            bound = bridge.db.execute('SELECT * FROM threads WHERE session_id=?', (data['session_id'],)).fetchone()
            if bound:
                job = self.state.save(job, 'topic', topic_id=bound['topic_id'])
            elif job['state'] == 'thread':
                job = self.state.save(job, 'topic_unknown')
                try:
                    topic = await bot.create_forum_topic(chat_id=job['chat_id'], name=data['name'] + ' · OpenCode')
                except (BadRequest, Forbidden):
                    self.state.save(job, 'thread')
                    raise
                job = self.state.save(job, 'topic', topic_id=topic.message_thread_id)
            if job['state'] != 'topic':
                raise RuntimeError('Topic creation outcome is not confirmed')
            data = job['data']
            if not bound:
                bridge.bind(job['chat_id'], data['topic_id'], data['session_id'], data['directory'])
            key = 'project-welcome:' + job['id']
            if not bridge.sent(key):
                message = await bot.send_message(chat_id=job['chat_id'], message_thread_id=data['topic_id'],
                    text=f"{data['name']} 已就绪。\n目录：{data['directory']}\n直接在这里描述需求开始对话。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('打开 WebUI', url=data['web_url'])]]))
                bridge.mark(key, message.message_id)
            return self.state.save(job, 'done')
        finally:
            bridge.close()
