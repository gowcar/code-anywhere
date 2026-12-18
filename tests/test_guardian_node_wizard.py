import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from telegram.ext import ApplicationHandlerStop

from src.guardian.node_wizard import NodeWizard, node_key
from src.guardian.project_wizard import ProjectWizard, WizardState
from src.node_agent.errors import NodeUnavailable
from src.node_agent.registry import NodeRegistry, private_json
from tests.test_guardian_project_wizard import Client


class NodeWizardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = WizardState(self.root / 'wizard.sqlite3')
        self.registry = NodeRegistry(self.root / 'node-registry.json')
        self.nodes = SimpleNamespace(registry=self.registry,
            inspect=AsyncMock(return_value={'node_id': None, 'identity': 'a'*64, 'home': '/Users/test',
                'hostname': 'test-computer', 'system': 'Darwin', 'workspace_root': '/Users/test/workspace', 'shell_sandbox': True}))
        async def register(data, operation):
            node = {**data, 'registered': True}
            self.registry.put(node)
            return node
        self.nodes.register = AsyncMock(side_effect=register)
        self.nodes.verify_existing_connection = AsyncMock()
        self.nodes.reconnect = AsyncMock(side_effect=lambda data, operation: self.registry.get(data['id']))
        self.nodes.health = AsyncMock(return_value={'hostname': 'test-computer', 'system': 'Darwin'})
        self.bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(reply_text=AsyncMock())))
        self.wizard = NodeWizard(self.state, self.nodes, allowed_users={7, 9}, guardian_topic=80)
        self.message = SimpleNamespace(chat_id=7, message_thread_id=80, reply_text=AsyncMock())
        self.context = SimpleNamespace(bot=self.bot, args=[])

    async def asyncTearDown(self):
        for task in self.wizard.tasks.values(): task.cancel()
        await asyncio.gather(*self.wizard.tasks.values(), return_exceptions=True)
        self.tmp.cleanup()

    def update(self, text=None, callback=None, user=7):
        m = self.message
        if text is not None: m.text = text
        return SimpleNamespace(effective_message=m, effective_user=SimpleNamespace(id=user),
            callback_query=SimpleNamespace(data=callback, message=m, answer=AsyncMock()) if callback else None)

    async def command(self, function, update):
        with self.assertRaises(ApplicationHandlerStop):
            await asyncio.wait_for(function(update, self.context), 1)

    async def test_registration_requires_concrete_identity_confirmation_and_is_idempotent(self):
        await self.wizard.begin(self.update())
        job = self.state.active(7, 80, 7)
        await self.command(self.wizard.text, self.update(text='work-mac'))
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:existing"))
        await self.command(self.wizard.text, self.update(text='mac-ssh'))
        self.assertEqual(self.state.get(job['id'])['state'], 'node_root')
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:root"))
        await self.wizard.tasks[job['id']]
        job = self.state.get(job['id'])
        self.assertEqual(job['state'], 'node_confirm')
        self.nodes.register.assert_not_awaited()
        self.assertIn('/Users/test/workspace', self.message.reply_text.await_args.args[0])
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:register"))
        await self.wizard.tasks[job['id']]
        self.assertEqual(self.state.get(job['id'])['state'], 'done')
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:register"))
        self.nodes.register.assert_awaited_once()
        self.assertEqual(self.registry.get(job['data']['id'])['name'], 'work-mac')

    async def test_foreign_user_cannot_confirm_a_registration(self):
        job = self.state.create(7, 80, 7, state='node_confirm', data={'kind':'node', 'id':'work-mac'})
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:register", user=9))
        self.nodes.register.assert_not_awaited()
        self.assertEqual(self.state.get(job['id'])['state'], 'node_confirm')

    async def test_cancel_during_slow_inspection_does_not_block_or_resurrect_registration(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(*args):
            entered.set()
            await release.wait()
            return {'node_id':None,'identity':'a'*64,'home':'/Users/a','hostname':'Mac','system':'Darwin',
                    'workspace_root':'/Users/a/workspace','shell_sandbox':True}
        self.nodes.inspect.side_effect = slow
        job = self.state.create(7, 80, 7, state='node_checking', data={'kind':'node','id':'work-mac','name':'Mac','ssh_host':'mac'})
        self.wizard.launch(self.bot, job, self.message)
        await entered.wait()
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:cancel"))
        self.assertEqual(self.state.get(job['id'])['state'], 'cancelled')
        release.set()
        await self.wizard.tasks[job['id']]
        self.assertEqual(self.state.get(job['id'])['state'], 'cancelled')

    async def test_offline_inspection_returns_a_named_recoverable_error_without_installing(self):
        self.nodes.inspect.side_effect = NodeUnavailable('work-mac')
        job = self.state.create(7,80,7,state='node_checking',data={'kind':'node','id':'work-mac','name':'Mac','ssh_host':'mac'})
        await self.wizard.run(self.bot, job['id'], self.message)
        self.assertEqual(self.state.get(job['id'])['state'], 'node_failed')
        self.assertEqual(self.state.get(job['id'])['data']['failed_state'], 'node_checking')
        self.nodes.register.assert_not_awaited()
        self.assertIn('work-mac', self.message.reply_text.await_args.args[0])

    async def test_project_wizard_and_node_registration_do_not_capture_each_others_input(self):
        self.state.create(7,80,7,state='name',data={})
        await self.wizard.begin(self.update())
        self.assertEqual(len(self.state.in_states(['node_name'])), 0)
        self.assertIn('/cancel', self.message.reply_text.await_args.args[0])

    def device(self, node_id='work-mac', name='m4'):
        return self.registry.put({'id': node_id, 'name': name, 'ssh_host': node_id, 'identity': 'a'*64,
            'home': '/Users/test', 'workspace_root': '/Users/test/workspace', 'registered': True})

    async def test_nodes_opens_object_list_with_live_status_then_detail_actions(self):
        one = self.device()
        two = self.device('home-mac', '家中电脑')
        async def health(node):
            if node['id'] == two['id']:
                raise NodeUnavailable(node['id'])
            return {'system': 'Darwin', 'hostname': 'Mac'}
        self.nodes.health.side_effect = health
        panel = SimpleNamespace(chat_id=7, message_thread_id=80, message_id=123,
                                edit_text=AsyncMock(), reply_text=AsyncMock())
        self.message.reply_text.return_value = panel
        await self.command(self.wizard.start, self.update())
        call = self.message.reply_text.await_args
        labels = [r[0].text for r in call.kwargs['reply_markup'].inline_keyboard]
        self.assertTrue(any(label.startswith('m4 · ') for label in labels))
        self.assertFalse(any('新建项目' in label or '配置 m4' in label for label in labels))
        await asyncio.gather(*self.wizard.tasks.values())
        text = panel.edit_text.await_args.args[0]
        self.assertIn('m4 · 🟢 在线', text)
        self.assertIn('家中电脑 · ⚫ 连接不可达 · 设备状态未知', text)
        await self.command(self.wizard.callback, self.update(callback='nd:detail:' + node_key(one)))
        labels = [r[0].text for r in self.message.reply_text.await_args.kwargs['reply_markup'].inline_keyboard]
        for label in ['在此节点新建项目', '名称：m4', '默认工作区：~/workspace', '连接：work-mac',
                      '执行权限：项目隔离', '检查连接 · 🟢 在线', '移除节点', '返回节点列表']:
            self.assertIn(label, labels)

    async def test_rename_and_confirmed_remove_restore_preserve_device_and_grants(self):
        node = self.device(name='原名称')
        grant = self.registry.grants / 'misc.json'
        private_json(grant, {'node_id': node['id'], 'project_id': 'misc', 'ssh_command': ['ssh', 'work-mac', 'bridge'],
            'projects': {'misc': {'enabled': True, 'secret': 's'*48, 'roots': ['/Users/test/workspace/misc']}}})
        original = grant.read_bytes()
        await self.command(self.wizard.callback, self.update(callback='nd:rename:' + node_key(node)))
        await self.command(self.wizard.text, self.update(text='m4'))
        self.assertEqual(self.registry.get(node['id'])['name'], 'm4')
        self.nodes.inspect.assert_not_awaited()
        self.nodes.register.assert_not_awaited()
        await self.command(self.wizard.callback, self.update(callback='nd:remove:' + node_key(node)))
        job = self.state.active(7, 80, 7)
        self.assertIn('不是撤销已有项目访问', self.message.reply_text.await_args.args[0])
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:delete", user=9))
        self.assertIsNotNone(self.registry.get(node['id']))
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:delete"))
        self.assertEqual(self.registry.all(), [])
        await self.command(self.wizard.callback, self.update(callback='nd:restore:' + node_key(node)))
        self.assertEqual(self.registry.get(node['id'])['name'], 'm4')
        self.assertEqual(grant.read_bytes(), original)

    async def test_fresh_device_guide_waits_for_public_key_setup_and_host_fingerprint_before_inspection(self):
        await self.wizard.begin(self.update())
        job = self.state.active(7, 80, 7)
        await self.command(self.wizard.text, self.update(text='新电脑'))
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:setup"))
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:macos"))
        guide = self.message.reply_text.await_args.args[0]
        self.assertIn('远程登录', guide)
        self.assertIn('authorized_keys', guide)
        self.assertNotIn('OPENSSH PRIVATE KEY', guide)
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:prepared"))
        await self.command(self.wizard.text, self.update(text='test@192.0.2.10'))
        self.wizard.enrollment.scan = AsyncMock(return_value={'fingerprints': ['SHA256:expected'],
            'host_keys': '192.0.2.10 ssh-ed25519 AAAA\n'})
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:port"))
        await self.wizard.tasks[job['id']]
        current = self.state.get(job['id'])
        self.assertEqual(current['state'], 'node_trust')
        self.nodes.inspect.assert_not_awaited()
        known = Path(current['data']['ssh_connection']['known_hosts'])
        self.assertFalse(known.exists())
        self.assertIn('SHA256:expected', self.message.reply_text.await_args.args[0])
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:trust"))
        self.assertTrue(known.is_file())
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:root"))
        await self.wizard.tasks[job['id']]
        self.assertEqual(self.state.get(job['id'])['state'], 'node_confirm')
        self.nodes.register.assert_not_awaited()
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:register"))
        await self.wizard.tasks[job['id']]
        self.assertEqual(self.state.get(job['id'])['state'], 'done')
        self.assertEqual(self.nodes.inspect.await_args.args[0]['host'], '192.0.2.10')

    async def test_slow_first_panel_response_does_not_rewind_a_finished_inspection(self):
        job = self.state.create(7, 80, 7, state='node_checking', data={'kind': 'node'})
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(*args, **kwargs):
            entered.set()
            await release.wait()
            return SimpleNamespace(message_id=123)
        self.message.reply_text.side_effect = slow
        task = asyncio.create_task(self.wizard.present(self.message, job))
        await entered.wait()
        self.state.save(job, 'node_confirm', name='m4', identity='a'*64)
        release.set()
        await task
        saved = self.state.get(job['id'])
        self.assertEqual(saved['state'], 'node_confirm')
        self.assertEqual(saved['data']['identity'], 'a'*64)
        self.assertEqual(saved['data']['panel_id'], 123)

    async def test_quick_stop_is_not_consumed_as_a_new_node_name(self):
        job = self.state.create(7, 80, 7, state='node_name', data={'kind':'node'})
        for text in ['⏹ 中断','📸 看终端']:
            await self.wizard.text(self.update(text=text), self.context)
        self.assertEqual(self.state.get(job['id'])['state'], 'node_name')
        self.message.reply_text.assert_not_awaited()

    async def test_agent_upgrade_is_separate_from_connection_maintenance_and_waits_for_confirmation(self):
        node=self.device()
        await self.command(self.wizard.callback,self.update(callback='nd:upgrade:'+node_key(node)))
        job=self.state.active(7,80,7)
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:root"))
        await self.wizard.tasks[job['id']]
        self.nodes.register.assert_not_awaited()
        self.assertIn('确认更新 Agent',self.message.reply_text.await_args.args[0])
        self.assertIn('有运行任务时会拒绝',self.message.reply_text.await_args.args[0])
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:register"))
        await self.wizard.tasks[job['id']]
        self.nodes.register.assert_awaited_once()
        self.assertEqual(self.state.get(job['id'])['state'],'done')

    async def test_connection_only_edit_verifies_then_saves_without_workspace_or_installation_for_all_devices(self):
        for registered in (False, True):
            with self.subTest(registered=registered):
                if registered:
                    node = self.device()
                else:
                    private_json(self.registry.grants / 'misc.json', {'node_id': 'work-mac', 'project_id': 'misc',
                        'ssh_command': ['ssh', 'old-host', 'bridge'],
                        'projects': {'misc': {'enabled': True, 'secret': 's'*48, 'roots': ['/Users/test/misc']}}})
                    node = self.registry.get('work-mac')
                self.nodes.inspect.reset_mock()
                self.nodes.reconnect.reset_mock()
                await self.command(self.wizard.callback, self.update(callback='nd:connection:' + node_key(node)))
                job = self.state.active(7, 80, 7)
                await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:existing"))
                await self.command(self.wizard.text, self.update(text='new-host'))
                await self.wizard.tasks[job['id']]
                self.assertEqual(self.state.get(job['id'])['state'], 'node_confirm')
                self.nodes.inspect.assert_awaited_once_with('new-host', None)
                self.nodes.verify_existing_connection.assert_awaited()
                text = self.message.reply_text.await_args.args[0]
                self.assertIn('确认修改连接', text)
                self.assertIn('不安装或重启', text)
                self.assertNotIn('安装并完成接入', text)
                self.nodes.reconnect.assert_not_awaited()
                await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:register"))
                await self.wizard.tasks[job['id']]
                self.assertEqual(self.state.get(job['id'])['state'], 'done')
                self.nodes.reconnect.assert_awaited_once()
                self.nodes.register.assert_not_awaited()


    async def test_execution_mode_is_a_device_action_and_requires_a_separate_confirmation(self):
        node = self.device()
        self.nodes.set_execution = AsyncMock(side_effect=lambda data, operation:
            self.registry.save_execution(data['id'], data['execution_mode'], 1))
        await self.command(self.wizard.callback, self.update(callback='nd:execution:' + node_key(node)))
        job = self.state.active(7, 80, 7)
        self.assertEqual(job['state'], 'node_execution')
        self.assertIn('已有及后续新建', self.message.reply_text.await_args.args[0])
        self.nodes.set_execution.assert_not_awaited()
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:mode_full"))
        self.assertEqual(self.state.get(job['id'])['state'], 'node_execution_confirm')
        text = self.message.reply_text.await_args.args[0]
        self.assertIn('SSH 凭据', text)
        self.assertIn('不会额外取得管理员权限', text)
        self.nodes.set_execution.assert_not_awaited()
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:execution_save",user=9))
        self.nodes.set_execution.assert_not_awaited()
        await self.command(self.wizard.callback, self.update(callback=f"nd:{job['id']}:execution_save"))
        await self.wizard.tasks[job['id']]
        self.nodes.set_execution.assert_awaited_once()
        self.assertEqual(self.registry.get(node['id'])['execution_mode'],'trusted_full')
        self.assertIn('执行权限：可信设备 Full',self.bot.send_message.await_args.kwargs['text'])
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:execution_save"))
        self.nodes.set_execution.assert_awaited_once()

    async def test_execution_back_cancel_and_stale_mode_button_cannot_apply_a_change(self):
        node=self.device();self.nodes.set_execution=AsyncMock()
        await self.wizard.begin(self.update(),node,mode='execution')
        job=self.state.active(7,80,7)
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:mode_full"))
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:execution_back"))
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:execution_save"))
        self.nodes.set_execution.assert_not_awaited()
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:cancel"))
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:mode_full"))
        self.nodes.set_execution.assert_not_awaited()
        self.assertEqual(self.state.get(job['id'])['state'],'cancelled')

    async def test_restrict_confirmation_explains_ongoing_command_effect_and_survives_reopen(self):
        node=self.device();node=self.registry.save_execution(node['id'],'trusted_full',3)
        await self.wizard.begin(self.update(),node,mode='execution')
        job=self.state.active(7,80,7)
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:mode_project"))
        reopened=NodeWizard(WizardState(self.root/'wizard.sqlite3'),self.nodes,allowed_users={7},guardian_topic=80)
        await reopened.present(self.message,reopened.state.get(job['id']))
        self.assertIn('正在运行的 Full 命令将停止',self.message.reply_text.await_args.args[0])
        self.assertEqual(reopened.state.get(job['id'])['data']['expected_revision'],3)

    async def test_uncertain_execution_change_keeps_the_same_operation_for_retry(self):
        node=self.device();self.nodes.set_execution=AsyncMock(side_effect=NodeUnavailable(node['id'],uncertain=True))
        await self.wizard.begin(self.update(),node,mode='execution')
        job=self.state.active(7,80,7)
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:mode_full"))
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:execution_save"))
        await self.wizard.tasks[job['id']]
        self.assertEqual(self.state.get(job['id'])['state'],'node_failed')
        self.assertIn('结果待确认',self.message.reply_text.await_args.args[0])
        await self.command(self.wizard.callback,self.update(callback=f"nd:{job['id']}:retry"))
        await self.wizard.tasks[job['id']]
        self.assertEqual([c.args[1] for c in self.nodes.set_execution.await_args_list],[job['id'],job['id']])

    async def test_reopening_permissions_reads_live_mode_after_a_lost_acknowledgement(self):
        node=self.device()
        self.nodes.health.return_value={'ready':{'execution_mode':'trusted_full','execution_revision':4}}
        await self.command(self.wizard.callback,self.update(callback='nd:execution:'+node_key(node)))
        job=self.state.active(7,80,7)
        self.assertEqual(job['data']['expected_mode'],'trusted_full')
        self.assertEqual(job['data']['expected_revision'],4)


class RemoteProjectWizardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        private_json(self.root/'password-config.json', {})
        (self.root/'password').write_text('test')
        private_json(self.root/'projects.json', {'workspace_root':str(self.root/'server-workspace'),
            'url':'http://localhost:19457','password_file':str(self.root/'password'),
            'bridge_state':str(self.root/'bridge.sqlite3'),'public_url':'https://example.test'})
        self.registry = NodeRegistry(self.root/'node-registry.json')
        self.registry.put({'id':'work-mac','name':'工作 Mac','ssh_host':'mac','identity':'a'*64,'home':'/Users/a',
                           'workspace_root':'/Users/a/workspace','shell_sandbox':True,'registered':True})
        self.remote = '/Users/a/workspace/new-project'
        self.grant = self.registry.grants/'project--work-mac.json'
        private_json(self.grant, {'node_id':'work-mac','project_id':'project','ssh_command':['ssh','mac'],
            'local_release':'/private/release','projects':{'project':{'enabled':True,'secret':'s'*48,
                'roots':[self.remote],'capabilities':['node.info','fs.read','fs.write','shell.run']}}})
        self.result = {'node_id':'work-mac','node_name':'工作 Mac','remote_directory':self.remote,
                      'node_config':str(self.grant),'project_id':'project',
                      'brain':{'node_config':str(self.grant),'path':self.remote+'/recon/PROGRESS.md'}}
        self.nodes = SimpleNamespace(registry=self.registry, create_project=AsyncMock(return_value=self.result))
        self.client = Client()
        self.wizard = ProjectWizard(self.root/'projects.json',self.root/'wizard.db',allowed_users={7},guardian_topic=80,
                                    client_factory=lambda *args:self.client,nodes=self.nodes)
        self.job = self.wizard.state.create(7,80,7)
        self.job = self.wizard.state.save(self.job,'confirm',name='new-project',node_id='work-mac')
        self.bot = SimpleNamespace(create_forum_topic=AsyncMock(return_value=SimpleNamespace(message_thread_id=90)),
                                   send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))

    async def asyncTearDown(self):
        for task in self.wizard.tasks.values(): task.cancel()
        await asyncio.gather(*self.wizard.tasks.values(),return_exceptions=True)
        self.tmp.cleanup()

    async def test_remote_project_uses_node_brain_and_denies_server_file_fallback(self):
        job = await self.wizard.create(self.bot,self.job)
        context = Path(job['data']['directory'])
        self.assertTrue((context/'AGENTS.md').is_file())
        self.assertFalse((context/'recon').exists())
        rules = json.loads((context/'opencode.json').read_text())['permissions']
        self.assertFalse(any(r['action']=='*' and r['effect']=='ask' for r in rules))
        self.assertTrue(any(r['action']=='shell' and r['effect']=='deny' for r in rules))
        self.assertTrue(any(r['action']=='read' and r['effect']=='deny' for r in rules))
        registration = next(call for call in self.client.calls if call[1]=='/ca/threads')
        self.assertEqual(registration[2]['brain'],self.result['brain'])
        self.assertIn(self.remote,self.bot.send_message.await_args.kwargs['text'])
        await self.wizard.create(self.bot,self.wizard.state.get(job['id']))
        self.nodes.create_project.assert_awaited_once()
        self.bot.create_forum_topic.assert_awaited_once()

    async def test_offline_node_creates_no_server_project_or_topic_and_can_retry(self):
        self.nodes.create_project.side_effect = NodeUnavailable('work-mac')
        with self.assertRaises(NodeUnavailable): await self.wizard.create(self.bot,self.job)
        self.assertFalse((self.root/'server-workspace').exists())
        self.bot.create_forum_topic.assert_not_awaited()
        self.assertFalse(self.client.sessions)
        self.nodes.create_project.side_effect = None
        job = await self.wizard.create(self.bot,self.wizard.state.get(self.job['id']))
        self.assertEqual(job['state'],'done')
        self.assertEqual(len(self.client.sessions),1)
        self.assertEqual(self.nodes.create_project.await_args.args[2],self.job['id'])

    async def test_new_command_offers_server_and_registered_nodes_as_location_buttons(self):
        self.wizard.state.save(self.job,'cancelled')
        message = SimpleNamespace(chat_id=7,message_thread_id=80,reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message,effective_user=SimpleNamespace(id=7))
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.start(update,SimpleNamespace(args=['new-project']))
        call = message.reply_text.await_args
        labels = [row[0].text for row in call.kwargs['reply_markup'].inline_keyboard]
        self.assertIn('服务器 · ' + str(self.root/'server-workspace'), labels)
        self.assertIn('工作 Mac',labels)
        job = self.wizard.state.active(7,80,7)
        key = next(iter(job['data']['node_choices']))
        callback = SimpleNamespace(data=f"newp:{job['id']}:n_{key}",message=message,answer=AsyncMock())
        update.callback_query = callback
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.callback(update,SimpleNamespace())
        self.assertEqual(self.wizard.state.get(job['id'])['state'],'confirm')
        self.assertIn('/Users/a/workspace/new-project',message.reply_text.await_args.args[0])

    async def test_repeated_create_button_returns_promptly_during_slow_remote_creation(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(*args):
            entered.set()
            await release.wait()
            return self.result
        self.nodes.create_project.side_effect = slow
        message = SimpleNamespace(chat_id=7,message_thread_id=80,reply_text=AsyncMock())
        self.wizard.launch(self.bot,self.job,message)
        await entered.wait()
        query=SimpleNamespace(data=f"newp:{self.job['id']}:create",message=message,answer=AsyncMock())
        update=SimpleNamespace(effective_message=message,effective_user=SimpleNamespace(id=7),callback_query=query)
        with self.assertRaises(ApplicationHandlerStop):
            await asyncio.wait_for(self.wizard.callback(update,SimpleNamespace(bot=self.bot)),1)
        release.set()
        await self.wizard.tasks[self.job['id']]
        self.nodes.create_project.assert_awaited_once()
        self.assertEqual(self.wizard.state.get(self.job['id'])['state'],'done')

    async def test_node_detail_starts_creation_on_that_node_and_back_keeps_the_project_name(self):
        self.wizard.state.save(self.job, 'cancelled')
        message = SimpleNamespace(chat_id=7, message_thread_id=80, reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message, effective_user=SimpleNamespace(id=7))
        node = self.registry.get('work-mac')
        await self.wizard.start_on_node(update, SimpleNamespace(), node)
        job = self.wizard.state.active(7, 80, 7)
        self.assertEqual(job['state'], 'name')
        self.assertEqual(job['data']['node_id'], 'work-mac')
        self.assertIn('/Users/a/workspace', message.reply_text.await_args.args[0])
        message.text = 'second-project'
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.name(update, SimpleNamespace())
        self.assertIn('/Users/a/workspace/second-project', message.reply_text.await_args.args[0])
        update.callback_query = SimpleNamespace(data=f"newp:{job['id']}:location", message=message, answer=AsyncMock())
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.callback(update, SimpleNamespace())
        current = self.wizard.state.get(job['id'])
        self.assertEqual(current['state'], 'location')
        self.assertEqual(current['data']['name'], 'second-project')
        self.nodes.health = AsyncMock(return_value={'system': 'Darwin'})
        self.wizard.node_wizard = NodeWizard(self.wizard.state, self.nodes, allowed_users={7}, guardian_topic=80,
                                            projects=self.wizard)
        update.callback_query.data = f"newp:{job['id']}:node_back"
        update.callback_query.edit_message_text = AsyncMock()
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.callback(update, SimpleNamespace())
        self.assertEqual(self.wizard.state.get(job['id'])['state'], 'cancelled')
        self.assertIsNone(self.wizard.state.active(7, 80, 7))
        await asyncio.gather(*self.wizard.node_wizard.tasks.values())

    async def test_removed_node_is_not_presented_as_a_server_project(self):
        self.registry.remove('work-mac')
        message = SimpleNamespace(chat_id=7, message_thread_id=80, reply_text=AsyncMock())
        await self.wizard.present(message, self.job)
        text = message.reply_text.await_args.args[0]
        self.assertIn('所选节点已移除', text)
        self.assertNotIn(str(self.root/'server-workspace'/'new-project'), text)
        update = SimpleNamespace(effective_message=message, effective_user=SimpleNamespace(id=7),
            callback_query=SimpleNamespace(data=f"newp:{self.job['id']}:create", message=message, answer=AsyncMock()))
        with self.assertRaises(ApplicationHandlerStop):
            await self.wizard.callback(update, SimpleNamespace(bot=self.bot))
        self.nodes.create_project.assert_not_awaited()
        self.assertFalse(self.client.sessions)
