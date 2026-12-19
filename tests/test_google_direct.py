import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.google_direct import GoogleDirect, SafeError, build_mcp, BROKER
from src import google_node_upload


class DirectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.secret = self.root / 'secret'
        self.secret.write_text('private-buddy-token')
        self.secret.chmod(0o600)
        self.calls = []
        self.google_status = 200
        self.issued = 0
        def transport(method, url, token, body=None):
            self.calls.append((method,url,token,body))
            if url == BROKER:
                self.issued += 1
                return 200, {'access_token':'private-google-token', 'token_type':'Bearer','expires_in':3600}
            if 'generateIds' in url:
                return 200, {'ids':['preallocated-1']}
            return self.google_status, {'id':'preallocated-1','md5Checksum':'a'*32,'size':'123'}
        self.client = GoogleDirect(state=self.root/'state',secret=self.secret,transport=transport)

    async def test_cache_and_no_token_tool(self):
        result = await self.client.request('drive','GET','/drive/v3/files')
        await self.client.request('docs','GET','/v1/documents/abc')
        self.assertEqual(self.issued,1)
        self.assertNotIn('token',json.dumps(result))
        self.assertEqual(set(build_mcp(self.client).tools),{'google_request','google_upload_file'})
        self.assertEqual(self.calls[-1][2],'private-google-token')

    async def test_origins_paths_and_query_are_fixed(self):
        for service,path,query in [('bad','/drive/v3/files',{}),('drive','https://evil/a',{}),
          ('drive','/drive/v3/../oauth',{}),('drive','/drive/v3/%2e%2e/oauth',{}),
          ('drive','/drive/v3/files?access_token=x',{}),('drive','/drive/v3/files',{'oauth_token':'x'})]:
            with self.assertRaises(SafeError):
                await self.client.request(service,'GET',path,query)
        self.assertEqual(self.calls,[])

    async def test_expiry_refresh_and_write_not_replayed(self):
        await self.client.token()
        self.client._expires = 0
        await self.client.token()
        self.assertEqual(self.issued,2)
        self.google_status = 401
        with self.assertRaisesRegex(SafeError,'google_http_401'):
            await self.client.request('drive','POST','/drive/v3/files',body={'name':'x'})
        writes = [c for c in self.calls if c[0]=='POST' and c[1]!=BROKER]
        self.assertEqual(len(writes),1)

    async def test_permissions_and_provider_errors_never_leak(self):
        self.secret.chmod(0o644)
        with self.assertRaisesRegex(SafeError,'permissions'):
            await self.client.token()
        self.secret.chmod(0o600)
        self.client.transport = lambda *a: (403,{'access_token':'must-not-appear'})
        with self.assertRaises(SafeError) as error:
            await self.client.token()
        self.assertNotIn('must-not-appear',str(error.exception))

    async def test_upload_idempotent_and_secrets_never_enter_argv_or_ledger(self):
        class Nodes:
            def __init__(self): self.calls=[]
            async def call(self,node,method,params=None):
                self.calls.append((method,params))
                if method=='shell.start': return {'job_id':'job-1'}
                if method=='job.status':
                    return {'status':'completed','chunks':[{'stream':'stdout','text':json.dumps({'status':'verified','source_md5':'a'*32,'source_size':123,'source_unchanged':True})}]}
                if method=='fs.read': raise RuntimeError('no receipt fixture')
                return {}
        nodes=Nodes();self.client.nodes=nodes
        result = await self.client.upload('m4','/file.xlsx')
        second = await self.client.upload('m4','/file.xlsx')
        self.assertEqual(result['status'],'verified')
        self.assertEqual(second['file_id'],result['file_id'])
        self.assertEqual(len([c for c in nodes.calls if c[0]=='shell.start']),1)
        command = next(p['command'] for m,p in nodes.calls if m=='shell.start')
        self.assertNotIn('private-google-token',command)
        self.assertNotIn('private-google-token',''.join(p.read_text() for p in self.client.state.glob('*.json')))
        self.assertNotIn('private-google-token',json.dumps(result))
        self.assertTrue(any('private-google-token' in p['content'] for m,p in nodes.calls if m=='fs.write'))
        with self.assertRaisesRegex(SafeError,'contract_changed'):
            await self.client.upload('m4','/file.xlsx',expected_md5='b'*32)

    async def test_uncertain_start_never_replayed_after_restart(self):
        class Nodes:
            starts=0
            async def call(self,node,method,params=None):
                if method=='shell.start':
                    self.starts+=1
                    raise ConnectionError('uncertain')
                if method=='fs.read': raise RuntimeError('missing')
                return {}
        nodes=Nodes();self.client.nodes=nodes
        with self.assertRaisesRegex(SafeError,'dispatch_uncertain'):
            await self.client.upload('m4','/file')
        restarted=GoogleDirect(nodes,state=self.client.state,secret=self.secret,transport=self.client.transport)
        result=await restarted.upload('m4','/file')
        self.assertEqual(result['status'],'dispatched')
        self.assertEqual(nodes.starts,1)

    async def test_process_lock_prevents_parallel_mcp_dispatch(self):
        import fcntl
        self.client.state.mkdir()
        with open(self.client.state/'upload.lock','w') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            result=await self.client.upload('m4','/file')
        self.assertEqual(result['status'],'another_upload_call_active')
        self.assertEqual(self.calls,[])

    async def test_checkpoint_reconciles_committed_upload_after_lost_job_reply(self):
        class Nodes:
            starts=0
            async def call(self,node,method,params=None):
                if method=='shell.start':
                    self.starts+=1
                    raise ConnectionError('lost')
                if method=='fs.read':
                    if params['path'].endswith('.source'):
                        return {'content':json.dumps({'source_md5':'a'*32,'source_size':123})}
                    raise RuntimeError('receipt not written')
                return {}
        nodes=Nodes();self.client.nodes=nodes
        with self.assertRaises(SafeError):await self.client.upload('m4','/file')
        result=await self.client.upload('m4','/file')
        self.assertEqual(result['status'],'verified')
        self.assertEqual(nodes.starts,1)


class WorkerTests(unittest.TestCase):
    def test_worker_streams_original_without_modifying_it_and_erases_secret(self):
        with tempfile.TemporaryDirectory() as root:
            source=Path(root)/'source.bin';source.write_bytes(b'fixture bytes')
            before=source.stat()
            import hashlib
            checksum=hashlib.md5(source.read_bytes()).hexdigest()
            config=Path(root)/'config.json'
            config.write_text(json.dumps({'access_token':'worker-private-token','path':str(source),'file_id':'id','name':'fixture'}))
            sent=[]
            class Response:
                status=200
                def read(self,*args):return json.dumps({'id':'id','size':str(before.st_size),'md5Checksum':checksum}).encode()
            class Connection:
                def __init__(self,host,**kwargs):self.host=host
                def putrequest(self,*args):sent.append(args)
                def putheader(self,*args):pass
                def endheaders(self):pass
                def send(self,value):sent.append(value)
                def getresponse(self):return Response()
                def close(self):pass
            output=io.StringIO()
            with patch.object(google_node_upload.http.client,'HTTPSConnection',Connection),contextlib.redirect_stdout(output):
                result=google_node_upload.run(str(config))
            self.assertFalse(config.exists())
            self.assertEqual(result['status'],'verified')
            self.assertEqual(before.st_mtime_ns,source.stat().st_mtime_ns)
            self.assertNotIn('worker-private-token',output.getvalue())
            self.assertIn(b'fixture bytes',sent)
            self.assertEqual(os.stat(str(config)+'.receipt').st_mode & 0o777,0o600)
