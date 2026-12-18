"""Signed local relay RPC; no dependency on SSH or third-party HTTP packages."""
import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request

from .errors import NodeUnavailable
from .policy import MAX_FRAME


async def call(config, message):
    endpoint = config['relay_url']
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', '::1'} or parsed.query or parsed.fragment:
        raise ValueError('Node RPC relay must be a loopback HTTP endpoint')
    mutation = message['method'] in {'fs.write', 'shell.start', 'job.cancel', 'usb.inspect', 'memory.write'}

    def send():
        raw = json.dumps({'node_id': config['node_id'], 'request': message}).encode()
        req = urllib.request.Request(endpoint, data=raw, method='POST', headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=32) as response:
                data = response.read(MAX_FRAME + 1)
        except urllib.error.HTTPError as exc:
            try:
                error = json.loads(exc.read(4096))
                dispatched = error.get('dispatched', True)
            except (ValueError, OSError):
                dispatched = True
            raise NodeUnavailable(config['node_id'], uncertain=mutation and dispatched) from None
        except (OSError, TimeoutError):
            raise NodeUnavailable(config['node_id'], uncertain=mutation) from None
        if len(data) > MAX_FRAME:
            raise NodeUnavailable(config['node_id'], uncertain=mutation)
        try:
            reply = json.loads(data)
        except (ValueError, TypeError):
            raise NodeUnavailable(config['node_id'], uncertain=mutation) from None
        if reply.get('id') != message['id']:
            raise NodeUnavailable(config['node_id'], uncertain=mutation)
        if 'error' in reply:
            raise RuntimeError('Node refused the request: ' + str(reply['error']))
        result = reply['result']
        if message['method'] == 'node.info' and result.get('node_id') != config['node_id']:
            raise NodeUnavailable(config['node_id'])
        return result

    return await asyncio.to_thread(send)
