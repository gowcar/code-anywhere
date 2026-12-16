"""Guardian's named Node registration and status buttons."""
from __future__ import annotations

import asyncio
import hashlib
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from src.node_agent.errors import NodeProvisionError, NodeUnavailable
from src.node_agent.registry import IDENTIFIER, SSH_HOST

log = logging.getLogger(__name__)


def valid_label(text):
    return isinstance(text, str) and text == text.strip() and 1 <= len(text) <= 80 and all(c.isprintable() for c in text)


class NodeWizard:
    def __init__(self, state, provisioner, *, allowed_users, guardian_topic, projects=None):
        self.state, self.provisioner = state, provisioner
        self.allowed_users, self.guardian_topic, self.projects = allowed_users, guardian_topic, projects
        self.tasks, self.locks = {}, {}

    def permitted(self, update):
        user, message = update.effective_user, update.effective_message
        return bool(user and message and message.message_thread_id == self.guardian_topic and
                    (0 in self.allowed_users or user.id in self.allowed_users))

    def install(self, app):
        app.add_handler(CommandHandler('nodes', self.start), group=-4)
        app.add_handler(CommandHandler('cancel', self.cancel), group=-4)
        app.add_handler(CallbackQueryHandler(self.callback, pattern=r'^nd:'), group=-4)
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.text), group=-4)
        before_start, before_close = app.post_init, app.post_shutdown
        async def resume(application):
            if before_start:
                await before_start(application)
            for job in self.state.in_states(['node_checking', 'node_registering']):
                self.launch(application.bot, job)
        async def close(application):
            for task in self.tasks.values():
                task.cancel()
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
            if before_close:
                await before_close(application)
        app.post_init, app.post_shutdown = resume, close

    async def reply(self, message, text, **kwargs):
        # Private-chat Topics do not consistently carry forum flags. Route
        # explicitly instead of relying on reply_text's forum-only defaults.
        return await message.reply_text(text, message_thread_id=self.guardian_topic, **kwargs)

    @staticmethod
    def keyboard(job, *buttons):
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"nd:{job['id']}:{action}")]
                                      for label, action in buttons])

    async def start(self, update, context):
        if not self.permitted(update):
            return
        message = update.effective_message
        job = self.state.active(message.chat_id, message.message_thread_id, update.effective_user.id)
        if job and job['data'].get('kind') == 'node':
            await self.present(message, job)
        else:
            nodes = self.provisioner.registry.all()
            lines = ['远程节点']
            buttons = []
            for node in nodes:
                status = '已注册 · 点击检查在线状态' if node.get('registered') else '已有项目关联 · 待完善注册'
                lines.append(f"\n{node['name']}（{node['id']}）\n{status}")
                if node.get('workspace_root'):
                    lines.append('工作区：' + node['workspace_root'])
                key = hashlib.sha256(node['id'].encode()).hexdigest()[:12]
                buttons.append([InlineKeyboardButton('检查 ' + node['name'], callback_data='nd:check:' + key)])
                buttons.append([InlineKeyboardButton('配置 ' + node['name'], callback_data='nd:edit:' + key)])
            if not nodes:
                lines.append('\n尚无远程节点。请先注册一台设备，再创建远程项目。')
            buttons.extend([[InlineKeyboardButton('注册远程节点', callback_data='nd:register:new')],
                            [InlineKeyboardButton('新建项目', callback_data='nd:new:project')]])
            await self.reply(message, '\n'.join(lines), reply_markup=InlineKeyboardMarkup(buttons))
        raise ApplicationHandlerStop

    async def begin(self, update, node=None):
        message = update.effective_message
        active = self.state.active(message.chat_id, message.message_thread_id, update.effective_user.id)
        if active:
            await self.reply(message, '已有创建流程尚未完成，请先继续原流程，或用 /cancel 取消。')
            return
        data = {'kind': 'node'}
        if node:
            data.update(id=node['id'], name=node['name'])
            if node.get('ssh_host'):
                data['ssh_host'] = node['ssh_host']
            if node.get('workspace_root'):
                data['workspace_root'] = node['workspace_root']
        state = 'node_host' if node else 'node_name'
        job = self.state.create(message.chat_id, message.message_thread_id, update.effective_user.id, state=state, data=data)
        await self.present(message, job)

    async def present(self, message, job):
        data = job['data']
        if job['state'] == 'node_name':
            await self.reply(message, '注册远程节点\n请输入这台设备的固定名字，例如 work-mac、家里的 Mac。',
                                     reply_markup=self.keyboard(job, ('取消', 'cancel')))
        elif job['state'] == 'node_host':
            buttons = [('使用 ' + data['ssh_host'], 'host')] if data.get('ssh_host') else []
            buttons.append(('取消', 'cancel'))
            await self.reply(message, '请输入服务器已配置、已验证主机密钥的 SSH 连接名。\n'
                '例如 work-mac。可以使用已有反向隧道；这里不接收密码或私钥。', reply_markup=self.keyboard(job, *buttons))
        elif job['state'] == 'node_root':
            root = data.get('workspace_root') or '~/workspace'
            await self.reply(message, '请选择远程项目的默认工作区。\n默认：' + root + '\n'
                '可直接使用默认值，也可输入远程绝对目录。每个项目会再单独授权。',
                reply_markup=self.keyboard(job, ('使用 ' + root, 'root'), ('取消', 'cancel')))
        elif job['state'] == 'node_confirm':
            permission = '项目内读写和受限命令' if data['shell_sandbox'] else '项目内文件读写；此系统未提供受限命令沙箱'
            await self.reply(message, f"确认注册设备\n\n名字：{data['name']}\n固定 ID：{data['id']}\n"
                f"SSH：{data['ssh_host']}\n设备：{data['hostname']} · {data['system']}\n工作区：{data['workspace_root']}\n"
                f"\n将安装 Node Agent 常驻服务。Guardian 可在该工作区创建新项目；每个项目单独授予{permission}。"
                '\n保留已有项目授权。普通聊天在节点离线时仍可继续，远程文件操作会明确报错。',
                reply_markup=self.keyboard(job, ('确认注册', 'register'), ('修改连接', 'change'), ('取消', 'cancel')))
        elif job['state'] == 'node_registering':
            await self.reply(message, '正在注册设备并验证服务；完成后会通知你，可以继续在 Guardian 交谈。')
        else:
            await self.reply(message, '正在检查 SSH 连接和设备身份；完成后会显示确认信息。')

    async def text(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job['data'].get('kind') != 'node' or job['state'] not in {'node_name', 'node_host', 'node_root'}:
            return
        value = m.text.strip()
        if job['state'] == 'node_name':
            if not valid_label(m.text):
                await self.reply(m, '名字请使用1到80个可见字符，首尾不要留空格。')
                raise ApplicationHandlerStop
            node_id = value if IDENTIFIER.fullmatch(value) else 'node_' + job['id'][:16]
            if self.provisioner.registry.get(node_id) or any(n['name'] == value for n in self.provisioner.registry.all()):
                await self.reply(m, '这个节点名字已经存在，请用 /nodes 中的配置按钮管理，或输入另一个名字。')
                raise ApplicationHandlerStop
            job = self.state.save(job, 'node_host', id=node_id, name=value)
        elif job['state'] == 'node_host':
            if not SSH_HOST.fullmatch(value):
                await self.reply(m, '请输入单个 SSH 连接名或主机名，不能包含空格、选项或命令。')
                raise ApplicationHandlerStop
            job = self.state.save(job, 'node_root', ssh_host=value)
        else:
            if not (value.startswith('/') or value.startswith('~/')) or '\n' in value or '\x00' in value:
                await self.reply(m, '请输入远程绝对目录，或 ~/workspace 这样的用户目录路径。')
                raise ApplicationHandlerStop
            job = self.state.save(job, 'node_checking', workspace_root=value)
            self.launch(context.bot, job, m)
        await self.present(m, job)
        raise ApplicationHandlerStop

    def launch(self, bot, job, message=None):
        task = self.tasks.get(job['id'])
        if not task or task.done():
            self.tasks[job['id']] = asyncio.create_task(self.run(bot, job['id'], message))

    async def run(self, bot, wid, message=None):
        async with self.locks.setdefault(wid, asyncio.Lock()):
            job = self.state.get(wid)
            try:
                if job['state'] == 'node_checking':
                    info = await self.provisioner.inspect(job['data']['ssh_host'], job['data'].get('workspace_root', '~/workspace'))
                    if info.get('node_id') and info['node_id'] != job['data']['id']:
                        raise NodeProvisionError('identity')
                    existing = self.provisioner.registry.get(job['data']['id'])
                    if existing and existing.get('registered') and info['identity'] != existing['identity']:
                        raise NodeProvisionError('identity')
                    if self.state.get(wid)['state'] == 'cancelled':
                        return
                    job = self.state.save(job, 'node_confirm', **{k: info[k] for k in
                        ['identity', 'home', 'hostname', 'system', 'workspace_root', 'shell_sandbox']})
                    text = None
                elif job['state'] == 'node_registering':
                    node = await self.provisioner.register(job['data'], job['id'])
                    job = self.state.save(job, 'done', node_id=node['id'])
                    text = f"节点 {node['name']} 已注册并验证。\n工作区：{node['workspace_root']}\n用 /new 可在该节点创建项目。"
                else:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Node registration paused operation=%s error=%s', wid, type(exc).__name__)
                text = str(exc) if isinstance(exc, (NodeUnavailable, NodeProvisionError)) else '节点注册尚未完成，请检查配置后重试。'
                if job['state'] == 'node_checking':
                    job = self.state.save(job, 'node_host')
                text += '\n步骤已保存，使用 /nodes 可以继续。'
            if message and text is None:
                await self.present(message, job)
            elif text is None:
                # Recovered inspection also needs the concrete confirmation buttons.
                sent = await bot.send_message(chat_id=job['chat_id'], message_thread_id=job['topic_id'], text='节点检查完成，请确认注册信息。')
                await self.present(sent, job)
            else:
                buttons = self.keyboard(job, ('重试注册', 'register')) if job['state'] == 'node_registering' else None
                await bot.send_message(chat_id=job['chat_id'], message_thread_id=job['topic_id'], text=text, reply_markup=buttons)

    async def cancel(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job['data'].get('kind') != 'node':
            return
        if job['state'] == 'node_registering':
            await self.reply(m, '注册已经开始，已有安装和授权会保留；用 /nodes 可查看并重试。')
        else:
            self.state.save(job, 'cancelled')
            await self.reply(m, '已取消本次节点注册。')
        raise ApplicationHandlerStop

    async def callback(self, update, context):
        if not self.permitted(update):
            return
        query = update.callback_query
        try:
            await query.answer()
        except BadRequest as exc:
            if 'query is too old' not in str(exc).lower() and 'query id is invalid' not in str(exc).lower():
                raise
        _, key, action = query.data.split(':', 2)
        if key == 'new' and self.projects:
            await self.projects.start(update, context)
        if key == 'register':
            await self.begin(update)
        elif key in {'check', 'edit'}:
            node = next((n for n in self.provisioner.registry.all() if hashlib.sha256(n['id'].encode()).hexdigest()[:12] == action), None)
            if node:
                if key == 'edit':
                    await self.begin(update, node)
                else:
                    async def check():
                        try:
                            info = await self.provisioner.health(node)
                            text = f"节点 {node['name']} 在线。\n设备：{info['hostname']} · {info['system']}"
                        except Exception as exc:
                            if isinstance(exc, NodeProvisionError) and exc.code == 'service':
                                text = f"节点 {node['name']} 的 Agent 不在线或尚未注册，远程文件无法访问；Thread 仍可聊天。"
                            else:
                                text = str(exc) if isinstance(exc, (NodeUnavailable, NodeProvisionError)) else '节点检查失败，请核对 SSH 和 Agent 服务。'
                        await self.reply(query.message, text)
                    task_id = 'check:' + node['id']
                    if task_id not in self.tasks or self.tasks[task_id].done():
                        self.tasks[task_id] = asyncio.create_task(check())
        else:
            running = self.tasks.get(key)
            if running and not running.done():
                job = self.state.get(key)
                if job and job['user_id'] == update.effective_user.id and job['chat_id'] == query.message.chat_id:
                    if action == 'cancel' and job['state'] == 'node_checking':
                        self.state.save(job, 'cancelled')
                        await self.reply(query.message, '已取消节点检查。')
                    else:
                        await self.reply(query.message, '节点操作仍在进行，完成后会通知你。')
                raise ApplicationHandlerStop
            async with self.locks.setdefault(key, asyncio.Lock()):
                job = self.state.get(key)
                if not job or job['user_id'] != update.effective_user.id or job['chat_id'] != query.message.chat_id:
                    raise ApplicationHandlerStop
                state = job['state']
                if action == 'cancel' and state.startswith('node_') and state != 'node_registering':
                    self.state.save(job, 'cancelled')
                    await self.reply(query.message, '已取消本次节点注册。')
                elif action == 'host' and state == 'node_host' and job['data'].get('ssh_host'):
                    await self.present(query.message, self.state.save(job, 'node_root'))
                elif action == 'change' and state == 'node_confirm':
                    await self.present(query.message, self.state.save(job, 'node_host'))
                elif action == 'root' and state == 'node_root':
                    job = self.state.save(job, 'node_checking', workspace_root=job['data'].get('workspace_root') or '~/workspace')
                    self.launch(context.bot, job, query.message)
                    await self.present(query.message, job)
                elif action == 'register' and state in {'node_confirm', 'node_registering'}:
                    job = self.state.save(job, 'node_registering')
                    self.launch(context.bot, job, query.message)
                    await self.present(query.message, job)
        raise ApplicationHandlerStop
