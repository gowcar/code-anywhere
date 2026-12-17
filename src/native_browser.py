"""Official Playwright MCP, leased by verified native logical Thread identity."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from src import browser_pool

CATALOG = Path(__file__).resolve().parents[1] / 'plugins/code-anywhere-v2/browser-tools.json'
TOOLS = {tool['name'] for tool in json.loads(CATALOG.read_text())['tools']}
IDLE_SECONDS = 600


class BrowserPeer:
    def __init__(self, command):
        self.command = command
        self.process = None
        self.lock = asyncio.Lock()
        self.sequence = 0
        self.available = set()

    async def close(self):
        process, self.process = self.process, None
        if process and process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    async def rpc(self, method, params):
        self.sequence += 1
        ident = self.sequence
        process = self.process
        process.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': ident,
                                        'method': method, 'params': params}) + '\n').encode())
        await process.stdin.drain()
        while line := await process.stdout.readline():
            message = json.loads(line)
            if message.get('id') != ident:
                continue
            if 'error' in message:
                raise RuntimeError('Browser MCP rejected the request')
            return message['result']
        raise RuntimeError('Browser MCP disconnected; inspect before retrying an action')

    async def call(self, name, arguments):
        async with self.lock:
            try:
                async with asyncio.timeout(100):
                    if self.process is None or self.process.returncode is not None:
                        self.process = await asyncio.create_subprocess_exec(
                            *self.command, stdin=asyncio.subprocess.PIPE,
                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                            limit=32 << 20)
                        await self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                            'clientInfo': {'name': 'code-anywhere-native-browser', 'version': '1'}})
                        self.process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                        await self.process.stdin.drain()
                        catalog = await self.rpc('tools/list', {})
                        self.available = {tool['name'] for tool in catalog['tools']}
                    if name not in self.available:
                        raise ValueError('Installed Playwright MCP does not provide this browser tool')
                    return await self.rpc('tools/call', {'name': name, 'arguments': arguments})
            except BaseException:
                # Never replay a possibly completed click, submission or upload after disconnect.
                await self.close()
                raise


class NativeBrowser:
    def __init__(self):
        self.peers = {}
        self.idle = {}
        self.locks = {}

    async def close(self):
        timers = list(self.idle.values())
        for task in timers:
            task.cancel()
        self.idle.clear()
        await asyncio.gather(*timers, return_exceptions=True)
        await asyncio.gather(*(peer.close() for peer in self.peers.values()), return_exceptions=True)
        self.peers.clear()

    async def expire(self, client):
        try:
            await asyncio.sleep(IDLE_SECONDS)
            async with self.locks[client]:
                if peer := self.peers.pop(client, None):
                    await peer.close()
                browser_pool._native_owners.pop(client, None)
        finally:
            if self.idle.get(client) is asyncio.current_task():
                self.idle.pop(client, None)

    async def call(self, source, name, arguments, *, topic=None, notify=None):
        if name not in TOOLS:
            raise ValueError('Browser tool is not available; leave the shared browser running')
        if not isinstance(arguments, dict):
            raise ValueError('Browser arguments must be an object')
        client = browser_pool.session_client(source['session_id'])
        async with self.locks.setdefault(client, asyncio.Lock()):
            if (slot := browser_pool.lease_of(client)) is not None and not browser_pool.gate(slot).is_set():
                return {'isError': True, 'content': [{'type': 'text', 'text':
                    'The user is operating this browser; wait for ca_browser_help_status=done before continuing.'}]}
            if task := self.idle.pop(client, None):
                task.cancel()
            root = Path(os.getenv('PLAYWRIGHT_MCP_DIR', str(Path.home() / '.local/share/code-anywhere/playwright-mcp')))
            cli = root / 'node_modules/@playwright/mcp/cli.js'
            if not cli.is_file():
                raise ValueError('Playwright MCP is not installed; repair with ./setup --only browser')
            browser_pool._native_owners[client] = {'session_id': source['session_id'], 'cwd': source['cwd'],
                'project': source['label'], 'topic': topic, 'notify': notify}
            # Refresh metadata on an existing lease after native Session rotation.
            if (slot := browser_pool.lease_of(client)) is not None:
                browser_pool._leases[slot].update(browser_pool._native_owners[client])
            output = browser_pool.BASE / 'output' / client
            output.mkdir(mode=0o700, parents=True, exist_ok=True)
            from src.config import BOT_PORT
            peer = self.peers.setdefault(client, BrowserPeer([
                os.getenv('NODE', 'node'), str(cli), '--cdp-endpoint',
                f'http://127.0.0.1:{BOT_PORT}/browser/cdp/{client}', '--caps', 'vision,pdf,devtools',
                '--idle-timeout', '600000', '--output-dir', str(output)]))
            try:
                return await peer.call(name, arguments)
            except asyncio.TimeoutError:
                raise RuntimeError('Browser request timed out; its outcome may be unknown, inspect before retrying') from None
            finally:
                self.idle[client] = asyncio.create_task(self.expire(client))

    def help_status(self, source, help_id):
        item = browser_pool._help.get(help_id)
        if item and item.get('client') != browser_pool.session_client(source['session_id']):
            raise PermissionError('This browser help request belongs to another Thread')
        return browser_pool.help_status(help_id)
