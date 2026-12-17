import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src.opencode.client import OpenCodeError
from src.opencode.thread_client import ThreadClient
from src.opencode.thread_store import ThreadStore
from src.session_hub import NATIVE, NativeAuth, SessionHub, node_execution_context
from src import agent_sessions
from tests.test_opencode_thread_runtime import Native, FakeBrain


class HubNative(Native):
    url='http://127.0.0.1:19457'
    async def request(self, method,path,**kwargs):
        if method=='GET' and '/message/msg_' in path:
            sid=path.split('/')[3];mid=path.rsplit('/',1)[-1]
            found=next((m for m in self.messages[sid] if m['id']==mid),None)
            if not found: raise OpenCodeError(404,'not found')
            return {'data':found}
        return await super().request(method,path,**kwargs)


class SessionHubTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        receipts_patch=patch.object(agent_sessions,'RECEIPTS',self.root/'legacy-receipts.sqlite3')
        receipts_patch.start();self.addCleanup(receipts_patch.stop)
        self.native=HubNative(str(self.root/'target'),FakeBrain())
        (self.root/'target/recon').mkdir(parents=True)
        self.client=ThreadClient(self.native,ThreadStore(self.root/'threads.sqlite3'))
        self.store=self.client.store
        self.thread=self.store.register(self.native.sessions['ses_old'],{'path':str(self.root/'target/recon/PROGRESS.md')})
        self.target=NATIVE+self.thread['id']
        self.hub=SessionHub(self.client,self.root/'collaboration.sqlite3',key_file=self.root/'adapter.key')
        self.source={'session_id':'codex:%2:234:567','backend':'codex','label':'sending-project','cwd':str(self.root)}

    async def asyncTearDown(self):
        await self.client.runtime.close();self.hub.close();self.store.close();self.tmp.cleanup()

    async def test_current_node_execution_mode_replaces_stale_migration_assumptions_even_if_memory_fails(self):
        path=self.root/'node.json'
        def save(mode):
            path.write_text(json.dumps({'execution_mode':mode}));path.chmod(0o600)
        brain={'node_config':str(path),'path':'/remote/recon/PROGRESS.md'}
        self.assertEqual(node_execution_context({'path':'/local/recon/PROGRESS.md'}),'')
        save('project');self.assertIn('项目隔离',node_execution_context(brain))
        save('trusted_full');self.assertIn('可信设备 Full',node_execution_context(brain))
        raw=json.dumps({'operation':'memory_context','context':{'session_id':'ses_old'},'arguments':{}}).encode()
        request=SimpleNamespace(read=AsyncMock(return_value=raw),headers={})
        with patch.object(self.hub.auth,'verify'),patch.object(self.hub,'source_native',AsyncMock(return_value={'brain':brain})), \
             patch('src.session_hub.MemoryAccess.call',AsyncMock(side_effect=OSError('offline'))):
            result=await self.hub.native_request(request)
        self.assertEqual(result.status,200)
        text=json.loads(result.text)['summary']
        self.assertIn('可信设备 Full',text);self.assertIn('项目记忆暂未读取',text)

    async def test_native_queue_follows_thread_rotation_and_requires_real_user_receipt(self):
        result=await self.hub.send(self.source,self.target,'请只读检查接口并回报。','request-1')
        self.assertEqual(result['status'],'accepted')
        payload=json.loads(self.store.inputs(self.thread['id'])[0]['payload'])
        self.assertEqual(payload['delivery'],'queue')
        self.native.sessions['ses_next']={**self.native.sessions['ses_old'],'id':'ses_next'}
        self.native.messages['ses_next']=[]
        with self.store.db:
            self.store.db.execute('UPDATE logical_threads SET active_sid=? WHERE id=?',('ses_next',self.thread['id']))
            self.store.db.execute('INSERT INTO thread_generations VALUES (?,?,1,?)',('ses_next',self.thread['id'],'active'))
        await self.client.runtime.drain(self.store.by_id(self.thread['id']))
        feedback=await self.hub.feedback(self.target,'request-1')
        self.assertEqual(feedback['delivery']['status'],'received')
        self.assertEqual(feedback['delivery']['native_session_id'],'ses_next')
        self.assertFalse(any(m['id']==payload['id'] for m in self.native.messages['ses_old']))
        await self.hub.send(self.source,self.target,'请只读检查接口并回报。','request-1')
        self.assertEqual(sum(m['id']==payload['id'] for m in self.native.messages['ses_next']),1)
        with self.assertRaises(ValueError):
            await self.hub.send(self.source,self.target,'不同请求。','request-1')

    async def test_busy_requests_do_not_interrupt_and_urgent_requires_separate_steer_path(self):
        self.native.sessions['ses_old']['time']={'busy':20,'idle':1}
        self.assertEqual((await self.hub.send(self.source,self.target,'请检查。','busy'))['status'],'not_sent')
        self.assertEqual(self.store.inputs(self.thread['id']),[])
        urgent=await self.hub.send(self.source,self.target,'紧急处理已授权问题。','urgent',urgent=True)
        self.assertEqual(urgent['status'],'accepted')
        self.assertEqual(json.loads(self.store.inputs(self.thread['id'])[0]['payload'])['delivery'],'steer')
        self.native.interrupt.assert_not_awaited()

    async def test_correlated_reply_is_stored_and_unrelated_output_is_not_a_reply(self):
        result=await self.hub.send(self.source,self.target,'请检查。','question')
        await self.client.runtime.drain(self.thread)
        self.assertEqual((await self.hub.feedback(self.target,'question'))['delivery']['status'],'received')
        peer={'session_id':self.target,'cwd':self.thread['directory'],'label':'target','backend':'opencode'}
        sent={'status':'not_sent','detail':'original CLI busy','session_id':self.source['session_id'],'request_id':'answer'}
        with patch('src.agent_sessions.send_message',AsyncMock(return_value=sent)):
            reply=await self.hub.reply(peer,'question','接口已存在，详见文档。','answer')
        self.assertEqual(reply['status'],'not_sent')
        parent=(await self.hub.feedback(self.target,'question'))['delivery']
        self.assertEqual(parent['status'],'replied')
        self.assertEqual(parent['reply_delivery_status'],'not_sent')
        self.assertEqual(parent['reply_text'],'接口已存在，详见文档。')
        with self.assertRaises(PermissionError):
            await self.hub.reply(self.source,'question','伪造答复','forged')

    async def test_details_are_a_real_snapshot_and_outside_files_are_not_read(self):
        path=self.root/'handoff.md';path.write_text('# 请求细节\nKEEP_SNAPSHOT')
        result=await self.hub.send(self.source,self.target,'请按附件只读自查。','details',details_path=str(path))
        self.assertEqual(result['status'],'accepted')
        payload=json.loads(self.store.inputs(self.thread['id'])[0]['payload'])
        self.assertEqual(base64.b64decode(payload['files'][0]['uri'].split(',',1)[1]).decode(),path.read_text())
        path.unlink()
        self.assertEqual((await self.hub.send(self.source,self.target,'请按附件只读自查。','details',details_path=str(path)))['status'],'accepted')
        result=await self.hub.send(self.source,self.target,'越界。','outside',details_path='/etc/hosts')
        self.assertEqual(result['status'],'not_sent')

    async def test_native_source_needs_current_thread_and_a_real_running_tool_call(self):
        context={'session_id':'ses_old','message_id':'msg_tool','call_id':'call_real','tool':'ca_sessions_send'}
        self.native.messages['ses_old'].append({'id':'msg_tool','type':'assistant','content':[
            {'type':'tool','id':'call_real','name':'ca_sessions_send','state':{'status':'running'}}]})
        source=await self.hub.source_native(context)
        self.assertEqual(source['session_id'],self.target)
        with self.assertRaises(PermissionError):
            await self.hub.source_native({**context,'call_id':'model_supplied_identity'})
        self.native.sessions['ses_old']['time']['archived']=1
        with self.assertRaises(ValueError): await self.hub.source_native(context)

    async def test_browser_dispatch_verifies_running_tool_and_ignores_model_selected_owner(self):
        context={'session_id':'ses_old','message_id':'msg_browser','call_id':'call_browser','tool':'ca_browser_navigate'}
        self.native.messages['ses_old'].append({'id':'msg_browser','type':'assistant','content':[
            {'type':'tool','id':'call_browser','name':'ca_browser_navigate','state':{'status':'running'}}]})
        arguments={'url':'http://localhost/fixture','session_id':'opencode:forged'}
        raw=json.dumps({'operation':'browser','context':context,'arguments':arguments}).encode()
        request=SimpleNamespace(read=AsyncMock(return_value=raw),headers={})
        with patch.object(self.hub.auth,'verify'), patch.object(self.hub.browser,'call',AsyncMock(return_value={'content':[]})) as call:
            response=await self.hub.native_request(request)
            self.assertEqual(response.status,200)
            self.assertEqual(call.await_args.args[0]['session_id'],self.target)
            self.assertEqual(call.await_args.args[1],'browser_navigate')
            forged={**context,'call_id':'not-running'}
            request.read.return_value=json.dumps({'operation':'browser','context':forged,'arguments':arguments}).encode()
            self.assertEqual((await self.hub.native_request(request)).status,403)
            self.assertEqual(call.await_count,1)

    async def test_browser_resource_check_needs_no_server_shell_or_browser_start(self):
        with patch('src.browser_pool._resource_check',AsyncMock(return_value=(True,''))), \
                patch.object(self.hub.browser,'call',AsyncMock()) as call:
            result=await self.hub.browser_request({'session_id':self.target},'browser_resource_check',{})
            self.assertEqual(result['status'],'ok')
            call.assert_not_awaited()

    async def test_authentication_rejects_changed_body_bad_signatures_and_replay(self):
        auth=self.hub.auth;stamp=str(int(time.time()));nonce='a'*32;raw=b'{"operation":"list"}'
        signature=hmac.new(auth.key,stamp.encode()+b'\n'+nonce.encode()+b'\n'+raw,hashlib.sha256).hexdigest()
        headers={'X-CA-Time':stamp,'X-CA-Nonce':nonce,'X-CA-Signature':signature}
        with self.assertRaises(PermissionError): auth.verify(b'{"operation":"send"}',headers)
        auth.verify(raw,headers)
        with self.assertRaises(PermissionError): auth.verify(raw,headers)
        self.assertEqual(auth.path.stat().st_mode & 0o077,0)

    async def test_retired_target_is_not_rediscovered_or_sent_to_another_generation(self):
        self.store.retire(self.thread['id'])
        result=await self.hub.send(self.source,self.target,'请检查。','retired')
        self.assertEqual(result['status'],'not_sent')
        self.assertEqual(self.store.inputs(self.thread['id']),[])

    async def test_old_stdio_clients_can_use_an_explicit_reply_marker_without_reconnecting(self):
        await self.hub.send(self.source,self.target,'请检查。','legacy-question')
        await self.client.runtime.drain(self.thread)
        peer={'session_id':self.target,'cwd':self.thread['directory'],'label':'target','backend':'opencode'}
        sent={'status':'not_sent','detail':'original CLI busy','session_id':self.source['session_id'],'request_id':'legacy-answer'}
        with patch('src.agent_sessions.send_message',AsyncMock(return_value=sent)):
            await self.hub.send(peer,self.source['session_id'],'[Reply to legacy-question] 已完成只读检查。','legacy-answer')
        parent=(await self.hub.feedback(self.target,'legacy-question'))['delivery']
        self.assertEqual(parent['status'],'replied')
        self.assertEqual(parent['reply_text'],'已完成只读检查。')
        with self.assertRaises(ValueError):
            await self.hub.send(peer,self.source['session_id'],'[Reply to legacy-question] 不一致。','bad',reply_to='other-question')

    async def test_old_stdio_details_marker_transfers_content_without_a_new_tool_schema(self):
        path=self.root/'legacy-details.md';path.write_text('Legacy client attachment content')
        result=await self.hub.send(self.source,self.target,f'[Details: {path}] 请按附件检查。','legacy-details')
        self.assertEqual(result['status'],'accepted')
        payload=json.loads(self.store.inputs(self.thread['id'])[0]['payload'])
        self.assertIn('base64,',payload['files'][0]['uri'])
        self.assertEqual(result['details_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())

    async def test_pre_upgrade_receipts_keep_idempotency_when_sender_display_label_changes(self):
        target='codex:%4:999:111';request='pre-upgrade';text='请检查。'
        old={'request_id':request,'session_id':target,'source_session_id':self.source['session_id'],
             'sender':'old-project:codex:1','status':'received'}
        fingerprint=hashlib.sha256(json.dumps([target,text,old['sender'],self.source['session_id']]).encode()).hexdigest()
        with patch.object(agent_sessions,'RECEIPTS',self.root/'old-receipts.sqlite3'),\
             patch.object(agent_sessions,'get_feedback',AsyncMock(return_value={'delivery':old})),\
             patch.object(agent_sessions,'send_message',AsyncMock()) as send:
            db=agent_sessions.receipt_db();db.execute('INSERT INTO receipts VALUES (?,?,?)',(request,fingerprint,json.dumps(old)));db.commit();db.close()
            result=await self.hub.send(self.source,target,text,request)
            self.assertEqual(result,old)
            self.assertIsNone(self.hub.record(request))
            send.assert_not_awaited()
            with self.assertRaises(ValueError):await self.hub.send(self.source,self.target,text,request)
            self.assertIsNone(self.hub.record(request))


if __name__=='__main__': unittest.main()
