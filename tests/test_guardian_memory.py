import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telegram.ext import ApplicationHandlerStop

from src.guardian.memory import MemoryProjects, MemoryUI
from src.guardian.project_wizard import WizardState
from src.project_memory import MemoryStore
from src.opencode.thread_store import ThreadStore


class MemoryCatalogTests(unittest.TestCase):
    def test_native_threads_are_grouped_by_authoritative_brain_and_retired_projects_are_excluded(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);context=root/'context';context.mkdir()
            remote_brain={'path':'/Users/user/project/recon/PROGRESS.md','node_config':'/private/project.json'}
            (context/'recon').mkdir();(context/'recon/PROGRESS.md').write_text('do not use this stale local brain')
            config=root/'projects.json';config.write_text(json.dumps({'threads_config':str(root/'threads.json')}))
            (root/'threads.json').write_text(json.dumps({'state':str(root/'state.sqlite3')}))
            state=ThreadStore(root/'state.sqlite3')
            for sid,brain in [('ses_one',remote_brain),('ses_two',remote_brain)]:
                state.register({'id':sid,'location':{'directory':str(context)}},brain)
            (root/'bindings.json').write_text(json.dumps({'123':str(context)}))
            catalog=MemoryProjects(config,bindings=[root/'bindings.json'])
            rows=catalog.all()
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['brain'],remote_brain)
            for thread in state.all(): state.retire(thread['id'])
            state.close()
            self.assertEqual(catalog.all(),[])


class GuardianMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.project=self.root/'project';(self.project/'recon').mkdir(parents=True)
        (self.project/'recon/PROGRESS.md').write_text('# test')
        self.state=WizardState(self.root/'wizards.sqlite3')
        self.catalog=MemoryProjects(self.root/'not-configured',directories=[self.project])
        self.ui=self.make_ui();self.key=self.catalog.all()[0]['key']
        self.message=SimpleNamespace(chat_id=7,message_thread_id=80,message_id=100,
            reply_text=AsyncMock(return_value=SimpleNamespace(message_id=101)),edit_text=AsyncMock())
        self.context=SimpleNamespace(bot=SimpleNamespace(send_document=AsyncMock()))

    async def asyncTearDown(self): self.tmp.cleanup()

    def make_ui(self): return MemoryUI(self.state,self.catalog,allowed_users={7,9},guardian_topic=80)

    def update(self,text=None,callback=None,user=7):
        if text is not None:self.message.text=text
        return SimpleNamespace(effective_message=self.message,effective_user=SimpleNamespace(id=user),
            callback_query=SimpleNamespace(data=callback,message=self.message,answer=AsyncMock()) if callback else None)

    async def cb(self,value,user=7):
        with self.assertRaises(ApplicationHandlerStop): await self.ui.callback(self.update(callback='mm:'+value,user=user),self.context)

    async def text(self,value):
        with self.assertRaises(ApplicationHandlerStop): await self.ui.text(self.update(text=value),self.context)

    def active(self): return self.state.active(7,80,7)

    async def add(self):
        await self.cb(self.key+':add');job=self.active()
        for value in ['先确定用户流程','节点与项目向导','先说明列表详情操作和前提。','用完整用户任务独立验收。','节点复盘 2026-12-16']:
            await self.text(value)
        self.assertFalse((self.project/'recon/wiki/MEMORY.json').exists())
        await self.cb(job['id']+':save')
        entries=MemoryStore(self.project).search(states=['candidate'])
        return entries[0]

    async def test_add_confirm_activate_correct_retire_export_and_restart_resume(self):
        entry=await self.add()
        await self.cb(self.key+':active:'+entry['id']+':1')
        await self.text('真实SSH与完整用户场景已验证')
        job=self.active();self.ui=self.make_ui()
        with self.assertRaises(ApplicationHandlerStop): await self.ui.start(self.update(),self.context)
        self.assertEqual(self.active()['state'],'memory_confirm')
        await self.cb(job['id']+':save')
        self.assertEqual(MemoryStore(self.project).search('节点')[0]['version'],2)
        await self.cb(self.key+':edit:'+entry['id']+':2')
        job=self.active();await self.cb(job['id']+':field:action')
        await self.text('节点详情允许创建项目。');await self.text('用户已纠正过度纠偏。')
        await self.cb(job['id']+':save')
        self.assertIn('节点详情允许创建项目',MemoryStore(self.project).summary('节点'))
        await self.cb(self.key+':retired:'+entry['id']+':3')
        job=self.active();await self.text('做法已过时');await self.cb(job['id']+':save')
        self.assertEqual(MemoryStore(self.project).search('节点'),[])
        await self.cb(self.key+':export')
        exported=json.loads(self.context.bot.send_document.await_args.kwargs['document'].getvalue())
        self.assertEqual(len(exported['entries'][entry['id']]['history']),3)

    async def test_foreign_confirmation_and_old_version_cannot_modify_a_memory(self):
        entry=await self.add();store=MemoryStore(self.project)
        await self.cb(self.key+':active:'+entry['id']+':1')
        job=self.active();await self.text('待确认')
        await self.cb(job['id']+':save',user=9)
        self.assertEqual(store.get(entry['id'])['state'],'candidate')
        store.revise(entry['id'],version=1,reason='其他会话纠正',action='保留更新后的内容。')
        await self.cb(job['id']+':save')
        self.assertEqual(store.get(entry['id'])['state'],'candidate')
        self.assertEqual(store.get(entry['id'])['action'],'保留更新后的内容。')
        self.assertIn('其他会话',self.message.reply_text.await_args.args[0])

    async def test_search_does_not_edit_user_message_and_cancel_does_not_capture_new_project_input(self):
        entry=await self.add();store=MemoryStore(self.project)
        store.revise(entry['id'],version=1,reason='verified',state='active')
        await self.cb(self.key+':search')
        self.message.edit_text.reset_mock();await self.text('节点')
        self.message.edit_text.assert_not_awaited()
        self.assertIsNone(self.active())
        await self.cb(self.key+':add')
        with self.assertRaises(ApplicationHandlerStop): await self.ui.cancel(self.update(),self.context)
        self.assertIsNone(self.active())
        self.state.create(7,80,7,state='name',data={})
        await self.ui.text(self.update(text='actual-new-project'),self.context)
        self.assertEqual(self.active()['state'],'name')

    async def test_invalid_title_is_recoverable_before_later_steps(self):
        await self.cb(self.key+':add')
        await self.text('x'*101)
        self.assertEqual(self.active()['state'],'memory_title')
        await self.text('short title')
        self.assertEqual(self.active()['state'],'memory_trigger')

    async def test_project_memory_command_stops_before_native_message_routing(self):
        from src import bot
        app=bot.create_app(token='0:TEST',role='runtime')
        handlers=[h for h in app.handlers[-5] if 'memory' in getattr(h,'commands',())]
        self.assertEqual(len(handlers),1)
        with patch.object(bot,'auth_check',return_value=True):
            with self.assertRaises(ApplicationHandlerStop):
                await handlers[0].callback(self.update(text='/memory'),self.context)
        self.assertIn('Guardian',self.message.reply_text.await_args.args[0])
