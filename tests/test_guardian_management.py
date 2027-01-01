import asyncio
import json
import sqlite3
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock,MagicMock

from telegram.ext import ApplicationHandlerStop

from src.guardian.management import ManagementUI,key
from src.guardian.memory import MemoryProjects
from src.guardian.project_wizard import ProjectWizard,WizardState
from src.node_agent.registry import NodeRegistry


class ManagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.project=self.root/'project';(self.project/'recon').mkdir(parents=True)
        (self.project/'recon/PROGRESS.md').write_text('## 📍 当前位置\n测试项目。')
        path=self.root/'projects.json';path.write_text(json.dumps({'workspace_root':str(self.root/'workspace'),
            'url':'http://127.0.0.1:19457','password_file':str(self.root/'password'),
            'bridge_state':str(self.root/'bridge.sqlite3'),'public_url':'https://example.test'}));path.chmod(0o600)
        self.nodes=SimpleNamespace(registry=NodeRegistry(self.root/'registry.json'),health=AsyncMock())
        self.projects=ProjectWizard(path,self.root/'wizard.sqlite3',allowed_users={7},guardian_topic=80,nodes=self.nodes)
        app=SimpleNamespace(add_handler=MagicMock(),post_init=None,post_shutdown=None)
        self.projects.install(app)
        self.projects.memory_ui.projects=MemoryProjects(path,directories=[self.project])
        self.ui=ManagementUI(self.projects,state_dir=self.root)
        self.ui.http=AsyncMock(return_value={'sessions':[]})
        self.bot=SimpleNamespace(edit_message_text=AsyncMock())
        self.message=SimpleNamespace(chat_id=7,message_thread_id=80,message_id=123,
            reply_text=AsyncMock(),edit_text=AsyncMock(),get_bot=lambda:self.bot)
        self.message.reply_text.return_value=self.message
        self.context=SimpleNamespace(args=[],bot=SimpleNamespace())

    async def asyncTearDown(self):
        tasks=[*self.projects.node_wizard.tasks.values(),*self.projects.tasks.values()]
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.tmp.cleanup()

    def update(self,text=None,callback=None,user=7):
        if text is not None:self.message.text=text
        return SimpleNamespace(effective_message=self.message,effective_user=SimpleNamespace(id=user),
            callback_query=SimpleNamespace(data=callback,message=self.message,answer=AsyncMock()) if callback else None)

    async def command(self,fn,update):
        with self.assertRaises(ApplicationHandlerStop):await fn(update,self.context)

    async def callback(self,action):await self.command(self.ui.callback,self.update(callback='mg:'+action))

    async def test_home_is_available_without_runtime_or_model_and_returns_to_real_object_menus(self):
        await self.command(self.ui.start,self.update(text='/manage'))
        self.ui.http.assert_not_awaited()
        labels=[row[0].text for row in self.message.reply_text.await_args.kwargs['reply_markup'].inline_keyboard]
        for label in ['项目与会话','远程节点','项目记忆','协作消息与回执','运行状态']:self.assertIn(label,labels)
        await self.callback('nodes')
        buttons=self.message.edit_text.await_args.kwargs['reply_markup'].inline_keyboard
        self.assertTrue(any(row[0].callback_data=='mg:home' for row in buttons))
        await self.callback('memory')
        self.assertIn('项目记忆',self.message.edit_text.await_args.args[0])
        await self.callback('home')
        self.assertIn('Code Anywhere',self.message.edit_text.await_args.args[0])

    async def test_return_home_pauses_text_capture_and_resume_survives_background_state_save(self):
        for state,data,handler,next_state in [
            ('node_name',{'kind':'node'},self.projects.node_wizard.text,'node_method'),
            ('memory_title',{'kind':'memory','project':self.projects.memory_ui.projects.all()[0]['key']},self.projects.memory_ui.text,'memory_trigger'),
            ('name',{},self.projects.name,'confirm')]:
            with self.subTest(state=state):
                job=self.projects.state.create(7,80,7,state=state,data=data)
                await self.callback('home')
                self.assertTrue(self.projects.state.get(job['id'])['input_paused'])
                await handler(self.update(text='这是对 Guardian 的一般问题'),self.context)
                self.assertEqual(self.projects.state.get(job['id'])['state'],state)
                self.projects.state.save(job,state)
                self.assertTrue(self.projects.state.get(job['id'])['input_paused'])
                await self.callback('resume')
                self.assertFalse(self.projects.state.get(job['id'])['input_paused'])
                await self.command(handler,self.update(text='test-name'))
                self.assertEqual(self.projects.state.get(job['id'])['state'],next_state)
                self.projects.state.save(self.projects.state.get(job['id']),'cancelled')

    async def test_slow_node_status_does_not_replace_management_home_after_navigation(self):
        self.nodes.registry.put({'id':'node-test','name':'test','ssh_host':'test','registered':True,
            'workspace_root':'/remote/workspace','identity':'a'*64,'home':'/remote'})
        entered,release=asyncio.Event(),asyncio.Event()
        async def slow(node):entered.set();await release.wait();return {'system':'Darwin'}
        self.nodes.health.side_effect=slow
        await self.command(self.projects.node_wizard.start,self.update(text='/nodes'))
        await entered.wait()
        await self.callback('home')
        count=self.message.edit_text.await_count
        release.set();await asyncio.gather(*self.projects.node_wizard.tasks.values())
        self.assertEqual(self.message.edit_text.await_count,count)
        self.assertIn('Code Anywhere',self.message.edit_text.await_args.args[0])

    async def test_slow_remote_memory_response_cannot_overwrite_new_home(self):
        entered,release=asyncio.Event(),asyncio.Event()
        async def slow(*args,**kwargs):entered.set();await release.wait();return {'entries':{}}
        self.projects.memory_ui.access_factory=lambda brain:SimpleNamespace(call=slow)
        project=self.projects.memory_ui.projects.all()[0]
        waiting=asyncio.create_task(self.projects.memory_ui.callback(self.update(callback='mm:'+project['key']+':home'),self.context))
        await entered.wait();await self.callback('home');count=self.message.edit_text.await_count
        release.set();result=await asyncio.gather(waiting,return_exceptions=True)
        self.assertIsInstance(result[0],ApplicationHandlerStop)
        self.assertEqual(self.message.edit_text.await_count,count)

    async def test_sessions_are_grouped_by_project_and_stale_cli_identity_is_not_replaced(self):
        session={'session_id':'codex:%1:123:456','cwd':str(self.project),'project':'project','backend':'codex',
                 'status':'waiting_input','summary':'first topic'}
        self.ui.http.return_value={'sessions':[session]}
        await self.callback('projects:0')
        await self.callback('project:'+key(str(self.project)))
        self.assertIn('会话 1',self.message.edit_text.await_args.args[0])
        self.ui.http.return_value={'sessions':[{**session,'session_id':'codex:%1:999:999'}]}
        await self.callback('session:'+key(session['session_id']))
        self.assertIn('未选择同项目的其他会话',self.message.reply_text.await_args.args[0])

    async def test_wrong_user_cannot_open_management_or_resume_another_users_settings(self):
        await self.ui.start(self.update(text='/manage',user=99),self.context)
        self.message.reply_text.assert_not_awaited()

    async def test_existing_wizard_database_migrates_without_losing_pending_input_or_creation(self):
        path=self.root/'old-wizard.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE project_wizards(id TEXT PRIMARY KEY,chat_id INTEGER,topic_id INTEGER,user_id INTEGER,state TEXT,data TEXT,created REAL)')
            db.execute('INSERT INTO project_wizards VALUES (?,?,?,?,?,?,?)',('a'*32,7,80,7,'name',json.dumps({'name':'keep-existing'}),1))
        state=WizardState(path);old=state.get('a'*32)
        self.assertEqual(old['data']['name'],'keep-existing')
        self.assertFalse(old['input_paused'])
        state.pause(old['id'],True)
        state.save(old,'name')
        self.assertTrue(WizardState(path).get(old['id'])['input_paused'])
        new=state.create(7,80,7,state='location')
        self.assertFalse(new['input_paused'])
        self.assertEqual(state.get(old['id'])['data'],{'name':'keep-existing'})

    async def test_new_project_does_not_display_a_memory_workflow_as_a_project_creation(self):
        job=self.projects.state.create(7,80,7,state='memory_title',data={'kind':'memory'})
        await self.command(self.projects.start,self.update(text='/new'))
        self.assertEqual(self.projects.state.get(job['id'])['state'],'memory_title')
        self.assertIn('其他设置尚未完成',self.message.reply_text.await_args.args[0])
