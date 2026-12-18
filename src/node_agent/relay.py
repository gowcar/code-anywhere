"""Outbound Node transport; the existing signed Project Grant remains authoritative."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import time

from aiohttp import web

from .manage import inventory
from .policy import canonical, grant, load_config, verify


class NodeRelay:
    def __init__(self, grants=None, state=None, *, poll_seconds=20, call_seconds=25):
        self.grants = Path(grants or Path.home() / '.config/code-anywhere/nodes')
        self.state = Path(state or Path.home() / '.local/state/code-anywhere/node-relay.sqlite3')
        self.state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.state)
        self.state.chmod(0o600)
        self.db.execute('CREATE TABLE IF NOT EXISTS nonce(id TEXT PRIMARY KEY, created REAL NOT NULL)')
        self.db.commit()
        self.poll_seconds, self.call_seconds = poll_seconds, call_seconds
        self.queues, self.pending, self.seen = {}, {}, {}

    def document(self, node, project):
        for item in inventory(self.grants, project):
            if item['node_id'] == node:
                doc = load_config(item['proxy_config'])
                grant(doc, project)
                return doc
        raise PermissionError('Unknown node or disabled Project Grant')

    def consume(self, nonce):
        try:
            self.db.execute('INSERT INTO nonce VALUES(?,?)', (nonce, time.time()))
            self.db.execute('DELETE FROM nonce WHERE created<?', (time.time() - 900,))
            self.db.commit()
        except sqlite3.IntegrityError:
            raise PermissionError('Node request was already used') from None

    def authenticate_poll(self, body):
        if not isinstance(body, dict) or set(body) != {'node_id', 'project_id', 'time', 'nonce', 'reply', 'signature'}:
            raise PermissionError('Invalid node transport request')
        if (not isinstance(body['node_id'], str) or not isinstance(body['project_id'], str)
                or not isinstance(body['time'], int) or abs(time.time() - body['time']) > 90
                or not isinstance(body['nonce'], str) or len(body['nonce']) != 32):
            raise PermissionError('Invalid or expired node transport request')
        doc = self.document(body['node_id'], body['project_id'])
        value = grant(doc, body['project_id'])
        payload = {k: v for k, v in body.items() if k != 'signature'}
        expected = hmac.new(value['secret'].encode(), canonical(payload), hashlib.sha256).hexdigest()
        if not isinstance(body['signature'], str) or not hmac.compare_digest(expected, body['signature']):
            raise PermissionError('Invalid node transport signature')
        self.consume('poll:' + body['node_id'] + ':' + body['nonce'])
        return body['node_id']

    async def poll(self, request):
        try:
            body = await request.json()
            node = self.authenticate_poll(body)
            reply = body['reply']
            if reply is not None and (not isinstance(reply, dict) or not isinstance(reply.get('id'), str)
                                      or set(reply) not in ({'id', 'result'}, {'id', 'error'})):
                raise ValueError('Invalid node reply')
            self.seen[node] = time.monotonic()
            if reply is not None:
                item = self.pending.get(reply['id'])
                if item and item['node'] == node and item['dispatched'] and not item['future'].done():
                    item['future'].set_result(reply)
            queue = self.queues.setdefault(node, asyncio.Queue(maxsize=64))
            deadline = time.monotonic() + self.poll_seconds
            while time.monotonic() < deadline:
                try:
                    message = await asyncio.wait_for(queue.get(), max(.001, deadline - time.monotonic()))
                except asyncio.TimeoutError:
                    break
                item = self.pending.get(message['id'])
                if item and not item['future'].done():
                    item['dispatched'] = True
                    return web.json_response({'request': message})
            return web.json_response({'request': None})
        except (PermissionError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return web.json_response({'error': 'Node authentication or request rejected'}, status=403)

    async def rpc(self, request):
        item = None
        message = None
        try:
            body = await request.json()
            if not isinstance(body, dict) or set(body) != {'node_id', 'request'}:
                raise ValueError('Invalid relay request')
            node, message = body['node_id'], body['request']
            if not isinstance(node, str) or not isinstance(message, dict):
                raise ValueError('Invalid relay request')
            doc = self.document(node, message.get('project_id'))
            verify(message, doc)
            if time.monotonic() - self.seen.get(node, -1e9) > self.poll_seconds + 15:
                return web.json_response({'error': 'Node connection unavailable', 'dispatched': False}, status=503)
            self.consume('rpc:' + node + ':' + message['id'])
            future = asyncio.get_running_loop().create_future()
            item = {'node': node, 'future': future, 'dispatched': False}
            self.pending[message['id']] = item
            self.queues.setdefault(node, asyncio.Queue(maxsize=64)).put_nowait(message)
            try:
                result = await asyncio.wait_for(asyncio.shield(future), self.call_seconds)
                return web.json_response(result)
            except asyncio.TimeoutError:
                return web.json_response({'error': 'Node reply timed out', 'dispatched': item['dispatched']}, status=504)
        except asyncio.QueueFull:
            return web.json_response({'error': 'Node queue is full', 'dispatched': False}, status=503)
        except (PermissionError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return web.json_response({'error': 'Node authentication or request rejected', 'dispatched': False}, status=403)
        finally:
            if item is not None:
                self.pending.pop(message['id'], None)
                if not item['future'].done():
                    item['future'].cancel()

    async def close(self, app=None):
        for item in self.pending.values():
            if not item['future'].done():
                item['future'].cancel()
        self.db.close()


def add_routes(app, *, relay=None):
    relay = relay or NodeRelay()
    app.router.add_post('/agent/nodes/poll', relay.poll)
    app.router.add_post('/agent/nodes/rpc', relay.rpc)
    from .link_installer import installer_response
    app.router.add_get('/agent/nodes/install.py', installer_response)
    app.on_cleanup.append(relay.close)
    return relay
