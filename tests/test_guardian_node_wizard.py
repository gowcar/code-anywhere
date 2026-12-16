import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from telegram.ext import ApplicationHandlerStop

from src.guardian.node_wizard import NodeWizard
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
        self.assertEqual(self.registry.get('work-mac')['name'], 'work-mac')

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
        self.assertEqual(self.state.get(job['id'])['state'], 'node_host')
        self.nodes.register.assert_not_awaited()
        self.assertIn('work-mac', self.bot.send_message.await_args.kwargs['text'])

    async def test_project_wizard_and_node_registration_do_not_capture_each_others_input(self):
        self.state.create(7,80,7,state='name',data={})
        await self.wizard.begin(self.update())
        self.assertEqual(len(self.state.in_states(['node_name'])), 0)
        self.assertIn('/cancel', self.message.reply_text.await_args.args[0])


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
        self.assertIn('服务器 · ~/workspace',labels)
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
