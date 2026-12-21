"""Guardian's device list, maintenance panels and guided SSH enrollment."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError
from telegram.ext import ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from src.node_agent.connection import Enrollment, SSH_USER, authorize_command, transport
from src.node_agent.errors import NodeProvisionError, NodeUnavailable
from src.node_agent.registry import IDENTIFIER, SSH_HOST
from .panels import begin_navigation, bind_navigation, navigation_current, present_panel, is_quick_action

log = logging.getLogger(__name__)
RUNNING = {'node_scanning', 'node_checking', 'node_registering', 'node_configuring', 'node_reconnecting', 'node_execution_saving'}
TEXT_STATES = {'node_name', 'node_rename', 'node_host', 'node_root', 'node_address', 'node_port'}


def mode_label(mode):
    return '可信设备 Full' if mode == 'trusted_full' else '项目隔离'


def valid_label(text):
    return isinstance(text, str) and text == text.strip() and 1 <= len(text) <= 80 and all(c.isprintable() for c in text)


def node_key(node):
    return hashlib.sha256(node['id'].encode()).hexdigest()[:12]


class NodeWizard:
    def __init__(self, state, provisioner, *, allowed_users, guardian_topic, projects=None):
        self.state, self.provisioner = state, provisioner
        self.allowed_users, self.guardian_topic, self.projects = allowed_users, guardian_topic, projects
        self.tasks, self.locks, self.status = {}, {}, {}
        self.enrollment = Enrollment(provisioner.registry.path.parent / 'node-ssh')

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
            for job in self.state.in_states(sorted(RUNNING)):
                self.launch(application.bot, job)

        async def close(application):
            for task in self.tasks.values():
                task.cancel()
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
            if before_close:
                await before_close(application)

        app.post_init, app.post_shutdown = resume, close

    async def reply(self, message, text, **kwargs):
        return await message.reply_text(text, message_thread_id=self.guardian_topic, parse_mode=None, **kwargs)

    async def panel(self, message, text, markup, *, edit=False):
        if not navigation_current():return message
        if edit and hasattr(message, 'edit_text'):
            try:
                result = await message.edit_text(text, reply_markup=markup, parse_mode=None)
                return result if hasattr(result, 'reply_text') else message
            except BadRequest as exc:
                if 'message is not modified' in str(exc).lower():
                    return message
                raise
        sent=await self.reply(message, text, reply_markup=markup)
        bind_navigation(sent)
        return sent

    @staticmethod
    def keyboard(job, *buttons):
        buttons=(*buttons,('管理首页','mg:home'))
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, **({'url': action} if action.startswith('https://') else
                                      {'callback_data': action if action.startswith('mg:') else f"nd:{job['id']}:{action}"}))]
                                      for label, action in buttons])

    @staticmethod
    def menu(*buttons):
        return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=action if action.startswith('mg:') else 'nd:' + action)]
                                      for label, action in buttons])

    def find(self, key, *, removed=False):
        nodes = self.provisioner.registry.removed() if removed else self.provisioner.registry.all()
        return next((n for n in nodes if node_key(n) == key), None)

    def track(self, key, awaitable):
        old = self.tasks.get(key)
        if old and not old.done():
            awaitable.close()
            return
        self.tasks[key] = asyncio.create_task(awaitable)

    async def probe(self, node):
        try:
            info = await asyncio.wait_for(self.provisioner.health(node), timeout=7)
            value = {'label': '🟢 在线', 'info': info, 'time': time.monotonic()}
        except NodeProvisionError as exc:
            value = {'label': '⚠️ 身份需核对' if exc.code == 'identity' else '⚫ 离线 / Agent 未就绪',
                     'error': str(exc), 'time': time.monotonic()}
        except (NodeUnavailable, TimeoutError, OSError):
            value = {'label': '⚫ 连接不可达 · 设备状态未知', 'time': time.monotonic()}
        except Exception:
            value = {'label': '⚠️ 检查未完成', 'time': time.monotonic()}
        self.status[node['id']] = value
        return value

    def status_label(self, node):
        value = self.status.get(node['id'], {})
        return value.get('label', '⏳ 检查中')

    def execution_snapshot(self, node):
        ready = self.status.get(node['id'], {}).get('info', {}).get('ready', {})
        return {**node, 'execution_mode': ready.get('execution_mode', node.get('execution_mode', 'project')),
                'execution_revision': ready.get('execution_revision', node.get('execution_revision', 0))}

    async def start(self, update, context):
        if not self.permitted(update):
            return
        message=update.effective_message
        begin_navigation(message)
        active=self.state.active(message.chat_id,self.guardian_topic,update.effective_user.id)
        if active and active['data'].get('kind')=='node':self.state.pause(active['id'],True)
        await self.list_nodes(message, update.effective_user.id)
        raise ApplicationHandlerStop

    def listing(self, user, chat):
        nodes = self.provisioner.registry.all()
        lines = ['远程节点', '选择一台设备查看详情、维护或在该节点创建项目。']
        buttons = []
        for node in nodes:
            lines.append(f"\n{node['name']} · {self.status_label(node)}")
            buttons.append((f"{node['name']} · {self.status_label(node)}", 'detail:' + node_key(node)))
        if not nodes:
            lines.append('\n还没有节点，点击“注册新节点”开始逐步接入。')
        buttons.append(('＋ 注册新节点', 'register:new'))
        if self.provisioner.registry.removed():
            buttons.append(('已移除的节点', 'removed:all'))
        active = self.state.active(chat, self.guardian_topic, user)
        if active and active['data'].get('kind') == 'node':
            buttons.append(('继续未完成的设置', 'resume:' + active['id']))
        buttons.append(('刷新在线状态', 'list:all'))
        buttons.append(('管理首页','mg:home'))
        return '\n'.join(lines), self.menu(*buttons)

    async def list_nodes(self, message, user, *, edit=False, refresh=True):
        if refresh:
            for node in self.provisioner.registry.all():
                self.status.pop(node['id'], None)
        text, markup = self.listing(user, message.chat_id)
        sent = await self.panel(message, text, markup, edit=edit)
        if refresh and self.provisioner.registry.all():
            async def refresh_list():
                await asyncio.gather(*(self.probe(n) for n in self.provisioner.registry.all()))
                text, markup = self.listing(user, message.chat_id)
                try:
                    await self.panel(sent, text, markup, edit=True)
                except TelegramError:
                    log.info('Node list refresh retained; user can refresh again')
            self.track('list:' + str(getattr(sent, 'message_id', id(sent))), refresh_list())

    async def detail(self, message, node, *, edit=True, refresh=False):
        node = self.provisioner.registry.get(node['id'])
        if not node:
            await self.reply(message, '节点已移除，请用 /nodes 刷新列表。')
            return
        value = self.status.get(node['id'], {})
        lines = [node['name'], '状态：' + self.status_label(node)]
        info = value.get('info', {})
        if info.get('system'):
            lines.append('系统：' + info['system'])
        if node.get('ssh_connection'):
            connection = node['ssh_connection']
            connection_label = f"{connection['user']}@{connection['host']}:{connection['port']}"
        else:
            connection_label = node.get('ssh_host') or '使用现有项目连接'
        if node.get('transport') == 'outbound_https':
            connection_label = 'Node Agent 主动 HTTPS 连接 · 自动重连'
        lines.append('连接：' + connection_label)
        lines.append('新项目默认工作区：' + (node.get('workspace_root') or '尚未设置'))
        mode = info.get('ready', {}).get('execution_mode', node.get('execution_mode', 'project'))
        lines.append('执行权限：' + mode_label(mode))
        lines.append('工具审批：由 OpenCode 的“自动接受权限”单独控制。')
        if not node.get('registered'):
            lines.append('已有项目可以继续使用；首次在此创建新项目时，请先设置默认工作区并验证管理服务。')
        projects = node.get('projects', [])
        lines.append(f"关联项目授权：{len(projects)}")
        for project in projects[:5]:
            lines.extend('  ' + directory for directory in project['directories'])
        if value.get('error'):
            lines.append(value['error'])
        lines.append('设备编号：' + node['id'])
        key = node_key(node)
        workspace_label = node.get('workspace_root') or '尚未设置'
        if node.get('home') and workspace_label.startswith(node['home'].rstrip('/') + '/'):
            workspace_label = '~' + workspace_label[len(node['home'].rstrip('/')):]
        lines.append('下方设置项已显示当前值，点击可修改。')
        buttons = [('在此节点新建项目', 'project:' + key), ('检查连接 · ' + self.status_label(node), 'check:' + key),
                   ('修复连接 · Node Agent 直连', 'direct:' + key),
                   ('名称：' + node['name'], 'rename:' + key), ('默认工作区：' + workspace_label, 'workspace:' + key),
                   ('连接：' + connection_label, 'connection:' + key),
                   ('执行权限：' + mode_label(mode), 'execution:' + key), ('移除节点', 'remove:' + key),
                   ('返回节点列表', 'list:all')]
        buttons.append(('管理首页','mg:home'))
        if node.get('registered'):
            buttons.insert(-2, ('更新 Agent', 'upgrade:' + key))
        sent = await self.panel(message, '\n'.join(lines), self.menu(*buttons), edit=edit)
        if refresh:
            async def refresh_detail():
                await self.probe(node)
                await self.detail(sent, node)
            self.track('detail:' + str(getattr(sent, 'message_id', id(sent))), refresh_detail())

    async def begin(self, update, node=None, *, mode=None):
        message = update.effective_message
        active = self.state.active(message.chat_id, message.message_thread_id, update.effective_user.id)
        if active:
            await self.reply(message, '已有流程尚未完成，请先继续原流程，或用 /cancel 取消。')
            return
        data = {'kind': 'node'}
        if node:
            data.update({k: node[k] for k in ('id', 'name', 'ssh_host', 'workspace_root', 'ssh_connection',
                        'identity', 'home', 'registered', 'execution_mode') if k in node})
            data['existing'] = True
            if mode == 'execution':
                data.update(expected_mode=node.get('execution_mode', 'project'),
                            expected_revision=node.get('execution_revision', 0))
            if mode == 'connection':
                data['edit_connection'] = True
            if mode == 'upgrade':
                data['upgrade_agent'] = True
        state = {'rename': 'node_rename', 'workspace': 'node_root', 'upgrade': 'node_root',
                 'remove': 'node_delete', 'execution': 'node_execution'}.get(mode)
        state = state or ('node_method' if node else 'node_name')
        if state == 'node_root' and not data.get('ssh_host') and not data.get('ssh_connection'):
            state = 'node_method'
        job = self.state.create(message.chat_id, message.message_thread_id, update.effective_user.id, state=state, data=data)
        await self.present(message, job)

    async def present(self, message, job):
        data, state = job['data'], job['state']
        if state == 'node_confirm' and data.get('edit_connection'):
            text = (f"确认修改连接\n设备：{data['name']}\n主机：{data['hostname']} · {data['system']}\n"
                    f"连接：{data['ssh_host']}\n\n已验证此设备的身份和 Agent。"
                    '\n只保存新连接，不设置新工作区，不安装或重启 Agent；已有项目权限保留。')
            await present_panel(message, job, self.state, self.guardian_topic, text,
                self.keyboard(job, ('保存连接', 'register'), ('修改连接', 'method'), ('取消', 'cancel')))
            return
        buttons = [('取消', 'cancel')]
        text = '节点操作步骤已保存，请继续。'
        if state == 'node_execution':
            current = data['expected_mode']
            text = (f"{data['name']} · 执行权限\n当前：{mode_label(current)}\n\n"
                    '项目隔离：文件和命令限制在各自授权的工程目录内。\n'
                    '可信设备 Full：文件和命令使用该设备登录账号的权限，可使用其 SSH 配置、密钥及开发工具。\n\n'
                    '作用于这台设备已有及后续新建的项目；项目单独禁用的能力仍保持禁用。'
                    '\n这与 OpenCode 的工具自动确认是两项设置。选择后还会显示确认页。')
            buttons = [(('✓ ' if current == 'trusted_full' else '') + '可信设备 Full', 'mode_full'),
                       (('✓ ' if current == 'project' else '') + '项目隔离', 'mode_project'), *buttons]
        elif state == 'node_execution_confirm':
            full = data['execution_mode'] == 'trusted_full'
            text = (f"确认修改执行权限\n设备：{data['name']}\n"
                    f"{mode_label(data['expected_mode'])} → {mode_label(data['execution_mode'])}\n\n" +
                    ('命令和文件工具可访问此登录账号原本可访问的文件，并使用 SSH 凭据与连接；不会额外取得管理员权限。'
                     if full else '恢复各项目目录边界；正在运行的 Full 命令将停止，已经完成的改动不会撤销。') +
                    '\n\n作用于此设备的已有项目及后续新项目。旧 Agent 若不支持，将更新并重启 Agent；有任务时拒绝升级。'
                    '\n模型会话、项目文件和目录不重建，不自动部署任何业务。')
            buttons = [('启用可信设备 Full' if full else '切回项目隔离', 'execution_save'),
                       ('返回选择', 'execution_back'), *buttons]
        elif state == 'node_execution_saving':
            text = '正在验证设备身份并保存执行权限；完成后会回读实际状态。旧 Agent 如需更新，仅在没有运行任务时执行。'
            buttons = []
        elif state == 'node_name':
            text = '注册新节点 · 1/5 命名\n请输入设备名称，例如 m4、家中电脑；名称以后可以修改。'
        elif state == 'node_rename':
            text = f"修改设备名称\n当前：{data['name']}\n请输入新名称，设备身份、连接和项目授权保持原样。"
        elif state == 'node_method':
            heading = '修改连接' if data.get('edit_connection') else '2/5 选择接入方式'
            text = f"{data['name']} · {heading}\n新连接会逐步说明准备、执行命令、连接和验证。\n已有 SSH 连接可以直接复用。"
            buttons = [('新设备：带我接入', 'setup'), ('已有服务器 SSH 连接', 'existing'), *buttons]
        elif state == 'node_os':
            text = '准备新设备\n请选择系统。Guardian 安装 Node Agent，模型仍在服务器运行。'
            buttons = [('macOS', 'macos'), ('Ubuntu / Debian', 'debian'), ('Fedora', 'fedora'), *buttons]
        elif state == 'node_prepare':
            if data['platform'] == 'macos':
                prep = ('在 Mac 的“系统设置 → 通用 → 共享”启用远程登录，允许你的登录用户。\n'
                        '运行 python3 --version，需要3.10或更新版本；没有时先安装 Python。')
            else:
                install = ('sudo apt-get update\nsudo apt-get install -y python3 openssh-server\nsudo systemctl enable --now ssh'
                           if data['platform'] == 'debian' else
                           'sudo dnf install -y python3 openssh-server\nsudo systemctl enable --now sshd')
                prep = install + '\n运行 python3 --version（需3.10+）和 systemctl --user --version。\n若需退出登录后保持服务，可运行 loginctl enable-linger "$USER"。'
            text = (f"{data['name']} · 准备与授权 SSH\n\n{prep}\n\n"
                    '随后在目标电脑的登录用户下执行以下命令，将本次接入公钥加入该用户的 SSH 登录授权；私钥留在服务器：\n\n'
                    + authorize_command(data['public_key']) +
                    '\n\n执行完成后继续。电脑须能被服务器连接；若处于不可达的内网，需要先接入可达网络或使用已有隧道。')
            buttons = [('已完成，填写连接地址', 'prepared'), ('返回接入方式', 'method'), *buttons]
            if data['platform'] == 'macos':
                buttons.insert(1, ('安装 Python（macOS）', 'https://www.python.org/downloads/macos/'))
        elif state == 'node_address':
            text = '3/5 连接设备\n请输入目标电脑的 SSH 用户和服务器可达地址，格式：用户名@主机。\n例如 kong@192.168.1.20。密码和私钥不要发到聊天中。'
            buttons = [('返回准备步骤', 'prepare'), *buttons]
        elif state == 'node_port':
            text = '请选择 SSH 端口。\n默认22；已有端口转发请填写映射后的端口。'
            buttons = [('使用22', 'port'), ('修改地址', 'address'), *buttons]
        elif state == 'node_scanning':
            text = '正在取得设备 SSH 主机指纹；完成后请在目标设备核对。'
        elif state == 'node_trust':
            text = ('核对设备身份\n连接：' + data['ssh_connection']['user'] + '@' + data['ssh_connection']['host'] +
                    ':' + str(data['ssh_connection']['port']) + '\n\n检测到 SSH 指纹：\n' +
                    '\n'.join(data['fingerprints']) + '\n\n请在目标电脑运行：\n'
                    'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256\n\n'
                    '确认 SHA256 指纹一致后继续；不一致请修改地址。')
            buttons = [('指纹一致，继续', 'trust'), ('修改地址', 'address'), *buttons]
        elif state == 'node_host':
            text = ('请输入服务器上已经配置且验证过主机密钥的 SSH 连接名，例如 seatalk-m4。\n'
                    '也可返回接入方式，使用新设备逐步接入。')
            if data.get('ssh_connection'):
                current = [('保留当前连接', 'current')] if Path(data['ssh_connection']['known_hosts']).is_file() else []
            else:
                current = [('使用 ' + data['ssh_host'], 'host')] if data.get('ssh_host') else []
            buttons = current + [('返回接入方式', 'method'), *buttons]
        elif state == 'node_root':
            root = data.get('workspace_root') or '~/workspace'
            heading = '设置新项目默认工作区 · 1/2' if data.get('existing') else '4/5 默认工作区'
            text = (heading + '\n请选择以后在这台电脑创建项目的位置。\n默认：' + root +
                    '\n可直接使用默认值，也可输入绝对目录或 ~/ 开头的路径。\n每个新项目单独授权；已有项目目录不会移动或扩大授权。')
            buttons = [('使用 ' + root, 'root'), ('修改连接', 'method'), *buttons]
        elif state == 'node_confirm':
            configured = data.get('registered', False) and not data.get('upgrade_agent')
            heading = ('确认修改设置 · 2/2' if configured else '确认启用新项目创建 · 2/2') if data.get('existing') else '5/5 确认安装并接入'
            install = ('将补充新项目工作区并验证管理服务；如需升级 Agent，会保留已有项目。若有任务运行，请稍后重试。'
                       if data.get('existing') else
                       '将安装并验证登录后自动启动的 Node Agent；Linux 无登录持续运行需先启用 linger。若已有任务运行，请稍后重试安装。')
            if data.get('upgrade_agent'):
                heading = '确认更新 Agent'
                install = '将更新并重启 Agent，保留工作区、文件和全部项目授权；有运行任务时会拒绝更新，请稍后重试。'
            text = (f"{heading}\n设备：{data['name']}\n"
                    f"主机：{data['hostname']} · {data['system']}\n工作区：{data['workspace_root']}\n"
                    + ('连接：' + data['ssh_host']) + '\n\n' +
                    ('将保存同一设备的连接和新项目默认工作区，不重启 Agent。' if configured else install) +
                    '\n项目权限：' + ('可信设备 Full，沿用此登录账号的文件和命令权限。' if data.get('execution_mode') == 'trusted_full' else
                    '项目内文件读写和 macOS 受限命令。' if data['shell_sandbox'] else
                    '项目内文件读写；此系统不提供受限命令。') +
                    '\n离线仍可聊天；远程读写明确报离线，不改用服务器文件。')
            label = '保存设置' if configured else '启用并验证' if data.get('existing') else '安装并完成接入'
            if data.get('upgrade_agent'):
                label = '更新并验证'
            buttons = [(label, 'register'), ('修改工作区', 'root_edit'), *buttons]
        elif state == 'node_delete':
            node = self.provisioner.registry.get(data['id'])
            text = (f"移除节点 {data['name']}？\n将从节点列表和新建项目位置中移除。\n"
                    f"已有 {len(node.get('projects', [])) if node else 0} 个项目授权继续保留，远端文件、Agent 和现有会话不删除；"
                    '这不是撤销已有项目访问权限。\n可以在“已移除的节点”恢复。')
            buttons = [('确认移除', 'delete'), *buttons]
        elif state in {'node_registering', 'node_configuring', 'node_reconnecting'}:
            text = '正在保存并验证节点；完成后通知你，可继续在 Guardian 交谈。'
            buttons = []
        elif state == 'node_checking':
            text = '正在验证 SSH、Python、设备身份与工作区；完成后显示确认信息。'
        elif state == 'node_failed':
            text = data.get('error', '此步骤未完成。') + '\n已保存此前步骤，请按提示修正后重试。'
            buttons = [('重试这一步', 'retry'), ('修改连接', 'method'), *buttons]
            if data.get('workspace_root'):
                buttons.insert(1, ('修改工作区', 'root_edit'))
            if data.get('public_key'):
                buttons.insert(1, ('查看设备准备步骤', 'prepare'))
            if data.get('failed_state') == 'node_execution_saving':
                buttons = [('查询并重试同一操作', 'retry'), ('返回权限选择', 'execution_back'), ('取消', 'cancel')]
        elif state in {'done', 'cancelled'}:
            text = '此操作已结束。用 /nodes 查看当前节点。'
            buttons = []
        await present_panel(message, job, self.state, self.guardian_topic, text, self.keyboard(job, *buttons))

    async def text(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        if is_quick_action(m.text):
            return
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job.get('input_paused') or job['data'].get('kind') != 'node' or job['state'] not in TEXT_STATES:
            return
        begin_navigation(m,job['data'].get('panel_id'))
        value, state = m.text.strip(), job['state']
        try:
            if state in {'node_name', 'node_rename'}:
                if not valid_label(m.text):
                    raise ValueError('名字请使用1到80个可见字符，首尾不要留空格。')
                if state == 'node_rename':
                    node = self.provisioner.registry.rename(job['data']['id'], value)
                    self.state.save(job, 'done')
                    await self.detail(m, node, edit=False)
                    raise ApplicationHandlerStop
                if any(n['name'] == value for n in self.provisioner.registry.all()):
                    raise ValueError('这个设备名称已经存在，请在 /nodes 中选择它，或换一个名字。')
                job = self.state.save(job, 'node_method', id='node_' + job['id'][:16], name=value)
            elif state == 'node_host':
                if not SSH_HOST.fullmatch(value):
                    raise ValueError('请输入单个 SSH 连接名，不包含空格、选项或命令。')
                job = self.connection_ready(self.state.save(job, state, ssh_host=value, ssh_connection=None), context.bot, m)
            elif state == 'node_address':
                parts = value.split('@')
                if len(parts) != 2 or not SSH_USER.fullmatch(parts[0]) or not SSH_HOST.fullmatch(parts[1]):
                    raise ValueError('请输入“用户名@主机”，例如 kong@192.168.1.20，不包含密码、选项或命令。')
                job = self.state.save(job, 'node_port', ssh_user=parts[0], ssh_address=parts[1])
            elif state == 'node_port':
                if not value.isdigit() or not 1 <= int(value) <= 65535:
                    raise ValueError('端口请输入1到65535之间的整数。')
                job = self.scan(job, context.bot, m, int(value))
            elif state == 'node_root':
                if (not value.startswith(('/', '~/')) or any(c in value for c in ('\n', '\r', '\x00'))
                        or '..' in value.split('/')):
                    raise ValueError('请输入绝对目录或 ~/workspace 这样的路径，不含 .. 路径片段。')
                job = self.state.save(job, 'node_checking', workspace_root=value)
                self.launch(context.bot, job, m)
            await self.present(m, job)
        except ValueError as exc:
            await self.reply(m, str(exc))
        raise ApplicationHandlerStop

    def scan(self, job, bot, message, port):
        data = job['data']
        connection = self.enrollment.connection(job['id'], data['ssh_user'], data['ssh_address'], port)
        job = self.state.save(job, 'node_scanning', ssh_connection=connection, ssh_host=connection['host'])
        self.launch(bot, job, message)
        return job

    def connection_ready(self, job, bot, message):
        target = 'node_checking' if job['data'].get('edit_connection') else 'node_root'
        job = self.state.save(job, target)
        if target == 'node_checking':
            self.launch(bot, job, message)
        return job

    def launch(self, bot, job, message=None):
        task = self.tasks.get(job['id'])
        if not task or task.done():
            self.tasks[job['id']] = asyncio.create_task(self.run(bot, job['id'], message))

    async def run(self, bot, wid, message=None):
        async with self.locks.setdefault(wid, asyncio.Lock()):
            job = self.state.get(wid)
            if not job or job['state'] not in RUNNING:
                return
            original = job['state']
            try:
                if original == 'node_scanning':
                    keys = await self.enrollment.scan(job['data']['ssh_connection'])
                    if self.state.get(wid)['state'] != original:
                        return
                    job = self.state.save(job, 'node_trust', **keys)
                elif original == 'node_checking':
                    data = job['data']
                    connection_only = data.get('edit_connection')
                    info = await self.provisioner.inspect(transport(data), None if connection_only else data.get('workspace_root') or '~/workspace')
                    nid = info.get('node_id')
                    if nid and nid != data['id']:
                        if (data.get('existing') or not IDENTIFIER.fullmatch(nid) or self.provisioner.registry.get(nid)
                                or any(n['id'] == nid for n in self.provisioner.registry.removed())):
                            raise NodeProvisionError('identity')
                        data = {**data, 'id': nid}
                    existing = self.provisioner.registry.get(data['id'])
                    if existing and existing.get('identity') and info['identity'] != existing['identity']:
                        raise NodeProvisionError('identity')
                    if connection_only:
                        await self.provisioner.verify_existing_connection(existing, {**data, **info})
                        info['workspace_root'] = existing.get('workspace_root')
                    if self.state.get(wid)['state'] != original:
                        return
                    job = self.state.save(job, 'node_confirm', id=data['id'], **{k: info[k] for k in
                        ['identity', 'home', 'hostname', 'system', 'workspace_root', 'shell_sandbox']})
                else:
                    fn = getattr(self.provisioner, {'node_configuring': 'configure', 'node_reconnecting': 'reconnect',
                                                   'node_registering': 'register', 'node_execution_saving': 'set_execution'}[original])
                    node = await fn(job['data'], job['id'])
                    job = self.state.save(job, 'done', node_id=node['id'])
                    await self.probe(node)
                    try:
                        await bot.send_message(chat_id=job['chat_id'], message_thread_id=job['topic_id'],
                            text=f"节点 {node['name']} 已{'接入' if original == 'node_registering' else '更新'}。\n当前：{self.status_label(node)}\n"
                                 + (f"执行权限：{mode_label(node.get('execution_mode', 'project'))}" if original == 'node_execution_saving' else
                                    f"工作区：{node.get('workspace_root') or '尚未设置，已有项目保留'}"),
                            parse_mode=None, reply_markup=self.menu(('进入节点详情', 'detail:' + node_key(node))))
                    except TelegramError:
                        log.info('Node complete; notification deferred to /nodes')
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Node operation paused operation=%s state=%s error=%s', wid, original, type(exc).__name__)
                if self.state.get(wid)['state'] == 'cancelled':
                    return
                error = str(exc) if isinstance(exc, (NodeUnavailable, NodeProvisionError)) else '这一步未完成，请检查连接和配置。'
                job = self.state.save(job, 'node_failed', failed_state=original, error=error)
            if not message:
                message = await bot.send_message(chat_id=job['chat_id'], message_thread_id=job['topic_id'],
                                                 text='节点设置步骤已保存，请继续。', parse_mode=None)
            await self.present(message, job)

    async def cancel(self, update, context):
        if not self.permitted(update):
            return
        m = update.effective_message
        job = self.state.active(m.chat_id, m.message_thread_id, update.effective_user.id)
        if not job or job['data'].get('kind') != 'node':
            return
        await self.cancel_job(m, job)
        raise ApplicationHandlerStop

    async def cancel_job(self, message, job):
        if job['state'] in {'node_registering', 'node_configuring', 'node_reconnecting', 'node_execution_saving'}:
            await self.reply(message, '节点修改已开始，已完成的安装/配置会保留；用 /nodes 查看或继续。')
        else:
            self.state.save(job, 'cancelled')
            await self.reply(message, '已取消节点设置。已存在的项目、授权和文件保留。')

    async def callback(self, update, context):
        if not self.permitted(update):
            return
        query = update.callback_query
        begin_navigation(query.message)
        try:
            await query.answer()
        except BadRequest as exc:
            if 'query is too old' not in str(exc).lower() and 'query id is invalid' not in str(exc).lower():
                raise
        _, key, action = query.data.split(':', 2)
        message, user = query.message, update.effective_user.id
        if key == 'list':
            await self.list_nodes(message, user, edit=True)
        elif key == 'register':
            await self.begin(update)
        elif key == 'removed':
            nodes = self.provisioner.registry.removed()
            await self.panel(message, '已移除的节点\n选择一台恢复管理。', self.menu(
                *((n['name'], 'restore:' + node_key(n)) for n in nodes), ('返回节点列表', 'list:all')), edit=True)
        elif key == 'restore':
            node = self.find(action, removed=True)
            if node:
                try:
                    node = self.provisioner.registry.restore(node['id'])
                    await self.detail(message, node, refresh=True)
                except ValueError as exc:
                    await self.reply(message, str(exc))
        elif key in {'detail', 'check', 'edit', 'rename', 'workspace', 'connection', 'upgrade', 'remove', 'project', 'execution', 'direct'}:
            node = self.find(action)
            if not node:
                await self.reply(message, '节点已移除或列表过期，请用 /nodes 刷新。')
            elif key in {'detail', 'check', 'edit'}:
                await self.detail(message, node, refresh=key == 'check' or
                                  time.monotonic() - self.status.get(node['id'], {}).get('time', 0) > 15)
            elif key == 'project':
                if not node.get('registered'):
                    await self.begin(update, node, mode='workspace')
                elif self.projects:
                    await self.projects.start_on_node(update, context, node)
            elif key == 'execution':
                await self.probe(node)
                await self.begin(update, self.execution_snapshot(node), mode=key)
            elif key == 'direct':
                from src.node_agent.link_installer import install_command
                try:
                    command = install_command(node['id'])
                except ValueError:
                    await self.reply(message, 'Node HTTPS 接入地址尚未配置，请联系 Guardian 完成服务器设置。')
                else:
                    await self.reply(message, node['name'] + '：请在这台 Mac 已配对的登录账号下打开终端，执行一次：\n\n'
                        + command + '\n\n它只安装自动重连通道，不改项目授权或业务文件，不需要复制密钥；完成后用 /nodes 刷新。')
            else:
                await self.begin(update, node, mode=key)
        elif key == 'resume':
            job = self.state.get(action)
            if job and job['user_id'] == user and job['chat_id'] == message.chat_id and job['data'].get('kind') == 'node':
                self.state.pause(job['id'],False)
                if type(getattr(message,'message_id',None)) is int:self.state.update_data(job['id'],panel_id=message.message_id)
                job=self.state.get(job['id'])
                await self.present(message, job)
        elif key == 'new' and self.projects:
            await self.projects.start(update, context)
        else:
            job = self.state.get(key)
            if not job or job['user_id'] != user or job['chat_id'] != message.chat_id or job['data'].get('kind') != 'node':
                raise ApplicationHandlerStop
            if job['state'] in RUNNING:
                if action == 'cancel':
                    await self.cancel_job(message, job)
                else:
                    await self.reply(message, '节点操作正在进行，完成后通知你。')
                raise ApplicationHandlerStop
            async with self.locks.setdefault(key, asyncio.Lock()):
                job = self.state.get(key)
                state, data = job['state'], job['data']
                if action == 'cancel' and state.startswith('node_'):
                    await self.cancel_job(message, job)
                elif state in {'done', 'cancelled'}:
                    await self.reply(message, '此操作已结束，请用 /nodes 查看当前状态。')
                elif action == 'delete' and state == 'node_delete':
                    self.provisioner.registry.remove(data['id'])
                    self.state.save(job, 'done')
                    await self.list_nodes(message, user)
                elif action in {'mode_full', 'mode_project'} and state == 'node_execution':
                    await self.present(message, self.state.save(job, 'node_execution_confirm',
                        execution_mode='trusted_full' if action == 'mode_full' else 'project'))
                elif action == 'execution_back' and state in {'node_execution_confirm', 'node_failed'}:
                    node = self.provisioner.registry.get(data['id'])
                    if node:
                        await self.probe(node)
                        node = self.execution_snapshot(node)
                        await self.present(message, self.state.save(job, 'node_execution',
                            expected_mode=node.get('execution_mode', 'project'), expected_revision=node.get('execution_revision', 0)))
                elif action == 'execution_save' and state == 'node_execution_confirm':
                    job = self.state.save(job, 'node_execution_saving')
                    self.launch(context.bot, job, message)
                    await self.present(message, job)
                elif action in {'method', 'existing', 'setup', 'root_edit', 'address', 'prepare'}:
                    target = {'method': 'node_method', 'existing': 'node_host', 'setup': 'node_os',
                              'root_edit': 'node_root', 'address': 'node_address', 'prepare': 'node_prepare'}[action]
                    if target == 'node_prepare' and not data.get('public_key'):
                        target = 'node_os'
                    await self.present(message, self.state.save(job, target))
                elif action in {'macos', 'debian', 'fedora'} and state == 'node_os':
                    try:
                        public = await self.enrollment.public_key(job['id'])
                    except (OSError, NodeProvisionError):
                        await self.reply(message, '服务器暂时无法准备接入公钥，请稍后重新选择系统重试。')
                    else:
                        await self.present(message, self.state.save(job, 'node_prepare', platform=action, public_key=public))
                elif action == 'prepared' and state == 'node_prepare':
                    await self.present(message, self.state.save(job, 'node_address'))
                elif action == 'port' and state == 'node_port':
                    await self.present(message, self.scan(job, context.bot, message, 22))
                elif action == 'trust' and state == 'node_trust':
                    self.enrollment.trust(data['ssh_connection'], data['host_keys'])
                    await self.present(message, self.connection_ready(job, context.bot, message))
                elif action == 'host' and state == 'node_host' and data.get('ssh_host'):
                    await self.present(message, self.connection_ready(self.state.save(job, state, ssh_connection=None), context.bot, message))
                elif action == 'current' and state == 'node_host' and data.get('ssh_connection'):
                    await self.present(message, self.connection_ready(job, context.bot, message))
                elif action == 'root' and state == 'node_root':
                    job = self.state.save(job, 'node_checking', workspace_root=data.get('workspace_root') or '~/workspace')
                    self.launch(context.bot, job, message)
                    await self.present(message, job)
                elif action == 'retry' and state == 'node_failed':
                    job = self.state.save(job, data['failed_state'])
                    self.launch(context.bot, job, message)
                    await self.present(message, job)
                elif action == 'register' and state in {'node_confirm', 'node_registering'}:
                    target = ('node_reconnecting' if data.get('edit_connection') else 'node_configuring'
                              if data.get('registered') and not data.get('upgrade_agent') else 'node_registering')
                    job = self.state.save(job, target)
                    self.launch(context.bot, job, message)
                    await self.present(message, job)
        raise ApplicationHandlerStop
