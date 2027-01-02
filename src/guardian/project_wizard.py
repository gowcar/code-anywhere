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
from src.node_agent.provision import Provisioner
from src.node_agent.errors import NodeUnavailable, NodeProvisionError
from .panels import begin_navigation, present_panel, is_quick_action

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
        self.panel_locks = {}

    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        self.path.chmod(0o600)
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS project_wizards (
            id TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL)''')
        if 'input_paused' not in {r[1] for r in db.execute('PRAGMA table_info(project_wizards)')}:
            db.execute('ALTER TABLE project_wizards ADD COLUMN input_paused INTEGER NOT NULL DEFAULT 0')
        return db

    def pause(self,wid,paused):
        db=self.connection()
        try:
            with db:db.execute('UPDATE project_wizards SET input_paused=? WHERE id=?',(int(paused),wid))
        finally:db.close()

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

    def create(self, chat, topic, user, *, state='name', data=None):
        wid = uuid.uuid4().hex
        db = self.connection()
        try:
            with db:
                db.execute('INSERT INTO project_wizards (id,chat_id,topic_id,user_id,state,data,created) VALUES (?,?,?,?,?,?,?)',
                           (wid, chat, topic, user, state, json.dumps(data or {}), time.time()))
        finally:
            db.close()
        return self.get(wid)

    def resumable(self):
        return self.in_states(['creating', 'remote_ready', 'folder', 'session', 'thread', 'topic'])

    def in_states(self, states):
        db = self.connection()
        try:
            return [self.get(row['id']) for row in db.execute(
                'SELECT id FROM project_wizards WHERE state IN (' + ','.join('?' for _ in states) + ')', states)]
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

    def update_data(self, wid, **values):
        db = self.connection()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT data FROM project_wizards WHERE id=?', (wid,)).fetchone()
                if row:
                    data = {**json.loads(row['data']), **values}
                    db.execute('UPDATE project_wizards SET data=? WHERE id=?', (json.dumps(data), wid))
        finally:
            db.close()


class ProjectWizard:
    def __init__(self, config_path, state_path, *, allowed_users, guardian_topic, client_factory=OpenCodeClient, nodes=None):
        self.config_path = Path(config_path)
        self.state = WizardState(state_path)
        self.allowed_users, self.guardian_topic = allowed_users, guardian_topic
        self.client_factory = client_factory
        if nodes is None:
            from src.node_agent.registry import NodeRegistry
            nodes = Provisioner(NodeRegistry(self.config_path.parent / 'node-registry.json'))
        self.nodes = nodes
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
        from .node_wizard import NodeWizard
        self.node_wizard = NodeWizard(self.state, self.nodes, allowed_users=self.allowed_users,
                                      guardian_topic=self.guardian_topic, projects=self)
        self.node_wizard.install(app)
        from .memory import MemoryProjects, MemoryUI
        from src import config
        self.memory_ui=MemoryUI(self.state, MemoryProjects(self.config_path,
            directories=(config.GUARDIAN_WORKSPACE, config.PROJECT_ROOT),
            bindings=(config.PROJECT_ROOT/'.bindings.json',)),
            allowed_users=self.allowed_users,guardian_topic=self.guardian_topic)
        self.memory_ui.install(app)
        from .management import ManagementUI
        ManagementUI(self).install(app)

    def launch(self, bot, job, message=None):
        task = self.tasks.get(job['id'])
        if not task or task.done():
            self.tasks[job['id']] = asyncio.create_task(self.finish(bot, job, message))

    async def finish(self, bot, job, message=None):
        async with self.locks.setdefault(job['id'], asyncio.Lock()):
            try:
                job = await self.create(bot, self.state.get(job['id']))
                data = job['data']
                location = data.get('remote_directory', data['directory'])
                where = f"{data['node_name']} · " if data.get('node_id') else ''
                text = (f"项目 {data['name']} 已创建。\n位置：{where}{location}\n"
                        f"请在「{data['name']} · OpenCode」Topic 里开始对话。")
                markup = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Project creation paused job=%s error=%s', job['id'], type(exc).__name__)
                job = self.state.get(job['id'])
                if isinstance(exc, FileExistsError) or isinstance(exc, NodeProvisionError) and exc.code == 'exists':
                    if job['state'] == 'remote_ready':
                        text = '远程项目已创建并保留，服务器连接目录发生冲突。请在 Guardian 中检查，未覆盖任何已有目录。'
                        markup = self.keyboard(job, ('继续创建', 'create'))
                    else:
                        text = '同名目录已经存在，未改动已有项目。请修改项目名称后重试。'
                        job = self.state.save(job, 'confirm')
                        markup = self.keyboard(job, ('修改名称', 'rename'), ('取消', 'cancel'))
                elif isinstance(exc, (NodeUnavailable, NodeProvisionError)):
                    text = str(exc) + '\n创建步骤已保存，可在节点恢复后点击继续创建。'
                    markup = self.keyboard(job, ('继续创建', 'create'))
                else:
                    text = '创建尚未完成，已完成的步骤和数据已保留。'
                    text += (' Telegram Topic 结果待确认，已停止重复创建；请在 Guardian 中请求检查。'
                             if job['state'] == 'topic_unknown' else '可点击继续创建重试。')
                    markup = None if job['state'] == 'topic_unknown' else self.keyboard(job, ('继续创建', 'create'))
            if message:
                await self.reply(message, text, reply_markup=markup)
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

    async def reply(self, message, text, **kwargs):
        # Private-chat Topics do not consistently carry forum flags. Route
        # explicitly instead of relying on reply_text's forum-only defaults.
        return await message.reply_text(text, message_thread_id=self.guardian_topic, parse_mode=None, **kwargs)

    async def show(self, message, job, text, **kwargs):
        await present_panel(message, job, self.state, self.guardian_topic, text, kwargs.get('reply_markup'))

    async def start_on_node(self, update, context, node):
        if not self.permitted(update):
            return
        m = update.effective_message
        if self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id):
            await self.reply(m, '已有流程尚未完成，请先继续，或 /cancel 后再在此节点创建项目。')
            return
        current = self.nodes.registry.get(node['id'])
        if not current or not current.get('registered'):
            await self.reply(m, '节点已移除或尚未设置工作区，请返回 /nodes 检查。')
            return
        job = self.state.create(m.chat_id, m.message_thread_id, update.effective_user.id,
            state='name', data={'node_id': current['id'], 'origin_node': current['id']})
        await self.present(m, job)

    @staticmethod
    def keyboard(job, *buttons):
        if job['data'].get('origin_node') and job['state'] in {'location', 'name', 'confirm'}:
            buttons = (*buttons, ('返回节点详情', 'node_back'))
        buttons=(*buttons,('管理首页','mg:home'))
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=action if action.startswith('mg:') else f"newp:{job['id']}:{action}")]
                                      for label, action in buttons])

    async def start(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        begin_navigation(m)
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if job and job['data'].get('kind') in {'node','memory'}:
            await self.reply(m, '已有其他设置尚未完成，请用 /nodes 或 /memory 继续，或 /cancel 取消后再新建项目。')
            raise ApplicationHandlerStop
        if not job:
            job = self.state.create(m.chat_id, m.message_thread_id, update.effective_user.id, state='location')
        self.state.pause(job['id'],False)
        self.state.update_data(job['id'],panel_id=None)
        job=self.state.get(job['id'])
        if job['state'] in {'name', 'location'} and getattr(context, 'args', None):
            name = ' '.join(context.args)
            if valid_name(name):
                job = self.state.save(job, job['state'], name=name)
                if job['state'] == 'name':
                    job = self.state.save(job, 'confirm')
        await self.present(m, job)
        raise ApplicationHandlerStop

    async def present(self, message, job):
        if job['state'] in {'name', 'confirm'} and job['data'].get('node_id'):
            node = self.nodes.registry.get(job['data']['node_id'])
            if not node or not node.get('registered'):
                await self.show(message, job, '所选节点已移除或尚未就绪，请重新选择位置；项目名称已保留。',
                    reply_markup=self.keyboard(job, ('重新选择位置', 'location'), ('取消', 'cancel')))
                return
        if job['state'] == 'location':
            import hashlib
            nodes = [n for n in self.nodes.registry.all() if n.get('registered')]
            choices = {hashlib.sha256(n['id'].encode()).hexdigest()[:10]: n['id'] for n in nodes}
            job = self.state.save(job, 'location', node_choices=choices)
            root = self.config()['workspace_root']
            home = str(Path.home())
            root_label = '~' + root[len(home):] if root == home or root.startswith(home + '/') else root
            buttons = [('服务器 · ' + root_label, 'local')]
            buttons.extend((n['name'], 'n_' + key) for key, nid in choices.items()
                           for n in nodes if n['id'] == nid)
            buttons.append(('取消', 'cancel'))
            await self.show(message, job, '新建项目 · 1/3 选择位置\n远程节点可在 /nodes 注册和检查。',
                                     reply_markup=self.keyboard(job, *buttons))
        elif job['state'] == 'name':
            root = self.config()['workspace_root']
            node = self.nodes.registry.get(job['data']['node_id']) if job['data'].get('node_id') else None
            where = node['name'] + ' · ' + node['workspace_root'] if node else root
            await self.show(message, job, f'新建项目 · 2/3 项目名称\n位置：{where}\n\n请输入项目名称，目录会自动创建。',
                                     reply_markup=self.keyboard(job, ('修改位置', 'location'), ('取消', 'cancel')))
        elif job['state'] == 'confirm':
            root = self.config()['workspace_root']
            node = self.nodes.registry.get(job['data']['node_id']) if job['data'].get('node_id') else None
            where = node['name'] + ' · ' + str(Path(node['workspace_root']) / job['data']['name']) if node else str(Path(root) / job['data']['name'])
            permissions = ('\n将仅授权该项目目录的文件读写' + ('和受限命令。' if node['shell_sandbox'] else '；此节点未启用受限命令。')) if node else ''
            if node and node.get('execution_mode') == 'trusted_full':
                permissions = '\n执行权限：可信设备 Full，文件和命令使用该设备登录账号的权限；项目记忆仍保存在此工程。'
            await self.show(message, job, f"新建项目 · 3/3 确认\n项目：{job['data']['name']}\n位置：{where}{permissions}\n\n"
                '将创建新目录、初始化项目记忆、准备会话，并建立项目 TG Topic。'
                '\n项目会出现在原生 Projects 列表；首条用户消息会生成会话主题名。已有同名目录不覆盖。',
                reply_markup=self.keyboard(job, ('创建项目', 'create'), ('修改名称', 'rename'), ('修改位置', 'location'), ('取消', 'cancel')))
        elif job['state'] == 'topic_unknown':
            await self.show(message, job, '项目和会话已就绪，但 Telegram 创建 Topic 的结果尚未确认。为避免重复 Topic，已停止重复创建；项目数据保留。')
        elif job['state'] == 'done':
            await self.show(message, job, f"项目 {job['data']['name']} 已创建，请到对应 Topic 交谈。")
        else:
            progress = {'creating': '正在创建目录', 'remote_ready': '远程目录已就绪', 'folder': '目录已就绪，正在验证会话',
                        'session': '会话已就绪，正在关联项目', 'thread': '正在创建 Telegram Topic', 'topic': '正在完成 Topic 绑定'}
            await self.show(message, job, progress.get(job['state'], '创建流程尚未完成') + '。\n已完成步骤会保留，可继续重试。',
                                     reply_markup=self.keyboard(job, ('继续创建', 'create')))

    async def name(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        if is_quick_action(m.text):
            return
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job.get('input_paused') or job['data'].get('kind') == 'node' or job['state'] != 'name':
            return
        begin_navigation(m,job['data'].get('panel_id'))
        if not valid_name(m.text):
            await self.reply(m, '项目名请用字母、中文或数字开头，可包含空格、短横线、下划线和点，不能包含路径分隔符。')
        else:
            job = self.state.save(job, 'confirm', name=m.text)
            await self.present(m, job)
        raise ApplicationHandlerStop

    async def cancel(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        if job := self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id):
            if job['state'] in {'location', 'name', 'confirm'}:
                self.state.save(job, 'cancelled')
                await self.reply(m, '已取消，未创建项目。')
            else:
                await self.reply(m, '项目已开始创建，已有数据会保留；使用 /new 可继续查看和重试。')
            raise ApplicationHandlerStop

    async def callback(self, update, context):
        if not self.permitted(update):
            return
        query = update.callback_query
        begin_navigation(query.message)
        _, wid, action = query.data.split(':', 2)
        job = self.state.get(wid)
        if not job or job['user_id'] != update.effective_user.id or job['chat_id'] != query.message.chat_id:
            await query.answer('这个操作不属于当前用户。')
            raise ApplicationHandlerStop
        try:
            await query.answer()
        except BadRequest as exc:
            if 'query is too old' not in str(exc).lower() and 'query id is invalid' not in str(exc).lower():
                raise
        running = self.tasks.get(wid)
        if running and not running.done():
            await self.reply(query.message, '项目仍在创建，完成后会通知你；已完成的步骤会保留。')
            raise ApplicationHandlerStop
        async with self.locks.setdefault(wid, asyncio.Lock()):
            job = self.state.get(wid)
            if action == 'cancel' and job['state'] in {'location', 'name', 'confirm'}:
                self.state.save(job, 'cancelled')
                await query.edit_message_text('已取消，未创建项目。')
            elif action == 'rename' and job['state'] in {'name', 'confirm'}:
                await self.present(query.message, self.state.save(job, 'name'))
            elif action == 'location' and job['state'] in {'location', 'name', 'confirm'}:
                await self.present(query.message, self.state.save(job, 'location', node_id=None))
            elif action == 'node_back' and job['state'] in {'location', 'name', 'confirm'}:
                node = self.nodes.registry.get(job['data'].get('origin_node'))
                if node:
                    self.state.save(job, 'cancelled')
                    await query.edit_message_text('已返回节点详情，未创建项目。', parse_mode=None)
                    await self.node_wizard.detail(query.message, node, edit=False, refresh=True)
                else:
                    await self.present(query.message, job)
            elif job['state'] == 'location' and (action == 'local' or action.startswith('n_')):
                node_id = job['data'].get('node_choices', {}).get(action[2:]) if action != 'local' else None
                if action != 'local' and not node_id:
                    await self.reply(query.message, '节点选择已过期，请重新发送 /new。')
                else:
                    job = self.state.save(job, 'confirm' if job['data'].get('name') else 'name', node_id=node_id)
                    await self.present(query.message, job)
            elif action == 'create' and job['state'] not in {'location', 'name', 'cancelled', 'topic_unknown', 'done'}:
                if job['state'] == 'confirm':
                    if job['data'].get('node_id'):
                        node = self.nodes.registry.get(job['data']['node_id'])
                        if not node or not node.get('registered'):
                            await self.present(query.message, job)
                            raise ApplicationHandlerStop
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
            '- Search recon/wiki/MEMORY.json for relevant active memories; candidates are unverified and user corrections take precedence.\n'
            '- After a substantive step, update current progress, completed answers, pending user input and next action.\n'
            '- Keep PROGRESS at most 250 lines; move stable knowledge to recon/wiki and old decisions to recon/decisions.\n'
            '- Session changes do not authorize new work. Preserve user approval boundaries.\n')
        (temporary / 'recon/PROGRESS.md').write_text(f'# {name} — Project Context\n\n## 📍 当前位置\n'
            '项目已初始化，等待用户描述目标。尚未开始实现工作。\n\n## 已完成\n项目目录和外脑已创建。\n\n'
            '## 待用户回复\n项目目标和约束。\n\n## 下一步\n等待用户需求，确认目标后开始。\n')
        (temporary / 'recon/decisions/archive.md').write_text('# 已归档决策\n')
        from src.memory_mcp import attach
        attach(temporary, project=path)
        rename_new_directory(temporary, path)
        return str(path)

    def remote_folder(self, job, root, remote):
        from src.node_agent.manage import attach
        root = Path(root) / 'node-projects' / remote['node_id']
        root.mkdir(parents=True, exist_ok=True)
        target = root / job['data']['name']
        temporary = root / ('.ca-new-' + job['id'])
        marker = '.code-anywhere-project'
        if target.exists():
            if target.is_symlink() or not (target / marker).is_file() or (target / marker).read_text() != job['id']:
                raise FileExistsError('Server context directory already exists')
            config = json.loads((target / 'opencode.json').read_text())
            return str(target), config['permissions']
        if temporary.is_symlink():
            raise PermissionError('Invalid project context staging directory')
        temporary.mkdir(exist_ok=True, mode=0o700)
        (temporary / marker).write_text(job['id'])
        (temporary / 'AGENTS.md').write_text(f'''# {job['data']['name']} — remote Node project

The source files and authoritative recon live on Node {remote['node_name']} ({remote['node_id']}).
Remote project directory: {remote['remote_directory']}.
This server directory contains connection instructions only.

- Use this Node's MCP tools for every project file read/write, search and command.
- Before file work, read remote AGENTS.md and recon/PROGRESS.md with the Node tools.
- Ordinary conversation can continue without accessing project files while the Node is offline.
- If Node tools report offline, explicitly say that the Node is offline and remote files cannot be accessed.
- Never fall back to server files, local tools or a second server-side recon.
- Never claim to have read or changed unavailable files. An interrupted write may have an unknown outcome;
  report it as unconfirmed and never automatically repeat the write or command.
- Project grants remain independent of sessions and client auto-approval preferences.
- Node execution permissions are managed in Guardian. Check node_info for the current execution_mode;
  trusted_full uses the computer account permissions, while project enforces the granted directories.
- Old migration notes may describe an earlier execution mode; use the current reported mode.
''')
        attached = attach(temporary, remote['node_config'])
        path = temporary / 'opencode.json'
        data = json.loads(path.read_text())
        data['permissions'] = [
            {'action': attached['mcp_name'] + '_*', 'resource': '*', 'effect': 'allow'},
            {'action': 'project_memory_*', 'resource': '*', 'effect': 'allow'},
            *({'action': action, 'resource': '*', 'effect': 'deny'} for action in
              ['shell', 'execute', 'read', 'write', 'edit', 'apply_patch', 'glob', 'grep', 'subagent']),
        ]
        path.write_text(json.dumps(data, indent=2) + '\n')
        path.chmod(0o600)
        from src.memory_mcp import attach as attach_memory
        attach_memory(temporary, brain=remote['brain'])
        rename_new_directory(temporary, target)
        return str(target), data['permissions']

    async def create(self, bot, job):
        if job['state'] == 'done':
            return job
        if not valid_name(job['data'].get('name')):
            raise ValueError('Invalid project name')
        config = self.config()
        if job['state'] in {'confirm', 'creating'}:
            if job['data'].get('node_id'):
                remote = await self.nodes.create_project(job['data']['node_id'], job['data']['name'], job['id'])
                job = self.state.save(job, 'remote_ready', **remote)
            else:
                directory = self.folder(job, config['workspace_root'])
                job = self.state.save(job, 'folder', directory=directory, session_id='ses_project_' + job['id'])
        if job['state'] == 'remote_ready':
            directory, permissions = self.remote_folder(job, config['workspace_root'], job['data'])
            job = self.state.save(job, 'folder', directory=directory, permissions=permissions,
                                  session_id='ses_project_' + job['id'])
        password = Path(config['password_file']).read_text().strip()
        client = self.client_factory(config['url'], password)
        if thread_config := config.get('threads_config'):
            from src.opencode.thread_client import ThreadClient
            client = ThreadClient.configured(config['url'], password, json.loads(Path(thread_config).read_text()))
        async with client:
            data = job['data']
            if job['state'] == 'folder':
                # Let the engine name the conversation from its first user message.
                # The project and Telegram Topic retain the chosen project name.
                await client.create_session(data['session_id'], data['directory'],
                    metadata={'code_anywhere_project_wizard': job['id'], **({'code_anywhere_node': {
                        'node': data['node_id'], 'project': data['project_id'], 'source_directory': data['remote_directory']}}
                        if data.get('node_id') else {})}, **({'permissions': data['permissions']} if data.get('node_id') else {}))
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
                    'brain': data.get('brain') or {'path': str(Path(data['directory']) / 'recon/PROGRESS.md')}}))['data']
                job = self.state.save(job, 'thread', logical_thread_id=thread['id'],
                    web_url=conversation_url(config['public_url'], data['session_id']))
            from src.opencode.keyboard import session_keyboard
            keyboard = await session_keyboard(client, data['session_id'])
        data = job['data']
        bridge = Store(Path(config['bridge_state']))
        try:
            bound = bridge.db.execute('SELECT * FROM threads WHERE session_id=?', (data['session_id'],)).fetchone()
            if bound:
                job = self.state.save(job, 'topic', topic_id=bound['topic_id'])
            elif job['state'] == 'thread':
                job = self.state.save(job, 'topic_unknown')
                try:
                    topic = await bot.create_forum_topic(chat_id=job['chat_id'], name=data['name'] if config.get('project_names') else data['name'] + ' · OpenCode')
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
                    text=f"{data['name']} 已就绪。\n位置：{data.get('node_name', '服务器')} · {data.get('remote_directory', data['directory'])}\n直接在这里描述需求开始对话。后台更换会话后仍在此 Topic 继续。\n点「⏹ 中断」或发送 /stop 可停止当前会话。",
                    reply_markup=keyboard)
                bridge.mark(key, message.message_id)
            return self.state.save(job, 'done')
        finally:
            bridge.close()
