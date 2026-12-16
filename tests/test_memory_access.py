import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from src.memory_access import MemoryAccess
from src.memory_mcp import build_mcp, attach
from src.node_agent.errors import NodeUnavailable


class MemoryAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_remote_offline_or_old_agent_never_creates_a_local_memory(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)/'no-local-copy'
            access=MemoryAccess({'path':str(root/'recon/PROGRESS.md'),'node_config':'/private/grant'})
            connection=AsyncMock()
            connection.call.side_effect=NodeUnavailable('m4')
            with patch('src.node_agent.proxy.NodeConnection',return_value=connection):
                with self.assertRaises(NodeUnavailable): await access.call('search',query='节点')
                connection.call.side_effect=None;connection.call.return_value={'features':[]}
                with self.assertRaisesRegex(ValueError,'尚不支持'): await access.call('search',query='节点')
            self.assertFalse(root.exists())
            self.assertEqual(connection.close.await_count,2)

    async def test_memory_mcp_lifecycle_and_scope_are_real_project_files(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw)
            mcp=build_mcp(MemoryAccess({'path':str(root/'recon/PROGRESS.md')}))
            async def call(name,args):
                result=await mcp.handle({'id':1,'method':'tools/call','params':{'name':name,'arguments':args}})
                self.assertFalse(result['result']['isError'],result)
                return result['result']['structuredContent']
            entry=await call('propose_memory',dict(title='task verification',kind='lesson',trigger='device setup',
                action='test actual end-to-end journey',verification='real ssh',evidence=['fixture']))
            self.assertEqual((await call('search_memory',{'query':'device'}))['memories'],[])
            await call('revise_memory',{'memory_id':entry['id'],'version':1,'reason':'verified scenario',
                                       'changes':{'state':'active'}})
            self.assertEqual((await call('search_memory',{'query':'device'}))['memories'][0]['id'],entry['id'])
            self.assertTrue((root/'recon/wiki/MEMORY.json').is_file())
            attach(root)
            config=json.loads((root/'opencode.json').read_text())
            self.assertEqual(config['mcp']['servers']['project_memory']['command'][-1],str(root))

    async def test_actual_stdio_process_initializes_and_lists_memory_tools_without_extra_stdout(self):
        with tempfile.TemporaryDirectory() as root:
            process=await asyncio.create_subprocess_exec(sys.executable,'-m','src.memory_mcp','--project',root,
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            out,err=await asyncio.wait_for(process.communicate(b'{"id":1,"method":"initialize"}\n'
                b'{"id":2,"method":"tools/list"}\n'),5)
            self.assertEqual(process.returncode,0,err.decode())
            results={row['id']:row['result'] for row in map(json.loads,out.splitlines())}
            self.assertEqual(len(results[2]['tools']),4)
            proposed=next(t for t in results[2]['tools'] if t['name']=='propose_memory')
            self.assertEqual(proposed['inputSchema']['properties']['evidence'],{'type':'array','items':{'type':'string'}})
            self.assertEqual(results[1]['serverInfo']['name'],'code-anywhere-project-memory')
